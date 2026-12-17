import array
import math
import os
import re
import shutil
import subprocess
import wave


def _parse_offset_seconds(val) -> float:
    """Parses protobuf Duration / REST offset strings ('1.240s', {'seconds': 1, 'nanos': ...}, float) -> seconds."""
    if val is None:
        return -1.0
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if not s:
            return -1.0
        if s.endswith("ms"):
            try:
                return float(s[:-2]) / 1000.0
            except Exception:
                return -1.0
        if s.endswith("s"):
            try:
                return float(s[:-1])
            except Exception:
                return -1.0
        try:
            return float(s)
        except Exception:
            return -1.0
    if isinstance(val, dict):
        if "seconds" in val or "nanos" in val:
            try:
                return float(val.get("seconds") or 0) + float(val.get("nanos") or 0) / 1e9
            except Exception:
                return -1.0
    # Protobuf / SDK Duration object with .seconds / .nanos or .total_seconds()
    if hasattr(val, "total_seconds"):
        try:
            return float(val.total_seconds())
        except Exception:
            pass
    if hasattr(val, "seconds") or hasattr(val, "nanos"):
        try:
            return float(getattr(val, "seconds", 0) or 0) + float(getattr(val, "nanos", 0) or 0) / 1e9
        except Exception:
            pass
    return -1.0


def extract_word_timestamps(response_or_dict) -> list:
    """
    Extracts force-aligned word timestamps [{'word': str, 'start': float, 'end': float}, ...]
    from either a google-genai SDK GenerateContentResponse OR a raw v1beta REST JSON dict.
    """
    words_out = []
    if response_or_dict is None:
        return words_out

    def _collect_word_list(raw_words):
        if not raw_words:
            return
        for w in raw_words:
            if isinstance(w, dict):
                tok = str(w.get("word") or w.get("text") or "").strip()
                st = _parse_offset_seconds(w.get("startOffset") if "startOffset" in w else w.get("start_offset"))
                en = _parse_offset_seconds(w.get("endOffset") if "endOffset" in w else w.get("end_offset"))
            else:
                tok = str(getattr(w, "word", None) or getattr(w, "text", None) or "").strip()
                st = _parse_offset_seconds(getattr(w, "start_offset", None))
                en = _parse_offset_seconds(getattr(w, "end_offset", None))
            if tok and st >= 0.0:
                if en < st:
                    en = st
                words_out.append({"word": tok, "start": round(st, 3), "end": round(en, 3)})

    try:
        if isinstance(response_or_dict, dict):
            cands = response_or_dict.get("candidates") or []
            for cand in cands:
                if not isinstance(cand, dict):
                    continue
                content = cand.get("content") or {}
                for part in content.get("parts") or []:
                    if not isinstance(part, dict):
                        continue
                    at = part.get("audioTranscription") or part.get("audio_transcription")
                    if isinstance(at, dict):
                        _collect_word_list(at.get("words") or at.get("wordTimestamps"))
                at_top = cand.get("audioTranscription") or cand.get("audio_transcription")
                if isinstance(at_top, dict):
                    _collect_word_list(at_top.get("words"))
        else:
            cands = getattr(response_or_dict, "candidates", None) or []
            for cand in cands:
                content = getattr(cand, "content", None)
                parts = getattr(content, "parts", None) or [] if content is not None else []
                for part in parts:
                    at = getattr(part, "audio_transcription", None)
                    if at is not None:
                        _collect_word_list(getattr(at, "words", None))
                at_top = getattr(cand, "audio_transcription", None)
                if at_top is not None:
                    _collect_word_list(getattr(at_top, "words", None))
    except Exception:
        pass

    return words_out


def decode_pcm_16k(audio_path: str, max_sec: float = 190.0):
    """
    Decodes any WhatsApp audio (.ogg/.opus/.m4a/.mp3/.wav) into 16 kHz mono signed 16-bit PCM.
    Returns (samples: array('h'), sample_rate: int, duration_sec: float) or (None, 16000, 0.0).
    """
    if not audio_path or not os.path.exists(audio_path) or os.path.getsize(audio_path) <= 0:
        return None, 16000, 0.0

    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        try:
            proc = subprocess.run(
                [
                    ffmpeg_bin,
                    "-v", "error",
                    "-i", audio_path,
                    "-ac", "1",
                    "-ar", "16000",
                    "-f", "s16le",
                    "-t", str(float(max_sec)),
                    "-",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=12,
                check=False,
            )
            raw = proc.stdout or b""
            if len(raw) >= 640:
                if len(raw) % 2 == 1:
                    raw = raw[:-1]
                samples = array.array("h")
                samples.frombytes(raw)
                return samples, 16000, len(samples) / 16000.0
        except Exception:
            pass

    # Pure stdlib fallback for uncompressed PCM WAV files (useful in tests or minimal environments)
    if str(audio_path).lower().endswith(".wav"):
        try:
            with wave.open(audio_path, "rb") as wf:
                sr = wf.getframerate() or 16000
                ch = wf.getnchannels() or 1
                sw = wf.getsampwidth()
                if sw == 2:
                    max_frames = int(sr * max_sec)
                    raw = wf.readframes(min(wf.getnframes(), max_frames))
                    arr = array.array("h")
                    arr.frombytes(raw)
                    if ch > 1:
                        arr = array.array("h", arr[::ch])
                    return arr, sr, len(arr) / float(sr)
        except Exception:
            pass

    return None, 16000, 0.0


def _percentile(sorted_vals: list, pct: float) -> float:
    if not sorted_vals:
        return -75.0
    k = max(0, min(len(sorted_vals) - 1, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return float(sorted_vals[k])


def compute_frame_metrics(samples, sample_rate: int = 16000, frame_ms: int = 20) -> dict:
    """
    Computes 20ms-frame RMS loudness (dBFS) and zero-crossing rate (ZCR) using pure Python stdlib.
    Runs in ~30-50ms for a 60s voice note with minimal RAM.
    """
    step = max(80, int(sample_rate * (frame_ms / 1000.0)))
    n = len(samples)
    frame_sec = step / float(sample_rate)
    rms_dbs = []
    zcrs = []

    for start in range(0, n - step + 1, step):
        seg = samples[start : start + step]
        sq_sum = 0.0
        zc = 0
        prev = seg[0]
        sq_sum += prev * prev
        for x in seg[1:]:
            sq_sum += x * x
            if (x >= 0) != (prev >= 0):
                zc += 1
            prev = x
        rms = math.sqrt(sq_sum / step) / 32768.0
        db = 20.0 * math.log10(rms) if rms > 1e-4 else -75.0
        if db < -75.0:
            db = -75.0
        rms_dbs.append(db)
        zcrs.append(zc / float(step))

    if not rms_dbs:
        return {
            "frame_sec": frame_sec,
            "rms_dbs": [],
            "zcrs": [],
            "noise_floor_db": -65.0,
            "median_speech_db": -25.0,
            "peak_db": -25.0,
            "duration_sec": n / float(sample_rate) if sample_rate else 0.0,
        }

    sorted_all = sorted(rms_dbs)
    noise_floor = _percentile(sorted_all, 15.0)
    speech_thresh = max(noise_floor + 7.0, -48.0)
    active_dbs = sorted(d for d in rms_dbs if d >= speech_thresh)
    if len(active_dbs) < 5:
        active_dbs = sorted(d for d in rms_dbs if d > -65.0) or sorted_all

    return {
        "frame_sec": frame_sec,
        "rms_dbs": rms_dbs,
        "zcrs": zcrs,
        "noise_floor_db": noise_floor,
        "median_speech_db": _percentile(active_dbs, 50.0),
        "peak_db": _percentile(active_dbs, 95.0),
        "duration_sec": n / float(sample_rate),
    }


def _slice_stats(metrics: dict, start_s: float, end_s: float) -> dict:
    fsec = metrics["frame_sec"]
    dbs = metrics["rms_dbs"]
    zcrs = metrics["zcrs"]
    if not dbs or end_s <= start_s:
        return {"count": 0, "mean_db": -75.0, "peak_db": -75.0, "zcr": 0.0, "active_ratio": 0.0}
    i0 = max(0, int(start_s / fsec))
    i1 = min(len(dbs), max(i0 + 1, int(math.ceil(end_s / fsec))))
    seg_db = dbs[i0:i1]
    seg_zcr = zcrs[i0:i1]
    if not seg_db:
        return {"count": 0, "mean_db": -75.0, "peak_db": -75.0, "zcr": 0.0, "active_ratio": 0.0}

    # Focus on active portion of a phrase (top 65% frames) so micro-pauses inside a phrase don't skew loudness down
    ordered = sorted(seg_db)
    cut = max(0, int(len(ordered) * 0.35))
    top_db = ordered[cut:] or ordered
    mean_db = sum(top_db) / len(top_db)
    peak_db = _percentile(ordered, 92.0)

    # Measure ZCR over frames that actually have audible energy (above noise_floor + 4 dB, clamped for continuous clips)
    nf = metrics["noise_floor_db"]
    voiced_zcr = [z for d, z in zip(seg_db, seg_zcr) if d >= max(min(nf + 4.0, -34.0), -52.0)]
    mean_zcr = (sum(voiced_zcr) / len(voiced_zcr)) if voiced_zcr else (sum(seg_zcr) / len(seg_zcr))
    active_cut = max(min(nf + 8.0, -30.0), metrics["median_speech_db"] - 12.0, -40.0)
    active_ratio = sum(1 for d in seg_db if d >= active_cut) / float(len(seg_db))
    return {
        "count": len(seg_db),
        "mean_db": mean_db,
        "peak_db": peak_db,
        "zcr": mean_zcr,
        "active_ratio": active_ratio,
    }


def _classify_phrase_delivery(st: dict, metrics: dict, word_count: int, span_sec: float, is_whole_clip_uniform: bool = False):
    """
    Classifies a phrase's objective acoustic delivery:
    returns (vol_tag: str, pace_tag: str) where tags are '' when normal.
    """
    if st["count"] <= 0:
        return "", ""
    med = metrics["median_speech_db"]
    mean_db = st["mean_db"]
    peak_db = st["peak_db"]
    zcr = st["zcr"]

    vol_tag = ""
    # 1. Shouting / raising voice (catches both sudden spikes AND whole-clip shouting!)
    if (peak_db >= -6.5 and mean_db >= -13.5) or (
        mean_db >= med + 6.0 and peak_db >= -10.5 and mean_db >= -17.5
    ):
        vol_tag = "shouting"
    elif (not is_whole_clip_uniform) and (mean_db >= med + 4.5 and mean_db >= -20.5):
        vol_tag = "raising voice"
    # 2. Whispering (quiet + breathy high-ZCR unvoiced energy — catches both whole-clip whispers & mid-VN whispers!)
    elif (mean_db <= -33.5 and zcr >= 0.145 and peak_db <= -24.0) or (
        mean_db <= med - 8.0 and mean_db <= -26.5 and zcr >= 0.145
    ):
        vol_tag = "whispering"
    # 3. Soft / quiet voice (clearly softer than speaker baseline or globally very soft)
    elif (mean_db <= -36.5 and peak_db <= -26.0) or (
        (not is_whole_clip_uniform) and mean_db <= med - 6.5 and mean_db <= -28.0
    ):
        vol_tag = "soft voice"

    pace_tag = ""
    if word_count >= 4 and span_sec >= 0.8:
        wps = word_count / span_sec
        if wps >= 4.5:
            pace_tag = "fast/rushed"
        elif wps <= 1.35:
            pace_tag = "slow/drawn-out"

    return vol_tag, pace_tag


def _detect_waveform_only_pauses(metrics: dict) -> list:
    """Fallback pause detector when word timestamps are absent (pure PCM silence spans)."""
    dbs = metrics["rms_dbs"]
    fsec = metrics["frame_sec"]
    if not dbs:
        return []
    nf = metrics["noise_floor_db"]
    med = metrics["median_speech_db"]
    silent_cut = max(nf + 4.5, min(med - 13.0, -37.0))

    # Find first and last speech frame so we only count internal pauses
    speech_idx = [i for i, d in enumerate(dbs) if d >= silent_cut + 3.0]
    if len(speech_idx) < 4:
        return []
    first_s, last_s = speech_idx[0], speech_idx[-1]

    pauses = []
    run_start = None
    for i in range(first_s, last_s + 1):
        if dbs[i] <= silent_cut:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                dur = (i - run_start) * fsec
                if dur >= 1.15:
                    pauses.append((run_start * fsec, i * fsec, dur))
                run_start = None
    return pauses


def _clean_cue_label(raw_cue: str) -> str:
    c = re.sub(r"[^a-zA-Z0-9\s/\-]", "", str(raw_cue or "").strip().lower())
    c = re.sub(r"\s+", " ", c).strip()
    return c[:28]


def _pick_matching_cue(at_start: float, at_end: float, cue_events: list, consumed_idx: set) -> str:
    """Matches a Layer-2 multimodal event (e.g. 'laughing' at 4.2s) to a gap or timestamp window."""
    best_i = -1
    best_dist = 999.0
    mid = (at_start + at_end) / 2.0
    for i, ev in enumerate(cue_events):
        if i in consumed_idx:
            continue
        t = float(ev.get("at_sec", -1.0))
        if t < 0.0:
            continue
        if (at_start - 0.65) <= t <= (at_end + 0.65):
            dist = abs(t - mid)
            if dist < best_dist:
                best_dist = dist
                best_i = i
    if best_i >= 0:
        consumed_idx.add(best_i)
        return _clean_cue_label(cue_events[best_i].get("cue", ""))
    return ""


def analyze_and_annotate_audio(
    audio_path: str,
    transcript: str,
    words: list = None,
    emotion_cues: dict = None,
) -> dict:
    """
    Fuses:
      1. Exact verbatim words + word timestamps from Gemini Transcribe 1
      2. Objective local FFmpeg/Python PCM acoustics (pauses, whispers, shouts, speed, trailing off)
      3. Optional Layer-2 Flash-Lite multimodal vocal emotion & non-speech sound events
         (laughing, sighing, sarcastic, crying, background music/crowd)
    Returns a clean enrichment dict without degrading the verbatim transcript.
    """
    raw_txt = re.sub(r"\s+", " ", str(transcript or "")).strip()
    emo = emotion_cues if isinstance(emotion_cues, dict) else {}
    emo_tone = str(emo.get("overall_tone") or "").strip().lower()[:40]
    emo_summary = str(emo.get("delivery_summary") or "").strip()[:140]
    emo_sound_events = [
        _clean_cue_label(x)
        for x in (emo.get("sound_events") or [])
        if _clean_cue_label(x)
    ][:6]
    emo_timed_events = []
    for ev in (emo.get("events") or []):
        if isinstance(ev, dict):
            cue = _clean_cue_label(ev.get("cue") or ev.get("event") or "")
            at_s = _parse_offset_seconds(ev.get("at_sec") if "at_sec" in ev else ev.get("time"))
            if cue and at_s >= 0.0:
                emo_timed_events.append({"at_sec": at_s, "cue": cue})
    emo_timed_events.sort(key=lambda x: x["at_sec"])

    samples, sr, dur_s = decode_pcm_16k(audio_path)
    metrics = compute_frame_metrics(samples, sample_rate=sr) if samples is not None else None

    acoustic_tags = []
    pauses_count = 0
    max_pause_sec = 0.0
    used_word_ts = False
    annotated = raw_txt

    valid_words = [
        w for w in (words or [])
        if isinstance(w, dict) and str(w.get("word") or "").strip() and float(w.get("start", -1.0)) >= 0.0
    ]

    if metrics is not None and valid_words:
        used_word_ts = True
        consumed_cues = set()

        # Group words into phrases split on pauses >= 0.75s or sentence-ending punctuation
        phrases = []
        cur = [valid_words[0]]
        for w in valid_words[1:]:
            prev_w = cur[-1]
            gap = max(0.0, float(w["start"]) - float(prev_w["end"]))
            prev_tok = str(prev_w["word"]).strip()
            if gap >= 0.75 or (prev_tok.endswith((".", "!", "?")) and len(cur) >= 3):
                phrases.append(cur)
                cur = [w]
            else:
                cur.append(w)
        if cur:
            phrases.append(cur)

        # Check whether the whole clip has roughly uniform loudness (to allow whole-clip whisper/shout detection cleanly)
        phrase_stats = []
        for ph in phrases:
            st = _slice_stats(metrics, float(ph[0]["start"]), max(float(ph[-1]["end"]), float(ph[0]["start"]) + 0.06))
            phrase_stats.append(st)
        valid_means = [s["mean_db"] for s in phrase_stats if s["count"] > 0]
        is_uniform = (max(valid_means) - min(valid_means) < 5.0) if len(valid_means) >= 2 else True

        out_tokens = []

        # Leading hesitation before first spoken word
        first_start = float(valid_words[0]["start"])
        if first_start >= 1.6:
            lead_st = _slice_stats(metrics, 0.1, max(0.2, first_start - 0.1))
            matched_lead = _pick_matching_cue(0.0, first_start, emo_timed_events, consumed_cues)
            if matched_lead:
                out_tokens.append(f"[{matched_lead}]")
            elif lead_st["active_ratio"] < 0.25:
                out_tokens.append(f"[hesitates {first_start:.1f}s]")
                pauses_count += 1
                max_pause_sec = max(max_pause_sec, first_start)
                if "long_pause" not in acoustic_tags:
                    acoustic_tags.append("hesitation")

        last_vol_tag = ""
        for p_idx, ph in enumerate(phrases):
            ph_start = float(ph[0]["start"])
            ph_end = max(float(ph[-1]["end"]), ph_start + 0.06)

            # Gap between previous phrase and this phrase
            if p_idx > 0:
                prev_end = float(phrases[p_idx - 1][-1]["end"])
                gap = max(0.0, ph_start - prev_end)
                if gap >= 0.95:
                    gap_st = _slice_stats(metrics, prev_end + 0.08, max(prev_end + 0.12, ph_start - 0.08))
                    matched_cue = _pick_matching_cue(prev_end, ph_start, emo_timed_events, consumed_cues)
                    if matched_cue and gap_st["active_ratio"] >= 0.20:
                        out_tokens.append(f"[{matched_cue}]")
                    elif gap_st["active_ratio"] >= 0.35 and gap_st["mean_db"] >= max(metrics["noise_floor_db"] + 8.0, -38.0):
                        if gap_st["zcr"] >= 0.16 and gap_st["mean_db"] <= -26.0:
                            out_tokens.append("[audible breath/sigh]")
                        elif matched_cue:
                            out_tokens.append(f"[{matched_cue}]")
                        else:
                            out_tokens.append(f"[non-speech sound {gap:.1f}s]")
                    else:
                        pauses_count += 1
                        max_pause_sec = max(max_pause_sec, gap)
                        if gap >= 2.4:
                            out_tokens.append(f"[long pause {gap:.1f}s]")
                            if "long_pause" not in acoustic_tags:
                                acoustic_tags.append("long_pause")
                        else:
                            out_tokens.append(f"[pause {gap:.1f}s]")
                            if "pause" not in acoustic_tags:
                                acoustic_tags.append("pause")
                        if matched_cue:
                            out_tokens.append(f"[{matched_cue}]")
                else:
                    # Short boundary but check if Layer-2 placed a laugh/sigh right here
                    matched_cue = _pick_matching_cue(prev_end, ph_start, emo_timed_events, consumed_cues)
                    if matched_cue:
                        out_tokens.append(f"[{matched_cue}]")

            st = phrase_stats[p_idx]
            vol_tag, pace_tag = _classify_phrase_delivery(
                st,
                metrics,
                word_count=len(ph),
                span_sec=max(0.1, ph_end - ph_start),
                is_whole_clip_uniform=is_uniform,
            )

            # Avoid spamming the same tag on consecutive phrases; emit on state change
            prefix_tags = []
            if vol_tag and vol_tag != last_vol_tag:
                prefix_tags.append(vol_tag)
                if vol_tag not in acoustic_tags:
                    acoustic_tags.append(vol_tag)
            last_vol_tag = vol_tag
            if pace_tag:
                prefix_tags.append(pace_tag)
                if pace_tag not in acoustic_tags:
                    acoustic_tags.append(pace_tag)

            if prefix_tags:
                out_tokens.append("[" + ", ".join(prefix_tags) + "]")

            # Emit words of the phrase, splicing any mid-phrase Layer-2 cue (e.g. laughing mid-sentence)
            for w_idx, w in enumerate(ph):
                out_tokens.append(str(w["word"]).strip())
                if w_idx + 1 < len(ph):
                    w_end = float(w["end"])
                    next_st = float(ph[w_idx + 1]["start"])
                    mid_cue = _pick_matching_cue(w_end, next_st, emo_timed_events, consumed_cues)
                    if mid_cue:
                        out_tokens.append(f"[{mid_cue}]")

            # Detect trailing off on the final phrase
            if p_idx == len(phrases) - 1 and len(ph) >= 3 and (ph_end - ph_start) >= 1.2:
                mid_t = (ph_start + ph_end) / 2.0
                first_half = _slice_stats(metrics, ph_start, mid_t)
                second_half = _slice_stats(metrics, mid_t, ph_end)
                if first_half["count"] >= 3 and second_half["count"] >= 3:
                    if (first_half["mean_db"] - second_half["mean_db"]) >= 7.5 and second_half["mean_db"] <= -28.0:
                        out_tokens.append("[trailing off]")
                        if "trailing_off" not in acoustic_tags:
                            acoustic_tags.append("trailing_off")

        # Trailing cue or long silence after last word
        last_end = float(valid_words[-1]["end"])
        tail_gap = max(0.0, metrics["duration_sec"] - last_end)
        if tail_gap >= 0.4:
            tail_cue = _pick_matching_cue(last_end, metrics["duration_sec"], emo_timed_events, consumed_cues)
            if tail_cue:
                out_tokens.append(f"[{tail_cue}]")

        annotated = " ".join(out_tokens)
        annotated = re.sub(r"\s+([,.!?;:])", r"\1", annotated).strip()

    elif metrics is not None and raw_txt:
        # Fallback when word timestamps are unavailable: clip-level objective acoustic summary
        full_st = _slice_stats(metrics, 0.0, metrics["duration_sec"])
        word_cnt = len(re.findall(r"[a-zA-Z0-9']+", raw_txt))
        vol_tag, pace_tag = _classify_phrase_delivery(
            full_st,
            metrics,
            word_count=word_cnt,
            span_sec=max(0.5, metrics["duration_sec"]),
            is_whole_clip_uniform=True,
        )
        if vol_tag:
            acoustic_tags.append(vol_tag)
        if pace_tag:
            acoustic_tags.append(pace_tag)
        wf_pauses = _detect_waveform_only_pauses(metrics)
        if wf_pauses:
            pauses_count = len(wf_pauses)
            max_pause_sec = max(p[2] for p in wf_pauses)
            acoustic_tags.append("long_pause" if max_pause_sec >= 2.4 else "pause")
        if vol_tag in ("whispering", "shouting", "soft voice"):
            annotated = f"[{vol_tag}] {raw_txt}"
    elif metrics is not None and not raw_txt:
        # Pure non-speech expressive audio (e.g. a VN that is ONLY laughing, sighing, sucking teeth, or crying).
        # Cross-checked against real PCM loudness so dead-silent/muted audio can NEVER hallucinate cues!
        full_st = _slice_stats(metrics, 0.0, metrics["duration_sec"])
        if full_st["count"] > 0 and full_st["peak_db"] >= -34.0 and full_st["active_ratio"] >= 0.08:
            cues = [ev["cue"] for ev in emo_timed_events if ev.get("cue")] or list(emo_sound_events)
            dedup_cues = []
            for c in cues:
                if c and c not in dedup_cues:
                    dedup_cues.append(c)
            if dedup_cues:
                annotated = " ".join(f"[{c}]" for c in dedup_cues[:3])
                acoustic_tags.extend(dedup_cues[:3])

    # Build clean human-readable 1-line delivery summary combining Physics + Layer-2 Emotion
    summary_parts = []
    if emo_tone:
        summary_parts.append(emo_tone)
    if emo_summary:
        summary_parts.append(emo_summary)
    elif emo_sound_events:
        summary_parts.append(", ".join(emo_sound_events[:4]))

    phys_bits = []
    for tag in ("whispering", "soft voice", "shouting", "raising voice", "fast/rushed", "slow/drawn-out", "trailing_off"):
        if tag in acoustic_tags:
            label = tag.replace("_", " ")
            if label not in " ".join(summary_parts).lower():
                phys_bits.append(label)
    if pauses_count > 0:
        if max_pause_sec >= 2.4:
            phys_bits.append(f"{pauses_count} pause{'s' if pauses_count != 1 else ''} (max {max_pause_sec:.1f}s)")
        else:
            phys_bits.append(f"{pauses_count} pause{'s' if pauses_count != 1 else ''}")
    if phys_bits:
        summary_parts.append("; ".join(phys_bits))

    delivery_summary = " · ".join(p for p in summary_parts if p).strip()[:220]

    # Pick final tone (Layer-2 wins if non-generic, otherwise infer from physics)
    final_tone = emo_tone or "casual"
    if final_tone == "casual":
        if "shouting" in acoustic_tags:
            final_tone = "loud/emphatic"
        elif "whispering" in acoustic_tags:
            final_tone = "whispering/quiet"

    return {
        "raw_transcript": raw_txt,
        "annotated_transcript": annotated or raw_txt,
        "delivery_summary": delivery_summary,
        "tone": final_tone,
        "acoustic_tags": acoustic_tags,
        "sound_events": emo_sound_events,
        "pauses_count": pauses_count,
        "max_pause_sec": round(max_pause_sec, 2),
        "duration_sec": round(dur_s, 1),
        "used_word_timestamps": used_word_ts,
    }


def strip_expressive_tags(text: str) -> str:
    """Removes inline bracketed prosody/emotion cues like [pause 2.1s] or [whispering] for language detection."""
    cleaned = re.sub(r"\[[^\]]{1,48}\]", " ", str(text or ""))
    return re.sub(r"\s+", " ", cleaned).strip()

