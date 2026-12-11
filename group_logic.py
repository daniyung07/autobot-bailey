import os
import random
import re
from config import Config
from dm_logic import calculate_typing_delay
from alarm_system import trigger_custom_alarm


def clean_name(text):
    return ''.join(char.lower() for char in text if char.isalnum())


def _load_pil_image_safe(image_path: str):
    if not image_path or not os.path.exists(image_path):
        return None
    try:
        from PIL import Image
        img = Image.open(image_path)
        img.load()
        return img
    except Exception as e:
        print(f"   ⚠️ [Group Image] Failed loading image {image_path}: {e}")
        return None


def _safe_brain_call(brain, prompt: str, temperature=None, use_search=True):
    if not hasattr(brain, "_safe_generate"):
        return None
    try:
        return brain._safe_generate(prompt, temperature=temperature, use_search=use_search)
    except TypeError:
        return brain._safe_generate(prompt)


def _decide_group_media_curiosity(
    brain,
    group_name,
    sender,
    message,
    media_type,
    quote_text=None,
    is_mentioned=False,
    engagement_score=0.5,
    level="balanced",
    warm_recent=False,
    media_seconds=0,
):
    """
    Decides whether Udo actually WANTS to download & inspect a group voice note or image right now.
    Returns (want_download: bool, priority: str ['MUST'|'CURIOUS'|'SKIP'], reason: str).
    Zero downloads happen when Udo decides SKIP!
    """
    max_vn_sec = int(getattr(Config, "MAX_VOICE_NOTE_SECONDS", 60) or 60)
    # Never download voice notes longer than 1 minute (60s)
    if media_type == "audio" and int(media_seconds or 0) > max_vn_sec:
        return False, "SKIP", f"audio_too_long_{int(media_seconds)}s"

    if is_mentioned:
        return True, "MUST", "direct_mention"

    recent_history = ""
    try:
        recent_history = brain.history.get_full_context(group_name, limit=8) or ""
    except Exception:
        recent_history = ""

    caption = re.sub(
        r"\[(?:voice\s*note|image\s*attached|photo\s*attached|audio[^\]]*|document[^\]]*)\]",
        "",
        str(message or ""),
        flags=re.IGNORECASE,
    ).strip()

    if media_type == "audio":
        dur_tag = f" ({int(media_seconds)}s)" if int(media_seconds or 0) > 0 else ""
        media_label = f"Voice Note{dur_tag}"
        action_verb = "listen to"
    else:
        media_label = "Image/Photo"
        action_verb = "look at"

    caption_note = f' with caption: "{caption[:160]}"' if caption else " (no caption)"
    quote_note = f' replying to "{str(quote_text)[:120]}"' if quote_text else ""

    prompt = (
        f"You are {Config.MY_NAME} (aka {', '.join(Config.MY_NICKNAMES)}), a student chatting casually in the WhatsApp group \"{group_name}\".\n"
        f"{sender} just dropped a {media_label}{caption_note}{quote_note}.\n\n"
        f"Recent group chat history:\n{recent_history.strip() or '(no recent history)'}\n\n"
        f"Decide if YOU (Udo) want to download and {action_verb} this right now:\n"
        "- MUST: You ('Me') were actively part of this exact conversation, waiting for their explanation/update/reply, someone is responding to a topic you just spoke on, or the caption is a direct question/academic/gaming/banter thread you want to follow.\n"
        "- CURIOUS: Even if you weren't the last person talking, it looks like lively banter, a funny meme/screenshot/gaming squad, a story from a friend, or a voice note/photo worth checking out.\n"
        "- SKIP: It looks like spam, a random broadcast/promo/ad/flyer, a forwarded chain message, or a boring side-exchange that doesn't concern you.\n\n"
        "Output ONLY ONE word: MUST, CURIOUS, or SKIP."
    )

    verdict = ""
    try:
        raw = _safe_brain_call(brain, prompt, temperature=0.0, use_search=False)
        verdict = str(raw or "").strip().upper()
    except Exception:
        verdict = ""

    if "MUST" in verdict:
        return True, "MUST", "context_expected"
    if "SKIP" in verdict:
        return False, "SKIP", "llm_skip"

    # CURIOUS (or safe fallback if LLM returned something unexpected)
    if "CURIOUS" not in verdict:
        if warm_recent or ("Me:" in recent_history):
            return True, "CURIOUS", "fallback_active_thread"
        return False, "SKIP", "fallback_skip"

    level_mult = {"chill": 0.65, "balanced": 1.0, "active": 1.35}.get(str(level or "balanced").lower(), 1.0)
    score_mult = 0.70 + (0.40 * min(1.0, max(0.0, float(engagement_score or 0.0))))
    warm_bonus = 0.25 if warm_recent else 0.0
    sender_clean = clean_name(sender)
    is_vip_sender = any(clean_name(vip) in sender_clean for vip in getattr(Config, "VIP_PEOPLE", []))
    vip_bonus = 0.10 if is_vip_sender else 0.0

    chance = min(0.95, max(0.15, (0.55 * level_mult * score_mult) + warm_bonus + vip_bonus))
    if random.random() < chance:
        return True, "CURIOUS", f"curious_yes_{chance:.2f}"
    return False, "CURIOUS", f"curious_pass_{chance:.2f}"


_OBVIOUS_GROUP_NOISE_PHRASES = {
    "ok", "okay", "k", "kk", "lol", "lmao", "lmfao", "haha", "hahaha", "hehe", "dwl",
    "omo", "chai", "eh", "ehn", "hmm", "hm", "uhm", "yeah", "yea", "yes", "yep",
    "nah", "no", "nope", "true", "fr", "real", "same", "nice", "cool", "seen",
    "alright", "aight", "bet", "abeg", "nawa", "na wa", "wow", "damn", "mad",
    "wild", "crazy", "rip", "f", "w", "l", "bro", "guy", "man", "omo o", "na so",
    "for real", "exact", "exactly", "sure", "word", "facts", "mood", "same here",
}


def _is_obvious_group_noise(message: str) -> bool:
    """
    Zero-cost fast filter for non-mentioned group messages that are purely emojis,
    punctuation, or 1-2 word filler/laughter ('Omo', '😭😭', 'lol', 'ok').
    Saves Gemini API quota and eliminates multi-second stalls on busy group noise.
    """
    txt = str(message or "").strip()
    if not txt:
        return True
    low = txt.lower()
    if "[sticker]" in low:
        return True
    if "?" in txt:
        return False
    alnum = re.sub(r"[^a-z0-9\s]", " ", low)
    alnum = re.sub(r"\s+", " ", alnum).strip()
    if not alnum:
        return True
    # Collapse stretched filler letters (e.g. 'omoooo' -> 'omo', 'lmaooo' -> 'lmao', 'hmmmm' -> 'hm')
    collapsed = " ".join(re.sub(r"(.)\1{2,}", r"\1", w) for w in alnum.split())
    if alnum in _OBVIOUS_GROUP_NOISE_PHRASES or collapsed in _OBVIOUS_GROUP_NOISE_PHRASES:
        return True
    # Pure repeated laughter like 'hahahahaha' or 'ahahah'
    if re.fullmatch(r"(?:ha|he|ja|ah|lo)+h?", collapsed.replace(" ", "")):
        return True
    return False


def get_ai_intent(brain, group_name, message, sender, quote_text=None):
    """
    Uses the Brain (LLM) to classify the message context purely by meaning.
    Now includes the last 5 messages of history so it understands the ongoing conversation!
    """
    if len(message.strip()) < 2: return "NOISE"

    # Fetch the last 5 messages to understand the room's current topic
    recent_history = brain.history.get_full_context(group_name, limit=5)

    extra_context = ""
    if recent_history:
        extra_context += f"\n[Recent Chat History for context:\n{recent_history.strip()}]\n"
    if quote_text:
        extra_context += f"\n[Context: User is replying to a message that said: \"{quote_text}\"]"

    prompt = (
        f"You are the group bot named {Config.MY_NAME} (aka {', '.join(Config.MY_NICKNAMES)}).\n"
        f"Analyze this short message from {sender} in a Student/Gamer group chat.{extra_context}\n"
        f"Current Message: \"{message}\"\n\n"
        "Classify the CURRENT message into ONE category (consider the recent history to avoid misinterpreting banter):\n"
        "1. ACADEMIC (Homework, Code, Science logic, Math, Assignments - ANY subject or intellectual question)\n"
        "2. CHALLENGE (User wants to play a game NOW, asking for code, or matchmaking)\n"
        "3. REQUEST (User needs help, urgent attention, or a favor)\n"
        "4. QUESTION (User is asking a general question to the group)\n"
        "5. ROAST_BOT (User is teasing, insulting, or attacking YOU/The Bot specifically)\n"
        "6. ROAST_OTHER (User is teasing or roasting someone else in the group)\n"
        "7. STORY (User is sharing a past event, discussing a real-life football match, or making a general statement. e.g. 'Man U is losing', 'I played yesterday')\n"
        "8. NOISE (Short slang, laughter, greetings without substance, or irrelevant)\n\n"
        "Output ONLY the category name."
    )

    try:
        if hasattr(brain, '_safe_generate'):
            response = brain._safe_generate(prompt)
            if response:
                cleaned_response = response.strip().upper().replace(".", "")

                # Fallback mapping if AI gets verbose
                intents = ["ACADEMIC", "CHALLENGE", "REQUEST", "ROAST_BOT", "ROAST_OTHER", "QUESTION", "STORY", "NOISE"]
                for intent in intents:
                    if intent in cleaned_response: return intent
                if "ROAST" in cleaned_response: return "ROAST_BOT"

                return "NOISE"
    except:
        pass

    return "NOISE"


def _is_bot_mentioned(message, is_quote_reply_to_me):
    """Checks if the bot was explicitly tagged, mentioned, or replied to."""
    if is_quote_reply_to_me:
        return True, "Quote Reply"

    msg_lower = message.lower()

    # Check Explicit @Tag
    for nick in Config.MY_NICKNAMES:
        if re.search(rf"@\s*{re.escape(nick.lower())}\b", msg_lower):
            return True, f"@Tag ({nick})"

    # Check Plain Name
    for nick in Config.MY_NICKNAMES:
        if re.search(rf"\b{re.escape(nick.lower())}\b", msg_lower):
            return True, f"Nickname ({nick})"

    return False, None


def _passes_security_and_bans(bot, group_name, sender, message, is_mentioned):
    """Checks for malicious links or banned conversational topics."""
    msg_lower = message.lower()

    # 1. LINK SECURITY
    if "https://" in msg_lower or "http://" in msg_lower or "chat.whatsapp.com" in msg_lower:
        sender_clean = clean_name(sender)
        is_vip_sender = any(clean_name(vip) in sender_clean for vip in Config.VIP_PEOPLE)

        if is_mentioned or is_vip_sender:
            reason = "TAGGED" if is_mentioned else "VIP SENDER"
            print(f"   🚨 Link detected ({reason}) from {sender}. Triggering Alarm.")
            trigger_custom_alarm(bot, f"🚨 LINK DETECTED ({reason})!\nGroup: {group_name}\nFrom: {sender}")
        return False

    # 2. BANNED TOPICS CHECK
    if any(b in msg_lower for b in Config.BANNED_INPUTS):
        return False

    return True


def _decide_reply_from_intent(intent, engagement_score=0.5, level="balanced", warm_recent=False):
    """Determines if the bot should reply based on intent, learned group engagement, and live settings."""
    probabilities = {
        "ACADEMIC": 0.55,
        "CHALLENGE": 0.90,
        "ROAST_BOT": 0.95,
        "REQUEST": 0.65,
        "QUESTION": 0.50,
        "ROAST_OTHER": 0.35,
        "STORY": 0.30,
        "NOISE": 0.0,
    }
    base = probabilities.get(intent, 0.0)
    if base <= 0.0:
        return False

    level_mult = {"chill": 0.65, "balanced": 1.0, "active": 1.45}.get(str(level or "balanced").lower(), 1.0)
    # Scale gently with learned engagement (0.30 -> ~0.75x, 1.0 -> 1.15x)
    score_mult = 0.65 + (0.50 * min(1.0, max(0.0, float(engagement_score or 0.0))))
    warm_bonus = 0.28 if warm_recent else 0.0

    chance = min(0.95, max(0.05, (base * level_mult * score_mult) + warm_bonus))
    return random.random() < chance


def _confirm_group_quote_target(brain, locked_quote: dict, reply_text: str, recent_candidates: list = None):
    """
    Post-generation quote confirmation (Lock -> Think -> Verify):
    Confirms that Udo's drafted reply actually matches the locked target message [1].
    If 2+ recent messages exist in the group, verifies via a fast 1-token check whether
    the reply truly answers [1], should be re-targeted to another recent candidate [2..N],
    or should be suppressed ('NONE') to avoid tagging the wrong message in a group.
    Returns (confirmed: bool, final_quote_id: str, final_quote_text: str, reason: str).
    """
    locked_id = str((locked_quote or {}).get("msg_id") or "").strip()
    locked_sender = str((locked_quote or {}).get("sender") or "").strip()
    locked_text = str((locked_quote or {}).get("text") or "").strip()
    locked_raw_text = str((locked_quote or {}).get("raw_text") or locked_text).strip()

    if not locked_id:
        return True, "", "", "no_quote_id"

    # Build deduplicated candidate list with locked target strictly as [1]
    candidates = [{
        "id": locked_id,
        "sender": locked_sender,
        "text": locked_text,
        "raw_text": locked_raw_text,
    }]
    seen_ids = {locked_id}
    for cand in (recent_candidates or []):
        if not isinstance(cand, dict):
            continue
        cid = str(cand.get("id") or "").strip()
        ctext = str(cand.get("text") or "").strip()
        if not cid or cid in seen_ids or not ctext:
            continue
        seen_ids.add(cid)
        candidates.append({
            "id": cid,
            "sender": str(cand.get("sender") or "Someone").strip(),
            "text": ctext,
            "raw_text": str(cand.get("raw_text") or ctext).strip(),
        })
        if len(candidates) >= 5:
            break

    # If there is literally only 1 recent message in the group, the pre-think lock is unambiguous
    if len(candidates) <= 1:
        return True, locked_id, locked_raw_text, "single_candidate_locked"

    cand_lines = []
    for idx, c in enumerate(candidates, 1):
        tag = " (LOCKED)" if idx == 1 else ""
        cand_lines.append(f"[{idx}]{tag} {c['sender']}: \"{c['text'][:180]}\"")
    cand_block = "\n".join(cand_lines)

    confirm_prompt = (
        "You are a strict WhatsApp group quote-reply verifier.\n"
        f"Draft reply about to be sent: \"{str(reply_text or '')[:220]}\"\n\n"
        f"Recent group messages:\n{cand_block}\n\n"
        "Which message number is the Draft reply actually answering?\n"
        "- Output ONLY `1` if the Draft reply directly fits message [1] (LOCKED).\n"
        "- Output ONLY another number (`2`, `3`, etc.) if the Draft reply is clearly answering that other message instead of [1].\n"
        "- Output ONLY `NONE` if the Draft reply does NOT clearly match any of the messages above.\n"
        "Respond with strictly ONE token: a single number or NONE."
    )

    try:
        if hasattr(brain, "_safe_generate"):
            verdict = str(brain._safe_generate(confirm_prompt) or "").strip().upper()
            if "NONE" in verdict or "MISMATCH" in verdict:
                return False, "", "", "verifier_none"
            m_num = re.search(r"\b([1-5])\b", verdict)
            if m_num:
                chosen_idx = int(m_num.group(1))
                if 1 <= chosen_idx <= len(candidates):
                    chosen = candidates[chosen_idx - 1]
                    if chosen_idx == 1:
                        return True, locked_id, locked_raw_text, "confirmed_locked_1"
                    return True, chosen["id"], chosen["raw_text"], f"retargeted_to_{chosen_idx}"
    except Exception as e:
        print(f"   ⚠️ [Quote Confirm] Verifier fallback note: {e}")

    # Safe fallback: keep pre-think locked quote (verified again at socket send time)
    return True, locked_id, locked_raw_text, "fallback_locked_1"


def handle_group(bot, brain, group_name, sender, message, vip_image, quote_element=None, quote_text=None,
                 is_quote_reply_to_me=False, is_target_group=False, document_path=None, audio_path=None,
                 quote_id=None, engagement_profile=None, bot_settings=None,
                 recent_group_candidates=None, raw_quote_text=None, media_meta=None):
    msg_lower = message.lower()

    # --- 0. IGNORE BOTS & MEDIA ARTIFACTS & @ALL PINGS ---
    if "meta ai" in sender.lower() or "media-cancel" in msg_lower:
        return None

    if "@all" in msg_lower or "@ everyone" in msg_lower:
        if not any(nick.lower() in msg_lower for nick in Config.MY_NICKNAMES):
            print("   📢 General @all ping detected. Ignoring.")
            return None

    # --- PRE-THINK QUOTE LOCK (Freeze target message BEFORE intent/AI thinking!) ---
    locked_quote = {
        "msg_id": str(quote_id or (quote_element if isinstance(quote_element, str) else "") or "").strip(),
        "jid": str(getattr(bot, "current_jid", "") or "").strip(),
        "sender": str(sender or "").strip(),
        "text": str(message or "").strip(),
        "raw_text": str(raw_quote_text if raw_quote_text is not None else message or "").strip(),
    }

    profile = engagement_profile if isinstance(engagement_profile, dict) else {}
    settings = bot_settings if isinstance(bot_settings, dict) else (
        Config.get_bot_settings() if hasattr(Config, "get_bot_settings") else {}
    )
    manual_mode = str(profile.get("manual_mode") or "auto").lower()
    learned_score = float(profile.get("learned_score") or 0.0)
    warm_recent = bool(profile.get("warm_recent", False))
    auto_learn_on = bool(settings.get("auto_learn_groups", True))
    engagement_level = str(settings.get("group_engagement") or "balanced").lower()
    group_audio_enabled = bool(getattr(Config, "ENABLE_AUDIO_ANALYSIS_GROUP", True)) and bool(
        settings.get("group_audio_analysis", True)
    )
    group_image_enabled = bool(getattr(Config, "ENABLE_IMAGE_ANALYSIS_GROUP", True)) and bool(
        settings.get("group_image_analysis", True)
    )

    # Respect explicit Mute override completely
    if manual_mode == "muted":
        return None

    # --- 1. MENTION CHECK ---
    is_mentioned, trigger_reason = _is_bot_mentioned(message, is_quote_reply_to_me)

    # --- 2. LEARNED / CONFIGURED GROUP ENGAGEMENT FILTER ---
    if manual_mode == "active":
        is_engaged_group = True
        effective_score = max(0.85, learned_score)
    elif manual_mode == "mentions_only":
        is_engaged_group = False
        effective_score = 0.0
    else:
        # Auto mode: engage if Udo learned you casually chat here (score >= 0.30) OR it's a seeded target group
        learned_active = auto_learn_on and (learned_score >= 0.30 or warm_recent)
        is_engaged_group = bool(learned_active or is_target_group)
        effective_score = max(learned_score, 0.55 if is_target_group else 0.0)

    if not is_mentioned and not is_engaged_group:
        return None

    # --- 3. SECURITY & BANS ---
    if not _passes_security_and_bans(bot, group_name, sender, message, is_mentioned):
        return None

    # --- 4. ON-DEMAND GROUP MEDIA CURIOSITY & INTENT ANALYSIS ---
    meta = media_meta if isinstance(media_meta, dict) else {}
    media_type = str(meta.get("media_type") or "").strip().lower()
    if not media_type:
        if audio_path or "[voice note]" in msg_lower:
            media_type = "audio"
        elif vip_image is not None or "[image attached]" in msg_lower:
            media_type = "image"
        elif document_path or "[document attached" in msg_lower:
            media_type = "document"

    media_msg_id = str(meta.get("msg_id") or locked_quote["msg_id"] or "").strip()
    media_seconds = int(meta.get("media_seconds") or 0)
    quoted_msg_id = str(meta.get("quoted_msg_id") or "").strip()
    quoted_media_type = str(meta.get("quoted_media_type") or "").strip().lower()

    should_reply = False
    intent = None
    media_priority = ""
    active_audio_path = audio_path
    active_doc_path = document_path
    img_to_analyze = vip_image

    if media_type == "audio":
        if not group_audio_enabled:
            if not is_mentioned:
                return None
            should_reply = True
            print(f"   🎯 Triggered: Direct Mention ({trigger_reason}) — group audio analysis disabled")
        else:
            want_dl, media_priority, cur_reason = _decide_group_media_curiosity(
                brain=brain,
                group_name=group_name,
                sender=sender,
                message=message,
                media_type="audio",
                quote_text=quote_text,
                is_mentioned=is_mentioned,
                engagement_score=effective_score,
                level=engagement_level,
                warm_recent=warm_recent,
                media_seconds=media_seconds,
            )
            dur_note = f", {media_seconds}s" if media_seconds > 0 else ""
            print(f"   🎧 [Group Audio] '{group_name}' ({sender}{dur_note}) -> {media_priority} ({cur_reason})")
            if not want_dl:
                print("   ⏭️ [Group Audio] Skipping download (Udo passed on listening).")
                return None

            if not active_audio_path and media_msg_id and hasattr(bot, "download_media"):
                dl = bot.download_media(media_msg_id, media_type="audio")
                if dl.get("ok") and dl.get("file_path"):
                    active_audio_path = dl["file_path"]
                    kb = float(dl.get("bytes") or 0) / 1024.0
                    print(f"   📥 [Group Audio] Downloaded on-demand ({kb:.1f} KB): {os.path.basename(active_audio_path)}")
                    if hasattr(bot, "_emit_activity"):
                        bot._emit_activity("sys", group_name, f"Downloaded {sender}'s voice note on demand ({kb:.1f} KB)")
                else:
                    print(f"   ⚠️ [Group Audio] On-demand download failed: {dl.get('error')}")
                    if not is_mentioned:
                        return None

            if active_audio_path and os.path.exists(active_audio_path) and os.path.getsize(active_audio_path) > 0:
                recent_hist = ""
                try:
                    recent_hist = brain.history.get_formatted_history(group_name, limit=12) or ""
                except Exception:
                    recent_hist = ""
                audio_audit = (
                    brain.transcribe_and_audit_audio(active_audio_path, recent_history=recent_hist)
                    if hasattr(brain, "transcribe_and_audit_audio")
                    else None
                )
                if audio_audit:
                    t_clean = audio_audit.get("transcript") or ""
                    if hasattr(brain, "set_last_audio"):
                        brain.set_last_audio(group_name, audio_path=active_audio_path, transcript=t_clean, audit=audio_audit)
                    if t_clean:
                        try:
                            brain.history.save_chat(group_name, "System", f"[Voice Note Transcript ({sender})]: {t_clean}")
                        except Exception:
                            pass
                        locked_quote["text"] = f"[Voice Note]: {t_clean}"

                    if audio_audit.get("clarity") == "UNCLEAR" and not is_mentioned:
                        print("   🔇 [Group Audio] Voice note unclear and not directly mentioned — staying silent.")
                        return None
                    if t_clean and not is_mentioned and any(b in t_clean.lower() for b in Config.BANNED_INPUTS):
                        print("   🚫 [Group Audio] Banned topic inside voice note — staying silent.")
                        return None

            should_reply = True
            intent = "VOICE_NOTE_EXPECTED" if media_priority == "MUST" else "VOICE_NOTE_CURIOUS"

    elif media_type == "image":
        if not group_image_enabled:
            if not is_mentioned:
                caption_only = re.sub(r"\[image\s+attached\]", "", message, flags=re.IGNORECASE).strip()
                if len(caption_only) < 3:
                    return None
                intent = get_ai_intent(brain, group_name, caption_only, sender, quote_text)
                should_reply = _decide_reply_from_intent(
                    intent,
                    engagement_score=effective_score,
                    level=engagement_level,
                    warm_recent=warm_recent,
                )
            else:
                should_reply = True
        else:
            want_dl, media_priority, cur_reason = _decide_group_media_curiosity(
                brain=brain,
                group_name=group_name,
                sender=sender,
                message=message,
                media_type="image",
                quote_text=quote_text,
                is_mentioned=is_mentioned,
                engagement_score=effective_score,
                level=engagement_level,
                warm_recent=warm_recent,
            )
            print(f"   🖼️ [Group Image] '{group_name}' ({sender}) -> {media_priority} ({cur_reason})")
            if not want_dl:
                print("   ⏭️ [Group Image] Skipping download (Udo passed on inspecting).")
                return None

            if img_to_analyze is None and media_msg_id and hasattr(bot, "download_media"):
                dl = bot.download_media(media_msg_id, media_type="image")
                if dl.get("ok") and dl.get("file_path"):
                    img_to_analyze = _load_pil_image_safe(dl["file_path"])
                    kb = float(dl.get("bytes") or 0) / 1024.0
                    print(f"   📥 [Group Image] Downloaded on-demand ({kb:.1f} KB): {os.path.basename(dl['file_path'])}")
                    if hasattr(bot, "_emit_activity"):
                        bot._emit_activity("sys", group_name, f"Downloaded {sender}'s image on demand ({kb:.1f} KB)")
                else:
                    print(f"   ⚠️ [Group Image] On-demand download failed: {dl.get('error')}")
                    if not is_mentioned:
                        return None

            if img_to_analyze is None and not is_mentioned:
                return None
            should_reply = True
            intent = "IMAGE_EXPECTED" if media_priority == "MUST" else "IMAGE_CURIOUS"

    elif is_mentioned:
        should_reply = True
        print(f"   🎯 Triggered: Direct Mention ({trigger_reason})")
        # If tagged while quoting an earlier group voice note or image, download that quoted media on demand!
        if quoted_msg_id and quoted_media_type in ("audio", "image") and hasattr(bot, "download_media"):
            if quoted_media_type == "audio" and group_audio_enabled and not active_audio_path:
                dl = bot.download_media(quoted_msg_id, media_type="audio")
                if dl.get("ok") and dl.get("file_path"):
                    active_audio_path = dl["file_path"]
                    kb = float(dl.get("bytes") or 0) / 1024.0
                    print(f"   📥 [Group Quoted Audio] Downloaded quoted VN on-demand ({kb:.1f} KB): {os.path.basename(active_audio_path)}")
            elif quoted_media_type == "image" and group_image_enabled and img_to_analyze is None:
                dl = bot.download_media(quoted_msg_id, media_type="image")
                if dl.get("ok") and dl.get("file_path"):
                    img_to_analyze = _load_pil_image_safe(dl["file_path"])
                    kb = float(dl.get("bytes") or 0) / 1024.0
                    print(f"   📥 [Group Quoted Image] Downloaded quoted image on-demand ({kb:.1f} KB): {os.path.basename(dl['file_path'])}")
        if media_type == "document" and not active_doc_path and media_msg_id and hasattr(bot, "download_media"):
            dl = bot.download_media(media_msg_id, media_type="document")
            if dl.get("ok") and dl.get("file_path"):
                active_doc_path = dl["file_path"]
    else:
        if _is_obvious_group_noise(message):
            print(f"   ⏭️ [Fast Noise Skip] '{group_name}': '{message[:25]}' (0 API calls)")
            return None
        print(f"   🧠 Analyzing Intent for '{group_name}' (score={effective_score:.2f}, warm={warm_recent}, level={engagement_level}): '{message[:30]}...'")
        intent = get_ai_intent(brain, group_name, message, sender, quote_text)
        print(f"   📊 AI Verdict: {intent}")
        should_reply = _decide_reply_from_intent(
            intent,
            engagement_score=effective_score,
            level=engagement_level,
            warm_recent=warm_recent,
        )

    # --- 5. EXECUTE REPLY ---
    if should_reply:
        if "[sticker]" in msg_lower and not is_mentioned:
            return None

        if locked_quote["msg_id"]:
            print(
                f"   🔒 [Group Quote Lock] Locked BEFORE thinking -> "
                f"id={locked_quote['msg_id'][:14]} | {locked_quote['sender']}: '{locked_quote['text'][:50]}'"
            )

        # Build Context (pin Gemini strictly to the locked quote target!)
        full_context = message
        if not is_mentioned and media_type == "audio":
            if media_priority == "MUST":
                full_context += (
                    " [System Note: You were following/expecting this voice note in this group and downloaded it to listen. "
                    "Reply briefly and naturally to what they actually said in the voice note (output [IGNORE] only if it turns out completely unrelated to you).]"
                )
            else:
                full_context += (
                    " [System Note: You downloaded and listened to this group voice note out of curiosity. "
                    "Reply briefly and naturally ONLY if you have something witty, relevant, or helpful to say about what they actually said — otherwise output [IGNORE].]"
                )
        elif not is_mentioned and media_type == "image":
            if media_priority == "MUST":
                full_context += (
                    " [System Note: You were following this group conversation and downloaded this image to look at it. "
                    "React briefly and naturally to what's in the image (output [IGNORE] only if it's unrelated or nothing natural to add).]"
                )
            else:
                full_context += (
                    " [System Note: You downloaded this group image out of curiosity. "
                    "React briefly and naturally ONLY if it's funny, interesting, or relevant to the group chat — otherwise output [IGNORE].]"
                )
        elif not is_mentioned and intent:
            full_context += f" [System Note: You decided to reply in this casual group because you detected this as a {intent}.]"

        full_context += (
            f" [LOCKED QUOTE TARGET: Your WhatsApp reply will tag/quote THIS exact message from {sender}: "
            f"\"{locked_quote['text'][:180]}\". Reply ONLY to this specific message; do NOT answer a different message from chat history.]"
        )

        if img_to_analyze is not None and "[Image Attached]" not in full_context:
            full_context += " [Image Attached]"

        print("   🧠 Udo is thinking (Group Mode)...")

        reply = brain.generate_reply(
            group_name,
            sender,
            full_context,
            True,
            quote_text=quote_text,
            image_data=img_to_analyze,
            document_path=active_doc_path,
            audio_path=active_audio_path,
            is_group=True,
            group_engaged=(is_engaged_group or is_mentioned),
        )

        if reply and "[IGNORE]" not in reply:
            if "[PERSONAL_ALARM]" in reply or "[SILENT_ALARM]" in reply:
                print(f"   🚨 Alarm tag found in group. Suppressing WhatsApp reply.")
                if "[SILENT_ALARM]" in reply:
                    bot.mark_as_unread()
                return reply

            # Enrich locked_quote["text"] (NOT raw_text!) with visual breakdown so quote verifier sees image contents
            if img_to_analyze is not None and hasattr(brain, "get_image_analysis"):
                vis_mem = str(brain.get_image_analysis(group_name) or "").strip()
                if vis_mem and "(Image shows:" not in locked_quote["text"]:
                    locked_quote["text"] = f"{locked_quote['text']} (Image shows: {vis_mem[:180]})"

            # --- POST-GENERATION QUOTE CONFIRMATION (Verify reply matches locked target!) ---
            if locked_quote["jid"] and getattr(bot, "current_jid", "") and locked_quote["jid"] != bot.current_jid:
                print("   🛑 [Quote Confirm] Active chat JID drifted during thinking — aborting to prevent wrong-group send!")
                return None

            confirmed, final_quote_id, final_quote_text, confirm_reason = _confirm_group_quote_target(
                brain=brain,
                locked_quote=locked_quote,
                reply_text=reply,
                recent_candidates=recent_group_candidates,
            )
            if not confirmed:
                print(f"   ⚠️ [Quote Confirm] Reply did not match locked group message ({confirm_reason}) — suppressed to prevent wrong tag.")
                return None
            if confirm_reason.startswith("retargeted_"):
                print(f"   🔄 [Quote Confirm] Auto-corrected quote target ({confirm_reason}) -> id={final_quote_id[:14]} ('{final_quote_text[:45]}')")
            elif confirm_reason == "confirmed_locked_1":
                print(f"   ✅ [Quote Confirm] Verified reply matches locked msg [1] ({locked_quote['sender']}: '{locked_quote['text'][:45]}')")

            from dm_logic import deliver_generated_media
            media_handled, media_result = deliver_generated_media(
                bot=bot,
                brain=brain,
                sender=sender,
                reply=reply,
                quote_id=final_quote_id,
                is_admin=False,
            )
            if media_handled:
                return media_result
            reply = media_result
            if not reply or "[IGNORE]" in reply:
                return None

            word_count = len(reply.split())
            if word_count > 150:
                try:
                    from pdf_generator import PDFGenerator
                    pdf_gen = PDFGenerator()
                    pdf_path = pdf_gen.create_pdf(f"Response for {sender}", reply)
                    print(f"   📄 Reply is long ({word_count} words). Converted to PDF: {pdf_path}")

                    # Send PDF
                    sent_pdf = bot.media_handler.send_attachment(
                        pdf_path,
                        caption="Check the PDF attachment.",
                        reply_to_id=final_quote_id,
                        as_document=True,
                        expected_quote_text=final_quote_text,
                        require_quote=bool(final_quote_id),
                    )
                    if sent_pdf:
                        return f"[PDF Sent: {os.path.basename(pdf_path)}]"
                    else:
                        print("   ⚠️ PDF delivery failed. Falling back to sending original text response.")
                except Exception as e:
                    print(f"   ❌ PDF Generation Failed: {e}")

            if hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                print("   ✋ [Group] Owner already replied manually. Suppressing duplicate bot reply.")
                return "[OWNER_MANUAL_REPLY]"

            print(f"   💬 Generated: \"{reply}\"")
            delay = calculate_typing_delay(reply)
            sent_ok = bot.send_msg(
                reply,
                quote_el=final_quote_id or quote_element,
                typing_time=delay,
                reply_to_id=final_quote_id,
                is_group=True,
                expected_quote_text=final_quote_text,
            )
            return reply if sent_ok else None

    return None