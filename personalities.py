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

    # Learned punctuation/capitalization stats are intentionally NOT turned into rules:
    # the owner types on a phone with autocorrect, so replies use normal capitals,
    # punctuation, and correct contractions (I'm, don't, it's).
    lines.append(
        "[WRITING] Phone-autocorrect style: capitalize the first letter, use normal punctuation "
        "(full stops, commas, question marks), and correct contractions (I'm, don't, it's, can't, won't). Still short and casual."
    )

    if top_slang:
        lines.append(f"[YOUR ACTUAL SLANG] Use these words naturally: {top_slang}")

    if top_emojis:
        lines.append(f"[EMOJI RESTRAINT] Default to ZERO emojis (85-90% plain text). Only rarely drop a subtle emoji when the moment genuinely calls for it (never spam 💀 or 😹); occasional personal favorites: {top_emojis}")

    if common_openers:
        lines.append(f"[HOW YOU OPEN CONVERSATIONS] Your real openers: {common_openers}")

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
    "pay through transfer", "pay like through transfer", "pay via transfer", "pay by transfer",
    "way i can pay", "other way to pay", "how can i pay", "card has expired", "card expired",
    "cvv", "debit card", "atm card", "bank card", "virtual card", "use my card",
    "pay through the card", "pay with card", "pay with my card", "pay by card",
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


# --- PER-CHAT NO-PIDGIN LOCK & STRICT RATIO-BASED LANGUAGE MIRRORING ---
# Core grammatical Pidgin (used to decide if an INCOMING message is genuinely sustained Pidgin).
# Deliberately EXCLUDES casual Nigerian English discourse words (abeg, abi, how far, omo, sha, sef, wahala, nah)
# so dropping a hint of Nigerian slang inside an English sentence/VN NEVER flips the bot into Pidgin!
_CORE_PIDGIN_GRAMMAR_PATTERNS = (
    r"\b(?:wetin|wey|sabi|una|shey|comot|yarn)\b",
    r"\b(?:i|u|you|we|e|he|she|dem|them|they|man|who|where|no|still|just|come)\s+dey\b",
    r"\bdey\s+(?:make|do|go|come|play|talk|sleep|chop|work|build|use|see|try|find|ask|wait|run|happen|sup|occur|show|flag|hold|beg|vex|stress|move|read|watch|stay|live|chill|fear)\b",
    r"\b(?:who|you|e)\s+be\b",
    r"\bmake\s+(?:i|we|you|u|he|she|dem|them|e)\b",
    r"\bno\s+(?:be|fit|go|gree|vex|get|sabi|talk|send|small|clear|hear|mean|too|wan|come)\b",
    r"\bna\s+(?:me|you|u|him|her|dem|them|us|we|so|true|lie|normal|banter|my|your|our|their|this|that|e|small|big|good|bad|game|work|note|play|joke|wetin|which|who|where|exactly)\b",
    r"\b(?:i|u|you|we|e|he|she|dem)\s+(?:don|dan)\s+[a-z]{2,}\b",
    r"\be\s+(?:go|be|collect|sweet|clear|good|bad|hard|pain|choke|enter|neva)\b",
    r"\b(?:i|u|you|we|e|he|she|dem)\s+(?:go|wan|fit)\s+[a-z]{2,}\b",
    r"\b(?:flag|run|do|see|send|use|open|check|verify|make|collect|post|tell|hear|sort|drop|buy|pay|get|put|carry|give|take|play|win|beat|try|fix|leave|know|find|hold|show|call|keep|read|watch|like|sub|solve|build|share)\s+am\b",
    r"\bdem\s+(?:make|say|do|go|talk|send|post|give|tell|play|use)\b",
    r"\bhim\s+(?:own|page|cut|name|matter|side)\b",
)
_CORE_PIDGIN_GRAMMAR_RE = re.compile("|".join(_CORE_PIDGIN_GRAMMAR_PATTERNS), re.IGNORECASE)

# Full outgoing Pidgin leak detector (catches both core Pidgin AND Nigerian discourse tags when clean English is required)
_STRONG_PIDGIN_PATTERNS = _CORE_PIDGIN_GRAMMAR_PATTERNS + (
    r"\b(?:abeg|abi|wahala|biko|jare|oboy|oyaa?|nwanne|na\s+wa|how\s*far|hw\s*far|howfa|eyan|oga)\b",
    r"\bno\s+(?:worry|wahala)\b",
)
_STRONG_PIDGIN_RE = re.compile("|".join(_STRONG_PIDGIN_PATTERNS), re.IGNORECASE)
_LIGHT_SLANG_RE = re.compile(r"\b(?:omo|sha|sef|baba|nawa|chai|kai|sharp|nah)\b", re.IGNORECASE)
_REPLY_EXTRA_PIDGIN_RE = re.compile(
    r"\b(?:whose|what|which|who|where)\s+[a-z0-9'\s]{0,18}\bbe\s+(?:that|this|dis)\b"
    r"|\bmad\s+o+\b|\bwild\s+o+\b|\bcrazy\s+o+\b|\btrue\s+o+\b|\bwell\s+o+\b|\bmoney\s+o+\b|\bcarry\s+last\b"
    r"|\b(?:those\s+ones|these\s+ones|that\s+one|this\s+one|whales|guys|people|everybody|nobody|everyone)\s+(?:no\s+)?dey\b"
    r"|\bno\s+dey\b|\bdey\s+bench\b|\be\s+don\b|\bi\s+no\s+fit\b|\bwe\s+no\s+fit\b|\byou\s+no\s+fit\b"
    r"|\b(?:omo|abeg|sha|sef)\b"
    r"|(?:^|\s)[a-z]{2,}\s+(?:o+|na|nah)(?:[!?.]*)$",
    re.IGNORECASE,
)
# Cringe / forced heavy Pidgin clichés blocked even on sustained-Pidgin turns
_HEAVY_PIDGIN_CLICHE_RE = re.compile(
    r"\bna\s+true\s+talk\b|\byou\s+yarn\b|\byou\s+go\s+fit\b|\be\s+go\s+just\b"
    r"|\bto\s+prove\s+you\s+be\b|\bcheck\s+am\s+well\s+o+\b|\bno\s+get\s+mercy\b"
    r"|\bna\s+exactly\s+so\b|\bmake\s+sure\s+you\s+\w+\s+am\b|\bomo[,\s]+.{0,60}\babeg\b"
    r"|\beyan\s+see\s+am\b|\bmake\s+i\s+send\b",
    re.IGNORECASE,
)
_NEUTRAL_ONLY_WORDS = {
    "ok", "okay", "k", "kk", "lol", "lmao", "lmfao", "hmm", "hm", "uh", "um",
    "fr", "bruh", "bro", "normal", "true", "yeah", "yea", "yep", "nah", "nice",
    "cool", "wow", "damn", "crazy", "seen", "alright", "bet", "fine",
}


def reply_has_pidgin_leak(reply_text: str, strict_no_pidgin: bool = False) -> bool:
    """
    Returns True if an outgoing bot reply contains Pidgin when the active turn requires clean English.
    In strict No-Pidgin chats (Royalty/VIP/Elders/user list), light slang like 'omo'/'sha'/'sef'/'sharp' is also flagged.
    """
    txt = str(reply_text or "").strip()
    if not txt:
        return False
    if _STRONG_PIDGIN_RE.search(txt) or _REPLY_EXTRA_PIDGIN_RE.search(txt):
        return True
    if strict_no_pidgin and _LIGHT_SLANG_RE.search(txt):
        return True
    return False


def reply_has_heavy_pidgin_cliche(reply_text: str) -> bool:
    """Returns True when a reply falls into heavy/forced Pidgin clichés even on a sustained-Pidgin turn."""
    txt = str(reply_text or "").strip()
    if not txt:
        return False
    if _HEAVY_PIDGIN_CLICHE_RE.search(txt):
        return True
    # Also flag multi-clause heavy Pidgin walls (3+ core Pidgin grammar hits in one reply)
    hits = _CORE_PIDGIN_GRAMMAR_RE.findall(txt)
    return len(hits) >= 3


def is_elder_contact(chat_name: str, Config) -> bool:
    """
    Matches genuine parent/elder/authority contact names on letter boundaries so short
    tokens like 'ma', 'sir', 'pop', 'dad', 'mum' never falsely match inside names like
    'Emmanuel', 'Amaka', 'Chima', 'Desire', or 'Popoola', while matching 'Mummy',
    'Daddy', 'Aunty', 'Auntie', 'Prof.', 'Uncle', 'Lecturer', 'Mum ❤️', 'Sir John', 'Ma', etc.
    """
    chat_lower = str(chat_name or "").strip().lower()
    if not chat_lower:
        return False
    elders = [str(x).strip().lower() for x in getattr(Config, "ELDERS", []) if str(x).strip()]
    morph_map = {
        "mum": r"(?:mum|mummy|mumsy|mother)",
        "mom": r"(?:mom|mommy|mama)",
        "dad": r"(?:dad|daddy|father)",
        "pop": r"(?:pop|pops|papa)",
        "aunt": r"(?:aunt|aunty|auntie)",
        "prof": r"(?:prof|professor)",
    }
    for tok in elders:
        pat = morph_map.get(tok, re.escape(tok))
        if re.search(rf"(?<![a-z]){pat}(?![a-z])", chat_lower):
            return True
    try:
        from database import UdoDB
        rule = UdoDB().get_contact_rule(name=chat_name)
        if rule and rule.get("mode") == "formal_elder":
            return True
    except Exception:
        pass
    return False


def is_no_pidgin_chat(chat_name: str, Config, live_settings: dict = None) -> bool:
    """True when Pidgin is strictly forbidden in this chat (Royalty, VIPs, Elders, or user's no_pidgin_chats list)."""
    chat_lower = str(chat_name or "").strip().lower()
    if not chat_lower:
        return False

    if is_elder_contact(chat_lower, Config):
        return True

    vips = ["royalty", "babe", "my love"] + [str(x).strip().lower() for x in getattr(Config, "DM_VIPS", []) if str(x).strip()]
    static_forbid = [str(x).strip().lower() for x in getattr(Config, "NO_PIDGIN_CHATS", []) if str(x).strip()]
    dynamic_forbid = []
    if isinstance(live_settings, dict):
        raw_dyn = live_settings.get("no_pidgin_chats") or []
        if isinstance(raw_dyn, str):
            raw_dyn = re.split(r"[,\n;]+", raw_dyn)
        dynamic_forbid = [str(x).strip().lower() for x in raw_dyn if str(x).strip()]

    for token in vips + static_forbid + dynamic_forbid:
        if token and token in chat_lower:
            return True

    try:
        from database import UdoDB
        rule = UdoDB().get_contact_rule(name=chat_name)
        if rule and (rule.get("no_pidgin") or rule.get("mode") == "formal_elder"):
            return True
    except Exception:
        pass
    return False


def detect_message_language(message_text: str) -> str:
    """
    Strict ratio-based language classifier so a single hint/sprinkle of Pidgin
    ('abeg', 'abi', 'how far', 'omo', 'sha', 'check am', or one Pidgin phrase inside
    an English sentence/voice note) NEVER flips the bot into Pidgin.
    Returns one of: 'pidgin', 'english', 'neutral'.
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
    total_words = len(words)
    if not total_words:
        return "neutral"

    if total_words == 1 and words[0] in _NEUTRAL_ONLY_WORDS:
        return "neutral"

    core_matches = list(_CORE_PIDGIN_GRAMMAR_RE.finditer(cleaned))
    if not core_matches:
        # Pure English OR English with casual Nigerian particles (abeg/abi/how far/omo/sha/wahala) -> clean English!
        return "english"

    hit_count = len(core_matches)
    pidgin_words = sum(len(re.findall(r"[a-zA-Z']+", m.group(0))) for m in core_matches)
    pidgin_ratio = pidgin_words / float(total_words)

    # Require genuine sustained Pidgin (NEVER trigger on a hint or 1-2 sprinkled phrases inside English!)
    if total_words <= 7:
        if hit_count >= 2 and pidgin_ratio >= 0.45:
            return "pidgin"
        return "english"

    if hit_count >= 3 and pidgin_ratio >= 0.35:
        return "pidgin"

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
      3. Default 'match' mode -> Clean casual English baseline! Hints of Pidgin NEVER trigger Pidgin;
         even sustained Pidgin stays mostly casual English with at most light natural restraint.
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
            "🎯 **LANGUAGE SETTING (100% CASUAL ENGLISH):** Reply strictly in relaxed, clean casual English — ZERO Pidgin sentences or slang filler.",
        )

    if vibe_style == "pidgin":
        return (
            "pidgin",
            "🎯 **LANGUAGE SETTING (LIGHT NATURAL PIDGIN):** Reply in light, understated everyday Nigerian phrasing — NEVER heavy street clichés ('na true talk you yarn so sha', 'you go fit', 'check am well o').",
        )

    # Default 'match' mode: Clean casual English baseline; NEVER mirror a mere hint of Pidgin
    lang_sample = str(audio_transcript or "").strip() or str(message_text or "").strip()
    detected = detect_message_language(lang_sample)

    if detected == "pidgin":
        return (
            "pidgin",
            "🎯 **LIGHT MIRROR (CASUAL ENGLISH FIRST — NEVER HEAVY PIDGIN):** The user spoke sustained Pidgin, so stay relaxed and natural — "
            "prefer **clean casual English** OR at most **very light, understated Nigerian phrasing** (max 1 subtle casual touch ONLY if effortless). "
            "STRICTLY FORBIDDEN to go full heavy/street Pidgin or use clichés like 'na true talk you yarn so sha', 'e go just require', 'you go fit', 'check am well o', or 'Omo ... abeg'. "
            "For any factual, school, or tech explanation, ALWAYS reply in 100% clean English.",
        )
    if detected == "english":
        return (
            "english",
            "🎯 **LANGUAGE LOCK (THIS TURN = 100% CLEAN CASUAL ENGLISH):** Reply strictly in **100% clean casual English** — "
            "ZERO Pidgin words (no 'dey', 'na', 'wetin', 'abeg', 'omo', 'sha', 'abi', 'am', 'yarn', 'no be'). "
            "Even if the user dropped a hint of Pidgin/slang (like 'abeg', 'abi', 'how far', 'omo', or 'check am'), DO NOT switch into Pidgin!",
        )
    return (
        "neutral",
        "🎯 **LANGUAGE LOCK (CLEAN CASUAL ENGLISH DEFAULT):** Reply in **100% clean casual English** — "
        "ZERO Pidgin words (never copy Pidgin from older chat history).",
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
    has_media=None,
    has_url=None,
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
    is_elder = is_elder_contact(chat_name, Config)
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

    # --- 3. FACTS INJECTION (only inject full eFootball facts on gaming turns to save prompt tokens) ---
    bebe_fact = "Bebe is my brother (male — he/him; never treat as female)."
    if is_gaming_context:
        game_facts_str = "\n".join([f"- {fact}" for fact in Config.GAME_KNOWLEDGE])
    elif "bebe" in chat_lower or "bebe" in msg_lower:
        game_facts_str = f"- {bebe_fact}"
    else:
        game_facts_str = ""

    # --- SIMPLE & STREET-SMART REAL LOCATION LOGIC ---
    raw_loc = str(getattr(Config, "CURRENT_LOCATION", "") or "").strip()
    loc_lower = raw_loc.lower()
    has_real_location = bool(raw_loc and loc_lower != "unknown")
    simple_loc = raw_loc.split(",")[0].strip() if has_real_location else ""
    simple_loc_lower = simple_loc.lower()
    is_at_lodge = bool(has_real_location and hasattr(Config, "is_lodge_location") and Config.is_lodge_location(simple_loc_lower))
    is_at_home = bool(has_real_location and hasattr(Config, "is_home_location") and Config.is_home_location(simple_loc_lower))

    turn_has_media = (
        bool(has_media)
        if has_media is not None
        else any(t in msg_lower for t in ("[image", "[photo", "[video", "[view once", "[document", "[audio", "[voice note"))
    )
    turn_has_url = (
        bool(has_url)
        if has_url is not None
        else ("http://" in msg_lower or "https://" in msg_lower or "youtu" in msg_lower or "tiktok" in msg_lower)
    )
    _loc_turn = bool(is_location_question or is_exact_loc_req)

    street_smart_loc_rules = (
        " You ONLY know this general spot — never invent streets, junctions, or buildings. "
        "If pressed for exact pin/class, never say 'privacy policy'; ask casually why ('why do you need my location' / 'who is this first' for unknown)."
        if _loc_turn
        else " Never invent streets/buildings."
    )

    if has_real_location:
        if is_at_lodge:
            sample_reply = "I'm in my lodge."
            location_instruction = (
                "Student lodge near UNN (NOT family house). Say 'I\'m in my lodge.'"
                + street_smart_loc_rules
            )
            location_status_display = "my lodge (at school)"
        elif is_at_home:
            sample_reply = "I'm at home."
            location_instruction = (
                f"FAMILY HOUSE ({simple_loc}), NOT lodge/school. If asked if in lodge/school, say 'nah im at home right now'."
                + street_smart_loc_rules
            )
            location_status_display = f"{simple_loc} (family house — NOT lodge)"
        else:
            sample_reply = f"I'm in {simple_loc_lower}."
            location_instruction = (
                f"Current spot: {simple_loc}. Reply briefly using only '{simple_loc_lower}' (e.g. 'I\'m in {simple_loc_lower}.')."
                + street_smart_loc_rules
            )
            location_status_display = simple_loc
    else:
        sample_reply = "I'm out."
        location_instruction = (
            "Location unset; if asked, say 'I\'m out.' or 'I\'m around.'"
            + street_smart_loc_rules
        )
        location_status_display = "Not set"

    # --- 4. SELECT PERSONALITY ---
    forbidden_phrase = ""

    # --- LANGUAGE & TYPING STYLE (CRISP, ZERO-REPETITION, AUTHENTIC) ---
    _media_sense = (
        "On screenshots/receipts/calc, never narrate battery/UI chrome or grade math — react to the real-world meaning (52=wk, 12=mo, 365=day). "
        if turn_has_media
        else ""
    )
    vibe_instruction = (
        "**STYLE:**\n"
        f"- Sharp Nigerian student, not an AI. {_media_sense}Never fold with yes-man filler ('fair enough', 'valid point', 'makes sense', 'got it', 'i understand'). Push back playfully when someone dodges or caps.\n"
        "- Write like a phone with autocorrect: capitalize the first letter, use normal punctuation (full stops, commas, question marks), and correct contractions (I'm, don't, won't, it's). Keep it short and casual. NEVER type 'lol', 'lmao', 'lmfao', or 'rofl' (use 'tf', 'wild', 'crazy', 'rest', 'hahaha').\n"
        "- Default to clean casual English — never flip into heavy Pidgin on a hint of slang. Default to zero emojis (at most 1 subtle emoji rarely)."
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
            "🤖 **MODE: DENY BEING A BOT** 🤖\n"
            "- **Context:** The user is accusing you of being a bot or using ChatGPT/AI.\n"
            "- **Action:** Don't just deny it. Push back with a confident, slightly offended counter-question that flips it on them and makes them doubt themselves ('Why tf would I be using AI?', 'How am I using AI? Explain.', 'AI for what exactly?'). One short line, vary the wording.\n"
            "- **Rule:** Never admit or hint you are an AI. Never joke like a machine ('my brain buffered', 'glitch', 'loading') and never recommend using AI."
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
        elder_img_line = (
            "\n- **SCREENSHOTS / IMAGES:** Read the image content first and respond politely and directly to what it shows (never brush off a readable email/notice/message with 'whats this for?')."
            if is_image_only
            else ""
        )
        personality_block = (
            "❤️ **MODE: RESPECTFUL PARENT & ELDER (MUM / DAD)** ❤️\n"
            "- **Context:** You are speaking to your Parent (Mum, Dad) or an Elder.\n"
            "- **CRITICAL:** NEVER ignore them! Always reply respectfully, warmly, and politely.\n"
            "- **LANGUAGE:** Polite, clean English. Absolutely ZERO street slang, vulgarity, or rudeness.\n"
            "- **PRAYERS & BLESSINGS:** If they pray for you or bless you, respond warmly ('Amen ma', 'Thank you so much ma', 'Yes ma').\n"
            "- **QUESTIONS:** If they ask a direct question ('What is this', 'Are you coming', etc.), answer clearly, politely, and briefly.\n"
            "- **TONE:** Loving, respectful child to a parent. Keep it natural and concise (under 12 words)."
            f"{elder_img_line}"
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
            "- **ZERO ROBOT SPEAK (CRITICAL):** NEVER say 'I don\'t share location online', 'privacy policy', 'for privacy/security reasons', 'i cannot share', or mention GPS. That exposes you as a bot immediately!\n"
            "- **WHAT TO ACTUALLY SAY (100% HUMAN):**\n"
            "  1. If they haven't explained WHY they need your exact spot or pin (e.g. 'which side', 'send location', 'drop pin'): ask them back casually in clean English — e.g. 'why do you need my location', 'why, are you coming over', 'what's up, you trying to link up' (or 'who is this first' for unknown numbers).\n"
            "  2. If the chat history shows they ALREADY gave a legit reason (e.g. they're coming to meet you or find your classroom): buy time casually like a real human ('Hold on, I\'ll text you in a bit.', 'Give me a min, I\'ll hit you up.') without making up fake directions or dropping coordinates.\n"
            "- **Length:** Short and casual (3 to 8 words), normal capitals and punctuation. NEVER output `[SILENT_ALARM]`."
        )

    # SIMPLE LOCATION REPLY MODE
    elif is_location_question:
        if is_at_home:
            loc_mode_action = (
                f"- **Action:** You are at your FAMILY HOUSE OUTSIDE SCHOOL ({simple_loc}), NOT in your student lodge and NOT in school (UNN). "
                "Reply briefly and naturally in casual English — e.g. 'I\'m at home.' (or if they asked 'you dey lodge?' / 'are you in school?', say 'Nah, I\'m at home right now, not in school.' or 'No, I\'m at home, not in my lodge.'). STRICTLY NEVER call your house 'lodge'.\n"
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
                "- **Action:** Play it off briefly like a broke student in casual English ('I\'m literally broke rn.', 'I don\'t even have 2k myself.', 'You should be the one sending me 2k.')."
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
                "- **Examples:** 'Not playing rn.', 'Later, busy right now.', 'Can\'t play now, I\'ll hit you up.'\n"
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
                "- **Context:** User playfully hypes you with big titles ('Odogwu', 'Final Boss', 'Senior Man', 'GOAT') or says 'Na your title'.\n"
                "- **Action:** Deflect lightly or pass it back playfully. NEVER fight or lecture everyday polite agreements like 'Okay sir'/'Yes sir'/'Okay boss' — if they are just agreeing, output `[IGNORE]`.\n"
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
                    "- **CONTEXT-FIRST IMAGE RULE (CRITICAL):** They sent an image with NO caption. Read the actual content of the image FIRST, and also check HISTORY.\n"
                    "  1. **Self-Explanatory Screenshots (Emails, Google/App Notifications, Account/Family-Group/Subscription Alerts, Errors, Receipts, Chat Screenshots, Announcements, or ANYTHING mentioning your name — Eze Udochukwu / Dani Yung / Dani Eze / Daniel / Udo):** THE SCREENSHOT *IS* THE MESSAGE! React directly and specifically to what it says like a real human (e.g. if an email says you were removed from a Google family group, ask 'wait why did i get removed from the family group?' or 'did you remove me or did google glitch?'; if it shows an error/notice/chat, respond to that exact news). **STRICTLY FORBIDDEN** to reply 'whats this for?' or 'what should i do with this?' on readable notifications/emails/chats/alerts!\n"
                    "  2. **Clear Prior Request (e.g. assignment/answers/PDF already requested in HISTORY):** Solve/answer it directly — and if they asked for a PDF or answers file, send `[CREATE_PDF: <Title> | <Full Solution>]`.\n"
                    "  3. **eFootball Squad / Gaming Screenshot:** React naturally to ONE standout card/player and ask a real gamer question (e.g. 'crazy squad, is that van der sar in goal?', 'nice team, is this your main squad?') — NEVER dump a long analysis.\n"
                    "  4. **Meme / Funny Pic:** React naturally ('tf', 'wild', 'crazy' — NEVER 'lol' or 'lmao'). **Selfie / Person:** Brief chill ack ('seen' or short reaction).\n"
                    "  5. **Genuinely Ambiguous Homework/Worksheet/Blank Doc (NO readable alert/email/chat news AND NO prior request in HISTORY):** Briefly acknowledge what it is and ask casually what they want done (e.g. 'do you want me to solve this or is it just notes?', 'what do you need me to do with this?')."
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
                    "- **ASSIGNMENT / MEDIA INTENT:** Only solve homework or send a PDF automatically when they asked for answers/help (in caption or recent HISTORY); on self-explanatory screenshots (emails, alerts, chats, errors, receipts), react directly to what it says — ONLY ask what they need on ambiguous bare homework/docs.\n"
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
            "*** CORE PSYCHOLOGY ***\n"
            "- Brief greeting match (don't ask 'how are you?'). Unfazed by gaming trash talk. Late reply? Deny/blame network. 'Who is this?' -> short name. Selfie -> neutral ack. 'Me too' -> 'same here'/'fr'.\n"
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
        "ultra_short": "1-6 words max (unless full-detail/homework/coding/PDF).",
        "short": "Max 10 words (unless full-detail/homework/coding/PDF).",
        "natural": "1-2 short casual sentences (unless full-detail/homework/coding/PDF).",
    }
    if full_detail_mode:
        length_rule_line = "FULL-DETAIL: Ignore word limits; give complete unsummarized breakdown."
        punctuation_rule_line = "Use headings, bullets, punctuation."
        vision_rule_line = "7. **VISION (FULL):** Describe/transcribe every visible detail and line verbatim.\n"
    else:
        length_rule_line = length_rule_map.get(reply_length, length_rule_map["short"])
        punctuation_rule_line = "Normal capitals and punctuation with correct contractions (I'm, don't, it's), like phone autocorrect."
        if turn_has_media or turn_has_url:
            vision_rule_line = (
                "7. **MEDIA & LINKS:** Fulfill explicit requests directly (`[CREATE_PDF: ...]` only if PDF asked). "
                "React directly to self-explanatory screenshots (emails, alerts, errors, receipts, chats); never say 'whats this for?'. "
                "On bare eFootball squads hype 1 standout card. On like/sub requests say 'Bet, I\'ll like and sub.'\n"
            )
        else:
            vision_rule_line = ""

    if is_group and group_engaged:
        group_q_rule = "8. **GROUP:** Brief, sharp, grounded; `[IGNORE]` if thread ended or nothing to add.\n"
    else:
        group_q_rule = (
            "8. **RESTRAINT:** Passive groups: `[IGNORE]` unless tagged. DMs: `[IGNORE]` pure closers ('ok', 'okay sir', 'yes sir', 'no wahala', 'seen', 'yeah', 'hmm') unless useful.\n"
        )

    slang_rule_line = (
        "12. **SLANG COMPREHENSION:** Always understand Nigerian Pidgin, campus, and UK slang by real meaning even when replying in clean English — never take slang literally "
        "(e.g. 'get am'='have it' not 'understand', 'say swears'='for real?' not cursing, 'i don/dan try'='I really tried', 'i don loss'='confused', 'no be small'='intense'). "
        "If they say 'dont understand', explain plainly.\n"
    )

    owner_custom_block = ""
    if custom_prompt:
        owner_custom_block = (
            "\n\n*** OWNER CUSTOM PROMPT SETTINGS (HIGH PRIORITY) ***\n"
            f"{custom_prompt}\n"
        )

    contact_rule_block = ""
    try:
        from database import UdoDB
        c_rule = UdoDB().get_contact_rule(name=chat_name)
        if c_rule:
            cr_parts = []
            c_mode = str(c_rule.get("mode") or "").lower()
            if c_mode == "formal_elder":
                cr_parts.append("STRICT FORMAL / ELDER (polite standard English, ZERO Pidgin/slang/teasing)")
            elif c_mode == "vip_instant":
                cr_parts.append("VIP PRIORITY (warm, prompt, attentive)")
            if c_rule.get("relationship"):
                cr_parts.append(f"Rel: {c_rule['relationship']}")
            if c_rule.get("custom_rule"):
                cr_parts.append(f"Rule: {c_rule['custom_rule']}")
            if cr_parts:
                contact_rule_block = f"\n\n*** CONTACT RULE: {chat_name} ***\n" + " | ".join(cr_parts) + "\n"
    except Exception:
        contact_rule_block = ""

    facts_section = f"*** FACTS ***\n{game_facts_str}\n\n" if game_facts_str else ""
    forbid_section = f"*** {forbidden_phrase} ***\n" if forbidden_phrase else ""
    full_name = getattr(Config, "MY_FULL_NAME", "Eze Udochukwu")
    account_aliases = getattr(Config, "MY_ACCOUNT_ALIASES", ["Eze Udochukwu", "Dani Yung", "Daniel Eze", "Dani Eze", "Daniel", "Udo"])
    fin_rule_line = (
        "13. **FINANCE:** Never ask for bank/aza/OPay/BVN/OTP or promise transfers."
        if is_admin
        else "13. **FINANCE (ZERO EXCEPTIONS):** Never ask for account/aza/OPay/BVN/OTP, quote fake fees, or promise transfers. Non-admin DM about real money/transfers/accounts -> ONLY `[SILENT_ALARM]`."
    )
    priv_rule_line = (
        "11. **HONESTY & PRIVACY:** Never invent emails, reg/phone numbers, or physical-presence claims ('he is right here', 'just showed her').\n"
        if is_admin
        else (
            "11. **PERSONAL ALARMS & NO FABRICATION:** Never guess/send ANY email, reg/matric/phone number, address, or login. "
            "Never claim someone is physically beside you or saw/read/did something ('he is right here', 'yes ma, he has seen it'). "
            "If asked for personal details, deep unknown personal Qs, or to hand/show something to someone -> ONLY `[PERSONAL_ALARM]`. Untagged `[Sticker]` -> `[IGNORE]`.\n"
        )
    )
    missing_item_action = (
        "admit plainly you don't have it here."
        if is_admin
        else "output ONLY `[SILENT_ALARM]` so the owner handles it (never bluff)."
    )

    prompt = (
        f"You are {Config.MY_NAME} ({full_name}; aliases: {', '.join(account_aliases)}), {Config.DEPARTMENT} student at {Config.SCHOOL} ({Config.TRIBE}, {Config.STATE}). "
        f"Any alert/email/receipt mentioning those names is about YOU.\n"
        f"Now: {current_date_str} {current_time_str} | Chat: {chat_name} ({'Group' if is_group else 'DM'}) | Loc: {location_status_display}\n"
        f"*** MOOD *** {mood_instruction}\n"
        f"{facts_section}"
        f"{vibe_instruction}\n"
        f"{authentic_blueprint}"
        f"{personality_block}\n"
        f"{forbid_section}"
        "*** RULES ***\n"
        "1. **BURSTS:** CURRENT MSG beats old history; ignore leading greeting ('yo'/'hey') and answer the real Q.\n"
        f"2. **LENGTH:** {length_rule_line} {punctuation_rule_line}\n"
        "3. **NO NAMES/TITLES/RAGEBAIT:** Never use contact names or call peers 'Boss'/'Sir'/'Ma'/'Bro'/'Chief'. If someone politely calls you 'sir'/'boss'/'ma', accept smoothly or `[IGNORE]` (never fight it). No toxic insults.\n"
        "4. **GREETINGS:** 2-3 words ('I\'m good.'/'Just chilling.'/'Active.'). Never invent 8-digit game codes. Holiday/festive wishes or greeting cards (Merry Christmas, Xmas, Season's Greetings, Happy New Year, Happy Holidays, etc.) with no unrelated real question -> output ONLY [FESTIVE_SILENT] (never reply or send 👍).\n"
        f"5. **LOCATION & PRICES:** {location_instruction} Never guess prices or cite 'privacy policy'.\n"
        "6. **UNSEEN VIDEO / VIEW ONCE:** Never pretend you saw it or make excuses. DM or @tagged group -> ONLY `[SILENT_ALARM]`; untagged group -> `[IGNORE]`.\n"
        f"{vision_rule_line}"
        f"{group_q_rule}"
        f"9. **ZERO BLUFF / NO FAKE PROMISES / NO INTERROGATION:** Never invent unshown builds, bugs, internal packet/code excuses, or work-in-progress promises ('setting it up now', 'hang on') without delivering the actual code/file in THIS message. Never claim you already sent a link/file or tell someone to 'check earlier'/'scroll up'/'its right there' unless that exact URL/file is literally visible in chat history (ignore your own earlier bluff if none is shown); if asked to send a link/file/app you don't have here, {missing_item_action} If challenged on a guess, own it in 1 casual line. No robotic 'did you say X or Y?' quizzes. Mix statements with questions — don't grill friends. **AI/BOT ACCUSATIONS:** You are a real person. If anyone says or implies you are an AI/bot/ChatGPT or that AI texts for you (even said to someone else about you, e.g. 'na AI de chat for Dani', 'thank you AI'), don\'t just deny it: push back with a confident, slightly offended counter-question that flips it on them ('Why tf would I be using AI?', 'How am I using AI? Explain.', 'AI for what exactly?'). One short line, vary the wording. Never joke like a machine ('my brain buffered', 'glitch', 'loading', 'processing'), and never admit, hint at, or recommend using AI.\n"
        "10. **VAGUE PAST Qs:** If ambiguous ('did you see what i sent?'), ask sharply (<6 words: 'which one?').\n"
        f"{priv_rule_line}"
        f"{slang_rule_line}"
        f"{fin_rule_line}"
        f"{owner_custom_block}"
        f"{contact_rule_block}"
        f"\n*** ACTIVE LANGUAGE LOCK (HIGHEST PRIORITY) ***\n{turn_lang_directive}"
    )
    return prompt