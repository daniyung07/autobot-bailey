"""
commitment_tracker.py
Auto Commitment & Promise Tracker for Project Udo.

Whenever Daniel (manual reply from phone) OR Udo (autonomous reply) makes a promise
or reminder in any DM/group — e.g. "I'll send it tonight", "I go drop am tomorrow 2pm",
"Let me check my laptop and get back to you", "Remind me Friday 10am" — this module:
1. Filters 95%+ of ordinary messages locally at ZERO AI token cost.
2. Parses Nigeria WAT (UTC+1) due times accurately (relative mins/hours, tonight,
   this evening, tomorrow, weekdays, explicit clock times).
3. Uses a lightweight Gemma 4 / Flash-Lite verifier on borderline promises to eliminate
   jokes/sarcasm and produce a crisp action summary.
4. Stores open commitments in SQLite (`commitments` table) and nudges Daniel in
   `Nexus-prime` right before they are due.
"""

import json
import re
import threading
import time
from datetime import datetime, timezone, timedelta

from config import Config

WAT_TZ = timezone(timedelta(hours=1))

# Fast zero-token pre-filter for first-person promises / reminders (English + Nigerian Pidgin)
_COMMITMENT_CUE_RE = re.compile(
    r"(?:"
    r"\b(?:i['’]?ll|i\s+will|i\s+go|make\s+i|i\s+promise|remind\s+me|don['’]?t\s+let\s+me\s+forget|"
    r"make\s+i\s+no\s+forget|i\s+need\s+to|i\s+have\s+to|let\s+me\s+(?:check|send|drop|call|confirm|ask|get\s+back)|"
    r"i['’]?m\s+going\s+to|i\s+gotta)\b"
    r")",
    re.IGNORECASE,
)

_ACTION_VERB_RE = re.compile(
    r"\b(?:send|drop|forward|share|check|confirm|call|buzz|ring|text|reply|get\s+back|update|"
    r"submit|upload|finish|complete|fix|build|push|deploy|review|read|bring|pick\s+up|"
    r"meet|link\s+up|attend|join|go\s+to|register|apply|buy|grab|prepare|handle|sort|"
    r"ask|tell|remind|pay|settle|transfer|deliver|mail|email|print|download|look\s+into)\b",
    re.IGNORECASE,
)

_TIME_HINT_RE = re.compile(
    r"\b(?:in\s+\d+\s*(?:min|mins|minute|minutes|hr|hrs|hour|hours)|"
    r"tonight|this\s+evening|before\s+evening|this\s+afternoon|later\s+today|later\s+tonight|"
    r"later|tomorrow|tmrw|2moro|next\s+week|this\s+weekend|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|by\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)|"
    r"once\s+i\s+(?:get|reach|free|finish|enter|settle)|when\s+i\s+(?:get|reach|free|finish)|"
    r"give\s+me\s+(?:like\s+)?\d+\s*(?:min|mins|minute|minutes|hour|hours))\b",
    re.IGNORECASE,
)

_NON_PROMISE_RE = re.compile(
    r"^(?:i['’]?ll\s+(?:be\s+fine|be\s+ok|be\s+okay|survive|pass|see|try|manage)|"
    r"i\s+will\s+(?:be\s+fine|be\s+ok|see|manage)|i\s+go\s+(?:survive|manage|dey\s+alright))[\s!?.]*$",
    re.IGNORECASE,
)

_WEEKDAYS = {
    "monday": 0, "mon": 0,
    "tuesday": 1, "tue": 1, "tues": 1,
    "wednesday": 2, "wed": 2,
    "thursday": 3, "thu": 3, "thur": 3, "thurs": 3,
    "friday": 4, "fri": 4,
    "saturday": 5, "sat": 5,
    "sunday": 6, "sun": 6,
}


def looks_like_commitment(text: str) -> bool:
    """Fast local zero-token filter to check whether a message looks like a real promise/reminder."""
    raw = str(text or "").strip()
    if len(raw) < 10 or len(raw) > 500:
        return False
    if raw.startswith("[") and raw.endswith("]"):
        return False
    if _NON_PROMISE_RE.match(raw):
        return False
    low = raw.lower()
    if low.startswith(("remind me", "udo remind", "udo promise")):
        return True
    if not _COMMITMENT_CUE_RE.search(raw):
        return False
    has_action = bool(_ACTION_VERB_RE.search(raw))
    has_time = bool(_TIME_HINT_RE.search(raw))
    # Require an action verb AND either a time hint or explicit strong promise phrasing
    if has_action and has_time:
        return True
    if has_action and re.search(r"\b(?:i['’]?ll|i\s+will|i\s+go|make\s+i|i\s+promise)\b", raw, re.IGNORECASE):
        # Skip plain questions ("will I send it?", "make i send am?")
        if raw.endswith("?"):
            return False
        return True
    return False


def _parse_clock_time(text: str):
    """Extracts (hour_24, minute) from strings like '2pm', '10:30 am', '14:00', 'by 8pm'."""
    m = re.search(r"\b(?:at|by|around|before)?\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text, re.IGNORECASE)
    if m:
        hh = int(m.group(1))
        mm = int(m.group(2) or 0)
        ampm = m.group(3).lower()
        if 1 <= hh <= 12 and 0 <= mm <= 59:
            if ampm == "pm" and hh != 12:
                hh += 12
            elif ampm == "am" and hh == 12:
                hh = 0
            return hh, mm
    m24 = re.search(r"\b(?:at|by)\s*([01]?\d|2[0-3]):([0-5]\d)\b", text, re.IGNORECASE)
    if m24:
        return int(m24.group(1)), int(m24.group(2))
    return None


def parse_due_time_wat(text: str, now_ts: float = None):
    """
    Deterministic Nigeria WAT (UTC+1) due-time parser.
    Returns (due_epoch: float, due_label: str).
    """
    now_epoch = float(now_ts if now_ts is not None else time.time())
    now_wat = datetime.fromtimestamp(now_epoch, WAT_TZ)
    low = str(text or "").lower()

    # 1. Relative minutes / hours: "in 30 mins", "give me 15 minutes", "in 2 hours", "in an hour"
    m_min = re.search(r"\b(?:in|give\s+me(?:\s+like)?)\s+(\d{1,3})\s*(?:min|mins|minute|minutes)\b", low)
    if m_min:
        mins = max(2, min(720, int(m_min.group(1))))
        dt = now_wat + timedelta(minutes=mins)
        return dt.timestamp(), f"In {mins}m ({dt.strftime('%I:%M %p WAT')})"

    m_hr = re.search(r"\b(?:in|give\s+me(?:\s+like)?)\s+(\d{1,2}|an|a)\s*(?:hr|hrs|hour|hours)\b", low)
    if m_hr:
        raw_h = m_hr.group(1)
        hrs = 1 if raw_h in ("a", "an") else max(1, min(72, int(raw_h)))
        dt = now_wat + timedelta(hours=hrs)
        return dt.timestamp(), f"In {hrs}h ({dt.strftime('%I:%M %p WAT')})"

    clock = _parse_clock_time(low)

    # 2. Tomorrow / tmrw / 2moro
    if re.search(r"\b(?:tomorrow|tmrw|2moro|tomoro)\b", low):
        hh, mm = clock if clock else (9, 0)
        dt = (now_wat + timedelta(days=1)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        return dt.timestamp(), dt.strftime("Tomorrow %I:%M %p WAT")

    # 3. Specific weekday ("on friday", "friday 10am", "monday")
    for wname, widx in _WEEKDAYS.items():
        if re.search(rf"\b{wname}\b", low):
            delta_days = (widx - now_wat.weekday()) % 7
            if delta_days == 0 and (not clock or (clock[0], clock[1]) <= (now_wat.hour, now_wat.minute)):
                delta_days = 7
            hh, mm = clock if clock else (9, 0)
            dt = (now_wat + timedelta(days=delta_days)).replace(hour=hh, minute=mm, second=0, microsecond=0)
            return dt.timestamp(), dt.strftime("%a %d %b, %I:%M %p WAT")

    # 4. Explicit clock time today (if passed, roll to tomorrow)
    if clock:
        hh, mm = clock
        dt = now_wat.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if dt.timestamp() <= now_epoch + 60:
            dt = dt + timedelta(days=1)
            return dt.timestamp(), dt.strftime("Tomorrow %I:%M %p WAT")
        return dt.timestamp(), dt.strftime("Today %I:%M %p WAT")

    # 5. Tonight / this evening / before evening / this afternoon / later
    if "tonight" in low:
        dt = now_wat.replace(hour=20, minute=0, second=0, microsecond=0)
        if dt.timestamp() <= now_epoch + 600:
            dt = now_wat + timedelta(hours=2)
        return dt.timestamp(), dt.strftime("Tonight %I:%M %p WAT")

    if "before evening" in low or "this evening" in low or "by evening" in low or "evening" in low:
        dt = now_wat.replace(hour=18, minute=0, second=0, microsecond=0)
        if dt.timestamp() <= now_epoch + 600:
            dt = now_wat + timedelta(hours=2)
        return dt.timestamp(), dt.strftime("Today %I:%M %p WAT")

    if "afternoon" in low:
        dt = now_wat.replace(hour=14, minute=0, second=0, microsecond=0)
        if dt.timestamp() <= now_epoch + 600:
            dt = now_wat + timedelta(hours=2)
        return dt.timestamp(), dt.strftime("Today %I:%M %p WAT")

    if "this weekend" in low or "weekend" in low:
        delta = (5 - now_wat.weekday()) % 7
        if delta == 0:
            delta = 7
        dt = (now_wat + timedelta(days=delta)).replace(hour=10, minute=0, second=0, microsecond=0)
        return dt.timestamp(), dt.strftime("%a %d %b, %I:%M %p WAT")

    if "next week" in low:
        delta = (7 - now_wat.weekday()) or 7
        dt = (now_wat + timedelta(days=delta)).replace(hour=9, minute=0, second=0, microsecond=0)
        return dt.timestamp(), dt.strftime("%a %d %b, %I:%M %p WAT")

    # Default sensible reminder window: +3 hours (if past 10 PM WAT, next morning 9 AM WAT)
    dt = now_wat + timedelta(hours=3)
    if dt.hour >= 22 or dt.hour < 7:
        if now_wat.hour >= 20:
            dt = (now_wat + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
            return dt.timestamp(), dt.strftime("Tomorrow %I:%M %p WAT")
        dt = now_wat.replace(hour=21, minute=0, second=0, microsecond=0)
    return dt.timestamp(), dt.strftime("Today %I:%M %p WAT")


def _refine_commitment_with_ai(brain, text: str, chat_name: str, source: str):
    """
    Lightweight cheap verification (Gemma 4 -> Flash-Lite) to prevent sarcasm/casual chatter
    from creating false reminders and to produce a crisp 6-14 word action item.
    Returns dict {'is_commitment': bool, 'summary': str} or None if unavailable.
    """
    if brain is None:
        return None
    prompt = (
        "Decide if this outgoing WhatsApp message contains a REAL actionable promise, commitment, or reminder "
        "that Daniel should be reminded to follow through on.\n"
        f"Chat: {chat_name} | Source: {source}\n"
        f"Message: \"{text[:320]}\"\n\n"
        "Reject jokes, banter, vague small talk ('I'll see', 'I'll be fine', 'we go yarn later'), "
        "or things already done right now.\n"
        "Accept concrete promises ('I'll send the PDF tonight', 'I go check my laptop and get back to you', "
        "'I'll call you in 30 mins', 'I'll submit tomorrow 10am').\n\n"
        "Output ONLY compact JSON (no markdown):\n"
        '{"is_commitment": true, "summary": "short 6-14 word actionable summary"}'
    )
    raw = ""
    for fn_name, kwargs in (
        ("_generate_gemma_fallback", {"long_output": False, "deep_work": False, "category": "commitment_extract", "reason": "commitment"}),
        ("_generate_emergency_lifeboat", {"long_output": False, "deep_work": False, "category": "commitment_extract"}),
    ):
        fn = getattr(brain, fn_name, None)
        if not callable(fn):
            continue
        try:
            raw = str(fn(prompt, **kwargs) or "").strip()
            if raw:
                break
        except Exception:
            continue
    if not raw:
        return None
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict) and "is_commitment" in obj:
            return {
                "is_commitment": bool(obj.get("is_commitment")),
                "summary": str(obj.get("summary") or "").strip()[:180],
            }
    except Exception:
        return None
    return None


def maybe_track_commitment(
    db,
    brain,
    chat_name: str,
    chat_jid: str = "",
    is_group: bool = False,
    counterparty: str = "",
    text: str = "",
    source: str = "owner_manual",
    use_ai_verify: bool = True,
):
    """
    Inspects an outgoing message (manual owner text or autonomous Udo reply) and logs
    a commitment into SQLite when a genuine promise/reminder is detected.
    Returns the inserted/existing commitment row dict or None.
    """
    try:
        live_settings = Config.get_bot_settings(db=db)
        if not bool(live_settings.get("commitment_tracker_enabled", True)):
            return None
        clean_text = str(text or "").strip()
        if not clean_text or not looks_like_commitment(clean_text):
            return None

        # Never track self-chat bot commands as passive commitments (handled explicitly)
        low_c = str(chat_name or "").strip().lower()
        if source != "owner_cmd" and low_c in ("nexus-prime", "you", "me"):
            return None

        summary = clean_text[:160]
        if use_ai_verify and source != "owner_cmd":
            verdict = _refine_commitment_with_ai(brain, clean_text, chat_name, source)
            if verdict is not None:
                if not verdict.get("is_commitment"):
                    return None
                if verdict.get("summary"):
                    summary = verdict["summary"]

        due_at, due_label = parse_due_time_wat(clean_text)
        row = db.add_commitment(
            chat_name=chat_name or "Personal",
            chat_jid=chat_jid or "",
            is_group=bool(is_group),
            counterparty=counterparty or chat_name or "",
            source=source,
            promise_text=summary,
            raw_message=clean_text[:400],
            due_at=due_at,
            due_label=due_label,
        )
        if row and row.get("_created_new"):
            print(f"   ⏰ [Commitment] Tracked #{row['id']} ({source}) in '{chat_name}': {summary[:70]} -> {due_label}")
        return row
    except Exception as err:
        print(f"   ⚠️ [Commitment Tracker] Note: {err}")
        return None


def parse_promise_command(text: str):
    """
    Parses WhatsApp self-chat commands for Commitments & Promises:
      - 'udo promises' / 'udo reminders'
      - 'udo remind <what & when>' / 'udo promise <what & when>'
      - 'udo done <id>' / 'udo done #<id>'
      - 'udo clear promises'
    Returns None or {'action': 'list'|'add'|'done'|'clear', ...}.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if low in ("udo promises", "udo reminders", "udo tasks", "udo promise list"):
        return {"action": "list"}
    if low in ("udo clear promises", "udo clear reminders"):
        return {"action": "clear"}
    m_done = re.match(r"^udo\s+(?:done|complete|finish|dismiss)\s+#?(\d+)\s*$", raw, re.IGNORECASE)
    if m_done:
        return {"action": "done", "id": int(m_done.group(1))}
    m_add = re.match(r"^udo\s+(?:remind(?:\s+me)?(?:\s+to)?|promise(?:\s+to)?)\s+(.+)$", raw, re.IGNORECASE)
    if m_add:
        return {"action": "add", "text": m_add.group(1).strip()}
    return None


def format_promises_list(rows: list) -> str:
    if not rows:
        return "⏰ *Open Promises & Reminders*\n\nNothing pending right now! You're all caught up.\n_Tip: Text *udo remind submit report tomorrow 9am* to add one anytime._"
    lines = [f"⏰ *Open Promises & Reminders ({len(rows)})*\n"]
    for r in rows[:15]:
        src_tag = "You" if r.get("source") in ("owner_manual", "owner_cmd") else "Udo"
        due = r.get("due_label") or "Soon"
        chat = r.get("chat_name") or "Personal"
        lines.append(f"*#{r['id']}* · _{chat}_ ({src_tag})\n• {r['promise_text']}\n🕒 {due}")
    lines.append("\n_Reply *udo done #<id>* to check one off._")
    return "\n".join(lines)


_COMMITMENT_SCHEDULER_STARTED = False


def start_commitment_reminder_scheduler(bot, processor, db, send_fn):
    """Checks every 45s for due commitments and sends a WhatsApp nudge to Nexus-prime."""
    global _COMMITMENT_SCHEDULER_STARTED
    if _COMMITMENT_SCHEDULER_STARTED:
        return
    _COMMITMENT_SCHEDULER_STARTED = True

    def _loop():
        print("   ⏰ Commitment & Promise Reminder Scheduler Started (WAT).")
        while True:
            try:
                time.sleep(45)
                st = bot.get_status() if hasattr(bot, "get_status") else {}
                if not st.get("connected"):
                    continue
                cfg = Config.get_bot_settings(db=db)
                if not bool(cfg.get("commitment_tracker_enabled", True)):
                    continue
                due_rows = db.get_due_commitments(now_ts=time.time(), lead_sec=300)
                for row in due_rows:
                    cid = int(row["id"])
                    src_lbl = (
                        "You (Manual)"
                        if row.get("source") == "owner_manual"
                        else ("You (Reminder)" if row.get("source") == "owner_cmd" else "Udo (Auto-Reply)")
                    )
                    scope = "Group" if row.get("is_group") else "DM"
                    chat_lbl = row.get("chat_name") or "Personal"
                    due_lbl = row.get("due_label") or "Now"
                    msg = (
                        f"⏰ *Promise / Reminder Due (#{cid})*\n"
                        f"💬 *Chat:* {chat_lbl} ({scope})\n"
                        f"📝 *Promised:* \"{row.get('promise_text') or ''}\"\n"
                        f"👤 *By:* {src_lbl} · *Due:* {due_lbl}\n\n"
                        f"_Reply *udo done #{cid}* to check it off._"
                    )
                    code, resp = send_fn(bot, processor, target="Nexus-prime", message=msg, title="", as_pdf=False)
                    if code == 200 and (resp or {}).get("ok"):
                        db.update_commitment_status(cid, "reminded")
            except Exception as err:
                print(f"   ⚠️ [Commitment Scheduler] Note: {err}")

    threading.Thread(target=_loop, daemon=True).start()
