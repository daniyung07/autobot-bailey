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


def _safe_brain_call(brain, prompt: str, temperature=None, use_search=True):
    if not hasattr(brain, "_safe_generate"):
        return None
    try:
        return brain._safe_generate(prompt, temperature=temperature, use_search=use_search)
    except TypeError:
        return brain._safe_generate(prompt)


# --- PER-GROUP ORGANIC PACER (Zero API cost; direct mentions/replies to Udo ALWAYS bypass!) ---
_GROUP_PACER_LOCK = threading.Lock()
_GROUP_PACER_STATE = {}  # clean_group_key -> {last_reply_at, last_ai_call_at, last_media_dl_at, msgs_since_reply, reply_times}

_GROUP_PACER_LIMITS = {
    "chill":    {"cooldown_sec": 600.0, "min_msgs": 6, "max_per_hour": 2, "ai_gap_sec": 90.0},
    "balanced": {"cooldown_sec": 300.0, "min_msgs": 4, "max_per_hour": 4, "ai_gap_sec": 45.0},
    "active":   {"cooldown_sec": 150.0, "min_msgs": 2, "max_per_hour": 7, "ai_gap_sec": 25.0},
}


def _get_group_pacer_entry(group_name: str) -> dict:
    gkey = clean_name(str(group_name or "")) or "default"
    entry = _GROUP_PACER_STATE.get(gkey)
    if entry is None:
        entry = {
            "last_reply_at": 0.0,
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


def _check_group_organic_budget(group_name: str, level: str = "balanced", now: float = None):
    """
    Checks whether Udo is allowed to chime in organically (non-mentioned) in this group.
    Returns (allowed: bool, reason: str). Costs 0 API calls.
    """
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


def _record_group_organic_reply(group_name: str, now: float = None):
    t = time.time() if now is None else float(now)
    with _GROUP_PACER_LOCK:
        entry = _get_group_pacer_entry(group_name)
        entry["last_reply_at"] = t
        entry["last_ai_call_at"] = t
        entry["msgs_since_reply"] = 0
        entry["reply_times"].append(t)


_SPAM_MEDIA_CAPTION_RE = re.compile(
    r"\b(?:promo|register\s+now|apply\s+now|join\s+our|join\s+via|ticket|tickets|"
    r"flyer|advert|for\s+sale|dm\s+for|dm\s+me|price|discount|giveaway|"
    r"happy\s+birthday|hbd|church|fellowship|sunday\s+service|crusade|"
    r"investment|crypto|forex|airdrop|vacancy|hiring|sponsored)\b",
    re.IGNORECASE,
)

_IRRELEVANT_GROUP_START_RE = re.compile(
    r"^(?:good\s*(?:morning|afternoon|evening|night)|gm|gn|happy\s+(?:new\s+month|sunday|"
    r"birthday|weekend|friday|monday|new\s+week|valentine|christmas|easter|independence)|"
    r"hbd|amen|congrats?|congratulations|welcome|thank\s*(?:you|u)\s*(?:all|guys|everyone)?|"
    r"rip|may\s+.*soul\s+rest|god\s+bless)\b",
    re.IGNORECASE,
)

_BROADCAST_GROUP_RE = re.compile(
    r"\b(?:forwarded|join\s+our|join\s+via|register\s+now|apply\s+now|link\s+in\s+bio|"
    r"dm\s+for|dm\s+me\s+for|available\s+for\s+sale|promo|giveaway|investment|crypto|forex|"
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
    engagement_score=0.5,
    level="balanced",
    warm_recent=False,
    media_seconds=0,
):
    """
    100% LOCAL, ZERO-API-COST decision on whether Udo wants to download & inspect
    a group voice note or image right now.
    Returns (want_download: bool, priority: str ['MUST'|'CURIOUS'|'SKIP'], reason: str).
    Zero downloads and ZERO Gemini API calls happen when Udo decides SKIP!
    """
    max_vn_sec = int(getattr(Config, "MAX_VOICE_NOTE_SECONDS", 60) or 60)
    # Hard 1-minute (60s) cap for voice note downloads
    if media_type == "audio" and int(media_seconds or 0) > max_vn_sec:
        return False, "SKIP", f"audio_too_long_{int(media_seconds)}s"

    if is_mentioned:
        return True, "MUST", "direct_mention"

    # Skip third-party quote-reply media (two other people exchanging VNs/photos)
    if quote_text and str(quote_text).strip():
        return False, "SKIP", "third_party_quote"

    caption = re.sub(
        r"\[(?:voice\s*note|image\s*attached|photo\s*attached|audio[^\]]*|document[^\]]*)\]",
        "",
        str(message or ""),
        flags=re.IGNORECASE,
    ).strip()

    if caption and (_SPAM_MEDIA_CAPTION_RE.search(caption) or _BROADCAST_GROUP_RE.search(caption)):
        return False, "SKIP", "local_spam_caption"

    # Active thread continuation (LOCAL check — 0 API calls):
    # If Udo ('Me:') spoke in the last 3 lines of this group, someone dropping a VN/photo right after
    # is very likely answering/explaining to Udo. Guard against multi-file bursts (90s spacing).
    recent_history = ""
    try:
        recent_history = brain.history.get_full_context(group_name, limit=4) or ""
    except Exception:
        recent_history = ""

    recent_lines = [ln.strip() for ln in recent_history.splitlines() if ln.strip()]
    tail_3 = recent_lines[-3:] if recent_lines else []
    udo_just_spoke = any(("] Me:" in ln or ln.startswith("Me:")) for ln in tail_3)
    if udo_just_spoke:
        with _GROUP_PACER_LOCK:
            entry = _get_group_pacer_entry(group_name)
            last_dl = float(entry.get("last_media_dl_at", 0.0))
        if (time.time() - last_dl) >= 90.0:
            return True, "MUST", "local_active_thread"
        return False, "SKIP", "active_thread_media_burst_guard"

    # Check per-group organic pacing budget BEFORE downloading random non-mentioned media
    budget_ok, budget_reason = _check_group_organic_budget(group_name, level=level)
    if not budget_ok:
        return False, "SKIP", f"pacer_{budget_reason}"

    # Selective zero-API local curiosity (conservative to preserve quota & stay human)
    base_by_level = {"chill": 0.08, "balanced": 0.14, "active": 0.25}
    chance = base_by_level.get(str(level or "balanced").lower(), 0.14)

    if caption and (
        _GAMING_CHALLENGE_RE.search(caption)
        or _ACADEMIC_TOPIC_RE.search(caption)
        or "?" in caption
    ):
        chance += 0.15

    sender_clean = clean_name(sender)
    is_vip_sender = any(clean_name(vip) in sender_clean for vip in getattr(Config, "VIP_PEOPLE", []))
    if is_vip_sender:
        chance += 0.08

    chance = min(0.40, max(0.05, chance))
    if random.random() < chance:
        return True, "CURIOUS", f"local_curious_yes_{chance:.2f}"
    return False, "CURIOUS", f"local_curious_pass_{chance:.2f}"


_OBVIOUS_GROUP_NOISE_PHRASES = {
    "ok", "okay", "k", "kk", "lol", "lmao", "lmfao", "haha", "hahaha", "hehe", "dwl",
    "omo", "omor", "chai", "eh", "ehn", "hmm", "hm", "uhm", "yeah", "yea", "yes", "yep",
    "nah", "no", "nope", "true", "fr", "real", "same", "nice", "cool", "seen",
    "alright", "aight", "bet", "abeg", "nawa", "na wa", "wow", "damn", "mad",
    "wild", "crazy", "rip", "f", "w", "l", "bro", "guy", "man", "omo o", "na so",
    "for real", "exact", "exactly", "sure", "word", "facts", "mood", "same here",
    "na true", "i swear", "no wahala", "e go be", "yes o", "true talk", "my bad",
    "thanks", "thank you", "noted", "roger", "sharp", "valid", "fair enough",
}


def _is_obvious_group_noise(message: str) -> bool:
    """
    Zero-cost fast filter for non-mentioned group messages that are purely emojis,
    punctuation, or 1-2 word filler/laughter ('Omo', '😭😭', 'lol', 'ok', '!!!!!!!').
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


def analyze_group_intent_local(group_name, message, sender, quote_text=None):
    """
    100% LOCAL, ZERO-API-COST group message relevance & intent classifier.
    Filters out noise, greetings, broadcasts, short low-signal comments, and third-party
    quoted side-conversations BEFORE touching any Gemini API key.
    Returns one of:
      CHALLENGE | ACADEMIC | REQUEST | QUESTION | TOPIC_BANTER | SIDE_CHAT | NOISE
    """
    txt = str(message or "").strip()
    if len(txt) < 2 or _is_obvious_group_noise(txt):
        return "NOISE"

    low = txt.lower()
    if _IRRELEVANT_GROUP_START_RE.search(low) or _BROADCAST_GROUP_RE.search(low):
        return "NOISE"

    words = re.findall(r"[a-zA-Z0-9']+", low)
    word_count = len(words)
    if word_count == 0:
        return "NOISE"

    has_gaming = bool(_GAMING_CHALLENGE_RE.search(low))
    has_academic = bool(_ACADEMIC_TOPIC_RE.search(low))
    has_question = ("?" in txt) or bool(_OPEN_QUESTION_START_RE.search(low))
    has_request = bool(_REQUEST_GROUP_RE.search(low))

    # Walls of text without a question/gaming/request signal are usually forwarded broadcasts/announcements
    if word_count > 55 and not (has_question or has_gaming or has_request):
        return "NOISE"

    # --- THIRD-PARTY QUOTE-REPLY GUARD ---
    # Direct quote-replies to Udo are already handled by is_mentioned BEFORE this function runs.
    # Any quote_text here means Member A is explicitly replying to Member B (side-conversation).
    if quote_text and str(quote_text).strip():
        if has_gaming:
            return "CHALLENGE"
        if has_academic and (has_question or has_request):
            return "ACADEMIC"
        return "SIDE_CHAT"

    # --- STANDALONE MESSAGES DIRECTED AT THE GROUP ---
    if has_gaming:
        return "CHALLENGE"
    if has_academic and (has_question or has_request):
        return "ACADEMIC"
    if has_request and word_count >= 4:
        return "REQUEST"
    if has_question and word_count >= 4:
        return "QUESTION"

    # Short non-question comments (< 6 words) in groups rarely need an AI chime-in
    if word_count < 6:
        return "NOISE"

    return "TOPIC_BANTER"


def get_ai_intent(brain, group_name, message, sender, quote_text=None):
    """
    Backwards-compatible entry point for group intent classification.
    Now runs 100% LOCALLY at ZERO Gemini API cost via analyze_group_intent_local().
    """
    return analyze_group_intent_local(group_name, message, sender, quote_text=quote_text)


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
    """
    Determines if the bot should chime in organically based on local intent, learned group
    engagement, and live settings. Deliberately selective so Udo acts human and preserves quota.
    """
    probabilities = {
        "CHALLENGE": 0.72,
        "ROAST_BOT": 0.85,
        "ACADEMIC": 0.40,
        "REQUEST": 0.35,
        "QUESTION": 0.28,
        "TOPIC_BANTER": 0.10,
        "STORY": 0.10,
        "ROAST_OTHER": 0.08,
        "SIDE_CHAT": 0.0,
        "NOISE": 0.0,
    }
    base = probabilities.get(intent, 0.0)
    if base <= 0.0:
        return False

    level_mult = {"chill": 0.55, "balanced": 1.0, "active": 1.45}.get(str(level or "balanced").lower(), 1.0)
    # Gentle scaling with learned engagement (0.30 -> ~0.82x, 1.0 -> 1.10x)
    score_mult = 0.70 + (0.40 * min(1.0, max(0.0, float(engagement_score or 0.0))))
    warm_bonus = 0.04 if warm_recent else 0.0

    chance = min(0.85, max(0.03, (base * level_mult * score_mult) + warm_bonus))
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

    reply_low = str(reply_text or "").lower()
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

    # Track non-mentioned group message count locally (0 API cost) for organic pacing
    if not is_mentioned:
        _note_group_message_seen(group_name)

    # --- 4. ON-DEMAND GROUP MEDIA CURIOSITY & ZERO-API LOCAL INTENT ANALYSIS ---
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
            print(f"   🎧 [Group Audio] '{group_name}' ({sender}{dur_note}) -> {media_priority} ({cur_reason}, 0 API filter)")
            if not want_dl:
                print("   ⏭️ [Group Audio] Skipping download (Udo passed on listening).")
                return None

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
                    if t_clean and not is_mentioned and _is_obvious_group_noise(t_clean):
                        print(f"   ⏭️ [Group Audio] Transcript was short noise/filler ('{t_clean[:30]}') — skipping Pass 2.")
                        return None
                    if t_clean and not is_mentioned and any(b in t_clean.lower() for b in Config.BANNED_INPUTS):
                        print("   🚫 [Group Audio] Banned topic inside voice note — staying silent.")
                        return None

            should_reply = True
            intent = "VOICE_NOTE_EXPECTED" if media_priority == "MUST" else "VOICE_NOTE_CURIOUS"

    elif media_type == "image":
        if not group_image_enabled:
            if not is_mentioned:
                budget_ok, budget_reason = _check_group_organic_budget(group_name, level=engagement_level)
                if not budget_ok:
                    print(f"   ⏭️ [Group Pacer] '{group_name}' skipped image caption ({budget_reason}, 0 API calls)")
                    return None
                caption_only = re.sub(r"\[image\s+attached\]", "", message, flags=re.IGNORECASE).strip()
                if len(caption_only) < 3:
                    return None
                intent = analyze_group_intent_local(group_name, caption_only, sender, quote_text=quote_text)
                if intent in ("NOISE", "SIDE_CHAT"):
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
                engagement_score=effective_score,
                level=engagement_level,
                warm_recent=warm_recent,
            )
            print(f"   🖼️ [Group Image] '{group_name}' ({sender}) -> {media_priority} ({cur_reason}, 0 API filter)")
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
        # 100% ZERO-API LOCAL FILTER + ORGANIC PACER (never burns Gemini quota on group chatter!)
        intent = analyze_group_intent_local(group_name, message, sender, quote_text=quote_text)
        if intent in ("NOISE", "SIDE_CHAT"):
            print(f"   ⏭️ [Local Skip: {intent}] '{group_name}': '{message[:30]}' (0 API calls)")
            return None

        budget_ok, budget_reason = _check_group_organic_budget(group_name, level=engagement_level)
        if not budget_ok:
            print(f"   ⏭️ [Group Pacer] '{group_name}' ({intent}) skipped -> {budget_reason} (0 API calls)")
            return None

        print(f"   🔍 [Local Filter] '{group_name}' (level={engagement_level}) -> {intent} (0 API calls)")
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
            full_context += (
                f" [System Note: You are lurking in this group chat and locally flagged this as {intent}. "
                "RELEVANCE CHECK: Reply ONLY if this message is genuinely relevant and you have something sharp, witty, or helpful to add. "
                "If it's irrelevant side-talk, another person's drama, or doesn't really need your input, output strictly [IGNORE].]"
            )

        full_context += (
            f" [LOCKED QUOTE TARGET: Your WhatsApp reply will tag/quote THIS exact message from {sender}: "
            f"\"{locked_quote['text'][:180]}\". Reply ONLY to this specific message; do NOT answer a different message from chat history.]"
        )

        if img_to_analyze is not None and "[Image Attached]" not in full_context:
            full_context += " [Image Attached]"

        if not is_mentioned:
            _mark_group_ai_attempt(group_name)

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
                if not is_mentioned:
                    _record_group_organic_reply(group_name)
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
                        if not is_mentioned:
                            _record_group_organic_reply(group_name)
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
            if sent_ok and not is_mentioned:
                _record_group_organic_reply(group_name)
            return reply if sent_ok else None

    return None