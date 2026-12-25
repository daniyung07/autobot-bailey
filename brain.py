from bot_utils import resolve_contact_name
import os
import time
import random
import json
import re
import threading
from datetime import datetime, timedelta
from config import Config
from personalities import get_personality_prompt
from data_managers import ScheduleManager, DataManager, HistoryManager, UserManager, MoodManager

# --- NEW SDK IMPORTS ---
try:
    from google import genai
    from google.genai import types
except ImportError:
    genai = None
    types = None
    print("⚠️ CRITICAL: 'google-genai' library not found. Please run: pip install google-genai")


class AIBrain:
    def __init__(self):
        self.history = HistoryManager()
        self.schedule = ScheduleManager()
        self.data = DataManager()
        self.user_manager = UserManager()
        self.mood_manager = MoodManager()

        # Available active full-tier Gemini models (ZERO lite models — highest accuracy for Pidgin, audio & reasoning).
        # Key-First, Model-Sweep failover: start on Key #1 and try all models on that key
        # (`gemini-helium` -> `gemini-4-hydrogen` -> `gemini-3.8-flash` -> `gemini-3.6-flash`)
        # before rotating to Key #2 and repeating the loop across all keys.
        self.available_models = [
            "gemini-helium",
            "gemini-4-hydrogen",
            "gemini-3.8-flash",
            "gemini-3.6-flash",
        ]
        # Shared Flash-Lite pool for lightweight "Message Analysis" (starts on the active key, no pinned key)
        self.analysis_models = [
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemma-4-26b-a4b-it",
        ]
        # Dedicated Speech-to-Text ASR lane (Gemini Transcribe 1 -> Gemini 3.5 Transcribe)
        # Separate free-tier quota pool (300 RPD / 30 RPM per key), ~1-2s latency, Nigerian custom vocabulary.
        self.transcribe_models = [
            "gemini-transcribe-1",
            "gemini-3.5-transcribe",
        ]
        # Emergency high-quota open-model safety net (Gemma 4: 30 RPM / 14,400 RPD FREE per key!).
        # Triggered ONLY if all flagship Gemini models across all configured keys are exhausted.
        self.gemma_fallback_models = [
            "gemma-4-26b-a4b-it",
            "gemma-4-31b-it",
        ]
        self.image_models = [
            "gemini-nano-banana-2.1",
            "gemini-3.1-flash-lite-image",
        ]
        self.current_model_idx = 0
        self.model_name = self.available_models[0]

        self._key_lock = threading.RLock()
        self._client_cache_lock = threading.RLock()
        self._client_cache = {}          # (api_key, timeout_ms, api_version) -> genai.Client
        self._interactions_unsupported_models = set()  # model names that require generateContent fallback
        self._active_key_value = None
        self.last_error = ""
        self.client = None
        self.search_tool = None

        self.using_paid_key = True
        self.backup_key_index = 0
        self._pair_cooldown_until = {}   # (key_idx, model_idx) -> epoch seconds
        self._pair_429_streak = {}       # (key_idx, model_idx) -> consecutive 429 count
        self._model_overload_until = {}  # model_idx -> epoch seconds (short global 503 cooldown)

        # Separate independent state for the "Message Analysis" Flash lane
        self._analysis_lock = threading.RLock()
        self.analysis_key_index = 0
        self.analysis_model_idx = 0
        self.analysis_model_name = self.analysis_models[0]
        self.analysis_client = None
        self._analysis_active_key_value = None
        self._analysis_pair_cooldown_until = {}   # (key_idx, analysis_model_idx) -> epoch seconds
        self._analysis_model_overload_until = {}  # analysis_model_idx -> epoch seconds

        # Separate independent state for the "Voice Transcribe" ASR lane (Gemini Transcribe 1)
        self._transcribe_lock = threading.RLock()
        self.transcribe_key_index = 0
        self.transcribe_model_idx = 0
        self.transcribe_model_name = self.transcribe_models[0]
        self.transcribe_client = None
        self._transcribe_active_key_value = None
        self._transcribe_pair_cooldown_until = {}   # (key_idx, transcribe_model_idx) -> epoch seconds
        self._transcribe_model_overload_until = {}  # transcribe_model_idx -> epoch seconds

        # Separate independent state for the "Decision Triage" lane
        # (Gemini Decision 2 -> Gemini Decision 1: 200 RPM / 10,000 RPD FREE per model per project = 20,000 RPD/key!)
        self.decision_models = [
            "gemini-decision-2",
            "gemini-decision-1",
        ]
        self._decision_lock = threading.RLock()
        self.decision_model_idx = 0
        self.decision_model_name = self.decision_models[0]
        self.decision_key_index = 0
        self.decision_client = None
        self._decision_active_key_value = None
        self._decision_key_cooldown_until = {}   # (key_idx, model_idx) -> epoch seconds
        self._decision_model_overload_until = {} # decision_model_idx -> epoch seconds

        # Separate independent state for the "Antigravity Agent" lane (antigravity-preview-09-2026 — 60 RPM free/key!)
        # Used for assignments, calculations/coding, exhaustive image analysis, document breakdowns & /agent commands.
        self._agent_lock = threading.RLock()
        self.agent_model_name = "antigravity-preview-09-2026"
        self.agent_key_index = 0
        self.agent_client = None
        self._agent_active_key_value = None
        self._agent_key_cooldown_until = {}      # key_idx -> epoch seconds

        # Separate independent state for the "Deep Research" lane (deep-research-preview-04-2026, v1beta background=True)
        self._research_lock = threading.RLock()
        self.research_agent_name = "deep-research-preview-04-2026"
        self.research_key_index = 0
        self._research_key_cooldown_until = {}   # key_idx -> epoch seconds

        # Separate state for Emergency Gemma 4 Safety Net (starts on Key #2 of 6)
        self._gemma_lock = threading.RLock()
        self.gemma_key_index = 0
        self._gemma_pair_cooldown_until = {}     # (key_idx, gemma_model_idx) -> epoch seconds
        self._gemma_model_overload_until = {}    # gemma_model_idx -> epoch seconds (global 503/504 skip)

        # Tier-3 final emergency lifeboat (ONLY invoked if ALL Flagship Gemini + BOTH Gemma 4 models fail)
        self.emergency_lifeboat_models = [
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]
        self._lifeboat_lock = threading.RLock()
        self.lifeboat_key_index = 0
        self._lifeboat_pair_cooldown_until = {}  # (key_idx, lifeboat_model_idx) -> epoch seconds
        self._lifeboat_model_overload_until = {} # lifeboat_model_idx -> epoch seconds

        # Cache free-tier keys where paid-only Nano Banana image models returned limit:0 / billing error
        self._image_gen_blocked_until = {}       # api_key -> epoch seconds

        self._emoji_reply_gap = {}       # chat_name -> consecutive emoji-free replies
        self._owner_media_lock = threading.RLock()
        self._owner_media_events = {}    # chat_key_low -> threading.Event (while analyzing owner's outgoing VN/photo/doc)
        self._usage_ctx = threading.local()
        self.on_token_usage = None       # optional callback(entry_dict) wired by main_baileys.py
        self.image_analysis_cache = {}
        self.image_analysis_history = {}  # chat_name -> list[{"text", "saved_at", "sender"}] (max 2)
        self.last_image_cache = {}
        self.last_link_cache = {}
        self.last_audio_cache = {}
        self.last_video_cache = {}
        self.last_sent_pdf_cache = {}
        self._summary_day_state = {}     # chat_name -> (wat_iso_date, char_len, saved_ts)
        self.configure_initial_key()

        # --- RESTORE LAST WORKING MODEL ---
        self._restore_model_from_memory()

    def get_image_analysis(self, chat_name):
        return self.image_analysis_cache.get(chat_name)

    def get_recent_image_analyses(self, chat_name, max_age_sec: int = 1200):
        """Returns up to the last 2 recent visual memory dicts ([earlier, latest]) within max_age_sec."""
        items = list(self.image_analysis_history.get(chat_name) or [])
        now = time.time()
        fresh = [
            it for it in items
            if isinstance(it, dict) and str(it.get("text") or "").strip() and (now - float(it.get("saved_at") or 0.0)) <= max_age_sec
        ]
        if not fresh:
            latest = self.image_analysis_cache.get(chat_name)
            if latest and str(latest).strip():
                return [{"text": str(latest).strip(), "saved_at": now, "sender": ""}]
        return fresh[-2:]

    def set_image_analysis(self, chat_name, analysis, sender: str = ""):
        clean = str(analysis or "").strip()
        if not chat_name or not clean:
            return
        self.image_analysis_cache[chat_name] = clean
        hist = list(self.image_analysis_history.get(chat_name) or [])
        entry = {"text": clean, "saved_at": time.time(), "sender": str(sender or "").strip()}
        if hist and str(hist[-1].get("text") or "").strip() == clean:
            hist[-1] = entry
        else:
            hist.append(entry)
        self.image_analysis_history[chat_name] = hist[-2:]

    def set_last_sent_pdf(self, chat_name, filename: str = "", title: str = "", content: str = ""):
        """Caches the content of the most recently sent PDF per chat (45m) so Udo remembers what it sent."""
        if not chat_name or not str(content or "").strip():
            return
        try:
            self.last_sent_pdf_cache[chat_name] = {
                "filename": str(filename or "document.pdf").strip(),
                "title": str(title or "Document").strip(),
                "content": str(content or "").strip()[:2600],
                "saved_at": time.time(),
            }
        except Exception:
            pass

    def get_last_sent_pdf(self, chat_name, max_age_sec: int = 2700):
        entry = self.last_sent_pdf_cache.get(chat_name)
        if not entry:
            return None
        if (time.time() - float(entry.get("saved_at", 0))) > max_age_sec:
            return None
        return entry

    def set_last_image(self, chat_name, image_data, sender: str = "", is_owner: bool = False):
        """Caches the actual PIL image(s) per chat for 45m so follow-ups can re-inspect every pixel."""
        if not chat_name or not image_data:
            return
        try:
            self.last_image_cache[chat_name] = {
                "image": image_data,
                "sender": str(sender or "").strip(),
                "is_owner": bool(is_owner),
                "saved_at": time.time(),
            }
        except Exception:
            pass

    def get_last_image_cached(self, chat_name, max_age_sec=2700):
        entry = self.last_image_cache.get(chat_name)
        if not entry:
            return None
        if (time.time() - float(entry.get("saved_at", 0))) > max_age_sec:
            return None
        return entry.get("image")

    def set_last_link(self, chat_name, info: dict):
        if not chat_name or not isinstance(info, dict):
            return
        entry = dict(info)
        entry["saved_at"] = time.time()
        self.last_link_cache[chat_name] = entry

    def get_last_link_cached(self, chat_name, max_age_sec=2700):
        entry = self.last_link_cache.get(chat_name)
        if not entry:
            return None
        if (time.time() - float(entry.get("saved_at", 0))) > max_age_sec:
            return None
        return entry

    def set_last_audio(self, chat_name, audio_path: str = "", transcript: str = "", audit: dict = None):
        """Caches the latest downloaded DM voice note path, transcript, and clarity audit strictly per chat."""
        if not chat_name:
            return
        prev = self.last_audio_cache.get(chat_name) or {}
        same_path = bool(audio_path and prev.get("path") == audio_path)
        entry = {
            "path": audio_path or prev.get("path", ""),
            "transcript": transcript if transcript else (prev.get("transcript", "") if same_path or not audio_path else ""),
            "audit": audit if isinstance(audit, dict) else (prev.get("audit") if same_path or not audio_path else None),
            "saved_at": time.time(),
        }
        self.last_audio_cache[chat_name] = entry

    def get_last_audio_cached(self, chat_name, max_age_sec=2700):
        entry = self.last_audio_cache.get(chat_name)
        if not entry:
            return None
        if (time.time() - float(entry.get("saved_at", 0))) > max_age_sec:
            return None
        return entry

    def set_last_video(self, chat_name, analysis: str = "", transcript: str = "", duration_sec: float = 0.0, sender: str = ""):
        """Caches the latest analyzed WhatsApp video breakdown + transcript per chat for follow-up questions."""
        if not chat_name or not (analysis or transcript):
            return
        self.last_video_cache[chat_name] = {
            "analysis": str(analysis or "").strip(),
            "transcript": str(transcript or "").strip(),
            "duration_sec": float(duration_sec or 0.0),
            "sender": str(sender or "").strip(),
            "saved_at": time.time(),
        }

    def get_last_video_cached(self, chat_name, max_age_sec=2700):
        entry = self.last_video_cache.get(chat_name)
        if not entry:
            return None
        if (time.time() - float(entry.get("saved_at", 0))) > max_age_sec:
            return None
        return entry

    def mark_owner_media_pending(self, chat_name: str):
        """Marks that Daniel just sent a photo/VN/doc in `chat_name` and background download/analysis is running."""
        key = str(chat_name or "").strip().lower()
        if not key:
            return
        with self._owner_media_lock:
            ev = threading.Event()
            self._owner_media_events[key] = ev

    def finish_owner_media_pending(self, chat_name: str):
        """Signals that background owner media analysis finished for `chat_name`."""
        key = str(chat_name or "").strip().lower()
        if not key:
            return
        with self._owner_media_lock:
            ev = self._owner_media_events.pop(key, None)
            if ev is not None:
                ev.set()

    def wait_for_owner_media(self, chat_name: str, timeout: float = 6.0):
        """Waits briefly if Daniel's just-sent photo/VN/doc in `chat_name` is still finishing transcription/vision analysis."""
        key = str(chat_name or "").strip().lower()
        if not key:
            return
        with self._owner_media_lock:
            ev = self._owner_media_events.get(key)
        if ev is not None and not ev.is_set():
            print(f"   ⏳ [Owner Media Sync] Waiting up to {timeout:.0f}s for Daniel's recent photo/VN analysis in '{chat_name}'...")
            ev.wait(timeout=max(0.5, float(timeout)))

    # =========================================================================
    # EXACT TOKEN USAGE TRACKING & ADMIN IMAGE/AUDIO TELEMETRY
    # =========================================================================
    def set_usage_context(
        self,
        chat_name: str = "",
        sender: str = "",
        is_group: bool = False,
        media_info: str = "",
        is_owner_media: bool = False,
    ):
        """Sets per-thread active chat/media metadata so every nested Gemini/Gemma/ASR call logs exact context."""
        ctx = getattr(self, "_usage_ctx", None)
        if ctx is None:
            ctx = threading.local()
            self._usage_ctx = ctx
        ctx.data = {
            "chat_name": str(chat_name or "").strip(),
            "sender": str(sender or "").strip(),
            "is_group": bool(is_group),
            "media_info": str(media_info or "").strip(),
            "is_owner_media": bool(is_owner_media),
        }

    def set_usage_media_info(self, media_info: str = ""):
        """Updates only media_info (e.g. 'VN 36s · 58.2 KB' or 'Image · 42.8 KB') on the current thread."""
        ctx = getattr(self, "_usage_ctx", None)
        if ctx is None:
            ctx = threading.local()
            self._usage_ctx = ctx
        cur = dict(getattr(ctx, "data", None) or {})
        cur["media_info"] = str(media_info or "").strip()
        ctx.data = cur

    def clear_usage_context(self):
        ctx = getattr(self, "_usage_ctx", None)
        if ctx is not None:
            ctx.data = {}

    def _get_usage_context(self) -> dict:
        ctx = getattr(self, "_usage_ctx", None)
        if ctx is None:
            return {}
        return dict(getattr(ctx, "data", None) or {})

    @staticmethod
    def _extract_usage_metadata(response_or_dict) -> dict:
        """
        Extracts exact token counts from either a google-genai SDK response object
        (`response.usage_metadata`) or a raw Gemini REST JSON dict (`data['usageMetadata']`).
        Captures modality-level breakdown (`IMAGE`, `AUDIO`, `TEXT`) from `prompt_tokens_details`.
        """
        out = {
            "prompt_tokens": 0,
            "text_tokens": 0,
            "image_tokens": 0,
            "audio_tokens": 0,
            "thoughts_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
        }
        if response_or_dict is None:
            return out

        meta = None
        if isinstance(response_or_dict, dict):
            meta = (
                response_or_dict.get("usageMetadata")
                or response_or_dict.get("usage_metadata")
                or response_or_dict.get("usage")
                or (response_or_dict if any(k in response_or_dict for k in ("promptTokenCount", "prompt_token_count", "totalTokenCount", "total_token_count", "total_tokens")) else None)
            )
        else:
            meta = getattr(response_or_dict, "usage_metadata", None) or getattr(response_or_dict, "usage", None)

        if meta is None:
            return out

        def _get_int(obj, *keys):
            for k in keys:
                val = obj.get(k) if isinstance(obj, dict) else getattr(obj, k, None)
                if val is not None:
                    try:
                        return max(0, int(val))
                    except Exception:
                        pass
            return 0

        out["prompt_tokens"] = _get_int(
            meta, "prompt_token_count", "promptTokenCount", "total_input_tokens", "totalInputTokens", "input_tokens", "inputTokens"
        )
        out["output_tokens"] = _get_int(
            meta, "candidates_token_count", "candidatesTokenCount", "total_output_tokens", "totalOutputTokens", "output_tokens", "outputTokens"
        )
        out["thoughts_tokens"] = _get_int(
            meta, "thoughts_token_count", "thoughtsTokenCount", "total_thought_tokens", "totalThoughtTokens", "reasoning_tokens", "reasoningTokens"
        )
        out["total_tokens"] = _get_int(meta, "total_token_count", "totalTokenCount", "total_tokens", "totalTokens")

        details = (
            (
                meta.get("prompt_tokens_details")
                or meta.get("promptTokensDetails")
                or meta.get("input_tokens_by_modality")
                or meta.get("inputTokensByModality")
            )
            if isinstance(meta, dict)
            else (
                getattr(meta, "prompt_tokens_details", None)
                or getattr(meta, "promptTokensDetails", None)
                or getattr(meta, "input_tokens_by_modality", None)
                or getattr(meta, "inputTokensByModality", None)
            )
        )
        if isinstance(details, (list, tuple)):
            for item in details:
                mod = item.get("modality") if isinstance(item, dict) else getattr(item, "modality", None)
                tok = _get_int(item, "tokens", "token_count", "tokenCount")
                mod_str = str(mod or "").upper()
                if "IMAGE" in mod_str:
                    out["image_tokens"] += tok
                elif "AUDIO" in mod_str:
                    out["audio_tokens"] += tok
                elif "TEXT" in mod_str:
                    out["text_tokens"] += tok

        if out["text_tokens"] == 0 and out["prompt_tokens"] > (out["image_tokens"] + out["audio_tokens"]):
            out["text_tokens"] = out["prompt_tokens"] - out["image_tokens"] - out["audio_tokens"]
        if out["total_tokens"] == 0:
            out["total_tokens"] = out["prompt_tokens"] + out["thoughts_tokens"] + out["output_tokens"]
        return out

    @classmethod
    def _extract_media_summary_from_text(
        cls,
        raw_text: str,
        is_audio: bool = False,
        is_image: bool = False,
        is_video: bool = False,
    ) -> str:
        """
        Extracts the clean audio transcript, visual analysis, or video analysis from a model's raw
        response so it is persisted in token_usage_logs and shown directly in Admin WhatsApp cards.
        """
        if not (is_audio or is_image or is_video):
            return ""
        txt = str(raw_text or "").strip()
        if not txt:
            return ""

        def _clean(val: str) -> str:
            return " ".join(str(val or "").split()).strip()[:1500]

        if is_video:
            try:
                val, _ = cls.extract_bracket_tag(txt, "VIDEO_ANALYSIS")
                if val:
                    return _clean(val)
            except Exception:
                pass

        if is_image:
            try:
                val, _ = cls.extract_bracket_tag(txt, "VISUAL_ANALYSIS")
                if val:
                    return _clean(val)
            except Exception:
                pass
            if txt.startswith("{") or '"description"' in txt:
                try:
                    import json as _json
                    m_j = re.search(r"\{.*\}", txt, re.DOTALL)
                    if m_j:
                        obj = _json.loads(m_j.group(0))
                        if isinstance(obj, dict) and obj.get("description"):
                            desc_s = str(obj.get("description") or "").strip()
                            act_s = str(obj.get("action") or "").strip()
                            emo_s = str(obj.get("emoji") or "").strip()
                            rep_s = str(obj.get("reply") or "").strip()
                            tail = []
                            if emo_s and "react" in act_s:
                                tail.append(f"React {emo_s}")
                            if rep_s and "reply" in act_s:
                                tail.append(f'Reply "{rep_s}"')
                            if not tail and act_s == "ignore":
                                tail.append("Silent")
                            suffix = f" ({' + '.join(tail)})" if tail else ""
                            return _clean(f"{desc_s}{suffix}")
                except Exception:
                    pass

        if is_audio:
            try:
                val, _ = cls.extract_bracket_tag(txt, "TRANSCRIPT")
                if val:
                    return _clean(val)
            except Exception:
                pass
            m_tr = re.search(r"(?im)^\*{0,2}TRANSCRIPT\*{0,2}\s*:\s*(.+)$", txt)
            if m_tr:
                tr_val = m_tr.group(1).strip().strip("\"'")
                if tr_val:
                    return _clean(tr_val)

        # If a media analysis call generated a PDF directly, extract its structured body
        try:
            pdf_val, _ = cls.extract_bracket_tag(txt, "CREATE_PDF")
            if pdf_val:
                if "|" in pdf_val:
                    _, pdf_body = pdf_val.split("|", 1)
                    if pdf_body.strip():
                        return _clean(pdf_body)
                return _clean(pdf_val)
        except Exception:
            pass

        # Fallback: clean output itself (covers describe_owner_image, describe_image, wants_full_detail, YouTube follow-ups)
        stripped = txt
        for tag in ("VISUAL_ANALYSIS", "VIDEO_ANALYSIS", "TRANSCRIPT", "GENERATE_IMAGE", "CROSS_CHAT_SEND", "ALERT_REPLY", "QUOTE_REPLY"):
            try:
                _, span = cls.extract_bracket_tag(stripped, tag)
                if span:
                    stripped = stripped.replace(span, " ")
            except Exception:
                pass
        stripped = re.sub(
            r"\[(?:IGNORE|FESTIVE_SILENT|SILENT_ALARM|PERSONAL_ALARM|GAME_MANUAL_HOLD|GAME_EXCUSE|GENERAL_EXCUSE)\]",
            " ",
            stripped,
            flags=re.IGNORECASE,
        )
        cleaned = _clean(stripped)
        return cleaned

    def _record_token_usage(
        self,
        response_or_dict,
        model_name: str,
        key_num: int = 0,
        latency_ms: int = 0,
        category: str = "",
        chat_name: str = "",
        sender: str = "",
        is_group=None,
        media_info: str = "",
        has_image: bool = False,
        has_audio: bool = False,
        has_video: bool = False,
        is_owner_media=None,
        content_summary: str = "",
    ):
        """
        Records exact per-call Gemini token usage to SQLite, prints telemetry, fires live monitor hook,
        and queues a crisp Admin WhatsApp report card (with transcript / visual / video analysis)
        for every Image, Audio/VN, or Video analysis!
        """
        try:
            u = self._extract_usage_metadata(response_or_dict)
            if u["total_tokens"] <= 0 and u["prompt_tokens"] <= 0 and u["output_tokens"] <= 0:
                return None

            ctx = self._get_usage_context()
            final_chat = str(chat_name or ctx.get("chat_name") or "").strip()
            final_sender = str(sender or ctx.get("sender") or "").strip()
            final_is_group = bool(ctx.get("is_group", False)) if is_group is None else bool(is_group)
            final_media_info = str(media_info or ctx.get("media_info") or "").strip()
            owner_flag = bool(ctx.get("is_owner_media", False)) if is_owner_media is None else bool(is_owner_media)

            is_img_call = bool(has_image or u["image_tokens"] > 0)
            is_aud_call = bool(has_audio or u["audio_tokens"] > 0)
            is_vid_call = bool(has_video or str(category or "").strip() in ("video_analysis", "owner_video_analysis"))
            final_cat = str(category or "").strip()
            if not final_cat:
                if is_aud_call:
                    final_cat = "owner_audio_analysis" if owner_flag else "audio_analysis"
                elif is_vid_call:
                    final_cat = "owner_video_analysis" if owner_flag else "video_analysis"
                elif is_img_call:
                    final_cat = "owner_image_analysis" if owner_flag else "image_analysis"
                else:
                    final_cat = "text_reply"

            # Pure ASR models (gemini-transcribe-1 / gemini-3.5-transcribe) receive audio-only input;
            # if the API omits prompt_tokens_details, all prompt_tokens belong to AUDIO.
            if (
                is_aud_call
                and not is_img_call
                and u["audio_tokens"] == 0
                and u["prompt_tokens"] > 0
                and "transcribe" in str(model_name or "").lower()
            ):
                u["audio_tokens"] = u["prompt_tokens"]
                u["text_tokens"] = 0

            clean_summary = " ".join(str(content_summary or "").split()).strip()[:1500]

            now_ts = time.time()
            db_ref = getattr(self.history, "db", None)
            if db_ref is not None and hasattr(db_ref, "log_token_usage"):
                db_ref.log_token_usage(
                    category=final_cat,
                    chat_name=final_chat,
                    sender=final_sender,
                    is_group=final_is_group,
                    model=model_name,
                    key_num=int(key_num or 0),
                    prompt_tokens=u["prompt_tokens"],
                    text_tokens=u["text_tokens"],
                    image_tokens=u["image_tokens"],
                    audio_tokens=u["audio_tokens"],
                    thoughts_tokens=u["thoughts_tokens"],
                    output_tokens=u["output_tokens"],
                    total_tokens=u["total_tokens"],
                    latency_ms=int(latency_ms or 0),
                    media_info=final_media_info,
                    content_summary=clean_summary,
                    created_at=now_ts,
                )

            lat_s = float(latency_ms or 0) / 1000.0
            where_label = f"{final_sender or 'Unknown'} @ {final_chat or '-'}" if final_chat else (final_sender or "System")
            print(
                f"   📊 [Tokens | {final_cat} | {model_name} K#{int(key_num or 0)} | {lat_s:.1f}s] "
                f"img={u['image_tokens']:,}, aud={u['audio_tokens']:,}, txt={u['text_tokens']:,}, "
                f"think={u['thoughts_tokens']:,}, out={u['output_tokens']:,} -> TOTAL={u['total_tokens']:,} ({where_label})"
            )

            entry = {
                "created_at": now_ts,
                "category": final_cat,
                "chat_name": final_chat,
                "sender": final_sender,
                "is_group": final_is_group,
                "model": model_name,
                "key_num": int(key_num or 0),
                "latency_ms": int(latency_ms or 0),
                "media_info": final_media_info,
                "content_summary": clean_summary,
                **u,
            }

            if callable(self.on_token_usage):
                try:
                    self.on_token_usage(entry)
                except Exception:
                    pass

            # --- AUTOMATIC ADMIN REPORT FOR IMAGE, STICKER, AUDIO/VN & VIDEO ANALYSIS ---
            # Never fire a duplicate card on cached_image_followup or auxiliary audio_cues_emotion helper.
            is_suppressed_subcall = final_cat in ("cached_image_followup", "audio_cues_emotion")
            is_media_report = (not is_suppressed_subcall) and (
                final_cat in (
                    "image_analysis", "owner_image_analysis",
                    "sticker_analysis", "owner_sticker_analysis",
                    "audio_analysis", "owner_audio_analysis",
                    "video_analysis", "owner_video_analysis",
                ) or u["image_tokens"] > 0 or u["audio_tokens"] > 0 or is_vid_call
            )
            media_cards_enabled = False
            if is_media_report:
                try:
                    media_cards_enabled = bool(
                        Config.get_bot_settings(db=db_ref).get("media_token_cards_enabled", False)
                    )
                except Exception:
                    media_cards_enabled = False
            if is_media_report and media_cards_enabled:
                try:
                    from admin_notifier import AdminNotifier
                    wat_str = (
                        db_ref.format_wat_time(now_ts, include_date=True)
                        if (db_ref is not None and hasattr(db_ref, "format_wat_time"))
                        else datetime.fromtimestamp(now_ts).strftime("%d %b %Y, %I:%M:%S %p")
                    )
                    is_audio_card = ("audio" in final_cat or u["audio_tokens"] > 0)
                    is_video_card = (not is_audio_card) and ("video" in final_cat or is_vid_call)
                    is_sticker_card = (not is_audio_card) and (not is_video_card) and ("sticker" in final_cat)
                    if is_audio_card:
                        header = "🎙️ *VOICE NOTE TOKEN USAGE*" + (" *(Your Outgoing VN)*" if owner_flag else "")
                    elif is_video_card:
                        header = "🎬 *VIDEO ANALYSIS TOKEN USAGE*" + (" *(Your Outgoing Video)*" if owner_flag else "")
                    elif is_sticker_card:
                        header = "🎭 *STICKER ANALYSIS TOKEN USAGE*" + (" *(Your Outgoing Sticker)*" if owner_flag else "")
                    else:
                        header = "🖼️ *IMAGE ANALYSIS TOKEN USAGE*" + (" *(Your Outgoing Photo)*" if owner_flag else "")

                    scope_tag = "Group" if final_is_group else "DM"
                    chat_display = f"{final_chat} ({scope_tag})" if final_chat else scope_tag
                    sender_display = "You (Manual)" if owner_flag else (final_sender or final_chat or "Unknown")

                    card_lines = [
                        header,
                        f"🕒 *Time:* {wat_str}",
                        f"👤 *Sender:* {sender_display}",
                        f"💬 *Chat:* {chat_display}",
                    ]
                    if final_media_info:
                        card_lines.append(f"🎞️ *Media:* {final_media_info}")
                    card_lines.append(f"🤖 *Model:* `{model_name}` (Key #{int(key_num or 0)}) · {lat_s:.1f}s")

                    if clean_summary:
                        clip = clean_summary if len(clean_summary) <= 1000 else (clean_summary[:997] + "...")
                        if is_audio_card:
                            if " | Delivery: " in clip:
                                tr_part, del_part = clip.split(" | Delivery: ", 1)
                                card_lines.append(f'📝 *Transcript:* "{tr_part}"')
                                card_lines.append(f"🎭 *Vocal Delivery:* {del_part}")
                            else:
                                card_lines.append(f'📝 *Transcript:* "{clip}"')
                        elif is_video_card:
                            card_lines.append(f"🎬 *Video Analysis:* {clip}")
                        elif is_sticker_card:
                            card_lines.append(f"🎭 *Sticker Seen:* {clip}")
                        else:
                            card_lines.append(f"🔎 *Visual Analysis:* {clip}")

                    tok_bits = []
                    combined_shown = False
                    if u["image_tokens"] > 0:
                        tok_label = "Video Frame Tokens" if is_video_card else "Image Tokens"
                        tok_bits.append(f"• {tok_label}: *{u['image_tokens']:,}*")
                    elif ("image" in final_cat or "sticker" in final_cat) and u["prompt_tokens"] > 0:
                        tok_bits.append(f"• Prompt Tokens (Visual+Text): *{u['prompt_tokens']:,}*")
                        combined_shown = True
                    if u["audio_tokens"] > 0:
                        tok_bits.append(f"• Audio Tokens: *{u['audio_tokens']:,}*")
                    elif "audio" in final_cat and u["prompt_tokens"] > 0:
                        tok_bits.append(f"• Prompt Tokens (Audio+Text): *{u['prompt_tokens']:,}*")
                        combined_shown = True
                    if is_video_card and not combined_shown and u["image_tokens"] == 0 and u["audio_tokens"] == 0 and u["prompt_tokens"] > 0:
                        tok_bits.append(f"• Video+Prompt Tokens: *{u['prompt_tokens']:,}*")
                        combined_shown = True
                    if u["text_tokens"] > 0 and not combined_shown:
                        tok_bits.append(f"• Prompt/Text Tokens: {u['text_tokens']:,}")
                    if u["thoughts_tokens"] > 0:
                        tok_bits.append(f"• Thinking Tokens: {u['thoughts_tokens']:,}")
                    tok_bits.append(f"• Output Tokens: {u['output_tokens']:,}")
                    tok_bits.append(f"• *Total This Call:* *{u['total_tokens']:,} tokens*")
                    card_lines.append("🔢 *Exact Token Breakdown:*\n" + "\n".join(tok_bits))

                    if db_ref is not None and hasattr(db_ref, "get_token_usage_summary"):
                        today_t = db_ref.get_token_usage_summary(limit_recent=1).get("today") or {}
                        img_today_disp = int(today_t.get("image_tokens", 0) or 0) or int(today_t.get("image_analysis_total_tokens", 0) or 0)
                        aud_today_disp = int(today_t.get("audio_tokens", 0) or 0) or int(today_t.get("audio_analysis_total_tokens", 0) or 0)
                        vid_calls_today = int(today_t.get("video_calls", 0) or 0)
                        vid_tok_today = int(today_t.get("video_tokens", 0) or 0) or int(today_t.get("video_analysis_total_tokens", 0) or 0)
                        vid_part = f" | Vid {vid_tok_today:,} ({vid_calls_today}x)" if vid_calls_today > 0 else ""
                        card_lines.append(
                            f"📈 *Today (WAT):* Img {img_today_disp:,} ({today_t.get('image_calls', 0)}x) | "
                            f"Audio {aud_today_disp:,} ({today_t.get('audio_calls', 0)}x){vid_part} | "
                            f"All {today_t.get('total_tokens', 0):,}"
                        )
                    card_lines.append("📄 _Reply *udo tokens* anytime for full PDF report_")
                    AdminNotifier.queue_notification("\n".join(card_lines))
                except Exception as adm_err:
                    print(f"   ⚠️ [Tokens Admin Alert] Note: {adm_err}")

            return entry
        except Exception as rec_err:
            print(f"   ⚠️ [Tokens] Record note: {rec_err}")
            return None

    def describe_owner_image(self, pil_img, caption: str = "", chat_name: str = "") -> str:
        """
        Exhaustively analyzes a photo/screenshot that Daniel manually sent so Udo can answer
        accurately when the recipient talks about it later (capturing every visible text, price,
        name, person, object, and scene detail without summarizing).
        Uses fast, low-token vision lanes (Gemma 4 -> Flash-Lite lifeboat -> Main fallback)
        so owner photos finish in ~2s (~1,300 tokens) instead of spawning an 8,500-token
        Antigravity sandbox or stalling 150s.
        """
        if pil_img is None:
            return ""

        img_for_vision = pil_img
        try:
            if hasattr(pil_img, "size") and hasattr(pil_img, "copy"):
                w, h = pil_img.size
                if max(w, h) > 1024:
                    img_copy = pil_img.copy()
                    img_copy.thumbnail((1024, 1024))
                    img_for_vision = img_copy
        except Exception:
            img_for_vision = pil_img

        ocr_text = ""
        try:
            import media_extractor
            ocr_text = (media_extractor.extract_image_ocr(pil_img) or "").strip()
        except Exception:
            ocr_text = ""

        cap_line = f"Owner's caption: \"{caption}\"\n" if caption else ""
        ocr_line = f"Local OCR detected text:\n{ocr_text[:1200]}\n" if ocr_text else ""
        prompt = (
            "Daniel (the WhatsApp owner) just manually sent this image in a chat.\n"
            f"Chat: {chat_name or 'Unknown'}\n"
            f"{cap_line}{ocr_line}"
            "Write a COMPLETE, factual visual breakdown of EVERYTHING in this image so Daniel's assistant knows every detail if the recipient replies about it.\n"
            "- Screenshot/UI/receipt/chat/eFootball squad: capture EVERY readable heading, name, player/card, number, price, date, button, username, and message accurately.\n"
            "- Real-world photo/scene: describe setting, people (appearance, pose, clothing, expression), key objects, colors, signs/labels, and context.\n"
            "- Output plain concise factual prose (no intro filler or markdown fences). Do NOT omit key details."
        )
        desc = ""
        try:
            # 1. Gemma 4 (fast free vision offload, 0 flagship burn)
            res = self._generate_gemma_fallback(
                prompt,
                image_data=img_for_vision,
                long_output=False,
                deep_work=False,
                category="owner_image_analysis",
                reason="owner_image",
            )
            # 2. Flash-Lite Lifeboat (~1.5-2s, ~1,300 tok, 90 RPM free across 6 keys, 0 flagship burn, no 5.5k-tok sandbox bloat!)
            if not res:
                res = self._generate_emergency_lifeboat(
                    prompt,
                    image_data=img_for_vision,
                    long_output=False,
                    deep_work=False,
                    category="owner_image_analysis",
                )
            # 3. Last resort: main Gemini lane
            if not res:
                res = self._safe_generate(
                    prompt,
                    image_data=img_for_vision,
                    use_search=False,
                    long_output=False,
                    deep_work=False,
                    category="owner_image_analysis",
                )
            if res and str(res).strip():
                desc = re.sub(r"\s+", " ", str(res)).strip()
        except Exception as e:
            print(f"   ⚠️ [Owner Photo Analysis] Vision error in '{chat_name}': {e}")

        if not desc and ocr_text:
            clean_ocr = re.sub(r"\s+", " ", ocr_text).strip()
            desc = f"Text visible in image: {clean_ocr}"
        return desc[:2000]

    def analyze_inbound_image_for_memory(
        self,
        pil_img,
        caption: str = "",
        chat_name: str = "",
        sender: str = "",
        is_group: bool = False,
    ) -> str:
        """
        Analyzes an incoming image for chat context/memory while auto-replies are paused.
        Strictly uses Gemma 4 -> Flash-Lite lifeboat -> local OCR (ZERO flagship reply-quota calls).
        """
        if pil_img is None:
            return ""

        img_for_vision = pil_img
        try:
            if hasattr(pil_img, "size") and hasattr(pil_img, "copy"):
                w, h = pil_img.size
                if max(w, h) > 1024:
                    img_copy = pil_img.copy()
                    img_copy.thumbnail((1024, 1024))
                    img_for_vision = img_copy
        except Exception:
            img_for_vision = pil_img

        ocr_text = ""
        try:
            import media_extractor
            ocr_text = (media_extractor.extract_image_ocr(pil_img) or "").strip()
        except Exception:
            ocr_text = ""

        clean_cap = re.sub(r"\[(?:image|photo)\s+attached\]", "", str(caption or ""), flags=re.IGNORECASE).strip()
        cap_line = f'Sender caption: "{clean_cap}"\n' if clean_cap else ""
        ocr_line = f"Local OCR detected text:\n{ocr_text[:1200]}\n" if ocr_text else ""
        scope_lbl = "group chat" if is_group else "DM"
        prompt = (
            f"{sender or 'Someone'} just sent this image in a WhatsApp {scope_lbl} ({chat_name or 'Unknown'}).\n"
            f"{cap_line}{ocr_line}"
            "Write a concise, factual visual breakdown of EVERYTHING important in this image so it is saved in chat memory:\n"
            "- Screenshot/UI/receipt/chat/eFootball squad: capture readable headings, names, player/card details, numbers, prices, dates, and messages accurately.\n"
            "- Photo/meme/scene: describe setting, people, expressions, key objects, visible text, and any obvious joke, punchline, or flaw.\n"
            "- Output plain factual prose (no intro filler or markdown fences)."
        )
        desc = ""
        try:
            res = self._generate_gemma_fallback(
                prompt,
                image_data=img_for_vision,
                long_output=False,
                deep_work=False,
                category="image_analysis",
                reason="paused_image_analysis",
            )
            if not res:
                res = self._generate_emergency_lifeboat(
                    prompt,
                    image_data=img_for_vision,
                    long_output=False,
                    deep_work=False,
                    category="image_analysis",
                )
            if res and str(res).strip():
                desc = re.sub(r"\s+", " ", str(res)).strip()
        except Exception as e:
            print(f"   ⚠️ [Image Analysis] Error in '{chat_name}': {e}")

        if not desc and ocr_text:
            clean_ocr = re.sub(r"\s+", " ", ocr_text).strip()
            desc = f"Text visible in image: {clean_ocr}"
        desc = desc[:1800]
        if chat_name:
            try:
                self.set_last_image(chat_name, pil_img, sender=sender, is_owner=False)
            except Exception:
                pass
            if desc:
                try:
                    self.set_image_analysis(chat_name, desc, sender=sender)
                except Exception:
                    pass
                try:
                    self.history.save_chat(chat_name, "System", f"[Image Analysis ({sender or 'Unknown'})]: {desc}")
                except Exception:
                    pass
        return desc

    @staticmethod
    def prepare_visual_image(image_source, max_frame_side: int = 384):
        """
        Loads/normalizes any image or WhatsApp WebP sticker (static OR animated) into a clean
        RGB PIL Image ready for vision models:
        - Transparent stickers (RGBA/LA/P) are composited onto light-neutral #E8ECEF so BOTH
          black sticker text and white-outlined meme text stay 100% legible.
        - Animated WebP stickers extract up to 3 representative frames (start, middle, end)
          stitched horizontally into a compact storyboard so the vision model sees the motion.
        """
        if image_source is None:
            return None
        try:
            from PIL import Image
        except Exception:
            return image_source if not isinstance(image_source, str) else None

        opened_here = False
        im = None
        try:
            if isinstance(image_source, str):
                if not os.path.exists(image_source):
                    return None
                im = Image.open(image_source)
                opened_here = True
            else:
                im = image_source

            def _to_clean_rgb(frame_img):
                has_alpha = (
                    frame_img.mode in ("RGBA", "LA")
                    or (frame_img.mode == "P" and "transparency" in (frame_img.info or {}))
                )
                if has_alpha:
                    rgba = frame_img.convert("RGBA")
                    bg = Image.new("RGBA", rgba.size, (232, 236, 239, 255))
                    return Image.alpha_composite(bg, rgba).convert("RGB")
                if frame_img.mode != "RGB":
                    return frame_img.convert("RGB")
                return frame_img.copy()

            n_frames = int(getattr(im, "n_frames", 1) or 1)
            is_anim = bool(getattr(im, "is_animated", False)) and n_frames > 1
            if is_anim:
                indices = [0, n_frames // 2, n_frames - 1] if n_frames >= 3 else [0, n_frames - 1]
                seen_idx = []
                for idx in indices:
                    if idx not in seen_idx:
                        seen_idx.append(idx)
                frames = []
                for idx in seen_idx:
                    try:
                        im.seek(idx)
                        fr = _to_clean_rgb(im)
                        fr.thumbnail((max_frame_side, max_frame_side))
                        frames.append(fr)
                    except Exception:
                        continue
                if len(frames) >= 2:
                    gap = 6
                    total_w = sum(f.width for f in frames) + gap * (len(frames) - 1)
                    max_h = max(f.height for f in frames)
                    strip = Image.new("RGB", (total_w, max_h), (232, 236, 239))
                    x = 0
                    for f in frames:
                        y = (max_h - f.height) // 2
                        strip.paste(f, (x, y))
                        x += f.width + gap
                    return strip
                if frames:
                    return frames[0]

            im.load()
            return _to_clean_rgb(im)
        except Exception as e:
            print(f"   ⚠️ [Visual Prep] Could not normalize image/sticker: {e}")
            return None
        finally:
            if opened_here and im is not None:
                try:
                    im.close()
                except Exception:
                    pass

    def analyze_sticker_and_decide(
        self,
        pil_img,
        chat_name: str,
        sender: str,
        quote_text: str = "",
        is_group: bool = False,
        is_admin: bool = False,
        is_animated: bool = False,
    ) -> dict:
        """
        Actually SEES a WhatsApp sticker (static or animated storyboard) using Gemma 4 vision
        (0 flagship Gemini quota burned!), reads any text written on it, understands the meme/emotion
        against recent chat context, saves it to visual memory, and picks the genuinely right
        reaction emoji and/or short human reply (never blindly slapping ❤️ on crying/roast stickers!).
        """
        import json as _json

        fallback = {"description": "", "action": "ignore", "emoji": "", "reply": ""}
        clean_img = self.prepare_visual_image(pil_img)
        if clean_img is None:
            return fallback

        recent_hist = ""
        try:
            recent_hist = self.history.get_formatted_history(chat_name, limit=10) or ""
        except Exception:
            recent_hist = ""

        # Check chat-specific language preference (no_pidgin_chats / vibe_style / per-contact rule)
        lang_hint = "Default to clean casual English (ZERO heavy Pidgin; ignore minor Pidgin hints in history)."
        try:
            db_ref = getattr(self.history, "db", None)
            if db_ref is not None and hasattr(db_ref, "get_bot_settings"):
                bs = db_ref.get_bot_settings()
                no_pidgin = [str(x).strip().lower() for x in (bs.get("no_pidgin_chats") or []) if str(x).strip()]
                c_low = str(chat_name or "").lower()
                s_low = str(sender or "").lower()
                cr = (
                    db_ref.get_contact_rule(name=chat_name) or db_ref.get_contact_rule(name=sender)
                    if hasattr(db_ref, "get_contact_rule")
                    else None
                )
                cr_strict = bool(cr and (cr.get("no_pidgin") or cr.get("mode") == "formal_elder"))
                if cr_strict or any(np in c_low or np in s_low for np in no_pidgin) or bs.get("vibe_style") in ("casual_english", "pure_english"):
                    lang_hint = "STRICT ENGLISH ONLY (ZERO Pidgin words in this chat)."
        except Exception:
            pass

        anim_note = (
            "NOTE: This is an ANIMATED sticker shown as a 3-frame storyboard (start -> middle -> end)."
            if is_animated
            else "NOTE: This is a static WhatsApp sticker."
        )
        quote_line = f'Replying to message: "{quote_text}"\n' if quote_text else ""
        admin_note = (
            "- NOTE: This is a direct test DM from Daniel (the admin) — prefer `react`, `reply`, or `react_and_reply` over `ignore` unless the image is completely blank/corrupted.\n"
            if is_admin
            else ""
        )
        prompt = (
            "You are Daniel (a chill Nigerian university guy) on WhatsApp.\n"
            f"Chat: {chat_name} ({'Group' if is_group else 'DM'}) | Sender: {sender}\n"
            f"{anim_note}\n"
            f"{quote_line}"
            f"Recent chat history:\n{recent_hist[-1800:] or '(empty)'}\n\n"
            "Look carefully at the attached sticker image (read ANY text printed on it, notice the exact meme, facial expression, gesture, and vibe in the context of the chat above).\n"
            "Then decide the most NATURAL human WhatsApp response for Daniel:\n"
            "- **action**: pick ONE of:\n"
            "  * `react` — send ONE emoji reaction that genuinely matches the sticker (best for casual meme/reaction stickers).\n"
            "  * `reply` — send a super short casual reply (2–10 words) when the sticker has text/a joke/question/roast/dramatic banter worth answering.\n"
            "  * `react_and_reply` — BOTH react with a matching emoji AND send a short 2–8 word banter reply (great for funny/dramatic clapback stickers!).\n"
            "  * `ignore` — stay silent if it's just a dead-end closing sticker and replying would feel forced, OR if it is a holiday/festive greeting sticker.\n"
            "  * Holiday/festive greeting stickers (Merry Christmas, Happy Xmas, Season's Greetings, Happy New Year, Happy Holidays, Happy Easter, Eid Mubarak, Happy Birthday, etc.) MUST ALWAYS use action=\"ignore\", emoji=\"\", reply=\"\" — NEVER react with 👍 or reply.\n"
            "  * If recent chat history shows the sender just sent an unanswered holiday/festive greeting (e.g. Merry Christmas, Happy New Year, Season's Greetings, Happy Birthday) and Daniel (Me) has NOT replied yet, ALWAYS output action=\"ignore\", emoji=\"\", reply=\"\" — NEVER react to a follow-up sticker while their holiday wish is unanswered.\n"
            f"{admin_note}"
            "- **EMOJI RULES (CRITICAL!):**\n"
            "  * **NEVER** put ❤️ on a crying, screaming, angry, roasting, dramatic, sarcastic, side-eye, shocked, or meme sticker! ❤️ is ONLY for genuinely affectionate/love/wholesome/thank-you stickers.\n"
            "  * Match the real vibe: dramatic crying/funny/roast -> 😂 or 😭 or 💀; side-eye/skeptical/shade -> 🤨 or 👀 or 😂; shocked -> 😳 or 💀; thanks/respect -> 🙏 or 👍; sweet/wholesome -> ❤️.\n"
            "- **REPLY RULES (if action includes reply):**\n"
            f"  * {lang_hint}\n"
            "  * Short human text (2–10 words max), normal capitals and punctuation with correct contractions (I'm, don't). NEVER use 'lol', 'lmao', 'lmfao', or 'rofl'.\n"
            "  * Do NOT be a yes-man or describe the sticker robotically ('Haha nice crying sticker!'). Play along naturally like a real friend (e.g. for a dramatic crying sticker after calling them dramatic: 'see drama', 'you just proved my point', 'calm down').\n\n"
            "Output ONLY valid compact JSON (no markdown fences, no commentary):\n"
            '{"description": "factual description of sticker + any exact text on it", "action": "react|reply|react_and_reply|ignore", "emoji": "😂", "reply": ""}'
        )

        raw = ""
        try:
            # 1. Gemma 4 Vision (0 flagship Gemini burn) — only if Gemma may write replies
            if getattr(Config, "REPLY_GEMMA_FALLBACK", False):
                raw = self._generate_gemma_fallback(
                    prompt,
                    image_data=clean_img,
                    long_output=False,
                    deep_work=False,
                    category="sticker_analysis",
                    reason="sticker",
                )
            # 2. Fast Flash-Lite Lifeboat (~1-3s, 90 RPM free across 6 keys, 0 flagship burn — never stall 45s in remote sandbox!)
            if not raw:
                raw = self._generate_emergency_lifeboat(
                    prompt,
                    image_data=clean_img,
                    long_output=False,
                    deep_work=False,
                    category="sticker_analysis",
                )
            # 3. Last resort: main fast Flash lane
            if not raw:
                raw = self._safe_generate(
                    prompt,
                    image_data=clean_img,
                    use_search=False,
                    long_output=False,
                    deep_work=False,
                    category="sticker_analysis",
                )
        except Exception as e:
            print(f"   ⚠️ [Sticker Analysis] Vision error in '{chat_name}': {e}")

        if not raw or not str(raw).strip():
            return fallback

        txt = str(raw).strip()
        # Strip optional markdown JSON code fences
        txt_unfenced = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE).strip()
        parsed = None
        for candidate in (txt_unfenced, txt):
            if parsed is not None:
                break
            try:
                parsed = _json.loads(candidate)
                if isinstance(parsed, dict):
                    break
                parsed = None
            except Exception:
                pass
            for pat in (r"\{[^{}]*\}", r"\{.*\}"):
                m_json = re.search(pat, candidate, re.DOTALL)
                if not m_json:
                    continue
                try:
                    obj = _json.loads(m_json.group(0))
                    if isinstance(obj, dict):
                        parsed = obj
                        break
                except Exception:
                    continue

        if not isinstance(parsed, dict):
            return fallback

        desc = re.sub(r"\s+", " ", str(parsed.get("description") or "")).strip()[:400]
        action = str(parsed.get("action") or "react").strip().lower()
        if action not in ("react", "reply", "react_and_reply", "ignore"):
            action = "react"
        emoji = str(parsed.get("emoji") or "").strip()[:8]
        reply = str(parsed.get("reply") or "").strip()
        if reply:
            reply = self._strip_forbidden_slang(reply).strip()
            if reply.upper() in ("[IGNORE]", "IGNORE", "NONE", "NULL"):
                reply = ""

        # Hard anti-blind-heart guardrail: never allow ❤️ on crying/dramatic/roast/angry/sarcastic stickers!
        bad_heart_mood = re.search(
            r"\b(?:cry|crying|scream|screaming|dramatic|angry|mad|annoyed|side[\s-]?eye|roast|sarcas|mock|"
            r"disgust|shock|eyeroll|eye[\s-]?roll|slap|fight|skull|dead|cringe|clown|pain|suffering|tears|tantrum)\b",
            desc.lower(),
        )
        if emoji in ("❤️", "❤", "♥️", "😍", "🥰") and bad_heart_mood:
            emoji = "😂"

        # Hard festive/holiday greeting sticker ignore (never react 👍 or reply on Merry Christmas etc.)
        if (not is_admin) and desc and re.search(
            r"\b(?:merry\s+(?:christmas|xmas)|happy\s+(?:christmas|xmas|new\s+year|holidays?|boxing\s+day|easter|birthday|valentine|sunday|new\s+month)|"
            r"season'?s?\s+greetings|compliments\s+of\s+the\s+season|feliz\s+navidad|eid\s+mubarak|"
            r"christmas\s+(?:greeting|wish|card|blessings?)|holiday\s+(?:greeting|wish|card))\b",
            desc,
            re.IGNORECASE,
        ):
            action = "ignore"
            emoji = ""
            reply = ""

        if is_admin and desc and action == "ignore":
            action = "react"
        if action in ("react", "react_and_reply") and not emoji:
            emoji = "😂" if bad_heart_mood else "👍"
        if action == "reply" and not reply:
            action = "react" if emoji else "ignore"
        if action == "react_and_reply" and not reply:
            action = "react" if emoji else "ignore"

        # Save what the sticker actually showed into visual memory & chat history!
        if desc:
            try:
                self.set_last_image(chat_name, clean_img)
                self.set_image_analysis(chat_name, f"Sticker from {sender}: {desc}")
                self.history.save_chat(
                    chat_name,
                    "System",
                    f"[Sticker Visual ({sender})]: {desc}",
                )
            except Exception:
                pass

        return {
            "description": desc,
            "action": action,
            "emoji": emoji,
            "reply": reply,
        }

    @staticmethod
    def extract_video_storyboard_and_audio(video_path: str, max_frames: int = 8, is_gif: bool = False) -> dict:
        """
        Uses FFmpeg/FFprobe to cheaply split a WhatsApp .mp4 clip (<= 60s) into:
        1. A crisp timestamped 2-column keyframe storyboard grid (4–8 evenly spaced frames)
           for Gemma 4 Vision (0 flagship Gemini burn!).
        2. A compact mono 16kHz audio track ONLY when the clip actually contains an audio stream
           (for dedicated gemini-transcribe-1 ASR — silent clips/GIFs skip audio extraction!).
        Caller MUST remove `temp_dir` (shutil.rmtree) when finished.
        """
        import subprocess
        import tempfile
        import shutil
        import json as _json

        out = {
            "ok": False,
            "storyboard": None,
            "audio_path": "",
            "duration_sec": 0.0,
            "frame_count": 0,
            "has_audio": False,
            "temp_dir": "",
            "error": "",
        }
        if not video_path or not os.path.exists(video_path):
            out["error"] = "missing_video_file"
            return out
        ffmpeg_bin = shutil.which("ffmpeg")
        ffprobe_bin = shutil.which("ffprobe")
        if not ffmpeg_bin:
            out["error"] = "ffmpeg_not_installed"
            return out

        temp_dir = tempfile.mkdtemp(prefix="udo_vid_")
        out["temp_dir"] = temp_dir

        try:
            duration = 0.0
            has_audio = False
            if ffprobe_bin:
                try:
                    pr = subprocess.run(
                        [
                            ffprobe_bin, "-v", "error",
                            "-print_format", "json",
                            "-show_format", "-show_streams",
                            video_path,
                        ],
                        capture_output=True,
                        text=True,
                        timeout=12,
                    )
                    if pr.returncode == 0 and pr.stdout.strip():
                        meta = _json.loads(pr.stdout)
                        dur_raw = (meta.get("format") or {}).get("duration")
                        if dur_raw is not None:
                            try:
                                duration = max(0.0, float(dur_raw))
                            except Exception:
                                duration = 0.0
                        for st in (meta.get("streams") or []):
                            if str(st.get("codec_type") or "").lower() == "audio":
                                has_audio = True
                            if duration <= 0.0 and st.get("duration") is not None:
                                try:
                                    duration = max(duration, float(st.get("duration")))
                                except Exception:
                                    pass
                except Exception:
                    pass

            if duration <= 0.0:
                duration = 8.0
            out["duration_sec"] = round(duration, 2)
            out["has_audio"] = bool(has_audio and not is_gif)

            if duration <= 8.0:
                n_frames = min(4, max_frames)
            elif duration <= 24.0:
                n_frames = min(6, max_frames)
            else:
                n_frames = min(8, max_frames)

            # Evenly spaced timestamps inside [0.15s, duration - 0.25s]
            if n_frames <= 1 or duration <= 1.0:
                timestamps = [0.0]
            else:
                start_t = min(0.2, duration * 0.05)
                end_t = max(start_t, duration - min(0.35, duration * 0.06))
                step = (end_t - start_t) / float(n_frames - 1)
                timestamps = [round(start_t + i * step, 2) for i in range(n_frames)]

            from PIL import Image, ImageDraw

            extracted_frames = []
            for idx, ts_sec in enumerate(timestamps):
                frame_file = os.path.join(temp_dir, f"f_{idx:02d}.jpg")
                try:
                    fr = subprocess.run(
                        [
                            ffmpeg_bin, "-y",
                            "-ss", f"{ts_sec:.2f}",
                            "-i", video_path,
                            "-frames:v", "1",
                            "-vf", "scale=384:-2",
                            "-q:v", "3",
                            frame_file,
                        ],
                        capture_output=True,
                        timeout=12,
                    )
                    if fr.returncode == 0 and os.path.exists(frame_file) and os.path.getsize(frame_file) > 0:
                        with Image.open(frame_file) as raw_fr:
                            tile = raw_fr.convert("RGB")
                        # Draw crisp timestamp badge (e.g. '0:08') in top-left corner
                        draw = ImageDraw.Draw(tile)
                        mm = int(ts_sec) // 60
                        ss = int(ts_sec) % 60
                        badge = f"{mm}:{ss:02d}"
                        draw.rectangle([4, 4, 4 + len(badge) * 7 + 8, 20], fill=(0, 0, 0))
                        draw.text((8, 6), badge, fill=(255, 255, 255))
                        extracted_frames.append(tile)
                except Exception:
                    continue

            if not extracted_frames:
                out["error"] = "no_frames_extracted"
                return out

            # Stitch frames into a crisp 2-column chronological storyboard grid
            cols = 2 if len(extracted_frames) >= 2 else 1
            rows = (len(extracted_frames) + cols - 1) // cols
            cell_w = max(f.width for f in extracted_frames)
            cell_h = max(f.height for f in extracted_frames)
            pad = 6
            grid_w = cols * cell_w + (cols + 1) * pad
            grid_h = rows * cell_h + (rows + 1) * pad
            grid = Image.new("RGB", (grid_w, grid_h), (24, 28, 34))
            for idx, tile in enumerate(extracted_frames):
                r_i = idx // cols
                c_i = idx % cols
                x0 = pad + c_i * (cell_w + pad) + (cell_w - tile.width) // 2
                y0 = pad + r_i * (cell_h + pad) + (cell_h - tile.height) // 2
                grid.paste(tile, (x0, y0))

            out["storyboard"] = grid
            out["frame_count"] = len(extracted_frames)

            # Extract compact audio track ONLY if video has audio stream & isn't a silent GIF
            if out["has_audio"]:
                aud_ogg = os.path.join(temp_dir, "track.ogg")
                ar = subprocess.run(
                    [
                        ffmpeg_bin, "-y",
                        "-i", video_path,
                        "-vn", "-ac", "1", "-ar", "16000",
                        "-c:a", "libopus", "-b:a", "24k",
                        aud_ogg,
                    ],
                    capture_output=True,
                    timeout=20,
                )
                if ar.returncode == 0 and os.path.exists(aud_ogg) and os.path.getsize(aud_ogg) > 400:
                    out["audio_path"] = aud_ogg
                else:
                    aud_m4a = os.path.join(temp_dir, "track.m4a")
                    ar2 = subprocess.run(
                        [
                            ffmpeg_bin, "-y",
                            "-i", video_path,
                            "-vn", "-ac", "1", "-ar", "16000",
                            "-c:a", "aac", "-b:a", "32k",
                            aud_m4a,
                        ],
                        capture_output=True,
                        timeout=20,
                    )
                    if ar2.returncode == 0 and os.path.exists(aud_m4a) and os.path.getsize(aud_m4a) > 400:
                        out["audio_path"] = aud_m4a

            out["ok"] = True
            return out
        except Exception as e:
            out["error"] = f"extract_error:{str(e)[:120]}"
            return out

    def analyze_whatsapp_video(
        self,
        video_path: str,
        chat_name: str,
        sender: str,
        caption: str = "",
        is_group: bool = False,
        is_owner: bool = False,
        media_seconds: int = 0,
        is_gif: bool = False,
        allow_flagship: bool = True,
        log_tag: str = "",
    ) -> dict:
        """
        Analyzes a WhatsApp video (<= 60s / <= 16MB) with ZERO flagship Gemini burn:
        1. Extracts timestamped keyframe storyboard + audio track via FFmpeg.
        2. If audio exists -> transcribes speech via dedicated `gemini-transcribe-1` ASR lane.
        3. Sends storyboard grid (+ spoken transcript + caption) to Gemma 4 Vision (Antigravity fallback).
        4. Saves full scene+speech breakdown into `last_video_cache`, `image_analysis_cache`, and chat history.
        Returns {"ok": bool, "analysis": str, "transcript": str, "duration_sec": float, "frame_count": int, "error": str}.
        """
        import shutil

        result = {
            "ok": False,
            "analysis": "",
            "transcript": "",
            "duration_sec": float(media_seconds or 0),
            "frame_count": 0,
            "error": "",
        }
        ext = self.extract_video_storyboard_and_audio(video_path, max_frames=8, is_gif=is_gif)
        temp_dir = ext.get("temp_dir") or ""
        try:
            if not ext.get("ok") or ext.get("storyboard") is None:
                result["error"] = ext.get("error") or "video_extraction_failed"
                return result

            storyboard = ext["storyboard"]
            dur_s = float(ext.get("duration_sec") or media_seconds or 0.0)
            frame_cnt = int(ext.get("frame_count") or 0)
            vid_mb = (os.path.getsize(video_path) / (1024.0 * 1024.0)) if os.path.exists(video_path) else 0.0
            result["duration_sec"] = dur_s
            result["frame_count"] = frame_cnt

            # Lane 1: Transcribe speech ONLY if video has audio (dedicated gemini-transcribe-1 pool!)
            transcript = ""
            aud_track = ext.get("audio_path") or ""
            if aud_track and os.path.exists(aud_track) and os.path.getsize(aud_track) > 400:
                try:
                    aud_kb = os.path.getsize(aud_track) / 1024.0
                    self.set_usage_context(
                        chat_name=chat_name,
                        sender="You (Manual)" if is_owner else sender,
                        is_group=is_group,
                        media_info=f"{int(round(dur_s))}s Video Audio · {aud_kb:.1f} KB",
                        is_owner_media=is_owner,
                    )
                    recent_hist = self.history.get_formatted_history(chat_name, limit=8)
                    audit = self.transcribe_and_audit_audio(
                        aud_track,
                        recent_history=recent_hist,
                        chat_name=chat_name,
                        sender="Me" if is_owner else sender,
                    )
                    t_raw = str((audit or {}).get("transcript") or "").strip()
                    if t_raw and t_raw.lower() not in ("[unintelligible]", "unintelligible", "(silence)", "(music)"):
                        transcript = t_raw
                        result["transcript"] = transcript
                        print(f"   🎙️ [Video Audio Transcript] ({int(round(dur_s))}s): \"{transcript[:120]}\"")
                except Exception as aud_err:
                    print(f"   ⚠️ [Video Audio ASR] Skipped/failed: {aud_err}")

            # Lane 2: Analyze timestamped storyboard frames on Gemma 4 Vision (0 flagship Gemini burn!)
            kind_lbl = "GIF clip" if is_gif else "WhatsApp video"
            media_desc = f"{int(round(dur_s))}s {'GIF' if is_gif else 'Video'} ({frame_cnt} frames) · {vid_mb:.2f} MB"
            self.set_usage_context(
                chat_name=chat_name,
                sender="You (Manual)" if is_owner else sender,
                is_group=is_group,
                media_info=media_desc,
                is_owner_media=is_owner,
            )

            cap_line = f'Sender caption: "{caption}"\n' if caption else ""
            tr_line = f'Spoken audio transcript from the video: "{transcript[:1200]}"\n' if transcript else "Audio track: silent / music / no clear speech detected.\n"
            owner_note = (
                "Daniel (the WhatsApp owner) just manually sent this video in a chat."
                if is_owner
                else f"{sender} just sent this {kind_lbl} in {'group ' if is_group else 'DM '}'{chat_name}'."
            )
            prompt = (
                f"{owner_note}\n"
                f"Duration: ~{int(round(dur_s))} seconds. The attached image is a chronological {frame_cnt}-frame storyboard "
                "(read left-to-right, top-to-bottom; each tile has a timestamp badge like 0:00, 0:08, 0:16).\n"
                f"{cap_line}{tr_line}\n"
                "Write a COMPLETE, DETAILED, factual breakdown of EVERYTHING that happens in this video from start to finish:\n"
                "- Describe the progression across timestamps (opening -> middle -> climax/ending).\n"
                "- Transcribe ANY visible on-screen text, captions, scores/HUD (e.g. eFootball match score/player names/goals), memes, chat screenshots, usernames, prices, or signs accurately.\n"
                "- Describe the people/characters, expressions, actions, setting, and overall joke/vibe/point of the clip.\n"
                "- Combine what you SEE in the frames with what was SAID in the audio transcript above.\n"
                "- Output clean factual prose (no intro filler like 'Sure!', no markdown fences)."
            )

            vis_desc = ""
            cat_name = "owner_video_analysis" if is_owner else "video_analysis"
            try:
                vis_desc = self._generate_gemma_fallback(
                    prompt,
                    image_data=storyboard,
                    long_output=True,
                    deep_work=False,
                    category=cat_name,
                    reason="video",
                )
                if not vis_desc:
                    vis_desc = self._generate_emergency_lifeboat(
                        prompt,
                        image_data=storyboard,
                        long_output=True,
                        deep_work=False,
                        category=cat_name,
                    )
                if not vis_desc and allow_flagship:
                    vis_desc = self._safe_generate(
                        prompt,
                        image_data=storyboard,
                        use_search=False,
                        long_output=True,
                        deep_work=False,
                        category=cat_name,
                    )
            except Exception as vis_err:
                print(f"   ⚠️ [Video Vision] Error in '{chat_name}': {vis_err}")

            vis_clean = re.sub(r"\s+", " ", str(vis_desc or "")).strip()[:2200]
            if not vis_clean and transcript:
                vis_clean = f"Video audio transcript: {transcript}"
            if not vis_clean:
                result["error"] = "empty_video_analysis"
                return result

            full_breakdown = vis_clean
            if transcript and transcript[:40].lower() not in vis_clean.lower():
                full_breakdown = f"{vis_clean} | Spoken audio: \"{transcript[:600]}\""

            result["ok"] = True
            result["analysis"] = full_breakdown

            # Persist strictly in dedicated video RAM cache + chat history (NOT last_image_cache,
            # so generate_reply never re-attaches the storyboard image for a duplicate vision call!)
            try:
                self.set_last_video(
                    chat_name,
                    analysis=vis_clean,
                    transcript=transcript,
                    duration_sec=dur_s,
                    sender="You" if is_owner else sender,
                )
                if is_owner:
                    cap_tag = f"(Caption: {caption}) " if caption else ""
                    owner_tag = str(log_tag or "Video Sent by You").strip()
                    self.history.save_chat(
                        chat_name,
                        "Me",
                        f"[{owner_tag} {cap_tag}({int(round(dur_s))}s Analysis)]: {full_breakdown[:1400]}",
                    )
                else:
                    tag_prefix = str(log_tag or "Video Analysis").strip()
                    self.history.save_chat(
                        chat_name,
                        "System",
                        f"[{tag_prefix} ({sender}, {int(round(dur_s))}s)]: {full_breakdown[:1400]}",
                    )
            except Exception:
                pass

            print(f"   🎬 [Video Analyzed] '{chat_name}' ({int(round(dur_s))}s, {frame_cnt}f): {full_breakdown[:140]}...")
            return result
        finally:
            if temp_dir and os.path.isdir(temp_dir):
                try:
                    shutil.rmtree(temp_dir, ignore_errors=True)
                except Exception:
                    pass

    def analyze_view_once_media(
        self,
        file_path: str,
        chat_name: str,
        sender: str,
        inner_type: str = "",
        caption: str = "",
        is_group: bool = False,
        is_archived: bool = False,
        ptt: bool = False,
        media_seconds: int = 0,
    ) -> dict:
        """
        Analyzes decrypted view-once media (image, video, or audio/VN) strictly OFF flagship Gemini quota:
        - Audio/VN -> dedicated `gemini-transcribe-1` ASR lane (300 RPD/key free).
        - Video    -> FFmpeg storyboard on Gemma 4 Vision + `gemini-transcribe-1` audio (allow_flagship=False).
        - Image    -> local OCR + Gemma 4 Vision -> Flash-Lite fallback (0 flagship burn).
        Saves full transcript/analysis into chat history (and RAM caches) so Udo & daily summaries keep full context.
        Returns {"ok": bool, "kind": str, "analysis": str, "error": str}.
        """
        out = {"ok": False, "kind": "View Once", "analysis": "", "error": ""}
        fp = str(file_path or "").strip()
        if not fp or not os.path.exists(fp) or os.path.getsize(fp) <= 0:
            out["error"] = "missing_file"
            return out

        ext_l = os.path.splitext(fp)[1].lower()
        t_low = str(inner_type or "").strip().lower()
        who = str(sender or chat_name or "Someone").strip()
        cap_clean = str(caption or "").strip()
        is_audio = (t_low in ("audio", "ptt")) or (ext_l in (".ogg", ".opus", ".mp3", ".m4a", ".wav"))
        is_video = (t_low == "video") or (ext_l in (".mp4", ".mov", ".mkv", ".avi", ".webm"))

        try:
            kb_sz = os.path.getsize(fp) / 1024.0
        except Exception:
            kb_sz = 0.0

        self.set_usage_context(
            chat_name=chat_name,
            sender=who,
            is_group=bool(is_group),
            media_info=f"View Once {'Audio' if is_audio else ('Video' if is_video else 'Image')} · {kb_sz:.1f} KB",
            is_owner_media=False,
        )
        try:
            if is_audio:
                out["kind"] = "View Once Transcript"
                recent_hist = self.history.get_formatted_history(chat_name, limit=8) if chat_name else ""
                audit = self.transcribe_and_audit_audio(
                    fp,
                    recent_history=recent_hist,
                    chat_name=chat_name,
                    sender=who,
                )
                t_clean = str((audit or {}).get("transcript") or "").strip()
                deliv = str((audit or {}).get("delivery_summary") or "").strip()
                if not t_clean:
                    out["error"] = "empty_audio_transcript"
                    return out
                self.set_last_audio(chat_name, audio_path=fp, transcript=t_clean, audit=audit)
                log_body = f"{t_clean} | Delivery: {deliv}" if deliv else t_clean
                self.history.save_chat(
                    chat_name,
                    "System",
                    f"[View Once Transcript ({who})]: {log_body[:1300]}",
                )
                out["ok"] = True
                out["analysis"] = log_body[:1400]
                print(f"   🔓🎙️ [View Once Audio] '{chat_name}' ({who}): \"{t_clean[:120]}\"")
                return out

            if is_video:
                out["kind"] = "View Once Video Analysis"
                vres = self.analyze_whatsapp_video(
                    video_path=fp,
                    chat_name=chat_name,
                    sender=who,
                    caption=cap_clean,
                    is_group=bool(is_group),
                    is_owner=False,
                    media_seconds=int(media_seconds or 0),
                    is_gif=False,
                    allow_flagship=False,
                    log_tag="View Once Video Analysis",
                )
                if vres.get("ok") and vres.get("analysis"):
                    out["ok"] = True
                    out["analysis"] = str(vres["analysis"]).strip()[:1400]
                    return out
                out["error"] = str(vres.get("error") or "video_analysis_failed")
                return out

            # View-once Image -> local OCR + Gemma 4 Vision -> Flash-Lite lifeboat (0 flagship burn)
            out["kind"] = "View Once Image Analysis"
            pil_img = self.prepare_visual_image(fp, max_frame_side=1024)
            if pil_img is None:
                from PIL import Image as _PILImage
                with _PILImage.open(fp) as _im:
                    pil_img = _im.copy()
            self.set_last_image(chat_name, pil_img, sender=who, is_owner=False)

            ocr_text = ""
            try:
                import media_extractor
                ocr_text = (media_extractor.extract_image_ocr(pil_img) or "").strip()
            except Exception:
                ocr_text = ""

            cap_line = f'Sender caption: "{cap_clean}"\n' if cap_clean else ""
            ocr_line = f"Local OCR detected text:\n{ocr_text[:1200]}\n" if ocr_text else ""
            grp_ctx = f"{'archived group ' if is_archived else 'group ' if is_group else 'DM '}{chat_name}"
            prompt = (
                f"{who} just sent a VIEW ONCE photo/screenshot in {grp_ctx}.\n"
                f"{cap_line}{ocr_line}"
                "Write a COMPLETE, factual breakdown of EVERYTHING visible so Daniel and Udo keep accurate context:\n"
                "- Screenshots/chats/receipts/eFootball cards: capture EVERY readable name, amount, date, message, score, or label accurately.\n"
                "- Real-world photos: describe who/what is shown, setting, pose/expression, key objects, colors, signs, and vibe.\n"
                "- Plain factual prose only (no intro filler, no markdown fences, do not invent unseen details)."
            )
            desc = self._generate_gemma_fallback(
                prompt,
                image_data=pil_img,
                long_output=False,
                deep_work=False,
                category="view_once_image_analysis",
                reason="view_once_image",
            )
            if not desc:
                desc = self._generate_emergency_lifeboat(
                    prompt,
                    image_data=pil_img,
                    long_output=False,
                    deep_work=False,
                    category="view_once_image_analysis",
                )
            desc_clean = re.sub(r"\s+", " ", str(desc or "")).strip()[:1300]
            if not desc_clean and ocr_text:
                ocr_clean = re.sub(r"\s+", " ", ocr_text).strip()[:900]
                desc_clean = f"Visible text: {ocr_clean}"
            if not desc_clean:
                out["error"] = "empty_image_analysis"
                return out

            self.set_image_analysis(chat_name, f"View Once from {who}: {desc_clean}")
            cap_tag = f"(Caption: {cap_clean}) " if cap_clean else ""
            self.history.save_chat(
                chat_name,
                "System",
                f"[View Once Image Analysis ({who}) {cap_tag}]: {desc_clean}",
            )
            out["ok"] = True
            out["analysis"] = desc_clean
            print(f"   🔓🖼️ [View Once Image] '{chat_name}' ({who}): {desc_clean[:120]}...")
            return out
        except Exception as e:
            out["error"] = str(e)[:160]
            print(f"   ⚠️ [View Once Analyze] Error in '{chat_name}': {out['error']}")
            return out
        finally:
            self.clear_usage_context()

    def analyze_owner_outgoing_media(
        self,
        chat_name: str,
        image_path: str = "",
        audio_path: str = "",
        video_path: str = "",
        document_path: str = "",
        caption: str = "",
        media_filename: str = "",
        quote_text: str = "",
        ts_str: str = "",
        is_group: bool = False,
        media_seconds: int = 0,
        media_type: str = "",
        media_is_animated: bool = False,
    ) -> str:
        """
        Downloads/analyzes Daniel's own manually sent photos, stickers, videos (<= 60s), voice notes, and documents,
        caches them in RAM (`last_image_cache`, `image_analysis_cache`, `last_audio_cache`, `last_video_cache`),
        and saves thorough transcripts/descriptions into chat history so Udo understands
        follow-up replies about anything Daniel sent!
        Returns a short activity summary string (or '' if nothing could be analyzed).
        """
        summary_parts = []
        try:
            if not chat_name:
                return ""
            is_owner_vo = str(media_type or "").strip().lower() == "viewonce"

            # 1. Owner's Outgoing Voice Note (regular or view-once) -> Gemini Transcribe 1 (separate ASR pool, ~1s)
            if audio_path and os.path.exists(audio_path) and os.path.getsize(audio_path) > 0:
                aud_kb = os.path.getsize(audio_path) / 1024.0
                dur_part = f"{int(media_seconds)}s {'View Once ' if is_owner_vo else ''}VN · " if int(media_seconds or 0) > 0 else f"{'View Once ' if is_owner_vo else ''}VN · "
                self.set_usage_context(
                    chat_name=chat_name,
                    sender="You (Manual)",
                    is_group=is_group,
                    media_info=f"{dur_part}{aud_kb:.1f} KB",
                    is_owner_media=True,
                )
                recent_hist = self.history.get_formatted_history(chat_name, limit=12)
                audit = self.transcribe_and_audit_audio(
                    audio_path,
                    recent_history=recent_hist,
                    chat_name=chat_name,
                    sender="Me",
                )
                t_clean = str((audit or {}).get("transcript") or "").strip()
                if t_clean and t_clean.lower() != "[unintelligible]":
                    self.set_last_audio(chat_name, audio_path=audio_path, transcript=t_clean, audit=audit)
                    vn_tag = "View Once Voice Note Sent by You (Transcript)" if is_owner_vo else "Voice Note Sent by You (Transcript)"
                    self.history.save_chat(
                        chat_name,
                        "Me",
                        f"[{vn_tag}]: {t_clean}",
                        quote=quote_text or None,
                        timestamp=ts_str or None,
                    )
                    print(f"   🎙️ [Owner {'VO ' if is_owner_vo else ''}VN Recorded] '{chat_name}': \"{t_clean[:120]}\"")
                    summary_parts.append(f"Recorded your {'view-once ' if is_owner_vo else ''}VN: \"{t_clean[:70]}\"")
                else:
                    self.set_last_audio(chat_name, audio_path=audio_path)
                    print(f"   ⚠️ [Owner VN] Audio in '{chat_name}' had no clear speech/transcript.")

            # 2. Owner's Outgoing Photo (regular or view-once) or Sticker -> Pillow Cache + Vision Breakdown
            if image_path and os.path.exists(image_path) and os.path.getsize(image_path) > 0:
                is_owner_sticker = (str(media_type or "").lower() == "sticker") or image_path.lower().endswith(".webp")
                img_kb = os.path.getsize(image_path) / 1024.0
                kind_lbl = "Sticker" if is_owner_sticker else ("View Once Photo" if is_owner_vo else "Photo")
                self.set_usage_context(
                    chat_name=chat_name,
                    sender="You (Manual)",
                    is_group=is_group,
                    media_info=f"{kind_lbl} · {img_kb:.1f} KB",
                    is_owner_media=True,
                )
                pil_img = self.prepare_visual_image(image_path)
                if pil_img is not None:
                    self.set_last_image(chat_name, pil_img, sender="You (Manual)", is_owner=True)
                    if is_owner_sticker:
                        stk_prompt = (
                            "Daniel (the WhatsApp owner) just manually sent this sticker in a chat.\n"
                            "Describe in 1 concise factual sentence what the sticker shows (character/person, facial expression/vibe, and any exact text printed on it)."
                        )
                        desc = self._generate_gemma_fallback(
                            stk_prompt,
                            image_data=pil_img,
                            long_output=False,
                            deep_work=False,
                            category="owner_sticker_analysis",
                            reason="owner_sticker",
                        )
                        if not desc:
                            desc = self._generate_emergency_lifeboat(
                                stk_prompt,
                                image_data=pil_img,
                                long_output=False,
                                deep_work=False,
                                category="owner_sticker_analysis",
                            )
                        desc = re.sub(r"\s+", " ", str(desc or "")).strip()[:500]
                        if desc:
                            self.set_image_analysis(chat_name, f"Sticker sent by You: {desc}")
                            self.history.save_chat(
                                chat_name,
                                "Me",
                                f"[Sticker Sent by You (Visual)]: {desc}",
                                quote=quote_text or None,
                                timestamp=ts_str or None,
                            )
                            print(f"   🎭 [Owner Sticker Recorded] '{chat_name}': {desc[:120]}")
                            summary_parts.append(f"Analyzed your sticker: {desc[:70]}")
                    else:
                        desc = self.describe_owner_image(pil_img, caption=caption, chat_name=chat_name)
                        if desc:
                            self.set_image_analysis(chat_name, f"View Once sent by You: {desc}" if is_owner_vo else desc)
                            cap_tag = f"(Caption: {caption}) " if caption else ""
                            photo_tag = "View Once Photo Sent by You" if is_owner_vo else "Photo Sent by You"
                            self.history.save_chat(
                                chat_name,
                                "Me",
                                f"[{photo_tag} {cap_tag}(Visual Analysis)]: {desc}",
                                quote=quote_text or None,
                                timestamp=ts_str or None,
                            )
                            print(f"   🖼️ [Owner {'VO ' if is_owner_vo else ''}Photo Recorded] '{chat_name}': {desc[:120]}...")
                            summary_parts.append(f"Analyzed your {'view-once ' if is_owner_vo else ''}photo: {desc[:70]}")

            # 2B. Owner's Outgoing Video (regular or view-once, <= 60s / <= 16MB) -> FFmpeg Storyboard (Gemma 4) + Audio (Transcribe 1)
            if video_path and os.path.exists(video_path) and os.path.getsize(video_path) > 0:
                vres = self.analyze_whatsapp_video(
                    video_path=video_path,
                    chat_name=chat_name,
                    sender="You (Manual)",
                    caption=caption,
                    is_group=is_group,
                    is_owner=True,
                    media_seconds=int(media_seconds or 0),
                    is_gif=bool(media_is_animated),
                    allow_flagship=not is_owner_vo,
                    log_tag="View Once Video Sent by You" if is_owner_vo else "",
                )
                if vres.get("ok") and vres.get("analysis"):
                    summary_parts.append(f"Analyzed your {'view-once ' if is_owner_vo else ''}video: {vres['analysis'][:70]}")

            # 3. Owner's Outgoing Document -> Extract Text & Save to History
            if document_path and os.path.exists(document_path) and os.path.getsize(document_path) > 0:
                doc_text = ""
                try:
                    import media_extractor
                    doc_text = (media_extractor.extract_document_text(document_path) or "").strip()
                except Exception as doc_err:
                    print(f"   ⚠️ [Owner Doc] Extraction note for '{document_path}': {doc_err}")
                fname = media_filename or os.path.basename(document_path)
                if doc_text:
                    excerpt = re.sub(r"\s+", " ", doc_text).strip()[:1500]
                    self.history.save_chat(
                        chat_name,
                        "Me",
                        f"[Document Sent by You ({fname})]: {excerpt}",
                        quote=quote_text or None,
                        timestamp=ts_str or None,
                    )
                    print(f"   📄 [Owner Doc Recorded] '{chat_name}': {fname} ({len(excerpt)} chars)")
                    summary_parts.append(f"Recorded your document ({fname})")
        except Exception as e:
            print(f"   ⚠️ [Owner Media Analysis] Unexpected error in '{chat_name}': {e}")
        finally:
            self.clear_usage_context()
            self.finish_owner_media_pending(chat_name)

        return " | ".join(summary_parts)

    @staticmethod
    def extract_urls(text: str) -> list:
        if not text:
            return []
        found = re.findall(r"https?://[^\s<>\"'()]+", str(text))
        return [u.rstrip(".,;:!?)]}") for u in found if u]

    @staticmethod
    def extract_youtube_info(url: str):
        """Returns (video_id, canonical_watch_url) if url is a YouTube/Shorts link, else (None, None)."""
        if not url:
            return None, None
        m = re.search(
            r"(?:youtu\.be/|(?:www\.|m\.)?youtube\.com/(?:shorts/|watch\?(?:[^#\s]*&)?v=|embed/|live/))([A-Za-z0-9_-]{11})",
            str(url),
            re.IGNORECASE,
        )
        if not m:
            return None, None
        vid = m.group(1)
        return vid, f"https://www.youtube.com/watch?v={vid}"

    @classmethod
    def fetch_link_metadata(cls, url: str) -> dict:
        """
        Fetches verified metadata for a shared link (YouTube oEmbed or webpage OpenGraph tags).
        Never throws; returns empty title/description if blocked or timed out.
        """
        import html as _html
        import json as _json
        import urllib.request as _req
        import urllib.parse as _parse

        vid, canonical_yt = cls.extract_youtube_info(url)
        if vid and canonical_yt:
            info = {
                "is_youtube": True,
                "url": url,
                "video_id": vid,
                "youtube_url": canonical_yt,
                "title": "",
                "author": "",
                "description": "",
            }
            try:
                oe_url = f"https://www.youtube.com/oembed?url={_parse.quote(canonical_yt, safe='')}&format=json"
                r = _req.Request(oe_url, headers={"User-Agent": "Mozilla/5.0"})
                with _req.urlopen(r, timeout=4.5) as resp:
                    data = _json.loads(resp.read().decode("utf-8", errors="ignore"))
                info["title"] = str(data.get("title") or "").strip()
                info["author"] = str(data.get("author_name") or "").strip()
            except Exception as e:
                print(f"   ℹ️ YouTube oEmbed lookup note ({vid}): {str(e)[:120]}")
            return info

        info = {
            "is_youtube": False,
            "url": url,
            "video_id": None,
            "youtube_url": None,
            "title": "",
            "author": "",
            "description": "",
        }
        try:
            r = _req.Request(
                url,
                headers={
                    "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/124.0 Mobile Safari/537.36",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            with _req.urlopen(r, timeout=4.5) as resp:
                ctype = str(resp.headers.get("Content-Type") or "").lower()
                if "text/html" not in ctype and "application/xhtml" not in ctype:
                    return info
                raw_html = resp.read(160_000).decode("utf-8", errors="ignore")

            def _meta(pattern):
                mm = re.search(pattern, raw_html, re.IGNORECASE | re.DOTALL)
                return _html.unescape(re.sub(r"\s+", " ", mm.group(1)).strip()) if mm else ""

            og_title = _meta(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']') or _meta(
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']'
            )
            page_title = _meta(r"<title[^>]*>(.*?)</title>")
            og_desc = _meta(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']') or _meta(
                r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:description["\']'
            ) or _meta(r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)["\']')

            title = og_title or page_title
            # Ignore generic login wall titles
            if title.lower() in ("instagram", "tiktok", "x", "twitter", "facebook", "log in", "login", "just a moment..."):
                title = ""
            info["title"] = title[:240]
            info["description"] = og_desc[:500]
        except Exception:
            pass
        return info

    @staticmethod
    def _wants_link_rescan(message: str, quote_text: str = "", has_recent_link: bool = False) -> bool:
        if not has_recent_link:
            return False
        low = str(message or "").lower().strip()
        qlow = str(quote_text or "").lower()
        video_words = (
            "video", "short", "clip", "reel", "youtube", "link", "watch", "happened",
            "what's in", "whats in", "what is in", "wetin dey", "describe", "explain",
            "summarize", "summary", "everything", "all what", "detail", "pdf", "transcript",
            "content", "about", "say in", "talking about",
        )
        if any(w in low for w in video_words):
            return True
        if low in ("what?", "what", "wetin?", "which one?", "which video?"):
            return True
        if qlow and any(w in qlow for w in ("youtube", "youtu.be", "video", "short", "http")):
            return True
        return False

    @staticmethod
    def extract_bracket_tag(text: str, tag_name: str):
        """
        Extracts [TAG_NAME: ...] safely even when the body contains nested square brackets
        like [09:51:10], [Sticker], or [Image Attached].
        Returns (inner_content, full_span_text) or (None, None).
        """
        if not text:
            return None, None
        m = re.search(rf"\[{re.escape(tag_name)}\s*:", text, re.IGNORECASE)
        if not m:
            return None, None
        start = m.start()
        body_start = m.end()
        depth = 1
        i = body_start
        n = len(text)
        while i < n and depth > 0:
            ch = text[i]
            if ch == "[":
                depth += 1
            elif ch == "]":
                depth -= 1
                if depth == 0:
                    return text[body_start:i].strip(), text[start:i + 1]
            i += 1
        # Fallback if closing bracket was omitted at the end of generation
        return text[body_start:].strip(), text[start:]

    @staticmethod
    def _sanitize_model_output(text: str, user_message: str = "") -> str:
        """
        Strips stray lite-model BPE artifacts (e.g. broken closing tags like '</ُوا',
        special control tokens, or random non-Latin script glitches) while preserving
        emojis, Nigerian Pidgin/Latin diacritics, Naira symbols, and legitimate foreign text.
        """
        if not text:
            return text
        out = str(text)

        # Strip special LLM control tokens & stray XML/HTML wrapper tags
        out = re.sub(r"<\|[^|>\n]{1,40}\|>", "", out)
        out = re.sub(
            r"</?(?:end_of_turn|start_of_turn|response|reply|output|assistant|user|thought|think|message)\b[^>]*>",
            "",
            out,
            flags=re.IGNORECASE,
        )
        # Strip broken closing tags glued to non-ASCII tokens (e.g. "privacy policy na</ُوا")
        out = re.sub(r"</[^\x00-\x7F\s]+>?", "", out)
        if "```" not in out:
            out = re.sub(r"</[A-Za-z0-9_\-]{0,30}>?\s*$", "", out)

        # Strip stray non-Latin foreign-script glitches unless user wrote/asked in that script
        u_msg = str(user_message or "")
        u_low = u_msg.lower()
        allow_foreign = any(
            kw in u_low
            for kw in (
                "translate", "translation", "arabic", "hebrew", "chinese", "mandarin",
                "japanese", "korean", "russian", "hindi", "thai", "sanskrit", "cyrillic",
                "in another language", "meaning of",
            )
        )
        if not allow_foreign:
            foreign_ranges = (
                r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+",  # Arabic
                r"[\u0590-\u05FF]+",  # Hebrew
                r"[\u3040-\u30FF\u3400-\u4DBF\u4E00-\u9FFF\uAC00-\uD7AF]+",  # CJK / Kana / Hangul
                r"[\u0400-\u04FF]+",  # Cyrillic
                r"[\u0900-\u0E7F]+",  # Indic / Thai
            )
            for pat in foreign_ranges:
                if not re.search(pat, u_msg):
                    out = re.sub(pat, "", out)

        # Strip invisible bidi/control/replacement garbage (keep \u200D ZWJ for compound emojis)
        out = re.sub(r"[\u200B\u200E\u200F\u202A-\u202E\uFEFF\uFFFD]", "", out)

        # Strip leaked internal chat-history / prompt prefixes outside fenced code blocks
        from rogue_guard import strip_leaked_internal_tags
        out = strip_leaked_internal_tags(out)

        leading_media_re = re.compile(
            r"^(?:\[(?:image|photo|video)\s+attached\]|\[voice\s+note\]|\[sticker\])\s*:?\s*",
            flags=re.IGNORECASE,
        )
        leading_log_prefix_re = re.compile(
            r"^(?:\d{1,2}:\d{2}(?:\s*[ap]m)?\s+[A-Za-z0-9_.\- ]{1,28}\s*:\s*|"
            r"(?:whatsapp\s+reply|reply|response|udo|me|you)\s*:\s*)",
            flags=re.IGNORECASE,
        )

        # Process lines outside fenced code blocks so code examples remain intact
        in_fence = False
        cleaned_lines = []
        for idx, ln in enumerate(out.splitlines()):
            if ln.strip().startswith("```"):
                in_fence = not in_fence
                cleaned_lines.append(ln.rstrip())
                continue
            if in_fence:
                cleaned_lines.append(ln.rstrip())
                continue
            cur = ln
            if idx == 0 or not any(c.strip() for c in cleaned_lines):
                while leading_media_re.match(cur):
                    cur = leading_media_re.sub("", cur, count=1)
                cur = leading_log_prefix_re.sub("", cur, count=1)
            cur = re.sub(r"[ \t]{2,}", " ", cur).rstrip()
            cleaned_lines.append(cur)
        return "\n".join(cleaned_lines).strip()

    @staticmethod
    def _rewrite_robotic_location_refusal(
        text: str,
        user_message: str = "",
        chat_name: str = "",
        is_talking_to_crush: bool = False,
        is_elder: bool = False,
    ) -> str:
        """Safety net against corporate/AI location refusals like 'privacy policy na' or 'i no dey share location online'."""
        if not text:
            return text
        low = text.lower()
        u_low = str(user_message or "").lower()
        if any(w in u_low for w in ("privacy policy", "terms of service", "gdpr", "ndpr", "data policy")):
            return text
        robotic_markers = (
            "privacy policy",
            "share location online",
            "share my location online",
            "for privacy reasons",
            "for security reasons",
            "for safety reasons",
            "against my policy",
            "not allowed to share",
            "cannot share my location",
            "can't share my location",
            "cannot share location",
            "can't share location",
        )
        if not any(m in low for m in robotic_markers):
            return text

        from personalities import is_unknown_sender
        if is_elder:
            return "I'm around right now ma, I'll call you shortly"
        if is_talking_to_crush:
            return "why do you need my location"
        if is_unknown_sender(chat_name):
            return random.choice(["who is this first", "why do you need my location", "who is asking"])
        return random.choice([
            "why do you need my location",
            "why, are you coming over",
            "whats up, you trying to link up",
            "drop location for what",
        ])

    @staticmethod
    def _guard_captain_obvious_reply(
        text: str,
        visual_context: str = "",
        user_message: str = "",
        is_group: bool = False,
        wants_full_detail: bool = False,
        is_coding_or_assignment: bool = False,
    ):
        """
        Post-generation Common Sense guardrail (especially vital when overflow models like
        Gemma 4 handle a screenshot). Catches absurd 'Captain Obvious' AI replies such as:
        - verifying/affirming that a calculator app did arithmetic correctly ('that math is actually correct')
        - narrating obvious surface facts ('this is a screenshot', 'nice screenshot', 'I see numbers')
        Returns (safe_text, triggered: bool, reason: str).
        """
        if not text or wants_full_detail or is_coding_or_assignment:
            return text, False, ""
        if re.search(
            r"\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|SILENT_ALARM|GAME_MANUAL_HOLD|PERSONAL_ALARM|IGNORE|FESTIVE_SILENT)",
            text,
            re.IGNORECASE,
        ):
            return text, False, ""

        low = re.sub(r"\s+", " ", str(text).lower()).strip()
        vis_low = str(visual_context or "").lower()
        u_low = str(user_message or "").lower()

        # 1. Calculator app screenshot + bot grading the calculator's arithmetic!
        is_calc_visual = any(tok in vis_low for tok in ("calculator", "calc app", "keypad"))
        verifies_math = bool(
            re.search(
                r"\b(?:that|the|ur|your)?\s*(?:math|maths|calculation|arithmetic|sum|total|answer|equation|numbers?)\s+"
                r"(?:is|are|looks?|seems?)\s+(?:actually\s+|indeed\s+|totally\s+|completely\s+)?(?:correct|right|accurate|valid|true)\b"
                r"|\b(?:math|maths|calculation)\s+(?:checks?\s+out|adds?\s+up\s+correctly|is\s+spot\s+on)\b"
                r"|\b(?:calculated|multiplied|added)\s+correctly\b",
                low,
            )
        )
        # Only suppress when user wasn't explicitly asking "is this math right?"
        user_asked_check = bool(re.search(r"\b(?:correct|right|wrong|check\s+my\s+math|did\s+i\s+calculate)\b", u_low))
        if verifies_math and not user_asked_check and (is_calc_visual or len(low.split()) <= 10):
            if is_group:
                return "[IGNORE]", True, "captain_obvious_calculator_math"
            return "wait whats that calculation for", True, "captain_obvious_calculator_math"

        # 2. Pure robotic surface narration of a screenshot/image
        surface_narration = bool(
            re.fullmatch(
                r"(?:(?:that(?:'s|s)?|this\s+is)\s+(?:a\s+)?(?:screenshot|photo|image|picture|calculator(?:\s+screenshot)?|phone\s+screen)|"
                r"nice\s+(?:screenshot|image|photo|picture)|i\s+see\s+(?:a\s+)?(?:screenshot|calculator|numbers?))\.?!?$",
                low,
            )
        )
        if surface_narration:
            if is_group:
                return "[IGNORE]", True, "captain_obvious_image_narration"
            return "whats this for", True, "captain_obvious_image_narration"

        return text, False, ""

    @staticmethod
    def _guess_audio_mime(audio_path: str) -> str:
        ext = os.path.splitext(str(audio_path or "").lower())[1]
        return {
            ".ogg": "audio/ogg",
            ".opus": "audio/ogg",
            ".mp3": "audio/mpeg",
            ".m4a": "audio/mp4",
            ".mp4": "audio/mp4",
            ".wav": "audio/wav",
            ".aac": "audio/aac",
            ".amr": "audio/amr",
            ".flac": "audio/flac",
            ".webm": "audio/webm",
        }.get(ext, "audio/ogg")

    @classmethod
    def _build_inline_audio_part(cls, audio_path: str, max_inline_bytes: int = 10 * 1024 * 1024):
        """
        Loads a downloaded DM voice note / audio file directly into an inline Gemini Part
        (zero upload round-trip, zero 3s sleep, works seamlessly across rotated API keys & models).
        Returns (part_or_None, size_bytes, mime_type, needs_file_api).
        """
        if not audio_path or not os.path.exists(audio_path):
            return None, 0, "", False
        try:
            size = os.path.getsize(audio_path)
            if size <= 0 or size > 15 * 1024 * 1024:
                return None, size, "", False
            mime = cls._guess_audio_mime(audio_path)
            if size > max_inline_bytes:
                return None, size, mime, True
            if types is not None and hasattr(types, "Part") and hasattr(types.Part, "from_bytes"):
                with open(audio_path, "rb") as f:
                    raw_bytes = f.read()
                if not raw_bytes:
                    return None, 0, mime, False
                part = types.Part.from_bytes(data=raw_bytes, mime_type=mime)
                return part, len(raw_bytes), mime, False
            return None, size, mime, True
        except Exception as e:
            print(f"   ⚠️ Inline audio load error ({os.path.basename(str(audio_path))}): {e}")
            return None, 0, "", False

    @staticmethod
    def _guard_financial_commitments(
        text: str,
        user_message: str = "",
        transcript: str = "",
        is_dm: bool = True,
        is_admin: bool = False,
    ):
        """
        Hard post-generation safety net so the bot NEVER:
        - asks anyone for bank/account details, account number, aza, OPay/PalmPay/Kuda/Moniepoint, or bank name
        - tells anyone to send/paste/transfer/pay a made-up money amount (e.g. 'send five k', 'send 5k')
        - promises to send/transfer/credit/share money on the owner's behalf
        - invents fake subscription/upgrade/contribution fees
        Returns (safe_text, triggered: bool, reason: str).
        """
        if not text:
            return text, False, ""

        low = re.sub(r"\s+", " ", str(text).lower()).strip()

        # Skip pure system control tokens or academic math/code PDF blocks
        if re.search(r"\[(?:SILENT_ALARM|GAME_MANUAL_HOLD|FINANCIAL_MANUAL_HOLD|IGNORE|FESTIVE_SILENT|CREATE_PDF|GENERATE_IMAGE)", text, re.IGNORECASE):
            return text, False, ""

        u_low = str(user_message or "").lower()
        is_academic_q = bool(re.search(r"\b[a-z]{3}\s?\d{3}\b", u_low)) or any(
            k in u_low for k in ("assignment", "homework", "calculate", "define", "formula", "economics", "accounting")
        )
        if is_academic_q and not any(b in low for b in ("account details", "account number", "aza", "opay", "palmpay", "moniepoint", "kuda")):
            return text, False, ""

        # 1. Asking for or offering bank / account details / aza / fintech wallet
        account_patterns = (
            r"\b(?:send|drop|paste|give|share|bring|drop\s+me|send\s+me)\s+(?:me\s+)?(?:your|ur|the|my)?\s*(?:account|acct|acc|bank|aza|opay|palmpay|moniepoint|kuda)\b",
            r"\b(?:account|acct|acc|bank)\s+(?:details?|number|no\.?|info|name)\b",
            r"\bwhich\s+bank\s+(?:you|u)\s+(?:dey\s+use|use|get)\b",
            r"\bwhat\s+bank\s+(?:do\s+)?(?:you|u)\s+use\b",
            r"\b(?:your|ur)\s+(?:aza|opay|palmpay|moniepoint|kuda|acct|acc\s+number|account\s+number)\b",
        )
        for pat in account_patterns:
            if re.search(pat, low):
                if is_admin:
                    return random.choice(["im literally broke rn, no transfers", "i dont even have cash on me rn"]), True, "account_details"
                return ("[SILENT_ALARM]" if is_dm else "[IGNORE]"), True, "account_details"

        # 2. Telling someone to send/paste/transfer/pay a specific money amount
        amount_demand_patterns = (
            r"\b(?:send|paste|transfer|pay|drop|contribute|wire)\s+(?:me\s+)?(?:₦\s*\d+|\d+(?:,\d{3})*\s*(?:k|naira|ngn)\b|(?:one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|fifty|hundred)\s*(?:k|thousand|hundred|naira)\b)",
            r"\b(?:subscription|upgrade|contribution)\s+fee\b",
            r"\b(?:e\s*go|ego|it\s+will|it(?:'|’)ll)\s+cost\s+(?:you|u)\b",
        )
        for pat in amount_demand_patterns:
            if re.search(pat, low):
                if is_admin:
                    return random.choice(["im literally broke rn, lets skip money talk", "i dont have cash on me rn"]), True, "fake_amount_or_fee"
                return ("[SILENT_ALARM]" if is_dm else "[IGNORE]"), True, "fake_amount_or_fee"

        # 3. Promising to send/transfer/credit/share money on the owner's behalf
        money_promise_patterns = (
            r"\b(?:i\s+(?:go|will|'ll|ll)|make\s+(?:i|we)|let\s+(?:me|us))\s+(?:send|transfer|credit|wire|pay|share|split)\s+(?:you|u|am|it|the\s+money|money|\d+k)\b",
            r"\b(?:share|split)\s+the\s+(?:money|bill|cost)\b",
        )
        for pat in money_promise_patterns:
            if re.search(pat, low):
                if is_admin:
                    return random.choice(["im literally broke rn, no transfers", "i dont even have cash on me rn"]), True, "money_promise"
                return ("[SILENT_ALARM]" if is_dm else "[IGNORE]"), True, "money_promise"

        # 4. If a non-admin DM voice note transcript itself was a real financial/account request, hold unread!
        if is_dm and not is_admin and transcript:
            try:
                from personalities import is_financial_or_payment_request
                if is_financial_or_payment_request(transcript):
                    return "[SILENT_ALARM]", True, "audio_financial_request"
            except Exception:
                pass

        return text, False, ""

    @staticmethod
    def _strip_internal_tags(message: str) -> str:
        """Removes internal prompt annotations ([System Note: ...], [LOCKED QUOTE TARGET: ...], [WHATSAPP VIDEO WATCHED ...], [Image Attached]) before intent checks, safely handling nested brackets like [IGNORE]."""
        txt = str(message or "")
        txt = re.sub(r"\[LOCKED\s+QUOTE\s+TARGET\s*:.*$", "", txt, flags=re.IGNORECASE | re.DOTALL)
        txt = re.sub(
            r"\[(?:WHATSAPP\s+VIDEO\s+WATCHED|RECENT\s+WHATSAPP\s+VIDEO\s+MEMORY|RECENT\s+IMAGE\s+VISUAL\s+BREAKDOWN)\b.*$",
            "",
            txt,
            flags=re.IGNORECASE | re.DOTALL,
        )
        while True:
            m = re.search(r"\[System(?:\s+Note|_Note)?\s*:", txt, flags=re.IGNORECASE)
            if not m:
                break
            start = m.start()
            depth = 1
            i = m.end()
            n = len(txt)
            while i < n and depth > 0:
                if txt[i] == "[":
                    depth += 1
                elif txt[i] == "]":
                    depth -= 1
                i += 1
            txt = txt[:start] + " " + txt[i:]
        txt = re.sub(r"\[(?:image|photo|document|audio|video)\s+attached\]", "", txt, flags=re.IGNORECASE)
        return re.sub(r"\s+", " ", txt).strip()

    @staticmethod
    def _detect_own_question_streak(full_history: str) -> tuple[int, list[str]]:
        """Counts question-like replies among our last 3 outgoing messages in formatted history to break interrogation loops."""
        if not full_history:
            return 0, []
        body = full_history
        marker = "RECENT CHAT HISTORY"
        if marker in body:
            body = body.split(marker, 1)[1]
            if "\n" in body:
                body = body.split("\n", 1)[1]
        own_msgs = []
        line_re = re.compile(r"^(?:\[[^\]]+\]\s*)*([^:\[\r\n]{1,32}):\s*(.+)$")
        q_re = re.compile(
            r"\?"
            r"|^(?:where|which)\b"
            r"|^(?:who|why|when|how)\s+(?:did|do|does|are|is|was|were|you|u|else|even|can|could|would|will|should)\b"
            r"|\b(?:where\s+(?:you|u|did\s+(?:you|u))\s+(?:even\s+)?(?:see|find|get)|which\s+(?:group|chatroom|chat|one|place)|who\s+else\b)",
            re.IGNORECASE,
        )
        for raw_ln in str(body).splitlines():
            ln = raw_ln.strip()
            if not ln:
                continue
            m = line_re.match(ln)
            if not m:
                continue
            who = m.group(1).strip().lower()
            if who not in ("me", "you", "bot", "udo"):
                continue
            txt = m.group(2).strip()
            txt = re.sub(r"^\[Quoting:\s*[^\]]*\]\s*", "", txt, flags=re.IGNORECASE).strip()
            if not txt or txt.startswith("["):
                continue
            own_msgs.append(txt)
        recent = own_msgs[-3:]
        q_hits = [t for t in recent if q_re.search(t)]
        return len(q_hits), q_hits

    @staticmethod
    def _is_visual_critique_request(message: str) -> bool:
        """Detects requests asking for flaws, mistakes, defects, bugs, critique, honest feedback, or fixes."""
        clean_low = AIBrain._strip_internal_tags(message).lower()
        if not clean_low:
            return False
        critique_re = re.compile(
            r"\b(?:flaw|flaws|flawed|mistake|mistakes|defect|defects|glitch|glitches|"
            r"bug|bugs|typo|typos|clipping|floating|anatomy|proportions?|rigging|"
            r"critique|criticize|criticise|honest\s+(?:opinion|review|feedback|thoughts?|take)|"
            r"what['’]?s\s+wrong|whats\s+wrong|anything\s+wrong|what\s+is\s+wrong|"
            r"any\s+(?:issue|issues|problem|problems|error|errors|flaw|flaws|mistake|mistakes)|"
            r"what\s+(?:looks?|is|seems?)\s+(?:off|weird|bad|wrong|odd|stiff|flat|broken|messy|crooked|unbalanced|cheap|fake)|"
            r"looks?\s+(?:off|weird|wrong|stiff|flat|broken|clipped|messy|crooked|unbalanced)|"
            r"spot\s+the\s+(?:flaw|mistake|error|issue|problem|bug|difference)|"
            r"find\s+the\s+(?:flaw|mistake|error|issue|problem|bug)|"
            r"check\s+(?:for\s+)?(?:flaws?|mistakes?|errors?|issues?|bugs?|defects?)|"
            r"(?:how|what)\s+(?:can|should)\s+(?:i|we)\s+(?:fix|improve)|"
            r"needs?\s+(?:work|fixing)|rate\s+(?:this|it|the\s+\w+)|"
            r"roast\s+(?:this|it|the\s+\w+)|review\s+(?:this|it|my)|feedback\s+on)\b",
            re.IGNORECASE,
        )
        return bool(critique_re.search(clean_low))

    @staticmethod
    def _detect_detail_request(
        message: str,
        quote_text: str = "",
        has_recent_image: bool = False,
        is_fresh_image: bool = False,
        is_group: bool = False,
    ):
        """
        Detects when the user EXPLICITLY wants a thorough, non-summarized description (e.g. every detail of a
        scene/photo/screenshot/video/audio, verbatim text, or putting everything into a PDF) and whether a recent
        cached image should be re-attached so Gemini inspects the real pixels instead of a short summary.
        Always strips internal [System Note: ...] / [LOCKED QUOTE TARGET: ...] tags first so system text
        (e.g. 'naturally' containing 'all') NEVER falsely triggers Exhaustive Vision Mode on bare photos!
        Returns (wants_full_detail, wants_image_rescan).
        """
        clean_low = AIBrain._strip_internal_tags(message).lower()

        no_summary_patterns = (
            r"\bdon['’]?t\s+summar",
            r"\bdo\s+not\s+summar",
            r"\bno\s+summar",
            r"\bdon['’]?t\s+(?:shorten|skip|condense|leave\s+anything|omit)",
            r"\bevery\s+(?:single\s+)?detail",
            r"\ball\s+(?:what|that)?\s*(?:you|u)\s+(?:see|saw|can\s+see|hear|heard)",
            r"\bgive\s+me\s+(?:all|everything)\b",
            r"\btell\s+me\s+(?:all|everything)\b",
            r"\blist\s+(?:all|everything)\b",
            r"\bread\s+(?:all|everything|every)\b",
            r"\bdescribe\s+(?:everything|all|every|the\s+scene|this\s+scene|the\s+image|this\s+image|the\s+photo|this\s+photo|the\s+pic|this\s+pic|the\s+picture|this\s+picture|the\s+screenshot|the\s+video|this\s+video|the\s+short|it|this|what\s+you\s+see)\b",
            r"\bwhat['’]?s?\s+(?:is\s+)?in\s+(?:the|this)\s+(?:image|photo|pic|picture|screenshot|scene|video|short|clip|audio|voice\s+note|vn)\b",
            r"\bwhat\s+(?:happened|did\s+(?:he|she|they|i)\s+say)\s+in\s+(?:the|this)\s+(?:video|short|clip|audio|voice\s+note|vn)\b",
            r"\bexplain\s+(?:the|this)\s+(?:video|short|clip|image|scene|audio|voice\s+note|vn)\b",
            r"\bwhat\s+(?:do\s+)?(?:you|u)\s+see\b",
            r"\bwetin\s+(?:dey\s+inside|you\s+see|u\s+see|he\s+talk|she\s+talk|dem\s+talk)\b",
            r"\bfull\s+(?:detail|details|breakdown|description|text|transcript)\b",
            r"\bin\s+(?:full\s+)?detail\b",
            r"\bdetailed\s+(?:breakdown|description|analysis)\b",
            r"\bbreak\s+(?:it|this)\s+down\b",
            r"\b(?:word\s+for\s+word|verbatim|transcribe)\b",
            r"\bi\s+said\s+(?:don['’]?t\s+summar|everything|all)\b",
            r"^\s*(?:everything|all\s+of\s+it|more\s+details?|full\s+details?)\s*[.!?]*$",
        )
        explicit_detail = bool(clean_low) and any(re.search(pat, clean_low) for pat in no_summary_patterns)
        is_critique_req = AIBrain._is_visual_critique_request(clean_low)
        wants_pdf = bool(clean_low) and bool(re.search(r"\bpdf\b", clean_low))
        is_agent_cmd = bool(clean_low) and bool(re.search(r"(?:^|\s)/agent\b", clean_low))

        # Visual follow-up indicators when a recent image exists in this chat (word-boundary safe)
        visual_followup_re = re.compile(
            r"\b(?:image|photo|picture|pic|screenshot|scene|background|foreground|wearing|holding|"
            r"corner|what\s+you\s+see|what['’]?s\s+in|what\s+is\s+in|wetin\s+dey|read\s+(?:it|the|this)|"
            r"text\s+in|describe|summarize|summary|everything|all\s+what|detail|details|pdf|zoom|"
            r"look\s+closer|look\s+at|see\s+in|what\s+else|solve|answer|calculate|assignment|homework|analyze|analyse)\b",
            re.IGNORECASE,
        )
        refers_to_recent_img = has_recent_image and (not is_group) and (
            explicit_detail
            or is_critique_req
            or wants_pdf
            or (bool(clean_low) and bool(visual_followup_re.search(clean_low)))
            or (is_agent_cmd and len(re.sub(r"/agent\b", "", clean_low).strip()) < 24)
            or (bool(quote_text) and any(w in str(quote_text).lower() for w in ("dashboard", "image", "photo", "scene", "picture", "top bar", "feed", "wrapped")))
        )

        # Fresh image + explicit user caption asking to describe/analyze/read/solve it (word-boundary safe!)
        # In groups, ONLY trigger exhaustive mode if the user explicitly wrote a detail/PDF/solve/agent request.
        explicit_solve_re = re.compile(
            r"\b(?:solve|calculate|derive|prove)\b|\b(?:do|answer)\s+(?:this|the|my)\s+(?:assignment|homework|question|questions)\b",
            re.IGNORECASE,
        )
        fresh_img_caption_re = re.compile(
            r"\b(?:describe|what\s+is\s+this|what['’]?s\s+this|whats\s+this|explain\s+(?:this|it|the)|"
            r"analyze|analyse|read\s+(?:this|it|the|everything|all)|every\s+detail|full\s+detail|"
            r"everything\s+in|assignment|homework)\b",
            re.IGNORECASE,
        )
        fresh_img_detail = is_fresh_image and bool(clean_low) and (
            explicit_detail
            or is_critique_req
            or wants_pdf
            or is_agent_cmd
            or bool(explicit_solve_re.search(clean_low))
            or ((not is_group) and bool(fresh_img_caption_re.search(clean_low)))
        )

        wants_full_detail = bool(explicit_detail or wants_pdf or fresh_img_detail or is_agent_cmd or (has_recent_image and (not is_group) and is_critique_req))
        wants_image_rescan = bool((not is_fresh_image) and refers_to_recent_img)
        return wants_full_detail, wants_image_rescan

    @staticmethod
    def _is_coding_or_assignment(
        message: str,
        wants_full_detail: bool = False,
        has_explicit_homework_solve: bool = False,
        has_extracted_doc: bool = False,
    ) -> bool:
        """
        Clean deterministic fast-path for obvious coding/assignment requests.
        Natural phrasing, typos, Pidgin, and short follow-ups (e.g. 'drop the rest',
        'one by one', 'where are the files') are classified semantically by
        _classify_deep_work_turn() via Gemini Decision 2 (~150ms) instead of brittle regexes.
        """
        if has_explicit_homework_solve:
            return True
        low = AIBrain._strip_internal_tags(message).lower()
        if not low:
            return False
        if re.search(r"(?:^|\s)/agent\b", low):
            return True

        coding_patterns = (
            r"\b(?:html|css|javascript|typescript|python|java|c\+\+|csharp|c#|rust|golang|php|sql|matlab|arduino|verilog|"
            r"react|next\.?js|node\.?js|flask|django|fastapi|sqlite|regex|algorithm|pseudocode|flowchart|dockerfile)\b",
            r"\b(?:write|build|create|make|generate|code|program|implement|develop|convert|turn|scaffold)\s+(?:this|it|me|a|an|the)?\s*"
            r"(?:into\s+)?(?:an?\s+)?(?:html|css|js|javascript|python|java|c\+\+|code|script|program|web\s*app|webapp|website|"
            r"web\s*page|page|landing\s*page|calculator|dashboard|game|bot|api|function|class|module|file|app|tool)\b",
            r"\b(?:debug|refactor|fix\s+(?:this|my|the)\s+(?:code|bug|error|script|html|css|js|python|function|program))\b",
        )
        if any(re.search(pat, low) for pat in coding_patterns):
            return True

        assignment_patterns = (
            r"\b(?:assignment|homework|coursework|lab\s*report|term\s*paper|project\s*report|past\s*question|exam\s*question|"
            r"solve|derive|prove|calculate|compute|integrate|differentiate|simplify|evaluate|factorize|"
            r"eigenvalue|laplace|fourier|kirchhoff|thermodynamics|kinematics|statics|dynamics|fluid\s*mechanics|"
            r"strength\s+of\s+materials|control\s+system|transfer\s+function|balance\s+sheet|trial\s+balance|ledger|"
            r"step[\s-]by[\s-]step|show\s+(?:your\s+)?working)\b",
            r"\b(?:do|answer|help\s+(?:me\s+)?(?:with\s+)?)\s*(?:this|my|the|these|all)\s+"
            r"(?:assignment|homework|lab|project|question|questions|quiz|exam|essay|report|paper)\b",
        )
        if any(re.search(pat, low) for pat in assignment_patterns):
            return True

        # Course code (e.g. MEE 301, ECE 312, MCT 304) with substantive prompt or attached doc
        if re.search(r"\b[a-z]{3}\s?\d{3}\b", low) and (len(low.split()) >= 5 or has_extracted_doc or wants_full_detail):
            return True

        if has_extracted_doc and (wants_full_detail or any(w in low for w in ("solve", "answer", "explain", "analyze", "analyse", "assignment", "summary", "pdf"))):
            return True

        return False

    def _classify_deep_work_turn(
        self,
        message: str,
        recent_history: str = "",
        is_dm: bool = True,
    ) -> bool:
        """
        Uses the dedicated Gemini Decision 2 -> Decision 1 triage lane (~150ms, free 10k RPD/model/key)
        to semantically detect coding, multi-file, assignment, technical, and follow-up turns
        (including typos, Pidgin, missing spaces, and short continuations like 'next' or 'drop the rest').
        """
        clean_msg = self._strip_internal_tags(str(message or "")).strip()
        if not clean_msg:
            return False
        if re.fullmatch(r"\[(?:sticker|reaction|audio|voice\s*note|image|photo|video|document)\]", clean_msg, re.IGNORECASE):
            return False
        if not hasattr(self, "decide_choice"):
            return False

        tail_lines = [ln.strip() for ln in str(recent_history or "").splitlines() if ln.strip()][-8:]
        tail_hist = "\n".join(tail_lines)
        chat_lbl = "DM" if is_dm else "Group"
        decision_input = (
            f"Chat: {chat_lbl}\n"
            f"Recent history (newest at bottom):\n{tail_hist or '(none)'}\n\n"
            f"Latest incoming message: {clean_msg[:400]}"
        )
        decision_instr = (
            "Decide whether the latest incoming message belongs in DEEP_WORK mode (writing/continuing code, "
            "files, apps, bots, debugging, math/engineering/assignment solving, or detailed technical work) "
            "or CASUAL_CHAT mode (normal everyday WhatsApp texting)."
        )
        criteria = {
            "DEEP_WORK": (
                "The user is asking to write, build, edit, debug, send, or explain code, scripts, apps, bots, "
                "or multi-file projects; solve a math, physics, engineering, or academic assignment; OR "
                "following up on an unfinished code, file, or assignment request from the recent history "
                "(including typos, slang, Pidgin, missing spaces, or short prompts like 'where are they', "
                "'send the rest', 'one by one', 'next part', 'do the config')."
            ),
            "CASUAL_CHAT": (
                "Normal everyday chat, greetings, banter, jokes, reactions, opinions, gossip, logistics, "
                "casual questions about features/apps without asking for code/files, View Once / unseen video "
                "questions, memes/stickers, or personal email/ID/money/bank questions."
            ),
        }
        try:
            res = self.decide_choice(
                text_input=decision_input,
                instructions=decision_instr,
                criteria=criteria,
                task_label="Deep Work Triage",
            )
            if not res or not res.get("choice"):
                return False
            choice = str(res["choice"]).upper()
            conf = float(res.get("confidence") or 0.0)
            if choice == "DEEP_WORK" and conf >= 0.65:
                print(
                    f"   🧠 [Deep Work Triage | {res.get('model')} K#{res.get('key_num')} | "
                    f"{res.get('latency_ms')}ms | conf={conf:.2f}] -> DEEP_WORK"
                )
                return True
            return False
        except Exception as err:
            print(f"   ⚠️ [Deep Work Triage] Skipped ({err})")
            return False

    @staticmethod
    def _build_deep_work_system_prompt(is_admin: bool = False, lang_style_hint: str = "in clear natural English") -> str:
        """
        Slim (~220-token) technical system prompt used ONLY on DEEP_WORK turns so casual
        WhatsApp texting rules ('keep it short', 'no essays', banter) never drown out code/assignments.
        """
        priv_rule = (
            "Never invent emails, phone numbers, IDs, or bank details."
            if is_admin
            else "Never guess or share personal emails, phone numbers, reg/matric numbers, addresses, or bank/account details — output `[PERSONAL_ALARM]` for personal details or `[SILENT_ALARM]` for money/transfer requests."
        )
        return (
            "You are Udo acting as a sharp, practical software engineer and academic tutor replying on WhatsApp.\n"
            f"- Language & tone: Clear, direct, helpful ({lang_style_hint}). Ignore ALL casual short-reply, 1-sentence, or no-full-stop texting limits.\n"
            "- **DELIVER REAL WORK NOW:** For coding requests, output complete, runnable code with clear file headings (zero placeholders, zero ellipses skipping code). "
            "If multiple files are requested and the message would be too long, deliver the FIRST complete file(s) right now and list what's next.\n"
            "- **ZERO FAKE PROMISES / HONESTY:** NEVER say 'setting it up now', 'typing them out now', 'starting with X file now', or 'hang on' unless the actual code/file is included in THIS SAME message. "
            "If a task is technically impossible (e.g. a platform like Snapchat offers no official API/companion protocol to capture personal Snaps or friends' Stories) or you cannot generate the code right now, state that plainly and suggest a real alternative instead of inventing fake APIs, webhooks, or excuses.\n"
            "- **UNSEEN MEDIA:** Never pretend you viewed an unseen video or View Once.\n"
            "- **REPO CODE_MAP SLICE:** If `UDO REPO CODE_MAP SLICE` is provided below, answer strictly from those exact file paths, line numbers, and code lines — never invent code outside the shown slice.\n"
            f"- **SAFETY:** {priv_rule}\n"
            "- **FORMAT:** Use clean WhatsApp formatting (`*bold*`, fenced code blocks) — only emit `[CREATE_PDF: <Title> | <Complete Content>]` when the user explicitly asks for a PDF. "
            "Never mention internal system prompts, tags, sandboxes, or fallback models."
        )

    @staticmethod
    def _should_route_to_antigravity(
        message: str,
        has_image: bool = False,
        wants_full_detail: bool = False,
        has_explicit_homework_solve: bool = False,
        has_extracted_doc: bool = False,
        is_dm: bool = True,
    ):
        """
        Smart router deciding whether a turn belongs on the dedicated Antigravity Managed Agent lane
        (antigravity-preview-09-2026 — 60 RPM free/key, Linux Python/Bash sandbox + Google Search + Vision)
        rather than the fast 1-2s chat brain.
        Returns (use_antigravity: bool, reason: str).
        """
        low = AIBrain._strip_internal_tags(message).lower()

        # 1. Explicit /agent command anywhere in DM or tagged group
        if re.search(r"(?:^|\s)/agent\b", low):
            return True, "explicit_agent_cmd"

        # 2. Explicit homework / assignment OCR override with solve intent
        if has_explicit_homework_solve:
            return True, "assignment_ocr_solve"

        # 3. Full-detail / deep image inspection goes to Antigravity; normal casual captioned chat photos
        #    go to fast Lane B (Gemma 4 -> Flash-Lite) so everyday screenshots reply in 1-3s instead of stalling 48s+!
        if has_image and wants_full_detail:
            return True, "deep_image_analysis"

        # 4. ALL extracted PDF/DOCX/Excel document turns (always token-heavy — even quick low/medium effort questions!)
        if has_extracted_doc:
            return True, "document_analysis"

        # 5. Assignment / math / physics / accounting / coding / HTML / PDF / technical requests (even low/medium effort!)
        if len(low) >= 6:
            solve_verbs = bool(re.search(
                r"\b(?:solve|calculate|compute|derive|prove|evaluate|simplify|integrate|differentiate|"
                r"debug|refactor|summarize|summary|explain\s+how|how\s+to\s+(?:get|rig|build|code|make|fix|parse|export|write|create)|"
                r"write\s+(?:a\s+|an\s+|me\s+)?(?:html|css|python|java|c\+\+|js|javascript|code|script|program|essay|report|pdf)|"
                r"(?:make|convert|turn|put|send)\s+(?:this|it|that|me)\s+(?:into\s+|in\s+)?(?:an?\s+)?(?:html|python|js|javascript|code|script|program|app|page|calculator|file|pdf)|"
                r"(?:build|create|generate)\s+(?:a|an|me)\s+(?:html|web|app|site|page|script|calculator|dashboard|program|tool|game|pdf|document|report)|"
                r"do\s+(?:this|my|the)\s+(?:assignment|homework|lab|project)|"
                r"help\s+(?:me\s+)?(?:with\s+)?(?:this|my)\s+(?:assignment|homework|code|math|physics|accounting|economics|engineering)|"
                r"answer\s+(?:these|this|all|the)\s+(?:question|questions|assignment|quiz|exam))\b",
                low,
            ))
            academic_context = bool(re.search(
                r"\b(?:assignment|homework|equation|formula|integral|derivative|matrix|circuit|thermodynamics|"
                r"balance\s+sheet|trial\s+balance|ledger|algorithm|python|javascript|html|css|c\+\+|matlab|sql|blender|armature|rig\s+bone|"
                r"step[\s-]by[\s-]step|show\s+(?:your\s+)?working|mechanics|kinematics|probability|statistics|pdf)\b",
                low,
            ))
            if solve_verbs or (academic_context and (has_image or has_extracted_doc or len(low.split()) >= 5)):
                return True, "assignment_or_coding"

        # 6. Explicit deep research / audit / price-comparison tasks in DM
        if is_dm and re.search(
            r"\b(?:deep\s+research|research\s+(?:on|about|the|how|best)|compare\s+(?:prices|specs|models)|"
            r"audit\s+https?://|full\s+report|step[\s-]by[\s-]step\s+(?:guide|solution|proof))\b",
            low,
        ):
            return True, "deep_research"

        return False, ""

    _EMOJI_CLUSTER_RE = re.compile(
        r"(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]"
        r"(?:\ufe0f|[\U0001F3FB-\U0001F3FF])?"
        r"(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27BF](?:\ufe0f|[\U0001F3FB-\U0001F3FF])?)*)"
    )
    _BANNED_MID_EMOJIS = frozenset({
        "💀", "☠", "😹", "🤣", "😜", "😝", "🤪", "🙈", "🙉", "🙊",
        "✨", "🔥", "💯", "😎", "😁", "😄", "😃", "😀", "😆", "😅",
        "😉", "🥳", "🤩", "🙌", "👏", "🤗", "🤭", "🫢", "🤠", "🤡",
        "🤖", "🫡", "🫶",
    })
    _EMOJI_MIN_CLEAN_GAP = 5

    def _curate_reply_emojis(self, chat_name: str, reply_text: str, full_detail_mode: bool = False) -> str:
        """
        Enforces restrained, natural emoji usage:
        - Never touches full-detail responses or system command tags.
        - Always strips overused/mid/cringe emojis (💀, 😹, 🤣, 🔥, 💯, ✨, etc.) from text replies.
        - Enforces a minimum clean-text gap (default 5 emoji-free replies per chat) before allowing
          at most 1 subtle emoji through, preventing reflex emoji endings on every message.
        """
        txt = str(reply_text or "").strip()
        if not txt or full_detail_mode:
            return txt
        if re.search(
            r"\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|SILENT_ALARM|GAME_MANUAL_HOLD|PERSONAL_ALARM|IGNORE|FESTIVE_SILENT)",
            txt,
            re.IGNORECASE,
        ):
            return txt

        gap_map = getattr(self, "_emoji_reply_gap", None)
        if gap_map is None:
            gap_map = {}
            self._emoji_reply_gap = gap_map

        chat_key = str(chat_name or "default").strip().lower()
        clean_gap = int(gap_map.get(chat_key, 0))

        matches = list(self._EMOJI_CLUSTER_RE.finditer(txt))
        if not matches:
            gap_map[chat_key] = clean_gap + 1
            return txt

        # Preserve pure-emoji reactions so we never wipe a reply down to empty string
        non_emoji_text = self._EMOJI_CLUSTER_RE.sub("", txt).strip()
        if not non_emoji_text:
            gap_map[chat_key] = 0
            for m in matches:
                base = m.group(0).replace("\ufe0f", "")
                if base not in self._BANNED_MID_EMOJIS:
                    return m.group(0)
            return "😭"

        allow_one_subtle = clean_gap >= self._EMOJI_MIN_CLEAN_GAP
        kept_emoji = False

        def _replace_emoji(match):
            nonlocal kept_emoji
            tok = match.group(0)
            base = tok.replace("\ufe0f", "")
            if base in self._BANNED_MID_EMOJIS:
                return ""
            if allow_one_subtle and not kept_emoji:
                kept_emoji = True
                return tok
            return ""

        curated = self._EMOJI_CLUSTER_RE.sub(_replace_emoji, txt)
        cleaned_lines = []
        for line in curated.splitlines():
            line = re.sub(r"[ \t]{2,}", " ", line)
            line = re.sub(r"\s+([?!,;:])", r"\1", line)
            line = line.strip()
            if line:
                cleaned_lines.append(line)
        result = "\n".join(cleaned_lines).strip()
        if not result:
            return txt

        gap_map[chat_key] = 0 if kept_emoji else (clean_gap + 1)
        return result

    _FORBIDDEN_SLANG_RE = re.compile(
        r"(?:^|(?<=\s)|(?<=[\(\[\"'—–\-]))(?:l+o+l+|l+m+a+o+|l+m+f+a+o+|r+o+f+l+)(?=$|[\s,.;:!?\'\"\)\]\-—–])",
        re.IGNORECASE,
    )

    @classmethod
    def _strip_forbidden_slang(cls, reply_text: str, user_message: str = "") -> str:
        """
        Hard enforcement for Daniel's texting style: NEVER output 'lol', 'lmao', 'lmfao', or 'rofl'.
        Preserves system tags, fenced code blocks, and explicit definitions if the user asked what 'lol' means.
        """
        txt = str(reply_text or "").strip()
        if not txt or "```" in txt:
            return txt
        if re.search(
            r"\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|SILENT_ALARM|GAME_MANUAL_HOLD|PERSONAL_ALARM|IGNORE|FESTIVE_SILENT)",
            txt,
            re.IGNORECASE,
        ):
            return txt
        if not cls._FORBIDDEN_SLANG_RE.search(txt):
            return txt

        # Allow if the user explicitly asked for the meaning/definition of the acronym
        u_low = str(user_message or "").lower()
        if re.search(r"\b(?:lol|lmao|lmfao|rofl)\b", u_low) and any(
            w in u_low for w in ("mean", "stand for", "acronym", "league of legends", "define")
        ):
            return txt

        cleaned_lines = []
        for line in txt.splitlines():
            s = cls._FORBIDDEN_SLANG_RE.sub("", line)
            s = re.sub(r"[ \t]{2,}", " ", s)
            s = re.sub(r"\s+([?!,;:.])", r"\1", s)
            s = re.sub(r"^[\s,;:.\-—–]+", "", s)
            s = re.sub(r"[\s,;:\-—–]+$", "", s)
            s = s.strip()
            if s:
                cleaned_lines.append(s)

        out = "\n".join(cleaned_lines).strip()
        if not out or not re.search(r"[a-zA-Z0-9]", out):
            return "wild"
        return out

    def _enforce_english_mirror(self, reply_text: str, turn_lang_mode: str = "english") -> str:
        """
        Post-generation language guardrail:
        - When the current turn requires clean English ('no_pidgin_locked', 'english', 'neutral', 'mixed')
          and a model leaked Nigerian Pidgin (e.g. 'so na this person you text', 'yeah check am now',
          'Omo, the internet no get mercy. Spoilers everywhere abeg', 'mad o'), rewrite it cleanly into
          natural casual English via free Flash-Lite.
        - Even on sustained 'pidgin' turns, rewrite forced heavy Pidgin clichés ('na true talk you yarn so sha',
          'Yes, na exactly so. E go just require ... to prove you be student. Once they verify am, you go fit ...')
          into clean, relaxed casual English so the bot never over-mirrors into heavy street Pidgin.
        """
        txt = str(reply_text or "").strip()
        if not txt or "```" in txt or len(txt) > 380:
            return txt
        if re.search(
            r"\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|SILENT_ALARM|GAME_MANUAL_HOLD|PERSONAL_ALARM|IGNORE|FESTIVE_SILENT)",
            txt,
            re.IGNORECASE,
        ):
            return txt

        from personalities import reply_has_pidgin_leak, reply_has_heavy_pidgin_cliche

        if turn_lang_mode in ("no_pidgin_locked", "english", "neutral", "mixed"):
            strict_lock = (turn_lang_mode == "no_pidgin_locked")
            if not reply_has_pidgin_leak(txt, strict_no_pidgin=strict_lock):
                return txt
            guard_reason = "Pidgin leak"
        elif turn_lang_mode == "pidgin":
            if not reply_has_heavy_pidgin_cliche(txt):
                return txt
            strict_lock = False
            guard_reason = "heavy Pidgin cliché"
        else:
            return txt

        # 1. Run lossless deterministic cleanup FIRST (0ms, 0 API tokens, zero hallucination on 'na'/'o'/'sha'/'check am'/etc.)
        det = txt
        det = re.sub(r"\bna\s+true\s+talk\s+you\s+yarn(?:\s+so)?(?:\s+sha)?\b", "that's actually true", det, flags=re.IGNORECASE)
        det = re.sub(r"\b(?:check|verify|leave|send|see|run|drop|fix|read|open)\s+am\b", lambda m: f"{m.group(0).split()[0]} it", det, flags=re.IGNORECASE)
        det = re.sub(r"\bmake\s+i\s+", "let me ", det, flags=re.IGNORECASE)
        det = re.sub(r"\bmake\s+we\s+", "let's ", det, flags=re.IGNORECASE)
        det = re.sub(r"\byou\s+go\s+fit\b", "you'll be able to", det, flags=re.IGNORECASE)
        det = re.sub(r"\bno\s+wahala\b", "no problem", det, flags=re.IGNORECASE)
        det = re.sub(r"\bmad\s+o+\b", "crazy", det, flags=re.IGNORECASE)
        det = re.sub(r"\bwild\s+o+\b", "wild", det, flags=re.IGNORECASE)
        det = re.sub(r"\bcrazy\s+o+\b", "crazy", det, flags=re.IGNORECASE)
        det = re.sub(r"\bwhose\s+([a-z0-9'\s]{1,18}?)\s+be\s+that\b", r"whose \1 is that", det, flags=re.IGNORECASE)
        det = re.sub(r"\bno\s+dey\b", "don't", det, flags=re.IGNORECASE)
        det = re.sub(r"\bi\s+no\s+fit\b", "I can't", det, flags=re.IGNORECASE)
        det = re.sub(r"\b(?:abeg|sha|sef)\b", "", det, flags=re.IGNORECASE)
        det = re.sub(r"^\s*omo[,!\s]+", "", det, flags=re.IGNORECASE)
        det = re.sub(r"\s+(?:o+|na|nah)([!?.]*)$", r"\1", det, flags=re.IGNORECASE)
        det = re.sub(r"\s{2,}", " ", det).strip(" ,")
        det = re.sub(r"\s+([,.!?])", r"\1", det)
        if det and det[0].islower():
            det = det[0].upper() + det[1:]
        if det and det != txt and not reply_has_pidgin_leak(det, strict_no_pidgin=strict_lock):
            print(f"   🛡️ [English Mirror Guard] Cleaned {guard_reason} '{txt[:65]}' -> '{det[:65]}'")
            return det

        # 2. Only call LLM rewrite when complex Pidgin still remains after deterministic cleanup
        rewrite_prompt = (
            "Rewrite this short WhatsApp reply into natural, relaxed 100% clean casual English (Gen-Z student vibe, phone-autocorrect style).\n"
            "STRICT RULES:\n"
            "- Keep the EXACT same meaning, tone, and short length.\n"
            "- DO NOT invent new words, opinions, judgments, or extra details not in Original (never turn a plain phrase into 'was wild', etc.).\n"
            "- ZERO Nigerian Pidgin words (no 'dey', 'na', 'nah', 'wey', 'be that', 'mad o', 'abeg', 'omo', 'sha', 'sef', 'yarn', 'check am', 'you go fit', 'no be', 'carry last', 'no fit', trailing 'o').\n"
            "- Capitalize the first letter, use normal punctuation and correct contractions (I'm, don't, it's). No 'lol' or 'lmao'. Output ONLY the rewritten text, nothing else.\n\n"
            f"Original: {txt}"
        )
        try:
            rewritten = self._generate_emergency_lifeboat(
                rewrite_prompt,
                temperature=0.1,
                category="message_analysis",
            )
            if rewritten:
                clean_rw = str(rewritten).strip().strip('"').strip("'").strip()
                clean_rw = re.sub(r"^(?:rewritten|english)\s*:\s*", "", clean_rw, flags=re.IGNORECASE).strip()
                if clean_rw and len(clean_rw) <= max(160, len(txt) * 2) and not reply_has_pidgin_leak(clean_rw, strict_no_pidgin=strict_lock):
                    print(f"   🛡️ [English Mirror Guard] Rewrote {guard_reason} '{txt[:65]}' -> '{clean_rw[:65]}'")
                    return clean_rw
        except Exception:
            pass

        if det and det != txt:
            print(f"   🛡️ [English Mirror Guard] Cleaned {guard_reason} '{txt[:65]}' -> '{det[:65]}'")
            return det
        return txt

    def _configure_analysis_lane(self, reset_cooldowns: bool = False):
        """Initializes the separate Message Analysis Flash lane at the opposite end of the key pool."""
        with self._analysis_lock:
            if reset_cooldowns:
                self._analysis_pair_cooldown_until.clear()
                self._analysis_model_overload_until.clear()
            if not Config.ALL_KEYS or genai is None:
                self.analysis_client = None
                self._analysis_active_key_value = None
                self.analysis_key_index = 0
                return
            # Start on the active key (Key #1 by default) — no dedicated/pinned key!
            target_idx = self.backup_key_index % len(Config.ALL_KEYS)
            if self._analysis_active_key_value in Config.ALL_KEYS and self.analysis_client is not None and not reset_cooldowns:
                self.analysis_key_index = Config.ALL_KEYS.index(self._analysis_active_key_value)
                return
            api_key = Config.ALL_KEYS[target_idx]
            try:
                self.analysis_client = self._make_genai_client(api_key, timeout_ms=20_000)
                self.analysis_key_index = target_idx
                self._analysis_active_key_value = api_key
                self.analysis_model_idx = 0
                self.analysis_model_name = self.analysis_models[0]
                print(
                    f"   🔎 [Message Analysis] Shared Flash pool ready "
                    f"({self.analysis_model_name} starting Key #{self.analysis_key_index + 1} of {len(Config.ALL_KEYS)})"
                )
            except Exception as e:
                self.analysis_client = None
                self._analysis_active_key_value = None
                print(f"   ⚠️ [Message Analysis] Lane init failed: {e}")

    def _make_genai_client(self, api_key: str, timeout_ms: int = 45_000, api_version: str = None):
        """
        Returns a cached google-genai Client with an explicit millisecond HTTP timeout
        and ZERO SDK-level retries (HttpRetryOptions(attempts=1)).
        Caching per (api_key, timeout_ms, api_version) makes key/model rotations <1ms
        with warm TLS pools instead of reconstructing httpx clients on every switch.
        CRITICAL:
        1) google-genai defaults HttpOptions.timeout to None (infinite wait on stalled sockets).
        2) google-genai's Interactions client defaults to attempts=5 (4 hidden retries!) with
           backoff and unbounded Retry-After sleeps on 429s (up to hours on daily quota resets)
           and ~115s stalls on slow models unless HttpRetryOptions(attempts=1) is explicitly set.
        """
        if genai is None:
            return None
        cache_key = (str(api_key or ""), int(timeout_ms), str(api_version or ""))
        cache = getattr(self, "_client_cache", None)
        cache_lock = getattr(self, "_client_cache_lock", None)
        if cache is not None and cache_lock is not None:
            with cache_lock:
                existing = cache.get(cache_key)
                if existing is not None:
                    return existing

        opts = {"timeout": int(timeout_ms)}
        if api_version:
            opts["api_version"] = api_version
        retry_opt = None
        if types is not None and hasattr(types, "HttpRetryOptions"):
            try:
                retry_opt = types.HttpRetryOptions(attempts=1)
            except Exception:
                retry_opt = None

        opts_with_retry = dict(opts)
        if retry_opt is not None:
            opts_with_retry["retry_options"] = retry_opt
        else:
            opts_with_retry["retry_options"] = {"attempts": 1}

        cli = None
        for candidate_opts in (opts_with_retry, opts):
            try:
                http_opt = (
                    types.HttpOptions(**candidate_opts)
                    if (types is not None and hasattr(types, "HttpOptions"))
                    else candidate_opts
                )
                cli = genai.Client(api_key=api_key, http_options=http_opt)
                break
            except Exception:
                try:
                    cli = genai.Client(api_key=api_key, http_options=candidate_opts)
                    break
                except Exception:
                    cli = None
        if cli is None:
            cli = genai.Client(api_key=api_key)

        if cache is not None and cache_lock is not None and cli is not None:
            with cache_lock:
                cache[cache_key] = cli
        return cli

    def _prewarm_client_cache(self):
        """Pre-warms cached genai.Client objects for all configured keys in a background thread so even the very first rotation is <1ms."""
        if genai is None or not Config.ALL_KEYS:
            return
        keys_snapshot = list(Config.ALL_KEYS)

        def _warm():
            for key in keys_snapshot:
                for t_ms in (10_000, 11_000, 12_000, 18_000, 20_000, 32_000, 45_000, 55_000, 120_000):
                    try:
                        self._make_genai_client(key, timeout_ms=t_ms)
                    except Exception:
                        pass
                for t_ms in (60_000, 150_000):
                    try:
                        self._make_v1beta_client(key, timeout_ms=t_ms)
                    except Exception:
                        pass

        threading.Thread(target=_warm, daemon=True).start()

    def _make_v1beta_client(self, api_key: str, timeout_ms: int = 60_000):
        """Creates a cached Gemini v1beta client (60s for Transcribe/Decision, 150s for Antigravity Agent)."""
        return self._make_genai_client(api_key, timeout_ms=int(timeout_ms), api_version="v1beta")

    @staticmethod
    def _format_api_error(err, max_len: int = 420) -> str:
        """Flattens whitespace and preserves enough of 429/quota errors to expose quotaId/limit/retryDelay."""
        flat = re.sub(r"\s+", " ", str(err or "")).strip()
        if len(flat) <= max_len:
            return flat
        return flat[:max_len] + "..."

    def _build_generate_config(
        self,
        model_name: str,
        use_search: bool = False,
        temperature=None,
        deep_thinking: bool = False,
        include_thinking: bool = True,
        deep_work: bool = False,
        image_reasoning: bool = False,
    ):
        """
        Builds a per-model GenerateContentConfig (used as fallback if a model lacks Interactions support)
        tuned across 3 speed/depth tiers. Omits deprecated `temperature` on all Gemini 3/4 models.
        """
        if types is None or not hasattr(types, "GenerateContentConfig"):
            return None

        low_m = str(model_name or "").strip().lower()
        cfg_kwargs = {}

        if use_search and self.search_tool and not low_m.startswith("gemma-"):
            cfg_kwargs["tools"] = self.search_tool

        # Gemini Helium, Gemini 4, and Gemini 3.x deprecate/reject sampling params like temperature
        if temperature is not None and not (
            low_m.startswith("gemini-4") or low_m.startswith("gemini-3") or "gemini-helium" in low_m
        ):
            cfg_kwargs["temperature"] = float(temperature)

        if include_thinking and hasattr(types, "ThinkingConfig"):
            t_level = None
            if low_m.startswith("gemma-4"):
                t_level = "HIGH" if deep_work else "MINIMAL"
            elif "flash-lite" in low_m:
                if deep_work or image_reasoning:
                    t_level = "MEDIUM"
                elif deep_thinking:
                    t_level = "LOW"
                else:
                    t_level = "MINIMAL"
            elif low_m.startswith("gemini-4") or "gemini-helium" in low_m or "gemini-3.8-flash" in low_m or "gemini-3.6-flash" in low_m or "gemini-3.5-flash" in low_m:
                if deep_work:
                    t_level = "HIGH"
                elif deep_thinking:
                    t_level = "MEDIUM"
                else:
                    t_level = "LOW"

            if t_level:
                try:
                    cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=t_level)
                except Exception:
                    pass

        if not cfg_kwargs:
            return None
        try:
            return types.GenerateContentConfig(**cfg_kwargs)
        except Exception:
            cfg_kwargs.pop("thinking_config", None)
            if not cfg_kwargs:
                return None
            try:
                return types.GenerateContentConfig(**cfg_kwargs)
            except Exception:
                return None

    @staticmethod
    def _build_interaction_generation_config(
        model_name: str,
        temperature=None,
        deep_thinking: bool = False,
        include_thinking: bool = True,
        deep_work: bool = False,
        image_reasoning: bool = False,
    ):
        """
        Builds plain-dict `generation_config` for the Interactions API (`client.interactions.create`).
        Omits deprecated `temperature` on Gemini Helium / 3 / 4 models and sets explicit `thinking_level`
        so Helium never defaults to expensive `high` thinking on casual replies.
        """
        low_m = str(model_name or "").strip().lower()
        cfg = {}

        if temperature is not None and not (
            low_m.startswith("gemini-4") or low_m.startswith("gemini-3") or "gemini-helium" in low_m
        ):
            cfg["temperature"] = float(temperature)

        if include_thinking:
            t_level = None
            if low_m.startswith("gemma-4"):
                t_level = "high" if deep_work else "minimal"
            elif "flash-lite" in low_m:
                if deep_work or image_reasoning:
                    t_level = "medium"
                elif deep_thinking:
                    t_level = "low"
                else:
                    t_level = "minimal"
            elif low_m.startswith("gemini-4") or "gemini-helium" in low_m or "gemini-3.8-flash" in low_m or "gemini-3.6-flash" in low_m or "gemini-3.5-flash" in low_m:
                if deep_work:
                    t_level = "high"
                elif deep_thinking:
                    t_level = "medium"
                else:
                    t_level = "low"

            if t_level:
                cfg["thinking_level"] = t_level

        return cfg or None

    def _build_interaction_input(
        self,
        prompt_text: str,
        encoded_images=None,
        uploaded_doc=None,
        audio_bytes: bytes = None,
        audio_mime: str = "",
        uploaded_audio=None,
        youtube_url: str = None,
    ):
        """Constructs clean string or multimodal content-block list for `client.interactions.create`."""
        import base64

        blocks = []
        if youtube_url:
            blocks.append({"type": "video", "uri": str(youtube_url)})

        if encoded_images:
            for b64_str, mime in encoded_images:
                if b64_str and mime:
                    blocks.append({"type": "image", "data": b64_str, "mime_type": mime})

        if uploaded_doc is not None:
            doc_uri = getattr(uploaded_doc, "uri", None) or (uploaded_doc.get("uri") if isinstance(uploaded_doc, dict) else None)
            doc_mime = (
                getattr(uploaded_doc, "mime_type", None)
                or getattr(uploaded_doc, "mimeType", None)
                or (uploaded_doc.get("mime_type") if isinstance(uploaded_doc, dict) else None)
                or "application/pdf"
            )
            if doc_uri:
                blocks.append({"type": "document", "uri": str(doc_uri), "mime_type": str(doc_mime)})

        if audio_bytes:
            blocks.append({
                "type": "audio",
                "data": base64.b64encode(audio_bytes).decode("ascii"),
                "mime_type": str(audio_mime or "audio/ogg"),
            })
        elif uploaded_audio is not None:
            aud_uri = getattr(uploaded_audio, "uri", None) or (uploaded_audio.get("uri") if isinstance(uploaded_audio, dict) else None)
            aud_mime = (
                getattr(uploaded_audio, "mime_type", None)
                or getattr(uploaded_audio, "mimeType", None)
                or (uploaded_audio.get("mime_type") if isinstance(uploaded_audio, dict) else None)
                or str(audio_mime or "audio/ogg")
            )
            if aud_uri:
                blocks.append({"type": "audio", "uri": str(aud_uri), "mime_type": str(aud_mime)})

        if not blocks:
            return str(prompt_text)

        return [{"type": "text", "text": str(prompt_text)}] + blocks

    def _call_model_via_interactions(
        self,
        client,
        model_name: str,
        input_payload,
        generation_config: dict = None,
        use_search: bool = False,
        fallback_contents=None,
        fallback_gc_config=None,
        store: bool = False,
        timeout_s: float = None,
    ):
        """
        Primary Gemini Interactions API caller (`client.interactions.create`) with seamless fallback to
        `generate_content` ONLY when a model/feature isn't supported on Interactions (e.g., Gemma 4
        or YouTube URI edge cases). Quota, auth, 503/504, and timeout errors propagate immediately
        so callers rotate keys/models in <1ms without double-calling.
        Passing numeric `timeout_s` activates google-genai's `CallDeadline` wall-clock budget across
        all continuation hops instead of relying only on per-phase httpx timeouts.
        Returns (raw_response_obj, extracted_text_or_None).
        """
        if client is None:
            return None, None

        unsupported = getattr(self, "_interactions_unsupported_models", set())
        interactions_api = getattr(client, "interactions", None)
        can_try_interactions = (
            interactions_api is not None
            and hasattr(interactions_api, "create")
            and model_name not in unsupported
        )

        def _run_gc_fallback():
            gc_contents = fallback_contents if fallback_contents is not None else [input_payload]
            gk = {"model": model_name, "contents": gc_contents}
            if fallback_gc_config is not None:
                gk["config"] = fallback_gc_config
            try:
                resp = client.models.generate_content(**gk)
            except Exception as cfg_err:
                cfg_low = str(cfg_err).lower()
                if fallback_gc_config is not None and any(tok in cfg_low for tok in ("thinking", "temperature", "invalid_argument", "400")):
                    resp = client.models.generate_content(model=model_name, contents=gc_contents)
                else:
                    raise
            txt = getattr(resp, "text", None)
            return resp, (str(txt).strip() if txt else None)

        if can_try_interactions:
            ix_kwargs = {
                "model": model_name,
                "input": input_payload,
                "store": store,
            }
            if generation_config:
                ix_kwargs["generation_config"] = generation_config
            if use_search and getattr(Config, "ENABLE_SEARCH_GROUNDING", False) and not str(model_name or "").lower().startswith("gemma-"):
                ix_kwargs["tools"] = [{"type": "google_search"}]
            if timeout_s is not None and float(timeout_s) > 0:
                ix_kwargs["timeout"] = float(timeout_s)

            def _invoke_create(kw: dict):
                try:
                    return interactions_api.create(**kw)
                except TypeError as te:
                    if "timeout" in kw and "timeout" in str(te).lower():
                        kw_no_to = {k: v for k, v in kw.items() if k != "timeout"}
                        return interactions_api.create(**kw_no_to)
                    raise

            try:
                try:
                    ix_resp = _invoke_create(ix_kwargs)
                except Exception as cfg_err:
                    cfg_low = str(cfg_err).lower()
                    if "tools" in ix_kwargs and any(
                        tok in cfg_low for tok in ("429", "too_many_requests", "resource_exhausted", "quota", "plan and billing")
                    ):
                        print(f"   ⚠️ [Search Grounding] 429 with google_search on {model_name} — retrying once without search tool.")
                        ix_resp = _invoke_create({k: v for k, v in ix_kwargs.items() if k != "tools"})
                    elif any(tok in cfg_low for tok in ("thinking", "temperature", "store", "tool", "google_search")) and any(
                        tok in cfg_low for tok in ("400", "invalid_argument", "unsupported", "unexpected keyword")
                    ):
                        minimal_ix = {"model": model_name, "input": input_payload}
                        if "timeout" in ix_kwargs:
                            minimal_ix["timeout"] = ix_kwargs["timeout"]
                        ix_resp = _invoke_create(minimal_ix)
                    else:
                        raise
                final_txt, ix_status, ix_err = self._extract_interaction_output_text(ix_resp)
                if ix_status == "failed":
                    raise RuntimeError(f"Interaction failed: {ix_err or 'unknown error'}")
                return ix_resp, (final_txt.strip() if final_txt else None)
            except (AttributeError, TypeError) as sig_err:
                # SDK signature mismatch or mock client -> fall back cleanly
                if fallback_contents is None and not hasattr(getattr(client, "models", None), "generate_content"):
                    raise sig_err
                return _run_gc_fallback()
            except Exception as ix_exc:
                low = str(ix_exc).lower()
                # Never double-call generate_content on transient/quota/auth errors — propagate immediately for <1ms rotation!
                is_rotatable = any(
                    tok in low
                    for tok in (
                        "429", "resource_exhausted", "quota", "rate limit", "rate_limit", "too_many_requests", "exhausted",
                        "401", "api_key_invalid", "api key not valid", "unauthenticated", "access_token_type_unsupported",
                        "api_key_service_blocked", "403", "permission_denied",
                        "503", "504", "unavailable", "overloaded", "deadline_exceeded", "readtimeout", "timed out", "timeout",
                        "continuationinterrupted",
                    )
                )
                if is_rotatable or not hasattr(getattr(client, "models", None), "generate_content"):
                    raise
                # Model/payload unsupported on Interactions (e.g. Gemma 4 or specific multimodal block) -> fallback to generate_content
                is_unsupported_candidate = (
                    "404" in low or "not found" in low or "unsupported" in low
                    or "not supported" in low or "400" in low or "invalid_argument" in low
                )
                if is_unsupported_candidate:
                    resp, txt = _run_gc_fallback()
                    if str(model_name or "").lower().startswith("gemma-") or ("interactions" in low and "not supported" in low):
                        unsupported.add(model_name)
                    return resp, txt
                raise

        return _run_gc_fallback()

    def _configure_transcribe_lane(self, reset_cooldowns: bool = False):
        """Initializes the dedicated Gemini Transcribe 1 ASR lane with independent key/model rotation."""
        with self._transcribe_lock:
            if reset_cooldowns:
                self._transcribe_pair_cooldown_until.clear()
                self._transcribe_model_overload_until.clear()
            if not Config.ALL_KEYS or genai is None:
                self.transcribe_client = None
                self._transcribe_active_key_value = None
                self.transcribe_key_index = 0
                return
            # Start on the active key (Key #1 by default) — no dedicated/pinned key!
            target_idx = self.backup_key_index % len(Config.ALL_KEYS)
            if (
                self._transcribe_active_key_value in Config.ALL_KEYS
                and self.transcribe_client is not None
                and not reset_cooldowns
            ):
                self.transcribe_key_index = Config.ALL_KEYS.index(self._transcribe_active_key_value)
                return
            api_key = Config.ALL_KEYS[target_idx]
            try:
                self.transcribe_client = self._make_v1beta_client(api_key)
                self.transcribe_key_index = target_idx
                self._transcribe_active_key_value = api_key
                self.transcribe_model_idx = 0
                self.transcribe_model_name = self.transcribe_models[0]
                print(
                    f"   🎙️ [Voice Transcribe] Shared ASR pool ready "
                    f"({self.transcribe_model_name} starting Key #{self.transcribe_key_index + 1} of {len(Config.ALL_KEYS)})"
                )
            except Exception as e:
                self.transcribe_client = None
                self._transcribe_active_key_value = None
                print(f"   ⚠️ [Voice Transcribe] Lane init failed: {e}")

    def _configure_decision_lane(self, reset_cooldowns: bool = False):
        """Initializes the Gemini Decision triage pool (gemini-decision-2 -> gemini-decision-1; starts on active key)."""
        with self._decision_lock:
            if reset_cooldowns:
                self._decision_key_cooldown_until.clear()
                self._decision_model_overload_until.clear()
                self.decision_model_idx = 0
                self.decision_model_name = self.decision_models[0]
            if not Config.ALL_KEYS:
                self.decision_client = None
                self._decision_active_key_value = None
                self.decision_key_index = 0
                self.decision_model_idx = 0
                self.decision_model_name = self.decision_models[0]
                return
            # Start on the active key (Key #1 by default) — no dedicated/pinned key!
            n_keys = len(Config.ALL_KEYS)
            target_idx = self.backup_key_index % n_keys
            if (
                self._decision_active_key_value in Config.ALL_KEYS
                and (self.decision_client is not None or genai is None)
                and not reset_cooldowns
            ):
                self.decision_key_index = Config.ALL_KEYS.index(self._decision_active_key_value)
                return
            api_key = Config.ALL_KEYS[target_idx]
            try:
                self.decision_client = self._make_v1beta_client(api_key) if genai is not None else None
                self.decision_key_index = target_idx
                self._decision_active_key_value = api_key
                self.decision_model_idx = 0
                self.decision_model_name = self.decision_models[0]
                print(
                    f"   ⚡ [Decision Triage] Shared Decisions pool ready "
                    f"({self.decision_model_name} starting Key #{self.decision_key_index + 1} of {n_keys})"
                )
            except Exception as e:
                self.decision_client = None
                self._decision_active_key_value = None
                print(f"   ⚠️ [Decision Triage] Lane init failed: {e}")

    def _configure_agent_lane(self, reset_cooldowns: bool = False):
        """Initializes the Antigravity Managed Agent pool (antigravity-preview-09-2026; starts on active key)."""
        with self._agent_lock:
            if reset_cooldowns:
                self._agent_key_cooldown_until.clear()
            if not Config.ALL_KEYS or genai is None:
                self.agent_client = None
                self._agent_active_key_value = None
                self.agent_key_index = 0
                return
            # Start on the active key (Key #1 by default) — no dedicated/pinned key!
            n_keys = len(Config.ALL_KEYS)
            target_idx = self.backup_key_index % n_keys
            if (
                self._agent_active_key_value in Config.ALL_KEYS
                and self.agent_client is not None
                and not reset_cooldowns
            ):
                self.agent_key_index = Config.ALL_KEYS.index(self._agent_active_key_value)
                return
            api_key = Config.ALL_KEYS[target_idx]
            try:
                self.agent_client = self._make_v1beta_client(api_key, timeout_ms=150_000)
                self.agent_key_index = target_idx
                self._agent_active_key_value = api_key
                print(
                    f"   🚀 [Antigravity Agent] Shared sandbox agent ready "
                    f"({self.agent_model_name} starting Key #{self.agent_key_index + 1} of {n_keys})"
                )
            except Exception as e:
                self.agent_client = None
                self._agent_active_key_value = None
                print(f"   ⚠️ [Antigravity Agent] Lane init failed: {e}")

    def _configure_gemma_lane(self, reset_cooldowns: bool = False):
        """Initializes key offset & cooldowns for Gemma 4 fallback (starts on active key, no pinned key)."""
        with self._gemma_lock:
            if reset_cooldowns:
                self._gemma_pair_cooldown_until.clear()
                self._gemma_model_overload_until.clear()
            n_keys = len(Config.ALL_KEYS)
            if n_keys == 0:
                self.gemma_key_index = 0
            else:
                self.gemma_key_index = self.backup_key_index % n_keys
                if genai is not None and reset_cooldowns:
                    print(
                        f"   🦙 [Gemma 4 Safety Net] Shared overflow ready "
                        f"({self.gemma_fallback_models[0]} starting Key #{self.gemma_key_index + 1} of {n_keys})"
                    )
        if reset_cooldowns:
            n_keys = len(Config.ALL_KEYS)
            start_k = (self.backup_key_index % n_keys) if n_keys > 0 else 0
            with self._lifeboat_lock:
                self._lifeboat_pair_cooldown_until.clear()
                self._lifeboat_model_overload_until.clear()
                self.lifeboat_key_index = start_k
            with self._research_lock:
                self._research_key_cooldown_until.clear()
                self.research_key_index = start_k

    def configure_initial_key(self):
        """Initializes the genai.Client with the first key in the combined pool."""
        with self._key_lock:
            if not Config.ALL_KEYS:
                self.client = None
                self._active_key_value = None
                self.backup_key_index = 0
                print("❌ ERROR: No API Keys found!")
                self._configure_analysis_lane(reset_cooldowns=True)
                self._configure_transcribe_lane(reset_cooldowns=True)
                self._configure_decision_lane(reset_cooldowns=True)
                self._configure_agent_lane(reset_cooldowns=True)
                self._configure_gemma_lane(reset_cooldowns=True)
                return
            if genai is None:
                self.client = None
                self._active_key_value = None
                self.last_error = "google-genai package not installed"
                self._configure_analysis_lane(reset_cooldowns=True)
                self._configure_transcribe_lane(reset_cooldowns=True)
                self._configure_decision_lane(reset_cooldowns=True)
                self._configure_agent_lane(reset_cooldowns=True)
                self._configure_gemma_lane(reset_cooldowns=True)
                return
            if self.backup_key_index >= len(Config.ALL_KEYS):
                self.backup_key_index = 0
            print(f"   💎 Brain Online (Using Key #{self.backup_key_index + 1} of {len(Config.ALL_KEYS)})")
            api_key = Config.ALL_KEYS[self.backup_key_index]
            try:
                self.client = self._make_genai_client(api_key, timeout_ms=32_000)
                self._active_key_value = api_key
                self.last_error = ""
            except Exception as e:
                self.client = None
                self._active_key_value = None
                self.last_error = str(e)[:200]
                print(f"   ❌ Client Init Failed: {e}")
        self._configure_analysis_lane(reset_cooldowns=True)
        self._configure_transcribe_lane(reset_cooldowns=True)
        self._configure_decision_lane(reset_cooldowns=True)
        self._configure_agent_lane(reset_cooldowns=True)
        self._configure_gemma_lane(reset_cooldowns=True)
        self._prewarm_client_cache()

    def reload_keys(self, preferred_index=None, db=None):
        """Hot-reloads Gemini API keys from Config/DB without restarting WhatsApp."""
        with self._key_lock:
            was_offline = self.client is None
            Config.reload_api_keys(db=db)
            self._image_gen_blocked_until.clear()
            with self._research_lock:
                self._research_key_cooldown_until.clear()
            with self._client_cache_lock:
                self._client_cache.clear()
            if not Config.ALL_KEYS:
                self.client = None
                self._active_key_value = None
                self.backup_key_index = 0
                self.last_error = ""
                print("   ⚠️ [API Keys] All Gemini API keys cleared. AI replies paused until a key is added.")
                self._configure_analysis_lane(reset_cooldowns=True)
                self._configure_transcribe_lane(reset_cooldowns=True)
                self._configure_decision_lane(reset_cooldowns=True)
                self._configure_agent_lane(reset_cooldowns=True)
                self._configure_gemma_lane(reset_cooldowns=True)
                return self.get_key_status()

            if genai is None:
                self.client = None
                self._active_key_value = None
                self.last_error = "google-genai package not installed"
                self._configure_analysis_lane(reset_cooldowns=True)
                self._configure_transcribe_lane(reset_cooldowns=True)
                self._configure_decision_lane(reset_cooldowns=True)
                self._configure_agent_lane(reset_cooldowns=True)
                self._configure_gemma_lane(reset_cooldowns=True)
                return self.get_key_status()

            if preferred_index is not None and 0 <= int(preferred_index) < len(Config.ALL_KEYS):
                target_idx = int(preferred_index)
            elif (
                preferred_index is None
                and self._active_key_value in Config.ALL_KEYS
                and self.client is not None
            ):
                self.backup_key_index = Config.ALL_KEYS.index(self._active_key_value)
                self._configure_analysis_lane(reset_cooldowns=False)
                self._configure_transcribe_lane(reset_cooldowns=False)
                self._configure_decision_lane(reset_cooldowns=False)
                self._configure_agent_lane(reset_cooldowns=False)
                self._configure_gemma_lane(reset_cooldowns=False)
                self._prewarm_client_cache()
                return self.get_key_status()
            else:
                target_idx = min(max(0, self.backup_key_index), len(Config.ALL_KEYS) - 1)

            new_key = Config.ALL_KEYS[target_idx]
            try:
                self.client = self._make_genai_client(new_key, timeout_ms=32_000)
                self.backup_key_index = target_idx
                self._active_key_value = new_key
                self.last_error = ""
                self._pair_cooldown_until.clear()
                self._pair_429_streak.clear()
                self._model_overload_until.clear()
                if was_offline or preferred_index is not None:
                    self.current_model_idx = 0
                    self.model_name = self.available_models[0]
                    self._save_model_to_memory()
                print(f"   💎 [API Keys] Hot-reloaded pool ({len(Config.ALL_KEYS)} key(s); active: #{target_idx + 1}, model: {self.model_name})")
            except Exception as e:
                self.client = None
                self._active_key_value = None
                self.last_error = str(e)[:200]
                print(f"   ❌ [API Keys] Client re-init failed: {e}")
        self._configure_analysis_lane(reset_cooldowns=True)
        self._configure_transcribe_lane(reset_cooldowns=True)
        self._configure_decision_lane(reset_cooldowns=True)
        self._configure_agent_lane(reset_cooldowns=True)
        self._configure_gemma_lane(reset_cooldowns=True)
        self._prewarm_client_cache()
        return self.get_key_status()

    def get_key_status(self):
        with self._key_lock:
            count = len(Config.ALL_KEYS)
            active_idx = self.backup_key_index if (count > 0 and self.client is not None and 0 <= self.backup_key_index < count) else -1
            with self._analysis_lock:
                a_idx = self.analysis_key_index if (count > 0 and self.analysis_client is not None and 0 <= self.analysis_key_index < count) else -1
                a_model = self.analysis_model_name
            with self._transcribe_lock:
                t_idx = self.transcribe_key_index if (count > 0 and self.transcribe_client is not None and 0 <= self.transcribe_key_index < count) else -1
                t_model = self.transcribe_model_name
            with self._decision_lock:
                d_idx = self.decision_key_index if (count > 0 and self.decision_client is not None and 0 <= self.decision_key_index < count) else -1
                d_model = self.decision_model_name
            with self._agent_lock:
                ag_idx = self.agent_key_index if (count > 0 and self.agent_client is not None and 0 <= self.agent_key_index < count) else -1
                ag_model = self.agent_model_name
            with self._gemma_lock:
                g_idx = self.gemma_key_index if (count > 0 and 0 <= self.gemma_key_index < count) else -1
            return {
                "configured": count > 0,
                "count": count,
                "active_index": active_idx,
                "active_model": self.model_name,
                "available_models": list(self.available_models),
                "analysis_index": a_idx,
                "analysis_model": a_model,
                "analysis_models": list(self.analysis_models),
                "transcribe_index": t_idx,
                "transcribe_model": t_model,
                "transcribe_models": list(self.transcribe_models),
                "decision_index": d_idx,
                "decision_model": d_model,
                "decision_models": list(self.decision_models),
                "agent_index": ag_idx,
                "agent_model": ag_model,
                "gemma_index": g_idx,
                "gemma_models": list(self.gemma_fallback_models),
                "research_agent": self.research_agent_name,
                "client_ready": self.client is not None,
                "last_error": self.last_error,
            }

    def _restore_model_from_memory(self):
        """Starts cleanly on the primary flagship model on fresh boot (step-down rotation handles any 429/503 automatically)."""
        try:
            self.current_model_idx = 0
            self.model_name = self.available_models[0]
            self._stepped_down_on_503 = False
            self._save_model_to_memory()
            print(f"   🧠 Primary model ready: {self.model_name}")
        except Exception as e:
            print(f"   ⚠️ Model memory init failed: {e}")

    def _save_model_to_memory(self):
        """Asynchronously persists the current model name and index so rotation never blocks on SQLite I/O."""
        m_name = self.model_name
        m_idx = self.current_model_idx

        def _persist():
            try:
                from database import UdoDB
                db = UdoDB()
                db.set_state("last_model_name", m_name)
                db.set_state("last_model_idx", m_idx)
            except Exception:
                pass

        try:
            threading.Thread(target=_persist, daemon=True).start()
        except Exception:
            pass

    def _switch_to_slot_locked(self, target_key_idx: int, target_model_idx: int) -> bool:
        """Switches active client/model to (target_key_idx, target_model_idx) while holding _key_lock. Returns rotated_key."""
        rotated_key = False
        quiet = bool(getattr(self, "_quiet_rotation", False))
        if Config.ALL_KEYS:
            target_key_idx = int(target_key_idx) % len(Config.ALL_KEYS)
            if target_key_idx != self.backup_key_index or self.client is None:
                self.backup_key_index = target_key_idx
                new_key = Config.ALL_KEYS[self.backup_key_index]
                if genai is not None:
                    try:
                        self.client = self._make_genai_client(new_key, timeout_ms=32_000)
                        self._active_key_value = new_key
                        rotated_key = True
                        if not quiet:
                            print(f"   🔄 Rotated to Key #{self.backup_key_index + 1} of {len(Config.ALL_KEYS)}.")
                    except Exception as e:
                        print(f"   ❌ Key Rotation Failed: {e}")
        target_model_idx = int(target_model_idx) % len(self.available_models)
        self.current_model_idx = target_model_idx
        self.model_name = self.available_models[self.current_model_idx]
        if target_model_idx == 0:
            self._stepped_down_on_503 = False
        if quiet:
            return rotated_key
        if rotated_key:
            print(f"   🔄 Using model {self.model_name} on Key #{self.backup_key_index + 1}.")
        else:
            print(f"   🔄 Switching model on Key #{self.backup_key_index + 1}: Now using {self.model_name}")
        self._save_model_to_memory()
        return rotated_key

    def _slot_cooldown_remaining(self, key_idx: int, model_idx: int, now: float = None) -> float:
        t = time.time() if now is None else now
        pair_cd = max(0.0, float(self._pair_cooldown_until.get((key_idx, model_idx), 0.0)) - t)
        model_cd = max(0.0, float(self._model_overload_until.get(model_idx, 0.0)) - t)
        return max(pair_cd, model_cd)

    def _mark_quota_or_overload(self, key_idx: int, model_idx: int, err_msg: str = ""):
        """
        Owner rule: NO cross-turn cooldown for 429 quota/rate-limit or 503/504 capacity errors on the
        main reply lane. Google returns the same generic "exceeded your current quota ... plan and
        billing" text for short per-minute (RPM/TPM) limits as for daily ones, so treating it as a
        hard daily quota locked healthy keys out for 30min-6h while daily quota was still unused.
        Every new turn retries every (key, model) pair fresh; `_safe_generate` keeps rotating in a
        continuous loop instead. Only 403/404 (permission / missing model) keep a 1h skip.
        """
        now = time.time()
        low = str(err_msg or "").lower()

        with self._key_lock:
            if "429" in low or "resource_exhausted" in low or "quota" in low or "rate limit" in low or "too_many_requests" in low:
                streak = int(self._pair_429_streak.get((key_idx, model_idx), 0)) + 1
                self._pair_429_streak[(key_idx, model_idx)] = streak
                self._pair_cooldown_until.pop((key_idx, model_idx), None)
                self._stepped_down_on_503 = False
            elif ("503" in low or "504" in low or "unavailable" in low or "overloaded" in low or
                  "deadline_exceeded" in low or "readtimeout" in low or "timed out" in low or "timeout" in low):
                self._model_overload_until.pop(model_idx, None)
                if model_idx == 0:
                    self._stepped_down_on_503 = True
            elif "403" in low or "permission_denied" in low or "404" in low or "not found" in low:
                self._pair_cooldown_until[(key_idx, model_idx)] = now + 3600.0
                self._stepped_down_on_503 = False

    def _select_next_available_slot(
        self,
        excluded_pairs=None,
        invalid_keys=None,
        include_current=False,
        excluded_models=None,
        advance_key_first: bool = False,
        advance_both: bool = False,
    ):
        """
        Finds the next healthy (key_idx, model_idx):
        - `advance_both=True` (timeouts / 503 / 504 / 500 / 502 / network / 404 / interaction failures):
          moves immediately to `(next_key, next_model)` diagonally across keys & models, then appends
          the remaining slots so all `n_keys * n_models` pairs stay reachable.
        - `advance_key_first=True` (429 / quota / rate limits):
          moves immediately to the next key on the SAME model (Model-First, Key-Sweep), then sweeps
          the remaining models across all keys.
        - Default: Key-First, Model-Sweep starting from the current slot (used for initial pick).
        Returns (found: bool, rotated_key: bool).
        """
        excl = excluded_pairs or set()
        excl_models = set(excluded_models or ())
        bad_keys = invalid_keys or set()
        now = time.time()

        with self._key_lock:
            n_keys = max(1, len(Config.ALL_KEYS))
            n_models = len(self.available_models)
            cur_k = self.backup_key_index % n_keys
            cur_m = self.current_model_idx % n_models

            # If we only stepped down because of a transient 503 spike and primary model is healthy on the CURRENT key, step back up
            if (
                include_current
                and cur_m > 0
                and getattr(self, "_stepped_down_on_503", False)
                and 0 not in excl_models
                and cur_k not in bad_keys
                and (cur_k, 0) not in excl
                and self._slot_cooldown_remaining(cur_k, 0, now=now) <= 0.0
            ):
                self._stepped_down_on_503 = False
                return True, self._switch_to_slot_locked(cur_k, 0)

            ordered = []
            seen = set()

            def _add_slot(k_val: int, m_val: int):
                if k_val == cur_k and m_val == cur_m and not include_current:
                    return
                pair = (k_val, m_val)
                if pair not in seen:
                    seen.add(pair)
                    ordered.append(pair)

            if advance_both:
                for step in range(max(n_keys, n_models)):
                    _add_slot((cur_k + 1 + step) % n_keys, (cur_m + 1 + step) % n_models)
                for m_off in range(n_models):
                    m = (cur_m + 1 + m_off) % n_models
                    for k_off in range(n_keys):
                        k = (cur_k + 1 + k_off) % n_keys
                        _add_slot(k, m)
            elif advance_key_first:
                for m_off in range(n_models):
                    m = (cur_m + m_off) % n_models
                    for k_off in range(1, n_keys + 1):
                        k = (cur_k + k_off) % n_keys
                        _add_slot(k, m)
            else:
                for k_off in range(n_keys):
                    k = (cur_k + k_off) % n_keys
                    if k_off == 0:
                        m_order = [cur_m] + list(range(cur_m + 1, n_models)) + list(range(0, cur_m))
                        for m in m_order:
                            _add_slot(k, m)
                    else:
                        for m in range(n_models):
                            _add_slot(k, m)

            # Pick first completely healthy slot (cooldown == 0); if every slot is cooling down, return False immediately!
            for k, m in ordered:
                if k in bad_keys or (k, m) in excl or m in excl_models:
                    continue
                if self._slot_cooldown_remaining(k, m, now=now) <= 0.0:
                    if k == cur_k and m == cur_m:
                        return True, False
                    return True, self._switch_to_slot_locked(k, m)

            return False, False

    def rotate_key(self):
        """Rotates to the next key in the combined pool."""
        with self._key_lock:
            if not Config.ALL_KEYS:
                self.client = None
                self._active_key_value = None
                self.backup_key_index = 0
                print("   ⚠️ No Keys available to rotate.")
                return
            if genai is None:
                return
            self.backup_key_index = (self.backup_key_index + 1) % len(Config.ALL_KEYS)
            new_key = Config.ALL_KEYS[self.backup_key_index]
            try:
                self.client = self._make_genai_client(new_key, timeout_ms=32_000)
                self._active_key_value = new_key
                print(f"   🔄 Rotated to Key #{self.backup_key_index + 1} of {len(Config.ALL_KEYS)}.")
            except Exception as e:
                print(f"   ❌ Key Rotation Failed: {e}")

    def handle_quota_or_capacity_error(self, err_msg="", excluded_pairs=None, invalid_keys=None, excluded_models=None):
        """
        Immediately moves off the errored key on EVERY failure:
        - 429 / quota / rate limit -> next key, same best model (`advance_key_first=True`).
        - timeout / 503 / 504 / 500 / 502 / network / 404 / interaction failed -> next key AND next model (`advance_both=True`).
        """
        with self._key_lock:
            failed_k = self.backup_key_index
            failed_m = self.current_model_idx
        if err_msg:
            self._mark_quota_or_overload(failed_k, failed_m, err_msg)

        low = str(err_msg or "").lower()
        is_quota_429 = bool(low) and any(
            tok in low for tok in ("429", "resource_exhausted", "quota", "rate limit", "too_many_requests", "exhausted", "403", "permission_denied")
        )
        excl = set(excluded_pairs or ())
        excl.add((failed_k, failed_m))
        excl_models = set(excluded_models or ())
        found, rotated_key = self._select_next_available_slot(
            excluded_pairs=excl,
            invalid_keys=invalid_keys,
            include_current=False,
            excluded_models=excl_models,
            advance_key_first=is_quota_429,
            advance_both=(not is_quota_429),
        )
        if found:
            return rotated_key

        # Every flagship (key, model) slot is exhausted/cooling down for this sweep.
        return False

    def rotate_model(self):
        """Rotates the model if needed."""
        return self.handle_quota_or_capacity_error()

    # =========================================================================
    # DEDICATED "MESSAGE ANALYSIS" FLASH LANE (Separate Model + Key Rotation)
    # =========================================================================
    def _switch_analysis_slot_locked(self, target_key_idx: int, target_model_idx: int) -> bool:
        """Switches the separate Message Analysis Flash client/model while holding _analysis_lock."""
        rotated_key = False
        if Config.ALL_KEYS:
            target_key_idx = int(target_key_idx) % len(Config.ALL_KEYS)
            if target_key_idx != self.analysis_key_index or self.analysis_client is None:
                self.analysis_key_index = target_key_idx
                new_key = Config.ALL_KEYS[self.analysis_key_index]
                if genai is not None:
                    try:
                        self.analysis_client = self._make_genai_client(new_key, timeout_ms=20_000)
                        self._analysis_active_key_value = new_key
                        rotated_key = True
                    except Exception as e:
                        print(f"   ⚠️ [Message Analysis] Key Rotation Failed: {e}")
        target_model_idx = int(target_model_idx) % len(self.analysis_models)
        self.analysis_model_idx = target_model_idx
        self.analysis_model_name = self.analysis_models[self.analysis_model_idx]
        if rotated_key:
            print(
                f"   🔄 [Message Analysis] Rotated to Key #{self.analysis_key_index + 1} "
                f"-> {self.analysis_model_name}"
            )
        else:
            print(
                f"   🔄 [Message Analysis] Switched Flash model on Key #{self.analysis_key_index + 1} "
                f"-> {self.analysis_model_name}"
            )
        return rotated_key

    def _analysis_slot_cooldown_remaining(self, key_idx: int, model_idx: int, now: float = None) -> float:
        t = time.time() if now is None else now
        pair_cd = max(0.0, float(self._analysis_pair_cooldown_until.get((key_idx, model_idx), 0.0)) - t)
        model_cd = max(0.0, float(self._analysis_model_overload_until.get(model_idx, 0.0)) - t)
        return max(pair_cd, model_cd)

    def _mark_analysis_quota_or_overload(self, key_idx: int, model_idx: int, err_msg: str = ""):
        now = time.time()
        low = str(err_msg or "").lower()
        retry_sec = 0
        m_retry = re.search(r"retrydelay['\"]?\s*[:=]\s*['\"]?(\d+)s", low)
        if m_retry:
            try:
                retry_sec = int(m_retry.group(1))
            except Exception:
                retry_sec = 0

        with self._analysis_lock:
            if "429" in low or "resource_exhausted" in low or "quota" in low or "rate limit" in low:
                if "perday" in low or "per_day" in low or "daily" in low or retry_sec > 300:
                    cd = min(max(retry_sec or 1800, 1800), 21600)
                else:
                    cd = max(retry_sec or 45, 30)
                self._analysis_pair_cooldown_until[(key_idx, model_idx)] = now + cd
            elif "503" in low or "unavailable" in low or "overloaded" in low:
                self._analysis_model_overload_until[model_idx] = now + 20.0
                self._analysis_pair_cooldown_until[(key_idx, model_idx)] = now + 20.0
            elif "404" in low or "not found" in low or "deprecated" in low or "no longer available" in low:
                # Retired/unknown model: cooldown globally for 1h so we skip it across all keys
                self._analysis_model_overload_until[model_idx] = now + 3600.0
                self._analysis_pair_cooldown_until[(key_idx, model_idx)] = now + 3600.0
            elif "403" in low or "permission_denied" in low:
                self._analysis_pair_cooldown_until[(key_idx, model_idx)] = now + 3600.0

    def _select_next_analysis_slot(self, excluded_pairs=None, invalid_keys=None, include_current=False):
        """
        Finds the next healthy (key_idx, analysis_model_idx) in forward Key-First, Model-Sweep order:
        tries all Flash-Lite/Gemma analysis models on the current key before rotating forward to the next key.
        """
        excl = excluded_pairs or set()
        bad_keys = invalid_keys or set()
        now = time.time()

        with self._analysis_lock:
            n_keys = max(1, len(Config.ALL_KEYS))
            n_models = len(self.analysis_models)
            cur_k = self.analysis_key_index % n_keys
            cur_m = self.analysis_model_idx % n_models

            ordered = []
            for k_off in range(n_keys):
                k = (cur_k + k_off) % n_keys
                if k_off == 0:
                    m_order = [cur_m] + list(range(cur_m + 1, n_models)) + list(range(0, cur_m))
                    for m in m_order:
                        if m == cur_m and not include_current:
                            continue
                        ordered.append((k, m))
                else:
                    for m in range(n_models):
                        ordered.append((k, m))

            # Pass 1: completely healthy Flash slot
            for k, m in ordered:
                if k in bad_keys or (k, m) in excl:
                    continue
                if self._analysis_slot_cooldown_remaining(k, m, now=now) <= 0.0:
                    if k == cur_k and m == cur_m and self.analysis_client is not None:
                        return True, False
                    return True, self._switch_analysis_slot_locked(k, m)

            # Pass 2: brief transient cooldown (<120s, e.g. 503 spike) — never retry daily-429/404 slots!
            best_cand = None
            best_rem = float("inf")
            for k, m in ordered:
                if k in bad_keys or (k, m) in excl:
                    continue
                rem = self._analysis_slot_cooldown_remaining(k, m, now=now)
                if rem >= 300.0:
                    continue
                if rem < best_rem:
                    best_rem = rem
                    best_cand = (k, m)
            if best_cand is not None:
                k, m = best_cand
                if k == cur_k and m == cur_m and self.analysis_client is not None:
                    return True, False
                return True, self._switch_analysis_slot_locked(k, m)

            return False, False

    def analyze_message_flash(self, prompt: str, task_label: str = "Message Analysis"):
        """
        Runs lightweight message relevance / media-curiosity classification on the separate
        Gemini Flash rotation lane (independent Flash models + API key rotation + cooldowns).
        Never alters or consumes the Main Reply Brain's active key/model state.
        """
        if not Config.ALL_KEYS or genai is None:
            return None

        with self._analysis_lock:
            if self.analysis_client is None:
                self._configure_analysis_lane(reset_cooldowns=False)

        exhausted_pairs = set()
        invalid_keys = set()
        max_attempts = max(6, len(Config.ALL_KEYS) * len(self.analysis_models) + 2)

        found_slot, _ = self._select_next_analysis_slot(
            excluded_pairs=exhausted_pairs,
            invalid_keys=invalid_keys,
            include_current=True,
        )
        if not found_slot:
            print(f"   ⚠️ [{task_label}] All Flash analysis models/keys currently on quota cooldown.")
            return None

        for _ in range(max_attempts):
            with self._analysis_lock:
                client = self.analysis_client
                model_name = self.analysis_model_name
                key_idx = self.analysis_key_index
                model_idx = self.analysis_model_idx

            if not client:
                return None
            if key_idx in invalid_keys or (key_idx, model_idx) in exhausted_pairs:
                return None
            if self._analysis_slot_cooldown_remaining(key_idx, model_idx) >= 300.0:
                return None

            try:
                t_call = time.perf_counter()
                a_cfg = self._build_generate_config(model_name, use_search=False, deep_thinking=False)
                ix_cfg = self._build_interaction_generation_config(model_name, deep_thinking=False)
                response, txt = self._call_model_via_interactions(
                    client,
                    model_name,
                    str(prompt),
                    generation_config=ix_cfg,
                    fallback_contents=[prompt],
                    fallback_gc_config=a_cfg,
                    store=False,
                    timeout_s=15.0,
                )
                self._record_token_usage(
                    response,
                    model_name=model_name,
                    key_num=key_idx + 1,
                    latency_ms=int((time.perf_counter() - t_call) * 1000),
                    category="message_analysis",
                )
                if txt is not None and str(txt).strip():
                    return str(txt).strip()
                return None
            except Exception as e:
                e_str = str(e).lower()
                exhausted_pairs.add((key_idx, model_idx))

                if ("api_key_invalid" in e_str or "api key not valid" in e_str or
                        "access_token_type_unsupported" in e_str or "api_key_service_blocked" in e_str or
                        "401" in e_str or "unauthenticated" in e_str):
                    invalid_keys.add(key_idx)
                    if len(invalid_keys) >= max(1, len(Config.ALL_KEYS)):
                        return None
                    found_next, _ = self._select_next_analysis_slot(
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        include_current=False,
                    )
                    if not found_next:
                        return None
                    continue

                if ("429" in e_str or "resource_exhausted" in e_str or "quota" in e_str or
                        "rate limit" in e_str or "exhausted" in e_str or
                        "403" in e_str or "permission_denied" in e_str or
                        "503" in e_str or "504" in e_str or "unavailable" in e_str or "overloaded" in e_str or
                        "deadline_exceeded" in e_str or "readtimeout" in e_str or "timed out" in e_str or "timeout" in e_str or
                        "404" in e_str or "not found" in e_str or "deprecated" in e_str or
                        "no longer available" in e_str):
                    self._mark_analysis_quota_or_overload(key_idx, model_idx, e_str)
                    found_next, rotated_key = self._select_next_analysis_slot(
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        include_current=False,
                    )
                    if not found_next:
                        return None
                    continue

                print(f"   ⚠️ [{task_label}] Flash error on {model_name}: {str(e)[:120]}")
                return None

        return None

    def _switch_decision_key_locked(self, key_idx: int, model_idx: int = None) -> bool:
        """Switches the dedicated Decision Triage lane to (key_idx, model_idx). Caller holds self._decision_lock."""
        if not Config.ALL_KEYS:
            return False
        k_idx = int(key_idx) % len(Config.ALL_KEYS)
        m_idx = self.decision_model_idx if model_idx is None else int(model_idx) % len(self.decision_models)
        prev_key = self.decision_key_index
        prev_model = self.decision_model_idx
        api_key = Config.ALL_KEYS[k_idx]
        try:
            if genai is not None and (self.decision_client is None or self._decision_active_key_value != api_key):
                self.decision_client = self._make_v1beta_client(api_key)
            self._decision_active_key_value = api_key
            self.decision_key_index = k_idx
            self.decision_model_idx = m_idx
            self.decision_model_name = self.decision_models[m_idx]
            if k_idx != prev_key:
                print(
                    f"   ⚡ [Decision Triage] Rotated to Key #{k_idx + 1} of {len(Config.ALL_KEYS)} "
                    f"({self.decision_model_name})"
                )
            elif m_idx != prev_model:
                print(
                    f"   ⚡ [Decision Triage] Switched model on Key #{k_idx + 1} -> {self.decision_model_name}"
                )
            return k_idx != prev_key
        except Exception as e:
            print(f"   ⚠️ [Decision Triage] Switch failed for Key #{k_idx + 1}: {e}")
            return False

    def _decision_key_cooldown_remaining(self, key_idx: int, model_idx: int = None, now=None) -> float:
        t = time.time() if now is None else now
        m_idx = self.decision_model_idx if model_idx is None else int(model_idx) % len(self.decision_models)
        pair_cd = max(0.0, float(self._decision_key_cooldown_until.get((key_idx, m_idx), 0.0)) - t)
        model_cd = max(0.0, float(self._decision_model_overload_until.get(m_idx, 0.0)) - t)
        return max(pair_cd, model_cd)

    def _mark_decision_cooldown(self, key_idx: int, err_msg: str = "", model_idx: int = None):
        now = time.time()
        low = str(err_msg or "").lower()
        retry_sec = 0
        m_retry = re.search(r"retrydelay['\"]?\s*[:=]\s*['\"]?(\d+)s", low)
        if m_retry:
            try:
                retry_sec = int(m_retry.group(1))
            except Exception:
                retry_sec = 0

        with self._decision_lock:
            m_idx = self.decision_model_idx if model_idx is None else int(model_idx) % len(self.decision_models)
            if (
                "api_key_invalid" in low or "api key not valid" in low or "unauthenticated" in low
                or "access_token_type_unsupported" in low or "api_key_service_blocked" in low
                or "'code': 401" in low or '"code": 401' in low or "http 401" in low or "status: 401" in low
                or bool(re.search(r"\b401\s+unauthenticated\b", low))
            ):
                for m in range(len(self.decision_models)):
                    self._decision_key_cooldown_until[(key_idx, m)] = now + 3600.0
            elif "429" in low or "resource_exhausted" in low or "quota" in low or "rate_limit" in low or "rate limit" in low or "too_many_requests" in low:
                if "perday" in low or "per_day" in low or "daily" in low or retry_sec > 300:
                    cd = min(max(retry_sec or 1800, 1800), 21600)
                else:
                    cd = max(retry_sec or 45, 30)
                self._decision_key_cooldown_until[(key_idx, m_idx)] = now + cd
            elif "503" in low or "unavailable" in low or "overloaded" in low:
                self._decision_model_overload_until[m_idx] = now + 20.0
                self._decision_key_cooldown_until[(key_idx, m_idx)] = now + 20.0
            elif "404" in low or "not found" in low or "deprecated" in low or "no longer available" in low:
                self._decision_model_overload_until[m_idx] = now + 3600.0
                self._decision_key_cooldown_until[(key_idx, m_idx)] = now + 3600.0
            elif "403" in low or "permission_denied" in low:
                self._decision_key_cooldown_until[(key_idx, m_idx)] = now + 3600.0
            elif "504" in low or "timed out" in low or "timeout" in low or "deadline_exceeded" in low or "readtimeout" in low:
                self._decision_key_cooldown_until[(key_idx, m_idx)] = now + 30.0
            else:
                self._decision_key_cooldown_until[(key_idx, m_idx)] = now + 25.0

    def _select_next_decision_key(self, excluded_pairs=None, invalid_keys=None, include_current=False, excluded_keys=None):
        """
        Finds the next healthy (key_idx, model_idx) slot for Decision Triage in forward
        Key-First, Model-Sweep order (tries all decision models on current key before rotating forward).
        """
        excl_pairs = excluded_pairs or set()
        excl_keys = excluded_keys or set()
        bad_keys = invalid_keys or set()
        now = time.time()

        with self._decision_lock:
            n_keys = max(1, len(Config.ALL_KEYS))
            n_models = len(self.decision_models)
            cur_k = self.decision_key_index % n_keys
            cur_m = self.decision_model_idx % n_models

            ordered = []
            for k_off in range(n_keys):
                k = (cur_k + k_off) % n_keys
                if k_off == 0:
                    m_order = [cur_m] + list(range(cur_m + 1, n_models)) + list(range(0, cur_m))
                    for m in m_order:
                        if m == cur_m and not include_current:
                            continue
                        ordered.append((k, m))
                else:
                    for m in range(n_models):
                        ordered.append((k, m))

            # Pass 1: completely healthy (key, model) slot
            for k, m in ordered:
                if k in bad_keys or k in excl_keys or (k, m) in excl_pairs:
                    continue
                if self._decision_key_cooldown_remaining(k, m, now=now) <= 0.0:
                    if (
                        k == cur_k and m == cur_m
                        and self._decision_active_key_value == Config.ALL_KEYS[k]
                        and (self.decision_client is not None or genai is None)
                    ):
                        return True, False
                    return True, self._switch_decision_key_locked(k, m)

            # Pass 2: brief transient cooldown (<300s) — never retry daily-429/403/404 slots
            best_pair = None
            best_rem = float("inf")
            for k, m in ordered:
                if k in bad_keys or k in excl_keys or (k, m) in excl_pairs:
                    continue
                rem = self._decision_key_cooldown_remaining(k, m, now=now)
                if rem >= 300.0:
                    continue
                if rem < best_rem:
                    best_rem = rem
                    best_pair = (k, m)
            if best_pair is not None:
                best_k, best_m = best_pair
                if (
                    best_k == cur_k and best_m == cur_m
                    and self._decision_active_key_value == Config.ALL_KEYS[best_k]
                    and (self.decision_client is not None or genai is None)
                ):
                    return True, False
                return True, self._switch_decision_key_locked(best_k, best_m)

            return False, False

    @staticmethod
    def _parse_decision_choice_answer(raw_result, question_id: str = "decision", valid_choices=None):
        """Parses a choice answer from either google-genai Decisions SDK object or raw REST dict."""
        if raw_result is None:
            return None
        answers = raw_result.get("answers") if isinstance(raw_result, dict) else getattr(raw_result, "answers", None)
        if not answers or not isinstance(answers, dict):
            return None
        ans = answers.get(question_id)
        if ans is None and answers:
            ans = next(iter(answers.values()), None)
        if ans is None:
            return None

        if isinstance(ans, dict):
            raw_choice = ans.get("choice")
            raw_conf = ans.get("confidence")
            raw_probs = ans.get("probabilities") or {}
        else:
            raw_choice = getattr(ans, "choice", None)
            raw_conf = getattr(ans, "confidence", None)
            raw_probs = getattr(ans, "probabilities", None) or {}

        probs = {}
        if isinstance(raw_probs, dict):
            for k, v in raw_probs.items():
                try:
                    probs[str(k)] = float(v)
                except Exception:
                    pass

        choice = str(raw_choice).strip() if raw_choice is not None else ""
        if valid_choices:
            valid_set = set(valid_choices)
            if choice not in valid_set:
                # Case-insensitive match fallback
                upper_map = {str(v).upper(): str(v) for v in valid_choices}
                if choice.upper() in upper_map:
                    choice = upper_map[choice.upper()]
                elif probs:
                    best_k = max(probs.items(), key=lambda kv: kv[1])[0]
                    choice = upper_map.get(best_k.upper(), best_k)
        if not choice:
            return None

        try:
            confidence = float(raw_conf) if raw_conf is not None else float(probs.get(choice, 0.0))
        except Exception:
            confidence = float(probs.get(choice, 0.0))
        confidence = max(0.0, min(1.0, confidence))
        return {
            "choice": choice,
            "confidence": confidence,
            "probabilities": probs,
        }

    def _call_decision_rest(self, api_key: str, text_input: str, instructions: str, criteria: dict, model_name: str = None, timeout: float = 8.0):
        """Direct REST fallback for POST /v1beta/decisions (gemini-decision-2 / gemini-decision-1)."""
        import requests
        payload = {
            "model": model_name or self.decision_model_name,
            "input": text_input,
            "questions": {
                "decision": {
                    "type": "choice",
                    "instructions": instructions,
                    "criteria": criteria,
                }
            },
        }
        resp = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/decisions",
            headers={
                "x-goog-api-key": api_key,
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:240]}")
        return resp.json()

    def decide_choice(self, text_input: str, instructions: str, criteria: dict, task_label: str = "Decision Triage"):
        """
        Runs a fast, calibrated single-select choice decision on Gemini Decision 2 -> Decision 1
        (200 RPM / 10,000 RPD free per model per project = 20,000 RPD/key, ~120-170ms, 0 output tokens)
        on its own independent key/model lane with instant <1ms failover on any error.
        Returns {'choice', 'confidence', 'probabilities', 'key_num', 'model', 'latency_ms'} or None
        so callers can seamlessly fall back to analyze_message_flash().
        """
        clean_input = str(text_input or "").strip()
        clean_instr = str(instructions or "").strip()
        if not clean_input or not clean_instr or not isinstance(criteria, dict) or len(criteria) < 2:
            return None
        if not Config.ALL_KEYS:
            return None

        clean_criteria = {str(k): str(v or "") for k, v in criteria.items()}

        with self._decision_lock:
            if self.decision_client is None and genai is not None:
                self._configure_decision_lane(reset_cooldowns=False)

        exhausted_pairs = set()
        invalid_keys = set()
        max_attempts = max(4, len(Config.ALL_KEYS) * len(self.decision_models) + 1)

        found_slot, _ = self._select_next_decision_key(
            excluded_pairs=exhausted_pairs,
            invalid_keys=invalid_keys,
            include_current=True,
        )
        if not found_slot:
            print(f"   ⚠️ [{task_label}] All Decision models/keys currently on quota cooldown.")
            return None

        for _ in range(max_attempts):
            with self._decision_lock:
                client = self.decision_client
                key_idx = self.decision_key_index % len(Config.ALL_KEYS)
                model_idx = self.decision_model_idx % len(self.decision_models)
                api_key = self._decision_active_key_value or Config.ALL_KEYS[key_idx]
                model_name = self.decision_model_name

            if key_idx in invalid_keys or (key_idx, model_idx) in exhausted_pairs:
                return None
            if self._decision_key_cooldown_remaining(key_idx, model_idx) >= 300.0:
                return None

            t0 = time.time()
            try:
                raw_result = None
                decisions_api = getattr(client, "decisions", None) if client is not None else None
                if decisions_api is not None and hasattr(decisions_api, "create"):
                    try:
                        raw_result = decisions_api.create(
                            model=model_name,
                            input=clean_input,
                            questions={
                                "decision": {
                                    "type": "choice",
                                    "instructions": clean_instr,
                                    "criteria": clean_criteria,
                                }
                            },
                        )
                    except (AttributeError, TypeError):
                        raw_result = self._call_decision_rest(
                            api_key, clean_input, clean_instr, clean_criteria, model_name=model_name
                        )
                else:
                    raw_result = self._call_decision_rest(
                        api_key, clean_input, clean_instr, clean_criteria, model_name=model_name
                    )

                parsed = self._parse_decision_choice_answer(
                    raw_result,
                    question_id="decision",
                    valid_choices=list(clean_criteria.keys()),
                )
                if parsed:
                    parsed["key_num"] = key_idx + 1
                    parsed["model"] = model_name
                    parsed["latency_ms"] = int((time.time() - t0) * 1000)
                    return parsed

                # Empty/unparseable response -> rotate immediately to next healthy Decision slot
                exhausted_pairs.add((key_idx, model_idx))
                self._mark_decision_cooldown(key_idx, "empty decision response", model_idx=model_idx)
                found_next, _ = self._select_next_decision_key(
                    excluded_pairs=exhausted_pairs,
                    invalid_keys=invalid_keys,
                    include_current=False,
                )
                if not found_next:
                    return None
                continue
            except Exception as e:
                e_str = str(e).lower()
                exhausted_pairs.add((key_idx, model_idx))

                is_auth_err = (
                    "api_key_invalid" in e_str or "api key not valid" in e_str or
                    "access_token_type_unsupported" in e_str or "api_key_service_blocked" in e_str or
                    "unauthenticated" in e_str or "'code': 401" in e_str or '"code": 401' in e_str or
                    "http 401" in e_str or "status: 401" in e_str or
                    bool(re.search(r"\b401\s+unauthenticated\b", e_str))
                )
                if is_auth_err:
                    invalid_keys.add(key_idx)
                    self._mark_decision_cooldown(key_idx, e_str, model_idx=model_idx)
                    if len(invalid_keys) >= max(1, len(Config.ALL_KEYS)):
                        return None
                    found_next, _ = self._select_next_decision_key(
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        include_current=False,
                    )
                    if not found_next:
                        return None
                    continue

                is_known_transient = (
                    "429" in e_str or "resource_exhausted" in e_str or "quota" in e_str or
                    "rate limit" in e_str or "rate_limit" in e_str or "too_many_requests" in e_str or "exhausted" in e_str or
                    "403" in e_str or "permission_denied" in e_str or
                    "503" in e_str or "unavailable" in e_str or "overloaded" in e_str or
                    "504" in e_str or "timed out" in e_str or "timeout" in e_str or "deadline_exceeded" in e_str or "readtimeout" in e_str or
                    "404" in e_str or "not found" in e_str or "deprecated" in e_str or
                    "no longer available" in e_str
                )
                if not is_known_transient:
                    print(f"   ⚠️ [{task_label}] {model_name} error on Key #{key_idx + 1}: {str(e)[:120]} — rotating immediately")

                self._mark_decision_cooldown(key_idx, e_str, model_idx=model_idx)
                found_next, _ = self._select_next_decision_key(
                    excluded_pairs=exhausted_pairs,
                    invalid_keys=invalid_keys,
                    include_current=False,
                )
                if not found_next:
                    return None
                continue

        return None

    def evaluate_rogue_callout(
        self,
        bot_reply_text: str,
        origin_msg_text: str,
        callout_text: str,
        is_group: bool = False,
        sender: str = "",
    ) -> dict:
        """
        Decides whether a recent sent bot reply genuinely glitched, leaked internal tags/errors,
        broke character as an AI, or went to the wrong context when a contact calls it out.
        Uses deterministic check first (0 API calls), then free Gemini Decision 2/1 lane
        (~150ms, 200 RPM / 10k RPD per project), with a cautious Flash-Lite fallback.
        Returns {'action': 'UNSEND'|'KEEP', 'confidence': float, 'reason': str, 'source': str}.
        """
        from rogue_guard import detect_hard_rogue_output

        reply_s = str(bot_reply_text or "").strip()
        origin_s = str(origin_msg_text or "").strip()
        callout_s = str(callout_text or "").strip()
        if not reply_s:
            return {"action": "KEEP", "confidence": 0.0, "reason": "empty_reply", "source": "guard"}

        hard_hit, hard_reason = detect_hard_rogue_output(
            reply_s,
            user_message=origin_s,
            allow_code_terms=False,
        )
        if hard_hit:
            return {"action": "UNSEND", "confidence": 1.0, "reason": hard_reason, "source": "deterministic"}

        ctx_label = "WhatsApp group chat" if is_group else "WhatsApp DM"
        who_label = str(sender or "contact").strip()[:60]
        decision_input = (
            f"Chat: {ctx_label} ({who_label})\n"
            f"Original incoming message Udo replied to: {origin_s[:350] or '(unknown)'}\n"
            f"Udo's sent WhatsApp reply: {reply_s[:450]}\n"
            f"Contact's callout message right after: {callout_s[:280]}"
        )
        decision_instr = (
            "Udo is an automated WhatsApp assistant replying as a young Nigerian guy named Daniel. "
            "A contact just sent a message that sounds like a glitch, AI leak, or wrong-target callout. "
            "Choose UNSEND ONLY if Udo's sent reply genuinely glitched (leaked brackets/tags/logs/errors, "
            "exposed itself as an AI/bot/system prompt, echoed chat metadata, replied total nonsense "
            "unrelated to the original message, or clearly went to the wrong person/chat). "
            "Choose KEEP if Udo's sent reply is normal human-sounding chat, banter, slang, a joke, "
            "or a reasonable answer and the contact is only teasing, reacting, or joking."
        )
        criteria = {
            "UNSEND": (
                "Udo's sent reply genuinely glitched, leaked internal tags/errors, sounded unmistakably "
                "robotic/AI, or was completely off-target/nonsensical."
            ),
            "KEEP": (
                "Udo's sent reply looks like normal human chat/banter/answer and should NOT be deleted."
            ),
        }

        res = self.decide_choice(
            text_input=decision_input,
            instructions=decision_instr,
            criteria=criteria,
            task_label="Rogue Watchdog",
        )
        if res and res.get("choice"):
            choice = str(res["choice"]).upper()
            conf = float(res.get("confidence") or 0.0)
            if choice == "UNSEND" and conf >= 0.72:
                return {
                    "action": "UNSEND",
                    "confidence": conf,
                    "reason": f"decision_unsend ({conf:.2f})",
                    "source": str(res.get("model") or "gemini-decision"),
                }
            return {
                "action": "KEEP",
                "confidence": conf,
                "reason": f"decision_{choice.lower()} ({conf:.2f})",
                "source": str(res.get("model") or "gemini-decision"),
            }

        # Cautious fallback only if the Decision lane returned None
        try:
            prompt = (
                f"{decision_input}\n\n"
                f"{decision_instr}\n"
                'Reply strictly as JSON: {"action":"UNSEND"|"KEEP","confidence":0.0}'
            )
            raw_fb = self.analyze_message_flash(prompt, task_label="Rogue Watchdog")
            if raw_fb:
                m_json = re.search(r"\{[^}]*\}", str(raw_fb))
                if m_json:
                    data = json.loads(m_json.group(0))
                    act = str(data.get("action") or "KEEP").upper()
                    conf = float(data.get("confidence") or 0.0)
                    if act == "UNSEND" and conf >= 0.78:
                        return {
                            "action": "UNSEND",
                            "confidence": conf,
                            "reason": f"flash_unsend ({conf:.2f})",
                            "source": "flash_fallback",
                        }
                    return {
                        "action": "KEEP",
                        "confidence": conf,
                        "reason": f"flash_{act.lower()} ({conf:.2f})",
                        "source": "flash_fallback",
                    }
        except Exception as e:
            print(f"   ⚠️ [Rogue Watchdog] Fallback check failed: {e}")

        return {"action": "KEEP", "confidence": 0.0, "reason": "watchdog_unavailable", "source": "fallback"}

    def _switch_agent_key_locked(self, key_idx: int) -> bool:
        """Switches the dedicated Antigravity Agent lane to key_idx. Caller holds self._agent_lock."""
        if not Config.ALL_KEYS:
            return False
        k_idx = int(key_idx) % len(Config.ALL_KEYS)
        prev_key = self.agent_key_index
        api_key = Config.ALL_KEYS[k_idx]
        try:
            if genai is not None and (self.agent_client is None or self._agent_active_key_value != api_key):
                self.agent_client = self._make_v1beta_client(api_key, timeout_ms=150_000)
            self._agent_active_key_value = api_key
            self.agent_key_index = k_idx
            if k_idx != prev_key:
                print(
                    f"   🚀 [Antigravity Agent] Rotated to Key #{k_idx + 1} of {len(Config.ALL_KEYS)} "
                    f"({self.agent_model_name})"
                )
            return k_idx != prev_key
        except Exception as e:
            print(f"   ⚠️ [Antigravity Agent] Switch failed for Key #{k_idx + 1}: {e}")
            return False

    def _agent_key_cooldown_remaining(self, key_idx: int, now=None) -> float:
        t = time.time() if now is None else now
        return max(0.0, float(self._agent_key_cooldown_until.get(key_idx, 0.0)) - t)

    def _mark_agent_cooldown(self, key_idx: int, err_msg: str = ""):
        now = time.time()
        low = str(err_msg or "").lower()
        retry_sec = 0
        m_retry = re.search(r"retrydelay['\"]?\s*[:=]\s*['\"]?(\d+)s", low)
        if m_retry:
            try:
                retry_sec = int(m_retry.group(1))
            except Exception:
                retry_sec = 0

        with self._agent_lock:
            if (
                "api_key_invalid" in low or "api key not valid" in low or "unauthenticated" in low
                or "access_token_type_unsupported" in low or "api_key_service_blocked" in low
                or "'code': 401" in low or '"code": 401' in low or "http 401" in low or "status: 401" in low
                or bool(re.search(r"\b401\s+unauthenticated\b", low))
            ):
                self._agent_key_cooldown_until[key_idx] = now + 3600.0
            elif "429" in low or "resource_exhausted" in low or "quota" in low or "rate_limit" in low or "rate limit" in low or "too_many_requests" in low:
                if "perday" in low or "per_day" in low or "daily" in low or retry_sec > 300:
                    cd = min(max(retry_sec or 1800, 1800), 21600)
                else:
                    cd = max(retry_sec or 60, 45)
                self._agent_key_cooldown_until[key_idx] = now + cd
            elif "504" in low or "timed out" in low or "timeout" in low or "deadline_exceeded" in low or "readtimeout" in low:
                self._agent_key_cooldown_until[key_idx] = now + 90.0
            elif "503" in low or "unavailable" in low or "overloaded" in low:
                self._agent_key_cooldown_until[key_idx] = now + 30.0
            elif "404" in low or "not found" in low or "deprecated" in low or "no longer available" in low:
                self._agent_key_cooldown_until[key_idx] = now + 3600.0
            elif "403" in low or "permission_denied" in low:
                self._agent_key_cooldown_until[key_idx] = now + 3600.0
            else:
                self._agent_key_cooldown_until[key_idx] = now + 25.0

    def _select_next_agent_key(self, excluded_keys=None, invalid_keys=None, include_current=False):
        """Finds the next healthy API key for the Antigravity Managed Agent lane."""
        excl = excluded_keys or set()
        bad_keys = invalid_keys or set()
        now = time.time()

        with self._agent_lock:
            n_keys = max(1, len(Config.ALL_KEYS))
            cur_k = self.agent_key_index % n_keys
            ordered = []
            if include_current:
                ordered.append(cur_k)
            for k_off in range(1, n_keys):
                ordered.append((cur_k + k_off) % n_keys)

            for k in ordered:
                if k in bad_keys or k in excl:
                    continue
                if self._agent_key_cooldown_remaining(k, now=now) <= 0.0:
                    if k == cur_k and self._agent_active_key_value == Config.ALL_KEYS[k] and (self.agent_client is not None or genai is None):
                        return True, False
                    return True, self._switch_agent_key_locked(k)

            best_k = None
            best_rem = float("inf")
            for k in ordered:
                if k in bad_keys or k in excl:
                    continue
                rem = self._agent_key_cooldown_remaining(k, now=now)
                if rem >= 300.0:
                    continue
                if rem < best_rem:
                    best_rem = rem
                    best_k = k
            if best_k is not None:
                if best_k == cur_k and self._agent_active_key_value == Config.ALL_KEYS[best_k] and (self.agent_client is not None or genai is None):
                    return True, False
                return True, self._switch_agent_key_locked(best_k)

            return False, False

    @staticmethod
    def _encode_image_for_interactions(img_obj, max_dim: int = 1600):
        """Encodes a PIL Image, file path, or raw image bytes into (base64_str, mime_type) for Antigravity."""
        import base64
        import io
        if img_obj is None:
            return None, None
        try:
            if isinstance(img_obj, (bytes, bytearray)):
                return base64.b64encode(bytes(img_obj)).decode("ascii"), "image/jpeg"
            if isinstance(img_obj, str) and os.path.exists(img_obj):
                with open(img_obj, "rb") as f:
                    raw = f.read()
                ext = os.path.splitext(img_obj)[1].lower()
                mime = "image/png" if ext == ".png" else ("image/webp" if ext == ".webp" else "image/jpeg")
                return base64.b64encode(raw).decode("ascii"), mime
            # PIL Image
            if hasattr(img_obj, "save") and hasattr(img_obj, "size"):
                img_copy = img_obj.copy()
                w, h = img_copy.size
                if max(w, h) > max_dim:
                    scale = max_dim / float(max(w, h))
                    new_size = (max(1, int(w * scale)), max(1, int(h * scale)))
                    try:
                        from PIL import Image as _PILImage
                        resample = getattr(_PILImage, "Resampling", _PILImage).LANCZOS
                    except Exception:
                        resample = 1
                    img_copy = img_copy.resize(new_size, resample)
                if img_copy.mode not in ("RGB", "L"):
                    img_copy = img_copy.convert("RGB")
                buf = io.BytesIO()
                img_copy.save(buf, format="JPEG", quality=88, optimize=True)
                raw = buf.getvalue()
                if raw:
                    return base64.b64encode(raw).decode("ascii"), "image/jpeg"
        except Exception as e:
            print(f"   ⚠️ [Antigravity Agent] Image base64 encode skipped: {e}")
        return None, None

    @staticmethod
    def _extract_interaction_output_text(raw_result):
        """
        Extracts (final_text, status_str, error_summary) from either a google-genai Interaction
        object or a raw /v1beta/interactions JSON dict.
        """
        if raw_result is None:
            return None, "", ""

        if isinstance(raw_result, dict):
            status = str(raw_result.get("status") or "").lower()
            errors = raw_result.get("errors") or raw_result.get("error") or ""
            out_txt = raw_result.get("output_text")
            steps = raw_result.get("steps") or raw_result.get("outputs") or []
        else:
            status = str(getattr(raw_result, "status", "") or "").lower()
            errors = getattr(raw_result, "errors", None) or getattr(raw_result, "error", None) or ""
            out_txt = getattr(raw_result, "output_text", None)
            steps = getattr(raw_result, "steps", None) or getattr(raw_result, "outputs", None) or []

        err_summary = str(errors)[:240] if errors else ""
        if isinstance(out_txt, str) and out_txt.strip():
            return out_txt.strip(), status, err_summary

        # Collect text content items from trailing model_output / text steps
        trailing_texts = []
        all_model_texts = []
        if isinstance(steps, list):
            for step in steps:
                s_type = str(step.get("type") if isinstance(step, dict) else getattr(step, "type", "") or "").lower()
                content_items = (step.get("content") if isinstance(step, dict) else getattr(step, "content", None)) or []
                step_parts = []
                if isinstance(content_items, list) and content_items:
                    for item in content_items:
                        i_type = str(item.get("type") if isinstance(item, dict) else getattr(item, "type", "") or "").lower()
                        i_text = item.get("text") if isinstance(item, dict) else getattr(item, "text", None)
                        if isinstance(i_text, str) and i_text and (i_type in ("text", "")):
                            step_parts.append(i_text)
                if not step_parts:
                    direct_txt = step.get("text") if isinstance(step, dict) else getattr(step, "text", None)
                    if isinstance(direct_txt, str) and direct_txt:
                        step_parts.append(direct_txt)

                if s_type in ("model_output", "text", "") and step_parts:
                    chunk = "\n".join(step_parts).strip()
                    if chunk:
                        all_model_texts.append(chunk)
                        trailing_texts.append(chunk)
                elif s_type in ("function_call", "code_execution", "tool_call"):
                    trailing_texts = []

        final_parts = trailing_texts or all_model_texts
        final_text = "\n\n".join(final_parts).strip() if final_parts else None
        return final_text, status, err_summary

    def _call_antigravity_rest(
        self,
        api_key: str,
        input_payload,
        system_instruction: str = None,
        max_total_tokens: int = 120000,
        timeout: float = 150.0,
    ):
        """Direct REST fallback for POST /v1beta/interactions with antigravity-preview-09-2026."""
        import requests
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "agent": self.agent_model_name,
            "input": input_payload,
            "environment": {"type": "remote"},
            "agent_config": {
                "type": "antigravity",
                "max_total_tokens": str(int(max_total_tokens)),
            },
        }
        if system_instruction:
            payload["system_instruction"] = system_instruction

        resp = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        # Resilient retry if preview schema rejects agent_config / max_total_tokens or environment object
        if resp.status_code == 400 and any(
            tok in (resp.text or "").lower() for tok in ("agent_config", "max_total_tokens", "environment")
        ):
            minimal_payload = {
                "agent": self.agent_model_name,
                "input": input_payload,
                "environment": "remote",
            }
            if system_instruction:
                minimal_payload["system_instruction"] = system_instruction
            resp = requests.post(
                "https://generativelanguage.googleapis.com/v1beta/interactions",
                headers=headers,
                json=minimal_payload,
                timeout=timeout,
            )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:260]}")
        return resp.json()

    def run_antigravity_agent(
        self,
        prompt_text: str,
        image_data=None,
        system_instruction: str = None,
        max_total_tokens: int = 120000,
        task_label: str = "Antigravity Agent",
        timeout: float = 150.0,
        category: str = "",
        abort_check=None,
    ):
        """
        Runs heavy-duty assignments, calculations/coding, exhaustive image analysis, document
        breakdowns, and /agent requests on Google's Antigravity Managed Agent
        (antigravity-preview-09-2026 — 60 RPM free/key, isolated Linux Python/Bash sandbox +
        Google Search + URL fetch + Vision).
        Automatically rotates across ALL available API keys (<10ms) if any key fails, times out,
        hits rate limits, or returns an empty/failed interaction.
        Returns clean text on success, or None so callers seamlessly fall back to Gemma 4 / Main Brain.
        """
        clean_prompt = str(prompt_text or "").strip()
        if not clean_prompt or not Config.ALL_KEYS:
            return None
        clean_sys = str(system_instruction or "").strip() or None

        def _aborted() -> bool:
            if callable(abort_check):
                try:
                    return bool(abort_check())
                except Exception:
                    return False
            return False

        if _aborted():
            return None

        # Flatten and base64-encode up to 4 images (Antigravity supports inline base64 images + text)
        raw_imgs = []
        if image_data is not None:
            if isinstance(image_data, list):
                for item in image_data:
                    if isinstance(item, list):
                        raw_imgs.extend([x for x in item if x is not None])
                    elif item is not None:
                        raw_imgs.append(item)
            else:
                raw_imgs.append(image_data)

        encoded_blocks = []
        for img_item in raw_imgs[:4]:
            b64_str, mime = self._encode_image_for_interactions(img_item)
            if b64_str and mime:
                encoded_blocks.append({"type": "image", "data": b64_str, "mime_type": mime})

        if encoded_blocks:
            input_payload = [{"type": "text", "text": clean_prompt}] + encoded_blocks
        else:
            input_payload = clean_prompt

        with self._agent_lock:
            if self.agent_client is None and genai is not None:
                self._configure_agent_lane(reset_cooldowns=False)

        exhausted_keys = set()
        invalid_keys = set()
        total_keys = len(Config.ALL_KEYS)
        max_attempts = max(1, total_keys)

        found_slot, _ = self._select_next_agent_key(
            excluded_keys=exhausted_keys,
            invalid_keys=invalid_keys,
            include_current=True,
        )
        if not found_slot:
            print(f"   ⚠️ [{task_label}] All Antigravity Agent keys on cooldown — falling back to next lane.")
            return None

        # Short circuit breaker ONLY when 2+ different keys consecutively timed out recently
        ag_timeout_until = float(getattr(self, "_agent_timeout_until", 0.0) or 0.0)
        if ag_timeout_until > time.time():
            rem_s = int(max(1.0, ag_timeout_until - time.time()))
            print(f"   ⏭️ [{task_label}] Antigravity sandbox cooling down ({rem_s}s left after multi-key timeout) — stepping to next lane.")
            return None

        base_timeout_s = max(10.0, float(timeout or 60.0))
        # Allow rotating through at least 2 keys on timeouts (and all keys on fast errors) without hanging indefinitely
        total_wall_budget_s = max(base_timeout_s * 2.15, 130.0)
        turn_t0 = time.time()
        timeout_hits = 0

        def _rotate_after_failure(failed_idx: int, reason_label: str, is_auth_err: bool = False) -> bool:
            t_rot = time.perf_counter()
            exhausted_keys.add(failed_idx)
            if is_auth_err:
                invalid_keys.add(failed_idx)
            found_next, _ = self._select_next_agent_key(
                excluded_keys=exhausted_keys,
                invalid_keys=invalid_keys,
                include_current=False,
            )
            rot_ms = (time.perf_counter() - t_rot) * 1000.0
            if found_next:
                with self._agent_lock:
                    next_num = (self.agent_key_index % total_keys) + 1
                print(
                    f"   ⚡ [{task_label}] Key #{failed_idx + 1} failed ({reason_label}) — "
                    f"rotated to Key #{next_num} in {rot_ms:.2f}ms"
                )
                return True
            print(f"   ⚠️ [{task_label}] Key #{failed_idx + 1} failed ({reason_label}) — all {total_keys} Antigravity keys exhausted.")
            return False

        for _ in range(max_attempts):
            if _aborted():
                print(f"   ✋ [{task_label}] Owner replied manually — cancelling Antigravity key retry.")
                return None

            with self._agent_lock:
                client = self.agent_client
                key_idx = self.agent_key_index % total_keys
                api_key = self._agent_active_key_value or Config.ALL_KEYS[key_idx]
                model_name = self.agent_model_name

            if key_idx in invalid_keys or key_idx in exhausted_keys:
                return None
            if self._agent_key_cooldown_remaining(key_idx) >= 300.0:
                if not _rotate_after_failure(key_idx, "cooldown active"):
                    return None
                continue

            elapsed_wall = time.time() - turn_t0
            remaining_wall = total_wall_budget_s - elapsed_wall
            if timeout_hits > 0 and remaining_wall < 20.0:
                print(f"   ⏱️ [{task_label}] Reached Antigravity wall budget ({elapsed_wall:.1f}s) — stepping to next lane.")
                return None

            eff_timeout_s = min(base_timeout_s, max(20.0, remaining_wall)) if timeout_hits > 0 else base_timeout_s
            eff_timeout_ms = int(eff_timeout_s * 1000)
            call_client = self._make_v1beta_client(api_key, timeout_ms=eff_timeout_ms) if (genai is not None and api_key) else client
            if call_client is None:
                call_client = client

            t0 = time.time()
            try:
                print(
                    f"   🚀 [Antigravity Agent | Key #{key_idx + 1}] Running {task_label} "
                    f"(images={len(encoded_blocks)}, timeout={int(eff_timeout_s)}s, sandbox=remote)..."
                )
                raw_result = None
                interactions_api = getattr(call_client, "interactions", None) if call_client is not None else None
                if interactions_api is not None and hasattr(interactions_api, "create"):
                    try:
                        sdk_kwargs = {
                            "agent": model_name,
                            "input": input_payload,
                            "environment": "remote",
                            "agent_config": {
                                "type": "antigravity",
                                "max_total_tokens": str(int(max_total_tokens)),
                            },
                            "timeout": float(eff_timeout_s),
                        }
                        if clean_sys:
                            sdk_kwargs["system_instruction"] = clean_sys
                        try:
                            raw_result = interactions_api.create(**sdk_kwargs)
                        except TypeError as te:
                            if "timeout" in str(te).lower():
                                sdk_kwargs.pop("timeout", None)
                                raw_result = interactions_api.create(**sdk_kwargs)
                            else:
                                raise
                    except (AttributeError, TypeError):
                        raw_result = self._call_antigravity_rest(
                            api_key,
                            input_payload,
                            system_instruction=clean_sys,
                            max_total_tokens=max_total_tokens,
                            timeout=eff_timeout_s,
                        )
                else:
                    raw_result = self._call_antigravity_rest(
                        api_key,
                        input_payload,
                        system_instruction=clean_sys,
                        max_total_tokens=max_total_tokens,
                        timeout=eff_timeout_s,
                    )

                final_text, status, err_summary = self._extract_interaction_output_text(raw_result)
                if status == "failed":
                    raise RuntimeError(f"Interaction failed: {err_summary or 'unknown error'}")
                if final_text:
                    elapsed_s = time.time() - t0
                    resolved_cat = str(category or "").strip() or ("image_analysis" if encoded_blocks else "antigravity")
                    is_vid_cat = "video" in resolved_cat
                    is_img_cat = bool(encoded_blocks) and (not is_vid_cat)
                    self._record_token_usage(
                        raw_result,
                        model_name=model_name,
                        key_num=key_idx + 1,
                        latency_ms=int(elapsed_s * 1000),
                        category=resolved_cat,
                        has_image=is_img_cat,
                        has_video=is_vid_cat,
                        content_summary=self._extract_media_summary_from_text(
                            final_text,
                            is_image=is_img_cat,
                            is_video=is_vid_cat,
                        ),
                    )
                    print(
                        f"   ✅ [Antigravity Agent | Key #{key_idx + 1} | {elapsed_s:.1f}s] "
                        f"{task_label} succeeded ({len(final_text)} chars)"
                    )
                    return final_text

                # Empty output -> cool down this key briefly and rotate to next key
                self._mark_agent_cooldown(key_idx, f"empty output status={status}")
                if not _rotate_after_failure(key_idx, f"empty output, status={status or 'unknown'}"):
                    return None
                continue

            except Exception as e:
                e_str = str(e).lower()
                is_auth_err = (
                    "api_key_invalid" in e_str or "api key not valid" in e_str
                    or "access_token_type_unsupported" in e_str or "api_key_service_blocked" in e_str
                    or "unauthenticated" in e_str or "'code': 401" in e_str or '"code": 401' in e_str
                    or "http 401" in e_str or "status: 401" in e_str
                    or bool(re.search(r"\b401\s+unauthenticated\b", e_str))
                )
                is_timeout_err = any(
                    tok in e_str for tok in ("timed out", "timeout", "readtimeout", "deadline_exceeded", "504")
                )

                self._mark_agent_cooldown(key_idx, e_str)

                if is_auth_err:
                    if not _rotate_after_failure(key_idx, f"auth error: {str(e)[:80]}", is_auth_err=True):
                        return None
                    continue

                if is_timeout_err:
                    timeout_hits += 1
                    elapsed_key = time.time() - t0
                    # Rotate to another key on first timeout; only trip short global breaker if 2+ keys consecutively time out
                    if timeout_hits >= 2:
                        self._agent_timeout_until = time.time() + 300.0
                        print(
                            f"   ⏱️ [{task_label}] Antigravity timed out on Key #{key_idx + 1} after {elapsed_key:.1f}s "
                            f"({timeout_hits} consecutive key timeouts) — cooling Antigravity for 300s and stepping to next lane."
                        )
                        return None
                    if not _rotate_after_failure(key_idx, f"timed out after {elapsed_key:.1f}s"):
                        self._agent_timeout_until = time.time() + 300.0
                        return None
                    continue

                # Any other error (429, 403, 404, 503, 500, Interaction failed, connection drop, etc.) -> rotate immediately!
                if not _rotate_after_failure(key_idx, str(e)[:110]):
                    return None
                continue

        return None

    def _switch_research_key_locked(self, key_idx: int) -> bool:
        n_keys = max(1, len(Config.ALL_KEYS))
        target_idx = key_idx % n_keys
        changed = target_idx != self.research_key_index
        self.research_key_index = target_idx
        return changed

    def _research_key_cooldown_remaining(self, key_idx: int, now: float = None) -> float:
        now = now if now is not None else time.time()
        with self._research_lock:
            until = float(self._research_key_cooldown_until.get(key_idx, 0.0) or 0.0)
            return max(0.0, until - now)

    def _mark_research_cooldown(self, key_idx: int, err_msg: str = ""):
        low = str(err_msg or "").lower()
        if any(tok in low for tok in ("401", "api_key_invalid", "api key not valid", "unauthenticated", "403", "permission_denied", "404", "not found", "free tier", "daily", "perday")):
            dur = 3600.0
        elif any(tok in low for tok in ("429", "resource_exhausted", "quota", "rate limit", "rate_limit", "too_many_requests", "exhausted", "503", "504", "unavailable", "timeout", "timed out")):
            dur = 120.0
        else:
            dur = 60.0
        with self._research_lock:
            self._research_key_cooldown_until[key_idx] = max(
                float(self._research_key_cooldown_until.get(key_idx, 0.0) or 0.0),
                time.time() + dur,
            )

    def _select_next_research_key(self, excluded_keys=None, invalid_keys=None, include_current: bool = True):
        keys_snapshot = list(Config.ALL_KEYS)
        if not keys_snapshot:
            return False, False
        n_keys = len(keys_snapshot)
        excl = set(excluded_keys or ())
        bad = set(invalid_keys or ())
        now = time.time()

        with self._research_lock:
            cur_k = self.research_key_index % n_keys
            ordered = ([cur_k] if include_current else []) + [(cur_k + off) % n_keys for off in range(1, n_keys)]

            for k in ordered:
                if k in bad or k in excl:
                    continue
                if self._research_key_cooldown_remaining(k, now=now) <= 0.0:
                    return True, self._switch_research_key_locked(k)

            best_k = None
            best_rem = float("inf")
            for k in ordered:
                if k in bad or k in excl:
                    continue
                rem = self._research_key_cooldown_remaining(k, now=now)
                if rem < 300.0 and rem < best_rem:
                    best_rem = rem
                    best_k = k
            if best_k is not None:
                return True, self._switch_research_key_locked(best_k)
        return False, False

    def _call_deep_research_rest(self, api_key: str, query_text: str, timeout: float = 30.0):
        import requests
        headers = {
            "x-goog-api-key": api_key,
            "Content-Type": "application/json",
        }
        payload = {
            "agent": self.research_agent_name,
            "input": str(query_text),
            "background": True,
        }
        resp = requests.post(
            "https://generativelanguage.googleapis.com/v1beta/interactions",
            headers=headers,
            json=payload,
            timeout=timeout,
        )
        if resp.status_code not in (200, 201, 202):
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:260]}")
        return resp.json()

    def _get_deep_research_rest(self, api_key: str, interaction_id: str, timeout: float = 30.0):
        import requests
        headers = {
            "x-goog-api-key": api_key,
        }
        resp = requests.get(
            f"https://generativelanguage.googleapis.com/v1beta/interactions/{interaction_id}",
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}: {resp.text[:260]}")
        return resp.json()

    def run_deep_research(
        self,
        topic: str,
        system_context: str = "",
        max_wait_s: float = 300.0,
        poll_interval_s: float = 8.0,
        abort_check=None,
    ):
        """
        Runs autonomous multi-step Deep Research (`deep-research-preview-04-2026`) via
        Interactions API `v1beta` with `background=True` + polling and multi-key failover.
        If all keys reject/exhaust or exceed budget, falls back seamlessly to Antigravity Agent
        (and grounded Main Brain) so `/research` always delivers a clean researched report.
        """
        clean_topic = str(topic or "").strip()
        if not clean_topic:
            return None

        query_text = clean_topic
        if system_context and str(system_context).strip():
            query_text = f"{str(system_context).strip()}\n\nResearch topic:\n{clean_topic}"

        def _aborted() -> bool:
            if callable(abort_check):
                try:
                    return bool(abort_check())
                except Exception:
                    return False
            return False

        self._last_research_engine = ""
        keys_snapshot = list(Config.ALL_KEYS)
        total_keys = len(keys_snapshot)
        deadline = time.time() + max(15.0, float(max_wait_s or 300.0))

        if total_keys > 0:
            exhausted_keys = set()
            invalid_keys = set()
            found_slot, _ = self._select_next_research_key(
                excluded_keys=exhausted_keys,
                invalid_keys=invalid_keys,
                include_current=True,
            )

            while found_slot and len(exhausted_keys) < total_keys and time.time() < deadline:
                if _aborted():
                    return None

                with self._research_lock:
                    key_idx = self.research_key_index % total_keys
                api_key = keys_snapshot[key_idx]
                call_client = self._make_v1beta_client(api_key, timeout_ms=32_000) if genai is not None else None
                interactions_api = getattr(call_client, "interactions", None) if call_client is not None else None

                t0 = time.time()
                try:
                    print(f"   🔬 [Deep Research | {self.research_agent_name} | Key #{key_idx + 1}] Starting background research...")
                    used_rest = False
                    if interactions_api is not None and hasattr(interactions_api, "create"):
                        try:
                            dr_kwargs = {
                                "agent": self.research_agent_name,
                                "input": query_text,
                                "background": True,
                                "timeout": 30.0,
                            }
                            try:
                                raw_result = interactions_api.create(**dr_kwargs)
                            except TypeError as te:
                                if "timeout" in str(te).lower():
                                    dr_kwargs.pop("timeout", None)
                                    raw_result = interactions_api.create(**dr_kwargs)
                                else:
                                    raise
                        except (AttributeError, TypeError):
                            used_rest = True
                            raw_result = self._call_deep_research_rest(api_key, query_text, timeout=30.0)
                    else:
                        used_rest = True
                        raw_result = self._call_deep_research_rest(api_key, query_text, timeout=30.0)

                    interaction_id = (
                        raw_result.get("id")
                        if isinstance(raw_result, dict)
                        else getattr(raw_result, "id", None)
                    )
                    final_text, status, err_summary = self._extract_interaction_output_text(raw_result)

                    poll_failures = 0
                    while status not in ("completed", "failed", "cancelled", "incomplete") and interaction_id and time.time() < deadline:
                        if _aborted():
                            return None
                        sleep_for = min(max(0.0, float(poll_interval_s)), max(0.0, deadline - time.time()))
                        if sleep_for > 0:
                            time.sleep(sleep_for)
                        try:
                            if not used_rest and interactions_api is not None and hasattr(interactions_api, "get"):
                                try:
                                    try:
                                        raw_result = interactions_api.get(interaction_id, timeout=30.0)
                                    except TypeError as te:
                                        if "timeout" in str(te).lower():
                                            raw_result = interactions_api.get(interaction_id)
                                        else:
                                            raise
                                except (AttributeError, TypeError):
                                    used_rest = True
                                    raw_result = self._get_deep_research_rest(api_key, str(interaction_id), timeout=30.0)
                            else:
                                raw_result = self._get_deep_research_rest(api_key, str(interaction_id), timeout=30.0)
                            poll_failures = 0
                        except Exception as poll_err:
                            poll_failures += 1
                            p_low = str(poll_err).lower()
                            if poll_failures >= 2 or any(tok in p_low for tok in ("401", "403", "404", "429", "resource_exhausted")):
                                raise poll_err
                            continue
                        final_text, status, err_summary = self._extract_interaction_output_text(raw_result)

                    if status == "failed":
                        raise RuntimeError(f"Deep Research failed: {err_summary or 'unknown error'}")

                    if status == "completed" and final_text:
                        elapsed_s = time.time() - t0
                        self._record_token_usage(
                            raw_result,
                            model_name=self.research_agent_name,
                            key_num=key_idx + 1,
                            latency_ms=int(elapsed_s * 1000),
                            category="deep_research",
                        )
                        self._last_research_engine = f"Gemini Deep Research (Key #{key_idx + 1})"
                        print(f"   ✅ [Deep Research | Key #{key_idx + 1} | {elapsed_s:.1f}s] Completed ({len(final_text)} chars)")
                        return final_text

                    if time.time() >= deadline:
                        print("   ⏱️ [Deep Research] Reached wait budget — falling back to Antigravity Research.")
                        break

                    raise RuntimeError(f"Empty or incomplete output (status={status or 'unknown'})")

                except Exception as e:
                    e_str = str(e).lower()
                    self._mark_research_cooldown(key_idx, e_str)
                    exhausted_keys.add(key_idx)
                    if any(tok in e_str for tok in ("401", "api_key_invalid", "api key not valid", "unauthenticated")):
                        invalid_keys.add(key_idx)
                    print(f"   ⚠️ [Deep Research | Key #{key_idx + 1}] Failed ({str(e)[:120]}) — rotating key...")
                    found_slot, _ = self._select_next_research_key(
                        excluded_keys=exhausted_keys,
                        invalid_keys=invalid_keys,
                        include_current=False,
                    )

        # Seamless fallback to Antigravity Agent (+ grounded Main Brain) if Deep Research unavailable/exhausted
        if _aborted():
            return None

        ag_prompt = (
            "Conduct a thorough, well-structured, factual research report on the topic below using live Google Search and authoritative sources.\n"
            "Include an executive summary, key findings with clear sections/bullets, data points/dates where verified, and concise practical takeaways.\n\n"
            f"Topic: {clean_topic}"
        )
        if system_context and str(system_context).strip():
            ag_prompt = f"{str(system_context).strip()}\n\n{ag_prompt}"

        ag_res = self.run_antigravity_agent(
            ag_prompt,
            task_label="Deep Research Fallback",
            timeout=150.0,
            category="deep_research",
            abort_check=abort_check,
        )
        if ag_res and str(ag_res).strip():
            self._last_research_engine = "Antigravity Research Fallback"
            return str(ag_res).strip()

        fb_res = self._safe_generate(
            ag_prompt,
            use_search=True,
            long_output=True,
            deep_work=True,
            category="deep_research",
        )
        if fb_res and str(fb_res).strip():
            self._last_research_engine = f"{self.model_name} Grounded Research"
            return str(fb_res).strip()

        return None

    def _generate_gemma_fallback(
        self,
        prompt_text,
        image_data=None,
        temperature=None,
        long_output: bool = False,
        deep_work: bool = False,
        category: str = "",
        reason: str = "",
    ):
        """
        High-quota open-model lane (Gemma 4 31B IT -> Gemma 4 26B A4B MoE IT,
        30 RPM / 14,400 RPD FREE per key = 86,400 RPD across 6 keys!).
        Used BOTH proactively to offload token-heavy workloads (images, memory compression,
        long context) off flagship Gemini AND as Tier-2 safety net when flagship models 503/504.
        Rotates Key-First, Model-Sweep across all Gemma models on the current key before
        rotating forward to the next key (no pinned key).
        """
        if not Config.ALL_KEYS or not self.gemma_fallback_models:
            return None

        keys_snapshot = list(Config.ALL_KEYS)
        n_keys = len(keys_snapshot)
        with self._gemma_lock:
            start_k = self.gemma_key_index % n_keys

        clean_images = []
        if image_data is not None:
            if isinstance(image_data, list):
                for item in image_data:
                    if isinstance(item, list):
                        clean_images.extend([x for x in item if x is not None])
                    elif item is not None:
                        clean_images.append(item)
            else:
                clean_images.append(image_data)

        encoded_images = []
        for img_item in clean_images:
            b64_str, mime = self._encode_image_for_interactions(img_item)
            if b64_str and mime:
                encoded_images.append((b64_str, mime))

        input_payload = self._build_interaction_input(
            str(prompt_text),
            encoded_images=encoded_images,
        )
        fallback_contents = [prompt_text]
        if clean_images:
            fallback_contents.extend(clean_images)

        gemma_start = time.time()
        if deep_work:
            gemma_timeout_ms = 45_000
            max_gemma_budget = 55.0
        elif long_output:
            gemma_timeout_ms = 14_000
            max_gemma_budget = 22.0
        elif clean_images:
            gemma_timeout_ms = 8_500
            max_gemma_budget = 11.5
        else:
            gemma_timeout_ms = 10_000
            max_gemma_budget = 16.0
        overloaded_gemma_models = set()
        invalid_keys = set()
        g_clients = {}
        lane_tag = f"Gemma 4 Offload:{reason}" if reason else "Gemma 4 Safety Net"

        # For image/vision calls, prioritize fast 26B A4B MoE (~5-7s) ahead of dense 31B while keeping canonical m_idx keys
        indexed_models = list(enumerate(self.gemma_fallback_models))
        if clean_images and len(indexed_models) > 1:
            indexed_models.sort(key=lambda pair: (0 if "26b" in str(pair[1]).lower() else 1, pair[0]))

        gemma_cfgs = {
            m_idx: (
                self._build_generate_config(
                    g_model, use_search=False, temperature=temperature, deep_thinking=False, deep_work=deep_work
                ),
                self._build_interaction_generation_config(
                    g_model, temperature=temperature, deep_thinking=False, deep_work=deep_work
                ),
            )
            for m_idx, g_model in indexed_models
        }

        for k_off in range(n_keys):
            if (time.time() - gemma_start) >= max_gemma_budget:
                print(f"   ⏱️ [{lane_tag}] Reached {int(time.time() - gemma_start)}s budget — stepping to next lane...")
                break
            k_idx = (start_k + k_off) % n_keys
            if k_idx in invalid_keys:
                continue

            for m_idx, g_model in indexed_models:
                if (time.time() - gemma_start) >= max_gemma_budget:
                    print(f"   ⏱️ [{lane_tag}] Reached {int(time.time() - gemma_start)}s budget — stepping to next lane...")
                    break
                if m_idx in overloaded_gemma_models:
                    continue

                now = time.time()
                with self._gemma_lock:
                    cd_until = float(self._gemma_pair_cooldown_until.get((k_idx, m_idx), 0.0))
                    ov_until = float(self._gemma_model_overload_until.get(m_idx, 0.0))
                if ov_until > now:
                    overloaded_gemma_models.add(m_idx)
                    continue
                if cd_until > now:
                    continue

                g_client = g_clients.get(k_idx)
                if g_client is None:
                    try:
                        g_client = self._make_genai_client(keys_snapshot[k_idx], timeout_ms=gemma_timeout_ms)
                    except Exception:
                        g_client = None
                    if g_client is None:
                        break
                    g_clients[k_idx] = g_client

                g_cfg, ix_cfg = gemma_cfgs[m_idx]
                try:
                    t_call = time.perf_counter()
                    print(f"   🦙 [{lane_tag} | {g_model} Key #{k_idx + 1}] Running...")
                    response, txt = self._call_model_via_interactions(
                        g_client,
                        g_model,
                        input_payload,
                        generation_config=ix_cfg,
                        fallback_contents=fallback_contents,
                        fallback_gc_config=g_cfg,
                        store=False,
                        timeout_s=gemma_timeout_ms / 1000.0,
                    )
                    self._record_token_usage(
                        response,
                        model_name=g_model,
                        key_num=k_idx + 1,
                        latency_ms=int((time.perf_counter() - t_call) * 1000),
                        category=category,
                        has_image=bool(clean_images),
                        content_summary=self._extract_media_summary_from_text(
                            txt, is_image=bool(clean_images)
                        ),
                    )
                    if txt and str(txt).strip():
                        with self._gemma_lock:
                            self.gemma_key_index = k_idx
                        self.last_error = ""
                        return str(txt).strip()
                    print(f"   ⚠️ [Gemma 4 Safety Net] {g_model} returned empty text on Key #{k_idx + 1}.")
                except Exception as e:
                    e_str = str(e).lower()
                    is_g_auth = (
                        any(tok in e_str for tok in ("api_key_invalid", "api key not valid", "unauthenticated", "'code': 401", '"code": 401', "status: 401", "http 401"))
                        or bool(re.search(r"\b401\s+unauthenticated\b", e_str))
                    )
                    if is_g_auth:
                        print(f"   ⚠️ [Gemma 4 Safety Net] Key #{k_idx + 1} invalid/auth error ({str(e)[:110]}); skipping key.")
                        invalid_keys.add(k_idx)
                        with self._gemma_lock:
                            for mi in range(len(self.gemma_fallback_models)):
                                self._gemma_pair_cooldown_until[(k_idx, mi)] = time.time() + 3600.0
                        break
                    is_g_quota = any(tok in e_str for tok in ("429", "resource_exhausted", "quota", "rate limit", "403", "404", "not found"))
                    is_g_overload = (not is_g_quota) and any(
                        tok in e_str for tok in ("503", "504", "unavailable", "overloaded", "deadline_exceeded", "readtimeout", "timed out", "timeout")
                    )
                    if is_g_overload:
                        print(f"   ⚠️ [Gemma 4 Safety Net] {g_model} global 503/504 on Key #{k_idx + 1}: {str(e)[:110]} — skipping {g_model} for 20s.")
                        overloaded_gemma_models.add(m_idx)
                        with self._gemma_lock:
                            self._gemma_model_overload_until[m_idx] = time.time() + 20.0
                        continue
                    if is_g_quota:
                        cd = 3600.0 if any(tok in e_str for tok in ("404", "not found", "403", "daily", "perday")) else 45.0
                        print(f"   ⚠️ [Gemma 4 Safety Net] {g_model} quota/unavailable on Key #{k_idx + 1}: {self._format_api_error(e, 420)}")
                        with self._gemma_lock:
                            self._gemma_pair_cooldown_until[(k_idx, m_idx)] = time.time() + cd
                        continue
                    print(f"   ⚠️ [Gemma 4 Safety Net] {g_model} error on Key #{k_idx + 1}: {self._format_api_error(e, 240)}")
                    continue

        return None

    def _generate_emergency_lifeboat(
        self,
        prompt_text,
        image_data=None,
        audio_part=None,
        audio_bytes: bytes = None,
        audio_mime: str = "",
        temperature=None,
        long_output: bool = False,
        deep_work: bool = False,
        category: str = "",
    ):
        """
        Tier-3 Final Emergency Lifeboat (gemini-3.5-flash-lite -> gemini-3.1-flash-lite,
        15 RPM free per key = 90 RPM across 6 keys each, sub-2s latency with thinking_level='MINIMAL').
        Used for fast owner-media vision fallback (0 flagship burn), native audio emotion/cue analysis,
        AND emergency rescue if Tier 1 + Tier 2 simultaneously fail/503/504.
        Rotates Key-First, Model-Sweep across all Lifeboat models on the current key before rotating forward.
        """
        if not Config.ALL_KEYS or not self.emergency_lifeboat_models:
            return None

        keys_snapshot = list(Config.ALL_KEYS)
        n_keys = len(keys_snapshot)
        with self._lifeboat_lock:
            start_k = self.lifeboat_key_index % n_keys

        clean_images = []
        if image_data is not None:
            if isinstance(image_data, list):
                for item in image_data:
                    if isinstance(item, list):
                        clean_images.extend([x for x in item if x is not None])
                    elif item is not None:
                        clean_images.append(item)
            else:
                clean_images.append(image_data)

        encoded_images = []
        for img_item in clean_images:
            b64_str, mime = self._encode_image_for_interactions(img_item)
            if b64_str and mime:
                encoded_images.append((b64_str, mime))

        input_payload = self._build_interaction_input(
            str(prompt_text),
            encoded_images=encoded_images,
            audio_bytes=audio_bytes,
            audio_mime=audio_mime,
        )
        fallback_contents = [prompt_text]
        if clean_images:
            fallback_contents.extend(clean_images)
        if audio_part is not None:
            fallback_contents.append(audio_part)
        elif audio_bytes:
            fallback_aud_part = self._build_inline_audio_part(audio_bytes, audio_mime or "audio/ogg")
            if fallback_aud_part is not None:
                fallback_contents.append(fallback_aud_part)

        has_audio_media = bool(audio_part is not None or audio_bytes)
        lifeboat_start = time.time()
        if deep_work:
            lb_timeout_ms = 30_000
            max_lifeboat_budget = 40.0
        elif long_output or clean_images:
            lb_timeout_ms = 18_000
            max_lifeboat_budget = 25.0
        elif has_audio_media:
            lb_timeout_ms = 12_000
            max_lifeboat_budget = 16.0
        else:
            lb_timeout_ms = 10_000
            max_lifeboat_budget = 20.0
        overloaded_models = set()
        invalid_keys = set()
        lb_clients = {}

        use_reply_reasoning = (not category) or (
            str(category).strip().lower()
            in ("text_reply", "image_analysis", "cached_image_followup", "audio_analysis", "video_analysis")
        )
        lb_label = f"Flash-Lite:{category}" if category else "Tier-3 Emergency Lifeboat"
        lb_cfgs = {
            m_idx: (
                self._build_generate_config(
                    lb_model,
                    use_search=False,
                    temperature=temperature,
                    deep_thinking=use_reply_reasoning,
                    deep_work=deep_work,
                    image_reasoning=bool(clean_images),
                ),
                self._build_interaction_generation_config(
                    lb_model,
                    temperature=temperature,
                    deep_thinking=use_reply_reasoning,
                    deep_work=deep_work,
                    image_reasoning=bool(clean_images),
                ),
            )
            for m_idx, lb_model in enumerate(self.emergency_lifeboat_models)
        }

        for k_off in range(n_keys):
            if (time.time() - lifeboat_start) >= max_lifeboat_budget:
                break
            k_idx = (start_k + k_off) % n_keys
            if k_idx in invalid_keys:
                continue

            for m_idx, lb_model in enumerate(self.emergency_lifeboat_models):
                if (time.time() - lifeboat_start) >= max_lifeboat_budget:
                    break
                if m_idx in overloaded_models:
                    continue

                now = time.time()
                with self._lifeboat_lock:
                    cd_until = float(self._lifeboat_pair_cooldown_until.get((k_idx, m_idx), 0.0))
                    ov_until = float(self._lifeboat_model_overload_until.get(m_idx, 0.0))
                if ov_until > now:
                    overloaded_models.add(m_idx)
                    continue
                if cd_until > now:
                    continue

                lb_client = lb_clients.get(k_idx)
                if lb_client is None:
                    try:
                        lb_client = self._make_genai_client(keys_snapshot[k_idx], timeout_ms=lb_timeout_ms)
                    except Exception:
                        lb_client = None
                    if lb_client is None:
                        break
                    lb_clients[k_idx] = lb_client

                lb_cfg, ix_cfg = lb_cfgs[m_idx]
                try:
                    t_call = time.perf_counter()
                    print(f"   🛟 [{lb_label} | {lb_model} Key #{k_idx + 1}] Serving fast reply...")
                    response, txt = self._call_model_via_interactions(
                        lb_client,
                        lb_model,
                        input_payload,
                        generation_config=ix_cfg,
                        fallback_contents=fallback_contents,
                        fallback_gc_config=lb_cfg,
                        store=False,
                        timeout_s=lb_timeout_ms / 1000.0,
                    )
                    self._record_token_usage(
                        response,
                        model_name=lb_model,
                        key_num=k_idx + 1,
                        latency_ms=int((time.perf_counter() - t_call) * 1000),
                        category=category,
                        has_image=bool(clean_images),
                        has_audio=has_audio_media,
                        content_summary=self._extract_media_summary_from_text(
                            txt, is_image=bool(clean_images)
                        ),
                    )
                    if txt and str(txt).strip():
                        with self._lifeboat_lock:
                            self.lifeboat_key_index = k_idx
                        self.last_error = ""
                        return str(txt).strip()
                except Exception as e:
                    e_str = str(e).lower()
                    if any(tok in e_str for tok in ("api_key_invalid", "api key not valid", "401", "unauthenticated")):
                        invalid_keys.add(k_idx)
                        with self._lifeboat_lock:
                            for mi in range(len(self.emergency_lifeboat_models)):
                                self._lifeboat_pair_cooldown_until[(k_idx, mi)] = time.time() + 3600.0
                        break
                    is_lb_quota = any(tok in e_str for tok in ("429", "resource_exhausted", "quota", "rate limit", "403", "404", "not found"))
                    is_lb_overload = (not is_lb_quota) and any(
                        tok in e_str for tok in ("503", "504", "unavailable", "overloaded", "deadline_exceeded", "readtimeout", "timed out", "timeout")
                    )
                    if is_lb_overload:
                        print(f"   ⚠️ [Tier-3 Lifeboat] {lb_model} global 503/504 on Key #{k_idx + 1}: {self._format_api_error(e, 240)} — skipping for 20s.")
                        overloaded_models.add(m_idx)
                        with self._lifeboat_lock:
                            self._lifeboat_model_overload_until[m_idx] = time.time() + 20.0
                        continue
                    if is_lb_quota:
                        cd = 3600.0 if any(tok in e_str for tok in ("404", "not found", "403", "daily", "perday")) else 45.0
                        print(f"   ⚠️ [Tier-3 Lifeboat] {lb_model} quota/unavailable on Key #{k_idx + 1}: {self._format_api_error(e, 420)}")
                        with self._lifeboat_lock:
                            self._lifeboat_pair_cooldown_until[(k_idx, m_idx)] = time.time() + cd
                        continue
                    print(f"   ⚠️ [Tier-3 Lifeboat] {lb_model} error on Key #{k_idx + 1}: {self._format_api_error(e, 240)}")
                    continue

        return None

    def upload_file(self, file_path, client=None):
        """Uploads a file (PDF, Audio, etc.) to Gemini using the File API."""
        try:
            if client is None:
                with self._key_lock:
                    client = self.client
            if not client:
                return None
            print(f"   📤 Uploading file: {file_path}")
            # New SDK usage for uploading
            uploaded_file = client.files.upload(file=file_path)
            print(f"   ✅ File uploaded: {uploaded_file.name}")

            # --- FIX: WAIT FOR AUDIO PROCESSING ---
            # Gemini needs a few seconds to process audio/video files on their servers
            # before the AI is actually able to "hear" or "see" them.
            if file_path.endswith(('.ogg', '.mp3', '.wav', '.mp4', '.m4a')):
                print("   ⏳ Waiting 3 seconds for Google to process the audio...")
                time.sleep(3)

            return uploaded_file
        except Exception as e:
            print(f"   ❌ File upload failed: {e}")
            return None

    def _save_image_as_png(self, raw_bytes, out_dir, prefix="udo_image"):
        """Saves image bytes as a clean WhatsApp-friendly PNG (converts WebP/etc. via Pillow)."""
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filepath = os.path.abspath(os.path.join(out_dir, f"{prefix}_{ts}.png"))
        try:
            import io
            from PIL import Image
            img = Image.open(io.BytesIO(raw_bytes))
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGB")
            img.save(filepath, format="PNG")
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                return filepath
        except Exception:
            pass
        with open(filepath, "wb") as f:
            f.write(raw_bytes)
        return filepath

    def _generate_image_hf(self, clean_prompt, out_dir):
        """Optional Hugging Face Inference API fallback when HF_TOKEN is configured."""
        hf_token = (os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACE_API_KEY") or "").strip()
        if not hf_token:
            return None, "HF_TOKEN not set"
        import requests
        models = [
            "black-forest-labs/FLUX.1-schnell",
            "stabilityai/stable-diffusion-xl-base-1.0",
        ]
        last_err = "Hugging Face image generation failed."
        for model_id in models:
            try:
                print(f"   🎨 Trying Hugging Face image model: {model_id}...")
                resp = requests.post(
                    f"https://router.huggingface.co/hf-inference/models/{model_id}",
                    headers={
                        "Authorization": f"Bearer {hf_token}",
                        "Accept": "image/png",
                    },
                    json={"inputs": clean_prompt},
                    timeout=45,
                )
                ctype = (resp.headers.get("content-type") or "").lower()
                if resp.status_code == 200 and resp.content and ctype.startswith("image/"):
                    fp = self._save_image_as_png(resp.content, out_dir, prefix="udo_hf")
                    print(f"   ✅ Image generated via HF ({model_id}): {fp}")
                    return fp, None
                last_err = f"HF {model_id} HTTP {resp.status_code}: {resp.text[:140]}"
            except Exception as e:
                last_err = str(e)[:180]
        return None, last_err

    def _pick_aihorde_models(self, headers):
        """Picks active fast general-purpose SFW models on AI Horde with available GPU workers."""
        import requests
        blocked_tokens = (
            "nsfw", "hentai", "porn", "sex", "furry", "yiff", "pony", "anime", "waifu",
            "inpaint", "control", "upscale", "pix2pix", "depth", "canny", "flux",
        )
        preferred = []
        fallback = []
        try:
            r = requests.get(
                "https://aihorde.net/api/v2/status/models?type=image&min_count=1",
                headers=headers,
                timeout=8,
            )
            if r.status_code == 200:
                items = r.json() if isinstance(r.json(), list) else []
                # Prefer high-worker-count, low-ETA general models
                items.sort(key=lambda m: (-(int(m.get("count") or 0)), int(m.get("eta") or 999)))
                for m in items:
                    name = str(m.get("name") or "").strip()
                    low = name.lower()
                    if not name or any(b in low for b in blocked_tokens):
                        continue
                    if int(m.get("count") or 0) >= 2 and int(m.get("eta") or 999) <= 120:
                        preferred.append(name)
                    else:
                        fallback.append(name)
                    if len(preferred) >= 4:
                        break
        except Exception as e:
            print(f"   ⚠️ AI Horde model discovery note: {e}")
        chosen = preferred[:4] or fallback[:4]
        return chosen

    def _generate_image_aihorde(self, clean_prompt, out_dir, max_wait_sec=75):
        """
        Free, non-profit, keyless AI image generation fallback via AI Horde
        (https://aihorde.net) using optional AI_HORDE_API_KEY or anonymous key '0000000000'.
        """
        import base64
        import requests

        api_key = (os.getenv("AI_HORDE_API_KEY") or "").strip() or "0000000000"
        headers = {
            "apikey": api_key,
            "Client-Agent": "ProjectBailey-Udo:1.0:daniyung07",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

        chosen_models = self._pick_aihorde_models(headers)
        payload = {
            "prompt": f"{clean_prompt}, high quality, detailed, sharp focus ### lowres, blurry, deformed, watermark, text, nsfw",
            "params": {
                "width": 512,
                "height": 512,
                "steps": 20,
                "cfg_scale": 7.0,
                "n": 1,
                "sampler_name": "k_euler_a",
            },
            "nsfw": False,
            "censor_nsfw": True,
            "trusted_workers": False,
            "slow_workers": True,
            "r2": True,
        }
        if chosen_models:
            payload["models"] = chosen_models

        try:
            print(f"   🎨 Fallback: Submitting free AI Horde image job (models={chosen_models or 'auto'})...")
            sub = requests.post(
                "https://aihorde.net/api/v2/generate/async",
                headers=headers,
                json=payload,
                timeout=15,
            )
            if sub.status_code not in (200, 202):
                # Retry once without pinning models if model list was rejected
                if "models" in payload:
                    payload.pop("models", None)
                    sub = requests.post(
                        "https://aihorde.net/api/v2/generate/async",
                        headers=headers,
                        json=payload,
                        timeout=15,
                    )
                if sub.status_code not in (200, 202):
                    return None, f"AI Horde submit HTTP {sub.status_code}: {sub.text[:160]}"

            req_id = (sub.json() or {}).get("id")
            if not req_id:
                return None, "AI Horde returned no request ID."
            print(f"   ⏳ AI Horde job queued (id={req_id[:12]}...). Waiting for volunteer GPU...")

            deadline = time.time() + max_wait_sec
            while time.time() < deadline:
                time.sleep(3.0)
                chk = requests.get(
                    f"https://aihorde.net/api/v2/generate/check/{req_id}",
                    headers=headers,
                    timeout=10,
                )
                if chk.status_code != 200:
                    continue
                cdata = chk.json() or {}
                if cdata.get("faulted"):
                    return None, "AI Horde job faulted."
                if cdata.get("is_possible") is False:
                    return None, "AI Horde currently has no eligible image worker."
                if cdata.get("done"):
                    st = requests.get(
                        f"https://aihorde.net/api/v2/generate/status/{req_id}",
                        headers=headers,
                        timeout=15,
                    )
                    if st.status_code != 200:
                        return None, f"AI Horde status HTTP {st.status_code}"
                    gens = (st.json() or {}).get("generations") or []
                    for g in gens:
                        if g.get("censored"):
                            continue
                        img_ref = str(g.get("img") or "").strip()
                        if not img_ref:
                            continue
                        if img_ref.startswith(("http://", "https://")):
                            dl = requests.get(img_ref, timeout=25)
                            if dl.status_code == 200 and dl.content:
                                fp = self._save_image_as_png(dl.content, out_dir, prefix="udo_horde")
                                print(f"   ✅ Free AI Horde image ready ({len(dl.content)} bytes): {fp}")
                                return fp, None
                        else:
                            raw_bytes = base64.b64decode(img_ref)
                            if raw_bytes:
                                fp = self._save_image_as_png(raw_bytes, out_dir, prefix="udo_horde")
                                print(f"   ✅ Free AI Horde image ready ({len(raw_bytes)} bytes): {fp}")
                                return fp, None
                    return None, "AI Horde returned no usable image."

            # Cancel timed-out request politely
            try:
                requests.delete(f"https://aihorde.net/api/v2/generate/status/{req_id}", headers=headers, timeout=5)
            except Exception:
                pass
            return None, "AI Horde queue timed out (heavy volunteer load)."
        except Exception as e:
            return None, f"AI Horde error: {str(e)[:180]}"

    def generate_image(self, prompt_text, output_dir=None):
        """
        Generates an image using a 3-tier automatic chain:
        1. Gemini native image models (Nano Banana family) across all API keys
           (fast-skips free-tier keys with billing/limit-0 errors).
        2. Optional Hugging Face FLUX.1-schnell (if HF_TOKEN is set).
        3. Free keyless AI Horde fallback (works with zero billing/cards).
        Returns (file_path, error_message_or_None).
        """
        import base64

        clean_prompt = str(prompt_text or "").strip()
        if not clean_prompt:
            return None, "Empty image prompt."

        out_dir = output_dir or getattr(Config, "IMAGES_DIR", os.path.join("downloads", "images"))
        os.makedirs(out_dir, exist_ok=True)

        if not self.client and Config.ALL_KEYS:
            self.reload_keys()

        last_err = "Image generation unavailable right now."

        # --- TIER 1: GEMINI NATIVE IMAGE MODELS (Model-First, Key-Sweep via Interactions API) ---
        if Config.ALL_KEYS and self.image_models:
            keys_snapshot = list(Config.ALL_KEYS)
            start_key_idx = self.backup_key_index % len(keys_snapshot)
            now_ts = time.time()
            blocked_keys = {
                idx for idx, api_key in enumerate(keys_snapshot)
                if float(self._image_gen_blocked_until.get(api_key, 0.0)) > now_ts
            }
            overloaded_models = set()
            img_clients = {}
            unsupported_ix = getattr(self, "_interactions_unsupported_models", set())

            if len(blocked_keys) == len(keys_snapshot):
                print("   ⏭️ [Image Gen] All Gemini keys cached as free-tier (limit:0) — skipping straight to free image fallback.")
            else:
                for img_model in self.image_models:
                    if img_model in overloaded_models or len(blocked_keys) >= len(keys_snapshot):
                        continue
                    for key_offset in range(len(keys_snapshot)):
                        k_idx = (start_key_idx + key_offset) % len(keys_snapshot)
                        if k_idx in blocked_keys:
                            continue
                        api_key = keys_snapshot[k_idx]

                        img_client = img_clients.get(k_idx)
                        if img_client is None:
                            try:
                                img_client = self._make_genai_client(api_key, timeout_ms=55_000)
                            except Exception as e:
                                last_err = str(e)[:180]
                                img_client = None
                            if img_client is None:
                                continue
                            img_clients[k_idx] = img_client

                        try:
                            t_call = time.perf_counter()
                            print(f"   🎨 Generating image via {img_model} (Key #{k_idx + 1}): {clean_prompt[:80]}...")
                            response = None
                            interactions_api = getattr(img_client, "interactions", None)
                            can_try_ix = (
                                interactions_api is not None
                                and hasattr(interactions_api, "create")
                                and img_model not in unsupported_ix
                            )
                            used_gc = False
                            if can_try_ix:
                                try:
                                    img_ix_kwargs = {
                                        "model": img_model,
                                        "input": clean_prompt,
                                        "response_modalities": ["text", "image"],
                                        "store": False,
                                        "timeout": 55.0,
                                    }
                                    try:
                                        response = interactions_api.create(**img_ix_kwargs)
                                    except TypeError as te:
                                        if "timeout" in str(te).lower():
                                            img_ix_kwargs.pop("timeout", None)
                                            response = interactions_api.create(**img_ix_kwargs)
                                        else:
                                            raise
                                except (AttributeError, TypeError) as sig_err:
                                    models_api = getattr(img_client, "models", None)
                                    if models_api is None or not hasattr(models_api, "generate_content"):
                                        raise sig_err
                                    used_gc = True
                                except Exception as ix_err:
                                    ix_low = str(ix_err).lower()
                                    is_rotatable = any(
                                        tok in ix_low
                                        for tok in (
                                            "429", "resource_exhausted", "quota", "rate limit", "rate_limit", "too_many_requests",
                                            "api_key_invalid", "api key not valid", "401", "unauthenticated",
                                            "billing", "limit: 0", "free_tier", "403", "permission_denied",
                                            "503", "504", "unavailable", "overloaded", "deadline_exceeded", "readtimeout", "timed out", "timeout",
                                        )
                                    )
                                    models_api = getattr(img_client, "models", None)
                                    if (
                                        is_rotatable
                                        or models_api is None
                                        or not hasattr(models_api, "generate_content")
                                        or not any(tok in ix_low for tok in ("400", "404", "not found", "unsupported", "not supported", "invalid_argument"))
                                    ):
                                        raise
                                    if "interactions" in ix_low and ("not supported" in ix_low or "404" in ix_low):
                                        unsupported_ix.add(img_model)
                                    used_gc = True
                            else:
                                used_gc = True

                            if used_gc:
                                gc_kwargs = {"model": img_model, "contents": clean_prompt}
                                if types is not None and hasattr(types, "GenerateContentConfig"):
                                    gc_kwargs["config"] = types.GenerateContentConfig(response_modalities=["TEXT", "IMAGE"])
                                response = img_client.models.generate_content(**gc_kwargs)

                            self._record_token_usage(
                                response,
                                model_name=img_model,
                                key_num=k_idx + 1,
                                latency_ms=int((time.perf_counter() - t_call) * 1000),
                                category="image_generation",
                            )

                            raw_candidates = []
                            out_img = response.get("output_image") if isinstance(response, dict) else getattr(response, "output_image", None)
                            if out_img is not None:
                                out_data = out_img.get("data") if isinstance(out_img, dict) else getattr(out_img, "data", None)
                                if out_data:
                                    raw_candidates.append(out_data)

                            steps = (
                                (response.get("steps") or response.get("outputs"))
                                if isinstance(response, dict)
                                else (getattr(response, "steps", None) or getattr(response, "outputs", None))
                            )
                            if isinstance(steps, list):
                                for step in steps:
                                    s_type = str((step.get("type") if isinstance(step, dict) else getattr(step, "type", "")) or "").lower()
                                    if s_type == "image":
                                        s_data = step.get("data") if isinstance(step, dict) else getattr(step, "data", None)
                                        if s_data:
                                            raw_candidates.append(s_data)
                                        continue
                                    if s_type in ("model_output", ""):
                                        c_items = (step.get("content") if isinstance(step, dict) else getattr(step, "content", None)) or []
                                        if isinstance(c_items, list):
                                            for item in c_items:
                                                i_type = str((item.get("type") if isinstance(item, dict) else getattr(item, "type", "")) or "").lower()
                                                if i_type == "image":
                                                    i_data = item.get("data") if isinstance(item, dict) else getattr(item, "data", None)
                                                    if i_data:
                                                        raw_candidates.append(i_data)

                            parts = []
                            if getattr(response, "parts", None):
                                parts = list(response.parts)
                            elif getattr(response, "candidates", None):
                                for cand in response.candidates:
                                    content = getattr(cand, "content", None)
                                    if content and getattr(content, "parts", None):
                                        parts.extend(content.parts)
                            for part in parts:
                                inline = getattr(part, "inline_data", None)
                                if inline is not None:
                                    raw_data = getattr(inline, "data", None)
                                    if raw_data:
                                        raw_candidates.append(raw_data)

                            for raw_data in raw_candidates:
                                img_bytes = base64.b64decode(raw_data) if isinstance(raw_data, str) else bytes(raw_data)
                                if not img_bytes:
                                    continue
                                filepath = self._save_image_as_png(img_bytes, out_dir, prefix="udo_image")
                                print(f"   ✅ Image generated ({len(img_bytes)} bytes) via {img_model}: {filepath}")
                                return filepath, None

                            last_err = f"{img_model} returned no image bytes."
                        except Exception as e:
                            e_str = str(e)
                            last_err = e_str[:220]
                            low = e_str.lower()
                            print(f"   ⚠️ Image model {img_model} failed on Key #{k_idx + 1}: {last_err}")
                            # Cache 1h and sweep remaining keys if this key is invalid or free-tier (billing required)
                            if any(
                                tok in low
                                for tok in (
                                    "api_key_invalid", "api key not valid", "401", "unauthenticated",
                                    "billing", "limit: 0", "free_tier",
                                )
                            ):
                                self._image_gen_blocked_until[api_key] = time.time() + 3600.0
                                blocked_keys.add(k_idx)
                                print(f"   ⏭️ [Image Gen] Cached Key #{k_idx + 1} as free-tier/blocked for 1h — checking next key.")
                                continue
                            is_quota = any(tok in low for tok in ("429", "resource_exhausted", "quota", "rate limit", "403"))
                            is_overload = (not is_quota) and any(
                                tok in low for tok in ("503", "504", "unavailable", "overloaded", "deadline_exceeded", "readtimeout", "timed out", "timeout")
                            )
                            if is_overload:
                                print(f"   ⚠️ [Image Gen] {img_model} global 503/504 on Key #{k_idx + 1} — skipping {img_model}.")
                                overloaded_models.add(img_model)
                                break
                            continue

        # --- TIER 2: OPTIONAL HUGGING FACE FLUX ---
        hf_path, hf_err = self._generate_image_hf(clean_prompt, out_dir)
        if hf_path:
            return hf_path, None

        # --- TIER 3: FREE KEYLESS AI HORDE ---
        horde_path, horde_err = self._generate_image_aihorde(clean_prompt, out_dir)
        if horde_path:
            return horde_path, None

        return None, (horde_err or last_err)

    def _safe_generate(
        self,
        prompt_text,
        image_data=None,
        document_path=None,
        audio_path=None,
        youtube_url=None,
        temperature=None,
        use_search=False,
        long_output=False,
        deep_work=False,
        category: str = "",
        abort_check=None,
        allow_lifeboat: bool = True,
    ):
        """
        Generates content with instant (<=10ms) Model-First, Key-Sweep rotation
        (`gemini-helium` K1..K6 -> `gemini-4-hydrogen` K1..K6 -> `gemini-3.8-flash` K1..K6 -> `gemini-3.6-flash` K1..K6)
        via the Interactions API (`client.interactions.create`, with seamless `generate_content`
        fallback where needed). On global 503/504/timeout outages, skips globally overloaded
        models across keys and hands off immediately to Gemma 4 -> Flash-Lite.
        Supports 3 timeout/thinking tiers:
        - Casual chat: 12s timeout, LOW thinking, 38s total budget.
        - Heavy media / PDF / YouTube: 45s timeout, MEDIUM thinking, 90s total budget.
        - Coding & Assignments (deep_work=True): 120s timeout, HIGH thinking, 180s total budget.
        """
        if callable(abort_check) and abort_check():
            print("   🛑 [Main Brain] Reply aborted before start (manual owner reply detected).")
            return None

        if not self.client and Config.ALL_KEYS:
            self.reload_keys()

        total_keys = max(1, len(Config.ALL_KEYS))
        max_attempts = total_keys * len(self.available_models) + 6

        if not self.client and not Config.ALL_KEYS:
            return None

        uploaded_doc = None
        uploaded_audio = None
        inline_audio_part = None
        inline_audio_bytes = None
        audio_needs_file_api = False
        audio_mime = ""
        audio_bytes_len = 0
        if audio_path:
            inline_audio_part, audio_bytes_len, audio_mime, audio_needs_file_api = self._build_inline_audio_part(audio_path)
            try:
                if os.path.exists(audio_path):
                    sz = os.path.getsize(audio_path)
                    if 0 < sz <= 10 * 1024 * 1024:
                        with open(audio_path, "rb") as af:
                            inline_audio_bytes = af.read()
                        audio_bytes_len = len(inline_audio_bytes)
                        audio_mime = audio_mime or self._guess_audio_mime(audio_path)
                        audio_needs_file_api = False
            except Exception:
                pass
            if inline_audio_part is None and not inline_audio_bytes and not audio_needs_file_api:
                print(f"   ⚠️ Audio file unreadable or empty ({audio_path}); aborting audio generation safely.")
                return None

        clean_images = []
        encoded_images = []
        if image_data is not None:
            if isinstance(image_data, list):
                for item in image_data:
                    if isinstance(item, list):
                        clean_images.extend([x for x in item if x is not None])
                    elif item is not None:
                        clean_images.append(item)
            else:
                clean_images.append(image_data)
            for img_item in clean_images:
                b64_str, mime = self._encode_image_for_interactions(img_item)
                if b64_str and mime:
                    encoded_images.append((b64_str, mime))

        active_youtube_url = str(youtube_url or "").strip() or None
        active_prompt = prompt_text
        deep_thinking = bool(document_path or active_youtube_url)
        is_heavy_turn = bool(deep_work or long_output or audio_path or document_path or active_youtube_url)
        is_casual_image_turn = bool(clean_images and not is_heavy_turn)
        if deep_work:
            call_timeout_ms = 120_000
            max_main_budget = 180.0
            print("   🧠 [Deep Work Mode] Coding/assignment detected — HIGH thinking + 120s timeout enabled.")
        elif is_heavy_turn:
            call_timeout_ms = 45_000
            max_main_budget = 90.0
        elif is_casual_image_turn:
            call_timeout_ms = 20_000
            max_main_budget = 55.0
        else:
            call_timeout_ms = 12_000
            max_main_budget = 38.0
        exhausted_pairs = set()
        overloaded_models = set()
        invalid_keys = set()
        network_retries = 0
        turn_start = time.time()

        def _should_abort():
            if callable(abort_check):
                try:
                    return bool(abort_check())
                except Exception:
                    return False
            return False

        is_reply_call = str(category or "").strip().lower() in ("", "text_reply", "cached_image_followup")
        rotation_cap_s = float(getattr(Config, "REPLY_ROTATION_MAX_S", 300.0) or 0.0)
        sweep_pause_s = float(getattr(Config, "REPLY_SWEEP_PAUSE_S", 3.0) or 3.0)
        sweep_no = 1
        sweep_state = {"capacity": False}
        self._quiet_rotation = False

        def _start_new_sweep():
            """Continuous rotation for replies: every key x model pair failed this sweep, so pause briefly
            (lets per-minute limits roll over without hammering) and loop through all pairs again."""
            nonlocal sweep_no
            if not is_reply_call:
                return False
            if not sweep_state["capacity"]:
                return False
            if len(invalid_keys) >= max(1, len(Config.ALL_KEYS)):
                return False
            elapsed = time.time() - turn_start
            if rotation_cap_s > 0 and elapsed + sweep_pause_s >= rotation_cap_s:
                print(
                    f"   ⏱️ [Continuous Rotation] {sweep_no} full sweeps over {int(elapsed)}s and every flagship "
                    f"key/model still refused — giving up on this reply (UDO_REPLY_ROTATION_MAX_S={int(rotation_cap_s)})."
                )
                return False
            slept = 0.0
            while slept < sweep_pause_s:
                if _should_abort():
                    return False
                step = min(0.5, sweep_pause_s - slept)
                time.sleep(step)
                slept += step
            if _should_abort():
                return False
            exhausted_pairs.clear()
            overloaded_models.clear()
            sweep_state["capacity"] = False
            sweep_no += 1
            self._quiet_rotation = True
            _only_one_slot = (max(1, len(Config.ALL_KEYS)) <= 1 and len(self.available_models) <= 1)
            found_again, _ = self._select_next_available_slot(
                excluded_pairs=exhausted_pairs,
                invalid_keys=invalid_keys,
                include_current=_only_one_slot,
                excluded_models=overloaded_models,
                advance_key_first=(not _only_one_slot),
            )
            if not found_again:
                found_again, _ = self._select_next_available_slot(
                    excluded_pairs=exhausted_pairs,
                    invalid_keys=invalid_keys,
                    include_current=True,
                    excluded_models=overloaded_models,
                )
            if not found_again:
                return False
            if sweep_no == 2 or sweep_no % 10 == 0:
                print(f"   🔁 [Continuous Rotation] All flagship keys/models busy — starting sweep #{sweep_no} (no cooldown).")
            return True

        def _try_gemma_overflow():
            self._quiet_rotation = False
            if _should_abort():
                print("   ✋ [Abort Guard] Owner already replied manually — skipping Gemma/Lifeboat overflow.")
                return "[IGNORE]"
            if audio_path or document_path or active_youtube_url:
                return None
            is_reply_call = str(category or "").strip().lower() in ("", "text_reply", "cached_image_followup")
            if is_reply_call and not getattr(Config, "REPLY_GEMMA_FALLBACK", False):
                print("   🚫 [Gemma Blocked] Gemma 4 is not allowed to write replies — skipping safety net.")
                gemma_res = None
            else:
                gemma_res = self._generate_gemma_fallback(
                    active_prompt,
                    image_data=image_data,
                    temperature=temperature,
                    long_output=is_heavy_turn,
                    deep_work=bool(deep_work),
                    category=category,
                )
            if gemma_res:
                return gemma_res
            if _should_abort():
                print("   ✋ [Abort Guard] Owner already replied manually — skipping Flash-Lite overflow.")
                return "[IGNORE]"
            if not allow_lifeboat:
                print(
                    "   🤫 [Reply Quality Floor] Flagship Gemini + Gemma 4 unavailable — "
                    "staying silent instead of sending a weak Flash-Lite reply."
                )
                return None
            return self._generate_emergency_lifeboat(
                active_prompt,
                image_data=image_data,
                long_output=is_heavy_turn,
                deep_work=bool(deep_work),
                category=category,
            )

        # Immediately skip past any currently daily-429'd or 503-overloaded slot before sending HTTP request
        found_slot, _ = self._select_next_available_slot(
            excluded_pairs=exhausted_pairs,
            invalid_keys=invalid_keys,
            include_current=True,
            excluded_models=overloaded_models,
        )
        if not found_slot:
            print("   ⚡ All flagship Gemini models are currently on cooldown/overloaded. Handing off to Gemma 4 safety net...")
            return _try_gemma_overflow()

        attempt_idx = -1
        while True:
            attempt_idx += 1
            if not is_reply_call and attempt_idx >= max_attempts:
                break
            try:
                if _should_abort():
                    print("   ✋ [Abort Guard] Owner already replied manually — cancelling further Gemini attempts.")
                    return "[IGNORE]"
                if (not is_reply_call) and attempt_idx > 0 and (time.time() - turn_start) >= max_main_budget:
                    print(
                        f"   ⏱️ [Fast Failover] Main Gemini retries reached {int(time.time() - turn_start)}s budget — "
                        f"handing off to Gemma 4 safety net!"
                    )
                    return _try_gemma_overflow()

                with self._key_lock:
                    client = self.client
                    model_name = self.model_name
                    key_idx = self.backup_key_index
                    model_idx = self.current_model_idx
                    active_key = Config.ALL_KEYS[key_idx] if (Config.ALL_KEYS and 0 <= key_idx < len(Config.ALL_KEYS)) else self._active_key_value
                if key_idx in invalid_keys or (key_idx, model_idx) in exhausted_pairs or model_idx in overloaded_models:
                    if _start_new_sweep():
                        continue
                    print("   ⚡ All flagship Gemini models are currently exhausted/overloaded. Handing off to Gemma 4 safety net...")
                    return _try_gemma_overflow()
                pair_cd = max(0.0, float(self._pair_cooldown_until.get((key_idx, model_idx), 0.0)) - time.time())
                if pair_cd >= 300.0:
                    print("   ❌ All remaining flagship Gemini models are on daily cooldown. Checking Gemma 4 safety net...")
                    return _try_gemma_overflow()

                # Pull pre-cached client for this turn's timeout (12s chat / 45s heavy / 120s deep work) in ~0.01ms
                call_client = self._make_genai_client(active_key, timeout_ms=call_timeout_ms) if active_key else client
                if not call_client:
                    call_client = client
                if not call_client:
                    return None

                contents = [active_prompt]

                if active_youtube_url:
                    try:
                        if types is not None and hasattr(types, "Part") and hasattr(types, "FileData"):
                            yt_part = types.Part(file_data=types.FileData(file_uri=active_youtube_url))
                            contents.append(yt_part)
                        print(f"   🎬 [YouTube Vision] Streaming YouTube video directly to {model_name}: {active_youtube_url}")
                    except Exception as yt_build_err:
                        print(f"   ⚠️ Could not construct YouTube FileData part: {yt_build_err}")

                if clean_images:
                    contents.extend(clean_images)

                if document_path:
                    if uploaded_doc is None:
                        uploaded_doc = self.upload_file(document_path, client=call_client)

                    if uploaded_doc:
                        contents.append(uploaded_doc)

                if audio_path:
                    if inline_audio_part is not None or inline_audio_bytes is not None:
                        if inline_audio_part is not None:
                            contents.append(inline_audio_part)
                        print(f"   🎧 Inline audio attached ({audio_mime}, {audio_bytes_len / 1024:.1f} KB) for {model_name}...")
                    else:
                        if uploaded_audio is None:
                            uploaded_audio = self.upload_file(audio_path, client=call_client)
                        if uploaded_audio:
                            contents.append(uploaded_audio)
                            print(f"   🎧 Uploaded audio attached for {model_name}...")
                        else:
                            print("   ⚠️ Could not attach audio file; aborting audio generation safely.")
                            return None

                input_payload = self._build_interaction_input(
                    active_prompt,
                    encoded_images=encoded_images,
                    uploaded_doc=uploaded_doc,
                    audio_bytes=inline_audio_bytes,
                    audio_mime=audio_mime,
                    uploaded_audio=uploaded_audio,
                    youtube_url=active_youtube_url,
                )
                ix_cfg = self._build_interaction_generation_config(
                    model_name,
                    temperature=temperature,
                    deep_thinking=deep_thinking,
                    deep_work=bool(deep_work),
                )
                model_config = self._build_generate_config(
                    model_name,
                    use_search=use_search,
                    temperature=temperature,
                    deep_thinking=deep_thinking,
                    deep_work=bool(deep_work),
                )

                t_call = time.perf_counter()
                response, text = self._call_model_via_interactions(
                    call_client,
                    model_name,
                    input_payload,
                    generation_config=ix_cfg,
                    use_search=use_search,
                    fallback_contents=contents,
                    fallback_gc_config=model_config,
                    store=False,
                    timeout_s=call_timeout_ms / 1000.0,
                )
                self._record_token_usage(
                    response,
                    model_name=model_name,
                    key_num=key_idx + 1,
                    latency_ms=int((time.perf_counter() - t_call) * 1000),
                    category=category,
                    has_image=bool(clean_images),
                    has_audio=bool(audio_path),
                    has_video=bool(active_youtube_url),
                    content_summary=self._extract_media_summary_from_text(
                        text,
                        is_audio=bool(audio_path),
                        is_image=bool(clean_images),
                        is_video=bool(active_youtube_url),
                    ),
                )
                self.last_error = ""
                with self._key_lock:
                    self._pair_429_streak.pop((key_idx, model_idx), None)
                self._quiet_rotation = False
                if sweep_no > 1:
                    print(f"   ✅ [Continuous Rotation] Reply landed on sweep #{sweep_no} via {model_name} (Key #{key_idx + 1}).")
                return text.strip() if text else None

            except Exception as e:
                rot_t0 = time.perf_counter()
                e_str = str(e).lower()
                self.last_error = str(e)[:220]

                # Graceful fallback if inline audio fails on a specific model/codec -> try File API once, else step down model
                if audio_path and any(tok in e_str for tok in ("400", "invalid_argument", "audio", "mime", "unsupported")):
                    if inline_audio_part is not None or inline_audio_bytes is not None:
                        print(f"   ⚠️ Inline audio rejected by {model_name} ({str(e)[:120]}). Falling back to File API upload...")
                        inline_audio_part = None
                        inline_audio_bytes = None
                        audio_needs_file_api = True
                        uploaded_audio = None
                        continue
                    print(f"   ⚠️ Audio model mismatch on {model_name} ({str(e)[:120]}). Stepping to next model...")
                    exhausted_pairs.add((key_idx, model_idx))
                    rotated_key = self.handle_quota_or_capacity_error(
                        e_str, excluded_pairs=exhausted_pairs, invalid_keys=invalid_keys, excluded_models=overloaded_models
                    )
                    if rotated_key:
                        uploaded_doc = None
                        uploaded_audio = None
                    continue

                # Graceful fallback if a YouTube video is private/unlisted/inaccessible or model rejects file_uri
                if active_youtube_url and any(
                    tok in e_str
                    for tok in ("400", "invalid_argument", "file_uri", "youtube", "video", "private", "inaccessible", "cannot access", "unsupported")
                ):
                    print(f"   ⚠️ YouTube video stream fallback ({str(e)[:140]}). Retrying with verified metadata/honest reply...")
                    active_youtube_url = None
                    active_prompt = (
                        active_prompt
                        + "\n[SYSTEM_NOTE: The direct YouTube video stream could not be opened. "
                        "Use ONLY any verified Title/Channel/Video Memory already provided above. "
                        "If you do not know the full content, say honestly you couldn't watch the video — NEVER bluff or invent details.]"
                    )
                    continue

                # Invalid / revoked / unsupported key: instant (<1ms) rotation to next key
                if ("api_key_invalid" in e_str or "api key not valid" in e_str or
                        "access_token_type_unsupported" in e_str or "api_key_service_blocked" in e_str or
                        "401" in e_str or "unauthenticated" in e_str):
                    invalid_keys.add(key_idx)
                    uploaded_doc = None
                    uploaded_audio = None
                    if len(invalid_keys) >= max(1, len(Config.ALL_KEYS)):
                        return None
                    found_next, _ = self._select_next_available_slot(
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        include_current=False,
                        excluded_models=overloaded_models,
                    )
                    rot_ms = (time.perf_counter() - rot_t0) * 1000.0
                    print(f"   ⚡ Invalid API Key Notice ({str(e)[:100]}) — rotated in {rot_ms:.2f}ms")
                    if not found_next:
                        return _try_gemma_overflow()
                    continue

                # Quota, rate limit, capacity spike, timeout stall, or model unavailable -> INSTANT (<1ms, 0ms sleep) rotation!
                is_quota_429 = any(tok in e_str for tok in ("429", "resource_exhausted", "quota", "rate limit", "exhausted", "403", "permission_denied"))
                is_timeout_err = (not is_quota_429) and any(
                    tok in e_str for tok in ("timed out", "timeout", "readtimeout", "deadline_exceeded")
                )
                is_true_503 = (not is_quota_429) and (not is_timeout_err) and any(
                    tok in e_str for tok in ("503", "504", "unavailable", "overloaded")
                )
                if is_quota_429 or is_timeout_err or is_true_503:
                    sweep_state["capacity"] = True
                    exhausted_pairs.add((key_idx, model_idx))
                    # Never ban a model globally on a client-side timeout; for reply calls keep every
                    # (key, model) pair available so advance_both sweeps all keys & models cleanly.
                    if is_true_503 and not is_reply_call:
                        overloaded_models.add(model_idx)
                    rotated_key = self.handle_quota_or_capacity_error(
                        e_str,
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        excluded_models=overloaded_models,
                    )
                    rot_ms = (time.perf_counter() - rot_t0) * 1000.0
                    if sweep_no == 1:
                        err_detail = self._format_api_error(e, 420 if is_quota_429 else 220)
                        print(f"   ⚡ Error ({err_detail}) — rotated in {rot_ms:.2f}ms")
                    if is_true_503 and len(overloaded_models) >= len(self.available_models) and not is_reply_call:
                        print("   ⚡ All main Gemini models returned global 503/504 right now — handing off immediately to Gemma 4 safety net!")
                        return _try_gemma_overflow()
                    if rotated_key or "403" in e_str or "permission_denied" in e_str:
                        uploaded_doc = None
                        uploaded_audio = None
                    continue

                if ("404" in e_str or "not found" in e_str or "not supported" in e_str or
                        "deprecated" in e_str or "no longer available" in e_str):
                    exhausted_pairs.add((key_idx, model_idx))
                    rotated_key = self.handle_quota_or_capacity_error(
                        e_str,
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        excluded_models=overloaded_models,
                    )
                    rot_ms = (time.perf_counter() - rot_t0) * 1000.0
                    print(f"   ⚡ Model Unavailable ({str(e)[:100]}) — rotated in {rot_ms:.2f}ms")
                    if rotated_key:
                        uploaded_doc = None
                        uploaded_audio = None
                    continue

                if ("disconnected" in e_str or "timeout" in e_str or "500" in e_str or
                        "502" in e_str or "bad gateway" in e_str or "interaction failed" in e_str or
                        "connection" in e_str or "broken pipe" in e_str or
                        "remoteprotocolerror" in e_str or "internal error" in e_str or
                        "ssl" in e_str or "eof" in e_str or "protocol" in e_str or
                        "getaddrinfo" in e_str or "socket" in e_str or "errno" in e_str or "gaierror" in e_str):
                    network_retries += 1
                    sweep_state["capacity"] = True
                    exhausted_pairs.add((key_idx, model_idx))
                    rotated_key = self.handle_quota_or_capacity_error(
                        e_str,
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        excluded_models=overloaded_models,
                    )
                    rot_ms = (time.perf_counter() - rot_t0) * 1000.0
                    if sweep_no == 1:
                        print(f"   ⚡ Transient 500/Network Error ({str(e)[:100]}) — rotated in {rot_ms:.2f}ms")
                    if rotated_key:
                        uploaded_doc = None
                        uploaded_audio = None
                    if network_retries > 3 and not is_reply_call:
                        return _try_gemma_overflow()
                    continue

                print(f"   ❌ Generation Error: {e}")
                return None
        return _try_gemma_overflow()

    @staticmethod
    def _parse_audio_audit(raw_text: str) -> dict:
        """
        Parses structured Pass-1 audio listening output into:
        {transcript, gist, clarity (CLEAR|PARTIAL|UNCLEAR), uncertain_parts, minor_uncertain,
         missing_context (bool), context_gap, tone}.
        """
        result = {
            "transcript": "",
            "gist": "",
            "clarity": "CLEAR",
            "uncertain_parts": "",
            "minor_uncertain": "",
            "missing_context": False,
            "context_gap": "",
            "tone": "casual",
        }
        if not raw_text:
            result["clarity"] = "UNCLEAR"
            return result

        fields = {
            "TRANSCRIPT": [],
            "GIST": [],
            "CLARITY": [],
            "UNCERTAIN_PARTS": [],
            "MISSING_CONTEXT": [],
            "CONTEXT_GAP": [],
            "TONE": [],
        }
        current_key = None
        for raw_line in str(raw_text).splitlines():
            clean_line = raw_line.strip()
            if not clean_line:
                continue
            m = re.match(
                r"^\*{0,2}(TRANSCRIPT|GIST|CLARITY|UNCERTAIN_PARTS|MISSING_CONTEXT|CONTEXT_GAP|TONE)\*{0,2}\s*:\s*(.*)$",
                clean_line,
                re.IGNORECASE,
            )
            if m:
                current_key = m.group(1).upper()
                val = m.group(2).strip().strip("*").strip()
                if val:
                    fields[current_key].append(val)
            elif current_key in ("TRANSCRIPT", "GIST"):
                fields[current_key].append(clean_line)

        def _strip_outer_quotes(val: str) -> str:
            v = str(val or "").strip()
            if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
                v = v[1:-1].strip()
            return v

        raw_transcript = _strip_outer_quotes(" ".join(fields["TRANSCRIPT"]))
        # Fallback if model didn't follow field headers at all
        if not raw_transcript and not any(fields[k] for k in ("CLARITY", "GIST", "MISSING_CONTEXT")):
            raw_transcript = _strip_outer_quotes(raw_text)

        # Strip ugly (?) / [?] clutter so transcripts saved to memory & UI stay clean and readable
        transcript = re.sub(r"\s*\(\?\)|\s*\[\?\]", "", raw_transcript)
        transcript = re.sub(r"\s{2,}", " ", transcript).strip()

        def _clean_none(val: str) -> str:
            v = _strip_outer_quotes(val)
            if v.lower() in ("", "none", "n/a", "na", "nil", "null", "-", "nothing", "no"):
                return ""
            return v

        gist = _clean_none(" ".join(fields["GIST"]))
        uncertain_parts = _clean_none(" ".join(fields["UNCERTAIN_PARTS"]))
        context_gap = _clean_none(" ".join(fields["CONTEXT_GAP"]))
        missing_raw = " ".join(fields["MISSING_CONTEXT"]).strip().upper()
        missing_context = missing_raw.startswith("YES") or bool(context_gap)
        tone = _clean_none(" ".join(fields["TONE"])) or "casual"

        clarity_raw = (" ".join(fields["CLARITY"]).strip().upper() or "CLEAR")
        if "UNCLEAR" in clarity_raw or "UNINTELLIGIBLE" in clarity_raw or "SILENT" in clarity_raw:
            clarity = "UNCLEAR"
        elif "PARTIAL" in clarity_raw or "AMBIGUOUS" in clarity_raw or "UNSURE" in clarity_raw:
            clarity = "PARTIAL"
        else:
            clarity = "CLEAR"

        t_low = transcript.lower().strip()
        unintelligible_markers = (
            "[unintelligible]", "[inaudible]", "[silence]", "[no speech]", "[static]",
            "unintelligible", "inaudible", "no speech", "silence",
        )
        unint_hits = re.findall(r"\[(?:unintelligible|inaudible|silence|no\s*speech|static|muffled)\]", t_low)
        without_markers = re.sub(r"\[[^\]]+\]", " ", transcript)
        clear_words = re.findall(r"[a-zA-Z0-9']+", without_markers)

        if not transcript or t_low in unintelligible_markers or t_low == "none" or (len(clear_words) <= 1 and len(unint_hits) >= 1):
            clarity = "UNCLEAR"
            transcript = ""
        elif clarity == "PARTIAL":
            # Real-human comprehension safeguard: if we clearly heard >= 8 real words and < 20% unintelligible,
            # the speaker's main point IS understood — never hijack the reply into a robotic "did you say X or Y?" quiz!
            total_units = max(1, len(clear_words) + len(unint_hits))
            if len(clear_words) >= 8 and len(unint_hits) <= 1 and (len(unint_hits) / total_units) < 0.20:
                clarity = "CLEAR"

        result["transcript"] = transcript
        result["gist"] = gist
        result["clarity"] = clarity
        result["minor_uncertain"] = uncertain_parts
        # Only surface uncertain_parts as an actionable blocker when audio was genuinely PARTIAL/UNCLEAR
        result["uncertain_parts"] = "" if clarity == "CLEAR" else uncertain_parts
        result["missing_context"] = missing_context
        result["context_gap"] = context_gap
        result["tone"] = tone
        return result

    # =========================================================================
    # DEDICATED VOICE TRANSCRIPTION LANE (Gemini Transcribe 1 -> 3.5 Transcribe)
    # =========================================================================
    def _switch_transcribe_slot_locked(self, target_key_idx: int, target_model_idx: int) -> bool:
        """Switches the dedicated Voice Transcribe client/model while holding _transcribe_lock."""
        rotated_key = False
        if Config.ALL_KEYS:
            target_key_idx = int(target_key_idx) % len(Config.ALL_KEYS)
            if target_key_idx != self.transcribe_key_index or self.transcribe_client is None:
                self.transcribe_key_index = target_key_idx
                new_key = Config.ALL_KEYS[self.transcribe_key_index]
                if genai is not None:
                    try:
                        self.transcribe_client = self._make_v1beta_client(new_key)
                        self._transcribe_active_key_value = new_key
                        rotated_key = True
                    except Exception as e:
                        print(f"   ⚠️ [Voice Transcribe] Key rotation failed: {e}")
        target_model_idx = int(target_model_idx) % len(self.transcribe_models)
        self.transcribe_model_idx = target_model_idx
        self.transcribe_model_name = self.transcribe_models[self.transcribe_model_idx]
        return rotated_key

    def _transcribe_slot_cooldown_remaining(self, key_idx: int, model_idx: int, now: float = None) -> float:
        t = time.time() if now is None else now
        pair_cd = max(0.0, float(self._transcribe_pair_cooldown_until.get((key_idx, model_idx), 0.0)) - t)
        model_cd = max(0.0, float(self._transcribe_model_overload_until.get(model_idx, 0.0)) - t)
        return max(pair_cd, model_cd)

    def _mark_transcribe_quota_or_overload(self, key_idx: int, model_idx: int, err_msg: str = ""):
        now = time.time()
        low = str(err_msg or "").lower()
        retry_sec = 0
        m_retry = re.search(r"retrydelay['\"]?\s*[:=]\s*['\"]?(\d+)s", low)
        if m_retry:
            try:
                retry_sec = int(m_retry.group(1))
            except Exception:
                retry_sec = 0
        with self._transcribe_lock:
            if "429" in low or "resource_exhausted" in low or "quota" in low or "rate limit" in low:
                if "perday" in low or "per_day" in low or "daily" in low or retry_sec > 300:
                    cd = min(max(retry_sec or 1800, 1800), 21600)
                else:
                    cd = max(retry_sec or 45, 30)
                self._transcribe_pair_cooldown_until[(key_idx, model_idx)] = now + cd
            elif "503" in low or "unavailable" in low or "overloaded" in low:
                self._transcribe_model_overload_until[model_idx] = now + 20.0
                self._transcribe_pair_cooldown_until[(key_idx, model_idx)] = now + 20.0
            elif "403" in low or "permission_denied" in low or "404" in low or "not found" in low or "deprecated" in low:
                self._transcribe_pair_cooldown_until[(key_idx, model_idx)] = now + 3600.0

    def _select_next_transcribe_slot(self, excluded_pairs=None, invalid_keys=None, include_current=False):
        """Selects the next healthy (key_idx, transcribe_model_idx) in forward Key-First, Model-Sweep order."""
        excl = excluded_pairs or set()
        bad_keys = invalid_keys or set()
        now = time.time()
        with self._transcribe_lock:
            n_keys = max(1, len(Config.ALL_KEYS))
            n_models = len(self.transcribe_models)
            cur_k = self.transcribe_key_index % n_keys
            cur_m = self.transcribe_model_idx % n_models

            # Prefer primary gemini-transcribe-1 (idx 0) on the CURRENT key when healthy again
            if (
                include_current
                and cur_m > 0
                and cur_k not in bad_keys
                and (cur_k, 0) not in excl
                and self._transcribe_slot_cooldown_remaining(cur_k, 0, now=now) <= 0.0
            ):
                return True, self._switch_transcribe_slot_locked(cur_k, 0)

            ordered = []
            for k_off in range(n_keys):
                k = (cur_k + k_off) % n_keys
                if k_off == 0:
                    m_order = [cur_m] + list(range(cur_m + 1, n_models)) + list(range(0, cur_m))
                    for m in m_order:
                        if m == cur_m and not include_current:
                            continue
                        ordered.append((k, m))
                else:
                    for m in range(n_models):
                        ordered.append((k, m))

            for k, m in ordered:
                if k in bad_keys or (k, m) in excl:
                    continue
                if self._transcribe_slot_cooldown_remaining(k, m, now=now) <= 0.0:
                    if k == cur_k and m == cur_m:
                        return True, False
                    return True, self._switch_transcribe_slot_locked(k, m)

            best_cand = None
            best_rem = float("inf")
            for k, m in ordered:
                if k in bad_keys or (k, m) in excl:
                    continue
                pair_rem = max(0.0, float(self._transcribe_pair_cooldown_until.get((k, m), 0.0)) - now)
                if pair_rem >= 300.0:
                    continue
                rem = self._transcribe_slot_cooldown_remaining(k, m, now=now)
                if rem < best_rem:
                    best_rem = rem
                    best_cand = (k, m)
            if best_cand is not None:
                k, m = best_cand
                if k == cur_k and m == cur_m:
                    return True, False
                return True, self._switch_transcribe_slot_locked(k, m)
            return False, False

    @staticmethod
    def _build_transcribe_vocabulary(recent_history: str = "", chat_name: str = "", sender: str = "") -> list:
        """
        Builds a focused <=98-term custom_vocabulary list for Gemini Transcribe 1
        (Nigerian Pidgin/Igbo slang, UNN/Enugu locations, Daniel's contacts & active chat terms).
        Google recommends <=100 terms for peak accuracy (adds 0 extra input tokens).
        """
        base_terms = [
            # Nigerian Pidgin & everyday slang
            "una", "wey", "dey", "abeg", "abegi", "omo", "sha", "abi", "shey",
            "no be", "how far", "aw far", "e dey", "make e", "make dem", "wahala",
            "sabi", "wetin", "padi", "oga", "kain", "baba", "gbam", "chop", "zuzu",
            "aza", "japa", "na wa", "e don tey", "i don loss", "i don try",
            "no wahala", "na so", "comot", "waka", "gist", "ginger", "chineke",
            "abeg oh", "omo see", "dey play",
            # UNN / Nsukka / Enugu / Daniel's world
            "UNN", "Nsukka", "Orba", "Hilltop", "Odim", "Behind Flat", "Eha-Alumona",
            "Enugu", "Mechatronics", "Udo", "Udochukwu", "Daniel", "Dani Yung",
            "Bebe", "Chizaram", "Dimichuks", "Young Dave", "Philip", "Nexus",
            "lodge", "OPay", "PalmPay", "Moniepoint", "Kuda", "NELFUND", "MTN", "Airtel",
            # Gaming / Tech / Content creation
            "eFootball", "Konami", "Coinami", "Van der Sar", "Mbappe", "Dembele",
            "niche", "thumbnail", "visual", "WhatsApp", "YouTube", "PDF", "Gemini",
        ]
        seen = set()
        vocab = []
        for term in base_terms:
            clean = str(term or "").strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                vocab.append(clean)

        # Dynamically include active chat/sender names and prominent capitalized proper nouns from recent history
        dynamic_sources = [str(sender or ""), str(chat_name or "")]
        for raw_src in dynamic_sources:
            cleaned_src = re.sub(r"[^\w\s'-]", " ", raw_src).strip()
            if 2 <= len(cleaned_src) <= 32 and cleaned_src.lower() not in seen:
                seen.add(cleaned_src.lower())
                vocab.append(cleaned_src)

        if recent_history:
            for tok in re.findall(r"\b[A-Z][a-zA-Z0-9'-]{2,22}\b", str(recent_history)[-900:]):
                if len(vocab) >= 98:
                    break
                if tok.lower() in seen or tok.lower() in (
                    "you", "system", "voice", "note", "transcript", "image", "attached",
                    "replying", "monday", "tuesday", "wednesday", "thursday", "friday",
                    "saturday", "sunday", "today", "tomorrow", "good", "morning", "evening",
                ):
                    continue
                seen.add(tok.lower())
                vocab.append(tok)

        return vocab[:98]

    @staticmethod
    def _transcribe_rest_v1beta(
        api_key: str,
        model_name: str,
        audio_bytes: bytes,
        audio_mime: str,
        vocab: list = None,
        use_config: bool = True,
        word_timestamps: bool = True,
    ):
        """
        Direct Gemini v1beta REST client/fallback for gemini-transcribe-1 / gemini-3.5-transcribe.
        Requests force-aligned word timestamps (`wordTimestamp: true`, 0 extra tokens) so local
        PCM acoustic prosody can pinpoint exact pauses, whispers, shouts, and pace shifts.
        Returns (ok: bool, text_or_err: str, status_code: int, usage_meta: dict | None, words: list).
        """
        import base64
        import requests
        import audio_prosody

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"

        def _post_once(with_cfg: bool, vocab_list, with_word_ts: bool):
            payload = {
                "contents": [
                    {
                        "parts": [
                            {
                                "inlineData": {
                                    "mimeType": audio_mime,
                                    "data": base64.b64encode(audio_bytes).decode("ascii"),
                                }
                            }
                        ]
                    }
                ]
            }
            if with_cfg:
                atc = {"languageCodes": []}
                if vocab_list:
                    atc["customVocabulary"] = list(vocab_list)
                if with_word_ts:
                    atc["wordTimestamp"] = True
                payload["generationConfig"] = {"audioTranscriptionConfig": atc}

            return requests.post(
                url,
                headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                json=payload,
                timeout=45,
            )

        # gemini-3.5-transcribe forbids combining customVocabulary + wordTimestamp; gemini-transcribe-1 supports both
        is_v35 = "3.5-transcribe" in str(model_name or "").lower()
        first_vocab = None if (is_v35 and word_timestamps) else vocab
        resp = _post_once(use_config, first_vocab, word_timestamps)
        if resp.status_code == 400 and use_config and word_timestamps and first_vocab:
            # If the endpoint rejects combining customVocabulary + wordTimestamp, keep wordTimestamp cleanly
            resp = _post_once(use_config, None, True)
        if resp.status_code == 400 and use_config and word_timestamps:
            # Zero-regression fallback without wordTimestamp
            resp = _post_once(use_config, vocab, False)
        if resp.status_code != 200:
            return False, f"{resp.status_code} {resp.text[:260]}", resp.status_code, None, []

        data = resp.json() or {}
        asr_pieces = []
        text_pieces = []
        for cand in data.get("candidates") or []:
            content = cand.get("content") or {}
            for part in content.get("parts") or []:
                asr_obj = part.get("audioTranscription") or part.get("audio_transcription") or {}
                if isinstance(asr_obj, dict) and asr_obj.get("text"):
                    asr_pieces.append(str(asr_obj.get("text")))
                t = part.get("text")
                if t:
                    text_pieces.append(str(t))
        words = audio_prosody.extract_word_timestamps(data)
        joined = " ".join(asr_pieces).strip() or " ".join(text_pieces).strip()
        if not joined and words:
            joined = " ".join(str(w.get("word") or "").strip() for w in words if w.get("word")).strip()
        return True, joined, 200, data.get("usageMetadata"), words

    def analyze_audio_cues_multimodal(
        self,
        audio_path: str,
        raw_bytes: bytes = None,
        audio_mime: str = "",
        usage_ctx: dict = None,
    ) -> dict:
        """
        Layer-2 Native Multimodal Vocal Emotion & Non-Speech Cue Listener.
        Runs on free Flash-Lite (`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite`, 0 flagship burn)
        in parallel alongside `gemini-transcribe-1`.
        Does NOT re-transcribe words — ONLY extracts vocal emotion/sarcasm and timestamped non-speech
        sound events (laughing, chuckling, sighing, sucking teeth, crying, gasps, background music/crowd)
        as compact JSON for prosody fusion.
        """
        if usage_ctx and isinstance(usage_ctx, dict):
            try:
                self.set_usage_context(
                    chat_name=usage_ctx.get("chat_name", ""),
                    sender=usage_ctx.get("sender", ""),
                    is_group=bool(usage_ctx.get("is_group", False)),
                    media_info=usage_ctx.get("media_info", ""),
                    is_owner_media=bool(usage_ctx.get("is_owner_media", False)),
                )
            except Exception:
                pass

        if raw_bytes is None:
            if not audio_path or not os.path.exists(audio_path):
                return {}
            try:
                with open(audio_path, "rb") as f:
                    raw_bytes = f.read()
            except Exception:
                return {}
        if not raw_bytes or len(raw_bytes) > 8 * 1024 * 1024:
            return {}

        mime = audio_mime or self._guess_audio_mime(audio_path)
        audio_part = None
        if types is not None and hasattr(types, "Part") and hasattr(types.Part, "from_bytes"):
            try:
                audio_part = types.Part.from_bytes(data=raw_bytes, mime_type=mime)
            except Exception:
                audio_part = None

        cue_prompt = (
            "Listen carefully to this WhatsApp voice note ONLY for vocal delivery, emotion, and non-speech sounds.\n"
            "Do NOT transcribe the spoken words.\n"
            "Return STRICT compact JSON ONLY (no markdown, no explanation) with this exact schema:\n"
            '{"overall_tone": "<1-2 words: casual, joking, sarcastic, excited, frustrated, angry, sad, tired, serious, secretive, hesitant, surprised>", '
            '"delivery_summary": "<short 4-12 word plain note ONLY if vocal mood/delivery is notable, else empty string>", '
            '"sound_events": ["<only clearly heard non-speech sounds/modes: laughing, chuckles, sighs, sucking teeth, crying, gasps, whispering, shouting, background music, noisy crowd>"], '
            '"events": [{"at_sec": 3.5, "cue": "<short cue like laughing, chuckles, sighs, sucking teeth, crying, gasps, whispering, shouting, sarcastic>"}]}\n'
            "STRICT ANTI-HALLUCINATION RULES:\n"
            "- ONLY include cues/events you genuinely HEAR in the audio. If it is plain normal talking with no special emotion or sound effects, return {\"overall_tone\":\"casual\",\"delivery_summary\":\"\",\"sound_events\":[],\"events\":[]}.\n"
            "- Keep `events` to at most 6 distinct moments with accurate `at_sec` timestamps.\n"
            "- NEVER invent laughs, cries, whispers, or shouts on plain or silent audio."
        )

        try:
            raw_out = self._generate_emergency_lifeboat(
                cue_prompt,
                audio_part=audio_part,
                audio_bytes=raw_bytes,
                audio_mime=mime,
                temperature=0.0,
                category="audio_cues_emotion",
            )
            if not raw_out:
                return {}
            s = str(raw_out).strip()
            s = re.sub(r"^```(?:json)?\s*", "", s, flags=re.IGNORECASE)
            s = re.sub(r"\s*```$", "", s).strip()
            m_obj = re.search(r"\{[\s\S]*\}", s)
            if not m_obj:
                return {}
            parsed = json.loads(m_obj.group(0))
            return parsed if isinstance(parsed, dict) else {}
        except Exception as e:
            print(f"   ⚠️ [Audio Cues L2] Skipped: {str(e)[:100]}")
            return {}

    def transcribe_audio_dedicated(self, audio_path: str, recent_history: str = "", chat_name: str = "", sender: str = ""):
        """
        Expressive Two-Layer Voice Note Transcriber:
        - Layer 1 (ASR + Exact Acoustics): Dedicated `gemini-transcribe-1` -> `gemini-3.5-transcribe`
          with VERBATIM mode + `word_timestamp=True` (0 extra tokens) fused with local FFmpeg/Python
          PCM DSP (`audio_prosody.py`) to detect exact `[pause X.Xs]`, `[long pause X.Xs]`,
          `[whispering]`, `[soft voice]`, `[raising voice]`, `[shouting]`, `[fast/rushed]`,
          `[slow/drawn-out]`, and `[trailing off]`.
        - Layer 2 (Native Multimodal Emotion & Sound Cues): Concurrent free Flash-Lite listener
          (`gemini-3.5-flash-lite` -> `gemini-3.1-flash-lite`, 0 flagship burn) detecting vocal tone,
          sarcasm, `[laughing]`, `[chuckles]`, `[sighs]`, `[sucking teeth]`, `[crying]`, and background
          audio spliced directly into the exact timeline.
        Returns a structured audit dict on success, or None if all ASR slots are unavailable.
        """
        if not audio_path or not os.path.exists(audio_path) or os.path.getsize(audio_path) <= 0:
            return None
        if not Config.ALL_KEYS:
            return None

        import audio_prosody

        with self._transcribe_lock:
            if not self.transcribe_client and Config.ALL_KEYS and genai is not None:
                self._configure_transcribe_lane(reset_cooldowns=False)

        try:
            with open(audio_path, "rb") as f:
                raw_bytes = f.read()
            if not raw_bytes:
                return None
        except Exception as e:
            print(f"   ⚠️ [Voice Transcribe] Could not read audio file: {e}")
            return None

        audio_mime = self._guess_audio_mime(audio_path)
        vocab = self._build_transcribe_vocabulary(recent_history=recent_history, chat_name=chat_name, sender=sender)
        max_attempts = max(4, len(Config.ALL_KEYS) * len(self.transcribe_models) + 2)
        exhausted_pairs = set()
        invalid_keys = set()

        found_slot, _ = self._select_next_transcribe_slot(
            excluded_pairs=exhausted_pairs,
            invalid_keys=invalid_keys,
            include_current=True,
        )
        if not found_slot:
            return None

        # Launch Layer-2 native multimodal vocal-emotion & sound-cue listener concurrently
        # so total wall-clock latency stays ~1.2-1.5s while keeping 0 flagship quota burn!
        caller_usage_ctx = self._get_usage_context()
        cue_holder = {}
        cue_thread = None
        if len(raw_bytes) <= 8 * 1024 * 1024 and Config.ALL_KEYS:
            def _run_l2_cues():
                res = self.analyze_audio_cues_multimodal(
                    audio_path,
                    raw_bytes=raw_bytes,
                    audio_mime=audio_mime,
                    usage_ctx=caller_usage_ctx,
                )
                if isinstance(res, dict):
                    cue_holder["data"] = res

            cue_thread = threading.Thread(target=_run_l2_cues, daemon=True)
            cue_thread.start()

        t0 = time.time()
        for _ in range(max_attempts):
            with self._transcribe_lock:
                client = self.transcribe_client
                model_name = self.transcribe_model_name
                key_idx = self.transcribe_key_index
                model_idx = self.transcribe_model_idx
                api_key = Config.ALL_KEYS[key_idx] if (0 <= key_idx < len(Config.ALL_KEYS)) else ""
            if not api_key:
                return None
            if key_idx in invalid_keys or (key_idx, model_idx) in exhausted_pairs:
                return None

            pair_cd = max(0.0, float(self._transcribe_pair_cooldown_until.get((key_idx, model_idx), 0.0)) - time.time())
            if pair_cd >= 300.0:
                return None

            # Helper that extracts text cleanly from candidates.content.parts without triggering
            # google-genai's noisy "non-text parts ['audio_transcription']" warning on stderr.
            def _extract_asr_text(resp_obj, fallback_words=None) -> str:
                asr_pieces = []
                text_pieces = []
                cands = getattr(resp_obj, "candidates", None) or []
                for cand in cands:
                    cont = getattr(cand, "content", None)
                    for part in (getattr(cont, "parts", None) or [] if cont is not None else []):
                        if isinstance(part, dict):
                            asr_obj = part.get("audioTranscription") or part.get("audio_transcription") or {}
                            at = asr_obj.get("text") if isinstance(asr_obj, dict) else None
                            pt = part.get("text")
                        else:
                            asr_obj = getattr(part, "audio_transcription", None) or getattr(part, "audioTranscription", None)
                            at = getattr(asr_obj, "text", None) if asr_obj is not None else None
                            pt = getattr(part, "text", None)
                        if at:
                            asr_pieces.append(str(at))
                        if pt:
                            text_pieces.append(str(pt))
                if not cands:
                    for part in (getattr(resp_obj, "parts", None) or []):
                        asr_obj = getattr(part, "audio_transcription", None) or getattr(part, "audioTranscription", None)
                        at = getattr(asr_obj, "text", None) if asr_obj is not None else None
                        pt = getattr(part, "text", None)
                        if at:
                            asr_pieces.append(str(at))
                        if pt:
                            text_pieces.append(str(pt))
                out_t = (" ".join(asr_pieces).strip() or " ".join(text_pieces).strip())
                if not out_t and not cands:
                    out_t = (getattr(resp_obj, "text", None) or "").strip()
                if not out_t and fallback_words:
                    out_t = " ".join(str(w.get("word") or "").strip() for w in fallback_words if w.get("word")).strip()
                return out_t

            # Try inline bytes with word_timestamp=True first; gracefully degrade on 400 so ASR never regresses
            asr_usage_obj = None
            asr_words = []
            t_call = time.perf_counter()
            try:
                transcript_text = None
                sdk_has_atc = bool(
                    client is not None
                    and types is not None
                    and hasattr(types, "AudioTranscriptionConfig")
                    and hasattr(types, "Part")
                    and hasattr(types.Part, "from_bytes")
                )
                is_v35 = "3.5-transcribe" in str(model_name or "").lower()

                if sdk_has_atc:
                    try:
                        inline_part = types.Part.from_bytes(data=raw_bytes, mime_type=audio_mime)
                        atc_kwargs = {"language_codes": [], "word_timestamp": True}
                        if vocab and not is_v35:
                            atc_kwargs["custom_vocabulary"] = vocab
                        cfg = types.GenerateContentConfig(
                            audio_transcription_config=types.AudioTranscriptionConfig(**atc_kwargs)
                        )
                        response = client.models.generate_content(
                            model=model_name,
                            contents=[inline_part],
                            config=cfg,
                        )
                        asr_usage_obj = response
                        asr_words = audio_prosody.extract_word_timestamps(response)
                        transcript_text = _extract_asr_text(response, asr_words)
                    except (TypeError, AttributeError):
                        # Older/mismatched SDK field signature -> use direct v1beta REST endpoint with wordTimestamp
                        ok, rest_out, _, rest_usage, rest_words = self._transcribe_rest_v1beta(
                            api_key, model_name, raw_bytes, audio_mime, vocab=vocab, use_config=True, word_timestamps=True
                        )
                        if not ok:
                            raise RuntimeError(rest_out)
                        asr_usage_obj = rest_usage
                        transcript_text = rest_out
                        asr_words = rest_words
                else:
                    ok, rest_out, _, rest_usage, rest_words = self._transcribe_rest_v1beta(
                        api_key, model_name, raw_bytes, audio_mime, vocab=vocab, use_config=True, word_timestamps=True
                    )
                    if not ok:
                        raise RuntimeError(rest_out)
                    asr_usage_obj = rest_usage
                    transcript_text = rest_out
                    asr_words = rest_words

            except Exception as e:
                e_str = str(e).lower()

                # If combining custom_vocabulary + word_timestamp or inline bytes triggered a 400, recover smoothly
                if "400" in e_str or "invalid_argument" in e_str:
                    recovered_text = None
                    recovered_words = []
                    # Recovery step A: retry inline keeping word_timestamp=True without custom_vocabulary (handles Developer API mutual exclusion)
                    try:
                        if sdk_has_atc and vocab and not is_v35:
                            inline_part = types.Part.from_bytes(data=raw_bytes, mime_type=audio_mime)
                            cfg_wt = types.GenerateContentConfig(
                                audio_transcription_config=types.AudioTranscriptionConfig(
                                    language_codes=[],
                                    word_timestamp=True,
                                )
                            )
                            resp_wt = client.models.generate_content(
                                model=model_name,
                                contents=[inline_part],
                                config=cfg_wt,
                            )
                            asr_usage_obj = resp_wt
                            recovered_words = audio_prosody.extract_word_timestamps(resp_wt)
                            recovered_text = _extract_asr_text(resp_wt, recovered_words)
                    except Exception:
                        recovered_text = None

                    # Recovery step B: Files API upload or plain config fallback
                    if recovered_text is None:
                        try:
                            if client is not None:
                                up_file = client.files.upload(file=audio_path)
                                try:
                                    if types is not None and hasattr(types, "AudioTranscriptionConfig"):
                                        cfg_up = types.GenerateContentConfig(
                                            audio_transcription_config=types.AudioTranscriptionConfig(
                                                language_codes=[],
                                                word_timestamp=True,
                                            )
                                        )
                                        resp_up = client.models.generate_content(
                                            model=model_name, contents=[up_file], config=cfg_up
                                        )
                                    else:
                                        resp_up = client.models.generate_content(model=model_name, contents=[up_file])
                                    asr_usage_obj = resp_up
                                    recovered_words = audio_prosody.extract_word_timestamps(resp_up)
                                    recovered_text = _extract_asr_text(resp_up, recovered_words)
                                except Exception:
                                    resp_plain = client.models.generate_content(model=model_name, contents=[up_file])
                                    asr_usage_obj = resp_plain
                                    recovered_words = []
                                    recovered_text = _extract_asr_text(resp_plain)
                            else:
                                ok_p, rest_p, _, rest_p_usage, rest_p_words = self._transcribe_rest_v1beta(
                                    api_key, model_name, raw_bytes, audio_mime, vocab=None, use_config=False, word_timestamps=False
                                )
                                if ok_p:
                                    asr_usage_obj = rest_p_usage
                                    recovered_text = rest_p
                                    recovered_words = rest_p_words
                        except Exception as retry_err:
                            print(f"   ⚠️ [Voice Transcribe] {model_name} 400 recovery failed: {str(retry_err)[:120]}")
                            recovered_text = None

                    if recovered_text is not None:
                        transcript_text = recovered_text
                        asr_words = recovered_words
                    else:
                        exhausted_pairs.add((key_idx, model_idx))
                        found_next, _ = self._select_next_transcribe_slot(
                            excluded_pairs=exhausted_pairs,
                            invalid_keys=invalid_keys,
                            include_current=False,
                        )
                        if not found_next:
                            return None
                        continue
                elif (
                    "api_key_invalid" in e_str or "api key not valid" in e_str
                    or "access_token_type_unsupported" in e_str or "api_key_service_blocked" in e_str
                    or "401" in e_str or "unauthenticated" in e_str
                ):
                    invalid_keys.add(key_idx)
                    if len(invalid_keys) >= max(1, len(Config.ALL_KEYS)):
                        return None
                    found_next, _ = self._select_next_transcribe_slot(
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        include_current=False,
                    )
                    if not found_next:
                        return None
                    continue
                elif (
                    "429" in e_str or "resource_exhausted" in e_str or "quota" in e_str
                    or "rate limit" in e_str or "exhausted" in e_str
                    or "403" in e_str or "permission_denied" in e_str
                    or "503" in e_str or "unavailable" in e_str or "overloaded" in e_str
                    or "404" in e_str or "not found" in e_str or "deprecated" in e_str
                    or "no longer available" in e_str
                ):
                    exhausted_pairs.add((key_idx, model_idx))
                    self._mark_transcribe_quota_or_overload(key_idx, model_idx, e_str)
                    print(f"   ⚠️ [Voice Transcribe] {model_name} (Key #{key_idx + 1}) unavailable ({str(e)[:90]}). Rotating...")
                    found_next, rotated_key = self._select_next_transcribe_slot(
                        excluded_pairs=exhausted_pairs,
                        invalid_keys=invalid_keys,
                        include_current=False,
                    )
                    if not found_next:
                        return None
                    continue
                else:
                    print(f"   ⚠️ [Voice Transcribe] {model_name} error: {str(e)[:140]}")
                    return None

            # Successful ASR response! Wait briefly for concurrent Layer-2 vocal cues, then fuse with exact PCM prosody.
            call_ms = int((time.perf_counter() - t_call) * 1000)
            clean_txt = re.sub(r"\s+", " ", str(transcript_text or "")).strip()

            if cue_thread is not None:
                cue_thread.join(timeout=3.5)
            emo_cues = cue_holder.get("data") or {}

            prosody = {}
            try:
                prosody = audio_prosody.analyze_and_annotate_audio(
                    audio_path,
                    clean_txt,
                    words=asr_words,
                    emotion_cues=emo_cues,
                )
            except Exception as p_err:
                print(f"   ⚠️ [Audio Prosody] Skipped: {str(p_err)[:100]}")
                prosody = {}

            annotated_txt = (prosody.get("annotated_transcript") or clean_txt).strip()
            delivery_summary = str(prosody.get("delivery_summary") or "").strip()
            final_tone = str(prosody.get("tone") or "casual").strip() or "casual"
            acoustic_tags = list(prosody.get("acoustic_tags") or [])
            sound_events = list(prosody.get("sound_events") or [])
            pauses_count = int(prosody.get("pauses_count") or 0)
            max_pause_sec = float(prosody.get("max_pause_sec") or 0.0)
            used_word_ts = bool(prosody.get("used_word_timestamps"))

            elapsed = time.time() - t0
            is_owner_vn = str(sender or "").strip().lower() in ("me", "you (manual)")
            ctx_now = self._get_usage_context()
            vn_media_info = str(ctx_now.get("media_info") or "").strip() or f"VN · {len(raw_bytes) / 1024.0:.1f} KB"

            if annotated_txt:
                card_summary = annotated_txt
                if delivery_summary:
                    card_summary = f"{annotated_txt} | Delivery: {delivery_summary}"
            else:
                card_summary = "[no clear speech detected]"

            self._record_token_usage(
                asr_usage_obj,
                model_name=model_name,
                key_num=key_idx + 1,
                latency_ms=call_ms,
                category="owner_audio_analysis" if is_owner_vn else "audio_analysis",
                chat_name=chat_name,
                sender="You (Manual)" if is_owner_vn else sender,
                media_info=vn_media_info,
                has_audio=True,
                is_owner_media=is_owner_vn,
                content_summary=card_summary,
            )

            clear_words = re.findall(r"[a-zA-Z0-9']+", clean_txt)
            has_expressive_nonspeech = bool(not clear_words and annotated_txt and annotated_txt.startswith("["))
            if not clear_words and not has_expressive_nonspeech:
                print(f"   🎙️ [{model_name} | Key #{key_idx + 1}] ({elapsed:.1f}s) -> UNCLEAR (silent/no speech)")
                return {
                    "transcript": "",
                    "raw_transcript": "",
                    "delivery_summary": "",
                    "acoustic_tags": [],
                    "sound_events": [],
                    "pauses_count": 0,
                    "max_pause_sec": 0.0,
                    "used_word_timestamps": False,
                    "gist": "",
                    "clarity": "UNCLEAR",
                    "uncertain_parts": "",
                    "minor_uncertain": "",
                    "missing_context": False,
                    "context_gap": "",
                    "tone": "casual",
                    "engine": model_name,
                }

            print(
                f"   🎙️ [{model_name} | Key #{key_idx + 1}] ({elapsed:.1f}s, wt={len(asr_words)}, "
                f"l2={'yes' if emo_cues else 'no'}) transcript='{annotated_txt[:160]}'"
                + (f" | delivery='{delivery_summary[:90]}'" if delivery_summary else "")
            )
            return {
                "transcript": annotated_txt,
                "raw_transcript": clean_txt,
                "delivery_summary": delivery_summary,
                "acoustic_tags": acoustic_tags,
                "sound_events": sound_events,
                "pauses_count": pauses_count,
                "max_pause_sec": max_pause_sec,
                "used_word_timestamps": used_word_ts,
                "gist": "",
                "clarity": "CLEAR",
                "uncertain_parts": "",
                "minor_uncertain": "",
                "missing_context": False,
                "context_gap": "",
                "tone": final_tone,
                "engine": model_name,
            }

        return None

    def transcribe_and_audit_audio(self, audio_path: str, recent_history: str = "", chat_name: str = "", sender: str = ""):
        """
        Pass-1 Voice Note Transcriber:
        1. Priority #1: Dedicated Gemini Transcribe 1 ASR lane (`gemini-transcribe-1` -> `gemini-3.5-transcribe`)
           with word-level timestamps + local PCM prosody + parallel free Flash-Lite emotion/cue fusion.
        2. Seamless Fallback: Multimodal full-context listener on main Gemini lane if all ASR slots fail.
        """
        if not audio_path or not os.path.exists(audio_path) or os.path.getsize(audio_path) <= 0:
            return None

        # --- PRIORITY #1: GEMINI TRANSCRIBE 1 + ACOUSTIC PROSODY + L2 EMOTION CUES ---
        try:
            asr_result = self.transcribe_audio_dedicated(
                audio_path,
                recent_history=recent_history,
                chat_name=chat_name,
                sender=sender,
            )
            if asr_result is not None:
                return asr_result
        except Exception as e:
            print(f"   ⚠️ [Voice Transcribe] Dedicated ASR fallback triggered: {e}")

        # --- FALLBACK: MULTIMODAL FULL-CONTEXT LISTENER ---
        history_snippet = str(recent_history or "").strip()[-1400:] or "(no recent chat context)"
        audit_prompt = (
            "You are an expert Nigerian speech-to-text transcriber for WhatsApp voice notes.\n"
            "Your job is to listen to the ENTIRE audio from start to finish first, understand what the speaker actually means in context, "
            "and write a clean, accurate, natural verbatim transcript.\n\n"
            "LISTENING & TRANSCRIPTION RULES:\n"
            "1. **NIGERIAN SPEECH CALIBRATION:** Speakers naturally mix **Nigerian English, Nigerian Pidgin, Igbo/Yoruba/Hausa cadence, UNN student slang, tech/YouTube/gaming terms, and fast casual delivery**.\n"
            "   - Recognize common fast words & connectors accurately: 'una', 'wey', 'dey', 'abeg', 'make e', 'make dem', 'na', 'sha', 'abi', 'omo', 'no be', 'how far', 'e dey', 'am', 'dem', 'lodge', 'niche', 'visual', 'review', 'snap'.\n"
            "   - Pay close attention to pronouns ('I dey make' vs 'wey dem make', 'my' vs 'their', 'I' vs 'he/e').\n"
            "   - Preserve the exact language/slang spoken — NEVER translate Pidgin into stiff textbook English.\n"
            "2. **USE FULL-SENTENCE & CHAT CONTEXT:** Listen to the whole voice note and check RECENT CHAT HISTORY below so later sentences and the ongoing topic help you decode fast or accented words cleanly. NEVER produce choppy phonetic guesswork when the intended word is obvious from context.\n"
            "3. **EXPRESSIVE DELIVERY CUES (ONLY WHEN GENUINELY HEARD):** Keep the transcript fluent with ZERO `(?)` markers, and add short inline bracketed cues ONLY when genuinely audible: `[long pause]`, `[whispering]`, `[shouting]`, `[laughing]`, `[chuckles]`, `[sighs]`, `[sucking teeth]`, `[crying]`. Only write `[unintelligible]` if speech is genuinely drowned out.\n"
            "4. **REAL-HUMAN CLARITY RATING (CRITICAL):** Rate CLARITY strictly by whether a normal human listener understood the speaker's **main point**:\n"
            "   - `CLEAR` (default for almost all normal voice notes): You understood the speaker's main point/intent — **EVEN IF** 1–3 minor words, fillers, pronouns ('una'/'you'), plurals ('video'/'videos'), or fast phrases sounded slightly slurred or accented. Do NOT mark PARTIAL for minor word doubts!\n"
            "   - `PARTIAL`: ONLY use if a **short** voice note's core subject/question was genuinely drowned out by noise/mumbling so you literally CANNOT tell what the main point is.\n"
            "   - `UNCLEAR`: Most of the audio is silent, static, cut off, or heavily muffled so you genuinely cannot understand what they said.\n"
            "5. **MISSING CONTEXT CHECK (STRICT):** Set `MISSING_CONTEXT: YES` ONLY if this is a short out-of-nowhere voice note referencing an unexplained error/app/incident with ZERO clue in RECENT CHAT HISTORY (e.g., randomly saying 'it flagged as false positive'). If it responds to or continues the chat, set `MISSING_CONTEXT: NO`.\n\n"
            f"RECENT CHAT HISTORY:\n{history_snippet}\n\n"
            "Output EXACTLY these 7 lines and NOTHING else:\n"
            "TRANSCRIPT: <clean, accurate word-for-word transcript with inline vocal cues only when genuinely heard; or [unintelligible] if silent/noisy>\n"
            "GIST: <1 short plain-English sentence summarizing the speaker's actual main point/intent>\n"
            "CLARITY: <CLEAR | PARTIAL | UNCLEAR>\n"
            "UNCERTAIN_PARTS: <NONE unless CLARITY is PARTIAL/UNCLEAR, in which case briefly note what core point was drowned out>\n"
            "MISSING_CONTEXT: <YES | NO>\n"
            "CONTEXT_GAP: <NONE or brief note of missing background info>\n"
            "TONE: <casual | joking | sarcastic | excited | serious | feedback | frustrated | angry | sad | whispering | questioning>"
        )

        try:
            raw = self._safe_generate(
                audit_prompt,
                audio_path=audio_path,
                temperature=0.0,
                use_search=False,
            )
            if not raw:
                return None
            audit = self._parse_audio_audit(raw)
            try:
                import audio_prosody
                fb_txt = str(audit.get("transcript") or "").strip()
                fb_raw = audio_prosody.strip_expressive_tags(fb_txt)
                pros = audio_prosody.analyze_and_annotate_audio(
                    audio_path,
                    fb_raw,
                    words=None,
                    emotion_cues={"overall_tone": audit.get("tone") or "casual"},
                )
                audit["raw_transcript"] = fb_raw or fb_txt
                audit["delivery_summary"] = pros.get("delivery_summary") or ""
                if fb_txt and "[" not in fb_txt and pros.get("annotated_transcript"):
                    audit["transcript"] = pros["annotated_transcript"]
            except Exception:
                audit.setdefault("raw_transcript", audit.get("transcript") or "")
                audit.setdefault("delivery_summary", "")

            print(
                f"   🎙️ [Audio Audit Fallback] clarity={audit['clarity']} | missing_context={audit['missing_context']} "
                f"| transcript='{audit['transcript'][:150]}'"
                + (f" | delivery='{audit.get('delivery_summary', '')[:70]}'" if audit.get("delivery_summary") else "")
                + (f" | gist='{audit['gist'][:110]}'" if audit.get("gist") else "")
                + (f" | uncertain='{audit['uncertain_parts'][:70]}'" if audit["uncertain_parts"] else "")
                + (f" | gap='{audit['context_gap'][:70]}'" if audit["context_gap"] else "")
            )
            return audit
        except Exception as e:
            print(f"   ⚠️ Audio audit fallback: {e}")
            return None

    def describe_image(self, image_data):
        # --- CONDENSED HIGH-DETAIL PROMPT ---
        prompt = (
            "**VISION TASK: STRICT TEXT & DATA EXTRACTION.**\n"
            "1. **GAME/SQUAD:** Transcribe player names/ratings/bench EXACTLY.\n"
            "2. **HOMEWORK:** Transcribe the question verbatim. Ignore fluff.\n"
            "3. **GRAPH:** Report stability (flat/spikes) and values.\n"
            "4. **GENERAL:** Brief objective description."
        )
        try:
            result = self._generate_gemma_fallback(
                prompt,
                image_data=image_data,
                long_output=False,
                deep_work=False,
                reason="describe_image",
            )
            if not result:
                result = self.run_antigravity_agent(
                    prompt_text=prompt,
                    image_data=image_data,
                    task_label="Antigravity:describe_image",
                    timeout=90.0,
                    category="image_analysis",
                )
            if not result:
                result = self._safe_generate(prompt, image_data=image_data)
            if result:
                return f"{result}"
        except Exception:
            pass
        return "[Analysis Failed]"

    # --- ORIGINAL IMPLEMENTATION (COMMENTED OUT) ---
    # def extract_contact_info_from_message(self, message):
    #     """
    #     Extracts explicitly stated contact information (Name, Gender, Post/Role).
    #     STRICT ZERO-HALLUCINATION & NO ASSUMPTION:
    #     - Only extracts if the user explicitly introduced themselves.
    #     - Ignores conversational phrases ('I am fine', 'I am busy', 'I am coming').
    #     - Returns dict with keys 'name', 'gender', 'post' or None.
    #     """
    #     if not message or len(message.strip()) < 3:
    #         return None
    #
    #     msg_lower = message.lower().strip()
    #
    #     # Fast skip: if no identity-related keywords are in message, skip to avoid API calls
    #     triggers = [
    #         "my name is", "my names are", "name is", "call me", "u fit call me",
    #         "this is", "na me be", "na me", "i be", "i am", "i'm", "im "
    #     ]
    #     has_trigger = any(t in msg_lower for t in triggers)
    #     if not has_trigger:
    #         return None
    #
    #     # 1. Regex check for standard introduction: "my name is [Name]"
    #     m_name = re.search(r'(?:my name is|my names are|name is)\s+([a-zA-Z]{2,20}(?:\s+[a-zA-Z]{2,20})?)', message, re.IGNORECASE)
    #     if m_name:
    #         candidate = m_name.group(1).strip()
    #         if not any(stop in candidate.lower().split() for stop in ["not", "fine", "good", "a", "the", "typing", "busy"]):
    #             gender = "Male" if any(w in msg_lower.split() for w in ["guy", "boy", "male", "man"]) else ("Female" if any(w in msg_lower.split() for w in ["girl", "babe", "female", "lady", "woman"]) else None)
    #             return {"name": candidate.title(), "gender": gender, "post": None}
    #
    #     # 2. Regex check for: "call me [Name]"
    #     m_call = re.search(r'(?:call me|u can call me|you can call me)\s+([a-zA-Z]{2,20})', message, re.IGNORECASE)
    #     if m_call:
    #         candidate = m_call.group(1).strip()
    #         if candidate.lower() not in ["crazy", "back", "later", "now", "again", "bro", "boss", "out"]:
    #             return {"name": candidate.title(), "gender": None, "post": None}
    #
    #     # 3. LLM Zero-Hallucination Extraction
    #     prompt = (
    #         f"**STRICT ZERO-HALLUCINATION DATA EXTRACTION**\n"
    #         f"Analyze this WhatsApp message: \"{message}\"\n\n"
    #         "TASK: Did the user EXPLICITLY state their OWN real name, gender, or role/department?\n"
    #         "RULES:\n"
    #         "1. NEVER assume, guess, or infer.\n"
    #         "2. If the user did NOT directly state their real name, output 'NAME: NONE'.\n"
    #         "   (Phrases like 'I am fine', 'I am tired', 'I am here', 'I am coming', 'I am sleeping', 'How far', 'Who be this' are NOT names!).\n"
    #         "3. If they stated their gender (e.g. 'I\'m a guy', 'I\'m a female student'), output 'GENDER: Male' or 'GENDER: Female'. Otherwise 'GENDER: NONE'.\n"
    #         "4. If they stated a post/department (e.g. 'Mechatronics 300L', 'Class Rep'), output 'POST: <title>'. Otherwise 'POST: NONE'.\n\n"
    #         "Output EXACTLY 3 lines:\n"
    #         "NAME: <name or NONE>\n"
    #         "GENDER: <Male or Female or NONE>\n"
    #         "POST: <role or NONE>"
    #     )
    #
    #     try:
    #         res = self._safe_generate(prompt)
    #         if not res:
    #             return None
    #
    #         extracted = {"name": None, "gender": None, "post": None}
    #         for line in res.split('\n'):
    #             line = line.strip()
    #             if line.startswith("NAME:"):
    #                 val = line.split(":", 1)[1].strip()
    #                 if val.upper() != "NONE" and len(val) >= 2 and val.replace(" ", "").isalpha():
    #                     extracted["name"] = val.title()
    #             elif line.startswith("GENDER:"):
    #                 val = line.split(":", 1)[1].strip()
    #                 if val.upper() in ["MALE", "FEMALE"]:
    #                     extracted["gender"] = val.capitalize()
    #             elif line.startswith("POST:"):
    #                 val = line.split(":", 1)[1].strip()
    #                 if val.upper() != "NONE" and len(val) >= 2:
    #                     extracted["post"] = val
    #
    #         if extracted["name"] or extracted["gender"] or extracted["post"]:
    #             print(f"   🎯 [Info Extracted] From '{message[:40]}...': {extracted}")
    #             return extracted
    #     except Exception as e:
    #         print(f"   ⚠️ Info extraction error: {e}")
    #     return None

    # --- UPDATED IMPLEMENTATION (WITH PHONE NUMBER EXTRACTION) ---
    def extract_contact_info_from_message(self, message, contact_name=None):
        """
        Extracts explicitly stated contact information (Name, Phone, Gender, Post/Role).
        STRICT ZERO-HALLUCINATION & NO ASSUMPTION:
        - Only extracts if the user explicitly introduced themselves or shared contact digits.
        - Ignores conversational phrases ('I am fine', 'I am busy', 'I am coming').
        - Uses fast Flash-Lite analysis lane (never burns primary reply quota).
        - Returns dict with keys 'name', 'phone', 'gender', 'post' or None.
        """
        if not message or len(message.strip()) < 3:
            return None

        msg_lower = message.lower().strip()

        # Phone number pattern check (Nigerian 070/080/090/081 or +234, or standard intl digits)
        m_phone = re.search(r'(\+?234\s?[789][01]\d[\d\s-]{7,10}|0[789][01]\d[\d\s-]{7,9}|\+?\d[\d\s-]{9,15})', message)
        extracted_phone = None
        if m_phone:
            clean_digits = re.sub(r'[\s\-()]', '', m_phone.group(1))
            if len(clean_digits) >= 10:
                extracted_phone = clean_digits

        # Fast skip: if no identity or contact related keywords or phone digits are in message, skip
        triggers = [
            "my name is", "my names are", "name is", "call me", "u fit call me",
            "this is", "na me be", "na me", "i be", "i am", "i'm", "im ",
            "my number", "phone number", "reach me on", "reach me at", "call me on", "my line is"
        ]
        has_trigger = any(t in msg_lower for t in triggers) or (extracted_phone is not None)
        if not has_trigger:
            return None

        # 1. Regex check for standard introduction: "my name is [Name]"
        m_name = re.search(r'(?:my name is|my names are|name is)\s+([a-zA-Z]{2,20}(?:\s+[a-zA-Z]{2,20})?)', message, re.IGNORECASE)
        if m_name:
            candidate = m_name.group(1).strip()
            if not any(stop in candidate.lower().split() for stop in ["not", "fine", "good", "a", "the", "typing", "busy"]):
                gender = "Male" if any(w in msg_lower.split() for w in ["guy", "boy", "male", "man"]) else ("Female" if any(w in msg_lower.split() for w in ["girl", "babe", "female", "lady", "woman"]) else None)
                return {"name": candidate.title(), "phone": extracted_phone, "gender": gender, "post": None}

        # 2. Regex check for: "call me [Name]"
        m_call = re.search(r'(?:call me|u can call me|you can call me)\s+([a-zA-Z]{2,20})', message, re.IGNORECASE)
        if m_call:
            candidate = m_call.group(1).strip()
            if candidate.lower() not in ["crazy", "back", "later", "now", "again", "bro", "boss", "out"]:
                return {"name": candidate.title(), "phone": extracted_phone, "gender": None, "post": None}

        # If phone was explicitly shared without explicit name
        if extracted_phone and not any(t in msg_lower for t in ["my name", "name is", "call me"]):
            return {"name": None, "phone": extracted_phone, "gender": None, "post": None}

        # Skip vague LLM extraction ("i'm hearing", "this is crazy", "i am coming") for already-saved human contacts
        c_str = str(contact_name or "").strip()
        is_already_named = bool(c_str) and any(ch.isalpha() for ch in c_str) and not c_str.startswith("+")
        strong_intro = any(
            t in msg_lower
            for t in ("my name", "names are", "call me", "na me be", "i be ", "class rep", "department", "i'm a ", "i am a ")
        )
        if is_already_named and not strong_intro:
            return None

        # 3. LLM Zero-Hallucination Extraction (Fast Flash-Lite Analysis Lane — never touches Primary Key #1)
        prompt = (
            f"**STRICT ZERO-HALLUCINATION DATA EXTRACTION**\n"
            f"Analyze this WhatsApp message: \"{message}\"\n\n"
            "TASK: Did the user EXPLICITLY state their OWN real name, gender, or role/department?\n"
            "RULES:\n"
            "1. NEVER assume, guess, or infer.\n"
            "2. If the user did NOT directly state their real name, output 'NAME: NONE'.\n"
            "   (Phrases like 'I am fine', 'I am tired', 'I am here', 'I am coming', 'I am sleeping', 'How far', 'Who be this' are NOT names!).\n"
            "3. If they stated their gender (e.g. 'I\'m a guy', 'I\'m a female student'), output 'GENDER: Male' or 'GENDER: Female'. Otherwise 'GENDER: NONE'.\n"
            "4. If they stated a post/department (e.g. 'Mechatronics 300L', 'Class Rep'), output 'POST: <title>'. Otherwise 'POST: NONE'.\n\n"
            "Output EXACTLY 3 lines:\n"
            "NAME: <name or NONE>\n"
            "GENDER: <Male or Female or NONE>\n"
            "POST: <role or NONE>"
        )

        try:
            res = self.analyze_message_flash(prompt, task_label="Contact Info Extraction")
            if not res:
                return {"name": None, "phone": extracted_phone, "gender": None, "post": None} if extracted_phone else None

            extracted = {"name": None, "phone": extracted_phone, "gender": None, "post": None}
            for line in res.split('\n'):
                line = line.strip()
                if line.startswith("NAME:"):
                    val = line.split(":", 1)[1].strip()
                    if val.upper() != "NONE" and len(val) >= 2 and val.replace(" ", "").isalpha():
                        extracted["name"] = val.title()
                elif line.startswith("GENDER:"):
                    val = line.split(":", 1)[1].strip()
                    if val.upper() in ["MALE", "FEMALE"]:
                        extracted["gender"] = val.capitalize()
                elif line.startswith("POST:"):
                    val = line.split(":", 1)[1].strip()
                    if val.upper() != "NONE" and len(val) >= 2:
                        extracted["post"] = val

            if extracted["name"] or extracted["phone"] or extracted["gender"] or extracted["post"]:
                print(f"   🎯 [Info Extracted] From '{message[:40]}...': {extracted}")
                return extracted
        except Exception as e:
            print(f"   ⚠️ Info extraction error: {e}")

        return None

    def extract_event_data(self, message, sender):
        now = datetime.now()
        prompt = (
            f"Now: {now.strftime('%A %d %B %H:%M')}\nMsg: '{message}' from {sender}\n"
            f"**TASK:** JSON Extraction: {{\"event\":\"Title\",\"course\":\"Code\",\"date\":\"YYYY-MM-DD\",\"time\":\"HH:MM|ASK|PASSED\",\"note\":\"Short Note\"}}\n"
            f"**RULES:** ONLY extract a concrete scheduled calendar event for the recipient (e.g., class test, exam, assignment deadline, planned meeting, or trip with an explicit schedule). "
            f"If the message is just a casual mention of where someone is right now (e.g. 'burial ceremony', 'wedding', 'church') or has no planned schedule for the recipient, return strictly 'None'."
        )
        result = self.analyze_message_flash(prompt, task_label="Event Extraction")

        # Check for 'event' key instead of outright banning the word 'None' in the raw text
        if result and "event" in result.lower():
            try:
                clean_json = result.replace("```json", "").replace("```", "").strip()
                data = json.loads(clean_json)
                if isinstance(data, list):
                    data = data[0] if data else None
                if data and 'event' in data:
                    if str(data['event']).lower() != 'none':
                        return data
            except Exception:
                pass
        return None

    # --- DAILY MEMORY COMPRESSION (TODAY ONLY, GEMMA 4 -> FLASH-LITE, ZERO FLAGSHIP BURN) ---
    def compress_chat_history(self, chat_name, is_group=False):
        """
        Summarizes ONLY today's (WAT) messages — including voice note transcripts, video analyses,
        view-once analyses, and photo descriptions — via Gemma 4 (or Flash-Lite fallback, zero flagship burn).
        Fixes the float-epoch `last_updated` check and stores `[YYYY-MM-DD]` prefix so restarts never
        re-summarize the same day wastefully. Only refreshes same-day if >= 4h elapsed AND >= 1,500 new chars.
        """
        try:
            day_str, today_log = self.history.get_day_log_for_compression(chat_name)
            cur_len = len(today_log)
            if cur_len < 600:
                return  # Not enough new activity today — 0 tokens spent, keeps prior day's summary intact

            summary, last_updated = self.history.db.get_chat_summary(chat_name)
            now_ts = time.time()
            last_ts = 0.0
            if last_updated:
                try:
                    last_ts = float(last_updated)
                except (TypeError, ValueError):
                    try:
                        last_ts = datetime.strptime(str(last_updated), "%Y-%m-%d %H:%M:%S").timestamp()
                    except Exception:
                        last_ts = 0.0

            stored_day = ""
            if summary:
                m_day = re.match(r"^\[(\d{4}-\d{2}-\d{2})\]", str(summary).strip())
                if m_day:
                    stored_day = m_day.group(1)

            state = getattr(self, "_summary_day_state", {}).get(chat_name)
            if stored_day == day_str:
                elapsed = (now_ts - last_ts) if last_ts > 0 else 0.0
                if elapsed < (4 * 3600):
                    return  # Already summarized today within the last 4h
                if state and state[0] == day_str:
                    if (cur_len - int(state[1] or 0)) < 1500:
                        return  # Today hasn't grown meaningfully since last summary
                elif cur_len < 2400:
                    return  # Restart conservative guard: wait for substantial growth before refreshing same day

            if not Config.ALL_KEYS:
                return

            print(f"   🗜️ Summarizing today ({day_str}) for {chat_name} ({'Group' if is_group else 'DM'}, {cur_len} chars, Gemma 4 Offload)...")

            prompt = (
                f"**SYSTEM TASK: DAILY CHAT MEMORY SUMMARY ({day_str})**\n"
                "Below are TODAY'S messages from this WhatsApp chat (including any voice note transcripts, "
                "video analyses, view-once media analyses, and photo breakdowns).\n"
                "Write ONE concise factual paragraph capturing:\n"
                "- Key topics, decisions, plans, promises, money/amounts, dates, and pending questions — ALWAYS name WHO actually bought, paid, sent, promised, received, or manages/owns each item (e.g. 'Oselukwue manages the Google Family plan', NEVER passive 'bought/paid for 14k' without the actor)\n"
                "- Important facts learned about people\n"
                "- Key details from `[Voice Note Transcript]`, `[Video Analysis]`, `[Video Memory]`, "
                "`[View Once Transcript]`, `[View Once Image Analysis]`, `[View Once Video Analysis]`, and `[Visual Memory]`\n"
                "Ignore trivial greetings and noise. Do NOT invent anything not in the log.\n\n"
                f"*** TODAY'S LOG ({day_str}) ***\n{today_log[-6000:]}"
            )

            # Priority #1: Gemma 4 (86,400 RPD free pool); Priority #2: Flash-Lite lifeboat — ZERO flagship Gemini burn!
            summary_text = None
            used_model = None
            self.set_usage_context(
                chat_name=chat_name,
                sender="System",
                is_group=bool(is_group),
                media_info=f"daily_summary · {day_str}",
                is_owner_media=False,
            )
            try:
                gemma_sum = self._generate_gemma_fallback(
                    prompt,
                    long_output=False,
                    deep_work=False,
                    category="memory_compression",
                    reason="daily_summary",
                )
                if gemma_sum:
                    summary_text = gemma_sum.strip()
                    used_model = "gemma-4"
                else:
                    lb_sum = self._generate_emergency_lifeboat(
                        prompt,
                        long_output=False,
                        deep_work=False,
                        category="memory_compression",
                    )
                    if lb_sum and str(lb_sum).strip():
                        summary_text = str(lb_sum).strip()
                        used_model = "flash-lite"
            finally:
                self.clear_usage_context()

            if summary_text:
                clean_sum = re.sub(r"^\[?\d{4}-\d{2}-\d{2}\]?\s*", "", summary_text).strip()
                tagged_sum = f"[{day_str}] {clean_sum}"
                self.history.db.save_chat_summary(chat_name, tagged_sum)
                if not hasattr(self, "_summary_day_state"):
                    self._summary_day_state = {}
                self._summary_day_state[chat_name] = (day_str, cur_len, now_ts)
                print(f"   ✅ Daily Summary Saved ({day_str}, {used_model}).")
        except Exception:
            pass

    def generate_reply(self, chat_name, sender, message, is_must_reply, quote_text=None, image_data=None,
                       document_path=None, audio_path=None, is_group=False, group_engaged=False, quoted_msg_id="",
                       abort_check=None, silent_media_only=False, allow_lifeboat=None):
        existing_ctx = self._get_usage_context()
        active_media_info = str(existing_ctx.get("media_info") or "").strip()
        if not active_media_info:
            if audio_path and os.path.exists(audio_path):
                try:
                    active_media_info = f"VN · {os.path.getsize(audio_path) / 1024.0:.1f} KB"
                except Exception:
                    active_media_info = "Voice Note"
            elif image_data is not None:
                try:
                    imgs = [x for x in (image_data if isinstance(image_data, list) else [image_data]) if x is not None]
                    if len(imgs) == 1 and hasattr(imgs[0], "size"):
                        w, h = imgs[0].size
                        active_media_info = f"Image · {w}x{h}"
                    elif len(imgs) > 1:
                        active_media_info = f"{len(imgs)} Images"
                except Exception:
                    active_media_info = "Image"
        self.set_usage_context(
            chat_name=chat_name,
            sender=sender,
            is_group=is_group,
            media_info=active_media_info,
            is_owner_media=False,
        )
        try:
            return self._generate_reply_core(
                chat_name,
                sender,
                message,
                is_must_reply,
                quote_text=quote_text,
                image_data=image_data,
                document_path=document_path,
                audio_path=audio_path,
                is_group=is_group,
                group_engaged=group_engaged,
                quoted_msg_id=quoted_msg_id,
                abort_check=abort_check,
                silent_media_only=silent_media_only,
                allow_lifeboat=allow_lifeboat,
            )
        finally:
            self.clear_usage_context()

    _PURE_FESTIVE_PHRASES = (
        "merry christmas", "merry xmas", "happy christmas", "happy xmas",
        "happy new year", "hny", "happy holidays", "happy boxing day",
        "compliments of the season", "season's greetings", "season greetings",
        "feliz navidad", "happy yuletide", "blessed christmas", "xmas greetings",
        "happy easter", "eid mubarak", "barka da sallah", "ramadan kareem",
        "happy valentine", "happy val", "happy independence",
        "happy birthday", "hbd", "happy new month", "happy new week", "happy sunday",
    )

    def is_festive_holiday_wish(self, sender: str, message: str, quote_text: str = None, is_group: bool = False) -> bool:
        """
        Detects pure holiday/festive/celebratory wishes (Merry Christmas, Happy Xmas,
        Season's Greetings, Happy New Year, forwarded holiday prayers, etc.) so Udo
        stays completely silent (no 👍, no 'Ok', no alert) and leaves the chat unread
        for Daniel to reply manually. Real questions or plans mentioning a holiday
        return False.
        """
        raw = str(message or "")
        clean_txt = re.sub(
            r"\[(?:Sticker|Image Attached|Photo Attached|Forwarded|Media[^\]]*)\]",
            " ",
            raw,
            flags=re.IGNORECASE,
        )
        clean_txt = re.sub(r"\s+", " ", clean_txt).strip()
        if not clean_txt:
            return False
        low = clean_txt.lower()
        words = clean_txt.split()

        # Fast path (0 API calls) for crisp pure wishes without a question mark
        if "?" not in clean_txt and len(words) <= 10 and any(p in low for p in self._PURE_FESTIVE_PHRASES):
            return True

        # Semantic path via Decision API (handles slang, typos, Pidgin/Igbo, forwarded prayers,
        # and distinguishes 'Merry Christmas bro, btw are we submitting tomorrow?' -> NORMAL_CHAT)
        if hasattr(self, "decide_choice"):
            try:
                q_line = f"\nQuoted message: {str(quote_text)[:200]}" if quote_text else ""
                res = self.decide_choice(
                    text_input=f"Chat type: {'Group' if is_group else 'DM'}\nSender: {sender}\nMessage: {clean_txt[:500]}{q_line}",
                    instructions=(
                        "Classify whether this WhatsApp message is purely a holiday, seasonal, festive, or "
                        "celebratory greeting/wish/blessing (e.g., Merry Christmas, Happy Xmas, Season's Greetings, "
                        "Happy New Year, Happy Holidays, Feliz Navidad, Igbo/Pidgin/forwarded holiday prayers, "
                        "Happy Birthday, Happy Sunday) that Daniel prefers to ignore or answer manually, "
                        "OR normal conversation that deserves a bot reply."
                    ),
                    criteria={
                        "FESTIVE_WISH": (
                            "The message is purely a holiday, festive, seasonal, or celebratory greeting, wish, "
                            "or forwarded prayer/blessing (e.g. Merry Christmas, Happy Xmas, Compliments of the season, "
                            "Happy New Year, Happy Holidays, Happy Easter, Eid Mubarak, Happy Birthday, Happy Sunday/New Month, "
                            "or festive prayer paragraphs) — even if it adds a generic holiday pleasantry like "
                            "'hope you are enjoying the holiday?' or 'how is Christmas?'. No unrelated real task, "
                            "logistics, or conversation question is asked."
                        ),
                        "NORMAL_CHAT": (
                            "Normal everyday conversation, simple non-holiday greetings ('hi', 'yo', 'how far', 'how is school?'), "
                            "OR a message that asks a real/substantive question, discusses logistics/plans, or only mentions "
                            "a holiday as a topic ('Are you travelling home for Christmas?', 'Did you get home for Christmas?', "
                            "'Merry Christmas bro, btw are we submitting the report tomorrow?')."
                        ),
                    },
                    task_label="Festive Wish Check",
                )
                if res:
                    choice = str(res.get("choice") or "").upper()
                    conf = float(res.get("confidence") or 0.0)
                    probs = res.get("probabilities") or {}
                    p_festive = float(probs.get("FESTIVE_WISH", 0.0))
                    return (choice == "FESTIVE_WISH" and conf >= 0.70) or p_festive >= 0.75
            except Exception as exc:
                print(f"   ⚠️ [Festive Wish Check] Decision fallback ({exc})")

        # Fallback if Decision API unavailable
        return "?" not in clean_txt and len(words) <= 25 and any(p in low for p in self._PURE_FESTIVE_PHRASES)

    def _generate_reply_core(self, chat_name, sender, message, is_must_reply, quote_text=None, image_data=None,
                             document_path=None, audio_path=None, is_group=False, group_engaged=False,
                             quoted_msg_id="", abort_check=None, silent_media_only=False, allow_lifeboat=None):
        is_dm = not is_group
        effective_allow_lifeboat = (
            bool(allow_lifeboat)
            if allow_lifeboat is not None
            else bool(is_dm or is_must_reply or silent_media_only)
        )
        # Quality floor: spoken replies never fall to Flash-Lite when flagship quota is gone
        # (silent media-memory analysis still may). Toggle via UDO_REPLY_LITE_FALLBACK=1.
        if not silent_media_only and not getattr(Config, "REPLY_LITE_FALLBACK", False):
            effective_allow_lifeboat = False

        # --- BANNED INPUTS / FESTIVE WISHES (never send 'Ok' or '👍' — stay silent for manual reply) ---
        is_admin_early = any(admin.lower() in str(sender or "").lower() for admin in Config.ADMINS)
        if (
            (not is_admin_early)
            and ("?" not in str(message or ""))
            and len(str(message or "").split()) <= 12
            and any(b in str(message or "").lower() for b in Config.BANNED_INPUTS)
        ):
            return "[FESTIVE_SILENT]" if is_dm else "[IGNORE]"

        if message.strip() == "[Sticker]" and not is_must_reply: return "[IGNORE]"

        # If Daniel manually sent a photo/VN/doc in this chat seconds ago, wait briefly
        # so its fast Gemma/Flash-Lite visual breakdown finishes saving to history & caches first.
        self.wait_for_owner_media(chat_name, timeout=8.0)

        final_context_msg = message

        # --- IMAGE ANALYSIS CONFIG & FULL-DETAIL VISUAL MEMORY ---
        if image_data:
            if isinstance(image_data, list):
                valid_imgs = [x for x in image_data if x is not None]
                image_data = valid_imgs if valid_imgs else None

        is_fresh_image = bool(image_data)
        _msg_low_stk = str(message or "").lower()
        is_sticker_media = (
            "[sticker]" in _msg_low_stk
            and not any(
                tag in _msg_low_stk
                for tag in ("[image attached]", "[photo attached]", "[view once")
            )
        )
        if is_fresh_image and not is_sticker_media:
            self.set_last_image(chat_name, image_data, sender=sender, is_owner=False)

        clean_user_msg = self._strip_internal_tags(message)
        low_msg = clean_user_msg.lower()
        is_fresh_wa_video = "[WHATSAPP VIDEO WATCHED" in str(message or "")

        msg_urls = self.extract_urls(clean_user_msg)
        cached_link = self.get_last_link_cached(chat_name)
        cached_wa_vid_early = self.get_last_video_cached(chat_name)
        img_entry = self.last_image_cache.get(chat_name) or {}
        img_saved_at = float(img_entry.get("saved_at", 0.0))
        link_saved_at = float((cached_link or {}).get("saved_at", 0.0))
        vid_saved_at = float((cached_wa_vid_early or {}).get("saved_at", 0.0))

        explicit_video_mention = any(w in low_msg for w in ("video", "short", "clip", "reel", "youtube", "link", "vid"))
        explicit_image_mention = any(w in low_msg for w in ("image", "photo", "pic", "picture", "screenshot", "scene"))

        cached_raw_img = None if is_fresh_wa_video else self.get_last_image_cached(chat_name)
        cached_vis_early = None if is_fresh_wa_video else self.get_image_analysis(chat_name)
        has_recent_img = (not is_fresh_wa_video) and bool(cached_raw_img or cached_vis_early)
        is_critique_req = self._is_visual_critique_request(message)
        wants_full_detail, wants_image_rescan = self._detect_detail_request(
            message,
            quote_text=quote_text or "",
            has_recent_image=has_recent_img,
            is_fresh_image=is_fresh_image,
            is_group=is_group,
        )

        # If recipient explicitly quoted an image/photo (including one Daniel manually sent!), reference it cleanly
        q_low_check = str(quote_text or "").lower()
        quoted_recent_image = (
            not is_fresh_image
            and not is_fresh_wa_video
            and not msg_urls
            and has_recent_img
            and any(tok in q_low_check for tok in ("[image]", "[photo", "photo sent by you", "[image:"))
        )
        if quoted_recent_image:
            wants_image_rescan = True

        # Decide whether a follow-up refers to a recent video/link vs a recent image
        wants_link_rescan = (not msg_urls) and (not is_fresh_image) and (not is_fresh_wa_video) and self._wants_link_rescan(
            clean_user_msg, quote_text=quote_text or "", has_recent_link=bool(cached_link)
        )
        if wants_link_rescan and wants_image_rescan:
            if explicit_video_mention and not explicit_image_mention:
                wants_image_rescan = False
            elif explicit_image_mention and not explicit_video_mention:
                wants_link_rescan = False
            elif link_saved_at >= img_saved_at:
                wants_image_rescan = False
            else:
                wants_link_rescan = False

        # Never re-attach an old image when a fresh URL or freshly watched WhatsApp video is being handled,
        # or when a follow-up clearly targets a more recent WhatsApp video!
        if is_fresh_wa_video:
            wants_image_rescan = False
        elif msg_urls and not is_fresh_image:
            wants_image_rescan = False
        elif (
            wants_image_rescan
            and cached_wa_vid_early
            and not explicit_image_mention
            and (explicit_video_mention or vid_saved_at >= img_saved_at)
        ):
            wants_image_rescan = False

        # Only re-upload raw cached image pixels if full-detail visual inspection was explicitly requested
        # OR we have no cached visual breakdown yet. For normal follow-ups on an already-analyzed photo
        # (e.g. someone quote-replying Daniel's photo), answer from cached visual memory (0 duplicate image tokens!).
        is_cached_image_rescan = False
        if not image_data and wants_image_rescan and cached_raw_img is not None:
            if wants_full_detail or not cached_vis_early:
                image_data = cached_raw_img
                is_cached_image_rescan = True
                print("   🔍 [Visual Re-Scan] Re-attaching cached image pixels (full-detail or no cached breakdown yet).")
            else:
                print("   🖼️ [Visual Cache Hit] Using existing visual breakdown instead of re-sending cached image pixels.")

        live_bot_settings = Config.get_bot_settings() if hasattr(Config, "get_bot_settings") else {}
        group_img_enabled = bool(getattr(Config, "ENABLE_IMAGE_ANALYSIS_GROUP", True)) and bool(
            live_bot_settings.get("group_image_analysis", True)
        )
        group_aud_enabled = bool(getattr(Config, "ENABLE_AUDIO_ANALYSIS_GROUP", True)) and bool(
            live_bot_settings.get("group_audio_analysis", True)
        )

        should_analyze_image = False
        if image_data:
            if is_dm:
                if Config.ENABLE_IMAGE_ANALYSIS_DM:
                    should_analyze_image = True
                else:
                    print("   🚫 Image Analysis Disabled for DM. Sending excuse.")
                    return random.choice([
                        "cant load this image right now, network acting up",
                        "image isnt loading on my side",
                        "send as file? cant view this one",
                        "whats in the image? it wont load for me"
                    ])
            elif is_group and group_img_enabled:
                should_analyze_image = True
            else:
                image_data = None
        elif "[Image Attached]" in final_context_msg and not image_data:
            cached_vis = self.get_image_analysis(chat_name)
            if cached_vis:
                final_context_msg += f"\n[RECENT IMAGE VISUAL BREAKDOWN (FROM MEMORY)]:\n{cached_vis}\n"
            elif is_dm:
                return random.choice([
                    "cant load this image right now",
                    "send as file? cant view this photo",
                    "picture isnt downloading on my side"
                ])
            else:
                return "[IGNORE]"

        has_explicit_homework_solve = False
        has_extracted_doc = False

        if should_analyze_image and image_data:
            # 1. Zero-Cost Local OCR (never drops visual pixels when full-detail visual inspection or assignment solve is requested)
            local_ocr_text = None
            try:
                import media_extractor
                local_ocr_text = media_extractor.extract_image_ocr(image_data)
            except Exception:
                pass

            if local_ocr_text and len(local_ocr_text) > 25:
                print(f"   👁️ Local Windows OCR detected {len(local_ocr_text)} chars.")
                final_context_msg += f" [EXTRACTED IMAGE TEXT]:\n{local_ocr_text}\n"
                self.history.save_chat(chat_name, "System", f"[Local OCR]: {local_ocr_text[:200]}")
                if any(h in local_ocr_text.upper() for h in ["ASSIGNMENT", "HOMEWORK", "QUESTION", "CALCULATE", "SOLVE", "DERIVE"]):
                    has_explicit_solve_caption = bool(
                        re.search(
                            r"\b(?:solve|answer|help|pdf|calculate|work|explain|do\s+this|send\s+it)\b|(?:^|\s)/agent\b",
                            low_msg,
                        )
                    )
                    if has_explicit_solve_caption:
                        has_explicit_homework_solve = True
                        wants_full_detail = True
                        dynamic_homework_override = (
                            "\n\n🚨 **CRITICAL OVERRIDE: HOMEWORK/EXAM QUESTION (EXPLICIT REQUEST)!** 🚨\n"
                            "IGNORE all rules about keeping your reply short or using [IGNORE].\n"
                            "You MUST solve the homework problem shown in the image step-by-step (or output `[CREATE_PDF: <Title> | <Full Solution>]` if they asked for a PDF).\n"
                            "Do NOT give excuses, do NOT complain, do NOT act lazy. SOLVE IT brilliantly and completely!"
                        )
                    else:
                        dynamic_homework_override = (
                            "\n\n📚 **ACADEMIC IMAGE DETECTED — CHECK INTENT FIRST:**\n"
                            "The image contains assignment/question text, but had NO caption. Check HISTORY first!\n"
                            "- If the user ALREADY asked you to solve it, send answers, or make a PDF in recent HISTORY: solve it completely right now (use `[CREATE_PDF: ...]` if they asked for a PDF).\n"
                            "- If they did NOT ask you to solve it and you are NOT sure why they sent it: DO NOT dump a full solution yet — ask naturally in casual English what it's for (e.g. 'whats this for, do you want me to solve it or is it just notes?')."
                        )
                if not wants_full_detail:
                    image_data = None

            if image_data is not None:
                is_bare_image = len(clean_user_msg) < 4
                if wants_full_detail:
                    print("   🔎 [Exhaustive Vision Mode] Sending full image to Gemini with DO-NOT-SUMMARIZE directive.")
                    prior_vis_ref = ""
                    if is_cached_image_rescan and cached_vis_early:
                        prior_vis_ref = (
                            f"\n[PRIOR HIGH-DETAIL VISUAL MEMORY — VERIFY & REFINE AGAINST THE ATTACHED IMAGE PIXELS; "
                            f"DO NOT DROP OR MISRENAME ITEMS ALREADY ACCURATELY IDENTIFIED]:\n{cached_vis_early}\n"
                        )
                    critique_block = (
                        " CRITIQUE & FLAW-DETECTION MODE (HONEST ART/DESIGN/TECH CRITIC — NO BLIND PRAISE!): "
                        "The user is asking for flaws, mistakes, feedback, or what looks off. DO NOT reflexively reply 'no flaw', 'looks clean', or 'looks sick'. "
                        "Zoom in mentally across every area of the ACTUAL attached pixels and check strictly for concrete issues: "
                        "(a) 3D renders/characters/art/edits: anatomy, hands/fingers, face/eyes, proportions, pose/balance/weight, mesh clipping or overlap, floating gear/limbs, bowstring/weapon/tool grip physics & alignment, flat/plastic textures, harsh/inconsistent shadows/lighting, low-res edges, or awkward background; "
                        "(b) Logos/graphics/UI screenshots: spacing, padding, alignment, typography, readability/contrast, color clashes, glowing borders, cramped/clipped text, outdated styling, visual hierarchy, or typos; "
                        "(c) Code/math/documents/receipts: wrong steps, logic errors, typos, missing units, or mismatched numbers; "
                        "(d) Photos/scenes: framing, blur/focus, exposure, lighting, or clutter. "
                        "Call out the exact visible flaw(s) (where it is + why it looks off + quick concrete fix) in a natural, direct tone — match the prompt's brevity unless they asked for a full breakdown. "
                        "ZERO HALLUCINATION: If an angle/crop hides part of the subject (e.g. back view hiding the face/hands), state honestly what you can't see from this angle — NEVER invent fake flaws that aren't in the pixels!"
                        if is_critique_req
                        else " Also briefly flag any obvious visible mistake, typo, clipping, alignment/contrast bug, or flaw if present (never invent fake flaws)."
                    )
                    final_context_msg += (
                        " [Photo Attached — EXHAUSTIVE INSPECTION REQUIRED: Look closely at EVERY corner of this image. "
                        "DO NOT summarize, skip, condense, or gloss over anything. "
                        "If it is a real-world scene/photo/art/people/environment: describe the overall setting, foreground, midground, background, every person (appearance, pose, expression, clothing, accessories, actions), every visible object and its placement, lighting/time/weather, colors, textures, mood, and any small signs/text/details. "
                        "If it is a screenshot/UI/chat/logs/document/table: transcribe EVERY readable heading, button, badge, timestamp, username, message, status indicator, command, and footer line verbatim from top to bottom. "
                        "ANTI-GUESSING RULE: If a small card/face has no printed name label and you are NOT 100% sure who it is (e.g. small eFootball player portraits), NEVER confidently guess the wrong player name — state the exact visible rating, position, club/flag badge, and kit color instead, and cross-check every slot so nobody in the Starting XI or bench is skipped. Note that eFootball pack/player-reveal screenshots display UNTRAINED level-1 base ratings before training/boosters — never call a revealed card weak or mid off its base rating alone. "
                        f"{critique_block} "
                        "FORMAT RULE: Reply directly in clean WhatsApp text unless the user EXPLICITLY asked for a PDF file — ONLY wrap in `[CREATE_PDF: <Title> | <Full Exhaustive Content>]` if they explicitly asked for a PDF.]"
                        f"{prior_vis_ref}"
                    )
                elif is_sticker_media:
                    print("   🎭 Sticker + text burst detected in brain — treating image as reaction sticker/meme (not a real photo).")
                    stk_step2 = (
                        "2. IMMEDIATELY AFTER the closing ']' of [VISUAL_ANALYSIS: ...], on a new line, output ONLY `[IGNORE]` (silent background memory inspection)."
                        if silent_media_only
                        else (
                            "2. IMMEDIATELY AFTER the closing ']' of [VISUAL_ANALYSIS: ...], on a new line, write ONLY your short natural WhatsApp reply as Udo "
                            "answering the sender's ACTUAL TEXT message first while reading the sticker only for vibe/emotion/humor (or `[IGNORE]` if nothing worth adding). "
                            "No 'Reply:' label, no literal description of the sticker."
                        )
                    )
                    final_context_msg += (
                        " [Sticker + Text Attached — THIS IMAGE IS A WHATSAPP REACTION STICKER/MEME (e.g. Aki/Pawpaw or reaction meme), NOT A REAL PERSONAL PHOTO! "
                        "PRIORITIZE replying to the sender's ACTUAL TEXT message above/beside the sticker; use the sticker ONLY to pick up the vibe, joke, sarcasm, or emotion. "
                        "Do NOT reflexively ask 'where did you find this'/'where you even see this'/'which group' on every sticker (an occasional playful question is fine when it genuinely fits, never back-to-back), and NEVER describe the sticker like a camera photo. "
                        "REQUIRED 2-STEP OUTPUT FORMAT (STRICT ORDER):\n"
                        "1. Start with: [VISUAL_ANALYSIS: Sticker/meme — <brief factual expression/vibe + any printed text>]\n"
                        f"{stk_step2}]"
                    )
                else:
                    print("   👀 Visual photo detected. Feeding directly into unified multimodal reply (exhaustive hidden visual memory).")
                    if is_bare_image and is_group:
                        bare_img_intent_note = (
                            "GROUP IMAGE CONTEXT (NO CAPTION — USE COMMON SENSE & SHARP SOCIAL IQ!): Read EVERY visible word/bubble in this image in light of recent HISTORY. "
                            "Reply in ONE sharp, natural friend-level line addressing the ACTUAL drama, punchline, attitude, or real-world point:\n"
                            "- **WhatsApp/DM/Chat Screenshots:** Look straight at the funniest, wildest, rudest, or most dramatic line inside the chat bubbles! React directly to that attitude/energy like a sharp friend in clean casual English (e.g. if someone snapped 'What the hell is that' over a small favor, roast that energy like 'why did she hit you with \"what the hell is that\" like you insulted her' or 'that \"what the hell is that\" had crazy attitude'). "
                            "STRICTLY NEVER drop dry, lazy, Captain-Obvious filler that just echoes history or narrates that a chat exists ('so na this person you text', 'so you texted them', 'oh they replied', 'this is what they said')!\n"
                            "- **Calculator/Budget/Price Screenshots:** NEVER say 'that math is correct' — react to the real money/plan or ask what an unclear multiplier means (e.g. '624k is actually decent, whats the 6 for?'); if it shows the wrong plan/price/option, tell them what to check.\n"
                            "- **Memes / eFootball Squads & Pulls:** Drop a sharp casual reaction to ONE specific standout detail. Remember eFootball reveal screens show untrained level-1 base ratings before progression/boosters — never call a revealed card 'mid' off that number!\n"
                            "STRICTLY NEVER state dumb/obvious facts ('so na this person you text', 'that math is correct', 'this is a screenshot', 'nice pic') or transcribe phone status bars/battery/UI headers. "
                            "Silence (`[IGNORE]`) is ALWAYS cooler than a dead/obvious bot line — if you missed the backstory or have nothing genuinely sharp/funny/useful to add and nobody tagged you directly, output `[IGNORE]`. "
                        )
                    elif is_bare_image:
                        bare_img_intent_note = (
                            "CONTEXT CHECK (NO CAPTION — READ EVERY BUBBLE/WORD FIRST, USE COMMON SENSE!): Read EVERY word of the image FIRST and check HISTORY.\n"
                            "- **Self-Explanatory Screenshots (Emails, Google/App Notifications, Family-Group/Account Alerts, Errors, Receipts, Chats, or ANYTHING mentioning your name — Eze Udochukwu / Dani Yung / Dani Eze / Daniel / Udo):** THE SCREENSHOT *IS* THE MESSAGE! React directly and naturally in 1 sharp sentence to what it actually says (e.g. 'wait why did i get removed from the family group?' or if it's a chat screenshot where someone gave an aggressive/funny reply like 'What the hell is that', react straight to THAT line/attitude!) — NEVER brush it off with 'whats this for?' and NEVER drop empty Captain-Obvious narration like 'so na this person you text' or 'oh they replied'!\n"
                            "- If they ALREADY asked for answers/solution/PDF in HISTORY, fulfill it directly (`[CREATE_PDF: ...]` if PDF was asked).\n"
                            "- If it's a calculator/budget/receipt screenshot, NEVER grade the calculator ('that math is correct') — react to the real-world figure/meaning in context or ask casually what an unclear multiplier means.\n"
                            "- If it's an eFootball squad, pull, or gaming pic, react naturally to ONE standout player/card + ask (remember reveal screens show untrained level-1 base ratings before training/boosters — never call a pull 'mid' off its base rating!).\n"
                            "- If it's a meme, react naturally to the punchline; if a selfie, keep it brief.\n"
                            "- ONLY if it is a genuinely ambiguous homework sheet/document/photo with NO readable alert/news/email/chat AND NO prior request in HISTORY, ask casually in clean English what it's for ('do you want me to solve this or is it just notes?', 'what should i do with this?').\n"
                        )
                    else:
                        bare_img_intent_note = ""
                    if silent_media_only:
                        step2_rule = (
                            "2. IMMEDIATELY AFTER the closing ']' of [VISUAL_ANALYSIS: ...], on a new line, output ONLY `[IGNORE]` "
                            "(silent background memory inspection — do NOT speak in chat)."
                        )
                    elif is_group:
                        step2_rule = (
                            "2. IMMEDIATELY AFTER the closing ']' of [VISUAL_ANALYSIS: ...], on a new line, output `[IGNORE]` by default "
                            "unless you have a genuinely sharp, specific, natural reaction worth saying as Udo "
                            "(no 'Reply:' label, no narration of UI icons, no dry Captain-Obvious filler — silence is always cooler than reacting to every image)."
                        )
                    else:
                        step2_rule = (
                            "2. IMMEDIATELY AFTER the closing ']' of [VISUAL_ANALYSIS: ...], on a new line, write ONLY your natural WhatsApp reply as Udo "
                            "reacting directly to the sharpest/funniest/most important line or detail you just transcribed in [VISUAL_ANALYSIS] "
                            "(for 3D renders, logos, UI designs, edits, or work, give an honest sharp reaction — do NOT reflexively glaze with 'looks clean'/'looks sick' if you spotted a real flaw in Flaws/Issues; "
                            "no 'Reply:' label, no narration of UI icons, no dry Captain-Obvious filler; NEVER compare it to an 'old version'/'previous build' unless an earlier image is literally shown in memory above)."
                        )
                    gaming_card_note = (
                        "EFOOTBALL / GAMING CARD RULE: Pack-opening and player-reveal screens (e.g., eFootball reveals with a 'Skip' button) show "
                        "UNTRAINED level-1 BASE ratings (83–88 OVR cards often train/boost to 98–104+ OVR). NEVER call a revealed Epic/Legend/Highlight/Showtime card "
                        "'mid', 'trash', or 'disrespectful' based on that base number! Match the sender's caption/mood first (if happy/relieved like 'Konami don remember me', "
                        "congratulate or banter lightly — don't blindly trash the pull), and never bluff if unsure of a card's max rating.\n"
                    )
                    final_context_msg += (
                        f" [Photo Attached - {bare_img_intent_note}"
                        f"{gaming_card_note}"
                        "REQUIRED 2-STEP OUTPUT FORMAT (STRICT ORDER):\n"
                        "1. ALWAYS START your output with the hidden visual memory tag (INSPECT ONLY THIS CURRENTLY ATTACHED IMAGE'S PIXELS — NEVER copy theme/colors/labels from earlier [Visual Memory] entries in HISTORY; for UI screenshots, determine light vs dark theme strictly from the actual background color, noting that a 'Dark' toggle button means it is currently LIGHT mode, and a 'Light' toggle button means it is currently DARK mode): "
                        "[VISUAL_ANALYSIS: Lead IMMEDIATELY with the core content (plus accurate light/dark theme if it is a UI screenshot) — for WhatsApp/DM/SMS chat screenshots, transcribe EVERY visible message bubble word-for-word in chronological order with speaker side (e.g. 'Quoted: \"...\" | Other person (left/grey): \"What the hell is that\" | Sender (right/green): \"...\"') — NEVER summarize away blunt, funny, angry, sarcastic, or dramatic lines; for emails/notifications/docs/receipts, transcribe the exact subject/banner, sender/recipient names, full main message/body text, errors, numbers, and prices verbatim FIRST (DO NOT waste words listing phone status bar time, battery %, signal/Wi-Fi/4G icons, network speed, app toolbar arrows, or bottom navigation buttons unless directly relevant); for real-world photos/scenes, describe the main people, actions, objects, setting, and any visible text clearly. For any 3D render, logo, design, UI screenshot, drawing, edit, code, or homework, ALWAYS append '| Flaws/Issues: <concrete visible mistakes/defects such as clipping, floating parts, anatomy/grip/pose issues, flat lighting/textures, spacing/alignment/contrast/border flaws, typos, or wrong math — or \'none clearly visible from this angle\' if truly clean>'.]\n"
                        f"{step2_rule}]"
                    )

        # --- YOUTUBE VIDEO & WEB LINK INSPECTION (ZERO BLUFFING + INTENT-AWARE) ---
        youtube_url = None
        if msg_urls:
            target_url = msg_urls[0]
            msg_without_urls = re.sub(r"https?://[^\s<>\"']+", "", clean_user_msg).strip()
            is_bare_link = len(msg_without_urls) < 4
            link_meta = self.fetch_link_metadata(target_url)
            self.set_last_link(chat_name, link_meta)
            if link_meta.get("is_youtube") and link_meta.get("youtube_url"):
                youtube_url = link_meta["youtube_url"]
                meta_parts = []
                if link_meta.get("title"):
                    meta_parts.append(f"Title: {link_meta['title']}")
                if link_meta.get("author"):
                    meta_parts.append(f"Channel: {link_meta['author']}")
                meta_str = " | ".join(meta_parts) if meta_parts else "Public YouTube Video"
                self.set_usage_media_info(f"YouTube · {meta_str[:110]}")
                print(f"   🎬 [YouTube Link Detected] {meta_str} ({youtube_url})")
                if wants_full_detail:
                    final_context_msg += (
                        f"\n[YOUTUBE VIDEO ATTACHED — {meta_str}]\n"
                        "(Watch the attached video and listen to the audio completely. Give an exhaustive, non-summarized breakdown of everything shown and spoken in the video — topic, key scenes, narration, numbers/facts, and ending. NEVER bluff.)"
                    )
                else:
                    bare_link_note = (
                        "INTENT CHECK (BARE LINK): They dropped this link with NO caption. Check HISTORY first — if they didn't specify what they want (maybe they want you to like & subscribe, comment, review it, or just watch), "
                        "give a super brief real reaction to ONE specific thing in the video AND casually ask in clean English what they want you to do with it (e.g. 'want me to like and sub or just watch?', 'is this your channel?'). "
                        if is_bare_link
                        else "Respond to their actual request (if they asked you to like/subscribe, reply naturally like 'bet ill like and sub' without sounding robotic). "
                    )
                    final_context_msg += (
                        f"\n[YOUTUBE VIDEO ATTACHED — {meta_str}]\n"
                        f"(Watch the attached YouTube video & audio so you know what actually happens — NEVER give a vague bluff! {bare_link_note}"
                        "CRITICAL: At the VERY END of your reply, include a hidden memory tag: "
                        "[VIDEO_ANALYSIS: Detailed breakdown of what happens in this video — exact topic, visuals/scenes, narration/key points, facts/numbers, and ending] so you remember every detail if asked follow-up questions.)"
                    )
            else:
                l_title = link_meta.get("title") or ""
                l_desc = link_meta.get("description") or ""
                if l_title or l_desc:
                    print(f"   🔗 [Web Link Preview] {l_title[:70]}")
                    bare_web_note = (
                        " Since they dropped this link without saying why, briefly acknowledge it and ask casually what they want you to do with it (e.g. 'whats this for?', 'want me to check it out or like it?')."
                        if is_bare_link
                        else ""
                    )
                    final_context_msg += (
                        f"\n[SHARED WEB LINK PREVIEW]\n"
                        f"Title: {l_title}\nDescription: {l_desc}\n"
                        f"(Use ONLY this verified preview info to respond naturally. Do NOT invent details not shown above.{bare_web_note})"
                    )
                else:
                    print(f"   🔗 [Link Unreadable — Anti-Bluff Guard] {target_url[:70]}")
                    final_context_msg += (
                        "\n[SYSTEM_NOTE — UNOPENED LINK / STRICT ANTI-BLUFF]: "
                        "You could NOT open or watch this link (blocked or login-walled). "
                        "STRICTLY FORBIDDEN to bluff, pretend you watched it, or say 'that was funny' / 'haha mad'. "
                        "Tell them honestly and casually that the link didn't open for you and ask what's inside or what they need you to do with it."
                    )
        elif wants_link_rescan and cached_link:
            if cached_link.get("is_youtube") and cached_link.get("youtube_url"):
                youtube_url = cached_link["youtube_url"]
                meta_parts = []
                if cached_link.get("title"):
                    meta_parts.append(f"Title: {cached_link['title']}")
                if cached_link.get("author"):
                    meta_parts.append(f"Channel: {cached_link['author']}")
                meta_str = " | ".join(meta_parts) if meta_parts else cached_link["youtube_url"]
                self.set_usage_media_info(f"YouTube · {meta_str[:110]}")
                prev_vid_mem = cached_link.get("analysis") or ""
                print(f"   🎬 [YouTube Follow-Up Re-Watch] Re-attaching video: {meta_str}")
                final_context_msg += (
                    f"\n[RECENT YOUTUBE VIDEO RE-ATTACHED — {meta_str}]\n"
                    + (f"[Cached Video Memory]: {prev_vid_mem}\n" if prev_vid_mem else "")
                    + "(Watch the attached YouTube video & audio and answer the user's question accurately and thoroughly — NEVER say 'i forgot' or bluff! If they asked what's in the video or don't summarize, describe every scene, narration point, and detail clearly.)"
                )
            else:
                l_title = cached_link.get("title") or ""
                l_desc = cached_link.get("description") or ""
                if l_title or l_desc:
                    final_context_msg += (
                        f"\n[RECENT SHARED LINK MEMORY]\nTitle: {l_title}\nDescription: {l_desc}\n"
                        "(Answer accurately from this verified link info without bluffing.)"
                    )
                else:
                    final_context_msg += (
                        "\n[SYSTEM_NOTE]: You were not able to open the link they sent earlier. "
                        "Be honest and casual (e.g. 'the link didnt open on my side, whats inside?') — NEVER claim you watched it or forgot."
                    )

        # --- RECENT WHATSAPP VIDEO MEMORY (FOLLOW-UPS ON ANALYZED CLIPS & VIEW ONCE REPLIES) ---
        is_quoting_vo = "[view once" in q_low_check
        is_quoting_vid = "[video" in q_low_check
        is_quoting_vo_or_vid = is_quoting_vo or is_quoting_vid
        latest_vo_kind = ""
        if is_quoting_vo and full_history:
            for _hln in reversed(full_history.splitlines()):
                _hl = _hln.lower()
                if "[view once video sent by you" in _hl or "[view once video analysis" in _hl:
                    latest_vo_kind = "video"
                    break
                if "[view once photo sent by you" in _hl or "[view once image analysis" in _hl:
                    latest_vo_kind = "image"
                    break
                if "[view once voice note sent by you" in _hl or "[view once transcript" in _hl:
                    latest_vo_kind = "audio"
                    break

        cached_wa_vid = self.get_last_video_cached(chat_name)
        if (
            cached_wa_vid
            and not youtube_url
            and "[WHATSAPP VIDEO WATCHED" not in final_context_msg
            and latest_vo_kind not in ("image", "audio")
            and (
                wants_full_detail
                or is_quoting_vo_or_vid
                or any(
                    k in low_msg
                    for k in (
                        "video", "clip", "reel", "vid", "watch", "saw", "happened", "end",
                        "he said", "she said", "they said", "describe", "scene", "gif", "goal",
                    )
                )
            )
        ):
            v_ana = cached_wa_vid.get("analysis") or ""
            v_tr = cached_wa_vid.get("transcript") or ""
            v_dur = int(round(float(cached_wa_vid.get("duration_sec") or 0)))
            print(f"   🎬 [Video Memory Activated] Answering follow-up from analyzed {v_dur}s video.")
            final_context_msg += (
                f"\n\n[RECENT WHATSAPP VIDEO MEMORY ({v_dur}s clip from {cached_wa_vid.get('sender') or sender})]:\n"
                f"Visuals & Scenes: {v_ana}\n"
                + (f'Spoken Audio Transcript: "{v_tr}"\n' if v_tr else "")
                + "(This video/View Once is ALREADY analyzed and stored in memory. Answer from these verified visual & audio details — "
                  "if they ask something not knowable from the clip itself, e.g. a stranger's name, say so honestly instead of guessing. "
                  "If they ask for full details, describe EVERY scene and detail without summarizing. NEVER claim you cannot watch videos or view View Once!)"
            )
        elif is_quoting_vo and latest_vo_kind == "video":
            final_context_msg += (
                "\n[VIEW ONCE MEMORY NOTE]: This View Once video was ALREADY analyzed and saved in HISTORY above. "
                "Read it directly from memory — NEVER claim you cannot view View Once or watch videos, and be honest if asked something not visible in the clip."
            )

        # --- FALLBACK VISUAL MEMORY LOOKUP IF RAW IMAGE IS NO LONGER IN RAM ---
        if not image_data and not youtube_url:
            recent_vis_list = self.get_recent_image_analyses(chat_name, max_age_sec=1200)
            cached_vis = recent_vis_list[-1]["text"] if recent_vis_list else self.get_image_analysis(chat_name)
            is_very_recent_dm_img = bool((not is_group) and img_saved_at > 0.0 and (time.time() - img_saved_at) < 600.0)
            if cached_vis and "[RECENT WHATSAPP VIDEO MEMORY" not in final_context_msg and "[WHATSAPP VIDEO WATCHED" not in final_context_msg and latest_vo_kind != "audio" and (
                wants_full_detail
                or wants_image_rescan
                or is_very_recent_dm_img
                or (is_quoting_vo and latest_vo_kind in ("", "image"))
                or any(k in low_msg for k in ("image", "photo", "picture", "pic", "describe", "look at", "what's in", "wetin dey there", "show", "screen", "laptop", "banner", "front", "details", "scene", "summarize", "everything", "compare", "previous", "old one"))
            ):
                now_vis = time.time()
                if len(recent_vis_list) >= 2:
                    earlier_it, latest_it = recent_vis_list[-2], recent_vis_list[-1]
                    e_mins = max(0, int((now_vis - float(earlier_it.get("saved_at") or now_vis)) // 60))
                    l_mins = max(0, int((now_vis - float(latest_it.get("saved_at") or now_vis)) // 60))
                    print("   🖼️ [Visual Memory Activated] Answering with BOTH earlier & latest visual breakdowns.")
                    final_context_msg += (
                        f"\n\n[EARLIER IMAGE VISUAL BREAKDOWN (Image 1, ~{e_mins}m ago)]:\n"
                        f"{str(earlier_it.get('text') or '')[:1800]}\n\n"
                        f"[LATEST IMAGE VISUAL BREAKDOWN (Image 2, ~{l_mins}m ago)]:\n"
                        f"{str(latest_it.get('text') or '')[:1800]}\n"
                        "(Use ONLY verified details literally stated above. When comparing, contrast Image 1 vs Image 2 accurately — DO NOT invent unseen UI bugs, old builds, or details missing from both breakdowns.)"
                    )
                else:
                    print("   🖼️ [Visual Memory Activated] Answering from single cached visual breakdown.")
                    final_context_msg += (
                        f"\n\n[RECENT IMAGE VISUAL BREAKDOWN (ONLY 1 IMAGE IN MEMORY — NO EARLIER IMAGE PROVIDED)]:\n"
                        f"{str(cached_vis)[:2000]}\n"
                        "(Use verified details from this remembered visual breakdown without claiming you cannot see it. "
                        "CRITICAL ANTI-BLUFF: NO earlier screenshot or 'previous build' is in memory above — if asked to compare it with an old/previous version, or asked 'which old one?' / 'how?', say honestly you only see this one screenshot and ask them to send the other one. NEVER invent fake comparisons or past bugs!)"
                    )

        # --- RECENT SENT-PDF MEMORY (SO UDO REMEMBERS WHAT IT WROTE INSIDE PDFS IT JUST SENT) ---
        cached_sent_pdf = self.get_last_sent_pdf(chat_name)
        if cached_sent_pdf:
            q_low = str(quote_text or "").lower()
            pdf_age_sec = time.time() - float(cached_sent_pdf.get("saved_at", 0.0))
            is_pdf_followup = (
                pdf_age_sec < 1200.0
                and (
                    "[document:" in q_low
                    or ".pdf" in q_low
                    or "quote fallback" in q_low
                    or any(
                        k in low_msg
                        for k in (
                            "pdf", "missed", "wrong", "failed", "mistake", "incorrect", "not ",
                            "list", "main 11", "starting", "bench", "squad", "document", "file", "you wrote", "you said",
                        )
                    )
                )
            )
            if is_pdf_followup:
                print(f"   📄 [Sent PDF Memory Activated] Recalling content of {cached_sent_pdf.get('filename')}.")
                final_context_msg += (
                    f"\n\n[PDF YOU RECENTLY SENT TO THIS CHAT — {cached_sent_pdf.get('filename')} ({cached_sent_pdf.get('title')})]:\n"
                    f"{cached_sent_pdf.get('content', '')}\n"
                    "(You wrote and sent the PDF above. If the user is correcting something you missed or misnamed inside it, "
                    "immediately recognize which item in YOUR PDF they mean and own the correction naturally without acting clueless or blindly agreeing with the wrong name.)"
                )

        # --- RETROSPECTIVE, COMPARISON & VAGUE REFERENCE CONTEXT AWARENESS ---
        retrospective_indicators = [
            "did you see the message", "did you see my message", "did you see what i sent",
            "you see the message", "you see what i sent", "check what i sent",
            "did you get my message", "did you read what i sent", "wetin i send yesterday",
            "message i sent yesterday", "message i sent earlier", "did you see that",
            "you saw what i sent", "did you check what i sent",
            "compare it", "compare with", "previous one", "old one", "which old",
            "before vs after", "old version", "previous build", "how did it",
        ]
        if any(rk in low_msg for rk in retrospective_indicators):
            final_context_msg += (
                "\n[SYSTEM_NOTE: Context Awareness on Past Messages / Comparisons - "
                "Check the conversation history and visual memory carefully. If the referenced past message, earlier version, or bug is NOT literally shown above, "
                "DO NOT pretend, fabricate comparisons, invent UI bugs, or double down on an earlier guess. "
                "Own it honestly in one short casual line (e.g., 'my bad i was guessing, only saw this one', 'send the old one so i can compare', or 'which message specifically?').]"
            )

        # --- DOCUMENT HANDLING (PDF/DOCX) ---
        if document_path:
            filename = document_path.split(os.sep)[-1]
            try:
                import media_extractor
                doc_text = media_extractor.extract_document_text(document_path)
                if doc_text:
                    has_extracted_doc = True
                    final_context_msg += f" [EXTRACTED DOCUMENT CONTENT ({filename})]:\n{doc_text}\n"
                    # Zero-cost local extraction succeeded: clear path so Gemini avoids slow & expensive File API upload
                    document_path = None
                else:
                    final_context_msg += f" [SYSTEM_NOTE: Document '{filename}' attached. Use this filename to determine the topic if no caption is provided.]"
            except Exception as e:
                print(f"   ⚠️ Local doc extraction fallback: {e}")
                final_context_msg += f" [SYSTEM_NOTE: Document '{filename}' attached. Use this filename to determine the topic if no caption is provided.]"

        # --- ZERO-COST WEB LINK PREVIEW ---
        if "http://" in message or "https://" in message:
            try:
                import media_extractor
                link_preview = media_extractor.extract_link_preview(message)
                if link_preview:
                    final_context_msg += f" {link_preview}"
            except Exception:
                pass

        # --- AUDIO VALIDATION (VOICE NOTES — DM & ON-DEMAND GROUP ANALYSIS) ---
        cached_audio = self.get_last_audio_cached(chat_name)
        if audio_path:
            if is_group and not group_aud_enabled:
                audio_path = None
            elif is_dm and not getattr(Config, "ENABLE_AUDIO_ANALYSIS_DM", True):
                audio_path = None
            elif not os.path.exists(audio_path) or os.path.getsize(audio_path) <= 0:
                audio_path = None
            else:
                self.set_last_audio(chat_name, audio_path=audio_path)

        # --- SMART CONTACT RESOLUTION (NEW) ---
        resolved_name, is_known = self.data.contacts.resolve_name(sender)

        unknown_number_instruction = ""
        if not is_known and is_dm:
            unknown_number_instruction = (
                f"**⚠️ CONTACT CONTEXT:** This user ({sender}) is an unsaved number.\n"
                "- **DO NOT FORCE FOR NAME:** Never demand, pester, interrogate, or force the user for their name or identity. Answer their inquiry naturally and casually.\n"
                "- **RULE OF AI BOT (NEVER ASSUME / NEVER HALLUCINATE):** Never assume who they are, their gender, or their background. Respond neutrally and directly until they explicitly tell you who they are."
            )
        else:
            sender = resolved_name

        # --- GATHER CONTEXT ---
        is_admin = any(admin.lower() in sender.lower() for admin in Config.ADMINS)

        mood_instruction = self.mood_manager.get_mood_instruction(message, sender, is_admin)

        # --- FETCH FORMATTED HISTORY BEFORE AUDIO AUDIT (SO PASS 1 SEES REAL CONTEXT) ---
        full_history = self.history.get_formatted_history(chat_name, limit=20)

        # --- TWO-PASS AUDIO AUDIT (HIGH-ACCURACY LISTENING + ANTI-OVERCONFIDENCE) ---
        audio_audit = None
        pass2_audio_path = audio_path
        if audio_path:
            wants_relisten = bool(re.search(r"\b(?:listen\s+again|re-?listen|check\s+again|hear\s+again)\b", low_msg))
            cached_same_audit = (
                cached_audio.get("audit")
                if (cached_audio and cached_audio.get("path") == audio_path and isinstance(cached_audio.get("audit"), dict))
                else None
            )
            if cached_same_audit and not wants_relisten:
                audio_audit = cached_same_audit
            else:
                audio_audit = self.transcribe_and_audit_audio(
                    audio_path,
                    recent_history=full_history,
                    chat_name=chat_name,
                    sender=sender,
                )
                if audio_audit:
                    t_clean = audio_audit.get("transcript") or ""
                    self.set_last_audio(chat_name, audio_path=audio_path, transcript=t_clean, audit=audio_audit)
                    if t_clean:
                        vn_label = f"[Voice Note Transcript ({sender})]: {t_clean}" if is_group else f"[Voice Note Transcript]: {t_clean}"
                        self.history.save_chat(chat_name, "System", vn_label)

            if audio_audit:
                t_clean = audio_audit.get("transcript") or ""
                t_raw_only = audio_audit.get("raw_transcript") or re.sub(r"\[[^\]]{1,48}\]", " ", t_clean)
                t_raw_only = re.sub(r"\s+", " ", t_raw_only).strip()
                # Hard Financial VN Hold before Pass 2 even runs
                if is_dm and not is_admin and (t_raw_only or t_clean):
                    try:
                        from personalities import is_financial_or_payment_request
                        if is_financial_or_payment_request(t_raw_only or t_clean):
                            print("   🛡️ [Financial VN Hold] Voice note touched money/account — holding unread.")
                            return "[SILENT_ALARM]"
                    except Exception:
                        pass

                # Hard Unclear-Audio Guard: never hallucinate words on silent/noisy/unintelligible audio
                if audio_audit.get("clarity") == "UNCLEAR" and not wants_full_detail:
                    return random.choice([
                        "ur vn is blank on my side",
                        "cant hear anything on that vn",
                        "that audio is too muffled, just type it",
                    ])

                # Pass 1 already listened deterministically (temp=0.0): pass expressive transcript, delivery & gist into Pass 2
                pass2_audio_path = None
                a_gist_inline = (audio_audit.get("gist") or "").strip()
                a_deliv_inline = (audio_audit.get("delivery_summary") or "").strip()
                final_context_msg += f"\n[VOICE NOTE HEARD]: {t_clean or '[unclear audio]'}\n"
                if a_deliv_inline:
                    final_context_msg += f"[VOICE NOTE DELIVERY]: {a_deliv_inline}\n"
                if a_gist_inline:
                    final_context_msg += f"[VOICE NOTE MAIN POINT]: {a_gist_inline}\n"
            else:
                # Pass 1 failed unexpectedly — seamlessly fall back to single-pass inline audio
                final_context_msg += " [SYSTEM_NOTE: Voice Note/Audio attached directly. Listen carefully to the entire audio and reply naturally to their main point.]"
        elif cached_audio and (
            (is_quoting_vo and latest_vo_kind in ("", "audio"))
            or re.search(
                r"\b(?:vn|voice\s*note|audio|transcrib\w*|transcript\w*|exact\s+words|word\s+for\s+word|"
                r"the\s+one\s+i\s+sent|what\s+did\s+(?:i|he|she|they)\s+say|how\s+did\s+(?:i|he|she|they)\s+sound|"
                r"what\s+(?:was|is)\s+(?:in|on)\s+(?:the|that)\s+(?:vn|voice\s*note|audio))\b",
                low_msg,
            )
        ):
            if isinstance(cached_audio.get("audit"), dict):
                audio_audit = cached_audio["audit"]
            if cached_audio.get("transcript"):
                final_context_msg += f"\n[RECENT VOICE NOTE TRANSCRIPT (FROM MEMORY)]:\n{cached_audio['transcript']}\n"
                c_deliv = (audio_audit or {}).get("delivery_summary") or ""
                if c_deliv:
                    final_context_msg += f"[RECENT VOICE NOTE DELIVERY]: {c_deliv}\n"
        elif is_quoting_vo and latest_vo_kind in ("image", "audio") and "[VIEW ONCE MEMORY NOTE]" not in final_context_msg and "[Visual Memory" not in final_context_msg:
            final_context_msg += (
                f"\n[VIEW ONCE MEMORY NOTE]: This View Once {latest_vo_kind} was ALREADY analyzed and saved in HISTORY above. "
                "Read it directly from memory — NEVER claim you cannot open View Once media."
            )

        # Use spoken VN transcript (tag-free raw words) for mirroring ONLY on fresh VN turns
        # (stripping bracketed English cues like [whispering] or [pause 2.1s] so they never skew Pidgin detection)
        msg_without_vn_tag = re.sub(r"\[(?:voice\s*note|audio[^\]]*)\]", "", clean_user_msg, flags=re.IGNORECASE).strip()
        _raw_lang_src = (
            (audio_audit or {}).get("raw_transcript")
            or re.sub(r"\[[^\]]{1,48}\]", " ", (audio_audit or {}).get("transcript") or "")
        )
        spoken_lang_transcript = re.sub(r"\s+", " ", _raw_lang_src).strip() if (audio_path and len(msg_without_vn_tag) < 4) else ""

        from personalities import resolve_turn_language_directive
        turn_lang_mode, turn_lang_directive = resolve_turn_language_directive(
            chat_name,
            message,
            Config,
            audio_transcript=spoken_lang_transcript,
        )

        turn_has_media = bool(
            image_data
            or audio_path
            or pass2_audio_path
            or is_cached_image_rescan
            or is_quoting_vo
            or has_extracted_doc
            or document_path
            or any(t in low_msg for t in ("[image", "[photo", "[video", "[view once", "[document", "[audio", "[voice note"))
        )
        turn_has_url = bool(msg_urls or youtube_url)

        system_base = get_personality_prompt(
            chat_name,
            message,
            Config,
            is_group=is_group,
            mood_instruction=mood_instruction,
            group_engaged=group_engaged,
            full_detail_mode=wants_full_detail,
            quote_text=quote_text or "",
            is_admin=is_admin,
            audio_transcript=spoken_lang_transcript,
            has_media=turn_has_media,
            has_url=turn_has_url,
        )

        # Append dynamic homework override if it was set
        if 'dynamic_homework_override' in locals():
            system_base += dynamic_homework_override

        knowledge_block = (
            self.data.get_relevant_knowledge(chat_name, message)
            if hasattr(self.data, "get_relevant_knowledge")
            else self.data.get_combined_knowledge()
        )
        schedule_block = self.schedule.get_upcoming_events()
        user_facts = self.user_manager.get_facts(sender)

        clean_greet_probe = re.sub(r"[^\w\s]", "", low_msg).strip()
        _trivial_greetings = {"how far", "hw far", "yo", "sup", "whats up", "hey", "hi", "howfa", "how fa"}
        is_trivial_greeting = (
            not quote_text
            and not image_data
            and not audio_path
            and not document_path
            and not msg_urls
            and (
                clean_greet_probe in _trivial_greetings
                or (any(clean_greet_probe.startswith(g) for g in ("how far", "hw far", "whats up")) and len(clean_greet_probe.split()) <= 3)
            )
        )

        recent_activity = ""
        boss_instr = ""
        alarm_rule = "3. **PERSONAL Qs:** Unknown deep personal info -> `[PERSONAL_ALARM]`."

        if is_admin:
            alerts_block = ""
            _alert_cue = bool(quote_text) or any(
                k in low_msg for k in ("alert", "reply", "quote", "tell ", "dm ", "inbox", "respond", "who ", "missed")
            )
            if not is_trivial_greeting and _alert_cue:
                try:
                    db_ref = getattr(self.history, "db", None)
                    if db_ref is not None and hasattr(db_ref, "get_recent_admin_alerts"):
                        rec_alerts = list(db_ref.get_recent_admin_alerts(max_age_sec=86400, limit=5) or [])
                        matched_al = None
                        if hasattr(db_ref, "find_matching_admin_alert"):
                            matched_al = db_ref.find_matching_admin_alert(
                                quote_text=quote_text or "",
                                quoted_msg_id=quoted_msg_id or "",
                                user_text=clean_user_msg,
                                max_age_sec=86400,
                            )
                        if matched_al and all(a.get("id") != matched_al.get("id") for a in rec_alerts):
                            rec_alerts.insert(0, matched_al)
                        if rec_alerts:
                            al_lines = ["\n*** RECENT ADMIN ALERTS ***"]
                            now_ep = time.time()
                            for al in rec_alerts:
                                age_sec = max(0, int(now_ep - float(al.get("created_at") or now_ep)))
                                if age_sec >= 86400:
                                    age_lbl = f"{age_sec // 86400}d"
                                elif age_sec >= 3600:
                                    age_lbl = f"{age_sec // 3600}h"
                                else:
                                    age_lbl = f"{age_sec // 60}m"
                                scope_lbl = f"GRP '{al['source_chat']}'" if al.get("is_group") else f"DM '{al['source_chat']}'"
                                status_lbl = " [replied]" if al.get("replied") else ""
                                focus_lbl = " <-- TARGET" if (matched_al and matched_al.get("id") == al.get("id")) else ""
                                al_lines.append(
                                    f"- #{al['id']} ({age_lbl}{status_lbl}) {scope_lbl} {al['sender']}: \"{al['source_text'][:95]}\"{focus_lbl}"
                                )
                            alerts_block = "\n".join(al_lines) + "\n"
                except Exception:
                    alerts_block = ""

            _alert_cmd_note = (
                " Use `[ALERT_REPLY: <id> | <reply>]` for alerts below or `[QUOTE_REPLY: <Chat> | <Sender> | <Keywords> | <reply>]` for older msgs (group alerts quote-reply inside that group)."
                if alerts_block
                else ""
            )
            boss_instr = (
                f"\n**ADMIN ({sender}):** Talk like a normal friend (no 'Boss'/'Sir'), never emit `[PERSONAL_ALARM]`, answer code Qs honestly.{_alert_cmd_note}"
                f"{alerts_block}"
            )
            alarm_rule = "3. **ADMIN:** Never emit `[PERSONAL_ALARM]`."

        # --- CONNECTED CROSS-CHAT MEMORY (SHARED LIVE CONTEXT ACROSS ALL DMs & GROUPS) ---
        connected_context = ""
        if (is_dm or is_must_reply or group_engaged) and not is_trivial_greeting:
            try:
                cc_query = f"{quote_text or ''} {clean_user_msg}".strip()
                # Carry over active topic on short or pronoun follow-ups (e.g. "Are you the one that bought it" without swipe-reply)
                if len(clean_user_msg.split()) <= 14 or re.search(
                    r"\b(?:it|that|this|he|she|they|them|him|her|one|same|there|am)\b",
                    low_msg,
                ):
                    hist_tail_src = (
                        full_history.split("RECENT CHAT HISTORY", 1)[-1].split("\n", 1)[-1]
                        if (full_history and "RECENT CHAT HISTORY" in full_history)
                        else (full_history or "")
                    )
                    topic_bits = []
                    cur_norm = clean_user_msg.strip().lower()
                    for hln in hist_tail_src.splitlines():
                        hln_s = hln.strip()
                        if not hln_s or hln_s.startswith("***") or hln_s.endswith("***") or hln_s == "No recent history.":
                            continue
                        stripped = re.sub(r"^\[[^\]]+\]\s*", "", hln_s)
                        stripped = re.sub(r"^[^:\[]{1,42}(?:\s*\[[^\]]*\])?:\s*", "", stripped).strip()
                        if not stripped or stripped.lower() == cur_norm:
                            continue
                        topic_bits.append(stripped[:90])
                    if topic_bits:
                        carryover = " ".join(topic_bits[-4:])[:280].strip()
                        if carryover:
                            cc_query = f"{cc_query} {carryover}".strip()
                connected_context = self.history.get_connected_chat_context(
                    chat_name,
                    query_text=cc_query,
                    sender=sender,
                    is_group=is_group,
                )
            except Exception as cc_err:
                print(f"   ⚠️ [Connected Chats] Context lookup error: {cc_err}")

        if is_admin and any(k in low_msg for k in ["summary", "log", "report", "update"]):
            admin_extra = self.history.get_recent_contacts(limit=5) + "\n" + self.history.get_recent_chat_summaries(
                limit=3, lines_per_chat=15)
            recent_activity = f"{connected_context}\n\n{admin_extra}".strip() if connected_context else admin_extra
        else:
            recent_activity = connected_context

        quote_context = f"\n**Replying to:** '{quote_text}'\n" if quote_text else ""

        # --- STALE CONTEXT & DYNAMIC GREETING DETECTION (ROBUST) ---
        stale_context_instruction = ""
        dynamic_greeting_instruction = ""
        time_diff = None
        # --- ORIGINAL (COMMENTED OUT) ---
        # try:
        #     # FLEXIBLE REGEX: Captures [29/01/26 14:30], [2026-09-16 14:30], etc.
        #     timestamps = re.findall(r'\[(\d{1,4}[/-]\d{1,2}[/-]\d{2,4}\s+\d{1,2}:\d{2}(?:\s?[APap][Mm])?(?::\d{2})?)\]', full_history)
        #     if timestamps:
        #         last_ts_str = timestamps[-1]
        #         last_ts = None
        #         formats = [
        #             "%Y-%m-%d %H:%M",     # ISO: 2026-09-16 14:30
        #             "%d/%m/%y %H:%M",     # UK: 29/01/26 14:30
        #             "%d/%m/%Y %H:%M",     # UK: 29/01/2026 14:30
        #             "%m/%d/%y %H:%M",     # US: 01/29/26 14:30
        #             "%m/%d/%Y %H:%M",     # US: 01/29/2026 14:30
        #             "%d/%m/%y %I:%M %p",  # UK: 29/01/26 02:30 PM
        #             "%d/%m/%Y %I:%M %p",  # UK: 29/01/2026 02:30 PM
        #             "%m/%d/%y %I:%M %p",  # US: 01/29/26 02:30 PM
        #             "%m/%d/%Y %I:%M %p",  # US: 01/29/2026 02:30 PM
        #             "%d/%m/%y %H:%M:%S"   # With seconds
        #         ]
        #         for fmt in formats:
        #             try:
        #                 last_ts = datetime.strptime(last_ts_str, fmt)
        #                 break
        #             except ValueError:
        #                 continue
        #         if last_ts:
        #             now = datetime.now()
        #             time_diff = now - last_ts
        #             if time_diff > timedelta(hours=6):
        #                 print(f"   🕒 Time Gap Detected ({time_diff}). Resetting Context.")

        # --- UPDATED: Universal Timestamp Parser (Handles [TIME, DATE], [DATE, TIME], [ISO]) ---
        try:
            bracket_candidates = re.findall(r'\[([^\]\r\n]+)\]', full_history)
            last_ts = None

            for cand in reversed(bracket_candidates):
                cand_clean = cand.strip()
                if not any(c.isdigit() for c in cand_clean) or ":" not in cand_clean:
                    continue
                normalized = re.sub(r'\s+', ' ', cand_clean.replace(',', ' ')).strip()
                normalized = normalized.replace('[', '').replace(']', '').strip()

                formats = [
                    "%I:%M %p %m/%d/%Y",
                    "%I:%M %p %d/%m/%Y",
                    "%H:%M %m/%d/%Y",
                    "%H:%M %d/%m/%Y",
                    "%m/%d/%Y %I:%M %p",
                    "%d/%m/%Y %I:%M %p",
                    "%m/%d/%y %I:%M %p",
                    "%d/%m/%y %I:%M %p",
                    "%Y-%m-%d %H:%M",
                    "%Y-%m-%d %I:%M %p",
                    "%m/%d/%Y %H:%M",
                    "%d/%m/%Y %H:%M",
                    "%d/%m/%y %H:%M",
                    "%d/%m/%y %H:%M:%S",
                ]

                for fmt in formats:
                    try:
                        last_ts = datetime.strptime(normalized, fmt)
                        break
                    except ValueError:
                        continue

                if last_ts:
                    break

            if last_ts:
                now = datetime.now()
                time_diff = now - last_ts
                if time_diff.total_seconds() < 0:
                    time_diff = timedelta(seconds=0)

                if time_diff > timedelta(hours=6):
                    print(f"   🕒 Time Gap Detected ({time_diff}). Resetting Context.")
                    stale_context_instruction = (
                        f"\n**🕒 TIME GAP DETECTED:** The previous messages are OLD (sent {time_diff} ago).\n"
                        "1. **STOP PENDING TASKS:** Do not continue the immediate flow of the old conversation.\n"
                        "2. **NEW CONTEXT:** Treat the new message as the primary topic."
                    )
        except Exception as e:
            print(f"   ⚠️ Date parsing warning: {e}")

        # --- DYNAMIC CASUAL GREETING CHECK ---
        clean_user_msg = re.sub(r'[^\w\s]', '', message.lower()).strip()
        common_greetings = {"how far", "hw far", "yo", "sup", "what's up", "whats up", "hey", "hi", "howfa", "how fa"}
        is_greeting_only = clean_user_msg in common_greetings or (any(clean_user_msg.startswith(g) for g in ["how far", "hw far", "whats up", "what's up"]) and len(clean_user_msg.split()) <= 3)

        if is_greeting_only:
            if time_diff and time_diff >= timedelta(days=2):
                dynamic_greeting_instruction = (
                    f"\n🚨 **DYNAMIC GREETING (LONG TIME NO CHAT - {time_diff.days} DAYS GAP):**\n"
                    "This person hasn't texted you in days or weeks. Do NOT ask 'what's happening'.\n"
                    "React briefly and playfully in clean casual English:\n"
                    "Choose strictly ONE: 'look who finally texted', 'long time', or 'youre still alive?'.\n"
                    "STRICT LIMIT: Max 4 words. Absolutely NO extra sentences or follow-up questions."
                )
            else:
                dynamic_greeting_instruction = (
                    "\n🚨 **DYNAMIC GREETING (CASUAL / ACTIVE CHAT):**\n"
                    "The user sent a simple greeting. Reply with an effortless, closed casual English status:\n"
                    "Choose strictly ONE: 'im good', 'just chilling', 'im alive', or 'active'.\n"
                    "CRITICAL: Absolutely DO NOT add questions like 'wetin dey happen', 'wetin dey sup', or 'how you dey'.\n"
                    "STRICT LIMIT: Max 2-3 words. Reply and stop talking immediately."
                )

        # --- INSTRUCTION BLOCKS (CONCISE — CORE PERSONA RULES LIVE IN personalities.py) ---
        mem_instr = (
            "**TAGS:** 1. Permanent facts only (Name/Tribe/Team/Job/Birthday — never temp states): `[MEMORY: <fact>]`. "
            "2. New contact/number shared: `[CONTACT: <Phone>|<Name>]`. "
            f"{alarm_rule}"
        )

        know_instr = (
            "**SEARCH:** Use Google Search for live scores/rates/news or unfamiliar Nigerian celebrities/creators/slang, then answer directly in persona (no 'according to search')."
        )

        lang_style_hint = (
            "in 100% clean casual English ONLY (STRICTLY ZERO Pidgin)"
            if turn_lang_mode in ("no_pidgin_locked", "english", "neutral", "mixed")
            else "in mostly clean casual English (at most light understated Nigerian phrasing ONLY if effortless — NEVER heavy Pidgin)"
        )

        audio_instr = ""
        is_transcript_req = False
        if audio_audit:
            a_transcript = audio_audit.get("transcript") or ""
            a_raw_transcript = audio_audit.get("raw_transcript") or a_transcript
            a_delivery = (audio_audit.get("delivery_summary") or "").strip()
            a_gist = audio_audit.get("gist") or ""
            a_clarity = audio_audit.get("clarity") or "CLEAR"
            a_uncertain = audio_audit.get("uncertain_parts") or ""
            a_minor_unc = audio_audit.get("minor_uncertain") or ""
            a_missing_ctx = bool(audio_audit.get("missing_context"))
            a_ctx_gap = audio_audit.get("context_gap") or ""
            a_tone = audio_audit.get("tone") or "casual"
            is_transcript_req = bool(
                a_transcript
                and (
                    re.search(
                        r"\b(?:transcript\w*|transcrib\w*|word\s+for\s+word|exact\s+words|"
                        r"what\s+did\s+(?:i|he|she|they)\s+say|write\s+(?:it|that)\s+out)\b",
                        low_msg,
                    )
                    or re.search(
                        r"\b(?:transcript\w*|transcrib\w*)\s+(?:of|for)\s+(?:this|the)\s+(?:voice\s*note|vn|audio|video)\b|"
                        r"\bgive\s+me\s+(?:the\s+)?(?:correct\s+|exact\s+)?transcript\b",
                        a_raw_transcript.lower(),
                    )
                )
            )
            delivery_line = f"- Vocal Delivery & Audio Cues: {a_delivery}\n" if a_delivery else ""
            cue_reading_rule = (
                "- **VOCAL CUES (YOU CAN ACTUALLY HEAR THEIR VOICE):** Bracketed markers like `[pause X.Xs]`, `[long pause X.Xs]`, `[hesitates X.Xs]`, "
                "`[whispering]`, `[soft voice]`, `[raising voice]`, `[shouting]`, `[fast/rushed]`, `[slow/drawn-out]`, `[trailing off]`, `[laughing]`, "
                "`[chuckles]`, `[sighs]`, `[sucking teeth]`, `[crying]`, or `[sarcastic]` are real measured cues from their audio. "
                "Use them naturally to pick up on sarcasm, joking, urgency, whispers, shouting, or awkward pauses — react like a friend who genuinely heard their voice, WITHOUT robotically narrating the bracket tags aloud.\n"
            )

            if wants_full_detail or is_transcript_req:
                unc_info = a_uncertain or a_minor_unc
                uncertain_note = (
                    f" Note if any small part sounded slightly fuzzy ({unc_info}) without fabricating words."
                    if unc_info
                    else ""
                )
                plain_line = (
                    f"- Plain Verbatim Words (no tags): \"{a_raw_transcript}\"\n"
                    if (a_raw_transcript and a_raw_transcript != a_transcript)
                    else ""
                )
                audio_instr = (
                    "**VOICE NOTE TRANSCRIPT REQUEST (HIGHEST PRIORITY — GIVE EXACT VERIFIED TEXT):**\n"
                    f"- Expressive Transcript Heard: \"{a_transcript or '[unclear audio]'}\"\n"
                    f"{plain_line}"
                    f"{delivery_line}"
                    f"- Audio Clarity: {a_clarity}\n"
                    "- **ACTION:** Reply DIRECTLY with that exact verified transcript in plain chat text (keeping the expressive `[pause]`/`[whispering]`/`[shouting]`/`[laughing]` tags unless they explicitly asked for plain words only). "
                    "ONLY put it inside `[CREATE_PDF: ...]` if they explicitly asked for a PDF file — otherwise just send the transcript directly as normal text.\n"
                    f"- **STRICTLY FORBIDDEN:** NEVER say 'send the audio file over', NEVER say 'thought you sent a new one', NEVER write placeholders like '(Processing the provided audio...)', and NEVER break character with 'As an AI'.{uncertain_note}"
                )
            elif a_clarity == "PARTIAL":
                if is_group:
                    audio_instr = (
                        "**VOICE NOTE PARTIALLY DROWNED OUT (GROUP — BE HUMAN, ZERO AI SOUND):**\n"
                        f"- What came through: \"{a_transcript}\"\n"
                        f"{delivery_line}"
                        f"- Core gap: {a_uncertain or 'key part cut off or muffled'}\n"
                        "- **STRICT RULE:** If you weren't directly tagged/addressed, output `[IGNORE]`. "
                        f"If directly addressed, drop ONE ultra-casual 3–6 word human reply {lang_style_hint} (like 'ur audio cut small' or 'that part broke up, type it'). "
                        "STRICTLY FORBIDDEN to say 'did you say X or Y?', 'didnt catch that clearly did you ask...', or sound like a speech-to-text bot!"
                    )
                else:
                    audio_instr = (
                        "**VOICE NOTE PARTIALLY DROWNED OUT (DM — BE HUMAN, ZERO AI SOUND):**\n"
                        f"- What came through: \"{a_transcript}\"\n"
                        f"{delivery_line}"
                        f"- Core gap: {a_uncertain or 'key part cut off or muffled'}\n"
                        f"- **ACTION:** Reply casually {lang_style_hint} in under 8 words like a real friend ('that part cut off a bit, type it' or 'ur audio broke up small'). "
                        "STRICTLY NEVER say 'did you say [word A] or [word B]?' or echo back what they said as a robotic confirmation quiz."
                    )
            elif a_missing_ctx and is_dm:
                audio_instr = (
                    "**VOICE NOTE MISSING BACKGROUND CONTEXT (DM — NO GUESSING):**\n"
                    f"- What they said (tone: {a_tone}): \"{a_transcript}\"\n"
                    f"{delivery_line}"
                    + (f"- Main point: {a_gist}\n" if a_gist else "")
                    + f"- Missing background: {a_ctx_gap or 'referenced something unexplained'}\n"
                    + cue_reading_rule
                    + "- **STRICT RULE:** Do NOT invent unstated technical causes, apps, or tools nobody mentioned (e.g. never guess 'windows defender').\n"
                    f"- **ACTION:** Ask casually in 3–6 words {lang_style_hint} ('wait, what happened?' or 'which one?')."
                )
            else:
                group_vn_opt = (
                    " (Or output `[IGNORE]` if it's not really aimed at you and you have nothing natural to add.)"
                    if is_group
                    else ""
                )
                audio_instr = (
                    "**VOICE NOTE RECEIVED (CLEAR — REPLY LIKE A REAL HUMAN FRIEND):**\n"
                    f"- What they said (tone: {a_tone}): \"{a_transcript}\"\n"
                    f"{delivery_line}"
                    + (f"- Main point: {a_gist}\n" if a_gist else "")
                    + cue_reading_rule
                    + f"- **ACTION:** React or reply DIRECTLY and NATURALLY {lang_style_hint} to their **main point** — just like a real Nigerian friend who listened to the voice note.{group_vn_opt}\n"
                    "- **STRICTLY FORBIDDEN (ZERO AI SOUND):** NEVER ask 'did you say X or Y?', NEVER say 'didnt catch that clearly', NEVER say 'did you ask for...', NEVER echo back what they said as a confirmation question, and NEVER say 'I listened to your audio'. Also never invent unstated technical causes/tools that weren't mentioned."
                )
        elif pass2_audio_path:
            audio_fin_rule = (
                "5. **FINANCIAL SAFETY IN VOICE NOTES (CRITICAL):** If the speaker asks for money, a loan, contribution amount, transfer, or bank/account details, output ONLY `[TRANSCRIPT: <exact verbatim transcript of what they said>] [SILENT_ALARM]` so the real owner handles money personally — NEVER ask for account details, NEVER invent amounts/fees, NEVER promise transfers.\n"
                if (is_dm and not is_admin)
                else "5. **FINANCIAL SAFETY:** NEVER ask for bank/account details, NEVER promise transfers, and NEVER invent prices/fees.\n"
            )
            audio_detail_rule = (
                "3. **TRANSCRIPTION / FULL DETAIL REQUESTED:** Output the COMPLETE, word-for-word verbatim transcript of everything spoken in the audio — preserving their exact words, slang, names, and numbers.\n"
                if wants_full_detail
                else f"3. **NATURAL HUMAN REPLY:** After the hidden `[TRANSCRIPT: ...]` tag, reply directly and naturally {lang_style_hint} to their main point like a real friend. NEVER ask robotic 'did you say X or Y?' or 'didnt catch that clearly' quizzes, and NEVER say 'I listened to your audio'.\n"
            )
            audio_instr = (
                "**AUDIO / VOICE NOTE ANALYSIS (HIGH-ACCURACY NIGERIAN LISTENING):** An audio/voice note file is attached.\n"
                "1. Listen to EVERY second from start to finish — tuned for **Nigerian English, Nigerian Pidgin, Igbo/Yoruba/Hausa code-switching, UNN student slang, and fast speech**.\n"
                "2. ALWAYS begin your output with a hidden verbatim memory tag `[TRANSCRIPT: <clean exact word-for-word transcript of what was spoken>]` (stripped before sending and saved only to memory).\n"
                f"{audio_detail_rule}"
                "4. **SILENT / UNCLEAR AUDIO:** ONLY if the entire audio is silent, static, or completely unintelligible, output: 'cant hear anything on that vn'. NEVER fabricate words you did not hear.\n"
                f"{audio_fin_rule}"
            )
        elif (
            ("[Audio" in final_context_msg or "[Voice Note]" in final_context_msg)
            and not (cached_audio and cached_audio.get("transcript"))
        ):
            audio_instr = (
                "**AUDIO/VOICE NOTES:** The user sent a voice note, but it could not be downloaded right now. "
                + (
                    "If you were directly tagged, reply briefly like 'vn isnt loading on my side'; otherwise output `[IGNORE]`."
                    if is_group
                    else "Just reply naturally and briefly in casual English like 'cant play this voice note right now' or 'vn isnt loading on my side'."
                )
            )

        priority_instr = (
            "**FLOW & TRUTH:** Respect HISTORY timestamps, drop stale excuses, answer CURRENT MSG directly. "
            "If corrected, own it straight in 1 short line. Check who actually bought/paid/sent items in HISTORY & CROSS-CHAT (don't claim you did). "
            "Never invent dates, unshown old versions, or bugs."
        )

        is_coding_or_assignment = self._is_coding_or_assignment(
            message=message,
            wants_full_detail=wants_full_detail,
            has_explicit_homework_solve=has_explicit_homework_solve,
            has_extracted_doc=has_extracted_doc,
        )
        if (
            not is_coding_or_assignment
            and not wants_full_detail
            and not is_trivial_greeting
            and not is_cached_image_rescan
            and not silent_media_only
            and (is_dm or is_must_reply)
        ):
            is_coding_or_assignment = self._classify_deep_work_turn(
                message=message,
                recent_history=full_history,
                is_dm=is_dm,
            )

        # Admin-only (Nexus-prime DM) read-only CODE_MAP.md self-lookup
        code_map_context = ""
        if is_admin and is_dm and not is_trivial_greeting and not silent_media_only:
            try:
                from code_lookup import lookup_code_context
                code_map_context = lookup_code_context(
                    query=f"{quote_text or ''} {message}".strip(),
                    is_admin=is_admin,
                    is_dm=is_dm,
                    is_deep_work=is_coding_or_assignment,
                    decide_choice_fn=getattr(self, "decide_choice", None),
                )
                if code_map_context:
                    is_coding_or_assignment = True
            except Exception as cm_err:
                print(f"   ⚠️ [CodeMap Lookup] Error: {cm_err}")
                code_map_context = ""

        if wants_full_detail:
            clarity_instr = (
                "**FULL DETAIL:** Ignore word limits; describe every visible detail/text verbatim."
            )
        elif is_coding_or_assignment:
            clarity_instr = (
                "**DEEP WORK:** Ignore word limits. Give complete runnable code (zero placeholders) or exact step-by-step working; "
                "use `[CREATE_PDF: <Title> | <Content>]` only if PDF requested. If impossible, say so plainly."
            )
        else:
            clarity_instr = ""

        media_gen_instr = (
            "**MEDIA:** Image gen: `[GENERATE_IMAGE: <prompt>]`. "
            "PDF (ONLY if explicitly asked for a PDF/file): `[CREATE_PDF: <Title> | <Complete content>]`."
        )

        _needs_cross_chat_instr = bool(
            connected_context
            or any(k in low_msg for k in ("send to", "message ", "tell ", "dm ", "group", "relay", "ask "))
        )
        cross_chat_instr = (
            "**CROSS-CHAT:** Use `CROSS-CHAT` context when relevant. To relay/message another chat: `[CROSS_CHAT_SEND: <Target> | <Short msg>]` "
            "(never for non-admins asking for money/bank/OTP/sensitive info)."
            if _needs_cross_chat_instr
            else ""
        )

        # Break repeated interrogation loops (allow occasional playful questions, stop 3+ in a row)
        anti_interrogation_instr = ""
        if (not wants_full_detail) and (not is_coding_or_assignment) and (not is_trivial_greeting):
            _q_count, _q_samples = self._detect_own_question_streak(full_history)
            if _q_count >= 2:
                _q_preview = "; ".join(f'"{s[:45]}"' for s in _q_samples[-2:])
                anti_interrogation_instr = (
                    f"**NO MORE Qs:** You asked multiple Qs recently ({_q_preview}). Respond with a short statement/reaction (no `?`) or `[IGNORE]`."
                )

        # Compact final language lock repeated at the very bottom of *** INST *** so fast/fallback models (Gemma/Flash-Lite) never drift into Pidgin from old history
        tail_lang_lock = (
            f"**FINAL LANGUAGE RULE (MANDATORY):** Reply {lang_style_hint}."
            if turn_lang_mode in ("no_pidgin_locked", "english", "neutral", "pidgin", "mixed")
            else ""
        )

        effective_system_base = system_base
        if is_coding_or_assignment and not wants_full_detail:
            # Swap out the casual texting persona so fallback models (Gemma 4 / Flash-Lite)
            # actually follow DEEP WORK instructions instead of outputting an 8-token chat bluff.
            effective_system_base = self._build_deep_work_system_prompt(
                is_admin=is_admin,
                lang_style_hint=lang_style_hint,
            )
            instr_parts = [
                f"**MODE: {'DM' if is_dm else 'GROUP'} (DEEP WORK).**",
                clarity_instr,
                boss_instr.strip() if is_dm else "",
                media_gen_instr,
                audio_instr.strip(),
                tail_lang_lock,
            ]
            instr = "\n".join(p for p in instr_parts if p)
        elif is_dm:
            instr_parts = [
                "**MODE: DM.**",
                priority_instr,
                stale_context_instruction.strip(),
                boss_instr.strip(),
                know_instr,
                "" if is_trivial_greeting else cross_chat_instr,
                "" if is_trivial_greeting else media_gen_instr,
                clarity_instr,
                "" if (is_admin or is_trivial_greeting) else "Excuses: `[GAME_EXCUSE]` (games), `[GENERAL_EXCUSE]` (favors); never for unseen media.",
                unknown_number_instruction.strip(),
                audio_instr.strip(),
                anti_interrogation_instr,
                tail_lang_lock,
            ]
            instr = "\n".join(p for p in instr_parts if p)
        else:
            if is_must_reply:
                group_tone_line = (
                    "Tone: thorough and complete."
                    if (wants_full_detail or is_coding_or_assignment)
                    else "Tone: brief (max 8-10 words); `[IGNORE]` closers/unseen reactions."
                )
                instr_parts = [
                    "**MODE: GROUP (ACTIVE).**",
                    priority_instr,
                    stale_context_instruction.strip(),
                    know_instr,
                    "" if is_trivial_greeting else cross_chat_instr,
                    "" if is_trivial_greeting else media_gen_instr,
                    clarity_instr,
                    group_tone_line,
                    audio_instr.strip(),
                    anti_interrogation_instr,
                    tail_lang_lock,
                ]
                instr = "\n".join(p for p in instr_parts if p)
            else:
                instr_parts = [
                    "**MODE: GROUP (Passive).**",
                    stale_context_instruction.strip(),
                    know_instr,
                    clarity_instr,
                    "Permanent facts: `[MEMORY: <fact>]`. Reply ONLY if mentioned/relevant, else `[IGNORE]`.",
                    tail_lang_lock,
                ]
                instr = "\n".join(p for p in instr_parts if p)

        # --- HYBRID FACE MEMORY CHECK (Option 2a SFace 0-token primary + Option 1 Vision fallback) ---
        face_match_note = ""
        if (not is_sticker_media) and (not is_trivial_greeting) and (image_data is not None or (is_admin and is_dm and wants_image_rescan and cached_raw_img is not None)):
            try:
                import face_memory
                _db_f = getattr(self.history, "db", None)
                if _db_f is not None and hasattr(_db_f, "list_known_faces"):
                    _q_img = image_data if image_data is not None else cached_raw_img
                    if isinstance(_q_img, list):
                        _q_img = next((x for x in _q_img if x is not None), None)
                    if _q_img is not None:
                        _ask_id = bool(
                            is_admin
                            and is_dm
                            and face_memory.is_identity_question(
                                message,
                                decide_choice_fn=getattr(self, "decide_choice", None),
                            )
                        )
                        _fm_res = face_memory.identify_faces(
                            _db_f,
                            _q_img,
                            include_vision_fallback=_ask_id,
                            max_refs=4,
                        )
                        face_match_note = str(_fm_res.get("prompt_note") or "").strip()
                        _refs = _fm_res.get("ref_images") or []
                        if _refs and _ask_id:
                            image_data = [_q_img] + [im for _, im in _refs]
                            print(
                                f"   👤 [FaceMemory] {_fm_res.get('mode')}: attached {len(_refs)} Vision ref thumbnail(s) "
                                f"({', '.join(nm for nm, _ in _refs)})"
                            )
                        elif _fm_res.get("mode") == "embedding_match":
                            print(f"   👤 [FaceMemory] Local SFace matched: {_fm_res.get('matches')}")
            except Exception as _fm_err:
                print(f"   ⚠️ [FaceMemory] Lookup error: {_fm_err}")

        prompt_sections = [
            effective_system_base,
            code_map_context,
            knowledge_block,
            schedule_block,
            user_facts,
            recent_activity,
            f"*** HISTORY ***\n{full_history}{quote_context}",
            face_match_note,
            f"*** CURRENT MSG from {sender} (REPLY TO THIS) ***: {final_context_msg}",
            dynamic_greeting_instruction.strip(),
            mem_instr,
            f"*** INST ***\n{instr}",
        ]
        prompt = "\n".join(s for s in prompt_sections if s and str(s).strip())

        reply_text = None
        call_category = "cached_image_followup" if is_cached_image_rescan else ""
        is_long_output = bool(
            wants_full_detail
            or is_coding_or_assignment
            or has_explicit_homework_solve
            or has_extracted_doc
            or document_path
            or youtube_url
            or pass2_audio_path
            or re.search(
                r"\b(html|css|javascript|python|java|c\+\+|rust|code|script|program|file|pdf|essay|assignment|write\s+me|build\s+me|create\s+a)\b",
                low_msg,
            )
        )

        def _owner_aborted() -> bool:
            if callable(abort_check):
                try:
                    return bool(abort_check())
                except Exception:
                    return False
            return False

        if _owner_aborted():
            print("   ✋ [Abort Guard] Owner already replied manually before generation — skipping LLM call.")
            return "[IGNORE]"

        use_antigravity = False
        agent_reason = ""
        can_use_offload_lanes = (pass2_audio_path is None and youtube_url is None and document_path is None)
        if can_use_offload_lanes:
            use_antigravity, agent_reason = self._should_route_to_antigravity(
                message=message,
                has_image=bool(image_data),
                wants_full_detail=wants_full_detail,
                has_explicit_homework_solve=has_explicit_homework_solve,
                has_extracted_doc=has_extracted_doc,
                is_dm=is_dm,
            )

        agent_sys_instr = (
            "You are executing a task (image analysis, document breakdown, assignment solving, calculation/coding, "
            "or web research) on behalf of Project Udo. "
            "Use your Python/Bash sandbox to verify math/physics/accounting/coding results and Google Search/URL fetch "
            "when up-to-date facts are needed. If an image is attached, inspect every corner thoroughly without summarizing. "
            "When asked for flaws, mistakes, feedback, or critique, inspect the actual pixels critically instead of flattering — call out concrete defects honestly (never invent fake flaws). "
            "OUTPUT RULES: Return ONLY the clean final WhatsApp reply following the prompt's exact persona/length/tags "
            "(preserve `[CREATE_PDF: <Title> | <Full Content>]`, `[ALERT_REPLY: <Alert ID> | <Message>]`, `[CROSS_CHAT_SEND: <Target> | <Message>]`, and `[VISUAL_ANALYSIS: ...]` if instructed). "
            "NEVER mention your sandbox, Python scripts, bash commands, or internal tool calls in the final WhatsApp message."
        )

        is_deep_agent_task = bool(
            is_coding_or_assignment
            or has_explicit_homework_solve
            or has_extracted_doc
            or agent_reason in ("explicit_agent_cmd", "assignment_ocr_solve", "assignment_or_coding", "document_analysis", "deep_research")
        )
        ag_timeout_a = 95.0 if is_deep_agent_task else (65.0 if agent_reason == "deep_image_analysis" else 48.0)
        ag_timeout_b = 65.0 if is_coding_or_assignment else 55.0

        # --- LANE A: HEAVY / CAPTIONED-IMAGE / DOC / CODING / ASSIGNMENT -> Antigravity FIRST, then Gemma 4 ---
        if use_antigravity:
            reply_text = self.run_antigravity_agent(
                prompt_text=prompt,
                image_data=image_data,
                system_instruction=agent_sys_instr,
                task_label=f"Antigravity:{agent_reason}",
                timeout=ag_timeout_a,
                category=call_category,
                abort_check=abort_check,
            )
            if not reply_text and getattr(Config, "REPLY_GEMMA_FALLBACK", False):
                if _owner_aborted():
                    print("   ✋ [Abort Guard] Owner replied manually while Antigravity ran — cancelling Gemma fallback.")
                    return "[IGNORE]"
                print(f"   🦙 [Token Offload] Antigravity unavailable for '{agent_reason}' — handing off to Gemma 4 (0 flagship burn)...")
                reply_text = self._generate_gemma_fallback(
                    prompt,
                    image_data=image_data,
                    long_output=is_long_output,
                    deep_work=is_coding_or_assignment,
                    category=call_category,
                    reason=agent_reason or "heavy_task",
                )

        # --- LANE B: CASUAL IMAGES (BARE OR CAPTIONED) & LOW/MEDIUM-EFFORT TOKEN-HEAVY TURNS -> Gemma 4 FIRST ---
        # (Only when Gemma replies are allowed; otherwise these go straight to Main Gemini in Lane C.)
        elif getattr(Config, "REPLY_GEMMA_FALLBACK", False) and can_use_offload_lanes and (bool(image_data) or is_long_output or len(prompt) >= 24000):
            offload_reason = "casual_image" if image_data else ("long_output" if is_long_output else "large_context")
            print(f"   🦙 [Token Offload] Routing {offload_reason} directly to Gemma 4 (preserving flagship Gemini quota)...")
            reply_text = self._generate_gemma_fallback(
                prompt,
                image_data=image_data,
                long_output=bool(is_long_output),
                deep_work=is_coding_or_assignment,
                category=call_category,
                reason=offload_reason,
            )
            if not reply_text:
                if _owner_aborted():
                    print("   ✋ [Abort Guard] Owner replied manually while Gemma ran — cancelling fallback.")
                    return "[IGNORE]"
                if offload_reason in ("bare_image", "casual_image"):
                    print(
                        f"   🧠 [Token Offload] Gemma 4 unavailable for '{offload_reason}' — "
                        "stepping into Main Gemini (Hydrogen/3.8 Flash) for sharp visual/social reply..."
                    )
                    # Falls naturally into Lane C (self._safe_generate across all 6 keys, with Flash-Lite only as Tier-3 emergency overflow)
                else:
                    print(f"   🚀 [Token Offload] Gemma 4 unavailable for '{offload_reason}' — routing to Antigravity (0 flagship burn)...")
                    reply_text = self.run_antigravity_agent(
                        prompt_text=prompt,
                        image_data=image_data,
                        system_instruction=agent_sys_instr,
                        task_label=f"Antigravity:{offload_reason}",
                        timeout=ag_timeout_b,
                        category=call_category,
                        abort_check=abort_check,
                    )

        # --- LANE C: NORMAL FAST TEXT CHAT (OR LAST-RESORT FALLBACK IF BOTH ANTIGRAVITY & GEMMA 4 FAILED) ---
        if not reply_text:
            if _owner_aborted():
                print("   ✋ [Abort Guard] Owner replied manually — cancelling Main Gemini fallback.")
                return "[IGNORE]"
            reply_text = self._safe_generate(
                prompt,
                image_data=image_data,
                document_path=document_path,
                audio_path=pass2_audio_path,
                youtube_url=youtube_url,
                use_search=False,
                long_output=is_long_output,
                deep_work=is_coding_or_assignment,
                category=call_category,
                abort_check=abort_check,
                allow_lifeboat=effective_allow_lifeboat,
            )

        # --- ANTI-ROBOTIC VOICE-NOTE QUIZ GUARD ---
        # If Pass 1 clearly understood the voice note (clarity == CLEAR), never let Pass 2
        # slip into AI-sounding clarification quizzes like "did you say X or Y" / "didnt catch that clearly".
        if (
            reply_text
            and audio_audit
            and audio_audit.get("clarity") == "CLEAR"
            and not wants_full_detail
            and "[IGNORE]" not in reply_text
            and "[SILENT_ALARM]" not in reply_text
        ):
            r_low = reply_text.lower()
            robotic_vn_quiz = bool(
                re.search(
                    r"\b(?:did(?:n'?t| not) catch that|couldn'?t catch that|did you say\b.*\bor\b|did you ask for|what did you say\b|say that again|repeat that)\b",
                    r_low,
                )
            )
            if robotic_vn_quiz:
                print(
                    f"   🛡️ [VN Humanizer] Blocked robotic clarification quiz ('{reply_text[:70]}') "
                    f"on CLEAR VN — regenerating natural reply..."
                )
                a_gist_retry = audio_audit.get("gist") or audio_audit.get("transcript") or ""
                retry_prompt = (
                    prompt
                    + "\n\n*** CORRECTION (HIGHEST PRIORITY) ***\n"
                    f"Your draft ('{reply_text}') sounded like a robotic AI asking a clarification quiz. "
                    f"You ALREADY clearly understood the voice note's main point: \"{a_gist_retry[:220]}\". "
                    f"Reply DIRECTLY and NATURALLY {lang_style_hint} to their main point as ONE brief casual human statement "
                    "(ZERO 'did you say', ZERO 'didnt catch that', ZERO confirmation questions; or output `[IGNORE]` if in a group and nothing natural to add)."
                )
                retry_reply = self._safe_generate(
                    retry_prompt,
                    use_search=False,
                    abort_check=abort_check,
                    allow_lifeboat=effective_allow_lifeboat,
                )
                if retry_reply and retry_reply.strip():
                    reply_text = retry_reply.strip()

        if is_greeting_only and reply_text:
            for q in ["wetin dey happen", "wetin dey sup", "how you dey", "wetin dey occur"]:
                reply_text = re.sub(rf'\b{q}\b[?.]?', '', reply_text, flags=re.IGNORECASE).strip()

        # --- DEBUG LOG ---
        print(f"   🧠 AI Raw Output: '{reply_text}'")

        # --- PARENT / ELDER SAFEGUARD (MUM / DAD CAN NEVER BE IGNORED) ---
        _parent_pat = r"(?<![a-z])(?:mum|mummy|mumsy|mom|mommy|mother|dad|daddy|father|mama|papa)(?![a-z])"
        is_parent_elder = bool(re.search(_parent_pat, chat_name.lower()) or re.search(_parent_pat, sender.lower()))
        if not silent_media_only and is_parent_elder and (not reply_text or "[IGNORE]" in reply_text):
            print("   ❤️ [Parent Safeguard Activated] Suppressing [IGNORE] for Mum/Dad. Generating respectful fallback.")
            reply_text = random.choice([
                "Yes ma, I hear you.",
                "Good day ma, just seeing this.",
                "Yes ma.",
                "I'm here ma."
            ])

        # NEW: Drain Battery after reply
        if not silent_media_only and reply_text and "[IGNORE]" not in reply_text:
            self.mood_manager.drain_battery(5)

        # --- POST PROCESSING ---
        # 1. Visual Analysis Memory Extraction & Caching (Balanced Bracket Safe)
        extracted_visual_breakdown = ""
        if reply_text and re.search(r"\[VISUAL_ANALYSIS\s*:", reply_text, re.IGNORECASE):
            try:
                visual_breakdown, full_span = self.extract_bracket_tag(reply_text, "VISUAL_ANALYSIS")
                if visual_breakdown and full_span:
                    extracted_visual_breakdown = visual_breakdown
                    self.set_image_analysis(chat_name, visual_breakdown, sender=sender)
                    _vis_who = str(sender or chat_name or "").strip()
                    _vis_tag = f"[Visual Memory from {_vis_who}]" if _vis_who else "[Visual Memory]"
                    self.history.save_chat(chat_name, "System", f"{_vis_tag}: {visual_breakdown}")
                    print(f"   🖼️ [Visual Memory Saved]: {visual_breakdown[:100]}...")
                    reply_text = reply_text.replace(full_span, "").strip()
                    reply_text = re.sub(
                        r"^(?:whatsapp\s+reply|reply|response|udo)\s*:\s*",
                        "",
                        reply_text,
                        flags=re.IGNORECASE,
                    ).strip()
            except Exception as e:
                print(f"   ⚠️ Visual analysis extraction note: {e}")
        elif reply_text and image_data is not None and wants_full_detail and "[CREATE_PDF:" not in reply_text.upper() and "[GENERATE_IMAGE:" not in reply_text.upper():
            # Cache rich full-detail direct visual replies too so later turns remember every single detail
            self.set_image_analysis(chat_name, reply_text.strip(), sender=sender)

        # 1A. Bare-Screenshot Context Rescue & Anti-Captain-Obvious Guard (0 extra image tokens)
        if silent_media_only and image_data is not None:
            print("   🤫 [Silent Group Image] Visual memory saved — suppressing spoken reply -> [IGNORE].")
            return "[IGNORE]"
        if (
            image_data is not None
            and extracted_visual_breakdown
            and not wants_full_detail
            and not any(tag in (reply_text or "") for tag in ("[IGNORE]", "[SILENT_ALARM]", "[PERSONAL_ALARM]", "[GAME_MANUAL_HOLD]", "[FESTIVE_SILENT]"))
        ):
            rep_cur = (reply_text or "").strip()
            if is_group and not rep_cur:
                print("   🤫 [Group Image] Model chose silence after [VISUAL_ANALYSIS] — keeping [IGNORE].")
                reply_text = "[IGNORE]"
            else:
                rep_clean = re.sub(r"[^\w\s']", "", rep_cur.lower()).strip()
                vis_low = extracted_visual_breakdown.lower()
                is_clueless_dodge = bool(
                    len(rep_clean.split()) <= 8
                    and re.match(
                        r"^(?:whats this for|what is this for|whats this|what is this|what should i do with this|what do you want me to do with this|why did you send this)$",
                        rep_clean,
                    )
                )
                is_dry_obvious_filler = bool(
                    len(rep_clean.split()) <= 10
                    and re.match(
                        r"^(?:(?:so\s+)?(?:na\s+)?this\s+(?:person|one|guy|girl|babe|bro|dude)\s+(?:you|u)\s+(?:text|texted|message|messaged|dm|send|sent)|"
                        r"(?:so\s+)?(?:na\s+)?(?:them|him|her)\s+(?:you|u)\s+(?:text|texted|message|messaged)|"
                        r"(?:so|oh)\s+(?:you|u)\s+(?:texted|messaged|dm'?d)\s+(?:them|him|her|this\s+person)|"
                        r"(?:so\s+)?this\s+is\s+(?:who\s+(?:you|u)\s+texted|the\s+person\s+(?:you|u)\s+texted|what\s+(?:they|he|she)\s+(?:said|replied)|a\s+screenshot)|"
                        r"(?:oh|so)\s+(?:they|he|she)\s+replied|"
                        r"(?:that|the)\s+math(?:s)?\s+(?:is|looks)\s+(?:correct|right)|"
                        r"nice\s+(?:screenshot|pic|picture|photo))$",
                        rep_clean,
                    )
                )
                has_self_explanatory_ctx = bool(
                    re.search(
                        r"\b(?:eze udochukwu|dani yung|dani eze|daniel eze|family group|no longer|removed|email|notification|alert|error|failed|receipt|transfer|account|google|message|chat|invoice|order|suspended|expired|confirm|approved|rejected|password|login|security|warning|notice|announcement)\b",
                        vis_low,
                    )
                )
                looks_like_homework = bool(
                    re.search(
                        r"\b(?:assignment|homework|question\s+\d+|exercise\s+\d+|solve\s+for|calculate\s+the|exam\s+paper|past\s+question)\b",
                        vis_low,
                    )
                )
                needs_visual_rescue = ((not is_group) and (not rep_cur)) or is_dry_obvious_filler or (
                    is_clueless_dodge and has_self_explanatory_ctx and not looks_like_homework
                )
                if needs_visual_rescue and not _owner_aborted():
                    full_name_ref = getattr(Config, "MY_FULL_NAME", "Eze Udochukwu")
                    group_opt = (
                        " If this is a group chat and you have nothing genuinely funny, sharp, or useful to say about a specific line/detail inside the screenshot, output ONLY `[IGNORE]`."
                        if is_group
                        else ""
                    )
                    rescue_prompt = (
                        f"You are {Config.MY_NAME} (real name: {full_name_ref}; also Dani Yung / Dani Eze / Daniel / Udo).\n"
                        f"Chat: {chat_name} ({'Group' if is_group else 'DM'}) | Sender: {sender}\n"
                        f"Screenshot content you ALREADY read:\n{extracted_visual_breakdown[:1000]}\n\n"
                        "Recent chat history:\n"
                        f"{full_history[-800:]}{quote_context}\n\n"
                        f"Rejected weak draft (DO NOT repeat anything similar): \"{rep_cur or 'EMPTY'}\"\n"
                        "TASK: React directly like a sharp Nigerian friend in ONE brief, natural WhatsApp line "
                        f"({lang_style_hint}) to the FUNNIEST, WILDEST, OR MOST IMPORTANT specific line/detail inside that screenshot "
                        f"(if it's a chat screenshot, roast/react to the other person's actual attitude or punchline; if it mentions {full_name_ref} or Dani Yung, remember that is YOU!).{group_opt}\n"
                        "STRICT RULES: NEVER say 'whats this for', NEVER say 'so na this person you text' or dry narration like 'oh they replied', "
                        "NEVER output [VISUAL_ANALYSIS], NEVER use 'lol'/'lmao'. Use normal capitals, punctuation, and correct contractions (I'm, don't, it's)."
                    )
                    reason_lbl = "dry obvious filler" if is_dry_obvious_filler else "missed context reply"
                    print(
                        f"   🛡️ [Screenshot Rescue] Rewriting {reason_lbl} ('{rep_cur or 'EMPTY'}') "
                        "from extracted visual memory via flagship text brain..."
                    )
                    rescued = self._safe_generate(
                        rescue_prompt,
                        image_data=None,
                        use_search=False,
                        long_output=False,
                        deep_work=False,
                        category="text_reply",
                        abort_check=abort_check,
                        allow_lifeboat=effective_allow_lifeboat,
                    )
                    if rescued and rescued.strip():
                        rescued_clean = rescued.strip()
                        if re.search(r"\[VISUAL_ANALYSIS\s*:", rescued_clean, re.IGNORECASE):
                            _, r_span = self.extract_bracket_tag(rescued_clean, "VISUAL_ANALYSIS")
                            if r_span:
                                rescued_clean = rescued_clean.replace(r_span, "").strip()
                        rescued_clean = re.sub(
                            r"^(?:whatsapp\s+reply|reply|response|udo)\s*:\s*",
                            "",
                            rescued_clean,
                            flags=re.IGNORECASE,
                        ).strip()
                        if rescued_clean:
                            reply_text = rescued_clean
                            print(f"   ✅ [Screenshot Rescue] New sharp reply: '{reply_text[:90]}'")
                    elif is_dry_obvious_filler and is_group:
                        print("   🤫 [Screenshot Rescue] Suppressing dry obvious group filler -> [IGNORE].")
                        reply_text = "[IGNORE]"

        # 1B. YouTube / Video Analysis Memory Extraction & Caching
        if reply_text and re.search(r"\[VIDEO_ANALYSIS\s*:", reply_text, re.IGNORECASE):
            try:
                video_breakdown, full_span = self.extract_bracket_tag(reply_text, "VIDEO_ANALYSIS")
                if video_breakdown and full_span:
                    cur_link = self.last_link_cache.get(chat_name)
                    if isinstance(cur_link, dict):
                        cur_link["analysis"] = video_breakdown
                    self.history.save_chat(chat_name, "System", f"[Video Memory]: {video_breakdown}")
                    print(f"   🎬 [Video Memory Saved]: {video_breakdown[:100]}...")
                    reply_text = reply_text.replace(full_span, "").strip()
            except Exception as e:
                print(f"   ⚠️ Video analysis extraction note: {e}")
        elif reply_text and youtube_url and wants_full_detail and "[CREATE_PDF:" not in reply_text.upper():
            cur_link = self.last_link_cache.get(chat_name)
            if isinstance(cur_link, dict):
                cur_link["analysis"] = reply_text.strip()

        # 2. Audio/Document Transcript Extraction (Balanced Bracket Safe + Per-Chat Audio Memory)
        extracted_transcript = (audio_audit or {}).get("transcript") or ""
        if reply_text and re.search(r"\[TRANSCRIPT\s*:", reply_text, re.IGNORECASE):
            try:
                transcript_content, full_span = self.extract_bracket_tag(reply_text, "TRANSCRIPT")
                if transcript_content and full_span:
                    extracted_transcript = transcript_content
                    vn_label = f"[Voice Note Transcript ({sender})]: {transcript_content}" if is_group else f"[Voice Note Transcript]: {transcript_content}"
                    self.history.save_chat(chat_name, "System", vn_label)
                    self.set_last_audio(chat_name, audio_path=audio_path or "", transcript=transcript_content)
                    print(f"   📝 [Audio Transcript Saved]: {transcript_content[:80]}...")
                    reply_text = reply_text.replace(full_span, "").strip()
            except Exception as e:
                print(f"   ⚠️ Transcript extraction note: {e}")

        # 2B. Hard Verified Transcript Rescue Guard (never ask for the audio file or send fake AI-placeholder PDF!)
        if reply_text and extracted_transcript and is_transcript_req:
            rep_low = reply_text.lower()
            bad_transcript_reply = bool(
                re.search(
                    r"(?:send\s+(?:the\s+|me\s+the\s+)?(?:audio|voice\s*note|vn|file)|"
                    r"thought\s+you\s+sent\s+a\s+new|"
                    r"as\s+an\s+ai\b|processing\s+the\s+provided|generating\s+the\s+transcript|"
                    r"based\s+on\s+the\s+audio\s+content\s+provided)",
                    rep_low,
                )
            )
            # Also ensure the model actually included the real transcript words rather than dodging!
            t_words = [w for w in re.findall(r"[a-z0-9']+", extracted_transcript.lower()) if len(w) >= 3]
            if not bad_transcript_reply and t_words:
                hits = sum(1 for w in t_words if w in rep_low)
                if (hits / float(len(t_words))) < 0.45:
                    bad_transcript_reply = True
            if bad_transcript_reply:
                asked_pdf = bool(re.search(r"\bpdf\b", f"{low_msg} {extracted_transcript.lower()}"))
                if asked_pdf:
                    reply_text = (
                        f"[CREATE_PDF: Voice Note Transcript | ## Voice Note Transcript\n\n{extracted_transcript}] "
                        "here is the transcript"
                    )
                else:
                    reply_text = f'"{extracted_transcript}"'
                print(f"   🛡️ [Transcript Rescue] Enforced verified VN transcript directly: '{extracted_transcript[:90]}'")

        # --- ORIGINAL CONTACT SAVING LOGIC (COMMENTED OUT) ---
        # if reply_text and "[CONTACT:" in reply_text:
        #     try:
        #         match = re.search(r'\[CONTACT:\s*(.*?)\|(.*?)\]', reply_text)
        #         if match:
        #             phone_to_save = match.group(1).strip()
        #             name_to_save = match.group(2).strip()
        #             self.data.contacts.save_new_identity(phone_to_save, name_to_save)
        #             print(f"   💾 Saved Contact: {name_to_save} -> {phone_to_save}")
        #             reply_text = reply_text.replace(match.group(0), "").strip()
        #     except:
        #         pass

        # --- UPDATED: CONTACT SAVING LOGIC (WITH ALIAS RESOLUTION & ERROR LOGGING) ---
        if reply_text and "[CONTACT:" in reply_text:
            try:
                match = re.search(r'\[CONTACT:\s*(.*?)\|(.*?)\]', reply_text)
                if match:
                    phone_to_save = match.group(1).strip()
                    name_to_save = match.group(2).strip()
                    from bot_utils import resolve_contact_name
                    resolved_name = resolve_contact_name(name_to_save)
                    self.data.contacts.save_new_identity(phone_to_save, resolved_name)
                    print(f"   💾 Saved Contact: {resolved_name} -> {phone_to_save}")
                    reply_text = reply_text.replace(match.group(0), "").strip()
            except Exception as e:
                print(f"   ⚠️ Contact save error: {e}")

        if reply_text and "[MEMORY:" in reply_text:
            match = re.search(r'\[MEMORY:\s*(.*?)\]', reply_text)
            if match:
                raw_fact = match.group(1).strip()
                is_valid_memory = self.user_manager.add_fact(sender, raw_fact)

                clean_reply = reply_text.replace(match.group(0), "").strip()
                if is_valid_memory:
                    print(f"   🧠 Memory Saved: {raw_fact}")
                else:
                    print(f"   🗑️ Memory Discarded (Duplicate/Bad): {raw_fact}")

                reply_text = clean_reply

        # If a DM voice note contained a financial/account request and model emitted only transcript, hold unread!
        if is_dm and not is_admin and extracted_transcript and (not reply_text or "[SILENT_ALARM]" in reply_text):
            try:
                from personalities import is_financial_or_payment_request
                if "[SILENT_ALARM]" in (reply_text or "") or is_financial_or_payment_request(extracted_transcript):
                    return "[SILENT_ALARM]"
            except Exception:
                pass

        # DM/Group fallback — keep genuine AI [IGNORE] distinct from empty/None outages
        if not reply_text:
            if is_dm:
                print("   ⚠️ [AI Outage] All AI models failed or returned empty for DM. Staying silent.")
            return None
        if "[IGNORE]" in reply_text:
            if is_dm:
                print("   🤫 [AI Ignore] Model explicitly chose [IGNORE] for DM.")
            return "[IGNORE]"

        if reply_text:
            # --- PERSONAL ALARM: Only remaining system tag ---
            if "[PERSONAL_ALARM]" in reply_text:
                if is_admin:
                    return "youre the one who owns the database"
                if "schedule" in message.lower():
                    pass  # Allow schedule-related personal questions through
                else:
                    return "[PERSONAL_ALARM]"

            reply_text = reply_text.replace("MODE.", "").strip()
            if reply_text.startswith("Me:"): reply_text = reply_text[3:].strip()

            # --- SANITIZE LITE-MODEL ARTIFACTS (e.g. '</ُوا' or stray script glitches) ---
            reply_text = self._sanitize_model_output(reply_text, user_message=message)

            # --- HARD ROGUE / LEAKED-TAG / API-ERROR BLOCKER (0 API CALLS) ---
            if reply_text and not re.match(
                r"^\s*\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|SILENT_ALARM|GAME_MANUAL_HOLD|FESTIVE_SILENT)\b",
                reply_text,
                re.IGNORECASE,
            ):
                from rogue_guard import detect_hard_rogue_output
                _rogue_bad, _rogue_reason = detect_hard_rogue_output(
                    reply_text,
                    user_message=message,
                    allow_code_terms=bool(is_admin or wants_full_detail or is_coding_or_assignment),
                )
                if _rogue_bad:
                    print(f"   🛑 [Rogue Guard] Blocked unsafe reply pre-send ({_rogue_reason}): '{reply_text[:90]}'")
                    return "[IGNORE]"

            # --- HARD FINANCIAL / ACCOUNT / PRICE GUARDRAIL (ZERO ACCOUNT REQUESTS OR FAKE FEES) ---
            guarded_text, fin_blocked, fin_reason = self._guard_financial_commitments(
                reply_text,
                user_message=message,
                transcript=extracted_transcript,
                is_dm=is_dm,
                is_admin=is_admin,
            )
            if fin_blocked:
                print(
                    f"   🛡️ [Financial Guardrail] Blocked unsafe reply ({fin_reason}): "
                    f"'{reply_text[:70]}' -> '{guarded_text}'"
                )
                return guarded_text

            # --- HUMAN LOCATION GUARDRAIL (catch corporate/AI location refusals) ---
            if (
                reply_text
                and not wants_full_detail
                and not is_coding_or_assignment
                and not re.search(r"\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|SILENT_ALARM|GAME_MANUAL_HOLD|FESTIVE_SILENT)", reply_text, re.IGNORECASE)
            ):
                from personalities import is_elder_contact
                _chat_l = str(chat_name or "").lower()
                _is_crush = any(v in _chat_l for v in (["royalty", "babe", "my love"] + [x.lower() for x in Config.DM_VIPS]))
                _is_elder = is_elder_contact(chat_name, Config)
                rewritten = self._rewrite_robotic_location_refusal(
                    reply_text,
                    user_message=message,
                    chat_name=chat_name,
                    is_talking_to_crush=_is_crush,
                    is_elder=_is_elder,
                )
                if rewritten != reply_text:
                    print(f"   🛡️ [Location Guardrail] Rewrote robotic refusal '{reply_text[:60]}' -> '{rewritten}'")
                    reply_text = rewritten

            # --- COMMON SENSE / ANTI-CAPTAIN-OBVIOUS GUARDRAIL ---
            if reply_text:
                cs_text, cs_triggered, cs_reason = self._guard_captain_obvious_reply(
                    reply_text,
                    visual_context=self.get_image_analysis(chat_name) or "",
                    user_message=message,
                    is_group=is_group,
                    wants_full_detail=wants_full_detail,
                    is_coding_or_assignment=is_coding_or_assignment,
                )
                if cs_triggered:
                    print(f"   🧠 [Common Sense Guardrail] Blocked obvious AI reply ({cs_reason}): '{reply_text[:70]}' -> '{cs_text}'")
                    if cs_text == "[IGNORE]":
                        return "[IGNORE]"
                    reply_text = cs_text

            if not reply_text:
                return "[IGNORE]"

            # --- HARD ENGLISH MIRROR GUARDRAIL (BLOCK PIDGIN LEAKS FROM FALLBACK MODELS ON ENGLISH TURNS) ---
            if not (wants_full_detail or is_coding_or_assignment):
                reply_text = self._enforce_english_mirror(reply_text, turn_lang_mode=turn_lang_mode)

            # --- HARD STYLE GUARDRAIL (STRICTLY ZERO 'LOL' / 'LMAO' / 'LMFAO' / 'ROFL') ---
            if not (wants_full_detail or is_coding_or_assignment):
                reply_text = self._strip_forbidden_slang(reply_text, user_message=message)

            # --- EMOJI RESTRAINT & CURATION (zero-emoji default, strip mid/spam emojis) ---
            reply_text = self._curate_reply_emojis(
                chat_name,
                reply_text,
                full_detail_mode=bool(wants_full_detail or is_coding_or_assignment),
            )

            # (Full stops are kept: replies use normal autocorrect-style punctuation.)

            # --- ASYNC BACKGROUND MEMORY COMPRESSION (AFTER REPLY — DMs ONLY TO SAVE QUOTA) ---
            if (not is_group) and random.random() < 0.03:
                import threading
                threading.Thread(target=self.compress_chat_history, args=(chat_name,), daemon=True).start()

            return reply_text

        return "[IGNORE]"
    def parse_admin_command(self, command_text):
        """
        Parses commands like:
        - 'send "message" to [Name] by [Time]'
        - 'send to dad I am going home by 10'
        - 'send How far to Young Dave and Bebe'
        - 'Send Daddy Good morning sir... to dad'
        Returns (targets_list, message_text, scheduled_timestamp_or_None)
        """
        import time
        from bot_utils import resolve_contact_name
        now_dt = datetime.now()
        now_str = now_dt.strftime("%Y-%m-%d %I:%M %p")
        now_ts = int(time.time())

        prompt = f'''
You are a strict command parser for Udo, a WhatsApp bot.
The admin sent this message: "{command_text}"
The current date and time is: {now_str} (Unix timestamp: {now_ts})

CRITICAL FIRST CHECK — IS THIS ACTUALLY AN OUTBOUND MESSAGE COMMAND TO ANOTHER PERSON?
- Output ONLY `NOT_A_COMMAND` if the admin is:
  * talking TO YOU (the bot) in normal conversation (e.g. "Send it to me", "Send the image to me", "Send a PDF", "Send me something", "Tell me a joke", "Explain how SOL works")
  * asking you to generate/send an image, photo, picture, PDF, document, or answer to THEM ("me", "myself", "here", "admin", "us")
  * NOT explicitly naming a DIFFERENT third-party WhatsApp contact or group to message.

ONLY if the admin is unmistakably instructing you to deliver a text message to ANOTHER person or group (e.g. "Send Happy birthday to Dad", "Send to Young Dave I am coming by 5pm", "Tell Bebe I'm at lodge"):
1. CONTACT RECIPIENT TRIGGER:
   - The preposition "to " strictly triggers the recipient contact name(s).
   - Pattern A: 'Send [Message] to [Contact(s)]'
   - Pattern B: 'Send to [Contact(s)] [Message]'
   - Multiple contacts can be joined by 'and', commas (','), or '&' after 'to'.
   - For 'tell [Contact] [Message]' or 'message [Contact] [Message]', the contact is immediately after 'tell'/'message'.
   - NEVER output "me", "myself", "admin", "nexus-prime", "you", "here", or "us" as a target. If the target is the admin themselves, output `NOT_A_COMMAND`.
2. SCHEDULED TIME TRIGGER:
   - Words like 'by [time]', 'at [time]', 'in [duration]', 'tomorrow by [time]' trigger scheduled time.
   - If present, calculate exact future Unix timestamp. If absent, output NONE.
3. THE MESSAGE:
   - The exact text to deliver to that third-party contact.

Respond ONLY with either:
NOT_A_COMMAND
OR this exact 3-line format:
TARGETS|Name1, Name2
MESSAGE|Exact message text
TIME|Timestamp or NONE
'''
        try:
            raw_text = self._safe_generate(prompt)
            if not raw_text or "NOT_A_COMMAND" in raw_text.upper():
                return [], None, None
            lines = raw_text.split('\n')

            targets_str = ""
            message = ""
            time_str = "NONE"

            for line in lines:
                line_clean = line.strip()
                if line_clean.startswith("TARGETS|") or line_clean.startswith("TARGET|"):
                    targets_str = line_clean.split('|', 1)[1].strip()
                elif line_clean.startswith("MESSAGE|"):
                    message = line_clean.split('|', 1)[1].strip()
                elif line_clean.startswith("TIME|"):
                    time_str = line_clean.split('|', 1)[1].strip()

            # Parse and clean target recipients (block self-referential targets!)
            self_targets = {
                "me", "myself", "admin", "nexus-prime", "nexus", "owner", "boss",
                "you", "udo", "bot", "here", "us", "this chat", "none", "self"
            }
            targets = []
            if targets_str:
                parts = re.split(r'[,;&]|\band\b', targets_str, flags=re.IGNORECASE)
                for p in parts:
                    clean_p = p.strip()
                    if clean_p.lower().startswith("to "):
                        clean_p = clean_p[3:].strip()
                    if clean_p and clean_p.lower() not in ["and", "&", "to"] and clean_p.lower() not in self_targets:
                        resolved = resolve_contact_name(clean_p)
                        if resolved and resolved.lower() not in self_targets:
                            targets.append(resolved)

            if not targets or not message:
                return [], None, None

            # Deduplicate while preserving order
            unique_targets = []
            for t in targets:
                if t not in unique_targets:
                    unique_targets.append(t)

            sch_time = None
            if time_str and time_str.upper() != 'NONE':
                try:
                    digits = re.search(r'\d{9,11}', time_str)
                    if digits:
                        sch_time = float(digits.group(0))
                    else:
                        sch_time = float(time_str)

                    if sch_time and sch_time < time.time():
                        sch_time += 86400  # tomorrow
                except:
                    sch_time = None

            print(f"   🎯 Parsed Admin Command: Targets={unique_targets}, Msg='{message}', Time={sch_time}")
            return unique_targets, message, sch_time

        except Exception as e:
            print(f"   ❌ Failed to parse admin command: {e}")
            return [], None, None
