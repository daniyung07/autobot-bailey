"""
group_digest.py
Smart Group Catch-Up & Nightly WAT Digest for Project Udo.

Capabilities:
- On-demand catch-up via WhatsApp owner command (`udo summary <group> [12h|24h|48h]`,
  `udo recap <group>`, or `udo summary` for all active groups) and Dashboard API.
- Optional nightly Nigeria WAT auto-digest scheduler (`group_digest_enabled`, `group_digest_time_wat`).
- Grounded, low-token summarization (Gemma 4 -> Flash-Lite -> deterministic fallback) with
  strict anti-hallucination rules: ONLY cites facts, deadlines, fees, links, and mentions
  present in real logged group messages.
"""

import re
import threading
import time
from datetime import datetime, timezone, timedelta

from config import Config

WAT_TZ = timezone(timedelta(hours=1))

_SUMMARY_CMD_RE = re.compile(
    r"^(?:udo\s+)?(?:summary|recap|catch\s*up|digest)\b(.*)$",
    re.IGNORECASE,
)

_HOURS_TOKEN_RE = re.compile(r"\b(\d{1,3})\s*(?:h|hr|hrs|hour|hours)\b", re.IGNORECASE)
_DAYS_TOKEN_RE = re.compile(r"\b(\d{1,2})\s*(?:d|day|days)\b", re.IGNORECASE)

_IMPORTANT_KW_RE = re.compile(
    r"\b(?:deadline|submit|submission|exam|exams|test|quiz|timetable|class|lecture|lecturer|"
    r"fee|fees|pay|payment|dues|naira|₦|transfer|urgent|important|notice|announcement|"
    r"venue|time|tomorrow|monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"cancelled|canceled|rescheduled|postponed|meeting|siwes|it\s+placement|portal|pdf|assignment)\b",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def parse_summary_command(text: str):
    """
    Parses WhatsApp self-chat commands like:
      - 'udo summary'
      - 'udo summary it settings'
      - 'udo summary it settings 12h'
      - 'udo recap class 48h'
      - 'udo catchup'
    Returns None if not a summary command, else {'group_query': str, 'hours': int}.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    if not (
        low.startswith("udo summary")
        or low.startswith("udo recap")
        or low.startswith("udo catchup")
        or low.startswith("udo catch up")
        or low.startswith("udo digest")
    ):
        return None

    m = _SUMMARY_CMD_RE.match(raw)
    if not m:
        return None
    rest = (m.group(1) or "").strip()
    hours = 24

    mh = _HOURS_TOKEN_RE.search(rest)
    if mh:
        hours = max(1, min(168, int(mh.group(1))))
        rest = _HOURS_TOKEN_RE.sub("", rest).strip()
    else:
        md = _DAYS_TOKEN_RE.search(rest)
        if md:
            hours = max(1, min(168, int(md.group(1)) * 24))
            rest = _DAYS_TOKEN_RE.sub("", rest).strip()

    # Strip leading helper words like "for", "of", "on"
    rest = re.sub(r"^(?:for|of|on|group|chat)\s+", "", rest, flags=re.IGNORECASE).strip()
    if rest.lower() in ("all", "all groups", "groups", "today", "nightly"):
        rest = ""
    return {"group_query": rest, "hours": hours}


def _format_wat_hm(ts: float) -> str:
    try:
        return datetime.fromtimestamp(float(ts), WAT_TZ).strftime("%d %b %I:%M %p")
    except Exception:
        return ""


def _build_deterministic_summary(group_name: str, rows: list, hours: int, my_names: list) -> str:
    """Zero-hallucination deterministic fallback summary if AI lanes are unavailable."""
    senders = {}
    important = []
    mentions = []
    links = []
    seen_links = set()

    for r in rows:
        sender = str(r.get("sender") or "Someone").strip()
        txt = str(r.get("text") or "").strip()
        if not txt:
            continue
        senders[sender] = senders.get(sender, 0) + 1
        t_low = txt.lower()
        hm = _format_wat_hm(r.get("created_at") or time.time())
        if any(re.search(rf"(?:@\s*|\b){re.escape(nm.lower())}\b", t_low) for nm in my_names if nm):
            mentions.append(f"• *{sender}* ({hm}): {txt[:140]}")
        elif _IMPORTANT_KW_RE.search(txt):
            important.append(f"• *{sender}* ({hm}): {txt[:140]}")
        for u in _URL_RE.findall(txt):
            if u not in seen_links:
                seen_links.add(u)
                links.append(u)

    top_senders = ", ".join(
        f"{k} ({v})" for k, v in sorted(senders.items(), key=lambda kv: -kv[1])[:4]
    )
    out = [
        f"🧠 *Group Catch-Up: {group_name}*",
        f"📊 *{len(rows)} messages* in the last {hours}h · Most active: {top_senders or 'N/A'}",
    ]
    if mentions:
        out.append("\n🎯 *Mentions of You:*\n" + "\n".join(mentions[-5:]))
    if important:
        out.append("\n📌 *Key Announcements / Deadlines:*\n" + "\n".join(important[-6:]))
    if links:
        out.append("\n🔗 *Shared Links:*\n" + "\n".join(f"• {u}" for u in links[:5]))
    if not mentions and not important:
        recent_tail = [
            f"• *{str(r.get('sender') or 'Someone').strip()}*: {str(r.get('text') or '').strip()[:120]}"
            for r in rows[-5:]
            if str(r.get("text") or "").strip()
        ]
        if recent_tail:
            out.append("\n💬 *Latest Highlights:*\n" + "\n".join(recent_tail))
    return "\n".join(out)


def _call_fast_grounded_summarizer(brain, prompt: str) -> str:
    """Uses low-cost vision/text lanes (Gemma 4 -> Flash-Lite -> safe_generate) without touching flagship quota."""
    if brain is None:
        return ""
    if hasattr(brain, "set_usage_context"):
        try:
            brain.set_usage_context(
                chat_name="Group Digest",
                sender="System",
                is_group=True,
                media_info="group_digest",
                is_owner_media=False,
            )
        except Exception:
            pass
    for fn_name, kwargs in (
        ("_generate_gemma_fallback", {"long_output": True, "deep_work": False, "category": "group_digest", "reason": "group_digest"}),
        ("_generate_emergency_lifeboat", {"long_output": True, "deep_work": False, "category": "group_digest"}),
        ("_safe_generate", {"temperature": 0.1, "use_search": False, "long_output": True, "deep_work": False}),
    ):
        fn = getattr(brain, fn_name, None)
        if not callable(fn):
            continue
        try:
            res = fn(prompt, **kwargs)
            txt = str(res or "").strip()
            if txt and len(txt) >= 20:
                return txt
        except TypeError:
            try:
                res = fn(prompt)
                txt = str(res or "").strip()
                if txt and len(txt) >= 20:
                    return txt
            except Exception:
                continue
        except Exception:
            continue
    return ""


def generate_group_summary(db, brain, group_query: str = "", hours: int = 24, max_messages: int = 160) -> dict:
    """
    Summarizes either a single matched WhatsApp group (when group_query is set)
    or all active groups from the past `hours` hours (when group_query is empty).
    Returns {'ok': bool, 'text': str, 'group_name': str, 'message_count': int, 'groups_covered': list}.
    """
    hours = max(1, min(168, int(hours or 24)))
    q = str(group_query or "").strip()
    my_names = list(
        dict.fromkeys(
            [getattr(Config, "MY_NAME", "Daniel"), getattr(Config, "MY_FULL_NAME", "Eze Udochukwu")]
            + list(getattr(Config, "MY_NICKNAMES", []) or [])
            + list(getattr(Config, "MY_ACCOUNT_ALIASES", []) or [])
        )
    )

    if q:
        matched_name, rows = db.list_recent_group_messages(group_query=q, hours=hours, limit=max_messages)
        if not rows:
            # Also try widening window up to 72h if user asked for 24h and group was quiet today
            if hours < 72:
                matched_name, rows = db.list_recent_group_messages(group_query=q, hours=72, limit=max_messages)
                if rows:
                    hours = 72
        if not rows:
            active_list = db.list_active_groups_since(hours=72, min_messages=1)
            hint = ""
            if active_list:
                names = ", ".join(g["chat_name"] for g in active_list[:8])
                hint = f"\n\nActive groups I have logs for:\n{names}"
            return {
                "ok": False,
                "text": f"No logged group messages found matching *{q}* in the last {hours}h.{hint}",
                "group_name": matched_name or q,
                "message_count": 0,
                "groups_covered": [],
            }

        target_group = matched_name or q
        lines = []
        for r in rows[-max_messages:]:
            hm = _format_wat_hm(r.get("created_at") or time.time())
            sender = str(r.get("sender") or "Someone").strip()
            txt = str(r.get("text") or "").replace("\n", " ").strip()
            if not txt:
                continue
            lines.append(f"[{hm}] {sender}: {txt[:280]}")
        transcript = "\n".join(lines)[-14000:]

        prompt = (
            f"You are preparing a crisp WhatsApp catch-up summary for {getattr(Config, 'MY_NAME', 'Daniel')} "
            f"(aliases: {', '.join(my_names[:6])}).\n"
            f"Group: {target_group} | Window: last {hours}h | Messages logged: {len(lines)}\n\n"
            "STRICT GROUNDING RULES (ZERO HALLUCINATION):\n"
            "1. ONLY report facts, dates, amounts, decisions, links, and quotes that EXPLICITLY appear in the log below.\n"
            "2. Cite the exact real sender name for each important point. NEVER invent names, prices, times, or events.\n"
            "3. Keep it scannable for WhatsApp using short bullet points and *bold* headings.\n"
            "4. Omit any section that has nothing relevant in the log.\n\n"
            "Use these sections (only include sections that have real items):\n"
            "📌 *Announcements, Deadlines & Fees*\n"
            "🎯 *Mentions of You / Action Items*\n"
            "💬 *Main Discussions & Decisions*\n"
            "❓ *Open / Unanswered Questions*\n\n"
            f"--- RAW GROUP LOG ({target_group}) ---\n{transcript}\n--- END LOG ---"
        )
        ai_out = _call_fast_grounded_summarizer(brain, prompt)
        if ai_out:
            header = f"🧠 *Group Catch-Up: {target_group}* ({len(lines)} msgs · last {hours}h)\n\n"
            final_text = header + ai_out.strip()
        else:
            final_text = _build_deterministic_summary(target_group, rows, hours, my_names)

        return {
            "ok": True,
            "text": final_text[:3600],
            "group_name": target_group,
            "message_count": len(lines),
            "groups_covered": [target_group],
        }

    # Multi-group digest (all active groups in the window, optionally filtered by settings)
    live_settings = Config.get_bot_settings(db=db)
    configured_filter = [
        str(x).strip().lower()
        for x in (live_settings.get("group_digest_groups") or [])
        if str(x).strip()
    ]
    active_groups = db.list_active_groups_since(hours=hours, min_messages=3)
    if configured_filter:
        active_groups = [
            g for g in active_groups
            if any(f in str(g.get("chat_name") or "").lower() for f in configured_filter)
        ]
    if not active_groups:
        return {
            "ok": False,
            "text": f"No active groups had 3+ logged messages in the last {hours}h.",
            "group_name": "All Active Groups",
            "message_count": 0,
            "groups_covered": [],
        }

    top_groups = active_groups[:6]
    blocks = []
    total_msgs = 0
    covered = []
    for g in top_groups:
        gname = g["chat_name"]
        _, grows = db.list_recent_group_messages(group_query=gname, hours=hours, limit=45)
        if not grows:
            continue
        covered.append(gname)
        total_msgs += len(grows)
        glines = []
        for r in grows[-40:]:
            hm = _format_wat_hm(r.get("created_at") or time.time())
            glines.append(f"[{hm}] {r.get('sender') or 'Someone'}: {str(r.get('text') or '').replace(chr(10), ' ')[:200]}")
        blocks.append(f"=== GROUP: {gname} ({len(grows)} msgs) ===\n" + "\n".join(glines))

    combined = "\n\n".join(blocks)[-15000:]
    wat_today = datetime.now(WAT_TZ).strftime("%a %d %b %Y")
    prompt = (
        f"You are preparing a concise WhatsApp multi-group catch-up digest for {getattr(Config, 'MY_NAME', 'Daniel')} "
        f"(aliases: {', '.join(my_names[:6])}) on {wat_today} (last {hours}h).\n\n"
        "STRICT GROUNDING RULES (ZERO HALLUCINATION):\n"
        "1. Summarize EACH group separately with `*{Group Name}*` followed by 2–4 tight bullets.\n"
        "2. ONLY state facts explicitly written in the logs below. Cite real sender names for announcements, fees, classes, deadlines, and mentions of Daniel.\n"
        "3. Skip boring greetings/noise. Highlight anything requiring Daniel's attention.\n"
        "4. Keep the full digest concise and readable on a phone.\n\n"
        f"{combined}"
    )
    ai_out = _call_fast_grounded_summarizer(brain, prompt)
    if ai_out:
        final_text = f"🧠 *Daily Group Catch-Up Digest* ({wat_today} · {total_msgs} msgs across {len(covered)} groups)\n\n{ai_out.strip()}"
    else:
        parts = [f"🧠 *Daily Group Catch-Up Digest* ({wat_today} · last {hours}h)"]
        for g in top_groups:
            gname = g["chat_name"]
            _, grows = db.list_recent_group_messages(group_query=gname, hours=hours, limit=25)
            if grows:
                parts.append(_build_deterministic_summary(gname, grows, hours, my_names))
        final_text = "\n\n---\n\n".join(parts)

    return {
        "ok": True,
        "text": final_text[:3800],
        "group_name": ", ".join(covered),
        "message_count": total_msgs,
        "groups_covered": covered,
    }


def send_group_digest_whatsapp(
    bot,
    processor,
    db,
    brain,
    send_fn,
    group_query: str = "",
    hours: int = 24,
    target: str = "Nexus-prime",
    trigger: str = "manual",
):
    """Generates a grounded group catch-up digest and delivers it to Admin WhatsApp."""
    res = generate_group_summary(db=db, brain=brain, group_query=group_query, hours=hours)
    if not res.get("ok"):
        return 200, {**res, "sent": False}
    code, delivery = send_fn(
        bot,
        processor,
        target=target,
        message=res["text"],
        title="",
        as_pdf=False,
    )
    sent = code == 200 and bool((delivery or {}).get("ok"))
    if sent and not group_query:
        try:
            wat_day = datetime.now(WAT_TZ).strftime("%Y-%m-%d")
            db.set_state("group_digest_last_sent_date", wat_day)
            db.set_state("group_digest_last_sent_at", str(time.time()))
        except Exception:
            pass
    return (200 if sent else 500), {**res, "sent": sent, "trigger": trigger}


_DIGEST_SCHEDULER_STARTED = False


def start_group_digest_scheduler(bot, processor, db, brain, send_fn):
    """Background daemon that sends the nightly Nigeria WAT group catch-up digest once per day when enabled."""
    global _DIGEST_SCHEDULER_STARTED
    if _DIGEST_SCHEDULER_STARTED:
        return
    _DIGEST_SCHEDULER_STARTED = True

    def _loop():
        print("   🧠 Nightly Group Catch-Up Digest Scheduler Started (WAT).")
        while True:
            try:
                time.sleep(60)
                st = bot.get_status() if hasattr(bot, "get_status") else {}
                if not st.get("connected"):
                    continue
                cfg = Config.get_bot_settings(db=db)
                if not bool(cfg.get("group_digest_enabled", False)):
                    continue
                target_hm = str(cfg.get("group_digest_time_wat") or "21:00").strip()
                m = re.match(r"^(\d{1,2}):(\d{2})$", target_hm)
                if not m:
                    continue
                th, tm = int(m.group(1)), int(m.group(2))
                now_wat = datetime.now(WAT_TZ)
                today_key = now_wat.strftime("%Y-%m-%d")
                last_sent = str(db.get_state("group_digest_last_sent_date") or "").strip()
                if last_sent == today_key:
                    continue
                if (now_wat.hour, now_wat.minute) >= (th, tm):
                    print(f"   🧠 [Group Digest] Triggering nightly WAT recap ({today_key} {target_hm})...")
                    code, resp = send_group_digest_whatsapp(
                        bot=bot,
                        processor=processor,
                        db=db,
                        brain=brain,
                        send_fn=send_fn,
                        group_query="",
                        hours=24,
                        target="Nexus-prime",
                        trigger="nightly_wat_schedule",
                    )
                    if resp.get("sent"):
                        print(f"   ✅ [Group Digest] Sent nightly recap ({resp.get('message_count', 0)} msgs).")
                    else:
                        # Mark date checked if simply 0 active messages so we don't re-check every minute all night
                        if not resp.get("ok"):
                            db.set_state("group_digest_last_sent_date", today_key)
            except Exception as err:
                print(f"   ⚠️ [Group Digest Scheduler] Note: {err}")

    threading.Thread(target=_loop, daemon=True).start()
