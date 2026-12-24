import os
import random
import re
import threading
import time
from collections import deque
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


def _safe_brain_call(brain, prompt: str, temperature=None, use_search=False):
    if not hasattr(brain, "_safe_generate"):
        return None
    try:
        return brain._safe_generate(prompt, temperature=temperature, use_search=use_search)
    except TypeError:
        return brain._safe_generate(prompt)


# --- PER-GROUP ORGANIC PACER (Zero API cost; explicit @tags/name mentions ALWAYS bypass!) ---
_GROUP_PACER_LOCK = threading.Lock()
_GROUP_PACER_STATE = {}  # clean_group_key -> {last_reply_at, last_any_reply_at, consecutive_turns, last_ai_call_at, last_media_dl_at, msgs_since_reply, reply_times}

_GROUP_PACER_LIMITS = {
    "chill":    {"cooldown_sec": 360.0, "min_msgs": 5, "max_per_hour": 3,  "ai_gap_sec": 45.0},
    "balanced": {"cooldown_sec": 180.0, "min_msgs": 3, "max_per_hour": 5,  "ai_gap_sec": 25.0},
    "active":   {"cooldown_sec": 90.0,  "min_msgs": 2, "max_per_hour": 10, "ai_gap_sec": 15.0},
}


def _get_group_pacer_entry(group_name: str) -> dict:
    gkey = clean_name(str(group_name or "")) or "default"
    entry = _GROUP_PACER_STATE.get(gkey)
    if entry is None:
        entry = {
            "last_reply_at": 0.0,
            "last_any_reply_at": 0.0,
            "consecutive_turns": 0,
            "last_ai_call_at": 0.0,
            "last_media_dl_at": 0.0,
            "msgs_since_reply": 0,
            "reply_times": deque(maxlen=40),
        }
        _GROUP_PACER_STATE[gkey] = entry
    return entry


def _reset_group_pacer_state():
    """Clears in-memory group pacing state (used by unit tests)."""
    with _GROUP_PACER_LOCK:
        _GROUP_PACER_STATE.clear()


def _note_group_message_seen(group_name: str):
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        entry["msgs_since_reply"] = int(entry.get("msgs_since_reply", 0)) + 1
        # Once 3+ other messages pass without Udo talking, reset consecutive turn streak
        if entry["msgs_since_reply"] >= 3:
            entry["consecutive_turns"] = 0


def _get_consecutive_bot_turns(group_name: str, window_sec: float = 240.0, now: float = None) -> int:
    """Returns how many consecutive replies Udo sent in this group within the recent window."""
    t = time.time() if now is None else float(now)
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        last_any = float(entry.get("last_any_reply_at", 0.0))
        if last_any <= 0.0 or (t - last_any) > float(window_sec):
            return 0
        return int(entry.get("consecutive_turns", 0))


def _check_group_organic_budget(group_name: str, level: str = "balanced", now: float = None):
    """
    Checks whether Udo is allowed to chime in organically (non-mentioned) in this group.
    Returns (allowed: bool, reason: str). Costs 0 API calls.

    Owner policy: there is NO artificial reply cap (no hourly cap, cooldown, message gap or
    AI gap). The only things that stop Udo are the owner's manual-reply takeover and all
    flagship reply models being exhausted. Set UDO_GROUP_PACER=1 to re-enable the old pacer.
    """
    if os.getenv("UDO_GROUP_PACER", "0").strip() != "1":
        return True, "no_cap"
    t = time.time() if now is None else float(now)
    lim = _GROUP_PACER_LIMITS.get(str(level or "balanced").lower(), _GROUP_PACER_LIMITS["balanced"])
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        # Prune replies older than 1 hour
        rtimes = entry["reply_times"]
        while rtimes and (t - rtimes[0]) > 3600.0:
            rtimes.popleft()

        if len(rtimes) >= lim["max_per_hour"]:
            return False, f"hourly_cap_{len(rtimes)}/{lim['max_per_hour']}"

        last_rep = float(entry.get("last_reply_at", 0.0))
        if last_rep > 0.0:
            rem_cd = lim["cooldown_sec"] - (t - last_rep)
            if rem_cd > 0.0:
                return False, f"cooldown_{int(rem_cd)}s_left"
            if int(entry.get("msgs_since_reply", 0)) < lim["min_msgs"]:
                return False, f"msg_gap_{entry.get('msgs_since_reply', 0)}/{lim['min_msgs']}"

        last_ai = float(entry.get("last_ai_call_at", 0.0))
        if last_ai > 0.0 and (t - last_ai) < lim["ai_gap_sec"]:
            return False, f"ai_gap_{int(lim['ai_gap_sec'] - (t - last_ai))}s_left"

        return True, "budget_ok"


def _mark_group_ai_attempt(group_name: str, now: float = None):
    t = time.time() if now is None else float(now)
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        entry["last_ai_call_at"] = t


def _mark_group_media_download(group_name: str, now: float = None):
    t = time.time() if now is None else float(now)
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        entry["last_media_dl_at"] = t


def _record_group_any_reply(group_name: str, is_organic: bool = False, now: float = None):
    """
    Records ANY reply Udo sends in a group (organic, mention, or quote-reply) so:
    1. Consecutive turn streak updates cleanly (breaks quote-reply ping-pong loops).
    2. Organic cooldown resets even after Udo answered a mention/quote-reply.
    """
    t = time.time() if now is None else float(now)
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        prev_any = float(entry.get("last_any_reply_at", 0.0))
        if prev_any > 0.0 and (t - prev_any) <= 240.0:
            entry["consecutive_turns"] = int(entry.get("consecutive_turns", 0)) + 1
        else:
            entry["consecutive_turns"] = 1
        entry["last_any_reply_at"] = t
        entry["last_reply_at"] = t
        entry["last_ai_call_at"] = t
        entry["msgs_since_reply"] = 0
        if is_organic:
            entry["reply_times"].append(t)


def _record_group_organic_reply(group_name: str, now: float = None):
    _record_group_any_reply(group_name, is_organic=True, now=now)


_SPAM_MEDIA_CAPTION_RE = re.compile(
    r"\b(?:promo|register\s+now|apply\s+now|join\s+our|join\s+via|ticket|tickets|"
    r"flyer|advert|for\s+sale|dm\s+for|dm\s+me|price|discount|giveaway|"
    r"happy\s+birthday|hbd|church|fellowship|sunday\s+service|crusade|"
    r"investment\s+(?:platform|plan|scheme|opportunity|package)|crypto|forex|airdrop|vacancy|hiring|sponsored)\b",
    re.IGNORECASE,
)

_IRRELEVANT_GROUP_START_RE = re.compile(
    r"^(?:good\s*(?:morning|afternoon|evening|night)|gm|gn|happy\s+(?:new\s+month|sunday|"
    r"birthday|weekend|friday|monday|new\s+week|valentine|christmas|xmas|holidays?|new\s+year|"
    r"boxing\s+day|yuletide|easter|independence)|"
    r"merry\s+(?:christmas|xmas)|season'?s?\s+greetings|compliments\s+of\s+the\s+season|feliz\s+navidad|"
    r"hbd|amen|congrats?|congratulations|welcome|thank\s*(?:you|u)\s*(?:all|guys|everyone)?|"
    r"rip|may\s+.*soul\s+rest|god\s+bless)\b",
    re.IGNORECASE,
)

_BROADCAST_GROUP_RE = re.compile(
    r"\b(?:forwarded|join\s+our|join\s+via|register\s+now|apply\s+now|link\s+in\s+bio|"
    r"dm\s+for|dm\s+me\s+for|available\s+for\s+sale|promo|giveaway|"
    r"investment\s+(?:platform|plan|scheme|opportunity|package)|crypto|forex|"
    r"airdrop|click\s+the\s+link|share\s+to|broadcast|vacancy|now\s+hiring|tickets?\s+available|"
    r"venue\s*:|date\s*:|dress\s+code|whatsapp\s*0\d|call\s*0\d|kindly\s+note|"
    r"please\s+be\s+informed|this\s+is\s+to\s+inform|general\s+notice|public\s+notice|disclaimer\s*:)\b",
    re.IGNORECASE,
)

_GAMING_CHALLENGE_RE = re.compile(
    r"\b(?:efootball|e-?football|pes\b|fifa|fc\s?2[456]|codm|call\s+of\s+duty|1v1|"
    r"match\s*room|room\s*code|drop\s*code|who\s+(?:wan|dey|wants?\s+to)\s+play|"
    r"play\s+me|friendly\s+match|dream\s+team|my\s+squad|van\s+der\s+sar|konami)\b",
    re.IGNORECASE,
)

_ACADEMIC_TOPIC_RE = re.compile(
    r"\b(?:assignment|assignments|exam|exams|test|quiz|timetable|time\s*table|lecture|lecturer|"
    r"submit|submission|deadline|practical|lab\s+report|manual|handout|past\s+question|pq|"
    r"slides?|pdf|notes|mechatronics|python|arduino|matlab|solidworks|autocad|circuit|cgpa|"
    r"carryover|siwes|it\s+placement|industrial\s+training|course\s+reg|portal|"
    r"mth\s*\d+|phy\s*\d+|eng\s*\d+|mec\s*\d+|ece\s*\d+|csc\s*\d+)\b",
    re.IGNORECASE,
)

_OPEN_QUESTION_START_RE = re.compile(
    r"^(?:who\s+(?:knows|has|get|sabi|dey)|does\s+anyone|anyone\s+(?:know|have|get|here|around|in)|"
    r"abeg\s+who|pls\s+who|please\s+who|how\s+(?:do|to|far\s+with|much)|"
    r"where\s+(?:is|can|be)|when\s+(?:is|be|are)|what\s+time|is\s+there|"
    r"has\s+anyone|did\s+(?:anyone|the\s+lecturer|they)|abeg\s+(?:when|where|how|what))\b",
    re.IGNORECASE,
)

_REQUEST_GROUP_RE = re.compile(
    r"\b(?:who\s+has|anyone\s+have|abeg\s+send|pls\s+send|please\s+send|help\s+me|"
    r"can\s+someone|someone\s+help|need\s+help|drop\s+the\s+(?:pdf|note|notes|slide|slides|link|answer|timetable))\b",
    re.IGNORECASE,
)


def _decide_group_media_curiosity(
    brain,
    group_name,
    sender,
    message,
    media_type,
    quote_text=None,
    is_mentioned=False,
    is_quoting_other=False,
    engagement_score=0.5,
    level="balanced",
    warm_recent=False,
    media_seconds=0,
    is_active_group=None,
):
    """
    Decides whether Udo downloads & inspects a group voice note or image.

    Owner policy:
    - ACTIVE groups: analyse ALL media (every image / voice note). The Decision lane only sets the
      priority (MUST / CURIOUS / SKIP) that later decides whether Udo SPEAKS — it never blocks the download.
    - Non-active groups: never download media unless Udo is directly mentioned / quoted.
    - Archived groups never reach this function (0 AI upstream).
    Hard limit kept: voice notes longer than MAX_VOICE_NOTE_SECONDS (default 180s) are not downloaded.
    Returns (want_download: bool, priority: str ['MUST'|'CURIOUS'|'SKIP'], reason: str).
    """
    max_vn_sec = int(getattr(Config, "MAX_VOICE_NOTE_SECONDS", 180) or 180)
    if media_type == "audio" and int(media_seconds or 0) > max_vn_sec:
        return False, "SKIP", f"audio_too_long_{int(media_seconds)}s"

    if is_mentioned:
        return True, "MUST", "direct_mention"

    if is_active_group is None:
        is_active_group = float(engagement_score or 0.0) >= 0.30 or bool(warm_recent)
    if not is_active_group:
        return False, "SKIP", "non_active_group_media"

    # Someone else's quote-reply thread: still analyse (active group = all media), but stay silent.
    if is_quoting_other:
        return True, "SKIP", f"active_group_silent_{media_type}"

    caption = re.sub(
        r"\[(?:voice\s*note|image\s*attached|photo\s*attached|audio[^\]]*|document[^\]]*)\]",
        "",
        str(message or ""),
        flags=re.IGNORECASE,
    ).strip()

    if caption and (_SPAM_MEDIA_CAPTION_RE.search(caption) or _BROADCAST_GROUP_RE.search(caption)):
        return True, "SKIP", "active_group_spam_caption_silent"

    recent_history = ""
    try:
        recent_history = brain.history.get_full_context(group_name, limit=6) or ""
    except Exception:
        recent_history = ""

    # Udo ('Me:') spoke in the last 3 lines -> this media is probably the expected follow-up.
    recent_lines = [ln.strip() for ln in recent_history.splitlines() if ln.strip()]
    tail_3 = recent_lines[-3:] if recent_lines else []
    udo_just_spoke = any(("] Me:" in ln or ln.startswith("Me:")) for ln in tail_3)
    if udo_just_spoke and not (quote_text and str(quote_text).strip()):
        return True, "MUST", "local_active_thread"

    if media_type == "audio":
        dur_tag = f" ({int(media_seconds)}s)" if int(media_seconds or 0) > 0 else ""
        media_label = f"Voice Note{dur_tag}"
    else:
        media_label = "Image/Photo"

    caption_note = f' with caption: "{caption[:160]}"' if caption else " (no caption)"
    quote_note = f' replying to "{str(quote_text)[:120]}"' if quote_text else ""

    dec_res = None
    try:
        if hasattr(brain, "decide_choice"):
            media_input = (
                f"Group: {group_name}\n"
                f"Sender: {sender}\n"
                f"Attachment: {media_label}{caption_note}{quote_note}\n"
                f"Recent group history:\n{recent_history.strip() or '(no recent history)'}"
            )
            dec_res = brain.decide_choice(
                text_input=media_input,
                instructions=(
                    f"{Config.MY_NAME} (a student chatting casually in this WhatsApp group) will look at this "
                    f"{media_label} for context. Decide how relevant it is to {Config.MY_NAME} — i.e. how likely "
                    "a normal friend would react to it after seeing it."
                ),
                criteria={
                    "MUST": "Udo ('Me') was actively part of this thread, waiting for this update/explanation, or directly expected to respond.",
                    "CURIOUS": "Whole-group meme, eFootball/campus topic, or relevant gist a friend might react to.",
                    "SKIP": "Spam, promo flyer, broadcast, 2-person side chatter between others, or routine pics/VNs nobody expects Udo to react to.",
                },
                task_label="Group Media Decision",
            )
    except Exception:
        dec_res = None

    if dec_res:
        d_choice = str(dec_res.get("choice") or "").upper()
        d_conf = float(dec_res.get("confidence") or 0.0)
        d_probs = dec_res.get("probabilities") or {}
        p_skip = float(d_probs.get("SKIP", 0.0))
        d_key = int(dec_res.get("key_num") or 1)
        d_ms = int(dec_res.get("latency_ms") or 0)
        d_lbl = "Decision 2" if "decision-2" in str(dec_res.get("model") or "").lower() else "Decision 1"
        print(
            f"   ⚡ [{d_lbl} | Key #{d_key} | {d_ms}ms | conf={d_conf:.2f}] "
            f"Media '{group_name}' -> {d_choice} (p_skip={p_skip:.2f})"
        )
        if d_choice == "MUST" and d_conf >= 0.70 and p_skip < 0.25:
            return True, "MUST", f"decision_must_{d_conf:.2f}"
        if d_choice == "SKIP" or p_skip >= 0.35:
            return True, "SKIP", f"decision_low_relevance_{p_skip:.2f}"
        return True, "CURIOUS", f"decision_curious_{d_conf:.2f}"

    verdict = ""
    try:
        if hasattr(brain, "analyze_message_flash"):
            prompt = (
                f"You are {Config.MY_NAME} (aka {', '.join(Config.MY_NICKNAMES)}), a student chatting casually in the WhatsApp group \"{group_name}\".\n"
                f"{sender} just sent a {media_label}{caption_note}{quote_note}.\n\n"
                f"Recent group chat history:\n{recent_history.strip() or '(no recent history)'}\n\n"
                "How relevant is this to YOU (Udo)?\n"
                "- MUST: You ('Me') were part of this conversation or waiting for an update/explanation.\n"
                "- CURIOUS: Whole-group meme, gaming topic, or campus/IT discussion a friend might react to.\n"
                "- SKIP: Spam, flyer/promo, forwarded broadcast, 2-person side chatter between others, or routine noise.\n\n"
                "Output ONLY ONE word: MUST, CURIOUS, or SKIP."
            )
            raw = brain.analyze_message_flash(prompt, task_label="Group Media Analysis")
            verdict = str(raw or "").strip().upper()
    except Exception:
        verdict = ""

    if "MUST" in verdict:
        return True, "MUST", "flash_context_expected"
    if "SKIP" in verdict:
        return True, "SKIP", "flash_low_relevance"
    return True, "CURIOUS", "active_group_all_media"


def _decide_group_media_reply(intent, priority="CURIOUS", engagement_score=0.5, level="balanced", warm_recent=False):
    """
    Decides whether Udo should actually SPEAK after inspecting an unmentioned group audio/image.
    Analyzing for memory is decoupled from talking — most CURIOUS inspections stay silent!
    """
    it = str(intent or "").strip().upper()
    if it in ("IRRELEVANT", "SIDE_CHAT", "NOISE"):
        return False
    if priority == "SKIP":
        return False
    if it == "ACCUSE_BOT":
        return True

    if priority == "MUST":
        base = {
            "ROAST_BOT": 0.85,
            "CHALLENGE": 0.78,
            "ACADEMIC": 0.65,
            "REQUEST": 0.65,
            "QUESTION": 0.60,
        }.get(it, 0.48)
    else:
        # Unmentioned CURIOUS media: stay quiet ~75-85% of the time even after checking it!
        base = {
            "ROAST_BOT": 0.70,
            "CHALLENGE": 0.45,
            "ACADEMIC": 0.32,
            "REQUEST": 0.30,
            "QUESTION": 0.28,
            "BANTER": 0.18,
            "TOPIC_BANTER": 0.16,
            "STORY": 0.14,
            "ROAST_OTHER": 0.10,
        }.get(it, 0.15)

    level_mult = {"chill": 0.65, "balanced": 1.0, "active": 1.30}.get(str(level or "balanced").lower(), 1.0)
    score_mult = 0.80 + (0.28 * min(1.0, max(0.0, float(engagement_score or 0.0))))
    warm_bonus = 0.03 if warm_recent else 0.0
    chance = min(0.85, max(0.05, (base * level_mult * score_mult) + warm_bonus))
    return random.random() < chance


_OBVIOUS_GROUP_NOISE_PHRASES = {
    "ok", "okay", "k", "kk", "lol", "lmao", "lmfao", "haha", "hahaha", "hehe", "dwl",
    "omo", "omor", "chai", "eh", "ehn", "hmm", "hm", "uhm", "yeah", "yea", "yes", "yep",
    "nah", "no", "nope", "true", "fr", "real", "same", "nice", "cool", "seen",
    "alright", "aight", "bet", "abeg", "nawa", "na wa", "wow", "damn", "mad",
    "wild", "crazy", "rip", "f", "w", "l", "bro", "guy", "man", "omo o", "na so",
    "for real", "exact", "exactly", "sure", "word", "facts", "mood", "same here",
    "na true", "i swear", "no wahala", "e go be", "yes o", "true talk", "my bad",
    "thanks", "thank you", "noted", "roger", "sharp", "valid", "fair enough",
    "amen", "hbd", "god bless", "god bless you", "happy birthday",
}


def _is_obvious_group_noise(message: str) -> bool:
    """
    Fast pre-filter for truly contentless group noise (empty strings, stickers,
    pure emojis, pure punctuation like '!!!!!!!', and 1-2 word filler like 'ok'/'lol'/'God bless you').
    Never blocks actual group conversation sentences or debates — those go to Flash Message Analysis!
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
    collapsed = " ".join(re.sub(r"(.)\1{2,}", r"\1", w) for w in alnum.split())
    if alnum in _OBVIOUS_GROUP_NOISE_PHRASES or collapsed in _OBVIOUS_GROUP_NOISE_PHRASES:
        return True
    if re.fullmatch(r"(?:ha|he|ja|ah|lo)+h?", collapsed.replace(" ", "")):
        return True
    return False


def analyze_group_intent_local(group_name, message, sender, quote_text=None):
    """
    Lightweight local fallback intent classifier used ONLY if the dedicated Flash
    Message Analysis lane is unavailable or all Flash keys are temporarily exhausted.
    """
    txt = str(message or "").strip()
    if len(txt) < 2 or _is_obvious_group_noise(txt):
        return "IRRELEVANT"

    low = txt.lower()
    if _IRRELEVANT_GROUP_START_RE.search(low) or _BROADCAST_GROUP_RE.search(low):
        return "IRRELEVANT"

    words = re.findall(r"[a-zA-Z0-9']+", low)
    word_count = len(words)
    if word_count == 0:
        return "IRRELEVANT"

    has_gaming = bool(_GAMING_CHALLENGE_RE.search(low))
    has_academic = bool(_ACADEMIC_TOPIC_RE.search(low))
    has_question = ("?" in txt) or bool(_OPEN_QUESTION_START_RE.search(low))
    has_request = bool(_REQUEST_GROUP_RE.search(low))

    if has_gaming:
        return "CHALLENGE"
    if has_academic and (has_question or has_request):
        return "ACADEMIC"
    if has_request and word_count >= 4:
        return "REQUEST"
    if has_question and word_count >= 4:
        return "QUESTION"
    if word_count < 5:
        return "IRRELEVANT"
    return "BANTER"


_ANALYZED_VO_MARKERS = (
    "[view once video sent by you",
    "[view once video analysis",
    "[view once photo sent by you",
    "[view once image analysis",
    "[view once voice note sent by you",
    "[view once transcript",
)

_ANALYZED_VIDEO_MARKERS = (
    "[view once video sent by you",
    "[view once video analysis",
    "[video sent by you",
    "[video analysis",
    "[video memory",
)


def _get_recent_history_tail(brain, group_name: str, limit: int = 30) -> str:
    try:
        hist = getattr(brain, "history", None)
        if hist and hasattr(hist, "get_full_context"):
            return str(hist.get_full_context(group_name, limit=limit) or "")
    except Exception:
        pass
    return ""


def _strip_log_body_for_media_check(line: str) -> str:
    """Strips timestamp, sender name, and `[Replying to: ...]` quote snippet so quotes don't look like new View Once events."""
    s = re.sub(r"^\[[^\]]+\]\s*", "", str(line or "").strip())
    if re.match(r"^[^:\[]{1,48}\s*\[Replying to:", s, flags=re.IGNORECASE):
        s = re.sub(r"^[^:\[]{1,48}\s*\[Replying to:.*\]:\s*", "", s, count=1, flags=re.IGNORECASE)
    else:
        s = re.sub(r"^[^:\[]{1,48}:\s*", "", s, count=1)
    return s.strip().lower()


def _has_analyzed_view_once_memory(brain, group_name: str) -> tuple:
    """
    Returns (found: bool, kind: str) for the MOST RECENT View Once event in `group_name`,
    checking persistent chat history (survives restarts) without re-opening or re-analyzing media.
    Skips `[Replying to: ...]` quote previews so replies to an analyzed View Once don't mask it.
    """
    if not brain or not group_name:
        return False, ""
    hist = _get_recent_history_tail(brain, group_name, limit=30)
    if hist:
        for raw_ln in reversed(hist.splitlines()):
            body = _strip_log_body_for_media_check(raw_ln)
            if not body:
                continue
            if "[view once video sent by you" in body or "[view once video analysis" in body:
                return True, "video"
            if "[view once photo sent by you" in body or "[view once image analysis" in body:
                return True, "image"
            if "[view once voice note sent by you" in body or "[view once transcript" in body:
                return True, "audio"
            # Stop if a newer *unanalyzed* View Once event arrived after any older analyzed one
            if body.startswith("[view once detected]") or body.startswith("[view once forwarded") or body.startswith("[view once sent by you"):
                return False, ""
    return False, ""


def _has_analyzed_video_memory(brain, group_name: str) -> bool:
    """True if a recent video in `group_name` is already cached in RAM or saved as an analysis in chat history."""
    if not brain or not group_name:
        return False
    try:
        if hasattr(brain, "get_last_video_cached"):
            vid = brain.get_last_video_cached(group_name)
            if vid and vid.get("analysis"):
                return True
    except Exception:
        pass
    hist_low = _get_recent_history_tail(brain, group_name, limit=30).lower()
    return any(m in hist_low for m in _ANALYZED_VIDEO_MARKERS)


def _is_recent_unseen_media_reaction(
    recent_history: str,
    message: str,
    has_vo_memory: bool = False,
    has_video_memory: bool = False,
) -> bool:
    """
    Detects short reactions right after an unseen [Video Attached] or [View Once Detected] in recent
    group history so Udo never organically chimes into media it hasn't analyzed (0 API calls).
    Skips saved/analyzed View Once and video memory entries.
    """
    hist_lines = [ln.strip().lower() for ln in str(recent_history or "").splitlines() if ln.strip()]
    if not hist_lines:
        return False
    tail = hist_lines[-2:]
    saw_unseen_vo = False
    saw_unseen_vid = False
    for ln in tail:
        body = _strip_log_body_for_media_check(ln)
        if any(m in body for m in _ANALYZED_VO_MARKERS) or any(m in body for m in _ANALYZED_VIDEO_MARKERS):
            continue
        if "[view once detected]" in body and not has_vo_memory:
            saw_unseen_vo = True
        if "[video attached]" in body and not has_video_memory:
            saw_unseen_vid = True
    if not (saw_unseen_vo or saw_unseen_vid):
        return False

    low = str(message or "").lower().strip()
    if _GAMING_CHALLENGE_RE.search(low) or _ACADEMIC_TOPIC_RE.search(low) or _REQUEST_GROUP_RE.search(low):
        return False
    words = re.findall(r"[a-zA-Z0-9']+", low)
    if len(words) <= 9:
        return True
    if any(k in low for k in ("this video", "the video", "that video", "this clip", "that clip", "view once", "he would", "she would", "watch this")):
        return True
    return False


def get_ai_intent(brain, group_name, message, sender, quote_text=None):
    """
    Priority #1: Dedicated Gemini Decision 1 lane (brain.decide_choice — 200 RPM / 10k RPD free/key,
    ~325ms, calibrated probabilities + confidence gating to crush false-positive group replies).
    Priority #2: Separate Gemini Flash-Lite Message Analysis lane (brain.analyze_message_flash).
    Priority #3: Lightweight local fallback (analyze_group_intent_local).
    """
    txt = str(message or "").strip()
    if len(txt) < 2 or _is_obvious_group_noise(txt):
        try:
            brain._last_intent_source = "⏭️ [Noise Pre-Filter]"
        except Exception:
            pass
        return "IRRELEVANT"

    low = txt.lower()
    if _BROADCAST_GROUP_RE.search(low):
        try:
            brain._last_intent_source = "⏭️ [Broadcast Pre-Filter]"
        except Exception:
            pass
        return "IRRELEVANT"

    recent_history = ""
    try:
        recent_history = brain.history.get_full_context(group_name, limit=6) or ""
    except Exception:
        recent_history = ""

    _tail_low = "\n".join(str(recent_history).splitlines()[-2:]).lower()
    _has_vo_mem = False
    _has_vid_mem = False
    if "[view once detected]" in _tail_low:
        _has_vo_mem, _ = _has_analyzed_view_once_memory(brain, group_name)
    if "[video attached]" in _tail_low:
        _has_vid_mem = _has_analyzed_video_memory(brain, group_name)

    if _is_recent_unseen_media_reaction(
        recent_history,
        txt,
        has_vo_memory=_has_vo_mem,
        has_video_memory=_has_vid_mem,
    ):
        try:
            brain._last_intent_source = "⏭️ [Unseen Media Reaction Skip]"
        except Exception:
            pass
        return "IRRELEVANT"

    # Priority #1: Gemini Decision 1 calibrated choice classifier
    try:
        if hasattr(brain, "decide_choice"):
            intent_input = (
                f"Group: {group_name}\n"
                f"Sender: {sender}\n"
                f"Message: \"{txt[:350]}\""
                + (f"\nQuoted message: \"{str(quote_text)[:160]}\"" if quote_text else "")
                + (f"\nRecent group history:\n{recent_history.strip()}" if recent_history.strip() else "")
            )
            dec_res = brain.decide_choice(
                text_input=intent_input,
                instructions=(
                    f"Classify whether {Config.MY_NAME} (aka {', '.join(Config.MY_NICKNAMES)}) has a clear reason "
                    f"to join this WhatsApp group message. Normal humans stay silent on ~80-85% of messages, "
                    f"so pick IRRELEVANT unless there is a strong reason to speak."
                ),
                criteria={
                    "IRRELEVANT": "2-person side chats, reactions to unseen videos/view-once media, passing remarks, agreements, greetings/blessings, Merry Christmas/Xmas/holiday/festive wishes, promos, admin notices, or anything Udo should quietly skip.",
                    "ACADEMIC": "Genuine school, exam, assignment, timetable, coding, IT, or SIWES question or useful discussion.",
                    "CHALLENGE": "Gaming talk (eFootball, FIFA, CODM), 1v1 challenge, squad lineup, or match room code.",
                    "REQUEST": "Someone asking the whole group for help, info, notes, materials, or a favor.",
                    "QUESTION": "An open question addressed to the whole group that Udo can sensibly answer.",
                    "ROAST_BOT": "Directly teasing, joking about, or calling out Udo specifically (not about being an AI).",
                    "ACCUSE_BOT": (
                        f"Saying, implying, joking, or suspecting that {Config.MY_NAME}/Udo/Dani is an AI, a bot, ChatGPT, "
                        "or that AI/a bot is texting or replying for him — even if said to someone else ABOUT him "
                        "(e.g. 'na AI de chat for Dani', 'thank you AI', 'I noticed he just dey talk anyhow', 'this one na bot'). "
                        "General talk about AI that is not about him does NOT count."
                    ),
                    "BANTER": "Standout whole-group joke or hot football/campus debate where Udo genuinely has something sharp to add, not a 2-person side comment.",
                },
                task_label="Group Relevance Decision",
            )
            if dec_res:
                d_choice = str(dec_res.get("choice") or "IRRELEVANT").upper()
                d_conf = float(dec_res.get("confidence") or 0.0)
                d_probs = dec_res.get("probabilities") or {}
                p_irr = float(d_probs.get("IRRELEVANT", 0.0))
                p_acc = float(d_probs.get("ACCUSE_BOT", 0.0))
                d_key = int(dec_res.get("key_num") or 1)
                d_ms = int(dec_res.get("latency_ms") or 0)
                d_lbl = "Decision 2" if "decision-2" in str(dec_res.get("model") or "").lower() else "Decision 1"

                # Bot/AI accusations about Dani are high-stakes: a real person always
                # denies them, so they skip the strict "stay silent" gate.
                if (d_choice == "ACCUSE_BOT" and (d_conf >= 0.35 or p_acc >= 0.30)) or p_acc >= 0.40:
                    final_intent = "ACCUSE_BOT"
                    tag = f"⚡ [{d_lbl} | Key #{d_key} | {d_ms}ms | ACCUSE_BOT p={p_acc:.2f}]"
                elif d_choice == "IRRELEVANT":
                    final_intent = "IRRELEVANT"
                    tag = f"⚡ [{d_lbl} | Key #{d_key} | {d_ms}ms | conf={d_conf:.2f}]"
                elif d_conf < 0.60 or p_irr >= 0.38:
                    final_intent = "IRRELEVANT"
                    tag = f"⚡ [{d_lbl} | Key #{d_key} | {d_ms}ms | gated {d_choice} conf={d_conf:.2f} p_irr={p_irr:.2f}]"
                else:
                    final_intent = d_choice
                    tag = f"⚡ [{d_lbl} | Key #{d_key} | {d_ms}ms | conf={d_conf:.2f}]"
                try:
                    brain._last_intent_source = tag
                except Exception:
                    pass
                return final_intent
    except Exception:
        pass

    # Priority #2: Fallback to Flash-Lite Message Analysis lane
    extra_context = ""
    if recent_history.strip():
        extra_context += f"\n[Recent Group History:\n{recent_history.strip()}]\n"
    if quote_text:
        extra_context += f"\n[User is quote-replying to: \"{str(quote_text)[:160]}\"]"

    prompt = (
        f"You are a STRICT relevance filter for {Config.MY_NAME} (aka {', '.join(Config.MY_NICKNAMES)}) "
        f"in the WhatsApp group \"{group_name}\".\n"
        f"Message from {sender}: \"{txt[:350]}\"{extra_context}\n\n"
        "IMPORTANT: A real human in a WhatsApp group stays SILENT on ~80-85% of messages. "
        "DEFAULT to IRRELEVANT unless there is a clear, worthwhile reason for Udo to speak!\n\n"
        "Classify into ONE category:\n"
        "1. ACADEMIC - Genuine school/exam/assignment/timetable/coding/IT/SIWES question or helpful discussion.\n"
        "2. CHALLENGE - Gaming (eFootball/FIFA/CODM), 1v1, squad talk, or room code.\n"
        "3. REQUEST - Someone asking the whole group for help, info, notes, or a favor.\n"
        "4. QUESTION - An open question to the whole group that Udo can sensibly answer.\n"
        "5. ROAST_BOT - Directly teasing, joking about, or calling out Udo (not about being an AI).\n"
        "5b. ACCUSE_BOT - Saying/implying/joking that Udo/Dani is an AI, bot, or ChatGPT, or that AI texts for him — even if said to someone else about him (general AI talk does NOT count).\n"
        "6. BANTER - Standout whole-group joke, hot football/campus debate, or open topic where Udo genuinely has something sharp to add (NOT a 2-person side comment or reaction to an unseen video).\n"
        "7. IRRELEVANT (STRONG DEFAULT) - Output IRRELEVANT for ALL of these:\n"
        "   - 2-person side exchanges or someone quoting another member's story/comment (e.g. 'I'm sure he would', 'oh how i wish it was 7k', 'I go wait for moviebox', 'you know where me come from').\n"
        "   - ANY reaction or comment about an unseen [Video Attached] or [View Once Detected] (Udo CANNOT watch videos and must NEVER chime in or ask what a video is about!).\n"
        "   - Agreements, closing remarks, passing reactions, politics rants, generic greetings/blessings ('God bless you', 'Happy Sunday', 'HBD', 'Merry Christmas', 'Happy Xmas', 'Season's Greetings', 'Happy Holidays'), attendance/admin notices, promos/ads/broadcasts, or low-value filler.\n\n"
        "Output ONLY ONE word: IRRELEVANT, ACADEMIC, CHALLENGE, REQUEST, QUESTION, ROAST_BOT, ACCUSE_BOT, or BANTER."
    )

    try:
        if hasattr(brain, "analyze_message_flash"):
            raw = brain.analyze_message_flash(prompt, task_label="Group Relevance")
            if raw:
                a_model = getattr(brain, "analysis_model_name", "flash")
                a_key_num = int(getattr(brain, "analysis_key_index", 0)) + 1
                try:
                    brain._last_intent_source = f"🔎 [Flash Fallback | {a_model} Key #{a_key_num}]"
                except Exception:
                    pass
                cleaned = str(raw).strip().upper().replace(".", "")
                for label in ("ACCUSE_BOT", "IRRELEVANT", "ACADEMIC", "CHALLENGE", "REQUEST", "ROAST_BOT", "QUESTION", "BANTER"):
                    if label in cleaned:
                        return label
                if "NOISE" in cleaned or "IGNORE" in cleaned or "SKIP" in cleaned or "CLOSER" in cleaned:
                    return "IRRELEVANT"
                if "STORY" in cleaned or "ROAST" in cleaned:
                    return "BANTER"
    except Exception:
        pass

    try:
        brain._last_intent_source = "🧠 [Local Intent Fallback]"
    except Exception:
        pass
    return analyze_group_intent_local(group_name, message, sender, quote_text=quote_text)


def _is_explicit_bot_mention(message, is_explicit_tag=False):
    """Checks ONLY for explicit WhatsApp @tag or nickname mention (excludes passive quote-replies)."""
    msg_lower = str(message or "").lower()

    # Check Explicit @Tag
    for nick in Config.MY_NICKNAMES:
        if re.search(rf"@\s*{re.escape(nick.lower())}\b", msg_lower):
            return True, f"@Tag ({nick})"

    if is_explicit_tag:
        return True, "@Tag (WhatsApp)"

    # Check Plain Name
    for nick in Config.MY_NICKNAMES:
        if re.search(rf"\b{re.escape(nick.lower())}\b", msg_lower):
            return True, f"Nickname ({nick})"

    return False, None


def _is_bot_mentioned(message, is_quote_reply_to_me, is_explicit_tag=False):
    """Checks if the bot was explicitly tagged, mentioned, or quote-replied to."""
    explicit, reason = _is_explicit_bot_mention(message, is_explicit_tag=is_explicit_tag)
    if explicit:
        return True, reason

    if is_quote_reply_to_me:
        return True, "Quote Reply"

    return False, None


def _should_reply_to_quote_of_me(brain, group_name, sender, message, quote_text=None, now=None):
    """
    Decides whether a PASSIVE quote-reply to Udo's previous group message (with no explicit @tag/name)
    actually deserves another reply, or if Udo should let the thread end naturally like a normal human.
    Returns (should_reply: bool, reason: str).
    """
    txt = str(message or "").strip()
    if not txt or _is_obvious_group_noise(txt):
        return False, "short_closer_skip"

    has_question = "?" in txt

    # No turn cap: conversations can go on as long as they naturally do. The conversation-aware
    # Decision below (not a counter) decides whether the exchange is genuinely over.

    # Direct question quoting Udo -> answer it!
    if has_question:
        return True, "direct_question_to_me"

    q_preview = str(quote_text or "").strip()[:160]

    # Give the judge the actual conversation (not just one line) so it can see whether the thread is alive.
    convo_lines = [ln.strip() for ln in _get_recent_history_tail(brain, group_name, limit=10).splitlines() if ln.strip()]
    convo_block = "\n".join(ln[:220] for ln in convo_lines[-10:])

    # Priority #1: Gemini Decision 1 calibrated quote-reply closer check
    try:
        if hasattr(brain, "decide_choice"):
            quote_input = (
                f"Group: {group_name}\n"
                + (f"Recent conversation (oldest -> newest; 'Me'/'You' = {Config.MY_NAME}):\n{convo_block}\n\n" if convo_block else "")
                + (f"Quoted {Config.MY_NAME} message: \"{q_preview}\"\n" if q_preview else "")
                + f"{sender}'s new reply to {Config.MY_NAME}: \"{txt[:260]}\""
            )
            dec_res = brain.decide_choice(
                text_input=quote_input,
                instructions=(
                    f"{sender} just quote-replied to {Config.MY_NAME} in an ongoing group conversation. "
                    f"Read the whole conversation and decide whether a normal friend in {Config.MY_NAME}'s position "
                    f"would naturally keep talking, or whether the exchange is genuinely over."
                ),
                criteria={
                    "NEEDS_REPLY": (
                        f"The conversation is still alive: {sender} is responding to {Config.MY_NAME}'s point, pushing back, "
                        "explaining or justifying themselves, opening up or sharing feelings, asking or requesting something "
                        "(even without a question mark), or teasing/challenging — a real friend would naturally answer."
                    ),
                    "CLOSER": (
                        "The exchange is genuinely winding down: bare agreement or acknowledgment ('true', 'ok', 'fr'), "
                        "laughter or emoji reaction, thanks/bye, or a final wrap-up that leaves nothing to respond to."
                    ),
                },
                task_label="Quote-Reply Decision",
            )
            if dec_res:
                d_choice = str(dec_res.get("choice") or "CLOSER").upper()
                d_conf = float(dec_res.get("confidence") or 0.0)
                d_key = int(dec_res.get("key_num") or 1)
                d_ms = int(dec_res.get("latency_ms") or 0)
                is_d2 = "decision-2" in str(dec_res.get("model") or "").lower()
                d_lbl = "Decision 2" if is_d2 else "Decision 1"
                d_tag = "decision2" if is_d2 else "decision1"
                print(
                    f"   ⚡ [{d_lbl} | Key #{d_key} | {d_ms}ms | conf={d_conf:.2f}] "
                    f"Quote-Reply '{group_name}' -> {d_choice} (ctx {len(convo_lines[-10:])} lines)"
                )
                if d_choice == "NEEDS_REPLY" and d_conf >= 0.62:
                    return True, f"{d_tag}_needs_reply_{d_conf:.2f}"
                return False, f"{d_tag}_closer_skip_{d_conf:.2f}"
    except Exception:
        pass

    # Priority #2: Fallback to Flash-Lite lane if Decision 1 is unavailable
    prompt = (
        f"You are judging whether {Config.MY_NAME} should keep talking in the WhatsApp group \"{group_name}\".\n"
        + (f"Recent conversation (oldest -> newest; 'Me'/'You' = {Config.MY_NAME}):\n{convo_block}\n\n" if convo_block else "")
        + f"{sender} quote-replied to {Config.MY_NAME}'s message"
        + (f" (\"{q_preview}\")" if q_preview else "")
        + f" with: \"{txt[:260]}\"\n\n"
        "Read the whole conversation. Would a normal friend naturally keep talking, or is the exchange genuinely over?\n"
        f"- NEEDS_REPLY: The conversation is still alive — they respond to {Config.MY_NAME}'s point, push back, explain or justify themselves, "
        "open up or share feelings, ask or request something (even without '?'), or tease/challenge.\n"
        "- CLOSER: The exchange is genuinely winding down — bare agreement ('yeah', 'true', 'fr'), a laugh/emoji reaction ('lmaoo'), "
        "thanks/bye, or a final wrap-up that leaves nothing to respond to.\n\n"
        "Output ONLY ONE word: NEEDS_REPLY or CLOSER."
    )
    try:
        if hasattr(brain, "analyze_message_flash"):
            raw = brain.analyze_message_flash(prompt, task_label="Quote-Reply Check")
            verdict = str(raw or "").strip().upper()
            if "NEEDS_REPLY" in verdict:
                return True, "flash_needs_reply"
            return False, "flash_closer_skip"
    except Exception:
        pass

    return False, "closer_default_skip"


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
    """
    Determines if Udo should chime in organically once Flash-Lite Message Analysis has confirmed
    the message is relevant (IRRELEVANT / NOISE always returns False).
    """
    if str(intent or "").upper() == "ACCUSE_BOT":
        return True
    probabilities = {
        "ROAST_BOT": 0.85,
        "CHALLENGE": 0.80,
        "ACADEMIC": 0.55,
        "REQUEST": 0.50,
        "QUESTION": 0.45,
        "BANTER": 0.25,
        "TOPIC_BANTER": 0.20,
        "STORY": 0.20,
        "ROAST_OTHER": 0.15,
        "IRRELEVANT": 0.0,
        "SIDE_CHAT": 0.0,
        "NOISE": 0.0,
    }
    base = probabilities.get(intent, 0.0)
    if base <= 0.0:
        return False

    level_mult = {"chill": 0.65, "balanced": 1.0, "active": 1.35}.get(str(level or "balanced").lower(), 1.0)
    score_mult = 0.75 + (0.35 * min(1.0, max(0.0, float(engagement_score or 0.0))))
    warm_bonus = 0.04 if warm_recent else 0.0

    chance = min(0.85, max(0.06, (base * level_mult * score_mult) + warm_bonus))
    return random.random() < chance


_QUOTE_STOPWORDS = frozenset({
    "that", "this", "with", "from", "have", "what", "when", "where", "your", "they", "them",
    "then", "there", "their", "about", "would", "could", "should", "just", "like", "know",
    "think", "really", "dont", "cant", "wont", "going", "being", "been", "were", "will",
    "make", "wetin", "abeg", "very", "more", "some", "here", "even", "still", "well", "good",
    "time", "people", "thing", "things", "said", "want", "need", "only", "also", "much",
    "because", "before", "after", "into", "over", "than", "then", "does", "didnt", "youre",
    "thats", "theyre", "voice", "note", "image", "attached", "system",
})


def _extract_content_words(text: str) -> set:
    words = re.findall(r"[a-zA-Z]{4,}", str(text or "").lower())
    return {w for w in words if w not in _QUOTE_STOPWORDS}


def _confirm_group_quote_target(brain, locked_quote: dict, reply_text: str, recent_candidates: list = None):
    """
    100% LOCAL, ZERO-API-COST post-generation quote verifier (Lock -> Think -> Local Verify):
    Confirms Udo's drafted reply hasn't drifted onto a different recent group message:
    1. Rejects replies that explicitly call out a DIFFERENT recent sender's unique name.
    2. Rejects replies that have strong keyword overlap (>= 2 distinctive words) with a DIFFERENT
       recent candidate and ZERO overlap with the locked text target.
    3. Otherwise confirms the pre-think locked message [1] (verified again at socket send time).
    Returns (confirmed: bool, final_quote_id: str, final_quote_text: str, reason: str).
    """
    locked_id = str((locked_quote or {}).get("msg_id") or "").strip()
    locked_sender = str((locked_quote or {}).get("sender") or "").strip()
    locked_text = str((locked_quote or {}).get("text") or "").strip()
    locked_raw_text = str((locked_quote or {}).get("raw_text") or locked_text).strip()

    if not locked_id:
        return True, "", "", "no_quote_id"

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

    if len(candidates) <= 1:
        return True, locked_id, locked_raw_text, "single_candidate_locked"

    reply_visible = re.sub(
        r"\[(?:CROSS_CHAT_SEND|GENERATE_IMAGE|CREATE_PDF|VISUAL_ANALYSIS|VIDEO_ANALYSIS|TRANSCRIPT|MEMORY|CONTACT)\s*:[^\]]*\]",
        " ",
        str(reply_text or ""),
        flags=re.IGNORECASE | re.DOTALL,
    )
    reply_low = reply_visible.lower()
    locked_sender_low = locked_sender.lower()
    locked_text_low = locked_text.lower()

    # 1. Catch obvious wrong-sender callouts (e.g. locked to Chizaram, reply addresses @Philip)
    for other in candidates[1:]:
        o_sender = str(other.get("sender") or "").strip()
        if not o_sender or o_sender.lower() == locked_sender_low:
            continue
        first_tok = re.sub(r"[^a-zA-Z]", "", o_sender.split()[0]).lower() if o_sender.split() else ""
        if (
            len(first_tok) >= 4
            and first_tok not in _QUOTE_STOPWORDS
            and first_tok not in locked_sender_low
            and first_tok not in locked_text_low
        ):
            if re.search(rf"(?:@\s*|\b){re.escape(first_tok)}\b", reply_low):
                return False, "", "", f"local_wrong_sender_{first_tok}"

    # 2. Catch obvious topic drift onto a different recent text candidate
    is_media_target = any(tag in locked_text_low for tag in ("[voice note]", "[image attached]", "[document"))
    if not is_media_target:
        reply_words = _extract_content_words(reply_text)
        locked_words = _extract_content_words(locked_text)
        if len(reply_words) >= 2 and len(locked_words) >= 3 and len(reply_words & locked_words) == 0:
            for other in candidates[1:]:
                other_words = _extract_content_words(other.get("text", ""))
                if len(reply_words & other_words) >= 2:
                    return False, "", "", "local_topic_drift_mismatch"

    return True, locked_id, locked_raw_text, "confirmed_locked_local"


def handle_group(bot, brain, group_name, sender, message, vip_image, quote_element=None, quote_text=None,
                 is_quote_reply_to_me=False, is_target_group=False, document_path=None, audio_path=None,
                 quote_id=None, engagement_profile=None, bot_settings=None,
                 recent_group_candidates=None, raw_quote_text=None, media_meta=None,
                 freshness_probe=None, analysis_only=False):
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

    # Respect explicit Mute / Archived override completely
    if manual_mode in ("muted", "archived"):
        return None

    # Per-group / per-sender Contact Rules (Observe-Only / Muted / VIP Instant)
    group_contact_rule = None
    sender_contact_rule = None
    try:
        _db_cr = getattr(getattr(brain, "history", None), "db", None)
        if _db_cr is None:
            from database import UdoDB
            _db_cr = UdoDB()
        if hasattr(_db_cr, "get_contact_rule"):
            group_contact_rule = _db_cr.get_contact_rule(
                name=group_name,
                jid=str(getattr(bot, "current_jid", "") or ""),
            )
            sender_contact_rule = _db_cr.get_contact_rule(name=sender)
    except Exception:
        group_contact_rule = None
        sender_contact_rule = None

    if group_contact_rule and group_contact_rule.get("mode") in ("muted", "observe_only"):
        print(f"   👁️ Group Rule ({group_contact_rule.get('mode')}) active for '{group_name}'. Learning context silently (0 replies).")
        return None
    if sender_contact_rule and sender_contact_rule.get("mode") == "muted":
        print(f"   🔇 Sender Muted Rule active for '{sender}' in '{group_name}'. Ignoring.")
        return None
    is_vip_instant_group = bool(
        (group_contact_rule and group_contact_rule.get("mode") == "vip_instant")
        or (sender_contact_rule and sender_contact_rule.get("mode") == "vip_instant")
    )
    if is_vip_instant_group and manual_mode == "auto":
        manual_mode = "active"

    meta = media_meta if isinstance(media_meta, dict) else {}
    media_type = str(meta.get("media_type") or "").strip().lower()
    if not media_type:
        if "[view once" in msg_lower:
            media_type = "viewonce"
        elif "[video attached]" in msg_lower:
            media_type = "video"
        elif audio_path or "[voice note]" in msg_lower:
            media_type = "audio"
        elif vip_image is not None or "[image attached]" in msg_lower:
            media_type = "image"
        elif document_path or "[document attached" in msg_lower:
            media_type = "document"

    media_msg_id = str(meta.get("msg_id") or locked_quote["msg_id"] or "").strip()
    media_seconds = int(meta.get("media_seconds") or 0)
    quoted_msg_id = str(meta.get("quoted_msg_id") or "").strip()
    quoted_media_type = str(meta.get("quoted_media_type") or "").strip().lower()

    # --- 1. EXPLICIT MENTION vs PASSIVE QUOTE-REPLY CHECK ---
    is_explicit_mention, explicit_reason = _is_explicit_bot_mention(
        message, is_explicit_tag=bool(meta.get("mentioned_bot"))
    )
    is_passive_quote_reply = bool(is_quote_reply_to_me and not is_explicit_mention)
    is_mentioned = bool(is_explicit_mention or is_passive_quote_reply)
    trigger_reason = explicit_reason if is_explicit_mention else ("Quote Reply" if is_passive_quote_reply else None)

    # --- 1B. UNSEEN MEDIA GUARD (VIEW ONCE LOCKED; DIRECT-MENTION SHORT VIDEOS <= 60s ANALYZED ON-DEMAND!) ---
    q_low = str(quote_text or "").lower()
    is_view_once_msg = (media_type == "viewonce") or ("[view once" in msg_lower)
    is_video_msg = (media_type == "video") or ("[video attached]" in msg_lower)
    is_quoting_view_once = (quoted_media_type == "viewonce") or ("[view once" in q_low)
    is_quoting_video = (quoted_media_type == "video") or ("[video attached]" in q_low)
    group_video_context = ""

    has_vo_mem, vo_mem_kind = (
        _has_analyzed_view_once_memory(brain, group_name)
        if (is_quoting_view_once and not is_view_once_msg)
        else (False, "")
    )
    if is_quoting_view_once and has_vo_mem:
        print(f"   🧠 [View Once Memory] '{group_name}': using stored {vo_mem_kind or 'media'} analysis from memory (0 re-analysis).")

    if is_view_once_msg or (is_quoting_view_once and not has_vo_mem):
        is_forwarded_vo = "[view once forwarded" in msg_lower
        vo_file = str(meta.get("view_once_file_path") or "").strip()
        vo_inner = str(meta.get("view_once_inner_type") or "").strip().lower()
        vo_ptt = bool(meta.get("view_once_ptt", False))
        learned_active_vo = auto_learn_on and (learned_score >= 0.30 or warm_recent)
        is_active_vo_group = bool(
            manual_mode == "active"
            or (manual_mode == "auto" and learned_active_vo)
        )
        should_deliver_vo = bool(
            is_explicit_mention
            or (is_forwarded_vo and vo_file and is_active_vo_group)
        )
        if should_deliver_vo:
            if bool(meta.get("vo_handled_async")):
                return "[VIEWONCE_ADMIN_HOLD]"
            from admin_notifier import AdminNotifier
            tag_lbl = "View Once Mention" if is_explicit_mention else "View Once"
            print(f"   {'🔓' if is_forwarded_vo else '🙈'} [Group View Once] In '{group_name}' by {sender} — holding silently (no excuse) & forwarding to Admin.")
            status_note = (
                "✅ *Opened copy delivered here (backed up to self-chat).* _Swipe-reply *analyze* for full breakdown (0 tokens until asked)._"
                if (is_forwarded_vo and vo_file)
                else (
                    "✅ *Opened copy forwarded to your WhatsApp self-chat.*"
                    if is_forwarded_vo
                    else "⚠️ WhatsApp withheld View Once media on this Web session — open WhatsApp on your phone to view."
                )
            )
            vo_meta = {
                "source_chat": group_name,
                "source_jid": str(getattr(bot, "current_jid", "") or ""),
                "is_group": True,
                "sender": sender,
                "source_msg_id": str(quote_id or meta.get("msg_id") or ""),
                "source_text": str(raw_quote_text or message or "")[:240],
            }
            if is_forwarded_vo and vo_file:
                vo_meta["media_file"] = vo_file
                vo_meta["media_type"] = vo_inner
                vo_meta["media_as_ptt"] = vo_ptt
            AdminNotifier.queue_notification(
                f"{'🔓' if is_forwarded_vo else '🙈'} *{tag_lbl} in '{group_name}'*\n"
                f"From: *{sender}*\n"
                f"Msg: \"{message[:140]}\"\n"
                f"{status_note}\n\n"
                f"👆 *Udo held silently (no excuse sent).* Reply here to quote-reply in '{group_name}'.",
                meta=vo_meta,
            )
            return "[VIEWONCE_ADMIN_HOLD]"
        print(f"   ⏭️ [Unseen Media Skip] '{group_name}': skipping unseen viewonce message/reaction (0 API calls)")
        return "[QUOTE_CLOSER_SKIP]" if is_passive_quote_reply else None

    if is_video_msg or (is_quoting_video and not _has_analyzed_video_memory(brain, group_name)):
        _is_active_vid_grp = bool(
            manual_mode == "active"
            or (manual_mode == "auto" and auto_learn_on and (learned_score >= 0.30 or warm_recent))
        )
        _vid_direct = bool(is_explicit_mention or is_passive_quote_reply)
        # Active groups: analyse ALL videos (silently into memory unless addressed).
        # Non-active groups: only when Udo is directly mentioned / quoted.
        if _is_active_vid_grp or (_vid_direct and not analysis_only):
            target_vid_id = str(quote_id or meta.get("msg_id") or "") if is_video_msg else str(meta.get("quoted_msg_id") or "")
            vid_secs = int(meta.get("media_seconds") or 0) if is_video_msg else 0
            vid_bytes = int(meta.get("media_bytes") or 0) if is_video_msg else 0
            vid_analyzed = False
            skip_reason = ""
            if target_vid_id and hasattr(bot, "download_media") and hasattr(brain, "analyze_whatsapp_video"):
                if is_video_msg and vid_secs > 60:
                    skip_reason = f"{vid_secs}s > 60s limit"
                elif is_video_msg and vid_bytes > (16 * 1024 * 1024):
                    skip_reason = f"{vid_bytes / (1024 * 1024):.1f} MB > 16 MB limit"
                else:
                    dl = bot.download_media(target_vid_id, "video")
                    if isinstance(dl, dict) and dl.get("ok") and dl.get("file_path"):
                        _vid_lbl = "direct-mention" if _vid_direct else "active-group"
                        print(f"   🎬 [Group Video] Analyzing {_vid_lbl} video in '{group_name}' via Gemma 4 + Transcribe 1...")
                        vres = brain.analyze_whatsapp_video(
                            video_path=dl["file_path"],
                            chat_name=group_name,
                            sender=sender,
                            caption=message.replace("[Video Attached]", "").strip(),
                            is_group=True,
                            is_owner=False,
                            media_seconds=int(dl.get("seconds") or vid_secs or 0),
                            is_gif=bool(dl.get("is_animated")),
                        )
                        if vres.get("ok") and vres.get("analysis"):
                            v_dur = int(round(float(vres.get("duration_sec") or vid_secs or 0)))
                            v_tr = vres.get("transcript") or ""
                            group_video_context = (
                                f"\n\n[WHATSAPP VIDEO WATCHED ({v_dur}s group clip from {sender})]:\n"
                                f"Visuals & Scenes: {vres['analysis']}\n"
                                + (f'Spoken Audio Transcript: "{v_tr}"\n' if v_tr else "")
                                + "(You JUST watched this group video. Reply briefly and naturally in 1 casual sentence to what actually happened — "
                                  "NEVER claim you cannot watch videos!)"
                            )
                            vid_analyzed = True
                        else:
                            skip_reason = str(vres.get("error") or "analysis_failed")
                    else:
                        skip_reason = str((dl or {}).get("error") or "download_failed")
            if analysis_only and vid_analyzed:
                return "[PAUSED_ANALYZED]"
            if not vid_analyzed:
                if is_explicit_mention:
                    from admin_notifier import AdminNotifier
                    why_line = f"Note: {skip_reason}\n" if skip_reason else ""
                    print(f"   🎥 [Group Video] Explicitly tagged in '{group_name}' by {sender} ({skip_reason or 'unwatched'}) — holding silently & notifying Admin.")
                    AdminNotifier.queue_notification(
                        f"🎥 *Video Mention in '{group_name}'*\n"
                        f"From: *{sender}*\n"
                        f"{why_line}"
                        f"Msg: \"{message[:140]}\"\n\n"
                        f"👆 *Udo held silently (no excuse sent).* Reply here to quote-reply in '{group_name}', or open WhatsApp to view.",
                        meta={
                            "source_chat": group_name,
                            "source_jid": str(getattr(bot, "current_jid", "") or ""),
                            "is_group": True,
                            "sender": sender,
                            "source_msg_id": str(quote_id or meta.get("msg_id") or ""),
                            "source_text": str(raw_quote_text or message or "")[:240],
                        },
                    )
                    return "[VIDEO_ADMIN_HOLD]"
                if not _vid_direct:
                    print(f"   ⏭️ [Group Video Skip] '{group_name}': active-group video not watchable ({skip_reason or 'unwatched'})")
                    return None
                print(f"   ⏭️ [Group Video Skip] '{group_name}': skipping passive video quote ({skip_reason or 'unwatched'})")
                return "[QUOTE_CLOSER_SKIP]"
            if not _vid_direct:
                print(f"   🤫 [Group Video] '{group_name}': watched {sender}'s video into memory — normal reply decision follows.")
        else:
            print(f"   ⏭️ [Unseen Media Skip] '{group_name}': non-active group video, not addressed to Udo (0 API calls)")
            return None

    # --- 2. LEARNED / CONFIGURED GROUP ENGAGEMENT FILTER ---
    if manual_mode == "active":
        is_engaged_group = True
        effective_score = max(0.85, learned_score)
    elif manual_mode == "mentions_only":
        is_engaged_group = False
        effective_score = 0.0
    else:
        # Auto mode: engage strictly if Udo learned you actively chat here (score >= 0.30 or warm_recent)
        learned_active = auto_learn_on and (learned_score >= 0.30 or warm_recent)
        is_engaged_group = bool(learned_active)
        effective_score = learned_score if learned_active else 0.0

    # Owner policy: Udo ANALYSES every message in every non-archived group (archived groups never
    # reach handle_group — 0 AI upstream). "Active" only controls media: images / voice notes /
    # videos are downloaded & analysed in active groups only (or when Udo is directly addressed).
    # Explicit "mentions_only" mode keeps analysing text but only REPLIES when Udo is mentioned.
    mentions_only_group = (manual_mode == "mentions_only")

    # --- 3. SECURITY & BANS ---
    if not _passes_security_and_bans(bot, group_name, sender, message, is_mentioned):
        return None

    if (
        is_mentioned
        and media_type not in ("audio", "image")
        and hasattr(brain, "is_festive_holiday_wish")
        and brain.is_festive_holiday_wish(sender, message, quote_text=quote_text, is_group=True)
    ):
        print(f"   🎄 [Group Festive Skip] '{group_name}' ({sender}): ignoring festive/holiday wish silently.")
        return "[FESTIVE_SILENT]"

    # --- 3B. PASSIVE QUOTE-REPLY RESTRAINT (Break ping-pong loops & skip closing filler!) ---
    if is_passive_quote_reply and media_type not in ("audio", "image"):
        keep_reply, qr_reason = _should_reply_to_quote_of_me(
            brain=brain,
            group_name=group_name,
            sender=sender,
            message=message,
            quote_text=quote_text,
        )
        if not keep_reply:
            print(f"   ⏭️ [Quote-Reply Skip] '{group_name}' ({qr_reason}) — letting thread end naturally.")
            return "[QUOTE_CLOSER_SKIP]"
        trigger_reason = f"Quote Reply ({qr_reason})"

    # Track non-mentioned group message count locally (0 API cost)
    if not is_mentioned:
        _note_group_message_seen(group_name)
        # No freshness skip: older messages (even when newer ones arrived) are analysed too.

    # --- 4. ON-DEMAND GROUP MEDIA CURIOSITY & DEDICATED FLASH MESSAGE ANALYSIS ---
    should_reply = False
    silent_media_only = False
    audio_dl_started_at = 0.0
    intent = None
    media_priority = ""
    active_audio_path = audio_path
    active_doc_path = document_path
    img_to_analyze = vip_image
    is_quoting_other = bool(
        quote_text and str(quote_text).strip() and not is_quote_reply_to_me and not is_explicit_mention
    )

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
                is_quoting_other=is_quoting_other,
                engagement_score=effective_score,
                level=engagement_level,
                warm_recent=warm_recent,
                media_seconds=media_seconds,
                is_active_group=is_engaged_group,
            )
            dur_note = f", {media_seconds}s" if media_seconds > 0 else ""
            print(f"   🎧 [Group Audio] '{group_name}' ({sender}{dur_note}) -> {media_priority} ({cur_reason})")
            if not want_dl:
                print("   ⏭️ [Group Audio] Skipping download (Udo passed on listening).")
                return None

            audio_dl_started_at = time.time()
            if not active_audio_path and media_msg_id and hasattr(bot, "download_media"):
                dl = bot.download_media(media_msg_id, media_type="audio")
                if dl.get("ok") and dl.get("file_path"):
                    active_audio_path = dl["file_path"]
                    if not is_mentioned:
                        _mark_group_media_download(group_name)
                    kb = float(dl.get("bytes") or 0) / 1024.0
                    print(f"   📥 [Group Audio] Downloaded on-demand ({kb:.1f} KB): {os.path.basename(active_audio_path)}")
                    if hasattr(bot, "_emit_activity"):
                        bot._emit_activity("sys", group_name, f"Downloaded {sender}'s voice note on demand ({kb:.1f} KB)")
                else:
                    print(f"   ⚠️ [Group Audio] On-demand download failed: {dl.get('error')}")
                    if not is_mentioned:
                        return None

            t_clean = ""
            if active_audio_path and os.path.exists(active_audio_path) and os.path.getsize(active_audio_path) > 0:
                recent_hist = ""
                try:
                    recent_hist = brain.history.get_formatted_history(group_name, limit=12) or ""
                except Exception:
                    recent_hist = ""
                audio_audit = (
                    brain.transcribe_and_audit_audio(
                        active_audio_path,
                        recent_history=recent_hist,
                        chat_name=group_name,
                        sender=sender,
                    )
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

                    if audio_audit.get("clarity") in ("UNCLEAR", "PARTIAL") and not is_mentioned:
                        print(f"   🔇 [Group Audio] Voice note {audio_audit.get('clarity')} and not directly mentioned — staying silent.")
                        return None
                    t_raw_noise = audio_audit.get("raw_transcript") or t_clean
                    if t_raw_noise and not is_mentioned and _is_obvious_group_noise(t_raw_noise):
                        print(f"   ⏭️ [Group Audio] Transcript was short noise/filler ('{t_raw_noise[:30]}') — skipping Pass 2.")
                        return None
                    if t_clean and any(b in t_clean.lower() for b in Config.BANNED_INPUTS):
                        print("   🚫 [Group Audio] Banned/festive topic inside voice note — staying silent.")
                        return None
                    if t_clean and hasattr(brain, "is_festive_holiday_wish") and brain.is_festive_holiday_wish(sender, t_clean, quote_text=quote_text, is_group=True):
                        print("   🎄 [Group Audio] Festive/holiday wish inside voice note — staying silent.")
                        return "[FESTIVE_SILENT]"

            if analysis_only:
                if t_clean:
                    vn_intent = get_ai_intent(brain, group_name, t_clean, sender, quote_text=quote_text)
                    print(f"   ⏸️ [Paused Analysis | Group Audio] '{group_name}' transcript -> {vn_intent} (saved, reply muted)")
                else:
                    print(f"   ⏸️ [Paused Analysis | Group Audio] '{group_name}' saved (reply muted)")
                return "[PAUSED_ANALYZED]"

            if is_mentioned:
                should_reply = True
                intent = "VOICE_NOTE_DIRECT"
            elif is_quoting_other:
                print(f"   🤫 [Group Audio] Saved VN transcript silently (replying to another member — staying quiet).")
                return None
            else:
                # Post-transcript relevance & restraint gate: analyzing audio does NOT force a reply!
                if not t_clean:
                    print("   🔇 [Group Audio] Empty transcript and not directly mentioned — staying silent.")
                    return None
                vn_intent = get_ai_intent(brain, group_name, t_clean, sender, quote_text=quote_text)
                print(f"   🎧 [Group Audio Post-Check] '{group_name}' transcript -> {vn_intent} ({media_priority})")
                if vn_intent in ("IRRELEVANT", "NOISE", "SIDE_CHAT"):
                    print(f"   🤫 [Group Audio] Learned transcript silently ({vn_intent}) — staying quiet.")
                    return None
                if not _decide_group_media_reply(
                    vn_intent,
                    priority=media_priority,
                    engagement_score=effective_score,
                    level=engagement_level,
                    warm_recent=warm_recent,
                ):
                    print(f"   🤫 [Group Audio] Learned transcript silently ({vn_intent}, {media_priority}) — chose not to interrupt.")
                    return None
                should_reply = True
                intent = f"VOICE_NOTE_{vn_intent}"

    elif media_type == "image":
        # Non-active groups never download images: analyse the caption text only.
        if not group_image_enabled or (not is_mentioned and not is_engaged_group):
            if not is_mentioned:
                caption_only = re.sub(r"\[image\s+attached\]", "", message, flags=re.IGNORECASE).strip()
                if len(caption_only) < 3 or _is_obvious_group_noise(caption_only):
                    return None
                budget_ok, budget_reason = _check_group_organic_budget(group_name, level=engagement_level)
                if not budget_ok:
                    print(f"   ⏭️ [Group Pacer] '{group_name}' skipped image caption ({budget_reason})")
                    return None
                intent = get_ai_intent(brain, group_name, caption_only, sender, quote_text=quote_text)
                if analysis_only:
                    print(f"   ⏸️ [Paused Analysis | Group Image Caption] '{group_name}' -> {intent} (reply muted)")
                    return "[PAUSED_ANALYZED]"
                if mentions_only_group:
                    print(f"   👀 [Mentions-Only Analysis | Group Image Caption] '{group_name}' -> {intent} (replies only when tagged)")
                    return None
                if intent in ("IRRELEVANT", "NOISE", "SIDE_CHAT"):
                    return None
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
                is_quoting_other=is_quoting_other,
                engagement_score=effective_score,
                level=engagement_level,
                warm_recent=warm_recent,
                is_active_group=is_engaged_group,
            )
            print(f"   🖼️ [Group Image] '{group_name}' ({sender}) -> {media_priority} ({cur_reason})")
            if not want_dl:
                print("   ⏭️ [Group Image] Skipping download (Udo passed on inspecting).")
                return None

            if img_to_analyze is None and media_msg_id and hasattr(bot, "download_media"):
                dl = bot.download_media(media_msg_id, media_type="image")
                if dl.get("ok") and dl.get("file_path"):
                    img_to_analyze = _load_pil_image_safe(dl["file_path"])
                    if not is_mentioned:
                        _mark_group_media_download(group_name)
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

            if analysis_only:
                if img_to_analyze is not None and hasattr(brain, "analyze_inbound_image_for_memory"):
                    brain.analyze_inbound_image_for_memory(
                        img_to_analyze,
                        caption=message,
                        chat_name=group_name,
                        sender=sender,
                        is_group=True,
                    )
                print(f"   ⏸️ [Paused Analysis | Group Image] '{group_name}' analyzed/saved (reply muted)")
                return "[PAUSED_ANALYZED]"

            if is_mentioned:
                should_reply = True
                intent = "IMAGE_DIRECT"
            elif is_quoting_other:
                print("   🤫 [Group Image] Inspecting silently into visual memory (replying to another member).")
                should_reply = True
                silent_media_only = True
                intent = "IMAGE_SILENT_MEMORY"
            else:
                caption_only = re.sub(r"\[image\s+attached\]", "", message, flags=re.IGNORECASE).strip()
                img_intent = "BANTER"
                if len(caption_only) >= 4 and not _is_obvious_group_noise(caption_only):
                    img_intent = get_ai_intent(brain, group_name, caption_only, sender, quote_text=quote_text)
                    print(f"   🖼️ [Group Image Post-Check] '{group_name}' caption -> {img_intent} ({media_priority})")
                allow_spoken = _decide_group_media_reply(
                    img_intent,
                    priority=media_priority,
                    engagement_score=effective_score,
                    level=engagement_level,
                    warm_recent=warm_recent,
                )
                should_reply = True
                if allow_spoken:
                    intent = f"IMAGE_{img_intent}"
                else:
                    silent_media_only = True
                    intent = "IMAGE_SILENT_MEMORY"
                    print(f"   🤫 [Group Image] Saving visual memory silently ({img_intent}, {media_priority}) — staying quiet.")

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
        if analysis_only:
            if active_audio_path and os.path.exists(active_audio_path) and hasattr(brain, "transcribe_and_audit_audio"):
                aud_res = brain.transcribe_and_audit_audio(active_audio_path, recent_history="", chat_name=group_name, sender=sender)
                if aud_res and aud_res.get("transcript"):
                    if hasattr(brain, "set_last_audio"):
                        brain.set_last_audio(group_name, audio_path=active_audio_path, transcript=aud_res["transcript"], audit=aud_res)
                    try:
                        brain.history.save_chat(group_name, "System", f"[Voice Note Transcript ({sender})]: {aud_res['transcript']}")
                    except Exception:
                        pass
            if img_to_analyze is not None and hasattr(brain, "analyze_inbound_image_for_memory"):
                brain.analyze_inbound_image_for_memory(
                    img_to_analyze, caption=message, chat_name=group_name, sender=sender, is_group=True
                )
    else:
        # 1. Instant 0-API skip strictly for contentless noise (stickers, pure emojis, '!!!!!!!', 'ok', 'lol')
        if _is_obvious_group_noise(message):
            print(f"   ⏭️ [Noise Skip] '{group_name}': '{message[:30]}' (0 API calls)")
            return None

        # 2. Check organic pacing budget BEFORE spending a Flash analysis call
        budget_ok, budget_reason = _check_group_organic_budget(group_name, level=engagement_level)
        if not budget_ok:
            print(f"   ⏭️ [Group Pacer] '{group_name}' skipped -> {budget_reason} (0 API calls)")
            return None

        # 3. Dedicated Gemini Decision 1 triage lane (fallback: Flash-Lite Message Analysis)
        intent = get_ai_intent(brain, group_name, message, sender, quote_text=quote_text)
        source_tag = getattr(brain, "_last_intent_source", None)
        if not source_tag:
            a_model = getattr(brain, "analysis_model_name", "flash")
            a_key_num = int(getattr(brain, "analysis_key_index", 0)) + 1
            source_tag = f"🔎 [Flash Analysis | {a_model} Key #{a_key_num}]"
        print(f"   {source_tag} '{group_name}' -> {intent}")
        if analysis_only:
            return "[PAUSED_ANALYZED]"
        if mentions_only_group:
            print(f"   👀 [Mentions-Only Analysis] '{group_name}' analysed (replies only when tagged)")
            return None
        if intent in ("IRRELEVANT", "NOISE", "SIDE_CHAT"):
            return None

        should_reply = _decide_reply_from_intent(
            intent,
            engagement_score=effective_score,
            level=engagement_level,
            warm_recent=warm_recent,
        )

    # --- 5. EXECUTE REPLY ---
    if should_reply and analysis_only:
        if "[sticker]" in msg_lower and is_mentioned and quote_id and hasattr(bot, "download_media") and hasattr(brain, "analyze_sticker_and_decide"):
            dl = bot.download_media(quote_id, "sticker")
            if isinstance(dl, dict) and dl.get("ok") and dl.get("file_path"):
                stk_img = brain.prepare_visual_image(dl["file_path"])
                if stk_img is not None:
                    stk_res = brain.analyze_sticker_and_decide(
                        stk_img, chat_name=group_name, sender=sender, quote_text=quote_text or "",
                        is_group=True, is_admin=False, is_animated=bool(dl.get("is_animated")),
                    )
                    print(f"   🎭 [Paused Analysis | Group Sticker] '{stk_res.get('description', '')[:80]}' (reply muted)")
        else:
            print(f"   ⏸️ [Paused Analysis | Group] '{group_name}' analyzed/saved (auto-reply muted)")
        return "[PAUSED_ANALYZED]"
    if should_reply:
        if "[sticker]" in msg_lower:
            if not is_mentioned:
                return None
            # Direct reply to Udo with a sticker in a Group -> download on-demand and analyze via Gemma 4!
            if quote_id and hasattr(bot, "download_media") and hasattr(brain, "analyze_sticker_and_decide"):
                dl = bot.download_media(quote_id, "sticker")
                if isinstance(dl, dict) and dl.get("ok") and dl.get("file_path"):
                    stk_img = brain.prepare_visual_image(dl["file_path"])
                    if stk_img is not None:
                        print(f"   🎭 [Group Sticker] Analyzing direct-reply sticker from {sender} via Gemma 4...")
                        stk_res = brain.analyze_sticker_and_decide(
                            stk_img,
                            chat_name=group_name,
                            sender=sender,
                            quote_text=quote_text or "",
                            is_group=True,
                            is_admin=False,
                            is_animated=bool(dl.get("is_animated")),
                        )
                        stk_act = stk_res.get("action") or "ignore"
                        stk_emoji = stk_res.get("emoji") or ""
                        stk_reply = stk_res.get("reply") or ""
                        print(
                            f"   🎭 [Group Sticker Decision] '{stk_res.get('description', '')[:80]}' -> "
                            f"action={stk_act}, emoji={stk_emoji or '-'}, reply='{stk_reply[:50]}'"
                        )
                        if hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                            return "[OWNER_MANUAL_REPLY]"
                        if stk_act in ("react", "react_and_reply") and stk_emoji:
                            bot.react_to_message(quote_id, emoji_char=stk_emoji)
                        if stk_act in ("reply", "react_and_reply") and stk_reply:
                            sent_ok = bot.send_msg(
                                stk_reply,
                                quote_el=quote_id,
                                typing_time=calculate_typing_delay(stk_reply),
                                reply_to_id=quote_id,
                                is_group=True,
                                expected_quote_text="",
                            )
                            if sent_ok:
                                _record_group_any_reply(group_name, is_organic=False)
                                return stk_reply
                        if stk_act == "react" and stk_emoji:
                            _record_group_any_reply(group_name, is_organic=False)
                            return f"[Reaction Sent: {stk_emoji}]"
            return None

        if locked_quote["msg_id"]:
            print(
                f"   🔒 [Group Quote Lock] Locked BEFORE thinking -> "
                f"id={locked_quote['msg_id'][:14]} | {locked_quote['sender']}: '{locked_quote['text'][:50]}'"
            )

        # Build Context (pin Gemini strictly to the locked quote target!)
        full_context = message
        if group_video_context:
            full_context = f"{full_context}{group_video_context}"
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
                    "React sharply and naturally in ONE casual line to the ACTUAL punchline, drama, attitude, or real point inside the image "
                    "(e.g. if it's a chat screenshot, react to the funniest/wildest reply inside it — NEVER dry obvious narration like 'so na this person you text', 'oh they replied', or 'that math is correct'; "
                    "NO markdown, NO UI/status-bar transcription; output [IGNORE] if you have nothing genuinely sharp to add).]"
                )
            else:
                full_context += (
                    " [System Note: You downloaded this group image out of curiosity — you are NOT required to reply. "
                    "Silence ([IGNORE]) is ALWAYS better than a dry, obvious, or clueless line. "
                    "Reply in ONE sharp, natural casual line ONLY if you spot a genuinely funny, dramatic, or specific detail inside the image and have a real friend-level reaction "
                    "(e.g. roasting a wild/rude reply inside a chat screenshot, reacting to a meme punchline, or catching an obvious error — "
                    "STRICTLY NEVER drop empty obvious filler like 'so na this person you text' or 'oh they replied'; NO markdown, NO UI/status-bar breakdown). "
                    "If you missed the backstory or only have an obvious observation, output [IGNORE].]"
                )
        elif not is_mentioned and intent:
            full_context += (
                f" [System Note: Message Analysis flagged this group message as {intent}. "
                "Keep your group reply brief, grounded in real Nigerian life (never suggest impossible things like streaming a brand-new cinema movie in Nigeria), "
                "and self-contained — do NOT ask needless follow-up questions that drag out back-and-forth chatter. "
                "Output [IGNORE] if the thread already ended or you have nothing genuinely sharp/sensible to add.]"
            )
        elif is_mentioned:
            full_context += (
                " [System Note: Keep your group reply brief, grounded in real-world Nigerian reality, and self-contained — "
                "do NOT ask unnecessary follow-up questions that bait endless back-and-forth chatter unless genuinely needed. "
                "Output [IGNORE] if the thread already reached a natural ending.]"
            )

        if "ACCUSE_BOT" in str(intent or ""):
            full_context += (
                " [System Note: Someone here is saying or implying that you are an AI/bot or that AI is texting for you. "
                "You are a real person — don't just deny it: push back with a confident, slightly offended counter-question that flips it "
                "on them and makes them doubt themselves (e.g. \"Why tf would I be using AI?\", \"How am I using AI? Explain.\", "
                "\"AI for what exactly?\"). One short line, vary the wording. Never joke like a machine ('my brain buffered', 'glitch', 'loading', 'processing'), "
                "never admit, hint at, or recommend using AI, and never output [IGNORE] for this.]"
            )

        full_context += (
            f" [LOCKED QUOTE TARGET: Your WhatsApp reply will tag/quote THIS exact message from {sender}: "
            f"\"{locked_quote['text'][:180]}\". Reply ONLY to this specific message; do NOT answer a different message from chat history.]"
        )

        if img_to_analyze is not None and "[Image Attached]" not in full_context:
            full_context += " [Image Attached]"

        if not is_mentioned and not silent_media_only:
            _mark_group_ai_attempt(group_name)

        if silent_media_only:
            print("   🤫 Udo is inspecting media silently for memory (0 replies)...")
        else:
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
            abort_check=getattr(bot, "should_abort_reply", None),
            silent_media_only=silent_media_only,
            allow_lifeboat=bool(is_mentioned or silent_media_only),
        )

        if silent_media_only:
            return None

        if reply and "[IGNORE]" not in reply and "[FESTIVE_SILENT]" not in reply:
            # Realistic voice-note listen delay so Udo never replies to a 24s VN in 5s flat!
            if (
                not is_mentioned
                and media_type == "audio"
                and media_seconds >= 10
                and audio_dl_started_at > 0
            ):
                target_listen_s = min(max(float(media_seconds) * 0.55, 8.0), 18.0)
                elapsed_s = time.time() - audio_dl_started_at
                wait_s = target_listen_s - elapsed_s
                if wait_s > 1.0:
                    print(f"   ⏳ [Group Audio] Waiting {wait_s:.1f}s to mimic natural VN listen time ({media_seconds}s clip)...")
                    deadline = time.time() + wait_s
                    while time.time() < deadline:
                        if hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                            return "[OWNER_MANUAL_REPLY]"
                        time.sleep(min(0.8, max(0.1, deadline - time.time())))
            if "[PERSONAL_ALARM]" in reply or "[SILENT_ALARM]" in reply:
                is_personal_alarm = "[PERSONAL_ALARM]" in reply and "[SILENT_ALARM]" not in reply
                print(f"   🚨 {'Personal' if is_personal_alarm else 'Silent'} Alarm tag found in group '{group_name}'. Suppressing WhatsApp reply & notifying Admin.")
                if not is_personal_alarm:
                    bot.mark_as_unread()
                try:
                    from admin_notifier import AdminNotifier
                    hdr = (
                        f"🚨 *Personal Info / Sensitive Group Msg in '{group_name}'!*"
                        if is_personal_alarm
                        else f"🚨 *Group Request Held Unread in '{group_name}'!*"
                    )
                    AdminNotifier.queue_notification(
                        f"{hdr}\n"
                        f"Sender: *{sender}*\n"
                        f"Msg: \"{str(message or '')[:140]}\"\n\n"
                        f"👆 *Udo held silently (no bluff sent).* Reply here to quote-reply in '{group_name}'.",
                        meta={
                            "source_chat": group_name,
                            "source_jid": str(getattr(bot, "current_jid", "") or ""),
                            "is_group": True,
                            "sender": sender,
                            "source_msg_id": str(quote_id or meta.get("msg_id") or ""),
                            "source_text": str(raw_quote_text or message or "")[:240],
                        },
                    )
                except Exception as notify_err:
                    print(f"   ⚠️ [Group Alarm Notify] Failed to queue admin alert: {notify_err}")
                return "[PERSONAL_ALARM]" if is_personal_alarm else "[SILENT_ALARM]"

            # --- HARD UNVERIFIED EMAIL FABRICATION BLOCKER (Never send invented/guessed emails!) ---
            _found_emails = re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", reply)
            if _found_emails:
                _allowed_pool = (
                    f"{message or ''} {quote_text or ''} "
                    + " ".join(str(x) for x in (getattr(Config, "VERIFIED_EMAILS", []) or []))
                ).lower()
                _unverified = [em for em in _found_emails if em.lower() not in _allowed_pool]
                if _unverified:
                    from admin_notifier import AdminNotifier
                    print(f"   🛑 [Email Fabrication Guard] Blocked guessed email {_unverified} in group '{group_name}'!")
                    AdminNotifier.queue_notification(
                        f"🚨 *Blocked Guessed Email in '{group_name}'!*\n"
                        f"Sender: *{sender}*\n"
                        f"Msg: \"{str(message or '')[:140]}\"\n"
                        f"Blocked draft: \"{reply[:160]}\"\n\n"
                        f"👆 *Udo held silently* so it never sends the wrong email. Reply manually with the exact one you want.",
                        meta={
                            "source_chat": group_name,
                            "source_jid": str(getattr(bot, "current_jid", "") or ""),
                            "is_group": True,
                            "sender": sender,
                            "source_msg_id": str(quote_id or meta.get("msg_id") or ""),
                            "source_text": str(raw_quote_text or message or "")[:240],
                        },
                    )
                    return "[PERSONAL_ALARM]"

            # --- BACKLOG GUARD: older messages ARE replied to (as quote-replies), even if newer ones arrived.
            # Only messages delivered from a long offline backlog (e.g. after a restart) are not answered.
            # UDO_GROUP_BACKLOG_REPLY_SEC (default 1800s = 30 min); 0 disables the guard entirely.
            _backlog_sec = float(os.getenv("UDO_GROUP_BACKLOG_REPLY_SEC", "1800") or 0)
            if _backlog_sec > 0 and not is_mentioned and callable(freshness_probe):
                try:
                    age_sec, newer_count = freshness_probe()
                    if age_sec > _backlog_sec:
                        print(
                            f"   ⏭️ [Backlog Skip] '{group_name}': msg is {int(age_sec)}s old (offline backlog) — analysed, not replied."
                        )
                        return None
                except Exception:
                    pass

            # Enrich locked_quote["text"] (NOT raw_text!) with visual breakdown so quote verifier sees image contents
            if img_to_analyze is not None and hasattr(brain, "get_image_analysis"):
                vis_mem = str(brain.get_image_analysis(group_name) or "").strip()
                if vis_mem and "(Image shows:" not in locked_quote["text"]:
                    locked_quote["text"] = f"{locked_quote['text']} (Image shows: {vis_mem[:180]})"

            # --- POST-GENERATION QUOTE CONFIRMATION (100% Local, 0 API Calls) ---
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
            if confirm_reason in ("confirmed_locked_local", "confirmed_locked_1"):
                print(f"   ✅ [Quote Confirm] Locally verified reply matches locked msg [1] ({locked_quote['sender']}: '{locked_quote['text'][:45]}')")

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
                _record_group_any_reply(group_name, is_organic=(not is_mentioned))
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
                        pdf_fname = os.path.basename(pdf_path)
                        try:
                            compact_body = re.sub(r"\s+", " ", str(reply or "")).strip()
                            if compact_body:
                                if hasattr(brain, "set_last_sent_pdf"):
                                    brain.set_last_sent_pdf(
                                        group_name,
                                        filename=pdf_fname,
                                        title=f"Response for {sender}",
                                        content=compact_body[:2400],
                                    )
                                if hasattr(brain, "history") and brain.history:
                                    brain.history.save_chat(
                                        group_name,
                                        "System",
                                        f"[Sent PDF Content: {pdf_fname} | Response for {sender}] {compact_body[:1300]}",
                                    )
                        except Exception:
                            pass
                        _record_group_any_reply(group_name, is_organic=(not is_mentioned))
                        return f"[PDF Sent: {pdf_fname}]"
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
            if sent_ok:
                _record_group_any_reply(group_name, is_organic=(not is_mentioned))
            return reply if sent_ok else None

    return None