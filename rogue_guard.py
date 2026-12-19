"""
rogue_guard.py
Shared zero-dependency defense-in-depth helpers for Project Udo:
- strip_leaked_internal_tags: strips leaked history/prompt brackets outside code fences
- detect_hard_rogue_output: catches unstripped internal tags, API/crash dumps, and AI self-exposures
- is_rogue_callout_message: high-precision detector for contacts calling out a glitch / AI leak / wrong chat
"""

import re
from typing import Tuple

_LEAKED_TAG_RE = re.compile(
    r"\[(?:quoting|replying\s+to|locked\s+quote\s+target|system\s+note|"
    r"visual_analysis|video_analysis|audio_transcript|visual\s+memory[^\]]*|"
    r"voice\s+note\s+transcript|video\s+memory[^\]]*|recent\s+image\s+visual\s+breakdown[^\]]*|"
    r"recent\s+shared\s+link\s+memory)\s*:[^\]]*\]\s*:?\s*",
    flags=re.IGNORECASE,
)

_UNCLOSED_LEAKED_TAG_RE = re.compile(
    r"\[(?:quoting|replying\s+to|locked\s+quote\s+target|system\s+note)\s*:[^\]]*$",
    flags=re.IGNORECASE,
)

_HARD_TAG_PATTERNS = (
    (
        re.compile(
            r"\[(?:quoting|replying\s+to|locked\s+quote\s+target|system\s+note|"
            r"visual_analysis|video_analysis|audio_transcript)\s*:",
            re.IGNORECASE,
        ),
        "leaked_internal_tag",
    ),
    (
        re.compile(
            r"\[(?:ignore|silent_alarm|personal_alarm|game_manual_hold|"
            r"financial_manual_hold|closer_silent|quote_closer_skip|"
            r"video_admin_hold|viewonce_admin_hold)\]",
            re.IGNORECASE,
        ),
        "leaked_control_directive",
    ),
    (
        re.compile(r"<\|(?:im_start|im_end|eot_id|start_of_turn|end_of_turn)[^|>\n]*\|>", re.IGNORECASE),
        "leaked_control_token",
    ),
)

_API_CRASH_PATTERNS = (
    (re.compile(r"\berror\s+code\s*:\s*(?:4\d\d|5\d\d)\b", re.IGNORECASE), "api_error_code"),
    (re.compile(r"\{\s*\"error\"\s*:\s*(?:\{|\")", re.IGNORECASE), "json_error_payload"),
    (re.compile(r"\btraceback\s*\(most\s+recent\s+call\s+last\)", re.IGNORECASE), "python_traceback"),
    (
        re.compile(
            r"\b(?:resource_exhausted|too_many_requests|rate_limit_exceeded|quota_exceeded|"
            r"api_key_invalid|generativelanguage\.googleapis\.com)\b",
            re.IGNORECASE,
        ),
        "api_quota_or_key_leak",
    ),
    (re.compile(r"\byou\s+exceeded\s+your\s+current\s+quota\b", re.IGNORECASE), "api_quota_message"),
    (re.compile(r"\b(?:http\s*(?:429|503|504)|429\s+too\s+many\s+requests|503\s+service\s+unavailable)\b", re.IGNORECASE), "http_error_leak"),
    (re.compile(r"\binvalid\s+api\s+key\b", re.IGNORECASE), "invalid_api_key_leak"),
)

_AI_SELF_EXPOSURE_PATTERNS = (
    (re.compile(r"\bas\s+an\s+ai(?:\s+(?:language\s+model|assistant|chatbot|model))?\b", re.IGNORECASE), "ai_self_exposure"),
    (re.compile(r"\bas\s+a\s+language\s+model\b", re.IGNORECASE), "ai_self_exposure"),
    (
        re.compile(
            r"\bi\s*(?:am|'m)\s+an?\s+(?:ai\s+(?:assistant|language\s+model|model|chatbot)|"
            r"large\s+language\s+model|language\s+model|llm)\b",
            re.IGNORECASE,
        ),
        "ai_self_exposure",
    ),
    (
        re.compile(
            r"\bi\s*(?:am|'m)\s+an\s+ai\b(?!\s+(?:dev|developer|engineer|researcher|student|guy|fan|nerd|enthusiast|builder|founder|now\b|abi\b|sha\b))",
            re.IGNORECASE,
        ),
        "ai_self_exposure",
    ),
    (
        re.compile(
            r"\b(?:my\s+system\s+(?:prompt|instructions?)|according\s+to\s+my\s+system\s+instructions?|"
            r"my\s+knowledge\s+cutoff|my\s+training\s+data|i\s+was\s+trained\s+by\s+(?:google|openai|anthropic)|"
            r"i\s+cannot\s+fulfill\s+this\s+request|i(?:'m|\s+am)\s+programmed\s+to\b|"
            r"rate\s+limit\s+reached|token\s+limit\s+exceeded)\b",
            re.IGNORECASE,
        ),
        "prompt_or_model_leak",
    ),
)

_CALLOUT_PATTERNS = (
    (re.compile(r"\[\s*(?:quoting|replying\s+to|locked\s+quote\s+target|system\s+note|visual_analysis|video_analysis|audio_transcript)\b", re.IGNORECASE), "quoted_leaked_tag"),
    (re.compile(r"\b(?:why\s+(?:does|did|is)\s+(?:it|you|u|this|there)\s+(?:say|send|write|show|reply)?\s*.*?\bquoting\b)", re.IGNORECASE), "callout_quoting_leak"),
    (re.compile(r"\bwhat\s+(?:in\s+)?the\s+ai\b", re.IGNORECASE), "callout_what_in_the_ai"),
    (re.compile(r"\bwhat\s+(?:kind|type)\s+of\s+(?:ai|bot)\b", re.IGNORECASE), "callout_what_kind_ai"),
    (re.compile(r"\b(?:ai|bot)\s+(?:glitch|response|reply|message|error|slip|moment|fail)\b", re.IGNORECASE), "callout_ai_bot_glitch"),
    (re.compile(r"\b(?:you|u|bot|it)(?:\s+(?:just|is|are|'re|dey))?\s+(?:glitch(?:ed|ing)?|bugg(?:ed|ing)\s+out|malfunction(?:ed|ing)?)\b", re.IGNORECASE), "callout_glitching"),
    (re.compile(r"\b(?:is\s+this\s+a\s+bot|are\s+you\s+a\s+bot|r\s+u\s+a\s+bot|bro\s+is\s+(?:an\s+)?ai|sounds?\s+like\s+(?:an?\s+)?ai|chatgpt\s+(?:reply|response|ah+))\b", re.IGNORECASE), "callout_bot_suspicion"),
    (re.compile(r"\b(?:wrong\s+(?:chat|person|reply|message|contact|group)|sent\s+(?:that|this|it)\s+to\s+the\s+wrong|meant\s+for\s+someone\s+else)\b", re.IGNORECASE), "callout_wrong_target"),
    (re.compile(r"\b(?:broken\s+bot|bot\s+is\s+broken|bot\s+is\s+bugging|system\s+error|replying\s+(?:to\s+)?yourself|talking\s+to\s+yourself)\b", re.IGNORECASE), "callout_broken_bot"),
    (re.compile(r"\b(?:why\s+(?:you|u)\s+(?:sound|acting|replying)\s+like\s+(?:an?\s+)?(?:ai|bot|robot)|u\s+dey\s+bug|you\s+dey\s+glitch)\b", re.IGNORECASE), "callout_acting_like_ai"),
    (re.compile(r"\b(?:who\s+(?:are\s+you|r\s+u|u\s+dey)\s+reply(?:ing)?|who\s+is\s+that\s+for|who\s+be\s+that\s+for)\b", re.IGNORECASE), "callout_wrong_recipient"),
)


def _strip_fenced_code(text: str) -> str:
    """Returns text with triple-backtick fenced code blocks removed."""
    in_fence = False
    kept = []
    for ln in str(text or "").splitlines():
        if ln.strip().startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence:
            kept.append(ln)
    return "\n".join(kept)


def strip_leaked_internal_tags(text: str) -> str:
    """Defense-in-depth strip of leaked internal history/prompt brackets outside fenced code blocks."""
    if not text:
        return ""
    in_fence = False
    cleaned = []
    for ln in str(text).splitlines():
        if ln.strip().startswith("```"):
            in_fence = not in_fence
            cleaned.append(ln.rstrip())
            continue
        if in_fence:
            cleaned.append(ln.rstrip())
            continue
        cur = _LEAKED_TAG_RE.sub("", ln)
        cur = _LEAKED_TAG_RE.sub("", cur)
        cur = _UNCLOSED_LEAKED_TAG_RE.sub("", cur)
        cleaned.append(re.sub(r"[ \t]{2,}", " ", cur).rstrip())
    return "\n".join(cleaned).strip()


def detect_hard_rogue_output(
    text: str,
    user_message: str = "",
    allow_code_terms: bool = False,
) -> Tuple[bool, str]:
    """
    Deterministic zero-API-call check for unmistakably broken/leaked bot output.
    Ignores triple-backtick code blocks so valid programming help passes untouched.
    """
    raw = str(text or "").strip()
    if not raw:
        return False, ""

    outside_code = _strip_fenced_code(raw)
    if not outside_code.strip():
        return False, ""

    # 1. Internal tags / control tokens are NEVER valid outside code fences
    for pat, reason in _HARD_TAG_PATTERNS:
        if pat.search(outside_code):
            return True, reason

    # 2. API/crash dumps (skip if user explicitly asked about debugging/code errors)
    u_low = str(user_message or "").lower()
    user_asked_error = any(
        kw in u_low
        for kw in ("traceback", "error code", "429", "503", "rate limit", "quota", "json", "debug", "exception", "api key")
    )
    if not (allow_code_terms and user_asked_error):
        for pat, reason in _API_CRASH_PATTERNS:
            if pat.search(outside_code):
                return True, reason

    # 3. Unmistakable AI self-exposures / system-prompt leaks
    if not (allow_code_terms and any(kw in u_low for kw in ("prompt", "system instruction", "language model", "training data"))):
        for pat, reason in _AI_SELF_EXPOSURE_PATTERNS:
            if pat.search(outside_code):
                return True, reason

    return False, ""


def is_rogue_callout_message(text: str) -> Tuple[bool, str]:
    """
    High-precision detector for incoming messages calling out a bot glitch,
    AI leak, or wrong-target reply. Designed for near-zero false positives.
    """
    raw = str(text or "").strip()
    if not raw:
        return False, ""
    if len(raw) > 260:
        return False, ""
    for pat, reason in _CALLOUT_PATTERNS:
        if pat.search(raw):
            return True, reason
    return False, ""
