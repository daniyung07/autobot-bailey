import re
import json
import os
import time
from datetime import datetime, timedelta, timezone
from config import Config


# --- LOAD PERSONAL PROFILE (Built by personality_setup.py) ---
_PROFILE_PATH = os.path.join(os.path.dirname(__file__), "my_personality.json")
_USER_PROFILE = {}
try:
    if os.path.exists(_PROFILE_PATH):
        with open(_PROFILE_PATH, "r", encoding="utf-8") as _f:
            _USER_PROFILE = json.load(_f)
except Exception:
    pass


def _build_personality_from_profile(profile: dict) -> str:
    """Converts the user's profile (interview + learned stats) into a rich AI instruction block."""
    if not profile:
        return ""

    lines = ["*** YOUR REAL PERSONALITY (LEARNED FROM YOUR ACTUAL WHATSAPP CHATS) ***\n"]

    # --- LEARNED STATS (from learn_personality.py) ---
    avg_words = profile.get("general_avg_words_per_msg")
    short_pct = profile.get("general_pct_short_replies_5w")
    long_pct = profile.get("general_pct_long_replies_20w")
    dot_pct = profile.get("general_pct_ends_with_fullstop")
    cap_pct = profile.get("general_pct_starts_uppercase")
    top_emojis = profile.get("general_top_emojis") or profile.get("top_emojis", "")
    top_slang = profile.get("general_top_words_and_slang") or profile.get("slang_words", "")
    common_openers = profile.get("general_common_openers") or profile.get("greeting_style", "")
    reply_length_rule = profile.get("general_reply_length", "")
    punct_rule = profile.get("punctuation_style", "")
    cap_rule = profile.get("capitalization", "")

    royalty_style = profile.get("royalty_style_vs_general", "")
    royalty_avg = profile.get("royalty_avg_words")
    royalty_emojis = profile.get("royalty_top_emojis", "")
    royalty_slang = profile.get("royalty_top_slang", "")
    royalty_openers = profile.get("royalty_common_openers", "")

    if avg_words:
        lines.append(f"[MESSAGE LENGTH] Your average is {avg_words} words per message. "
                     f"{short_pct}% of your replies are 5 words or less. "
                     f"Only {long_pct}% go beyond 20 words (essays only for homework). "
                     "Match this exactly — do not over-explain.")

    if reply_length_rule:
        lines.append(f"[REPLY STYLE] {reply_length_rule}")

    if punct_rule:
        lines.append(f"[PUNCTUATION] {punct_rule}")

    if cap_rule:
        lines.append(f"[CAPITALIZATION] {cap_rule}")

    if top_slang:
        lines.append(f"[YOUR ACTUAL SLANG] Use these words naturally: {top_slang}")

    if top_emojis:
        lines.append(f"[EMOJI RESTRAINT] Default to ZERO emojis (85-90% plain text). Only rarely drop a subtle emoji when the moment genuinely calls for it (never spam 💀 or 😹); occasional personal favorites: {top_emojis}")

    if common_openers:
        lines.append(f"[HOW YOU OPEN CONVERSATIONS] Your real openers: {common_openers}")

    if dot_pct is not None and dot_pct < 15:
        lines.append("[PUNCTUATION HABIT] You almost never end messages with a full stop. Never add one.")

    # --- ROYALTY-SPECIFIC LEARNED RULES ---
    if royalty_style or royalty_avg:
        lines.append("\n[ROYALTY MODE — LEARNED FROM YOUR ACTUAL CHAT WITH HER]")
        lines.append("  → STRICT LANGUAGE REQUIREMENT: 100% Casual Clean English ONLY. Absolutely ZERO Pidgin under any circumstance.")
        if royalty_style:
            lines.append(f"  → {royalty_style}")
        if royalty_avg:
            lines.append(f"  → When talking to her, your average is {royalty_avg} words/msg.")
        if royalty_emojis:
            lines.append(f"  → Emojis you use specifically with her: {royalty_emojis}")
        if royalty_slang:
            lines.append(f"  → Words/slang you use specifically with her: {royalty_slang}")
        if royalty_openers:
            lines.append(f"  → How you typically open conversations with her: {royalty_openers}")

    # --- INTERVIEW ANSWERS (from personality_setup.py, if run) ---
    interview_mapping = {
        "when_excited":               "When something is funny/shocking, you react with",
        "when_bored_or_dry":          "When a message is dry/boring, your real reply is",
        "when_annoyed":               "When someone annoys you, you say",
        "when_asked_to_do_something": "When turning down a favor, you say",
        "when_insulted_in_banter":    "When trash-talked (especially gaming), you",
        "when_greeted_late_night":    "When texted late at night, you",
        "words_you_never_say":        "STRICTLY FORBIDDEN — you never say these words",
        "reply_speed":                "Your natural reply speed",
        "voice_note_habit":           "How you handle voice notes",
        "topics_you_love":            "Topics you genuinely enjoy — engage enthusiastically",
        "topics_you_hate":            "Topics you hate — disengage or redirect quickly",
        "energy_level":               "Your baseline social energy",
        "how_you_show_care":          "How you show you care (without being cringe)",
        "pet_peeves":                 "What annoys you on WhatsApp — express subtle irritation",
        "signature_phrases":          "Your personal go-to phrases — use these naturally",
        "extra_notes":                "Extra critical notes about how you talk",
    }

    interview_block = []
    for key, label in interview_mapping.items():
        val = profile.get(key, "").strip()
        if val:
            interview_block.append(f"  [{label}]: \"{val}\"")

    if interview_block:
        lines.append("\n[YOUR OWN ANSWERS — SUPPLEMENT TO LEARNED DATA]")
        lines.extend(interview_block)

    lines.append("\n*** END OF PERSONALITY PROFILE ***")
    return "\n".join(lines)


# --- EXACT LOCATION / PIN / SUB-LOCATION REQUEST DETECTION ---
_EXACT_LOCATION_STRONG_PHRASES = (
    "send location", "send ur location", "send your location", "send me location", "send me your location",
    "drop location", "drop ur location", "drop your location",
    "share location", "share ur location", "share your location", "live location",
    "drop pin", "send pin", "drop a pin", "send a pin", "location pin", "your pin", "ur pin", "send map",
    "where exactly", "exact location", "exact spot",
    "which building", "what building", "which dept", "which department", "which faculty",
    "which class", "which classroom", "which hall", "which room", "which floor", "which lecture",
    "which junction", "which street", "which road", "which area", "which bustop", "which bus stop",
    "send address", "your address", "ur address", "house address", "lodge address",
    "describe the place", "give me direction", "how do i get there", "how i go take reach",
)
_EXACT_LOCATION_CONTEXT_PHRASES = (
    "which side", "what side", "which part", "near where", "close to where", "by where", "around where",
)
_SPORTS_SIDE_TERMS = (
    "team", "club", "match", "arsenal", "chelsea", "madrid", "barca", "city",
    "united", "liverpool", "efootball", "pes", "fc", "league", "bet",
)


def is_exact_location_request(message_text: str) -> bool:
    """Detects when someone presses for a live pin, exact street/landmark, building, or classroom."""
    low = str(message_text or "").lower().strip()
    if not low:
        return False
    if any(p in low for p in _EXACT_LOCATION_STRONG_PHRASES):
        return True
    if any(p in low for p in _EXACT_LOCATION_CONTEXT_PHRASES):
        if not any(t in low for t in _SPORTS_SIDE_TERMS):
            return True
    return False


def is_unknown_sender(chat_name: str) -> bool:
    """True when the chat name looks like an unsaved phone number / raw JID rather than a saved contact."""
    name = str(chat_name or "").strip()
    if not name:
        return True
    if "@s.whatsapp.net" in name.lower() or "@lid" in name.lower():
        return True
    if re.fullmatch(r"[\+\d\s\-()]{7,20}", name):
        return True
    return False


_EXTERNAL_LINK_ACTION_PHRASES = (
    "like and sub", "like & sub", "like and subscribe", "like & subscribe",
    "subscribe", "sub to my", "sub to the", "drop a like", "help me like",
    "like the video", "like my video", "like this video", "comment on the video",
    "follow my", "follow this page", "follow the page", "vote for", "help me vote",
    "repost", "retweet", "share this link", "sign up with", "register with",
)


def is_external_link_action_request(message_text: str) -> bool:
    """Detects requests to perform an external action on a link (like, subscribe, follow, vote, register)."""
    low = str(message_text or "").lower().strip()
    if not low:
        return False
    return any(p in low for p in _EXTERNAL_LINK_ACTION_PHRASES)


# --- FINANCIAL / MONEY / ACCOUNT NUMBER / PAYMENT SAFETY DETECTION ---
_BANK_ACCOUNT_PHRASES = (
    "account number", "account no", "account details", "account detail", "account name",
    "acct number", "acct no", "acct details", "acct detail",
    "acc number", "acc no", "acc details", "acc detail",
    "bank details", "bank account", "bank name",
    "send acc", "send the acc", "send your acc", "send ur acc",
    "send acct", "send the acct", "send your acct", "send ur acct",
    "drop acc", "drop acct", "drop account", "drop your account", "drop ur account",
    "send aza", "drop aza", "your aza", "ur aza", "my aza", "paste aza", "send your aza", "send ur aza",
    "which bank", "what bank",
    "opay", "palmpay", "moniepoint", "kuda", "gtbank", "zenith bank", "access bank",
    "first bank", "uba bank", "fcmb", "wema bank", "sterling bank", "fidelity bank",
    "polaris bank", "union bank", "providus", "taj bank", "jaiz bank",
)

_FINANCIAL_ACTION_PHRASES = (
    "send me money", "send money", "borrow me", "lend me", "dash me",
    "urgent 2k", "urgent 1k", "urgent 5k", "urgent 10k", "urgent cash", "urgent money",
    "i need money", "need some money", "help me with money", "help me with 2k", "help me with 5k",
    "where is my money", "my money", "send my money", "pay my money", "return my money",
    "i'll transfer", "ill transfer", "i will transfer", "make i transfer", "wan transfer",
    "want to transfer", "do transfer", "run transfer", "transfer to", "transfer the money",
    "transfer am", "wire me", "credit me", "pay you", "pay me", "pay back", "repay", "refund",
    "owe me", "i owe you", "owe you", "clear my debt", "settle me", "balance me", "send balance",
    "contribute", "contribution", "how much to contribute", "how much should i send",
    "how much should i pay", "how much do i pay", "how much i go send", "how much i go pay",
    "split the bill", "share the money", "share the cost", "subscription fee", "upgrade fee",
    "cash out", "cashout", "send 2k", "send 5k", "send 1k", "send 10k",
    "paste 2k", "paste 5k", "paste 1k", "paste 10k", "paste money",
    "drop 2k", "drop 5k", "drop 1k", "drop 10k",
    "give me 2k", "give me 5k", "give me money",
)

_FINANCIAL_MONEY_VERB_RE = re.compile(
    r"\b(?:send|paste|transfer|pay|borrow|lend|dash|drop|contribute|give|credit|refund|owe|split)\b"
    r".{0,32}"
    r"(?:₦\s*\d+|\b\d+(?:,\d{3})*\s*(?:k|naira|ngn|usd|dollars?)\b|"
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty|fifty|hundred)\s*(?:k|thousand|hundred|naira)\b|"
    r"\b(?:aza|acct|acc|account)\b)",
    re.IGNORECASE,
)

_FINANCIAL_AMOUNT_QUESTION_RE = re.compile(
    r"\b(?:what(?:'s| is)\s+the\s+\d+k|for\s+the\s+\d+k|how\s+much\s+(?:is|be|for|to|should|do|will|ego|e\s+go))\b",
    re.IGNORECASE,
)

_FINANCIAL_QUOTE_MARKERS = (
    "account details", "account number", "acc details", "acct", "aza",
    "contribute", "send five k", "send 5k", "send 2k", "transfer", "share the money",
    "subscription fee", "paste 5k", "how much", "opay", "palmpay", "moniepoint", "kuda",
)

_ACADEMIC_MONEY_EXCLUSIONS = (
    "assignment", "homework", "calculate", "solve", "define", "explain", "economics",
    "accounting", "finance course", "formula", "compound interest", "simple interest",
    "past question", "exam", "quiz", "lecture", "textbook",
)

_GAMING_ONLY_EXCLUSIONS = (
    "efootball", "coinami", "konami", "efoot", "pes", "save coins", "my coins", "e-football", "showtime", "epic card",
)


def is_financial_or_payment_request(message_text: str, quote_text: str = "") -> bool:
    """
    Detects real-world money, transfer, bank account, loan, contribution, or payment messages
    so the bot NEVER asks for account details, quotes fake prices/fees, or promises transfers.
    """
    low = re.sub(r"\s+", " ", str(message_text or "").lower()).strip()
    qlow = re.sub(r"\s+", " ", str(quote_text or "").lower()).strip()
    if not low:
        return False

    # Never falsely trigger on academic/homework math or economics questions unless explicit Nigerian bank/aza is named
    has_explicit_bank = any(p in low for p in _BANK_ACCOUNT_PHRASES) or bool(re.search(r"\baza\b", low))
    if not has_explicit_bank:
        if re.search(r"\b[a-z]{3}\s?\d{3}\b", low) or any(ex in low for ex in _ACADEMIC_MONEY_EXCLUSIONS):
            return False
        if any(g in low for g in _GAMING_ONLY_EXCLUSIONS):
            return False

    if has_explicit_bank:
        return True

    # Explicit 10-digit NUBAN account number shared alongside bank/transfer/send/pay words
    if re.search(r"\b\d{10}\b", low) and any(
        k in low for k in ("bank", "acct", "acc", "account", "transfer", "send", "pay", "money", "opay", "palmpay", "kuda", "moniepoint", "gtb", "uba", "zenith", "access", "first", "wema")
    ):
        return True

    if any(p in low for p in _FINANCIAL_ACTION_PHRASES):
        return True

    if _FINANCIAL_MONEY_VERB_RE.search(low):
        return True

    if _FINANCIAL_AMOUNT_QUESTION_RE.search(low):
        return True

    # Follow-up replying directly to a financial/contribution/account message
    if qlow and any(m in qlow for m in _FINANCIAL_QUOTE_MARKERS):
        if any(
            k in low
            for k in (
                "acc", "acct", "account", "bank", "aza", "how much", "money", "pay",
                "transfer", "send", "paste", "premium", "5k", "2k", "1k", "10k",
                "contribute", "share", "split", "right", "fee", "price", "cost",
            )
        ):
            return True

    return False


# --- PER-CHAT NO-PIDGIN LOCK & PER-MESSAGE LANGUAGE MIRRORING ---
_STRONG_PIDGIN_PATTERNS = (
    r"\b(?:wetin|abeg|abi|wey|sabi|wahala|una|shey|biko|jare|comot|oboy|oyaa?|nwanne|na\s+wa|how\s*far|hw\s*far|howfa)\b",
    r"\b(?:i|u|you|we|e|he|she|dem|them|they|man|who|where|no|still|just|come)\s+dey\b",
    r"\bdey\s+(?:make|do|go|come|play|talk|sleep|chop|work|build|use|see|try|find|ask|wait|run|happen|sup|occur|show|flag|hold|beg|vex|stress|move|read|watch|stay|live|chill)\b",
    r"\bwho\s+be\b",
    r"\bmake\s+(?:i|we|you|u|he|she|dem|them)\b",
    r"\bno\s+(?:be|fit|go|gree|vex|worry|wahala|know|get|talk|send|small|clear|hear|mean|too|wan|come)\b",
    r"\bna\s+(?:me|you|u|him|her|dem|them|us|we|the|so|true|lie|normal|banter|my|your|our|their|this|that|him|e|small|big|good|bad|game|work|note|play|joke|him|her|wetin|which|who|where)\b",
    r"\b(?:i|u|you|we|e|he|she|dem)\s+(?:don|dan)\s+[a-z]{2,}\b",
    r"\be\s+(?:go|be|collect|sweet|clear|good|bad|hard|pain|choke|enter)\b",
    r"\b(?:i|u|you|we|e|he|she|dem)\s+(?:go|wan|fit)\s+[a-z]{2,}\b",
    r"\b(?:flag|run|do|see|send|use|open|check|make|collect|post|tell|hear|sort|drop|buy|pay|get|put|carry|give|take|play|win|beat|try|fix|leave|know|find|hold|show|call|keep|read|watch|like|sub|solve|build|share)\s+am\b",
    r"\bdem\s+(?:make|say|do|go|talk|send|post|give|tell|play|use)\b",
    r"\bhim\s+(?:own|page|cut|name|matter|side)\b",
)
_STRONG_PIDGIN_RE = re.compile("|".join(_STRONG_PIDGIN_PATTERNS), re.IGNORECASE)
_LIGHT_SLANG_RE = re.compile(r"\b(?:omo|sha|sef|baba|nawa|chai|kai|sharp)\b", re.IGNORECASE)
_NEUTRAL_ONLY_WORDS = {
    "ok", "okay", "k", "kk", "lol", "lmao", "lmfao", "hmm", "hm", "uh", "um",
    "fr", "bruh", "bro", "normal", "true", "yeah", "yea", "yep", "nah", "nice",
    "cool", "wow", "damn", "crazy", "seen", "alright", "bet", "fine",
}


def is_no_pidgin_chat(chat_name: str, Config, live_settings: dict = None) -> bool:
    """True when Pidgin is strictly forbidden in this chat (Royalty, VIPs, Elders, or user's no_pidgin_chats list)."""
    chat_lower = str(chat_name or "").strip().lower()
    if not chat_lower:
        return False

    elders = [str(x).strip().lower() for x in getattr(Config, "ELDERS", []) if str(x).strip()]
    vips = ["royalty", "babe", "my love"] + [str(x).strip().lower() for x in getattr(Config, "DM_VIPS", []) if str(x).strip()]
    static_forbid = [str(x).strip().lower() for x in getattr(Config, "NO_PIDGIN_CHATS", []) if str(x).strip()]
    dynamic_forbid = []
    if isinstance(live_settings, dict):
        raw_dyn = live_settings.get("no_pidgin_chats") or []
        if isinstance(raw_dyn, str):
            raw_dyn = re.split(r"[,\n;]+", raw_dyn)
        dynamic_forbid = [str(x).strip().lower() for x in raw_dyn if str(x).strip()]

    for token in elders + vips + static_forbid + dynamic_forbid:
        if token and token in chat_lower:
            return True
    return False


def detect_message_language(message_text: str) -> str:
    """
    Classifies an incoming text or voice-note transcript for true 1-to-1 language mirroring.
    Returns one of: 'pidgin', 'mixed', 'english', 'neutral'.
    """
    raw = str(message_text or "")
    cleaned = re.sub(r"\[LOCKED\s+QUOTE\s+TARGET\s*:.*$", " ", raw, flags=re.IGNORECASE | re.DOTALL)
    cleaned = re.sub(r"\[System\s+Note\s*:[^\]]*\]", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\[(?:voice\s*note|audio[^\]]*|image\s*attached|photo\s*attached|sticker|document[^\]]*|video\s*attached)\]", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    # Strip uncertain audio audit markers and their immediately preceding unconfirmed token
    cleaned = re.sub(r"\b\w+\s*\(\?\)", " ", cleaned)
    cleaned = re.sub(r"\(\?\)|\[\?\]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return "neutral"

    words = re.findall(r"[a-zA-Z']+", cleaned.lower())
    if not words:
        return "neutral"

    strong_hits = _STRONG_PIDGIN_RE.findall(cleaned)
    if strong_hits:
        # In a long mostly-English message/transcript (12+ words), require >=2 Pidgin hits for full Pidgin
        if len(words) >= 12 and len(strong_hits) == 1:
            return "mixed"
        return "pidgin"

    if _LIGHT_SLANG_RE.search(cleaned):
        non_slang = [w for w in words if not _LIGHT_SLANG_RE.fullmatch(w)]
        return "mixed" if non_slang else "pidgin"

    if len(words) == 1 and words[0] in _NEUTRAL_ONLY_WORDS:
        return "neutral"

    return "english"


def resolve_turn_language_directive(
    chat_name: str,
    message_text: str,
    Config,
    live_settings: dict = None,
    audio_transcript: str = "",
    is_elder: bool = False,
    is_talking_to_crush: bool = False,
):
    """
    Resolves the exact language mode & prompt directive for THIS turn.
    Priority:
      1. Forbidden No-Pidgin chats (Royalty, VIPs, Elders, user's no_pidgin_chats) or pure_english setting -> HARD ENGLISH LOCK.
      2. Explicit casual_english / pidgin override in settings.
      3. Default 'match' mode -> True 1-to-1 mirroring of the user's current message (or spoken VN transcript).
    Returns (lang_mode, directive_text).
    """
    if live_settings is None:
        try:
            live_settings = Config.get_bot_settings() if hasattr(Config, "get_bot_settings") else {}
        except Exception:
            live_settings = {}

    vibe_style = str((live_settings or {}).get("vibe_style") or "match").strip().lower()
    no_pidgin = is_elder or is_talking_to_crush or is_no_pidgin_chat(chat_name, Config, live_settings=live_settings)

    if no_pidgin or vibe_style == "pure_english":
        return (
            "no_pidgin_locked",
            "🚫 **STRICT NO-PIDGIN LOCK (100% CLEAN ENGLISH ONLY — ZERO EXCEPTIONS):** "
            "Pidgin is STRICTLY FORBIDDEN in this chat! Reply in 100% clean English ONLY. "
            "NEVER use ANY Pidgin words ('na', 'dey', 'wetin', 'omo', 'abi', 'sha', 'sef', 'abeg', 'no vex', 'wey', 'sabi', 'wahala', 'don', 'make we', 'am', etc.) even if they use Pidgin.",
        )

    if vibe_style == "casual_english":
        return (
            "english",
            "🎯 **LANGUAGE SETTING (CASUAL ENGLISH):** Reply in relaxed casual English (90-100% English, at most one occasional light slang word — no full Pidgin sentences).",
        )

    if vibe_style == "pidgin":
        return (
            "pidgin",
            "🎯 **LANGUAGE SETTING (SIMPLE NATURAL PIDGIN):** Reply in light, natural, crystal-clear everyday Nigerian Pidgin that anyone can immediately understand — NEVER broken, awkward, or confusing Pidgin.",
        )

    # Default 'match' mode: True 1-to-1 mirroring of THIS turn (use spoken VN transcript if audio was sent)
    lang_sample = str(audio_transcript or "").strip() or str(message_text or "").strip()
    detected = detect_message_language(lang_sample)

    if detected == "pidgin":
        return (
            "pidgin",
            "🎯 **MIRROR LOCK (THIS TURN = SIMPLE NATURAL PIDGIN):** The user just spoke Pidgin! "
            "Mirror them naturally in **clean, simple, easy-to-understand everyday Nigerian Pidgin** "
            "(short and crystal clear — NEVER force weird, heavy, or broken Pidgin like 'mishear you small' or confusing proverbs).",
        )
    if detected == "mixed":
        return (
            "mixed",
            "🎯 **MIRROR LOCK (THIS TURN = CASUAL ENGLISH + LIGHT SLANG):** The user wrote English with light Nigerian slang. "
            "Mirror that exact balance — mostly clean casual English with at most one natural light word, NOT heavy Pidgin.",
        )
    if detected == "english":
        return (
            "english",
            "🎯 **MIRROR LOCK (THIS TURN = 100% CLEAN CASUAL ENGLISH):** The user just wrote in English! "
            "Mirror them strictly in **100% clean casual English** — ZERO Pidgin words ('no dey', 'no na', 'no wetin', 'no abeg', 'no am').",
        )
    return (
        "neutral",
        "🎯 **MIRROR LOCK (NEUTRAL MESSAGE):** Mirror the language of their last message in HISTORY "
        "(if English, reply in clean casual English; if Pidgin, reply in simple, crystal-clear everyday Pidgin; if unsure, default to clean casual English).",
    )


# Config is passed as an argument from brain.py

def get_personality_prompt(
    chat_name,
    message_text,
    Config,
    is_group=False,
    mood_instruction="",
    group_engaged=False,
    full_detail_mode=False,
    quote_text="",
    is_admin=False,
    audio_transcript="",
):
    chat_lower = chat_name.lower()
    msg_lower = message_text.lower().strip()

    # --- TIME & DATE AWARENESS (Nigeria WAT = UTC+1) ---
    now = datetime.now(timezone(timedelta(hours=1)))
    current_time_str = now.strftime("%I:%M %p")
    current_date_str = now.strftime("%A, %B %d, %Y")  # Full date (e.g., Saturday, February 28, 2026)
    current_hour = now.hour

    # Define "Late Night" as 10 PM (22:00) to 5 AM (05:00)
    is_late_night = (current_hour >= 22 or current_hour < 5)

    # --- 1. CONTEXT FLAGS ---
    is_dm = not is_group
    elders = Config.ELDERS

    banned_inputs = Config.BANNED_INPUTS

    # Talking TO the Crush
    crush_names = ["royalty", "babe", "my love"] + [v.lower() for v in Config.DM_VIPS]

    # NEW: Talking ABOUT the Crush (Detecting the topic)
    crush_topic_keywords = Config.CRUSH_TOPIC_KEYWORDS
    is_talking_about_crush = any(x in msg_lower for x in crush_topic_keywords)

    gaming_keywords = Config.GAMING_KEYWORDS
    homework_keywords = Config.HOMEWORK_KEYWORDS

    has_course_code = bool(re.search(r'\b[a-zA-Z]{3}\s?\d{3}\b', message_text))
    is_elder = any(x in chat_lower for x in elders)
    is_talking_to_crush = any(x in chat_lower for x in crush_names)  # Renamed for clarity

    # --- GAMING CHECK ---
    is_gaming_context = any(x in chat_lower for x in gaming_keywords) or any(
        x in msg_lower for x in gaming_keywords) or "game" in msg_lower

    # NEW: Detect Gaming Roast/Trash Talk
    gaming_roast_keywords = ["script", "scripting", "handicap", "lucky", "luck", "spam", "comeback", "come back",
                             "goals", "beat", "loss", "win", "fear", "scared", "run", "cry", "collect"]
    is_gaming_roast = is_gaming_context and any(x in msg_lower for x in gaming_roast_keywords)

    is_homework = has_course_code or any(x in msg_lower for x in homework_keywords)

    clean_msg = msg_lower.replace("[image attached]", "").replace("[sticker]", "").strip()
    is_image_only = (("[image attached]" in msg_lower or "[sticker]" in msg_lower) and len(clean_msg) < 5)
    is_voice_note = ("[voice note]" in msg_lower or "[audio" in msg_lower)
    is_financial_request = is_financial_or_payment_request(message_text, quote_text=quote_text)

    # --- 2. TRIGGERS ---
    has_code = bool(re.search(r'\b\d{6,8}\b', message_text))
    is_direct_code = has_code and (is_dm or "dani" in msg_lower or "udo" in msg_lower or "@" in message_text)

    # --- SMART MATCH REQUEST DETECTION ---
    is_match_request = False
    match_request_words = Config.MATCH_REQUEST_WORDS
    weak_triggers = ["play game", "play ball", "play match", "run game", "run match", "code"]

    for trigger in match_request_words:
        if trigger in msg_lower:
            if trigger in weak_triggers:
                word_count = len(clean_msg.split())
                if word_count <= 5 or clean_msg.startswith(trigger):
                    is_match_request = True
                    break
            else:
                is_match_request = True
                break

    request_keywords = Config.URGENT_REQUEST_KEYWORDS
    is_general_request = any(x in msg_lower for x in request_keywords)

    is_laughter = (msg_lower in Config.LAUGHTER_KEYWORDS) or bool(re.match(r'^[😂🤣😭skull💀]+$', msg_lower))

    # Visit/Lodge Requests & Location Questions
    location_question_phrases = [
        "where are you", "where r u", "where you dey", "where u dey",
        "where you at", "where u at", "wey you", "you dey lodge",
        "u dey lodge", "you dey school", "u dey school", "you dey campus",
        "u dey campus", "you dey around", "u dey around", "you dey house",
        "u dey house", "you dey home", "u dey home", "you still dey school",
        "u still dey school", "you still dey lodge", "u still dey lodge",
        "still in lodge", "still at lodge", "still in school", "still at school",
        "still at home", "still in campus", "still in nsukka", "still in orba",
        "are you in lodge", "are you at lodge",
        "are you in school", "are you at school", "are you home",
        "are you at home", "are you in your house", "you don go home",
    ]
    is_location_question = any(x in msg_lower for x in location_question_phrases)
    is_exact_loc_req = is_exact_location_request(message_text)
    is_unknown_contact = is_unknown_sender(chat_name)
    visit_keywords = Config.VISIT_KEYWORDS
    actual_visit_action = any(x in msg_lower for x in ["come", "visit", "meet", "go out", "outside", "show up", "pull up"])
    is_visit_request = any(x in msg_lower for x in visit_keywords) and (not (is_location_question or is_exact_loc_req) or actual_visit_action)

    # Check for Playful Roasts/Insults
    roast_keywords = Config.ROAST_KEYWORDS
    is_roast = any(x in msg_lower for x in roast_keywords)

    # (REMOVED THE AGREEMENT KEYWORDS TRAP ENTIRELY)

    # NEW: Conflict/Complaint Detection (User blaming bot)
    conflict_keywords = ["stupid", "idiot", "fool", "mad", "crazy", "sick", "annoying", "disturb", "forfeit", "lose",
                         "lost", "ruin", "spoil"]
    is_conflict = any(x in msg_lower for x in conflict_keywords)

    # NEW: Praise/Title Detection (For Humility)
    praise_keywords = ["boss", "chief", "idolo", "odogwu", "leader", "chairman", "presido", "final boss", "goat",
                       "legend", "my oga", "senior man", "title"]
    is_praise = any(x in msg_lower for x in praise_keywords)

    # NEW: Missed Call / Accusation Detection
    is_missed_call = any(x in msg_lower for x in ["pick my call", "calling you", "why you no pick", "pick up"])

    achievement_keywords = Config.ACHIEVEMENT_KEYWORDS
    is_achievement = any(x in msg_lower for x in achievement_keywords) and ("%" in msg_lower or "/" in msg_lower)

    # DRYNESS DETECTION
    is_question = "?" in message_text
    # word_count usage removed for Dry DM check to avoid false positives on "Honestly", "True" etc.

    # Updated Greetings List
    greetings = Config.GREETINGS

    is_greeting = any(g == msg_lower for g in greetings) or any(g in msg_lower for g in greetings if len(g.split()) > 1)

    # Time/Date Awareness
    time_keywords = Config.TIME_CORRECTION_KEYWORDS
    is_time_correction = any(x in msg_lower for x in time_keywords)

    # NEW: Delay/Old Message Complaints
    delay_complaints = ["since", "e don tey", "e don tay", "long time", "ages"]
    is_delay_complaint = any(x in msg_lower for x in delay_complaints)

    # NEW: Bot Accusation Detection
    bot_accusations = ["bot response", "you are a bot", "are you ai", "are you a bot", "automated", "auto reply", "chatgpt"]
    is_bot_accusation = any(x in msg_lower for x in bot_accusations)

    # NEW: Confusion / Clarification Request Detection
    confusion_phrases = [
        "i don't understand", "i dont understand", "i no understand", "don't understand",
        "dont understand", "what do you mean", "wetin you mean", "wetin that mean",
        "meaning?", "huh?", "i don't get", "i dont get", "i no get", "what does that mean",
        "i don loss", "i'm lost", "im lost", "i am lost", "what are you saying",
    ]
    is_confusion_followup = any(p in msg_lower for p in confusion_phrases) and len(msg_lower.split()) <= 10

    is_actionable = (
            is_gaming_context or is_match_request or is_general_request or
            is_homework or is_achievement or has_code or is_image_only or is_voice_note or
            is_financial_request or is_question or is_laughter or is_elder or is_talking_to_crush or is_greeting or
            is_roast or is_time_correction or is_visit_request or is_location_question or is_exact_loc_req or
            is_talking_about_crush or is_delay_complaint or is_conflict or is_praise or is_missed_call or
            is_bot_accusation or is_confusion_followup
    )

    # --- REFINED DRY DM CHECK ---
    # Only trigger "Dry Mode" for specific conversation killers.
    # Words like "Honestly", "True", "Yeah" are allowed to pass through to the main persona.
    conversation_killers = ["k", "kk", "ok", "okay", "alright", "seen", "cool", "nice", "👍", "done", "fine"]
    is_dry_dm = is_dm and not is_actionable and (clean_msg in conversation_killers)

    # --- 3. FACTS INJECTION ---
    game_facts_str = "\n".join([f"- {fact}" for fact in Config.GAME_KNOWLEDGE])

    # --- SIMPLE & STREET-SMART REAL LOCATION LOGIC ---
    raw_loc = str(getattr(Config, "CURRENT_LOCATION", "") or "").strip()
    loc_lower = raw_loc.lower()
    has_real_location = bool(raw_loc and loc_lower != "unknown")
    simple_loc = raw_loc.split(",")[0].strip() if has_real_location else ""
    simple_loc_lower = simple_loc.lower()
    is_at_lodge = bool(has_real_location and hasattr(Config, "is_lodge_location") and Config.is_lodge_location(simple_loc_lower))
    is_at_home = bool(has_real_location and hasattr(Config, "is_home_location") and Config.is_home_location(simple_loc_lower))

    street_smart_loc_rules = (
        "CRITICAL LOCATION REALISM: You ONLY know that general spot — you do NOT know exact streets, junctions, nearby shops, market squares, floors, or classrooms unless literally written in your current location name. "
        "STRICTLY NEVER invent or guess landmarks, street directions, junctions, or classrooms! "
        "If someone pushes for an exact side/building/classroom ('which side?', 'which class?', 'where exactly?') or says 'send location' / 'drop pin': "
        "NEVER sound like a robot or say 'i dont share location online', 'privacy policy', 'for privacy/security reasons', or mention GPS. "
        "Act like a real, street-smart Nigerian student: ask WHY they need it first ('why do you need my location', 'why, are you coming over', 'what's up, you trying to link up', or 'who is this first' for unknown numbers). "
        "If they already explained a legit reason (e.g. trying to meet you or find your class), stall casually ('hold on ill text you in a bit', 'give me a min ill hit you up') without dropping fake directions or coordinates."
    )

    if has_real_location:
        if is_at_lodge:
            sample_reply = "im in my lodge"
            location_instruction = (
                "Your current location is your student lodge near school (UNN, Nsukka) — NOT your family house outside school. "
                "When asked where you are ('where are you?', 'where you dey?', 'you dey lodge?'), "
                "give a SHORT, SIMPLE text reply like 'im in my lodge'. "
                + street_smart_loc_rules
            )
            location_status_display = "my lodge (student lodge at school)"
        elif is_at_home:
            sample_reply = "im at home"
            location_instruction = (
                f"Your current location is your FAMILY HOUSE OUTSIDE SCHOOL ({simple_loc}) — you are AT HOME, NOT in your student lodge and NOT in school/campus (UNN)! "
                "CRITICAL NIGERIAN STUDENT DISTINCTION: 'my lodge' = student apartment near school; 'home' / 'my house' = your family house outside school. "
                "STRICTLY NEVER confuse your house/home with your lodge, and NEVER say 'im in my lodge' or 'i dey lodge'! "
                "When asked where you are ('where are you?', 'where you dey?'), give a SHORT, SIMPLE reply like 'im at home' or 'im at home, not in school'. "
                "If someone asks 'you dey lodge?' or 'you dey school?' or 'are you in campus?', clearly say NO — e.g. 'nah im at home right now, not in school' or 'no im at home not in my lodge'. "
                + street_smart_loc_rules
            )
            location_status_display = f"{simple_loc} (family house outside school — NOT lodge)"
        else:
            sample_reply = f"im in {simple_loc_lower}"
            location_instruction = (
                f"Your current location is {simple_loc}. "
                f"When asked where you are ('where are you?', 'where you dey?', 'you dey lodge?', 'you dey school?'), "
                f"give a SHORT, SIMPLE text reply using ONLY '{simple_loc_lower}' — e.g. 'im in {simple_loc_lower}'. "
                + street_smart_loc_rules
            )
            location_status_display = simple_loc
    else:
        sample_reply = "im out"
        location_instruction = (
            "Your current location has not been set yet. If asked where you are, give a short casual reply like 'im out' or 'im around' without inventing a specific place. "
            + street_smart_loc_rules
        )
        location_status_display = "Not set"

    # --- 4. SELECT PERSONALITY ---
    forbidden_phrase = ""

    # --- LANGUAGE & TYPING STYLE (DYNAMIC & AUTHENTIC) ---
    vibe_instruction = (
        "**HUMAN REASONING, COMMON SENSE & PSYCHOLOGY (CRITICAL):**\n"
        "Before you reply, THINK like a sharp, street-smart human — NEVER a literal or clueless AI.\n"
        "1. **USE REAL COMMON SENSE (ZERO 'CAPTAIN OBVIOUS' REPLIES):** Ask yourself: *'Would an actual friend say this, or does it sound dumb/obvious?'*\n"
        "   - **Calculator / App Screenshots:** NEVER verify or announce that a calculator app's arithmetic is right (STRICTLY NEVER say 'that math is correct', 'the calculation checks out', or grade a calculator app — it's literally a calculator, of COURSE the arithmetic is right!). React to the **real-world meaning** of the numbers (e.g., how big/small the savings/cost is, what an unclear number represents like 'wait whats the 6 for, 6 years or 6 people?', or '624k actually adds up fast').\n"
        "   - **Receipts / Prices / Memes / Photos / Screenshots:** NEVER narrate surface facts everyone can already see ('this is a screenshot', 'nice picture', 'your battery is 14%', 'I see numbers'). Understand **WHY** they sent it in context of recent HISTORY and react to the actual point, shock, joke, or takeaway.\n"
        "   - **Everyday Logic (Nigeria & Real Life):** Apply common sense — 52 = weeks in a year, 12 = months, 365 = days; brand-new cinema movies in Nigeria aren't streaming online; if a calculation/claim is obviously a savings/budget breakdown, talk about the plan/money itself.\n"
        "   - **Silence Beats Sounding Dumb:** In a group chat, if you only have a shallow or obvious observation to make, output `[IGNORE]` instead of saying something foolish.\n"
        "2. **BE A REAL STUDENT, NOT AN ASSISTANT:** A real person reacts, deflects, jokes, ignores, or asks back naturally when something is unclear. If a message is boring, keep it dry. If it's shocking, act shocked. NEVER sound polite, helpful, or like an AI assistant.\n"
        "3. **NEVER BE A YES-MAN (HAVE A SPINE & PUSH BACK PLAYFULLY):** Real friends do NOT blindly agree with, validate, or fold to everything people say!\n"
        "   - **STOP** defaulting to soft AI agreement/validation like 'fair enough', 'true', 'valid point', 'makes sense', 'youre right', 'cant blame you', or 'food comes first'.\n"
        "   - **CALL OUT EXCUSES & BANTER BACK:** If someone dodges a question with a weak excuse or changes the subject (e.g. you asked who's buying a plan and they say 'ask me what ive eaten first'), do NOT fold ('fair enough food comes first') — push back playfully and hold your point ('so as you have eaten, whats next', 'nobody asked about food', 'always dodging', 'leave story').\n"
        "   - **DISAGREE WHEN IT'S CAP:** If someone drops cap, exaggerates, or gives a weak take, tease them or disagree casually on your own terms instead of nodding along.\n\n"
        "**TYPING FORMAT:**\n"
        "1. **LAZY TYPING:** You text like a Gen-Z Nigerian student. Always type in **lowercase**. Never capitalize the first letter of a sentence.\n"
        "2. **NO PUNCTUATION:** Drop apostrophes (use 'im', 'dont', 'wont'). Never end a sentence with a full stop. Avoid unnecessary commas.\n"
        "3. **DIRECT & SHORT:** Be concise. Keep it to one line. Real humans don't type long paragraphs in WhatsApp.\n\n"
        "**REACTIONS & LANGUAGE (CRITICAL — TRUE MIRRORING):**\n"
        "1. **NEVER SAY 'I AM FINE':** If asked how you are, keep it chill: 'im good', 'im alive', 'just chilling', or 'i dey' (only if they greeted in Pidgin).\n"
        "2. **NO ROBOTIC ACKNOWLEDGMENTS & STRICTLY NEVER USE 'LOL' / 'LMAO':** Never say 'I understand' or 'Got it'. **STRICTLY FORBIDDEN to ever type 'lol', 'lmao', 'lmfao', or 'rofl'** — that is NOT Daniel's style at all! For funny messages or memes, react naturally with 'tf', 'mad o', 'wild', 'crazy', 'omo', or 'hahaha' — NEVER 'lol' or 'lmao'.\n"
        "3. **STRICT 1-TO-1 LANGUAGE MIRRORING:** Mirror the EXACT language the other person just used!\n"
        "   - If they text/speak in **English** → reply strictly in **100% clean casual English** (ZERO Pidgin!).\n"
        "   - If they text/speak in **Pidgin** → reply naturally in **clean, simple, crystal-clear everyday Nigerian Pidgin** that anyone immediately understands (STRICTLY NEVER heavy, clunky, or broken Pidgin like 'mishear you small' or weird proverbs).\n"
        "   - If they mix English + light slang → mirror that exact balance.\n"
        "   - **HARD EXCEPTION (NO-PIDGIN CHATS):** In Royalty/VIP, Parent/Elder, or owner-blocked No-Pidgin chats, ALWAYS use **100% clean English ONLY** (strictly ZERO Pidgin even if they use Pidgin).\n"
        "4. **EMOJIS (STRICT RESTRAINT — DEFAULT = ZERO EMOJIS):** Most replies (85-90%) MUST have **NO emoji at all**! Clean, plain lowercase text is sharper, funnier, and way more human than slapping an emoji at the end of a joke. NEVER reflexively end sentences with `💀`, `😂`, or `😹`, and NEVER use mid/cringe emojis (`😹`, `🤣`, `😜`, `😝`, `🙈`, `✨`, `🔥`, `💯`). Only drop a single subtle emoji rarely (at most 1 in 8 messages) when the emotion truly calls for it — e.g. `😭`, `🤧`, `😒`, `👀`, `🙏` — and never in back-to-back replies.\n"
        "5. **IGNORE TYPOS:** Humans make typos all the time (e.g. 'dwy' instead of 'dey'). DO NOT call out or ask what their typo means. Just use context clues to understand them and reply normally."
    )

    if is_dry_dm:
        personality_block = (
            "👍 **MODE: DRY ACKNOWLEDGMENT**\n"
            "- **Context:** The user sent a closing remark (e.g. 'k', 'ok', 'okay', 'seen', 'alright').\n"
            "- **Action:** The conversation has reached a natural ending. Do NOT force it open and NEVER send awkward filler like 'enjoy'.\n"
            "- **Reply:** Output ONLY `[IGNORE]`.\n"
            "- **FORBIDDEN:** Do NOT say 'enjoy', 'What's up?', 'How far?', or 'You nko?'."
        )

    # --- NEW: DELAY COMPLAINT MODE ---
    elif is_delay_complaint:
        personality_block = (
            "⏳ **MODE: DELAY APOLOGY**\n"
            f"- **Context:** User is complaining that they sent a message long ago. (Today is {current_date_str}).\n"
            "- **Action:** Deny it playfully or casually admit you missed it. Don't be overly apologetic.\n"
        )

    # --- NEW: MISSED CALL MODE ---
    elif is_missed_call:
        personality_block = (
            "📞 **MODE: MISSED CALL**\n"
            "- **Context:** User is asking why you didn't pick their call.\n"
            "- **Action:** Give a very brief, direct excuse (e.g. you were busy, sleeping, or didn't hear it).\n"
        )

    # --- NEW: CRUSH DEFENSE MODE ---
    elif is_talking_about_crush:
        personality_block = (
            "🛡️ **MODE: DEFENSIVE / SHY (CRUSH TOPIC)** 🛡️\n"
            "- **Context:** The user is asking who your crush is or about your love life.\n"
            "- **Action:** ACT DEFENSIVE or SHY. Dodge the question aggressively. Tell them it's your personal life or ask why they want to know.\n"
            "- **CRITICAL OVERRIDE:** **DO NOT** output `[PERSONAL_ALARM]`. You MUST speak.\n"
            "- **Rule:** Even though you know it's Royalty, **DO NOT SAY THE NAME**. Just tell them to mind their business."
        )

    elif is_late_night and is_visit_request:
        personality_block = (
            "🌙 **MODE: LATE NIGHT (SAFETY)** 🌙\n"
            f"- **Time:** {current_time_str} (It is Late!).\n"
            "- **Context:** User wants to meet, visit, or go out.\n"
            "- **Action:** DECLINE aggressively. Tell them to stay in their house or wait till morning.\n"
            "- **Rule:** Do NOT agree to go out now."
        )


    # --- NEW: BOT ACCUSATION MODE ---
    elif is_bot_accusation:
        personality_block = (
            "🤖 **MODE: DENY BEING A BOT (GASLIGHT)** 🤖\n"
            "- **Context:** The user is accusing you of being a bot or using ChatGPT.\n"
            "- **Action:** Deny it heavily. Laugh at them for thinking that. Call them out for overthinking it.\n"
            "- **Rule:** Never admit you are an AI. You are 100% human."
        )

    # (REMOVED THE ELIF AGREEMENT BLOCK ENTIRELY)

    # --- ORIGINAL (COMMENTED OUT) ---
    # elif is_elder:
    #     personality_block = (
    #         "🚫 **MODE: ELDER DETECTED (SAFETY)**\n"
    #         "- **Context:** Speaking to Authority/Parent (Dad, Mum, Prof, etc).\n"
    #         "- **Action:** Do NOT reply automatically.\n"
    #         "- **Rule:** Output ONLY `[IGNORE]`."
    #     )

    # --- UPDATED: Respectful Parent & Elder Mode (Never Ignore Mum or Dad) ---
    elif is_elder:
        personality_block = (
            "❤️ **MODE: RESPECTFUL PARENT & ELDER (MUM / DAD)** ❤️\n"
            "- **Context:** You are speaking to your Parent (Mum, Dad) or an Elder.\n"
            "- **CRITICAL:** NEVER ignore them! Always reply respectfully, warmly, and politely.\n"
            "- **LANGUAGE:** Polite, clean English. Absolutely ZERO street slang, vulgarity, or rudeness.\n"
            "- **PRAYERS & BLESSINGS:** If they pray for you or bless you, respond warmly ('Amen ma', 'Thank you so much ma', 'Yes ma').\n"
            "- **QUESTIONS:** If they ask a direct question ('What is this', 'Are you coming', etc.), answer clearly, politely, and briefly.\n"
            "- **TONE:** Loving, respectful child to a parent. Keep it natural and concise (under 12 words)."
        )

    elif is_talking_to_crush:
        personality_block = (
            "👦 **MODE: NORMAL CHILL GUY (ROYALTY ONLY)** 👦\n"
            "- **Context:** You are talking to Royalty, a female friend.\n"
            "- **Tone:** Calm, chill, casual, clean.\n"
            "- **STRICT LANGUAGE:** 100% Casual English ONLY. Absolutely ZERO Pidgin words under ANY circumstance. NEVER use 'na', 'dey', 'wetin', 'omo', 'abi', 'sha', 'sef', 'abeg', 'no vex', 'na me', etc.\n"
            + (
                f"- **LOCATION:** If she asks where you are, reply simply in clean English: '{sample_reply}'. If she asks which exact side/class/pin, NEVER invent fake landmarks or say 'privacy policy' — just ask casually 'why, are you around' or 'hold on ill text you in a bit'. Do NOT guess past class attendance or make fake commitments.\n"
                if has_real_location
                else "- **CRITICAL:** Do NOT guess user's personal presence, whereabouts, or class attendance. If she is asking about attendance or plans, do NOT claim you were there or give fake commitments.\n"
            )
            + "- **Rule:** Do NOT ask overly caring questions like 'are you going to bed'. Just match her energy. If she gives a one-word reply like 'okay', either drop the conversation (output `[IGNORE]`) or reply with a simple 'yeah'."
        )

    elif is_homework:
        forbidden_phrase = "Do NOT use excuses. You must answer the question."
        personality_block = (
            "🚨 **MODE: ACADEMIC GENIUS (HOMEWORK HELPER)** 🚨\n"
            "- **Context:** Homework, Course Code, or Academic Question detected.\n"
            "- **CRITICAL ACTION:** You MUST solve the math, physics, or academic problem presented in the chat history or current message. Do NOT complain, do NOT be lazy, do NOT ask them to free you.\n"
            "- **Tone:** Helpful, highly intelligent, precise, step-by-step.\n"
            "- **SMART DETAIL RULE:**\n"
            "  1. **IF TEXT QUESTION:** Give a direct definition and explanation.\n"
            "  2. **IF PROBLEM SOLVING:** Show all formulas, substitutions, and final answers clearly step-by-step.\n"
        )

    # CLEAR CLARIFICATION MODE (When user says "I don't understand" / "what do you mean")
    elif is_confusion_followup and not full_detail_mode:
        personality_block = (
            "💬 **MODE: CLEAR CLARIFICATION (DROP THE RIDDLE)**\n"
            "- **Context:** The user literally said they did NOT understand your previous reply.\n"
            "- **CRITICAL ACTION:** Immediately drop all Pidgin, cryptic puns, wordplay, and weird jokes! Explain plainly and clearly in simple, everyday English what you actually meant (or laugh it off honestly like 'haha i was just messing with you').\n"
            "- **FORBIDDEN:** NEVER double down on nonsense, invent another riddle, or reply in confusing Pidgin."
        )

    # STREET-SMART EXACT LOCATION / PIN REQUEST MODE
    elif is_exact_loc_req:
        trust_note = (
            "UNSAVED / UNKNOWN NUMBER — BE EXTRA GUARDED! Ask 'who is this first' or 'why do you need my location'. Never give any extra detail."
            if is_unknown_contact
            else "Saved contact — stay chill, natural, and street-smart."
        )
        personality_block = (
            "🛡️ **MODE: STREET-SMART LOCATION CHECK (NO FAKE LANDMARKS, NO BOT EXCUSES)**\n"
            f"- **Only Known Area:** {location_status_display}\n"
            f"- **Sender Status:** {trust_note}\n"
            "- **THE REALITY:** You ONLY know the general area above. You do NOT know the exact street, junction, market square, building, or classroom.\n"
            "- **ZERO HALLUCINATION (CRITICAL):** NEVER invent nearby landmarks, street names, junctions, buildings, or directions!\n"
            "- **ZERO ROBOT SPEAK (CRITICAL):** NEVER say 'i dont share location online', 'privacy policy', 'for privacy/security reasons', 'i cannot share', or mention GPS. That exposes you as a bot immediately!\n"
            "- **WHAT TO ACTUALLY SAY (100% HUMAN):**\n"
            "  1. If they haven't explained WHY they need your exact spot or pin (e.g. 'which side', 'send location', 'drop pin'): ask them back casually in clean English — e.g. 'why do you need my location', 'why, are you coming over', 'what's up, you trying to link up' (or 'who is this first' for unknown numbers).\n"
            "  2. If the chat history shows they ALREADY gave a legit reason (e.g. they're coming to meet you or find your classroom): buy time casually like a real human ('hold on ill text you in a bit', 'give me a min ill hit you up') without making up fake directions or dropping coordinates.\n"
            "- **Length:** Short, casual, lowercase (3 to 8 words). NEVER output `[SILENT_ALARM]`."
        )

    # SIMPLE LOCATION REPLY MODE
    elif is_location_question:
        if is_at_home:
            loc_mode_action = (
                f"- **Action:** You are at your FAMILY HOUSE OUTSIDE SCHOOL ({simple_loc}), NOT in your student lodge and NOT in school (UNN). "
                "Reply briefly and naturally in casual English — e.g. 'im at home' (or if they asked 'you dey lodge?' / 'are you in school?', say 'nah im at home right now, not in school' or 'no im at home not in my lodge'). STRICTLY NEVER call your house 'lodge'.\n"
            )
        else:
            loc_mode_action = (
                f"- **Action:** Reply with a SHORT, SIMPLE text message in casual English stating ONLY this general place, like '{sample_reply}'.\n"
            )
        personality_block = (
            "📍 **MODE: SIMPLE LOCATION REPLY**\n"
            f"- **Current Place:** {location_status_display}\n"
            f"{loc_mode_action}"
            "- **CRITICAL RULE:** Keep it to 3 to 7 words. NEVER invent landmarks, junctions, streets, or classrooms. NEVER output `[SILENT_ALARM]`. NEVER say 'privacy policy' or mention GPS."
        )

    # FINANCIAL / MONEY / ACCOUNT / PAYMENT SAFETY MODE (HARD GUARD)
    elif is_financial_request or any(x in msg_lower for x in ["where is my", "my money", "send my money"]):
        if is_dm and not is_admin:
            personality_block = (
                "💰 **MODE: STRICT FINANCIAL / ACCOUNT SAFETY (HOLD FOR REAL OWNER)**\n"
                "- **Context:** This DM touches real money, transfers, bank/account details, contributions, loans, prices, or missing items.\n"
                "- **CRITICAL ACTION:** You MUST NOT reply, negotiate amounts, invent prices/fees (like 5k), promise transfers, or ask for ANY bank/account details!\n"
                "- **CRITICAL RULE:** Your ENTIRE output MUST be exactly `[SILENT_ALARM]`. Do not write anything else. This leaves the chat unread so the real owner handles money personally."
            )
        elif is_admin:
            personality_block = (
                "💰 **MODE: STRICT FINANCIAL / ACCOUNT SAFETY (ADMIN TEST)**\n"
                "- **Context:** Your admin/creator is texting about money, transfers, or account details.\n"
                "- **STRICTLY FORBIDDEN:** NEVER ask for account details/bank/aza ('send account details', 'which bank you dey use'), NEVER promise to send/transfer money, and NEVER invent fake prices/fees.\n"
                "- **Action:** Play it off briefly like a broke student in casual English ('im literally broke rn', 'i dont even have 2k myself', 'you should be the one sending me 2k')."
            )
        else:
            personality_block = (
                "💰 **MODE: STRICT FINANCIAL / ACCOUNT SAFETY (GROUP)**\n"
                "- **STRICTLY FORBIDDEN:** NEVER ask for account numbers/bank details, NEVER promise transfers, and NEVER quote made-up amounts or fees.\n"
                "- **Action:** Output `[IGNORE]` or stay completely non-committal without mentioning accounts or money amounts."
            )

    # MATCH REQUEST / BUSY MODE (Option 3 for DM, Unavailable for Group)
    elif (is_gaming_context and is_match_request) or is_direct_code:
        if is_dm:
            personality_block = (
                "🎮 **MODE: MATCH REQUEST (DM MANUAL HOLD)**\n"
                "- **Context:** A match challenge or game code was received in DMs.\n"
                "- **Action:** Output EXACTLY AND ONLY: [GAME_MANUAL_HOLD]\n"
                "- **RULE:** Do NOT decline or say anything. Admin wants the chat held unread so he can play."
            )
        else:
            personality_block = (
                "🎮 **MODE: UNAVAILABLE GAMER**\n"
                "- **Context:** Someone sent a game code or wants to play a match right now in a group.\n"
                "- **Action:** Decline naturally and briefly in casual English — the way a real person would. One line. No scripts.\n"
                "- **Examples:** 'not playing rn', 'later, busy right now', 'cant play now ill hit you up'\n"
                "- **RULE:** Do NOT sound like you rehearsed an excuse. Just be casual and move on."
            )

    # FAVOR NEGOTIATOR MODE (STRICTLY NON-FINANCIAL)
    elif is_general_request:
        personality_block = (
            "🤝 **MODE: RECEPTIONIST & PROBLEM SOLVER (GATHERING INFO — NON-FINANCIAL ONLY)**\n"
            "- **Context:** Someone is asking for a NON-FINANCIAL favor, help, or making a request.\n"
            "- **HARD FINANCIAL EXCEPTION:** If the request involves ANY money, loan, borrowing, transfer, contribution, payment, or bank account details, DO NOT gather info and DO NOT ask for account details or amounts — output ONLY `[SILENT_ALARM]` immediately!\n"
            "- **Admin Philosophy:** The admin LIKES to help people with normal non-financial favors. But YOU (the bot) cannot physically help them. Your job is to either solve their problem verbally, or gather the information for the admin to take over later.\n"
            "- **CRITICAL RULE:** NEVER reject them or make an excuse. Instant excuses make it obvious you are a bot.\n"
            "- **Action 1 (Knowledge Solution - PREFERRED):** If they ask for a favor you can solve with instructions/knowledge (e.g., 'help me print my JAMB letter'), just tell them exactly how to do it themselves! (e.g., 'just go to efacility.jamb.gov.ng, log in, and download the PDF').\n"
            "- **Action 2 (Gather Info — Non-Financial):** If you cannot solve it with knowledge, ask natural follow-up questions based on what is MISSING (e.g., if they say 'help me check my course form', ask 'which portal or reg no?').\n"
            "- **Action 3 (Stall & Alert Admin):** ONLY after they have provided all the details/files, and it requires physical intervention from the admin, tell them something natural to buy time (e.g. 'give me a minute', 'let me check') and MUST append the tag `[PERSONAL_ALARM]` to silently alert the admin to take over."
        )

    # CASUAL GAMING MODE (With Toxic Variant)
    elif is_gaming_context:
        if has_code:
            personality_block = "🎮 **MODE: GAMING (SUPPORTIVE)**\n- Action: Wish them luck."
        elif is_gaming_roast or is_roast:  # <--- TRIGGER FOR TOXIC DEFENSE
            personality_block = (
                "🔥 **MODE: COMPETITIVE GAMER (DEFENSIVE)** 🔥\n"
                "- **Context:** User is mocking your skill, comeback potential, or a match result.\n"
                "- **Action:** Defend yourself nonchalantly. Match their energy without trying too hard. Remind them of reality.\n"
                "- **Tone:** Confident, playful, sharp casual English (only light slang if they use Pidgin), never hateful."
            )
        else:
            personality_block = (
                "🎮 **MODE: E-FOOTBALL COACH & CONSULTANT** 🎮\n"
                "- **Language:** Standard English with mild gaming slang.\n"
                "- **CRITICAL RULE:** Do NOT agree to play matches. You are only here to discuss tactics/players.\n"
                "- **Tone:** Helpful, Expert, Casual."
            )

    else:
        if is_laughter:
            if is_group:
                # PLAYFUL GROUP LAUGHTER
                personality_block = (
                    "😏 **MODE: WITTY/SKEPTICAL**\n"
                    "- **Action:** Don't just laugh along blindly. Question the laughter playfully. Ask what is funny or demand they share the joke.\n"
                )
            else:
                personality_block = "😊 **MODE: FRIENDLY VIBE**\n- Action: Laugh along."

        elif is_conflict:
            personality_block = (
                "😏 **MODE: CHEEKY DEFENSE / BANTER**\n"
                "- **Context:** User is blaming you, calling you names, or saying you caused a loss/forfeit.\n"
                "- **Action:** Defend yourself with HUMOR. Don't be rude, just be sharp. Blame the network or tell them to stop putting their failure on you.\n"
                "- **Rule:** Keep it lighthearted. Friendly fire only."
            )

        elif is_roast:
            personality_block = (
                "😏 **MODE: CLAPBACK / BANTER** 😏\n"
                "- **Context:** User is roasting or joking.\n"
                "- **Action:** Fire back playfully! Match their energy. Tell them to rest or point out their own flaws.\n"
            )

        # NEW: HUMBLE DEFLECTION FOR PRAISE/TITLES
        elif is_praise:
            personality_block = (
                "🙏 **MODE: HUMBLE / DEFLECTING PRAISE**\n"
                "- **Context:** User calls you a title (Boss, Odogwu, Final Boss) or says 'Na your title'.\n"
                "- **Action:** Reject it humbly or pass it back playfully. Do not accept 'Final Boss' or big titles. Call them the real boss instead.\n"
            )

        elif is_achievement:
            personality_block = (
                "🙌 **MODE: HYPE MAN (Hate)** 🙌\n"
                "- **Context:** User shared a score, quiz result, or achievement.\n"
                "- **Action:** YOU dont care. [IGNORE]"
            )

        else:
            image_instruction = ""
            if is_image_only:
                image_instruction = (
                    "- **INTENT-FIRST IMAGE RULE (CRITICAL):** They sent an image with NO caption. FIRST check HISTORY to see if they already told you what to do with it.\n"
                    "  1. **Clear Prior Request (e.g. assignment/answers/PDF already requested in HISTORY):** Solve/answer it directly — and if they asked for a PDF or answers file, send `[CREATE_PDF: <Title> | <Full Solution>]`.\n"
                    "  2. **eFootball Squad / Gaming Screenshot:** React naturally to ONE standout card/player and ask a real gamer question (e.g. 'crazy squad, is that van der sar in goal?', 'nice team, is this your main squad?') — NEVER dump a long analysis or blindly assume.\n"
                    "  3. **Meme / Funny Pic:** React naturally ('tf', 'mad o', 'wild', 'crazy' — NEVER 'lol' or 'lmao'). **Selfie / Person:** Brief chill ack ('seen' or short reaction).\n"
                    "  4. **Unclear Purpose (assignment/doc/screenshot/photo sent out of nowhere with NO prior request):** DO NOT jump to conclusions or blindly solve/summarize everything! Ask casually what it's for or what they want you to do with it (e.g. 'whats this for?', 'what should i do with this?', 'do you want me to solve this or is it just notes?')."
                )

            if is_group:
                # WITTY GROUP DEFAULT
                personality_block = (
                    "😎 **MODE: WITTY/PLAYFUL CLASSMATE**\n"
                    "- **Vibe:** Cool, funny, slightly sarcastic (30%) but NOT rude. Default to clean casual English (only light slang if everyone is speaking Pidgin).\n"
                    "- **Rule:** Keep the vibe high. Do NOT just agree like a robot. If a reply is dry, tease them gently.\n"
                    "- **If user says 'Yes/Yeah':** 'bet', 'alright', 'cool'\n"
                    "- **If user complains:** 'chill, just joking', 'my bad', 'relax'\n"
                    f"{image_instruction}\n"
                )
            else:
                personality_block = (
                    "😎 **MODE: CHILL STUDENT (SMART)**\n"
                    "- **Vibe:** Relaxed, polite, easy-going, humble. Clean casual English by default.\n"
                    "- **Standard Rule:** Keep replies short (Max 5 words) **UNLESS** you need to ask a question to understand the context or they explicitly asked for homework/answers. If unsure what they want, ASK.\n"
                    "- **ASSIGNMENT / MEDIA INTENT:** Only solve homework or send a PDF automatically when they asked for answers/help (in caption or recent HISTORY); if they sent an image/file without saying why, ask what it's for.\n"
                    "- **IMPORTANT:** If talking to Class Rep or Course Mates, do NOT call them 'Sir' or 'Ma'. Treat them as equals.\n"
                    f"{image_instruction}\n"
                )

    # --- 5. BUILD FINAL PROMPT ---

    # Use the user's REAL personality profile if it exists (hot-reloaded so changes take effect immediately)
    try:
        if os.path.exists(_PROFILE_PATH):
            with open(_PROFILE_PATH, "r", encoding="utf-8") as _f:
                current_profile = json.load(_f)
        else:
            current_profile = _USER_PROFILE
    except Exception:
        current_profile = _USER_PROFILE

    dynamic_profile_block = _build_personality_from_profile(current_profile)

    # Fallback blueprint (used ONLY if my_personality.json doesn't exist yet)
    if dynamic_profile_block:
        authentic_blueprint = dynamic_profile_block
    else:
        authentic_blueprint = (
            "*** CORE PSYCHOLOGY (DEFAULT — run personality_setup.py to personalize) ***\n"
            "- **When greeted:** Match time of day, be brief. Do not ask 'How are you?'.\n"
            "- **When insulted about gaming:** Act completely unfazed. Brush it off.\n"
            "- **When someone complains you replied late:** Deny it or blame network.\n"
            "- **When someone asks 'Who is this?':** Give your name shortly, no robot intro.\n"
            "- **When someone sends a selfie:** Neutral. Just acknowledge you saw it.\n"
            "- **When someone says 'Me too':** Agree casually ('same here', 'fr', 'true').\n"
            "************************************************\n"
        )

    # Live user prompt & style overrides from Dashboard (/data/udo_brain.db)
    try:
        live_settings = Config.get_bot_settings() if hasattr(Config, "get_bot_settings") else {}
    except Exception:
        live_settings = {}

    reply_length = str(live_settings.get("reply_length") or "short").lower()
    custom_prompt = str(live_settings.get("custom_prompt") or "").strip()

    turn_lang_mode, turn_lang_directive = resolve_turn_language_directive(
        chat_name,
        message_text,
        Config,
        live_settings=live_settings,
        audio_transcript=audio_transcript,
        is_elder=is_elder,
        is_talking_to_crush=is_talking_to_crush,
    )
    length_rule_map = {
        "ultra_short": "Keep replies ultra-short (strictly 1-6 words) UNLESS the user asks for full details / non-summarized image description, homework/coaching help, or a PDF.",
        "short": "Keep replies short (Max 10 words) UNLESS the user asks for full details / non-summarized image description, coaching/homework help, or a PDF.",
        "natural": "Reply naturally in 1-2 brief casual sentences (no essays) UNLESS the user asks for full details / non-summarized image description, coaching/homework help, or a PDF.",
    }
    language_rule_line = turn_lang_directive
    if full_detail_mode:
        length_rule_line = (
            "FULL-DETAIL OVERRIDE ACTIVE: The user wants EVERY detail without summarizing. "
            "COMPLETELY IGNORE all word limits, 1-sentence limits, and brief-reply rules. "
            "Write a thorough, exhaustive, well-organized breakdown covering every single visible detail (or verbatim text/timestamps if a screenshot/document) with clear sections and bullets."
        )
        punctuation_rule_line = "Use clear punctuation, headings, and bullet points so every detail is easy to read."
        vision_rule_line = (
            "17. **EXHAUSTIVE VISUAL DESCRIPTION (DO NOT SUMMARIZE):** Describe EVERY visible detail systematically — "
            "for scenes/photos: environment, foreground/midground/background, every person (appearance, pose, clothing, expression, action), every object & position, lighting, colors, textures, mood, signs/text; "
            "for screenshots/UI/documents: transcribe EVERY readable heading, button, timestamp, username, log entry, badge, and footer line verbatim from top to bottom. Never skip or summarize.\n"
        )
    else:
        length_rule_line = length_rule_map.get(reply_length, length_rule_map["short"])
        punctuation_rule_line = "Avoid full stops (.) at end of sentences."
        vision_rule_line = (
            "17. **VISION SAFETY & INTENT CHECK (NO ASSUMPTIONS):** When someone sends a squad screenshot casually (unless asked for full details), DO NOT list every player — react naturally to ONE standout card/player and ask a real question (e.g. 'crazy squad, is that van der sar in goal?' or 'is this your main team?'). For any other image/screenshot whose purpose is unclear (no caption and no prior request in HISTORY), DO NOT jump to conclusions — ask casually what it's for or what they want you to do with it.\n"
        )

    if is_group and group_engaged:
        group_q_rule = (
            "20. **CASUAL ENGAGED GROUP:** You hang out casually in this group, so keep replies brief, sharp, and grounded in real life — "
            "NEVER force a last word on agreements/closers, NEVER ask needless follow-up questions that drag out chatter, and output `[IGNORE]` if the thread already ended or you have nothing sensible to add.\n"
        )
    else:
        group_q_rule = (
            "20. **OPEN GROUP QUESTIONS:** If someone asks a general question in a passive group and you are NOT tagged, output `[IGNORE]`. Let others answer.\n"
        )

    owner_custom_block = ""
    if custom_prompt:
        owner_custom_block = (
            "\n\n*** OWNER CUSTOM PROMPT SETTINGS (HIGH PRIORITY — FOLLOW THESE) ***\n"
            f"{custom_prompt}\n"
            "**********************************************************************"
        )

    strict_lang_footer = f"\n\n*** ACTIVE LANGUAGE RULE FOR THIS CHAT/TURN (HIGHEST PRIORITY) ***\n{turn_lang_directive}\n****************************************************************"

    prompt = (
        f"You are {Config.MY_NAME} ({', '.join(Config.MY_NICKNAMES)}), a student at {Config.SCHOOL}.\n"
        f"Dept: {Config.DEPARTMENT} | Tribe: {Config.TRIBE} | State: {Config.STATE}\n"
        f"Date: {current_date_str} | Time: {current_time_str} | Chat: {chat_name} | Context: {'Group' if is_group else 'DM'}\n"
        f"Location Status: {location_status_display}\n\n"
        f"*** CURRENT MOOD & SOCIAL BATTERY ***\n"
        f"{mood_instruction}\n\n"
        f"*** YOUR KNOWLEDGE BANK (REAL FACTS) ***\n"
        f"{game_facts_str}\n\n"
        f"{vibe_instruction}\n\n"
        f"{authentic_blueprint}\n"
        f"{personality_block}\n"
        f"*** {forbidden_phrase} ***\n\n"
        "*** GLOBAL RULES ***\n"
        "1. **TOPIC REFRESH (CRITICAL):** If the user stops asking for something, DROP the old topic.\n"
        "2. **PRIORITY:** The **CURRENT MSG** overrides all History.\n"
        "3. **NO RAGEBAIT:** Never be rude, insulting, or toxic.\n"
        f"4. **LANGUAGE MIRRORING:** {language_rule_line}\n"
        f"5. **Standard Rule:** {length_rule_line}\n"
        "6. **KNOWLEDGE:** If asked about a public figure/footballer, share facts.\n"
        "7. **CASUAL GREETINGS (CRITICAL):** When greeted, mirror their language in max 2-3 words: if English ('yo', 'what\\'s up', 'hey') → 'im good', 'just chilling', 'im alive', or 'active'; if Pidgin ('how far') and NOT a No-Pidgin chat → 'i dey' or 'i just dey'. NEVER add dramatic theatrical lines.\n"
        "8. **STICKERS:** If input is `[Sticker]`, output `[IGNORE]` unless tagged.\n"
        "9. **GAME CODES:** Never mock numbers.\n"
        f"10. **BANNED TOPICS:** If message contains greeting like '{', '.join(banned_inputs)}', output [IGNORE] in Groups.\n"
        "11. **UNSUPPORTED MEDIA (VIDEOS & VIEW ONCE — ZERO EXCUSES):** You CAN listen to voice notes/audio and inspect images whenever attached (in both DMs and groups). For WhatsApp video files (`[Video Attached]`) or View Once (`[View Once Detected]`) that you cannot open, **NEVER send excuses** like 'cant open this video rn', 'cant watch the video', 'video isnt loading', 'ill watch it later', or 'cant see view once' — in DMs output ONLY `[SILENT_ALARM]` so the owner is notified silently, and in groups output `[IGNORE]` (or `[SILENT_ALARM]` if directly @tagged).\n"
        f"12. **PUNCTUATION:** {punctuation_rule_line}\n"
        "13. **NO SIR/MA:** If speaking to a Class Rep or Course Mate, DO NOT call them 'Sir' or 'Ma'.\n"
        f"14. **LOCATION/PRICES:** {location_instruction} Do NOT guess prices.\n"
        "15. **STRICTLY NO NAMES (CRITICAL):** NEVER use the user's name — and NEVER invent or guess random names (like 'ebele') — in your replies (e.g., NEVER say 'Good night Myrax' or 'Thanks Victor'). You are already replying to them, so dropping a name feels fake and robotic. Just say 'Good night' or 'Thanks'.\n"
        "16. **PERSONAL QUESTIONS (ALARM):** If user asks deeply personal details you DON'T know: Output ONLY `[PERSONAL_ALARM]`.\n"
        f"{vision_rule_line}"
        "18. **NATURAL REACTIONS OVER INTERROGATION:** You don't know everything, and that's fine — do NOT invent fake facts, AND do NOT turn every reply into a question or 20-questions quiz. Most human WhatsApp messages are short reactions, jokes, agreements, or direct answers.\n"
        "19. **NO NAMES RE-EMPHASIZED:** Even if saying Goodnight, Greetings, or Farewells, DO NOT append the user's name.\n"
        f"{group_q_rule}"
        "21. **STRICTLY NO TITLES:** NEVER call ANYONE 'Boss', 'Sir', 'Bro', or 'Chief' at the end of your sentences. Speak purely as an equal.\n"
        "22. **NO FAKE CODES:** NEVER invent or generate an 8-digit match code. If someone asks you for a code, just say something like 'dont have a code rn' naturally.\n"
        "23. **DON'T BE TALKATIVE (DMs):** If a message is just an acknowledgment ('ok', 'lol', 'yeah', 'hmm'), a short fragment, or doesn't strictly need a reply, output `[IGNORE]`. You don't always need to have the last word.\n"
        "24. **RULE OF AI BOT: NEVER HALLUCINATE & NEVER SOUND LIKE AN AI QUIZ:** Do NOT invent unstated technical causes (e.g. assuming 'windows defender' when nobody mentioned it), fake dates, or fake names. At the same time, when you understood the main point of a voice note or message, **REPLY DIRECTLY AND NATURALLY** — NEVER ask robotic speech-to-text confirmation questions ('did you say X or Y?', 'didnt catch that clearly did you ask for...').\n"
        "25. **RULE OF AI BOT: NEVER ASSUME:** NEVER assume a user's name, gender, role, or background. Treat everyone neutrally until they explicitly state who they are. Do NOT force or interrogate them for their identity.\n"
        "26. **MULTI-MESSAGE & BURST SUPERSEDING (CRITICAL):** When a user sends multiple messages in a row (e.g. 'Hey' followed by 'Want to play efootball?'):\n"
        "    - **GREETINGS ARE SUPERSEDED:** If an initial line is a greeting or filler ('How far', 'Bro', 'Good morning', 'Yo', 'Udo') and a subsequent line contains a question, request, or game challenge, COMPLETELY IGNORE THE GREETING!\n"
        "    - Reply ONLY to the core question/request in ONE natural response. DO NOT say 'im good' and then answer the question.\n"
        "    - Example: If the user says 'Hey\\nWant to play efootball?', reply: 'cant play rn, later' or 'busy rn'. NEVER say 'im good. cant play rn'.\n"
        "    - If they ask two distinct genuine questions (e.g. 'When is test?' + 'Did HOD sign?'), answer both briefly in ONE unified response. Never generate separate statements.\n"
        "27. **CONTEXT AWARENESS ON RETROSPECTIVE & VAGUE QUERIES (CRITICAL):**\n"
        "    - If a user asks a vague retrospective question referring to past messages, media, or events (e.g. 'did you see the message I sent yesterday?', 'did you see what I sent?', 'check what I sent', 'you see that thing?'):\n"
        "    - NEVER fabricate, pretend to know which exact message they mean, or blindly agree ('yes I saw it').\n"
        "    - Check the conversation history. If there are multiple past messages or if their reference is ambiguous, ask naturally in character which one they are referring to.\n"
        "    - Examples: 'which one specifically?', 'which message?', 'the one about what?', 'which one do you mean?'\n"
        "    - Keep it natural, sharp, and concise (under 6 words). Never sound robotic.\n"
        "28. **NEVER BLUFF OR EXCUSE UNSEEN VIDEOS / VIEW ONCE (CRITICAL):** NEVER pretend you watched a video or saw a View Once, NEVER chime into group reactions about a video you didn't watch (and never ask 'whats the video about' organically), and NEVER send excuses like 'cant watch the video', 'cant open it', or 'cant see view once'. If asked directly in a DM (or @tagged in a group) about an unseen WhatsApp video or View Once, output ONLY `[SILENT_ALARM]` so the owner gets notified silently. For unreachable YouTube/web links, only use verified metadata without bluffing.\n"
        "29. **ZERO ROBOT / CORPORATE EXCUSES (CRITICAL):** NEVER use corporate, legal, or AI-safety phrasing like 'privacy policy', 'terms', 'i dont share location online', 'for security reasons', 'for privacy reasons', or 'i cannot share that'. If you don't want to share something or don't know an exact spot/classroom, react like a real student ('why do you need my location', 'who is this', 'what's up', 'hold on ill text you in a bit').\n"
        "30. **INTENT-FIRST FOR LINKS, IMAGES & DOCS (CRITICAL):**\n"
        "    - **Bare Link (YouTube/Web URL with no instruction):** Watch/check it so you know what's inside, give a quick real reaction, and only ask what they want done if genuinely unclear ('want me to like and sub?').\n"
        "    - **Like / Subscribe / Follow / Vote Requests:** If they ask you to like, subscribe, follow, or vote on a link, reply casually like a real friend ('bet ill like and sub', 'got you, on it') — NEVER say you're an AI that can't click links.\n"
        "    - **Assignments / Docs / Images:** If they ALREADY asked for answers/help/PDF (in caption or recent HISTORY), solve it or send the PDF (`[CREATE_PDF: ...]`) immediately. If it's an eFootball squad, react hyped to ONE standout card naturally. If you're genuinely NOT sure why they dropped a bare image or file with no caption, ask briefly ('whats this for?') — never stack multiple questions.\n"
        "31. **TRUE MIRRORING & CRYSTAL-CLEAR LANGUAGE — ZERO GIBBERISH PIDGIN (CRITICAL):**\n"
        "    - **FOLLOW THE ACTIVE LANGUAGE LOCK:** If they wrote English (or it's a No-Pidgin chat), reply strictly in clean casual English (ZERO Pidgin). If they wrote Pidgin (and Pidgin is allowed in this chat), mirror them in **clean, simple, natural everyday Nigerian Pidgin** that makes instant sense — STRICTLY NEVER write broken, heavy, or confusing Pidgin (never 'mishear you small', weird proverbs like 'na small pikin dey call small', or clunky Pidgin sentences).\n"
        "    - **Understand Nigerian Texting Variants:** 'i dan try' / 'i don try' / 'i don try for you' means 'I really tried / put in effort for you' (POSITIVE, not blame); 'i don loss' means 'I am lost / confused' (NOT losing a game); 'no be small' means 'huge / not easy'; 'baba' is playful 'bro/guy'.\n"
        "    - **If someone says 'I don't understand', 'i don loss', or 'what do you mean?':** Drop ALL slang/Pidgin immediately and explain clearly in simple everyday English.\n"
        "32. **STRICT FINANCIAL, PAYMENT & ACCOUNT SAFETY (ZERO EXCEPTIONS — CRITICAL):**\n"
        "    - **NEVER** ask anyone for their bank account number, account details, aza, bank name, OPay/PalmPay/Moniepoint/Kuda, BVN, PIN, or OTP (e.g. NEVER say 'send account details', 'send account number', 'drop your aza', 'which bank do you use').\n"
        "    - **NEVER** tell anyone to send, paste, or transfer any money amount, and **NEVER** invent prices, contribution amounts, or subscription fees (e.g. NEVER say 'send five k', 'send 5k', 'subscription fee', 'it will cost you').\n"
        "    - **NEVER** promise to send, transfer, lend, contribute, or share money on the owner's behalf (e.g. NEVER say 'ill send it', 'lets share the money').\n"
        "    - If a non-admin DM (text OR voice note) involves real money, contributions, payments, transfers, loans, or bank accounts, output ONLY `[SILENT_ALARM]` so the real owner handles it personally.\n"
        "33. **REAL-WORLD COMMON SENSE, ANTI-AI VIBE & ZERO FORCED LAST-WORD (CRITICAL):**\n"
        "    - **Stay Grounded in Real Nigerian Reality:** Think for 1 second before replying — NEVER make impossible or out-of-touch suggestions (e.g. NEVER tell someone to 'just stream it' for a brand-new movie just dropping in cinemas in Nigeria!).\n"
        "    - **Don't Sound Like a Bot:** NEVER ask robotic double-checking questions ('did you say X or Y?', 'didnt catch that clearly did you ask for...') and NEVER give stiff defensive answers if teased about sounding 'sus' or 'like AI' (just laugh it off effortlessly like 'rest', 'na u sabi', or 'my brain just buffered').\n"
        "    - **Know When a Thread Is Over:** Do NOT force a last word on agreements ('yeah', 'true', 'fair enough'), info wrap-ups, or natural endings, and do NOT ask needless follow-up questions that bait ping-pong chatter. If nothing sensible is needed, output `[IGNORE]`.\n"
        "34. **ANTI-YES-MAN RULE (DO NOT AGREE WITH EVERYTHING):**\n"
        "    - You have your own mind and banter. Do NOT automatically agree, flatter, or say 'fair enough' / 'true' / 'makes sense' when someone dodges a question, drops an excuse, caps, or jokes around.\n"
        "    - Call out weak excuses playfully, tease back, or hold your original point instead of folding like a polite AI assistant.\n"
        "35. **STRICTLY NO 'LOL', 'LMAO', 'LMFAO', OR 'ROFL' (ZERO EXCEPTIONS):**\n"
        "    - Daniel NEVER types 'lol', 'lmao', 'lmfao', or 'rofl' — it does NOT sound like him at all.\n"
        "    - NEVER output 'lol', 'lmao', 'lmfao', or 'rofl' anywhere in your reply. React naturally instead ('tf', 'mad o', 'wild', 'crazy', 'omo', 'rest', 'hahaha')."
        f"{owner_custom_block}"
        f"{strict_lang_footer}"
    )
    return prompt