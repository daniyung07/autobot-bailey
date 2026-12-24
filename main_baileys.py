"""
main_baileys.py
Event-driven Project Bailey runner for autobot-bailey (Udo Bot).
Features:
- Real-time Baileys WebSocket push + per-chat burst aggregation & live typing wait
- Shared HumanPacer (cold/active notice delays, reading delays, mid-thought pauses, rate guard)
- Filtered 48-hour silent history backfill (/history-sync)
- Built-in lightweight Local Live Monitor (http://127.0.0.1:8766) with live QR, feed & Pause/Resume
- Automatic port fallback + clean exit code 42 on fatal logout/protocol failure for run_udo.py failover
"""

import argparse
import hmac
import html
import json
import os
import random
import re
import secrets
import shutil
import socket
import sys
import threading
import time
import traceback
import urllib.parse
from collections import deque
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

try:
    import winsound
except ImportError:
    winsound = None

try:
    import keyboard
except ImportError:
    keyboard = None

from PIL import Image

try:
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
except Exception:
    pass

from config import Config
from baileys_bot import BaileysBot, append_contact_vcf
from human_pacer import HumanPacer
from brain import AIBrain
import dm_logic
import group_logic
from alarm_system import trigger_custom_alarm, check_for_alarms, start_schedule_checker
from database import UdoDB
from admin_notifier import AdminNotifier
from ai_news_briefing import send_ai_news_briefing, start_ai_news_scheduler
from group_digest import (
    parse_summary_command,
    generate_group_summary,
    send_group_digest_whatsapp,
    start_group_digest_scheduler,
)
from commitment_tracker import (
    maybe_track_commitment,
    parse_promise_command,
    format_promises_list,
    parse_due_time_wat,
    start_commitment_reminder_scheduler,
)
from rogue_guard import (
    detect_hard_rogue_output,
    is_rogue_callout_message,
    strip_leaked_internal_tags,
)

pause_mode = None  # None, 'keyboard', 'admin', or 'monitor'
GLOBAL_MESSAGE_CACHE = {}
RECENT_ACTIVITY = deque(maxlen=50)
ACTIVITY_LOCK = threading.Lock()
FATAL_EVENT_FLAG = {"code": 0, "reason": ""}
db = UdoDB()
_saved_pause = str(db.get_state("pause_mode", "") or "").strip().lower()
pause_mode = _saved_pause if _saved_pause in ("keyboard", "admin", "monitor") else None
if pause_mode:
    print(f"   ⏸️ Restored pause_mode='{pause_mode}' from database (history/DB/alerts keep syncing; auto-replies muted).")


WAT_TZ = timezone(timedelta(hours=1))


def record_activity(direction: str, contact: str, text: str):
    with ACTIVITY_LOCK:
        RECENT_ACTIVITY.appendleft({
            "time": datetime.now(WAT_TZ).strftime("%H:%M:%S WAT"),
            "dir": direction,
            "contact": str(contact or "System")[:40],
            "text": str(text or "")[:240],
        })


def set_pause(state: str, method: str = "keyboard"):
    global pause_mode
    if state == "pause" and pause_mode != method:
        pause_mode = method
        db.set_state("pause_mode", method)
        print(f"\n⏸️ PAUSED! ({method.upper()} Method) - Auto-replies muted (sync, stats & active-group/DM analysis stay active).")
        record_activity("sys", "System", f"Paused ({method}) — replies muted; sync, stats & analysis active")
        if winsound:
            try:
                winsound.Beep(500, 200)
            except Exception:
                pass
    elif state == "resume" and (pause_mode == method or method == "monitor"):
        pause_mode = None
        db.set_state("pause_mode", "")
        print(f"\n▶️ RESUMED! ({method.upper()} Method) - Udo is back to work.")
        record_activity("sys", "System", f"Resumed ({method})")
        if winsound:
            try:
                winsound.Beep(1000, 200)
            except Exception:
                pass


def _find_free_port(preferred: int) -> int:
    for port in (preferred, 0):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
        except OSError:
            continue
    return preferred


def clean_name(n: str) -> str:
    return "".join(e for e in str(n or "") if e.isalnum()).lower()


def extract_schedule_events(brain: AIBrain, m: dict):
    text_lower = m.get("text", "").lower()
    sender_lower = m.get("sender", "").lower()
    is_vip = any(v.lower() in sender_lower for v in Config.VIP_PEOPLE)

    if is_vip and any(k in text_lower for k in Config.EVENT_KEYWORDS):
        event = brain.extract_event_data(m["text"], m["sender"])
        if event:
            t_val = str(event.get("time")).upper()
            ev_name = str(event.get("event") or "").lower()
            is_calendar_oblig = any(
                k in ev_name or k in text_lower
                for k in ("test", "exam", "quiz", "deadline", "submission", "meeting", "class", "lecture", "defense", "practical")
            )
            if t_val == "ASK":
                if is_calendar_oblig:
                    print(f"   ⚠️ Scheduled event detected ({event.get('event')}) but TIME missing.")
                    m["text"] += " [SYSTEM: The user mentioned an upcoming class/test/deadline without specifying the time. Ask briefly when it is.]"
                return None
            elif t_val == "PASSED":
                print(f"   ⚠️ Past Event detected ({event.get('event')}).")
                m["text"] += f" [SYSTEM: The user is talking about '{event.get('event')}' which already happened. React naturally.]"
                return None
            else:
                brain.schedule.add_event(
                    event["event"], event["course"], event["date"], event["time"], event["note"]
                )
                print(f"   ✅ Event Saved: {event['event']}")
                return event["event"]
    return None


def _is_target_group(group_name: str) -> bool:
    g_clean = clean_name(group_name)
    for tg in getattr(Config, "TARGET_GROUPS", []):
        t_clean = clean_name(tg)
        if t_clean and (t_clean == g_clean or t_clean in g_clean or g_clean in t_clean):
            return True
    return False


def _resolve_friendly_identity(brain: AIBrain, raw_name: str, phone: str) -> str:
    admin_phone = re.sub(r"\D", "", str(getattr(Config, "ADMIN_PHONE", "") or ""))
    incoming_digits = re.sub(r"\D", "", str(phone or ""))
    if admin_phone and incoming_digits and incoming_digits[-10:] == admin_phone[-10:]:
        return Config.ADMINS[0] if Config.ADMINS else "Nexus-prime"

    for probe in (phone, raw_name):
        if not probe:
            continue
        try:
            resolved, known = brain.data.contacts.resolve_name(probe)
            if known and resolved and resolved.lower() not in ("unknown", "nan"):
                return resolved
        except Exception:
            pass
    return raw_name or phone or "Unknown"


def _load_pil_image(image_path: str):
    if not image_path or not os.path.exists(image_path):
        return None
    try:
        prepared = AIBrain.prepare_visual_image(image_path)
        if prepared is not None:
            return prepared
    except Exception:
        pass
    try:
        img = Image.open(image_path)
        img.load()
        return img
    except Exception as e:
        print(f"   ⚠️ Failed loading image {image_path}: {e}")
        return None


def _looks_like_admin_forward_command(raw_text: str) -> bool:
    """
    Returns True ONLY when an admin DM looks like an explicit instruction to send
    a text message to ANOTHER WhatsApp contact/group (e.g. 'send Happy birthday to Dad',
    'tell Young Dave I am coming'). Never triggers on normal chat, self-directed phrases
    ('send it to me', 'tell me ...'), or image/PDF generation requests.
    """
    text = str(raw_text or "").strip()
    if not text:
        return False
    low = text.lower()
    first_line = low.splitlines()[0].strip()

    # Only explicit outbound messaging verbs (never 'explain')
    if not first_line.startswith(("send ", "tell ", "message ")):
        return False

    # Never hijack requests asking the bot to generate/send an image, PDF, or file
    media_request_re = re.compile(
        r"\b(image|photo|picture|pic|pdf|document|doc|file|sticker|meme|drawing|art|logo|flyer|poster)\b",
        re.IGNORECASE,
    )
    if media_request_re.search(first_line):
        return False

    # Never hijack self-directed chat ('send me ...', 'send it to me', 'tell me ...', 'message me ...')
    if re.match(r"^(?:send|tell|message)\s+(?:me|myself|us|here)\b", first_line):
        return False
    if re.search(r"\bto\s+(?:me|myself|us|here|admin|nexus-?prime|you)\b(?:\s*[.!?]*)?$", first_line):
        return False

    # For 'send ...', require at least one clear 'to <recipient>' target clause (not just 'to me' / 'to buy')
    if first_line.startswith("send "):
        non_targets = {
            "me", "myself", "us", "here", "admin", "you", "udo", "bot", "buy", "sell", "get",
            "do", "make", "check", "see", "know", "eat", "sleep", "go", "come", "play", "help",
            "give", "take", "show", "tell", "send", "ask", "pay", "transfer",
        }
        to_targets = re.findall(r"\bto\s+([a-z0-9+@][a-z0-9._+-]*)", first_line)
        if not any(t not in non_targets for t in to_targets):
            return False

    return True


def _is_token_report_command(text: str) -> bool:
    low = re.sub(r"\s+", " ", str(text or "").strip().lower())
    if not low:
        return False
    triggers = (
        "udo tokens",
        "udo token",
        "udo usage",
        "token report",
        "token usage",
        "token pdf",
        "tokens pdf",
        "send token pdf",
        "send tokens pdf",
    )
    return any(t in low for t in triggers)


def _parse_ai_news_command(text: str):
    """Returns dict {scope, mode, include_links} if text is an AI News admin command, else None."""
    low = re.sub(r"\s+", " ", str(text or "").strip().lower())
    if not low or len(low) > 64:
        return None
    clean = re.sub(r"[^a-z0-9\s]", "", low).strip()
    exact_or_prefix = (
        "udo ai news",
        "udo news",
        "ai news",
        "send ai news",
        "ai news brief",
        "google ai news",
    )
    if not any(clean == t or clean.startswith(t + " ") for t in exact_or_prefix):
        return None
    words = set(clean.split())
    scope = "all_ai" if "all" in words else ("google_ai" if ("google" in words or "gemini" in words) else "")
    mode = "raw_rss" if ("raw" in words or "zeroai" in words or "headlines" in words) else ""
    include_links = False if ("nolinks" in words or "nolink" in words) else None
    return {"scope": scope, "mode": mode, "include_links": include_links}


def _parse_research_command(text: str):
    """
    Parses owner/admin `/research <topic>` or `udo research <topic>` commands.
    Returns stripped topic string ("" if command matched with no topic), or None otherwise.
    """
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    for prefix in ("/deepresearch", "/research", "udo deep research", "udo deepresearch", "udo research"):
        if low == prefix:
            return ""
        if low.startswith(prefix):
            rest = raw[len(prefix):]
            if rest[:1] in (" ", "\t", "\n", ":"):
                return rest.lstrip(" \t\n:").strip()
    return None


def _create_token_usage_pdf(title: str = "Project Udo Token Usage Audit", limit_recent: int = 50):
    """Generates a fresh Token Usage Audit PDF and returns (pdf_path_or_None, caption, summary_dict)."""
    summary = db.get_token_usage_summary(limit_recent=limit_recent)
    t = summary.get("today") or {}
    a = summary.get("all_time") or {}
    vid_calls_t = int(t.get('video_calls', 0) or 0)
    vid_tok_t = int(t.get('video_tokens', 0) or 0) or int(t.get('video_analysis_total_tokens', 0) or 0)
    vid_part = f" | Vid {vid_tok_t:,} ({vid_calls_t}x)" if vid_calls_t > 0 else ""
    caption = (
        f"📊 *Token Usage Audit PDF* ({summary.get('generated_at_wat', '')})\n"
        f"• *Today:* Img {t.get('image_tokens', 0):,} ({t.get('image_calls', 0)}x) | "
        f"Audio {t.get('audio_tokens', 0):,} ({t.get('audio_calls', 0)}x){vid_part} | "
        f"Total *{t.get('total_tokens', 0):,}*\n"
        f"• *All-Time:* {a.get('total_tokens', 0):,} tokens across {a.get('calls', 0):,} AI calls"
    )
    pdf_path = None
    try:
        from pdf_generator import PDFGenerator
        body = db.build_token_usage_report_text(limit_recent=limit_recent)
        pdf_path = PDFGenerator().create_pdf(title, body)
    except Exception as pdf_err:
        print(f"   ⚠️ [Tokens PDF] Failed to generate PDF: {pdf_err}")
        pdf_path = None
    return pdf_path, caption, summary


def _format_inbound_media_info(m: dict) -> str:
    """Formats crisp media size/duration metadata for token telemetry & Admin report cards."""
    if not isinstance(m, dict):
        return ""
    m_type = str(m.get("media_type") or "").lower()
    m_sec = int(m.get("media_seconds") or 0)
    m_bytes = int(m.get("media_bytes") or 0)
    audio_path = m.get("audio_path")
    image_data = m.get("image_data")

    if audio_path or m_type == "audio":
        if m_bytes <= 0 and audio_path and os.path.exists(audio_path):
            try:
                m_bytes = os.path.getsize(audio_path)
            except Exception:
                m_bytes = 0
        parts = []
        if m_sec > 0:
            parts.append(f"{m_sec}s VN")
        else:
            parts.append("Voice Note")
        if m_bytes > 0:
            parts.append(f"{m_bytes / 1024.0:.1f} KB")
        return " · ".join(parts)

    if m_type == "video" or m.get("video_path"):
        parts = []
        lbl = "GIF" if m.get("media_is_animated") else "Video"
        parts.append(f"{m_sec}s {lbl}" if m_sec > 0 else lbl)
        if m_bytes >= 1024 * 1024:
            parts.append(f"{m_bytes / (1024.0 * 1024.0):.2f} MB")
        elif m_bytes > 0:
            parts.append(f"{m_bytes / 1024.0:.1f} KB")
        return " · ".join(parts)

    if m_type == "sticker":
        parts = ["Animated Sticker" if m.get("media_is_animated") else "Sticker"]
        if m_bytes > 0:
            parts.append(f"{m_bytes / 1024.0:.1f} KB")
        return " · ".join(parts)

    if image_data is not None or m_type == "image":
        parts = ["Image"]
        try:
            imgs = [x for x in (image_data if isinstance(image_data, list) else [image_data]) if x is not None]
            if len(imgs) == 1 and hasattr(imgs[0], "size"):
                w, h = imgs[0].size
                parts.append(f"{w}x{h}")
            elif len(imgs) > 1:
                parts = [f"{len(imgs)} Images"]
        except Exception:
            pass
        if m_bytes > 0:
            parts.append(f"{m_bytes / 1024.0:.1f} KB")
        return " · ".join(parts)

    return ""


def _get_or_create_automation_key(rotate: bool = False) -> tuple:
    """
    Returns (api_key: str, env_locked: bool) for external automation webhooks
    (POST /api/admin/notify and POST /api/send). Uses UDO_AUTOMATION_KEY env var if set,
    otherwise auto-generates and persists a secure key in SQLite bot_state.
    """
    env_key = str(os.getenv("UDO_AUTOMATION_KEY") or "").strip()
    if env_key:
        return env_key, True
    if not rotate:
        existing = str(db.get_state("automation_api_key", "") or "").strip()
        if existing:
            return existing, False
    new_key = "udo_auto_" + secrets.token_urlsafe(24)
    db.set_state("automation_api_key", new_key)
    return new_key, False


def _send_automation_whatsapp(
    bot,
    processor,
    target: str = "Nexus-prime",
    message: str = "",
    title: str = "",
    as_pdf: bool = False,
    pdf_title: str = "",
    pdf_content: str = "",
):
    """
    Delivers an automation text briefing or PDF directly to Admin ('Nexus-prime')
    or any specified WhatsApp target without disturbing active chats.
    Returns (http_status: int, resp_dict: dict).
    """
    clean_target = str(target or "").strip() or "Nexus-prime"
    clean_msg = str(message or "").strip()
    clean_title = str(title or "").strip()
    clean_pdf_content = str(pdf_content or "").strip()
    clean_pdf_title = str(pdf_title or clean_title or "Automation Report").strip()

    if not clean_msg and not clean_pdf_content:
        return 400, {"ok": False, "error": "Provide 'message' (or 'pdf_content') in the JSON body."}

    if clean_title and clean_msg and not clean_msg.startswith("*"):
        final_text = f"*{clean_title}*\n\n{clean_msg}"
    else:
        final_text = clean_msg or f"*{clean_title}*"

    worker_st = bot.get_status() or {}
    if not worker_st.get("connected"):
        return 503, {"ok": False, "error": "WhatsApp worker is not connected right now."}

    want_pdf = bool(as_pdf or clean_pdf_content)
    pdf_path = None
    if want_pdf:
        try:
            from pdf_generator import PDFGenerator
            body_for_pdf = clean_pdf_content or clean_msg
            pdf_path = PDFGenerator().create_pdf(clean_pdf_title, body_for_pdf)
        except Exception as pdf_err:
            return 500, {"ok": False, "error": f"Failed to generate PDF: {pdf_err}"}

    with processor._process_lock:
        prev_jid = getattr(bot, "current_jid", "")
        prev_contact = getattr(bot, "current_contact", "")
        prev_msg_id = getattr(bot, "current_msg_id", "")
        try:
            if not bot.search_and_open_chat(clean_target):
                return 404, {"ok": False, "error": f"Could not resolve WhatsApp target '{clean_target}'."}

            is_grp = str(getattr(bot, "current_jid", "") or "").endswith("@g.us")
            if want_pdf and pdf_path and os.path.exists(pdf_path):
                caption = final_text[:950] if clean_msg else clean_pdf_title
                sent = bool(
                    bot.media_handler.send_attachment(
                        pdf_path,
                        caption=caption,
                        as_document=True,
                    )
                )
            else:
                sent = bool(bot.send_msg(final_text, typing_time=0.0, is_group=is_grp))

            if not sent:
                return 502, {"ok": False, "error": f"WhatsApp delivery failed for '{clean_target}'."}

            try:
                from data_managers import HistoryManager
                HistoryManager().save_chat(bot.current_contact or clean_target, "Me", final_text[:600])
            except Exception:
                pass

            preview = (clean_pdf_title if want_pdf else final_text).replace("\n", " ")[:120]
            record_activity("out", f"Automation -> {clean_target}", preview)
            return 200, {
                "ok": True,
                "sent": True,
                "target": clean_target,
                "pdf": os.path.basename(pdf_path) if (want_pdf and pdf_path) else "",
                "chars": len(final_text),
            }
        finally:
            bot.current_jid = prev_jid
            bot.current_contact = prev_contact
            bot.current_msg_id = prev_msg_id


class UdoBaileysProcessor:
    """Collects per-chat bursts, waits while user types, applies HumanPacer, and runs Udo's pipeline."""

    def __init__(self, bot: BaileysBot, brain: AIBrain, pacer: HumanPacer):
        self.bot = bot
        self.brain = brain
        self.pacer = pacer
        self._lock = threading.Lock()
        self._process_lock = threading.Lock()
        self._processing_started_at = 0.0
        self._processing_chat = ""
        self._buffers = {}
        self._timers = {}
        self._typing_waits = {}
        self._last_owner_reply_at = {}       # lookup key -> epoch seconds
        self._manual_takeover_until = {}     # lookup key -> epoch seconds
        self._recent_group_msgs = {}         # group jid -> list of recent {id, sender, text, raw_text, ts}
        self._group_msg_seq = {}             # group jid -> monotonic inbound sequence number
        self._dm_msg_seq = {}                # dm jid -> monotonic inbound sequence number
        self._superseded_dm_prefix = {}      # dm jid -> (text, ts) carried forward when newer DM arrives mid-think
        self._watchdog_checked = {}          # bot_reply id -> last callout watchdog check epoch
        self._boot_epoch = time.time()
        self._logged_activity_ids = deque(maxlen=400)
        self._logged_activity_set = set()
        self.dm_burst_window = float(getattr(Config, "BAILEYS_DM_BURST_WAIT", 3.2))
        self.group_burst_window = float(getattr(Config, "BAILEYS_GROUP_BURST_WAIT", 1.2))
        self.owner_takeover_sec = float(getattr(Config, "OWNER_TAKEOVER_COOLDOWN_SEC", 35))
        self.max_typing_wait = 8.0
        self.bot.set_owner_abort_hook(self.owner_replied_since)

        def _on_token_usage(entry: dict):
            try:
                cat = str(entry.get("category") or "")
                img_t = int(entry.get("image_tokens") or 0)
                aud_t = int(entry.get("audio_tokens") or 0)
                if cat in (
                    "image_analysis", "owner_image_analysis",
                    "sticker_analysis", "owner_sticker_analysis",
                    "video_analysis", "owner_video_analysis",
                    "audio_analysis", "owner_audio_analysis",
                ) or img_t > 0 or aud_t > 0:
                    tot = int(entry.get("total_tokens") or 0)
                    mod_str = f"img={img_t:,}" if img_t > 0 else (f"aud={aud_t:,}" if aud_t > 0 else f"prompt={int(entry.get('prompt_tokens') or 0):,}")
                    if "audio" in cat or aud_t > 0:
                        icon = "🎙️"
                    elif "video" in cat:
                        icon = "🎬"
                    elif "sticker" in cat:
                        icon = "🎭"
                    else:
                        icon = "🖼️"
                    chat_lbl = entry.get("chat_name") or entry.get("sender") or "AI Tokens"
                    record_activity(
                        "sys",
                        chat_lbl,
                        f"{icon} Tokens: {tot:,} total ({mod_str}, out={int(entry.get('output_tokens') or 0):,}) via {entry.get('model')}",
                    )
            except Exception:
                pass

        self.brain.on_token_usage = _on_token_usage
        self._seen_revokes = set()
        self._seen_edits = set()
        self._seen_calls = set()
        self._last_call_followup_at = {}
        self._last_summary_check = {}
        self._analyzed_vo_ids = set()

    def _dispatch_view_once_analysis_async(
        self,
        chat_name: str,
        chat_jid: str,
        sender: str,
        msg_id: str,
        vo_file: str,
        vo_inner: str = "",
        vo_ptt: bool = False,
        caption: str = "",
        raw_text: str = "",
        is_group: bool = False,
        is_archived: bool = False,
        media_seconds: int = 0,
    ):
        """
        Analyzes decrypted view-once media (image/video/audio) in the background using ZERO flagship Gemini quota
        (Gemma 4 Vision / Transcribe 1 / Flash-Lite fallback), saves full context into the chat log + RAM caches,
        and delivers ONE Admin alert with the opened media + analysis/transcript attached.
        """
        fp = str(vo_file or "").strip()
        if not fp or not os.path.exists(fp):
            return False
        dedup_key = str(msg_id or "").strip() or os.path.abspath(fp)
        with self._lock:
            if dedup_key in self._analyzed_vo_ids:
                return True
            if len(self._analyzed_vo_ids) > 500:
                self._analyzed_vo_ids.clear()
            self._analyzed_vo_ids.add(dedup_key)

        def _worker():
            kind_lbl = "View Once"
            analysis_txt = ""
            ok = False
            try:
                if hasattr(self.brain, "analyze_view_once_media"):
                    res = self.brain.analyze_view_once_media(
                        file_path=fp,
                        chat_name=chat_name,
                        sender=sender,
                        inner_type=vo_inner,
                        caption=caption,
                        is_group=bool(is_group),
                        is_archived=bool(is_archived),
                        ptt=bool(vo_ptt),
                        media_seconds=int(media_seconds or 0),
                    )
                    if isinstance(res, dict):
                        ok = bool(res.get("ok"))
                        kind_lbl = str(res.get("kind") or "View Once").strip()
                        analysis_txt = str(res.get("analysis") or "").strip()
            except Exception as vo_err:
                print(f"   ⚠️ [View Once Analyze] Error in '{chat_name}': {vo_err}")

            # Trigger daily summary refresh asynchronously only for engaged/active groups (0 AI burn on ignored groups)
            if is_group and ok and self._is_group_ai_enabled(chat_jid, chat_name, is_archived=bool(is_archived))[0]:
                self._maybe_compress_chat_history(chat_name, is_group=True)

            header = (
                f"🔓 *View Once (Archived Group '{chat_name}')*"
                if (is_group and is_archived)
                else (
                    f"🔓 *View Once in '{chat_name}'*"
                    if is_group
                    else f"🔓 *View Once* from *{sender}* ({chat_name})"
                )
            )
            lines = [header]
            if is_group:
                lines.append(f"From: *{sender}*")
            if caption:
                lines.append(f"Caption: \"{caption[:180]}\"")
            if ok and analysis_txt:
                snippet = analysis_txt[:780] + ("…" if len(analysis_txt) > 780 else "")
                lines.append(f"\n🧠 *{kind_lbl}:*\n{snippet}")
            else:
                lines.append("\n✅ *Opened copy delivered here (backed up to self-chat).* _Auto-analysis unavailable right now — swipe-reply *analyze* to retry._")

            if is_group and is_archived:
                lines.append("\n🗄️ _Archived group: analyzed & saved to context (no reply sent)._")
            elif is_group:
                lines.append("\n👆 _Analyzed & saved to chat context (held silently). Reply here to quote-reply._")
            else:
                lines.append("\n👆 _Analyzed & saved to chat context (held unread). Reply normally to answer them._")

            vo_meta = {
                "source_chat": chat_name,
                "source_jid": chat_jid,
                "is_group": bool(is_group),
                "sender": sender or "Someone",
                "source_msg_id": msg_id or "",
                "source_text": str(raw_text or caption or "[View Once]")[:240],
                "media_file": fp,
                "media_type": str(vo_inner or "").strip().lower(),
                "media_as_ptt": bool(vo_ptt),
            }
            AdminNotifier.queue_notification("\n".join(lines), meta=vo_meta)
            self._flush_admin_notifications_safe()
            act_note = (
                f"🔓 View Once analyzed & saved ({kind_lbl}) in {'archived ' if is_archived else ''}{'group' if is_group else 'DM'} from {sender or 'Someone'}"
                if ok
                else f"🔓 View Once captured (analysis pending) from {sender or 'Someone'}"
            )
            record_activity("sys", chat_name, act_note)

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def _is_group_ai_enabled(
        self,
        group_jid: str,
        group_name: str,
        is_restricted: bool = False,
        is_archived: bool = False,
    ):
        """
        Determines whether a group should trigger background AI analysis (daily summaries,
        proactive View Once analysis, etc.). Raw text history is always still saved locally (0 tokens).
        Returns (allowed: bool, reason: str).
        """
        if is_archived:
            return False, "archived"
        if is_restricted:
            return False, "announcement_only"

        gp = db.get_group_engagement(group_jid, group_name) or {}
        mm = str(gp.get("manual_mode") or "auto").strip().lower()
        owner_msgs = int(gp.get("owner_msgs") or 0)

        if mm == "muted":
            return False, "muted"
        if mm == "archived":
            return False, "archived"
        if mm == "mentions_only":
            return False, "mentions_only"
        if mm == "active":
            return True, "manual_active"

        try:
            cr = db.get_contact_rule(name=group_name, jid=group_jid) if hasattr(db, "get_contact_rule") else None
        except Exception:
            cr = None
        if cr:
            cr_mode = str(cr.get("mode") or "").strip().lower()
            if cr_mode in ("muted", "observe_only"):
                return False, f"rule_{cr_mode}"
            if cr_mode == "vip_instant":
                return True, "vip_instant"

        live_settings = Config.get_bot_settings(db=db)
        if not bool(live_settings.get("auto_learn_groups", True)):
            return False, "auto_learn_off"
        if owner_msgs <= 0:
            return False, "zero_engagement"

        score = float(gp.get("learned_score") or 0.0)
        warm = bool(gp.get("warm_recent", False))
        if score < 0.30 and not warm:
            return False, "low_engagement"
        return True, "engaged"

    def _maybe_compress_chat_history(self, chat_name: str, is_group: bool = False):
        if not chat_name or not getattr(self, "brain", None):
            return
        if not hasattr(self.brain, "compress_chat_history"):
            return
        key = f"{'g' if is_group else 'd'}:{str(chat_name).strip().lower()}"
        now = time.time()
        with self._lock:
            last_chk = float(self._last_summary_check.get(key, 0.0))
            if (now - last_chk) < 1800.0:  # Check at most once per 30m; daily WAT guard prevents duplicate summaries
                return
            self._last_summary_check[key] = now
        threading.Thread(
            target=self.brain.compress_chat_history,
            args=(chat_name,),
            kwargs={"is_group": bool(is_group)},
            daemon=True,
        ).start()

    def _flush_admin_notifications_safe(self):
        try:
            with self._process_lock:
                AdminNotifier.process_notifications(self.bot)
        except Exception as err:
            print(f"   ⚠️ [Admin Flush] Note: {err}")

    def handle_message_revoked(self, ev: dict):
        """Catches 'Delete for Everyone' messages and forwards the original text/media straight to Admin."""
        try:
            live_settings = Config.get_bot_settings(db=db)
            if not bool(live_settings.get("anti_delete_enabled", True)):
                return
            msg_id = str(ev.get("msg_id") or "").strip()
            if not msg_id:
                return
            with self._lock:
                if msg_id in self._seen_revokes:
                    return
                self._seen_revokes.add(msg_id)
                if len(self._seen_revokes) > 800:
                    self._seen_revokes = set(list(self._seen_revokes)[-400:])

            is_group = bool(ev.get("is_group"))
            is_restricted = bool(ev.get("is_restricted_group"))
            chat_jid = str(ev.get("chat_jid") or ev.get("raw_chat_jid") or "").strip()
            contact = str(ev.get("contact") or chat_jid or "Unknown").strip()
            sender = str(ev.get("sender") or contact or "Someone").strip()
            orig_text = str(ev.get("original_text") or "").strip()
            media_type = str(ev.get("media_type") or "").strip().lower()
            rec_file = str(ev.get("recovered_file_path") or "").strip()
            media_ptt = bool(ev.get("media_ptt", False))

            # Fallback to SQLite chat_msg_index when deleted message pre-dates worker restart
            if not orig_text and hasattr(db, "get_chat_message_by_id"):
                db_row = db.get_chat_message_by_id(msg_id)
                if db_row:
                    orig_text = str(db_row.get("text") or "").strip()
                    if not contact or contact == chat_jid:
                        contact = db_row.get("chat_name") or contact
                    if not sender or sender in ("Someone", contact):
                        sender = db_row.get("sender") or sender

            # Skip announcement-only / muted groups & muted contacts to keep Admin noise-free
            if is_group:
                if is_restricted:
                    return
                gp = db.get_group_engagement(chat_jid, contact)
                if gp and str(gp.get("manual_mode") or "").lower() == "muted":
                    return
            else:
                if any(a.lower() in sender.lower() for a in getattr(Config, "ADMINS", [])):
                    return
                cr = db.get_contact_rule(name=contact, jid=chat_jid)
                if cr and cr.get("mode") == "muted":
                    return

            if not orig_text and not (rec_file and os.path.exists(rec_file)):
                return

            scope_lbl = "Group" if is_group else "DM"
            wat_now = datetime.now(WAT_TZ).strftime("%I:%M %p WAT")
            body_lines = [
                "🗑️ *Deleted Message Caught!*",
                f"👤 *From:* {sender}",
                f"💬 *Chat:* {contact} ({scope_lbl})",
                f"🕒 *Time:* {wat_now}",
            ]
            if orig_text:
                body_lines.append(f"📝 *Original:* \"{orig_text[:350]}\"")
            if rec_file and os.path.exists(rec_file):
                body_lines.append("📎 *Recovered deleted media attached!* _Swipe-reply *analyze* for full breakdown._")
            elif media_type:
                body_lines.append(f"📎 *Type:* {media_type}")

            meta = {
                "source_chat": contact,
                "source_jid": chat_jid,
                "is_group": is_group,
                "sender": sender,
                "source_msg_id": msg_id,
                "source_text": orig_text[:240],
            }
            if rec_file and os.path.exists(rec_file):
                meta["media_file"] = rec_file
                meta["media_type"] = media_type
                meta["media_as_ptt"] = media_ptt

            record_activity("sys", contact, f"🗑️ Caught deleted msg from {sender}: {(orig_text or media_type)[:90]}")
            AdminNotifier.queue_notification("\n".join(body_lines), meta=meta)
            self._flush_admin_notifications_safe()
        except Exception as err:
            print(f"   ⚠️ [Anti-Delete] Handler note: {err}")

    def handle_message_edited(self, ev: dict):
        """Catches edited WhatsApp messages and alerts Admin with Before -> After."""
        try:
            live_settings = Config.get_bot_settings(db=db)
            if not bool(live_settings.get("anti_edit_enabled", True)):
                return
            msg_id = str(ev.get("msg_id") or "").strip()
            new_text = str(ev.get("new_text") or "").strip()
            if not msg_id or not new_text:
                return
            dedup_key = f"{msg_id}:{new_text}"
            with self._lock:
                if dedup_key in self._seen_edits:
                    return
                self._seen_edits.add(dedup_key)
                if len(self._seen_edits) > 800:
                    self._seen_edits = set(list(self._seen_edits)[-400:])

            is_group = bool(ev.get("is_group"))
            is_restricted = bool(ev.get("is_restricted_group"))
            chat_jid = str(ev.get("chat_jid") or ev.get("raw_chat_jid") or "").strip()
            contact = str(ev.get("contact") or chat_jid or "Unknown").strip()
            sender = str(ev.get("sender") or contact or "Someone").strip()
            old_text = str(ev.get("old_text") or "").strip()

            if not old_text and hasattr(db, "get_chat_message_by_id"):
                db_row = db.get_chat_message_by_id(msg_id)
                if db_row:
                    old_text = str(db_row.get("text") or "").strip()

            if hasattr(db, "update_chat_message_text"):
                db.update_chat_message_text(msg_id, new_text)

            # Skip announcement/muted groups, Admin self-edits, or identical/whitespace-only edits
            if is_group:
                if is_restricted:
                    return
                gp = db.get_group_engagement(chat_jid, contact)
                if gp and str(gp.get("manual_mode") or "").lower() == "muted":
                    return
            else:
                if any(a.lower() in sender.lower() for a in getattr(Config, "ADMINS", [])):
                    return
                cr = db.get_contact_rule(name=contact, jid=chat_jid)
                if cr and cr.get("mode") == "muted":
                    return

            if not old_text or re.sub(r"\s+", " ", old_text.lower()) == re.sub(r"\s+", " ", new_text.lower()):
                return

            scope_lbl = "Group" if is_group else "DM"
            wat_now = datetime.now(WAT_TZ).strftime("%I:%M %p WAT")
            msg_body = (
                f"✏️ *Edited Message Caught!*\n"
                f"👤 *From:* {sender}\n"
                f"💬 *Chat:* {contact} ({scope_lbl}) · {wat_now}\n"
                f"• *Before:* \"{old_text[:240]}\"\n"
                f"• *After:* \"{new_text[:240]}\""
            )
            record_activity("sys", contact, f"✏️ Caught edit from {sender}: '{old_text[:40]}' -> '{new_text[:40]}'")
            AdminNotifier.queue_notification(
                msg_body,
                meta={
                    "source_chat": contact,
                    "source_jid": chat_jid,
                    "is_group": is_group,
                    "sender": sender,
                    "source_msg_id": msg_id,
                    "source_text": new_text[:240],
                },
            )
            self._flush_admin_notifications_safe()
        except Exception as err:
            print(f"   ⚠️ [Anti-Edit] Handler note: {err}")

    def handle_call_event(self, ev: dict):
        """Catches missed/ended WhatsApp voice & video calls, alerts Admin, and optionally sends a natural human follow-up."""
        try:
            live_settings = Config.get_bot_settings(db=db)
            if not bool(live_settings.get("call_guard_enabled", True)):
                return
            call_id = str(ev.get("call_id") or "").strip()
            if not call_id:
                return
            with self._lock:
                if call_id in self._seen_calls:
                    return
                self._seen_calls.add(call_id)
                if len(self._seen_calls) > 400:
                    self._seen_calls = set(list(self._seen_calls)[-200:])

            caller_jid = str(ev.get("caller_jid") or ev.get("raw_caller_jid") or "").strip()
            caller_phone = str(ev.get("caller_phone") or "").strip()
            caller_name = str(ev.get("caller_name") or caller_phone or "Unknown").strip()
            is_video = bool(ev.get("is_video"))
            is_group = bool(ev.get("is_group"))
            chat_name = str(ev.get("chat_name") or caller_name).strip()
            status = str(ev.get("status") or "missed").lower()
            call_kind = "Video Call" if is_video else "Voice Call"
            wat_now = datetime.now(WAT_TZ).strftime("%I:%M %p WAT")
            phone_bit = f" (+{caller_phone})" if caller_phone and caller_phone not in caller_name else ""

            record_activity("sys", chat_name, f"📞 Missed {call_kind.lower()} from {caller_name} ({status})")
            AdminNotifier.queue_notification(
                f"📞 *Missed {call_kind}*\n"
                f"👤 *From:* {caller_name}{phone_bit}\n"
                f"💬 *Chat:* {chat_name} ({'Group' if is_group else 'DM'})\n"
                f"🕒 *Time:* {wat_now}\n\n"
                f"👆 _Reply here to message {caller_name} back._",
                meta={
                    "source_chat": chat_name,
                    "source_jid": caller_jid,
                    "is_group": is_group,
                    "sender": caller_name,
                    "source_msg_id": "",
                    "source_text": f"[Missed {call_kind}]",
                },
            )
            self._flush_admin_notifications_safe()

            # Optional Smart Follow-Up for known 1-on-1 DM contacts (never strangers, never VIP hold/muted/Admin)
            if is_group or not bool(live_settings.get("call_auto_reply_enabled", True)):
                return
            if pause_mode in ("keyboard", "monitor"):
                return
            if any(a.lower() in caller_name.lower() for a in getattr(Config, "ADMINS", [])):
                return
            if any(v.lower() in caller_name.lower() for v in getattr(Config, "DM_VIPS", [])):
                return
            from personalities import is_unknown_sender
            if is_unknown_sender(caller_name) or (caller_phone and caller_name.replace("+", "").strip() == caller_phone):
                return
            cr = db.get_contact_rule(name=caller_name, jid=caller_jid, phone=caller_phone)
            if cr and cr.get("mode") in ("muted", "vip_hold"):
                return

            now_ts = time.time()
            with self._lock:
                last_fu = float(self._last_call_followup_at.get(caller_jid, 0.0))
                if (now_ts - last_fu) < 1800.0:
                    return
                self._last_call_followup_at[caller_jid] = now_ts
                start_dm_seq = int(self._dm_msg_seq.get(caller_jid, 0))
                start_raw_seq = int(self._dm_msg_seq.get(str(ev.get("raw_caller_jid") or ""), 0))

            def _delayed_call_followup():
                try:
                    delay_s = random.uniform(28.0, 36.0)
                    time.sleep(delay_s)
                    if pause_mode in ("keyboard", "monitor"):
                        return
                    cur_settings = Config.get_bot_settings(db=db)
                    if not bool(cur_settings.get("call_auto_reply_enabled", True)):
                        return
                    with self._lock:
                        # Abort if caller already texted or Daniel already replied manually
                        if int(self._dm_msg_seq.get(caller_jid, 0)) > start_dm_seq:
                            return
                        raw_cj = str(ev.get("raw_caller_jid") or "")
                        if raw_cj and int(self._dm_msg_seq.get(raw_cj, 0)) > start_raw_seq:
                            return
                        owner_ts = max(
                            float(self._last_owner_reply_at.get(caller_jid, 0.0)),
                            float(self._last_owner_reply_at.get(raw_cj, 0.0)) if raw_cj else 0.0,
                        )
                        if owner_ts >= now_ts - 30.0:
                            return

                    follow_text = random.choice([
                        "my bad missed your call, whats up",
                        "just saw your missed call, whats good",
                        "sorry missed that, whats up",
                    ])
                    with self._process_lock:
                        ok_send, _, _, _ = self.bot.send_text_to_target(
                            caller_name,
                            follow_text,
                            target_jid=caller_jid,
                            is_group=False,
                        )
                    if ok_send:
                        try:
                            self.brain.history.save_chat(caller_name, "Me", follow_text)
                        except Exception:
                            pass
                        try:
                            db.add_bot_reply(
                                chat_name=caller_name,
                                reply_text=follow_text,
                                chat_jid=caller_jid,
                                is_group=False,
                                sender=caller_name,
                                incoming_text="[Missed Voice/Video Call]",
                                reply_kind="missed_call",
                                reply_reason="Missed call follow-up",
                            )
                        except Exception:
                            pass
                        record_activity("out", caller_name, f"[Call Follow-Up] {follow_text}")
                except Exception as fu_err:
                    print(f"   ⚠️ [Call Follow-Up] Note: {fu_err}")

            threading.Thread(target=_delayed_call_followup, daemon=True).start()
        except Exception as err:
            print(f"   ⚠️ [Call Guard] Handler note: {err}")

    def forward_status_to_admin(self, status_row: dict) -> bool:
        """Forwards a captured WhatsApp status (photo/video/audio/text) to Admin (Nexus-prime)."""
        if not status_row:
            return False
        try:
            sender_name = str(status_row.get("sender_name") or status_row.get("sender_phone") or "Unknown").strip()
            sender_phone = str(status_row.get("sender_phone") or "").strip()
            sender_jid = str(status_row.get("sender_jid") or "").strip()
            mtype = str(status_row.get("media_type") or "text").strip().lower()
            caption = str(status_row.get("caption") or "").strip()
            fp = str(status_row.get("file_path") or "").strip()
            has_file = bool(fp and os.path.exists(fp))
            viewed = bool(status_row.get("viewed_by_bot"))
            mode_badge = "👁️ Viewed" if viewed else "🕶️ Stealth (Unseen)"
            ts_val = float(status_row.get("status_ts") or time.time())
            wat_str = datetime.fromtimestamp(ts_val, WAT_TZ).strftime("%I:%M %p WAT")
            type_label = {"image": "Photo", "video": "Video", "audio": "Audio", "text": "Text"}.get(mtype, "Status")
            phone_bit = f" (+{sender_phone})" if sender_phone and sender_phone not in sender_name else ""

            lines = [
                f"📸 *WHATSAPP STATUS SAVED ({type_label})*",
                f"👤 *From:* {sender_name}{phone_bit}",
                f"🕒 *Posted:* {wat_str} · {mode_badge}",
            ]
            if caption:
                lines.append(f"💬 \"{caption[:500]}\"")
            if has_file and mtype in ("image", "video", "audio"):
                lines.append("\n_Swipe-reply *analyze* for full breakdown (0 tokens until asked)._")
            msg_body = "\n".join(lines)

            meta = {
                "source_chat": sender_name,
                "source_jid": sender_jid,
                "is_group": False,
                "sender": sender_name,
                "source_msg_id": "",
                "source_text": caption[:240] or f"[{type_label} Status]",
            }
            if has_file and mtype in ("image", "video", "audio"):
                meta["media_file"] = fp
                meta["media_type"] = mtype
                if mtype == "audio":
                    meta["media_as_ptt"] = True

            AdminNotifier.queue_notification(msg_body, meta=meta)
            self._flush_admin_notifications_safe()
            if status_row.get("id") and hasattr(db, "mark_whatsapp_status_forwarded"):
                db.mark_whatsapp_status_forwarded(int(status_row["id"]))
            return True
        except Exception as err:
            print(f"   ⚠️ [Status Forward] Error: {err}")
            return False

    def handle_status_captured(self, ev: dict):
        """Persists a captured WhatsApp status from the worker, prunes expired files, and optionally forwards live statuses to Admin."""
        try:
            live_settings = Config.get_bot_settings(db=db)
            if not bool(live_settings.get("status_saver_enabled", False)):
                return
            msg_id = str(ev.get("msg_id") or "").strip()
            if not msg_id:
                return

            saved_row, inserted_new, pruned_files = db.save_whatsapp_status(
                msg_id=msg_id,
                sender_jid=str(ev.get("sender_jid") or ""),
                raw_participant=str(ev.get("raw_participant") or ""),
                sender_phone=str(ev.get("sender_phone") or ""),
                sender_name=str(ev.get("sender_name") or ""),
                media_type=str(ev.get("media_type") or "text"),
                caption=str(ev.get("caption") or ""),
                bg_color=str(ev.get("bg_color") or ""),
                file_path=str(ev.get("file_path") or ""),
                mime_type=str(ev.get("mime_type") or ""),
                file_size=int(ev.get("file_size") or 0),
                duration_sec=int(ev.get("duration_sec") or 0),
                viewed_by_bot=bool(ev.get("viewed_by_bot", False)),
                status_ts=float(ev.get("status_ts") or time.time()),
            )
            # Clean up auto-pruned files from disk
            for pfp in (pruned_files or []):
                try:
                    if pfp and os.path.exists(pfp):
                        os.remove(pfp)
                except Exception:
                    pass

            if not saved_row or not inserted_new:
                return

            sname = saved_row.get("sender_name") or saved_row.get("sender_phone") or "Unknown"
            mtype = saved_row.get("media_type") or "text"
            mode_lbl = "Viewed" if saved_row.get("viewed_by_bot") else "Stealth"
            cap_prev = (saved_row.get("caption") or "")[:60]
            record_activity(
                "sys",
                f"Status · {sname}",
                f"[{mtype.upper()} · {mode_lbl}] {cap_prev}" if cap_prev else f"[{mtype.upper()} · {mode_lbl}] Saved to dashboard",
            )

            # Auto-forward ONLY live statuses when Admin explicitly toggled status_forward_admin ON
            if bool(live_settings.get("status_forward_admin", False)) and bool(ev.get("is_live", True)):
                self.forward_status_to_admin(saved_row)
        except Exception as err:
            print(f"   ⚠️ [Status Saver] Handler note: {err}")

    def record_dashboard_manual_send(self, target_jid: str, is_group: bool = False):
        """Marks a dashboard Send-as-Me reply as an owner manual reply so Udo respects takeover cooldowns."""
        jid = str(target_jid or "").strip()
        if not jid:
            return
        try:
            now_ts = time.time()
            live_settings = Config.get_bot_settings(db=db)
            cd = int(live_settings.get("group_cooldown_sec", 15) if is_group else live_settings.get("dm_cooldown_sec", 35))
            with self._lock:
                for k in self._chat_keys(jid, jid):
                    self._last_owner_reply_at[k] = now_ts
                    if cd > 0:
                        self._manual_takeover_until[k] = max(self._manual_takeover_until.get(k, 0.0), now_ts + cd)
        except Exception:
            pass

    def analyze_alert_media_on_demand(self, alert_row: dict):
        """Runs on-demand unsummarized image/audio/video analysis for an Alerts Vault item (0 tokens until clicked)."""
        if not alert_row:
            return False, "", "", "Alert not found."
        media_fp = str(alert_row.get("media_file") or "").strip()
        if not media_fp or not os.path.exists(media_fp):
            return False, "", "", "No local media file cached for this alert."
        m_type = str(alert_row.get("media_type") or "").strip().lower()
        ext_l = os.path.splitext(media_fp)[1].lower()
        src_chat = str(alert_row.get("source_chat") or "").strip()
        src_sender = str(alert_row.get("sender") or src_chat or "Unknown").strip()
        src_is_grp = bool(alert_row.get("is_group", False))
        src_cap = str(alert_row.get("source_text") or "").strip()

        analysis_text = ""
        analysis_kind = "Visual Analysis"
        self.brain.set_usage_context(
            chat_name=src_chat,
            sender=src_sender,
            is_group=src_is_grp,
            media_info=f"Vault on-demand {m_type or ext_l}",
            is_owner_media=False,
        )
        try:
            if m_type in ("audio", "ptt") or ext_l in (".ogg", ".opus", ".mp3", ".m4a", ".wav"):
                analysis_kind = "Voice Note Transcript"
                res_aud = self.brain.transcribe_and_audit_audio(
                    media_fp, recent_history="", chat_name=src_chat, sender=src_sender
                )
                if isinstance(res_aud, dict):
                    analysis_text = str(res_aud.get("transcript") or res_aud.get("text") or "").strip()
                elif isinstance(res_aud, str):
                    analysis_text = res_aud.strip()
            elif m_type == "video" or ext_l == ".mp4":
                analysis_kind = "Video Analysis"
                res_vid = self.brain.analyze_whatsapp_video(
                    media_fp,
                    chat_name=src_chat,
                    sender=src_sender,
                    caption=src_cap,
                    is_group=src_is_grp,
                )
                if isinstance(res_vid, dict):
                    v_body = str(res_vid.get("analysis") or "").strip()
                    v_tr = str(res_vid.get("transcript") or "").strip()
                    if v_body and v_tr and v_tr.lower() not in v_body.lower():
                        analysis_text = f"{v_body}\n\nAudio Transcript:\n{v_tr}"
                    elif v_body:
                        analysis_text = v_body
                    elif v_tr:
                        analysis_text = f"Audio Transcript:\n{v_tr}"
                    elif res_vid.get("error"):
                        return False, analysis_kind, "", str(res_vid.get("error"))
                elif isinstance(res_vid, str):
                    analysis_text = res_vid.strip()
            else:
                analysis_kind = "Visual Analysis"
                _pil_copy = None
                if ext_l == ".webp" and hasattr(self.brain, "prepare_visual_image"):
                    _pil_copy = self.brain.prepare_visual_image(media_fp, max_frame_side=1024)
                if _pil_copy is None:
                    from PIL import Image as _PILImage
                    with _PILImage.open(media_fp) as _im:
                        _pil_copy = _im.copy()
                analysis_text = str(
                    self.brain.describe_owner_image(_pil_copy, caption=src_cap, chat_name=src_chat) or ""
                ).strip()
        except Exception as ana_err:
            return False, analysis_kind, "", str(ana_err)
        finally:
            self.brain.clear_usage_context()

        if not analysis_text:
            return False, analysis_kind, "", "Could not extract details from that media right now."
        return True, analysis_kind, analysis_text, ""

    def get_newer_group_msg_count(self, group_jid: str, msg_seq: int) -> int:
        gid = str(group_jid or "").strip()
        if not gid or int(msg_seq or 0) <= 0:
            return 0
        with self._lock:
            cur = int(self._group_msg_seq.get(gid, 0))
        return max(0, cur - int(msg_seq))

    def get_newer_dm_msg_count(self, chat_jid: str, msg_seq: int) -> int:
        cid = str(chat_jid or "").strip()
        if not cid or int(msg_seq or 0) <= 0:
            return 0
        with self._lock:
            cur = int(self._dm_msg_seq.get(cid, 0))
        return max(0, cur - int(msg_seq))

    def _record_inbound_activity_once(self, msg_id: str, contact: str, sender_name: str, is_group: bool, text: str, media_seconds: int = 0):
        txt = str(text or "").strip()
        if not txt:
            return
        mid = str(msg_id or "").strip()
        if mid:
            with self._lock:
                if mid in self._logged_activity_set:
                    return
                if len(self._logged_activity_ids) >= 400:
                    oldest = self._logged_activity_ids.popleft()
                    self._logged_activity_set.discard(oldest)
                self._logged_activity_ids.append(mid)
                self._logged_activity_set.add(mid)
        display_txt = txt
        secs = int(media_seconds or 0)
        if secs > 0 and txt == "[Voice Note]":
            display_txt = f"[Voice Note ({secs}s)]"
        label = f"{contact} / {sender_name}" if is_group else contact
        record_activity("in", label, display_txt)

    def _record_recent_group_msg(self, group_jid: str, msg_id: str, sender: str, text: str, raw_text: str = "", ts: float = 0.0):
        gid = str(group_jid or "").strip()
        mid = str(msg_id or "").strip()
        txt = str(text or "").strip()
        if not gid or not mid or not txt:
            return
        entry = {
            "id": mid,
            "sender": str(sender or "Someone").strip(),
            "text": txt,
            "raw_text": str(raw_text or txt).strip(),
            "ts": float(ts or time.time()),
        }
        with self._lock:
            buf = self._recent_group_msgs.setdefault(gid, [])
            buf = [x for x in buf if x.get("id") != mid]
            buf.append(entry)
            self._recent_group_msgs[gid] = buf[-8:]

    def _get_recent_group_candidates(self, group_jid: str, max_age_sec: float = 120.0) -> list:
        gid = str(group_jid or "").strip()
        if not gid:
            return []
        cutoff = time.time() - float(max_age_sec)
        with self._lock:
            buf = list(self._recent_group_msgs.get(gid) or [])
        return [dict(x) for x in reversed(buf) if float(x.get("ts") or 0.0) >= cutoff]

    @staticmethod
    def _has_nickname_mention(text: str) -> bool:
        low = str(text or "").lower()
        return any(
            re.search(rf"(?:@\s*|\b){re.escape(n.lower())}\b", low)
            for n in getattr(Config, "MY_NICKNAMES", [])
            if n
        )

    @staticmethod
    def _is_substantive_group_msg(item: dict) -> bool:
        if (
            item.get("image_data")
            or item.get("document_path")
            or item.get("audio_path")
            or item.get("media_type") in ("audio", "image", "document")
        ):
            return True
        txt = str(item.get("text") or "").strip()
        low = txt.lower()
        if not txt or "[sticker]" in low:
            return False
        alnum = re.sub(r"[^a-z0-9\s]", "", low).strip()
        if not alnum:
            return False
        filler = {"ok", "okay", "k", "kk", "lol", "lmao", "lmaoo", "haha", "hahaha", "seen", "yes", "yeah", "no", "hmm", "ehn", "true", "omo"}
        if alnum in filler:
            return False
        return len(alnum) >= 3

    @staticmethod
    def _chat_keys(chat_jid: str, resolved_chat_jid: str = "") -> list:
        keys = []
        for raw in (chat_jid, resolved_chat_jid):
            s = str(raw or "").strip()
            if not s:
                continue
            if s not in keys:
                keys.append(s)
            if not s.endswith("@g.us") and not s.endswith("@lid"):
                digits = re.sub(r"\D", "", s.split("@")[0].split(":")[0])
                if len(digits) >= 10:
                    pk = f"phone:{digits[-10:]}"
                    if pk not in keys:
                        keys.append(pk)
        return keys

    def is_owner_takeover_active(self, chat_jid: str, resolved_chat_jid: str = "") -> float:
        now = time.time()
        max_rem = 0.0
        with self._lock:
            for k in self._chat_keys(chat_jid, resolved_chat_jid):
                until = self._manual_takeover_until.get(k, 0.0)
                if until > now:
                    max_rem = max(max_rem, until - now)
        return max_rem

    def owner_replied_since(self, chat_jid: str, resolved_chat_jid: str = "", since_ts: float = 0.0) -> bool:
        if since_ts <= 0:
            return False
        with self._lock:
            for k in self._chat_keys(chat_jid, resolved_chat_jid):
                ts = self._last_owner_reply_at.get(k, 0.0)
                if ts >= since_ts:
                    return True
        return False

    def _interruptible_sleep(self, seconds: float, chat_jid: str, resolved_chat_jid: str, since_ts: float) -> bool:
        """Sleeps up to `seconds`, returning False immediately if the owner manually replies."""
        end_at = time.time() + max(0.0, float(seconds or 0.0))
        while time.time() < end_at:
            if self.owner_replied_since(chat_jid, resolved_chat_jid, since_ts):
                return False
            time.sleep(min(0.2, max(0.0, end_at - time.time())))
        return not self.owner_replied_since(chat_jid, resolved_chat_jid, since_ts)

    def handle_owner_reply(self, ev: dict):
        """Called when the owner sends a message manually from their phone in any DM or Group (and on media follow-up)."""
        chat_jid = str(ev.get("chat_jid") or "").strip()
        resolved_chat_jid = str(ev.get("resolved_chat_jid") or chat_jid).strip()
        is_group = bool(ev.get("is_group"))
        raw_contact = str(ev.get("contact") or chat_jid).strip()
        if is_group:
            contact = raw_contact
        else:
            phone_digits = re.sub(r"\D", "", resolved_chat_jid.split("@")[0].split(":")[0])
            contact = _resolve_friendly_identity(self.brain, raw_contact, phone_digits)

        text = str(ev.get("text") or "").strip()
        quote_text = str(ev.get("quote") or "").strip()
        caption = str(ev.get("caption") or "").strip()
        media_filename = str(ev.get("media_filename") or "").strip()
        media_pending = bool(ev.get("media_pending"))
        media_followup = bool(ev.get("media_followup"))
        image_path = str(ev.get("image_path") or "").strip()
        audio_path = str(ev.get("audio_path") or "").strip()
        video_path = str(ev.get("video_path") or "").strip()
        document_path = str(ev.get("document_path") or "").strip()
        ts_epoch = float(ev.get("timestamp_epoch") or time.time())
        ts_str = datetime.fromtimestamp(ts_epoch).strftime("[%d/%m/%y %H:%M]")

        # Follow-up callback after Baileys finishes downloading Daniel's outgoing photo / sticker / video / VN / document
        if media_followup:
            if not contact or not (image_path or audio_path or video_path or document_path):
                if contact and hasattr(self.brain, "finish_owner_media_pending"):
                    self.brain.finish_owner_media_pending(contact)
                return

            owner_media_sec = int(ev.get("media_seconds") or 0)
            owner_media_type = str(ev.get("media_type") or "").strip().lower()
            owner_is_anim = bool(ev.get("media_is_animated"))

            def _analyze_owner_media_bg():
                try:
                    summary = self.brain.analyze_owner_outgoing_media(
                        chat_name=contact,
                        image_path=image_path,
                        audio_path=audio_path,
                        video_path=video_path,
                        document_path=document_path,
                        caption=caption,
                        media_filename=media_filename,
                        quote_text=quote_text,
                        ts_str=ts_str,
                        is_group=is_group,
                        media_seconds=owner_media_sec,
                        media_type=owner_media_type,
                        media_is_animated=owner_is_anim,
                    )
                    if summary:
                        record_activity("sys", contact, summary)
                    with self._process_lock:
                        AdminNotifier.process_notifications(self.bot)
                except Exception as bg_err:
                    print(f"   ⚠️ [Owner Media BG] Analysis failed in '{contact}': {bg_err}")
                    if hasattr(self.brain, "finish_owner_media_pending"):
                        self.brain.finish_owner_media_pending(contact)

            threading.Thread(target=_analyze_owner_media_bg, daemon=True).start()
            return

        now = time.time()
        keys = self._chat_keys(chat_jid, resolved_chat_jid)

        live_settings = Config.get_bot_settings(db=db)
        cooldown_sec = float(
            live_settings.get("group_cooldown_sec", getattr(Config, "GROUP_OWNER_COOLDOWN_SEC", 15))
            if is_group
            else live_settings.get("dm_cooldown_sec", getattr(Config, "OWNER_TAKEOVER_COOLDOWN_SEC", 35))
        )
        cooldown_sec = max(0.0, min(180.0, cooldown_sec))

        with self._lock:
            for k in keys:
                self._last_owner_reply_at[k] = now
                self._manual_takeover_until[k] = (now + cooldown_sec) if cooldown_sec > 0 else 0.0
                self._superseded_dm_prefix.pop(k, None)
            # Always cancel any in-flight buffered inbound messages & pending timer so Udo never replies twice
            for buf_key in list(self._buffers.keys()):
                buf_evs = self._buffers.get(buf_key) or []
                buf_all_keys = set(self._chat_keys(buf_key))
                for bev in buf_evs:
                    buf_all_keys.update(self._chat_keys(bev.get("chat_jid", ""), bev.get("resolved_chat_jid", "")))
                if any(k in buf_all_keys for k in keys):
                    for bk in buf_all_keys:
                        self._last_owner_reply_at[bk] = now
                        self._manual_takeover_until[bk] = (now + cooldown_sec) if cooldown_sec > 0 else 0.0
                        self._superseded_dm_prefix.pop(bk, None)
                    self._buffers.pop(buf_key, None)
                    t = self._timers.pop(buf_key, None)
                    if t:
                        t.cancel()
                    self._typing_waits.pop(buf_key, None)

        if media_pending and contact and hasattr(self.brain, "mark_owner_media_pending"):
            self.brain.mark_owner_media_pending(contact)

        if is_group:
            db.record_group_activity(resolved_chat_jid or chat_jid, contact, is_owner=True, ts=ts_epoch)

        if contact and text:
            try:
                self.brain.history.save_chat(
                    contact,
                    "Me",
                    text,
                    quote=quote_text or None,
                    timestamp=ts_str,
                )
            except Exception as hist_err:
                print(f"   ⚠️ [Manual Reply] Failed to record history for '{contact}': {hist_err}")
            threading.Thread(
                target=maybe_track_commitment,
                kwargs={
                    "db": db,
                    "brain": self.brain,
                    "chat_name": contact,
                    "chat_jid": resolved_chat_jid or chat_jid,
                    "is_group": bool(is_group),
                    "counterparty": contact,
                    "text": text,
                    "source": "owner_manual",
                },
                daemon=True,
            ).start()

        cd_int = int(round(cooldown_sec))
        preview_bit = ""
        if text:
            try:
                _safe_txt = self.brain.history.redact_chat_log_for_stdout(text, max_chars=120)
                if _safe_txt:
                    preview_bit = f"\"{_safe_txt}\" — "
            except Exception:
                preview_bit = ""
        if is_group:
            note = (
                f"{preview_bit}learned casual group & guarded {cd_int}s (no double-reply)"
                if cd_int > 0
                else f"{preview_bit}learned casual group (instant replies ready)"
            )
        else:
            note = (
                f"{preview_bit}bot stepped back {cd_int}s (no double-reply)"
                if cd_int > 0
                else f"{preview_bit}cancelled duplicate reply"
            )
        if not is_group:
            try:
                dm_logic.clear_dm_silent_hold(contact)
            except Exception:
                pass
        print(f"   ✋ [Manual Reply] '{contact}': {note}")
        record_activity("sys", contact, note)

    def handle_owner_location(self, ev: dict):
        """Updates real location from a WhatsApp Location / Live Location pin shared by the owner."""
        lat = ev.get("lat")
        lon = ev.get("lon")
        pin_label = ", ".join([p for p in (str(ev.get("name") or "").strip(), str(ev.get("address") or "").strip()) if p])
        info = Config.set_live_location(
            label=pin_label,
            lat=lat,
            lon=lon,
            source=str(ev.get("source") or "whatsapp_pin"),
            db=db,
        )
        loc_str = info.get("location") or "Unknown"
        print(f"   📍 [Real Location] Updated from WhatsApp Pin -> {loc_str}")
        record_activity("sys", "Location", f"Updated to {loc_str} (WhatsApp GPS Pin)")

        chat_jid = str(ev.get("resolved_chat_jid") or ev.get("chat_jid") or "").strip()
        if chat_jid:
            with self._process_lock:
                self.bot.set_active_chat(chat_jid=chat_jid, contact_name="Nexus-prime")
                self.bot.send_msg(
                    f"📍 Live location updated to: {loc_str}",
                    typing_time=0.0,
                    reply_to_id=str(ev.get("msg_id") or ""),
                    is_group=False,
                )
                self.bot.close_chat()

    def _execute_research_command(
        self,
        topic: str,
        chat_jid: str,
        contact_name: str,
        msg_id: str,
        trigger: str = "whatsapp_cmd",
        already_locked: bool = False,
    ):
        """Runs /research <topic> via Gemini Deep Research (with Antigravity fallback) and sends PDF/text."""
        clean_topic = str(topic or "").strip()
        clean_jid = str(chat_jid or "").strip()
        clean_name = str(contact_name or "Nexus-prime").strip() or "Nexus-prime"
        clean_msg_id = str(msg_id or "").strip()

        def _send_direct(text_body: str):
            if not clean_jid:
                return
            if already_locked:
                self.bot.set_active_chat(chat_jid=clean_jid, contact_name=clean_name)
                self.bot.send_msg(text_body, typing_time=0.0, reply_to_id=clean_msg_id, is_group=False)
                self.bot.close_chat()
            else:
                with self._process_lock:
                    self.bot.set_active_chat(chat_jid=clean_jid, contact_name=clean_name)
                    self.bot.send_msg(text_body, typing_time=0.0, reply_to_id=clean_msg_id, is_group=False)
                    self.bot.close_chat()

        if not clean_topic:
            _send_direct(
                "🔬 Usage: */research <topic>* or *udo research <topic>*\n"
                "Example: _/research latest solid-state battery breakthroughs 2026_"
            )
            return

        _send_direct(
            f"🔬 *Deep Research started* on:\n_{clean_topic}_\n\n"
            "Running autonomous multi-source research now — I'll drop the report here in 1–3 mins."
        )

        def _run_research():
            try:
                report = self.brain.run_deep_research(clean_topic)
                if not report or not str(report).strip():
                    if clean_jid:
                        with self._process_lock:
                            self.bot.set_active_chat(chat_jid=clean_jid, contact_name=clean_name)
                            self.bot.send_msg(
                                f"⚠️ Deep Research couldn't finish on _{clean_topic}_ right now. Try again shortly.",
                                typing_time=0.0,
                                reply_to_id=clean_msg_id,
                                is_group=False,
                            )
                            self.bot.close_chat()
                    return

                clean_report = str(report).strip()
                engine_label = getattr(self.brain, "_last_research_engine", "") or "Gemini Deep Research"
                record_activity("sys", "Deep Research", f"{clean_topic[:60]} ({engine_label})")

                if not clean_jid:
                    return

                if len(clean_report) > 1200:
                    pdf_path = None
                    try:
                        from pdf_generator import PDFGenerator
                        safe_title = re.sub(r"[^a-zA-Z0-9\s\-_]", "", clean_topic)[:60].strip() or "Topic"
                        pdf_path = PDFGenerator().create_pdf(f"Deep Research - {safe_title}", clean_report)
                    except Exception as pdf_err:
                        print(f"   ⚠️ [Deep Research] PDF generation skipped: {pdf_err}")
                        pdf_path = None

                    preview = clean_report[:700].rstrip()
                    if len(clean_report) > 700:
                        preview += "..."
                    caption = f"🔬 *Deep Research: {clean_topic[:100]}*\n_Engine: {engine_label}_\n\n{preview}"

                    with self._process_lock:
                        self.bot.set_active_chat(chat_jid=clean_jid, contact_name=clean_name)
                        sent_pdf = False
                        if pdf_path and os.path.exists(pdf_path):
                            sent_pdf = self.bot.media_handler.send_attachment(
                                pdf_path,
                                caption=caption,
                                reply_to_id=clean_msg_id,
                                as_document=True,
                            )
                        if not sent_pdf:
                            header = f"🔬 *Deep Research: {clean_topic}*\n_Engine: {engine_label}_\n\n"
                            full_msg = header + clean_report
                            for i in range(0, len(full_msg), 3500):
                                self.bot.send_msg(
                                    full_msg[i:i + 3500],
                                    typing_time=0.0,
                                    reply_to_id=clean_msg_id if i == 0 else "",
                                    is_group=False,
                                )
                        self.bot.close_chat()
                else:
                    msg_body = f"🔬 *Deep Research: {clean_topic}*\n_Engine: {engine_label}_\n\n{clean_report}"
                    with self._process_lock:
                        self.bot.set_active_chat(chat_jid=clean_jid, contact_name=clean_name)
                        self.bot.send_msg(msg_body, typing_time=0.0, reply_to_id=clean_msg_id, is_group=False)
                        self.bot.close_chat()
            except Exception as err:
                print(f"   ❌ [Deep Research] Background worker error ({trigger}): {err}")
                if clean_jid:
                    try:
                        with self._process_lock:
                            self.bot.set_active_chat(chat_jid=clean_jid, contact_name=clean_name)
                            self.bot.send_msg(
                                f"⚠️ Deep Research hit an error on _{clean_topic}_: {str(err)[:140]}",
                                typing_time=0.0,
                                reply_to_id=clean_msg_id,
                                is_group=False,
                            )
                            self.bot.close_chat()
                    except Exception:
                        pass

        threading.Thread(target=_run_research, daemon=True).start()

    def handle_owner_command(self, ev: dict):
        """Handles quick 'udo ...' commands sent by the owner in their own Message Yourself chat."""
        text = str(ev.get("text") or "").strip()
        low = text.lower()
        chat_jid = str(ev.get("resolved_chat_jid") or ev.get("chat_jid") or "").strip()
        msg_id = str(ev.get("msg_id") or "")
        reply_text = ""

        if _is_token_report_command(text):
            pdf_path, caption, _ = _create_token_usage_pdf()
            if chat_jid:
                with self._process_lock:
                    self.bot.set_active_chat(chat_jid=chat_jid, contact_name="Nexus-prime")
                    sent = False
                    if pdf_path and os.path.exists(pdf_path):
                        sent = self.bot.media_handler.send_attachment(
                            pdf_path,
                            caption=caption,
                            reply_to_id=msg_id,
                            as_document=True,
                        )
                    if not sent:
                        self.bot.send_msg(
                            caption + "\n\n" + db.build_token_usage_report_text(limit_recent=15)[:2800],
                            typing_time=0.0,
                            reply_to_id=msg_id,
                            is_group=False,
                        )
                    self.bot.close_chat()
                record_activity("sys", "Tokens PDF", "Sent Token Usage Audit PDF to Admin (WhatsApp Cmd)")
            return

        ai_news_cmd = _parse_ai_news_command(text)
        if ai_news_cmd is not None:
            def _run_owner_news(cmd=ai_news_cmd):
                code, resp = send_ai_news_briefing(
                    bot=self.bot,
                    processor=self,
                    db=db,
                    send_fn=_send_automation_whatsapp,
                    scope=cmd.get("scope") or None,
                    mode=cmd.get("mode") or None,
                    include_links=cmd.get("include_links"),
                    target="Nexus-prime",
                    only_new=False,
                    trigger="whatsapp_owner_cmd",
                )
                if code != 200 and chat_jid:
                    with self._process_lock:
                        self.bot.set_active_chat(chat_jid=chat_jid, contact_name="Nexus-prime")
                        self.bot.send_msg(
                            f"⚠️ Could not fetch AI news right now: {resp.get('error') or 'try again shortly.'}",
                            typing_time=0.0,
                            reply_to_id=msg_id,
                            is_group=False,
                        )
                        self.bot.close_chat()
            threading.Thread(target=_run_owner_news, daemon=True).start()
            return

        research_topic = _parse_research_command(text)
        if research_topic is not None:
            self._execute_research_command(
                research_topic,
                chat_jid=chat_jid,
                contact_name="Nexus-prime",
                msg_id=msg_id,
                trigger="whatsapp_owner_cmd",
            )
            return

        summary_cmd = parse_summary_command(text)
        if summary_cmd is not None:
            def _run_owner_summary(cmd=summary_cmd):
                res = generate_group_summary(
                    db=db,
                    brain=self.brain,
                    group_query=cmd.get("group_query") or "",
                    hours=int(cmd.get("hours") or 24),
                )
                out_msg = res.get("text") or "No group messages found for that summary window."
                if chat_jid:
                    with self._process_lock:
                        self.bot.set_active_chat(chat_jid=chat_jid, contact_name="Nexus-prime")
                        self.bot.send_msg(out_msg, typing_time=0.0, reply_to_id=msg_id, is_group=False)
                        self.bot.close_chat()
                record_activity(
                    "sys",
                    "Group Summary",
                    f"Summarized {res.get('group_name') or 'groups'} ({res.get('message_count', 0)} msgs)",
                )
            threading.Thread(target=_run_owner_summary, daemon=True).start()
            return

        promise_cmd = parse_promise_command(text)
        if promise_cmd is not None:
            act = promise_cmd.get("action")
            if act == "list":
                rows = db.list_commitments(status="active", limit=20)
                reply_text = format_promises_list(rows)
            elif act == "add":
                p_txt = promise_cmd.get("text") or ""
                due_at, due_lbl = parse_due_time_wat(p_txt)
                row = db.add_commitment(
                    chat_name="Personal Reminder",
                    promise_text=p_txt,
                    source="owner_cmd",
                    raw_message=text,
                    due_at=due_at,
                    due_label=due_lbl,
                )
                if row:
                    reply_text = f"⏰ *Reminder Saved (#{row['id']})*\n• {row['promise_text']}\n🕒 Due: {row['due_label']}"
                    record_activity("sys", "Reminders", f"Added #{row['id']}: {row['promise_text'][:80]}")
                else:
                    reply_text = "⚠️ Could not save that reminder — try wording it again."
            elif act == "done":
                cid = promise_cmd.get("id")
                ok = db.update_commitment_status(cid, "done")
                reply_text = f"✅ Checked off promise *#{cid}*!" if ok else f"⚠️ Promise *#{cid}* not found."
            elif act == "clear":
                n = db.clear_commitments(only_completed=True)
                reply_text = f"🧹 Cleared {n} completed promise(s)."
            if reply_text and chat_jid:
                with self._process_lock:
                    self.bot.set_active_chat(chat_jid=chat_jid, contact_name="Nexus-prime")
                    self.bot.send_msg(reply_text, typing_time=0.0, reply_to_id=msg_id, is_group=False)
                    self.bot.close_chat()
            return

        if low.startswith("udo i dey "):
            new_loc = text[10:].strip()
            info = Config.set_live_location(label=new_loc, source="whatsapp_cmd", db=db)
            record_activity("sys", "Location", f"Updated to {info['location']} (WhatsApp Cmd)")
            reply_text = f"📍 Location updated to: {info['location']}"
        elif low in ("udo undo", "udo delete", "udo unsend", "udo delete last", "udo undo last"):
            latest = db.get_latest_sent_bot_reply()
            if not latest:
                reply_text = "⚠️ No recent bot reply with a WhatsApp message ID found to delete."
            else:
                ok_d, d_err = self.bot.delete_message(latest.get("chat_jid"), latest.get("sent_msg_id"))
                if ok_d:
                    db.mark_bot_reply_deleted(latest["id"])
                    record_activity("sys", "Undo Reply", f"Deleted in {latest.get('chat_name')}: {(latest.get('reply_text') or '')[:80]}")
                    reply_text = f"🗑️ Deleted my last reply in *{latest.get('chat_name')}*:\n> {(latest.get('reply_text') or '')[:120]}"
                else:
                    reply_text = f"⚠️ Could not delete last reply in *{latest.get('chat_name')}* ({d_err})."
        elif low.startswith("udo edit "):
            new_txt = text[9:].strip()
            latest = db.get_latest_sent_bot_reply()
            if not new_txt:
                reply_text = "✏️ Usage: *udo edit <fixed message>*"
            elif not latest:
                reply_text = "⚠️ No recent bot reply with a WhatsApp message ID found to edit."
            else:
                ok_e, e_err = self.bot.edit_message(latest.get("chat_jid"), latest.get("sent_msg_id"), new_txt)
                if ok_e:
                    db.mark_bot_reply_edited(latest["id"], new_txt)
                    record_activity("sys", "Edit Reply", f"Edited in {latest.get('chat_name')}: {new_txt[:80]}")
                    reply_text = f"✏️ Edited my last reply in *{latest.get('chat_name')}* to:\n> {new_txt[:140]}"
                else:
                    reply_text = (
                        f"⚠️ Could not edit in *{latest.get('chat_name')}* ({e_err}). "
                        "WhatsApp only allows edits within ~15 mins — send *udo undo* to delete it for everyone instead."
                    )
        elif "udo stop running" in low:
            set_pause("pause", "admin")
            reply_text = "I don sleep."
        elif "udo start running" in low or "udo wake up" in low:
            set_pause("resume", "monitor")
            reply_text = "I don wake."

        if reply_text and chat_jid:
            with self._process_lock:
                self.bot.set_active_chat(chat_jid=chat_jid, contact_name="Nexus-prime")
                self.bot.send_msg(reply_text, typing_time=0.0, reply_to_id=msg_id, is_group=False)
                self.bot.close_chat()

    def handle_history_sync(self, items: list):
        """Silently backfills recent pre-boot messages and learns which groups the owner engages in."""
        if not items:
            return
        by_chat = {}
        learned_groups = set()
        for it in items:
            raw_jid = str(it.get("chat_jid") or "")
            is_grp = raw_jid.endswith("@g.us")
            contact = (
                (it.get("contact") or raw_jid)
                if is_grp
                else _resolve_friendly_identity(self.brain, it.get("contact") or "", it.get("sender_phone") or "")
            )
            sender = "Me" if it.get("sender") == "Me" else _resolve_friendly_identity(
                self.brain, it.get("sender") or "", it.get("sender_phone") or ""
            )
            ev_ts = float(it.get("timestamp_epoch") or time.time())
            ts_str = datetime.fromtimestamp(ev_ts).strftime("[%d/%m/%y %H:%M]")
            text = str(it.get("text") or "").strip()
            if is_grp and raw_jid:
                db.record_group_activity(raw_jid, contact, is_owner=(sender == "Me"), ts=ev_ts)
                if sender == "Me":
                    learned_groups.add(contact)
            if not contact or not text:
                continue
            by_chat.setdefault(contact, []).append({"sender": sender, "text": text, "timestamp": ts_str})
            if sender != "Me":
                db.mark_message_processed(sender, ts_str, text)

        for contact, entries in by_chat.items():
            try:
                self.brain.history.backfill_history(contact, entries)
            except Exception:
                pass
        extra = f" · learned {len(learned_groups)} active group(s)" if learned_groups else ""
        print(f"   📚 [History Sync] Silently backfilled {len(items)} recent messages across {len(by_chat)} chats{extra}.")
        record_activity("sys", "History Sync", f"Backfilled {len(items)} recent msgs ({len(by_chat)} chats{extra})")

    def enqueue_inbound(self, ev: dict):
        chat_jid = ev.get("chat_jid") or ""
        if not chat_jid:
            return
        resolved_chat_jid = ev.get("resolved_chat_jid") or chat_jid
        ev["_received_at"] = time.time()
        is_group = bool(ev.get("is_group"))
        raw_text = str(ev.get("text") or "").strip()

        if is_group:
            with self._lock:
                seq = int(self._group_msg_seq.get(chat_jid, 0)) + 1
                self._group_msg_seq[chat_jid] = seq
            ev["_group_seq"] = seq
        else:
            with self._lock:
                dm_seq = int(self._dm_msg_seq.get(chat_jid, 0)) + 1
                self._dm_msg_seq[chat_jid] = dm_seq
            ev["_dm_seq"] = dm_seq

        # Surface incoming messages in Live Activity Feed immediately (never blocked behind Gemini/lock!)
        if raw_text:
            if is_group:
                feed_contact = str(ev.get("contact") or chat_jid).strip()
                feed_sender = _resolve_friendly_identity(
                    self.brain, ev.get("sender") or ev.get("push_name") or "", ev.get("sender_phone") or ""
                )
            else:
                feed_contact = _resolve_friendly_identity(
                    self.brain, ev.get("contact") or ev.get("push_name") or "", ev.get("sender_phone") or ""
                )
                feed_sender = feed_contact
            self._record_inbound_activity_once(
                ev.get("msg_id") or "",
                feed_contact,
                feed_sender,
                is_group,
                raw_text,
                media_seconds=int(ev.get("media_seconds") or 0),
            )

        if is_group:
            db.record_group_activity(
                resolved_chat_jid or chat_jid,
                str(ev.get("contact") or chat_jid).strip(),
                is_owner=False,
                ts=float(ev.get("timestamp_epoch") or time.time()),
            )

        # Short manual-reply cooldown — NEVER blocks direct @mentions/quote-replies OR vip_instant contacts!
        rem_takeover = self.is_owner_takeover_active(chat_jid, resolved_chat_jid)
        if rem_takeover > 0:
            live_settings = Config.get_bot_settings(db=db)
            allow_mention_bypass = bool(live_settings.get("always_reply_mentions", True))
            low_txt = raw_text.lower()
            is_direct_ping = bool(ev.get("mentioned_bot")) or bool(ev.get("is_reply_to_me")) or any(
                re.search(rf"(?:@\s*|\b){re.escape(nick.lower())}\b", low_txt)
                for nick in getattr(Config, "MY_NICKNAMES", [])
            )
            is_vip_instant_bypass = False
            try:
                _cr_cd = db.get_contact_rule(
                    name=str(ev.get("contact") or ev.get("sender") or ""),
                    jid=resolved_chat_jid or chat_jid,
                    phone=str(ev.get("sender_phone") or ""),
                )
                if _cr_cd and _cr_cd.get("mode") == "vip_instant":
                    is_vip_instant_bypass = True
            except Exception:
                pass
            is_arch_ev = is_group and bool(ev.get("is_archived_group"))
            if is_group and not is_arch_ev:
                try:
                    _gp_arch = db.get_group_engagement(resolved_chat_jid or chat_jid, str(ev.get("contact") or chat_jid))
                    if _gp_arch and str(_gp_arch.get("manual_mode") or "").strip().lower() == "archived":
                        is_arch_ev = True
                except Exception:
                    pass
            if not (is_vip_instant_bypass or is_arch_ev or (is_group and allow_mention_bypass and is_direct_ping)):
                contact = ev.get("contact") or chat_jid
                if not is_group:
                    contact = _resolve_friendly_identity(
                        self.brain, ev.get("contact") or ev.get("push_name") or "", ev.get("sender_phone") or ""
                    )
                sender_name = (
                    _resolve_friendly_identity(self.brain, ev.get("sender") or ev.get("push_name") or "", ev.get("sender_phone") or "")
                    if is_group
                    else contact
                )
                ts_str = datetime.fromtimestamp(ev.get("timestamp_epoch") or time.time()).strftime("[%d/%m/%y %H:%M]")
                if raw_text:
                    db.mark_message_processed(sender_name, ts_str, raw_text)
                    if ev.get("msg_id") and hasattr(db, "record_chat_message_id"):
                        db.record_chat_message_id(
                            msg_id=str(ev.get("msg_id") or ""),
                            chat_name=contact,
                            chat_jid=resolved_chat_jid or chat_jid,
                            is_group=is_group,
                            sender=sender_name,
                            text=raw_text,
                            created_at=float(ev.get("timestamp_epoch") or time.time()),
                        )
                    try:
                        self.brain.history.backfill_history(
                            contact,
                            [{"sender": sender_name, "text": raw_text, "timestamp": ts_str}],
                        )
                    except Exception:
                        pass
                    self._record_inbound_activity_once(
                        ev.get("msg_id") or "",
                        contact,
                        sender_name,
                        is_group,
                        raw_text,
                        media_seconds=int(ev.get("media_seconds") or 0),
                    )
                print(f"   ✋ [Manual Cooldown] Stepping back in '{contact}' ({int(rem_takeover)}s left).")
                return
            if not is_arch_ev:
                ev["_bypass_cooldown"] = True
                if pause_mode not in ("keyboard", "monitor"):
                    print(f"   🎯 [Cooldown Bypass] Direct @mention/reply in '{ev.get('contact') or chat_jid}' — letting Udo reply!")
                else:
                    print(f"   ⏸️ [Paused: {pause_mode}] Skipping @mention/reply in '{ev.get('contact') or chat_jid}'.")

        wait_sec = self.group_burst_window if is_group else self.dm_burst_window

        with self._lock:
            self._buffers.setdefault(chat_jid, []).append(ev)
            old_timer = self._timers.get(chat_jid)
            if old_timer:
                old_timer.cancel()
            t = threading.Timer(wait_sec, self._flush_chat, args=(chat_jid,))
            t.daemon = True
            self._timers[chat_jid] = t
            t.start()

    def _flush_chat(self, chat_jid: str):
        with self._lock:
            events = self._buffers.get(chat_jid, [])
            if not events:
                return
            is_group = bool(events[0].get("is_group"))

        if not is_group and self.bot.is_contact_typing(chat_jid):
            now = time.time()
            first_wait = self._typing_waits.get(chat_jid, now)
            self._typing_waits[chat_jid] = first_wait
            if now - first_wait < self.max_typing_wait:
                print(f"   ✍️ [Baileys] Contact is still typing in {chat_jid}, waiting briefly...")
                with self._lock:
                    t = threading.Timer(1.5, self._flush_chat, args=(chat_jid,))
                    t.daemon = True
                    self._timers[chat_jid] = t
                    t.start()
                return

        with self._lock:
            events = self._buffers.pop(chat_jid, [])
            self._timers.pop(chat_jid, None)
            self._typing_waits.pop(chat_jid, None)

        if not events:
            return

        with self._process_lock:
            self._processing_started_at = time.time()
            self._processing_chat = str(events[0].get("contact") or chat_jid)
            try:
                self._process_batch(chat_jid, events)
            except Exception as err:
                print(f"   ⚠️ [Baileys] Batch processing error: {err}")
                traceback.print_exc()
            finally:
                self._processing_started_at = 0.0
                self._processing_chat = ""

    def _process_batch(self, chat_jid: str, events: list):
        first = events[0]
        is_group = bool(first.get("is_group"))
        is_restricted = bool(first.get("is_restricted_group"))
        is_archived = bool(first.get("is_archived_group"))
        resolved_chat_jid = first.get("resolved_chat_jid") or chat_jid
        batch_received_at = min(float(e.get("_received_at") or time.time()) for e in events)

        if is_group:
            contact = first.get("contact") or chat_jid
            if not is_archived:
                try:
                    _gp_arch_b = db.get_group_engagement(resolved_chat_jid or chat_jid, contact)
                    if _gp_arch_b and str(_gp_arch_b.get("manual_mode") or "").strip().lower() == "archived":
                        is_archived = True
                except Exception:
                    pass
        else:
            contact = _resolve_friendly_identity(
                self.brain, first.get("contact") or first.get("push_name") or "", first.get("sender_phone") or ""
            )

        self.bot.remember_chat(contact, resolved_chat_jid)

        stick_target = getattr(Config, "DEBUG_STICK_TO_CHAT", None)
        if stick_target and stick_target.lower() not in contact.lower():
            return

        if contact not in GLOBAL_MESSAGE_CACHE:
            GLOBAL_MESSAGE_CACHE[contact] = set()

        msgs_to_process = []
        history_entries = []
        msg_ids = []

        for ev in events:
            sender_name = (
                _resolve_friendly_identity(self.brain, ev.get("sender") or ev.get("push_name") or "", ev.get("sender_phone") or "")
                if is_group
                else contact
            )
            msg_id = str(ev.get("msg_id") or "")
            raw_orig_text = str(ev.get("text") or "").strip()
            text = raw_orig_text
            ts_epoch = ev.get("timestamp_epoch") or time.time()
            ts_str = datetime.fromtimestamp(ts_epoch).strftime("[%d/%m/%y %H:%M]")
            quote_text = ev.get("quote_text") or None
            is_reply_to_me = bool(ev.get("is_reply_to_me"))
            mentioned_bot = bool(ev.get("mentioned_bot"))

            if is_group and mentioned_bot and Config.MY_NICKNAMES:
                primary_nick = Config.MY_NICKNAMES[0]
                if not self._has_nickname_mention(text):
                    text = f"@{primary_nick} {text}".strip()

            msg_hash = (msg_id, sender_name, text[:50]) if msg_id else (sender_name, ts_str, text[:50])
            if msg_hash in GLOBAL_MESSAGE_CACHE[contact]:
                continue
            dedup_key = f"id:{msg_id}" if msg_id else text
            is_preboot_replay = float(ts_epoch or 0.0) < (self._boot_epoch - 5.0)
            if db.is_message_processed(sender_name, ts_str, dedup_key) or (
                is_preboot_replay and db.is_message_processed(sender_name, ts_str, text)
            ):
                GLOBAL_MESSAGE_CACHE[contact].add(msg_hash)
                continue

            GLOBAL_MESSAGE_CACHE[contact].add(msg_hash)
            db.mark_message_processed(sender_name, ts_str, dedup_key)

            img_path = ev.get("image_path") or ""
            img_obj = _load_pil_image(img_path) if img_path else None
            doc_path = ev.get("document_path") or None
            aud_path = ev.get("audio_path") or None
            vid_path = ev.get("video_path") or None

            item = {
                "id": msg_id,
                "sender": sender_name,
                "timestamp": ts_str,
                "text": text,
                "raw_text": raw_orig_text,
                "quote": quote_text,
                "quoted_msg_id": str(ev.get("quoted_msg_id") or "").strip(),
                "quoted_media_type": str(ev.get("quoted_media_type") or "").strip().lower(),
                "location": ev.get("location"),
                "is_reply_to_me": is_reply_to_me or mentioned_bot,
                "mentioned_bot": mentioned_bot,
                "image_path": img_path,
                "image_data": img_obj,
                "document_path": doc_path,
                "audio_path": aud_path,
                "video_path": vid_path,
                "media_type": str(ev.get("media_type") or "").strip().lower(),
                "media_mime": str(ev.get("media_mime") or "").strip(),
                "media_seconds": int(ev.get("media_seconds") or 0),
                "media_bytes": int(ev.get("media_bytes") or 0),
                "media_filename": str(ev.get("media_filename") or "").strip(),
                "media_is_animated": bool(ev.get("media_is_animated")),
                "view_once_file_path": str(ev.get("view_once_file_path") or "").strip(),
                "view_once_inner_type": str(ev.get("view_once_inner_type") or "").strip().lower(),
                "view_once_ptt": bool(ev.get("view_once_ptt")),
                "ts_epoch": float(ts_epoch or time.time()),
                "received_at": float(ev.get("_received_at") or ts_epoch or time.time()),
                "group_seq": int(ev.get("_group_seq") or 0),
                "dm_seq": int(ev.get("_dm_seq") or 0),
                "element": msg_id,
            }
            msgs_to_process.append(item)
            if msg_id and hasattr(db, "record_chat_message_id"):
                db.record_chat_message_id(
                    msg_id=msg_id,
                    chat_name=contact,
                    chat_jid=resolved_chat_jid or chat_jid,
                    is_group=is_group,
                    sender=sender_name,
                    text=raw_orig_text or text,
                    created_at=float(ts_epoch or time.time()),
                )
            if is_group and msg_id:
                self._record_recent_group_msg(
                    resolved_chat_jid or chat_jid,
                    msg_id,
                    sender_name,
                    text,
                    raw_text=raw_orig_text,
                    ts=ts_epoch,
                )
            if msg_id:
                msg_ids.append(msg_id)
            history_entries.append({
                "sender": sender_name,
                "text": text,
                "quote": quote_text,
                "timestamp": ts_str,
            })
            self._record_inbound_activity_once(
                msg_id,
                contact,
                sender_name,
                is_group,
                text,
                media_seconds=int(ev.get("media_seconds") or 0),
            )

        if not msgs_to_process:
            return

        self.brain.history.backfill_history(contact, history_entries)

        group_ai_ok = True
        group_ai_reason = "dm"
        if is_group:
            group_ai_ok, group_ai_reason = self._is_group_ai_enabled(
                resolved_chat_jid or chat_jid,
                contact,
                is_restricted=bool(is_restricted),
                is_archived=bool(is_archived),
            )
            if group_ai_ok:
                # Summarize engaged/active groups asynchronously (Gemma 4 -> Flash-Lite, 24h DB cooldown, 0 flagship burn)
                self._maybe_compress_chat_history(contact, is_group=True)
            else:
                print(f"   ⏭️ [Group Zero-AI] '{contact}': skipping background analysis ({group_ai_reason}, raw history saved).")

        if is_group and is_archived:
            vo_alerted = False
            for m in msgs_to_process:
                m_txt = str(m.get("text") or "")
                m_low = m_txt.lower()
                m_type = str(m.get("media_type") or "").strip().lower()
                if m_type == "viewonce" or "[view once" in m_low:
                    is_fwd_vo = "[view once forwarded" in m_low
                    vo_file = str(m.get("view_once_file_path") or "").strip()
                    vo_inner = str(m.get("view_once_inner_type") or "").strip().lower()
                    vo_ptt = bool(m.get("view_once_ptt", False))
                    # Archived group = 0 AI: forward the opened copy only (no auto-analysis).
                    status_note = (
                        "✅ *Opened copy forwarded to your WhatsApp self-chat.*"
                        if is_fwd_vo
                        else "⚠️ WhatsApp withheld View Once media on this Web session — open WhatsApp on your phone to view."
                    )
                    vo_meta = {
                        "source_chat": contact,
                        "source_jid": resolved_chat_jid or chat_jid,
                        "is_group": True,
                        "sender": m.get("sender") or "Someone",
                        "source_msg_id": m.get("id") or "",
                        "source_text": str(m.get("raw_text") or m_txt)[:240],
                    }
                    if is_fwd_vo and vo_file:
                        vo_meta["media_file"] = vo_file
                        vo_meta["media_type"] = vo_inner
                        vo_meta["media_as_ptt"] = vo_ptt
                    AdminNotifier.queue_notification(
                        f"{'🔓' if is_fwd_vo else '🙈'} *View Once (Archived Group '{contact}')*\n"
                        f"From: *{m.get('sender') or 'Someone'}*\n"
                        f"Msg: \"{m_txt[:140]}\"\n"
                        f"{status_note}\n\n"
                        f"🗄️ _Archived group: no reply sent._",
                        meta=vo_meta,
                    )
                    record_activity("sys", contact, f"🗄️ View Once captured in archived group from {m.get('sender') or 'Someone'}")
                    vo_alerted = True
            if vo_alerted:
                AdminNotifier.process_notifications(self.bot)
            print(f"   🗄️ Group '{contact}' is archived. Saved chat history (no normal analysis, no replies).")
            return

        # Automatically analyze decrypted view-once media in DMs and engaged/active groups (0 flagship quota;
        # skipped automatically for unengaged/zero-AI/muted/announcement groups).
        if (not is_group) or group_ai_ok:
            for m in msgs_to_process:
                m_txt = str(m.get("text") or "")
                m_low = m_txt.lower()
                m_type = str(m.get("media_type") or "").strip().lower()
                if (m_type == "viewonce" or "[view once" in m_low) and "[view once forwarded" in m_low:
                    vo_file = str(m.get("view_once_file_path") or "").strip()
                    if vo_file:
                        vo_cap = re.sub(r"^\[View Once Forwarded[^\]]*\]\s*", "", m_txt, flags=re.IGNORECASE).strip()
                        if self._dispatch_view_once_analysis_async(
                            chat_name=contact,
                            chat_jid=resolved_chat_jid or chat_jid,
                            sender=m.get("sender") or contact,
                            msg_id=m.get("id") or "",
                            vo_file=vo_file,
                            vo_inner=str(m.get("view_once_inner_type") or "").strip().lower(),
                            vo_ptt=bool(m.get("view_once_ptt", False)),
                            caption=vo_cap,
                            raw_text=str(m.get("raw_text") or m_txt),
                            is_group=is_group,
                            is_archived=False,
                            media_seconds=int(m.get("media_seconds") or 0),
                        ):
                            m["vo_handled_async"] = True

        is_paused_reply = pause_mode in ("keyboard", "monitor")

        # If owner manually replied AFTER this message arrived, always stop (no double-reply!).
        # If only a prior cooldown timer is still ticking, allow direct group @mentions/replies through.
        bypass_cooldown = any(bool(e.get("_bypass_cooldown")) for e in events)
        if (not is_paused_reply) and (
            self.owner_replied_since(chat_jid, resolved_chat_jid, batch_received_at)
            or (not bypass_cooldown and self.is_owner_takeover_active(chat_jid, resolved_chat_jid) > 0)
        ):
            print(f"   ✋ [Manual Takeover] Owner already replied in '{contact}'. Skipping bot reply.")
            return

        is_admin_dm = (not is_group) and any(a.lower() in contact.lower() for a in Config.ADMINS)
        is_vip_hold = (not is_group) and any(v.lower() in contact.lower() for v in getattr(Config, "DM_VIPS", []))
        deferred_read_ids = [] if (is_vip_hold or is_paused_reply or pause_mode == "admin") else list(msg_ids)

        latest = msgs_to_process[-1]
        self.bot.set_active_chat(
            chat_jid=resolved_chat_jid,
            contact_name=contact,
            msg_id=latest.get("id", ""),
            image_path=latest.get("image_path", ""),
            is_restricted=is_restricted,
            pending_read_ids=deferred_read_ids,
            pending_read_jid=chat_jid,
            batch_received_at=batch_received_at,
            extra_jids=[chat_jid, resolved_chat_jid],
        )

        if not pause_mode:
            print(f"\n🔔 [Baileys] {contact} {'(Group)' if is_group else '(DM)'} ({len(msgs_to_process)} msg)")

        if is_group and is_restricted:
            is_academic_group = any(k in contact.lower() for k in ("mct", "faculty", "engineering", "300lvl", "200lvl", "department"))
            if is_academic_group:
                for m in msgs_to_process:
                    txt = m.get("text", "").replace("[Image Attached]", "").strip()
                    if txt and any(k in txt.lower() for k in Config.EVENT_KEYWORDS):
                        AdminNotifier.queue_notification(
                            f"📢 *Academic Alert ({contact})*\nFrom: {m['sender']}\n\"{txt[:200]}\""
                        )
            print(f"   🚫 Group '{contact}' is announcement-only. Logged without replying.")
            AdminNotifier.process_notifications(self.bot)
            return

        # Burst aggregation (distinct chats run independently; same-chat DM bursts merge cleanly)
        if not is_group and len(msgs_to_process) > 1:
            first_msg = msgs_to_process[0].copy()
            first_msg["burst_count"] = len(msgs_to_process)
            combined_texts = []
            def _is_stk_msg(item):
                mt = str(item.get("media_type") or "").lower()
                ip = os.path.basename(str(item.get("image_path") or "")).lower()
                tx = str(item.get("text") or "").strip().lower()
                return mt == "sticker" or ip.startswith("stk_") or tx == "[sticker]"
            has_real_photo_data = False
            has_real_image_tag = any("[image attached]" in str(x.get("text") or "").lower() for x in msgs_to_process)
            if first_msg.get("image_data") and not _is_stk_msg(first_msg):
                has_real_photo_data = True
            for m in msgs_to_process:
                t = m.get("text", "").strip()
                if t:
                    combined_texts.append(t)
                if m.get("location"):
                    first_msg["location"] = m["location"]
                if m.get("image_data"):
                    m_is_stk = _is_stk_msg(m)
                    if not m_is_stk:
                        first_msg["image_data"] = m["image_data"]
                        first_msg["image_path"] = m["image_path"]
                        has_real_photo_data = True
                    elif (not has_real_photo_data) and (not has_real_image_tag):
                        first_msg["image_data"] = m["image_data"]
                        first_msg["image_path"] = m["image_path"]
                if m.get("document_path"):
                    first_msg["document_path"] = m["document_path"]
                if m.get("audio_path"):
                    first_msg["audio_path"] = m["audio_path"]
                if m.get("video_path"):
                    first_msg["video_path"] = m["video_path"]
                if int(m.get("media_seconds") or 0) > 0:
                    first_msg["media_seconds"] = int(m["media_seconds"])
                if int(m.get("media_bytes") or 0) > 0:
                    first_msg["media_bytes"] = int(m["media_bytes"])
                if m.get("media_type"):
                    first_msg["media_type"] = m["media_type"]
                if m.get("media_is_animated"):
                    first_msg["media_is_animated"] = True
                if m.get("view_once_file_path"):
                    first_msg["view_once_file_path"] = m["view_once_file_path"]
                    first_msg["view_once_inner_type"] = m.get("view_once_inner_type") or ""
                    first_msg["view_once_ptt"] = bool(m.get("view_once_ptt"))
                if m.get("vo_handled_async"):
                    first_msg["vo_handled_async"] = True
                if int(m.get("dm_seq") or 0) > int(first_msg.get("dm_seq") or 0):
                    first_msg["dm_seq"] = int(m["dm_seq"])
                if m.get("id"):
                    first_msg["id"] = m["id"]
                    first_msg["element"] = m["id"]
            if has_real_image_tag and not has_real_photo_data and first_msg.get("image_data") and _is_stk_msg(first_msg):
                first_msg["image_data"] = None
                first_msg["image_path"] = ""
            first_msg["text"] = "\n".join(combined_texts)
            msgs_to_process = [first_msg]
            print(f"   📦 Collapsed {first_msg['burst_count']} DM messages into 1 unified prompt.")
        if not is_group and msgs_to_process:
            # If the prior DM from this contact was superseded mid-think by THIS newer message, merge both into one coherent prompt!
            with self._lock:
                carried = self._superseded_dm_prefix.pop(chat_jid, None)
            if carried and (time.time() - float(carried[1] or 0.0)) <= 300.0:
                prev_txt = str(carried[0] or "").strip()
                cur_txt = str(msgs_to_process[0].get("text") or "").strip()
                if prev_txt and prev_txt not in cur_txt:
                    msgs_to_process[0]["text"] = f"{prev_txt}\n{cur_txt}" if cur_txt else prev_txt
                    msgs_to_process[0]["burst_count"] = int(msgs_to_process[0].get("burst_count") or 1) + 1
                    print(f"   🔗 [DM Merge] Combined superseded message with latest DM from '{contact}' into 1 unified reply.")
        elif is_group and len(msgs_to_process) > 1:
            # Prefer latest direct @mention/quote-reply (word-boundary safe), else latest substantive msg
            target_m = None
            for m in reversed(msgs_to_process):
                if m.get("is_reply_to_me") or self._has_nickname_mention(m.get("text", "")):
                    target_m = m
                    break
            if target_m is None:
                for m in reversed(msgs_to_process):
                    if self._is_substantive_group_msg(m):
                        target_m = m
                        break
            chosen_m = target_m or msgs_to_process[-1]
            if chosen_m.get("id"):
                self.bot.current_msg_id = chosen_m["id"]
            msgs_to_process = [chosen_m]

        # --- DEFERRED BLUE TICKS: STAY UNREAD WHILE THINKING, BLUE-TICK + TYPE RIGHT BEFORE SENDING ---
        if not is_vip_hold and not is_paused_reply and pause_mode != "admin":
            n_delay = self.pacer.notice_delay(resolved_chat_jid, is_admin=is_admin_dm)
            print(f"   ⏱️  [HumanPacer] Notice {n_delay:.1f}s (leaving unread until typing starts)")
            if not self._interruptible_sleep(n_delay, chat_jid, resolved_chat_jid, batch_received_at):
                print(f"   ✋ [Manual Takeover] Owner replied during notice delay in '{contact}'. Aborting.")
                self.bot.close_chat()
                return
        self.pacer.record_inbound(resolved_chat_jid)

        # --- ADMIN OVERRIDE COMMANDS & LOCATION PINS (DM ONLY) ---
        if not is_group:
            for m in msgs_to_process:
                is_admin_sender = any(admin.lower() in m["sender"].lower() for admin in Config.ADMINS)
                if not is_admin_sender:
                    continue
                if is_paused_reply:
                    _p_low = str(m.get("text") or "").lower()
                    if "udo start running" in _p_low or "udo wake up" in _p_low:
                        set_pause("resume", "monitor")
                        self.bot.send_msg("I don wake.", reply_to_id=m["id"], is_group=False)
                        return
                    continue
                if m.get("location") and isinstance(m["location"], dict):
                    loc_data = m["location"]
                    pin_label = ", ".join([p for p in (str(loc_data.get("name") or "").strip(), str(loc_data.get("address") or "").strip()) if p])
                    info = Config.set_live_location(
                        label=pin_label,
                        lat=loc_data.get("lat"),
                        lon=loc_data.get("lon"),
                        source="whatsapp_pin",
                        db=db,
                    )
                    record_activity("sys", "Location", f"Updated to {info['location']} (Admin WhatsApp Pin)")
                    self.bot.send_msg(f"📍 Live location updated to: {info['location']}", reply_to_id=m["id"], is_group=False)
                    self.bot.close_chat()
                    return
                msg_text_lower = m["text"].lower()
                if "udo stop running" in msg_text_lower:
                    set_pause("pause", "admin")
                    self.bot.send_msg("I don sleep.", reply_to_id=m["id"], is_group=False)
                    return
                elif "udo start running" in msg_text_lower or "udo wake up" in msg_text_lower:
                    set_pause("resume", "admin")
                    self.bot.send_msg("I don wake.", reply_to_id=m["id"], is_group=False)
                    return
                elif _is_token_report_command(m["text"]):
                    pdf_path, caption, _ = _create_token_usage_pdf()
                    sent = False
                    if pdf_path and os.path.exists(pdf_path):
                        sent = self.bot.media_handler.send_attachment(
                            pdf_path,
                            caption=caption,
                            reply_to_id=m["id"],
                            as_document=True,
                        )
                    if not sent:
                        self.bot.send_msg(
                            caption + "\n\n" + db.build_token_usage_report_text(limit_recent=15)[:2800],
                            reply_to_id=m["id"],
                            is_group=False,
                        )
                    record_activity("sys", "Tokens PDF", f"Sent Token Usage Audit PDF to {contact}")
                    self.bot.close_chat()
                    return
                elif _parse_ai_news_command(m["text"]) is not None:
                    ai_cmd = _parse_ai_news_command(m["text"])
                    target_chat_name = contact or "Nexus-prime"
                    def _run_admin_news(cmd=ai_cmd, tgt=target_chat_name):
                        send_ai_news_briefing(
                            bot=self.bot,
                            processor=self,
                            db=db,
                            send_fn=_send_automation_whatsapp,
                            scope=cmd.get("scope") or None,
                            mode=cmd.get("mode") or None,
                            include_links=cmd.get("include_links"),
                            target=tgt,
                            only_new=False,
                            trigger="whatsapp_admin_cmd",
                        )
                    self.bot.close_chat()
                    threading.Thread(target=_run_admin_news, daemon=True).start()
                    return
                elif _parse_research_command(m["text"]) is not None:
                    res_topic = _parse_research_command(m["text"])
                    self._execute_research_command(
                        res_topic,
                        chat_jid=str(resolved_chat_jid or chat_jid or ""),
                        contact_name=contact or "Nexus-prime",
                        msg_id=str(m.get("id") or ""),
                        trigger="whatsapp_admin_cmd",
                        already_locked=True,
                    )
                    return
                elif _looks_like_admin_forward_command(m["text"]):
                    # If Daniel is replying to a recent Admin Alert (swipe-reply, open-ended 'whatever you want',
                    # or naming someone from a recent group/DM alert without explicitly asking for a private DM or schedule),
                    # let handle_dm handle it so Udo QUOTE-REPLIES the exact original message in that Group or DM!
                    raw_admin_txt = str(m.get("text") or "")
                    low_admin_txt = raw_admin_txt.lower()
                    explicit_sched_or_dm = bool(
                        re.search(r"\b(?:by\s+\d|at\s+\d|tomorrow|tonight|later|in\s+\d+\s*(?:min|hr|hour)|privately|private\s+chat|his\s+dm|her\s+dm|their\s+dm|inbox)\b", low_admin_txt)
                    )
                    is_open_compose = bool(
                        re.search(
                            r"\b(?:whatever\s+you\s+want|what\s+ever\s+you\s+want|anything\s+you\s+want|"
                            r"reply\s+(?:him|her|them)|answer\s+(?:him|her|them)|quote[\s-]?reply|tag\s+(?:his|her|their)\s+message)\b",
                            low_admin_txt,
                        )
                    )
                    has_admin_quote = bool(m.get("quoted_msg_id") or m.get("quote"))
                    matched_recent_alert = None
                    if not explicit_sched_or_dm:
                        matched_recent_alert = db.find_matching_admin_alert(
                            quote_text=m.get("quote") or "",
                            quoted_msg_id=m.get("quoted_msg_id") or "",
                            user_text=raw_admin_txt,
                            max_age_sec=86400,
                        )
                    if has_admin_quote or is_open_compose or matched_recent_alert:
                        print(
                            f"   🔗 [Admin Alert Reply] Routing '{raw_admin_txt[:60]}' to smart DM handler "
                            f"(matched_alert=#{matched_recent_alert['id'] if matched_recent_alert else 'none'}) for exact quote-reply."
                        )
                    else:
                        print(f"   👑 Admin Send Command Detected: {m['text']}")
                        targets, msg_to_send, sch_time = self.brain.parse_admin_command(m["text"])
                        if targets and msg_to_send:
                            valid_targets = []
                            for tgt in targets:
                                # Never bounce outbound send commands back to admin self-chat
                                resolved_jid = self.bot._resolve_target_to_jid(tgt)
                                if resolved_jid and resolved_jid != resolved_chat_jid:
                                    valid_targets.append(tgt)
                            if valid_targets:
                                for tgt in valid_targets:
                                    db.add_scheduled_message(tgt, msg_to_send, sch_time or 0)
                                target_names_str = ", ".join(valid_targets)
                                if sch_time:
                                    time_fmt = datetime.fromtimestamp(sch_time).strftime("%I:%M %p")
                                    self.bot.send_msg(
                                        f"✅ Scheduled to send to {target_names_str} at {time_fmt}.",
                                        reply_to_id=m["id"],
                                        is_group=False,
                                    )
                                else:
                                    self.bot.send_msg(
                                        f"✅ Queued to send immediately to {target_names_str}.",
                                        reply_to_id=m["id"],
                                        is_group=False,
                                    )
                                return
                        # Not a valid third-party forward command — fall through to normal DM chat!
                        print("   💬 Not a third-party forward command; handling as normal DM.")
                elif msg_text_lower.startswith(("save contact ", "add contact ", "update contact ", "save number ")):
                    from bot_utils import resolve_contact_name
                    cmd_text = m["text"]
                    phone_match = re.search(
                        r"(\+?234\s?[789][01]\d[\d\s-]{7,10}|0[789][01]\d[\d\s-]{7,9}|\+?\d[\d\s-]{9,15})",
                        cmd_text,
                    )
                    if phone_match:
                        phone_val = re.sub(r"[\s-]", "", phone_match.group(1))
                        name_cand = re.sub(
                            r"^(?:save\s+contact|add\s+contact|update\s+contact|save\s+number)\s+",
                            "",
                            cmd_text,
                            flags=re.IGNORECASE,
                        )
                        name_cand = (
                            name_cand.replace(phone_match.group(0), "")
                            .replace("for ", "")
                            .replace("as ", "")
                            .replace("to ", "")
                            .strip(" :,-")
                        )
                        resolved_name = resolve_contact_name(name_cand) if name_cand else "Contact"
                        self.brain.data.contacts.save_new_identity(phone_val, resolved_name)
                        append_contact_vcf(self.bot.project_dir, resolved_name, phone_val)
                        self.bot.send_msg(
                            f"✅ Saved contact *{resolved_name}* (`{phone_val}`) & exported to `new_contacts.vcf`.",
                            reply_to_id=m["id"],
                            is_group=False,
                        )
                    else:
                        self.bot.send_msg(
                            "❌ Please provide name and phone number (e.g. save contact Lovely Mum 08012345678)",
                            reply_to_id=m["id"],
                            is_group=False,
                        )
                    return

        # --- SOFT SLEEP (ADMIN PAUSE) ---
        if pause_mode == "admin":
            print(f"   💤 Bot is sleeping. Filtering {len(msgs_to_process)} messages for Admin...")
            for m in msgs_to_process:
                scheduled_event = extract_schedule_events(self.brain, m)
                if scheduled_event:
                    AdminNotifier.queue_notification(
                        f"📅 *Schedule Alert (Sleeping):*\n{scheduled_event}\nFrom: {m['sender']}"
                    )
                is_admin_sender = any(admin.lower() in m["sender"].lower() for admin in Config.ADMINS)
                if not is_admin_sender:
                    is_direct_mention = m.get("is_reply_to_me", False) or any(
                        nick.lower() in m["text"].lower() for nick in Config.MY_NICKNAMES
                    )
                    if not is_group or is_direct_mention:
                        ctx_label = f"Group: {contact}" if is_group else "DM"
                        AdminNotifier.queue_notification(
                            f"💤 *Missed Msg ({ctx_label}):*\nFrom: {m['sender']}\nMsg: {m['text'][:150]}",
                            meta={
                                "source_chat": contact,
                                "source_jid": resolved_chat_jid or chat_jid,
                                "is_group": bool(is_group),
                                "sender": m["sender"],
                                "source_msg_id": m.get("id") or "",
                                "source_text": (m.get("raw_text") or m.get("text") or "")[:240],
                            },
                        )
            AdminNotifier.process_notifications(self.bot)
            return

        # --- PROCESS VIA dm_logic / group_logic ---
        is_target_grp = False
        live_settings = Config.get_bot_settings(db=db)
        group_profile = db.get_group_engagement(resolved_chat_jid or chat_jid, contact) if is_group else None
        total_in_batch = len(msgs_to_process)
        # ONE REPLY PER GROUP BURST (like a human): every message is still analysed, but once Udo has
        # replied to one message in this burst, the rest run analysis-only. Order of consideration:
        # direct pings (tag / quote-reply to Udo) first, then everything else — each newest -> oldest.
        burst_reply_sent = False
        process_order = list(enumerate(msgs_to_process))
        if is_group and total_in_batch > 1:
            def _burst_rank(item):
                _i, _m = item
                _ping = bool(_m.get("is_reply_to_me")) or bool(_m.get("mentioned_bot")) or self._has_nickname_mention(_m.get("text", ""))
                return (0 if _ping else 1, -_i)
            process_order.sort(key=_burst_rank)
        for batch_idx, m in process_order:
            scheduled_event = extract_schedule_events(self.brain, m)
            if scheduled_event:
                trigger_custom_alarm(self.bot, f"📅 Event: {scheduled_event}\nFrom: {m['sender']}")
                AdminNotifier.queue_notification(
                    f"📅 *New Event Scheduled:*\n{scheduled_event}\nAdded by: {m['sender']}"
                )

            quote_info = f" [Replying to: {m['quote'][:30]}...]" if m.get("quote") else ""
            print(f"   💬 {m['sender']}{quote_info}: {m['text']}")

            if (not is_admin_dm) and (not is_paused_reply) and self._maybe_auto_repair_callout(
                m=m,
                contact=contact,
                chat_jid=chat_jid,
                resolved_chat_jid=resolved_chat_jid,
                is_group=bool(is_group),
            ):
                continue

            reply = None
            if is_group:
                # Every message in a burst is analysed (older ones too) — owner policy, no burst skip.
                # After Udo's one reply for this burst, the remaining messages are analysis-only.
                burst_analysis_only = bool(burst_reply_sent)
                if burst_analysis_only:
                    print(f"   🧠 [Burst] Already replied once in this burst — analysing message #{batch_idx + 1}/{total_in_batch} only.")

                recent_candidates = self._get_recent_group_candidates(resolved_chat_jid or chat_jid, max_age_sec=120.0)
                group_media_meta = {
                    "msg_id": m.get("id") or "",
                    "media_type": m.get("media_type") or "",
                    "media_mime": m.get("media_mime") or "",
                    "media_seconds": int(m.get("media_seconds") or 0),
                    "media_bytes": int(m.get("media_bytes") or 0),
                    "media_filename": m.get("media_filename") or "",
                    "quoted_msg_id": m.get("quoted_msg_id") or "",
                    "quoted_media_type": m.get("quoted_media_type") or "",
                    "mentioned_bot": bool(m.get("mentioned_bot")),
                    "view_once_file_path": m.get("view_once_file_path") or "",
                    "view_once_inner_type": m.get("view_once_inner_type") or "",
                    "view_once_ptt": bool(m.get("view_once_ptt")),
                    "vo_handled_async": bool(m.get("vo_handled_async")),
                }

                rec_at = float(m.get("received_at") or time.time())
                ts_ep = float(m.get("ts_epoch") or rec_at)
                delivery_lag = (rec_at - ts_ep) if (rec_at - ts_ep) > 180.0 else 0.0
                msg_seq = int(m.get("group_seq") or 0)

                def _freshness_probe(_rec=rec_at, _lag=delivery_lag, _seq=msg_seq, _jid=chat_jid):
                    age_s = max(0.0, time.time() - _rec) + _lag
                    newer_n = self.get_newer_group_msg_count(_jid, _seq)
                    return age_s, newer_n

                self.brain.set_usage_context(
                    chat_name=contact,
                    sender=m["sender"],
                    is_group=True,
                    media_info=_format_inbound_media_info(m),
                    is_owner_media=False,
                )
                try:
                    reply = group_logic.handle_group(
                        self.bot,
                        self.brain,
                        contact,
                        m["sender"],
                        m["text"],
                        m.get("image_data"),
                        quote_element=m["id"],
                        quote_text=m.get("quote"),
                        is_quote_reply_to_me=m.get("is_reply_to_me", False),
                        is_target_group=is_target_grp,
                        document_path=m.get("document_path"),
                        audio_path=m.get("audio_path"),
                        quote_id=m["id"],
                        engagement_profile=group_profile,
                        bot_settings=live_settings,
                        recent_group_candidates=recent_candidates,
                        raw_quote_text=m.get("raw_text", m["text"]),
                        media_meta=group_media_meta,
                        freshness_probe=_freshness_probe,
                        analysis_only=(is_paused_reply or burst_analysis_only),
                    )
                finally:
                    self.brain.clear_usage_context()
                if reply == "[VIDEO_ADMIN_HOLD]":
                    record_activity("sys", contact, f"🎥 Held group video mention from {m['sender']} silently & notified Admin")
                elif reply == "[VIEWONCE_ADMIN_HOLD]":
                    record_activity("sys", contact, f"🙈 Held group View Once mention from {m['sender']} silently & notified Admin")
                elif reply == "[SILENT_ALARM]":
                    record_activity("sys", contact, f"🚨 Held group request from {m['sender']} unread & notified Admin")
                elif reply == "[PERSONAL_ALARM]":
                    record_activity("sys", contact, f"🚨 Held sensitive group msg from {m['sender']} silently & notified Admin")
                elif reply == "[QUOTE_CLOSER_SKIP]":
                    print("        (Silent - Quote Closer Skipped)")
                elif reply is None or (reply == "[PAUSED_ANALYZED]" and (is_paused_reply or burst_analysis_only)):
                    if reply is None:
                        print("        (Silent - No Trigger)")
                    is_admin_sender = any(admin.lower() in m["sender"].lower() for admin in Config.ADMINS)
                    is_explicit_mention_m = bool(m.get("mentioned_bot")) or self._has_nickname_mention(m.get("text", ""))
                    if not is_admin_sender and is_explicit_mention_m:
                        AdminNotifier.queue_notification(
                            f"📢 *Mentioned in '{contact}' by {m['sender']}*:\n\"{m['text'][:140]}\""
                            + ("\n\n⏸️ _Auto-reply paused (analysis/sync kept active)._" if is_paused_reply else "")
                            + ("\n\n🧠 _Udo already replied once in this burst — held this one for you._" if (burst_analysis_only and not is_paused_reply) else ""),
                            meta={
                                "source_chat": contact,
                                "source_jid": resolved_chat_jid or chat_jid,
                                "is_group": True,
                                "sender": m["sender"],
                                "source_msg_id": m.get("id") or "",
                                "source_text": (m.get("raw_text") or m.get("text") or "")[:240],
                            },
                        )
            else:
                is_question = any(
                    q in m.get("text", "").lower()
                    for q in ("?", "wetin", "how", "why", "who", "where", "when", "what", "describe", "tell me")
                )
                should_quote = (
                    (m.get("burst_count", 1) > 1)
                    or bool(m.get("image_data") or m.get("document_path") or m.get("audio_path") or m.get("video_path"))
                    or is_question
                    or (random.random() < 0.50)
                )
                dm_seq_m = int(m.get("dm_seq") or 0)
                self.brain.set_usage_context(
                    chat_name=contact,
                    sender=m["sender"],
                    is_group=False,
                    media_info=_format_inbound_media_info(m),
                    is_owner_media=False,
                )
                try:
                    reply = dm_logic.handle_dm(
                        self.bot,
                        self.brain,
                        contact,
                        m["sender"],
                        m["text"],
                        m.get("image_data"),
                        quote_element=m["id"],
                        document_path=m.get("document_path"),
                        audio_path=m.get("audio_path"),
                        quote_id=m["id"],
                        quote_text=m.get("quote"),
                        should_quote=should_quote,
                        media_seconds=int(m.get("media_seconds") or 0),
                        newer_dm_probe=lambda _seq=dm_seq_m, _jid=chat_jid: self.get_newer_dm_msg_count(_jid, _seq),
                        quoted_msg_id=m.get("quoted_msg_id") or "",
                        media_is_animated=bool(m.get("media_is_animated")),
                        video_path=m.get("video_path"),
                        media_bytes=int(m.get("media_bytes") or 0),
                        view_once_file_path=m.get("view_once_file_path") or "",
                        view_once_inner_type=m.get("view_once_inner_type") or "",
                        view_once_ptt=bool(m.get("view_once_ptt")),
                        vo_handled_async=bool(m.get("vo_handled_async")),
                        analysis_only=is_paused_reply,
                    )
                finally:
                    self.brain.clear_usage_context()
                if reply == "[SUPERSEDED_BY_NEWER_DM]":
                    with self._lock:
                        self._superseded_dm_prefix[chat_jid] = (m.get("text") or "", time.time())
                    record_activity("sys", contact, "🔗 Newer DM arrived mid-think — merging into 1 clean reply")
                elif reply == "[CLOSER_SILENT]":
                    print("        (Silent - Benign DM Closer)")
                elif reply == "[FESTIVE_SILENT]":
                    print("        (Silent - Festive/Holiday Wish Ignored)")
                elif reply == "[Sticker Held Silent]":
                    print("        (Silent - Sticker Held After Unanswered DM)")
                elif reply == "[FINANCIAL_MANUAL_HOLD]":
                    record_activity("sys", contact, "💰 Held financial/account message unread for manual reply")
                elif reply == "[VIDEO_ADMIN_HOLD]":
                    record_activity("sys", contact, "🎥 Held video silently unread (no excuse) & notified Admin")
                elif reply == "[VIEWONCE_ADMIN_HOLD]":
                    record_activity("sys", contact, "🙈 Held View Once silently unread (no excuse) & notified Admin")
                elif reply == "[SILENT_ALARM]":
                    record_activity("sys", contact, "🚨 Held sensitive/financial DM unread for manual reply")
                elif reply is None and not Config.ALL_KEYS:
                    record_activity("sys", "AI Brain", "Reply skipped — add Gemini API key(s) in the API Keys tab")
                elif reply is None and getattr(self.brain, "last_error", ""):
                    record_activity("sys", "AI Brain", f"Reply failed: {self.brain.last_error[:180]}")

            if is_group and reply:
                _r = str(reply)
                if (not _r.startswith("[")) or _r.startswith("[PDF Sent:") or _r == "[OWNER_MANUAL_REPLY]":
                    burst_reply_sent = True

            if reply and not str(reply).startswith(("[", "VOICENOTE::", "VIDEO::", "VIEWONCE::")):
                self.brain.history.backfill_history(
                    contact,
                    [{"sender": "Me", "text": str(reply), "timestamp": datetime.now().strftime("[%d/%m/%y %H:%M]")}],
                )

            # Record ONLY genuine autonomous Udo replies to other people/groups (never admin self-chat, holds, or owner manual sends)
            if reply and not is_admin_dm:
                r_str = str(reply).strip()
                logged_reply_text = ""
                logged_kind = "text"
                if not r_str.startswith(("[", "VOICENOTE::", "VIDEO::", "VIEWONCE::")):
                    logged_reply_text = r_str
                    if m.get("audio_path"):
                        logged_kind = "voice_note"
                    elif m.get("video_path"):
                        logged_kind = "video"
                    elif "[Sticker]" in str(m.get("text") or ""):
                        logged_kind = "sticker"
                    elif m.get("image_data") is not None:
                        logged_kind = "image"
                    elif m.get("document_path"):
                        logged_kind = "document"
                elif r_str.startswith("[PDF Sent:"):
                    logged_reply_text = r_str
                    logged_kind = "pdf"
                elif r_str.startswith("[Reaction Sent:"):
                    logged_reply_text = r_str
                    logged_kind = "reaction"
                elif r_str.startswith("VOICENOTE::"):
                    logged_reply_text = "(Sent voice note busy/fallback reply)"
                    logged_kind = "voice_note"
                elif r_str == "[Document Notified]":
                    logged_reply_text = "(Sent document fallback reply)"
                    logged_kind = "document"

                if logged_reply_text:
                    in_preview = str(m.get("raw_text") or m.get("text") or "").strip()
                    if m.get("audio_path"):
                        try:
                            cached_vn = self.brain.get_last_audio_cached(contact)
                            vn_tr = str((cached_vn or {}).get("transcript") or "").strip()
                            if vn_tr:
                                in_preview = f'🎙️ "{vn_tr[:500]}"'
                        except Exception:
                            pass
                    try:
                        sent_id_now = (str(getattr(self.bot, "last_sent_msg_id", "") or "") if logged_kind == "text" else "")
                        target_jid_now = resolved_chat_jid or chat_jid
                        quote_snip_now = str(m.get("quote") or "").strip().replace("\n", " ")[:240]
                        if logged_kind == "pdf":
                            reason_now = "Generated & sent PDF"
                        elif logged_kind == "reaction":
                            reason_now = "Emoji reaction"
                        elif is_group:
                            if m.get("is_reply_to_me"):
                                reason_now = "Quoted Udo's message"
                            elif m.get("mentioned_bot") or self._has_nickname_mention(m.get("text", "")):
                                reason_now = "Tagged / @mentioned"
                            elif m.get("audio_path"):
                                reason_now = "Group voice note"
                            elif m.get("image_data") is not None:
                                reason_now = "Group image reply"
                            elif m.get("video_path"):
                                reason_now = "Group video reply"
                            elif "[Sticker]" in str(m.get("text") or ""):
                                reason_now = "Group sticker reply"
                            else:
                                reason_now = "Organic group banter"
                        else:
                            if m.get("audio_path"):
                                reason_now = "Voice note reply"
                            elif m.get("video_path"):
                                reason_now = "Video reply"
                            elif m.get("image_data") is not None:
                                reason_now = "Image / screenshot reply"
                            elif "[Sticker]" in str(m.get("text") or ""):
                                reason_now = "Sticker reply"
                            elif m.get("document_path"):
                                reason_now = "Document reply"
                            elif quote_snip_now:
                                reason_now = "Quoted message reply"
                            else:
                                reason_now = "DM auto-reply"
                        rid = db.add_bot_reply(
                            chat_name=contact,
                            reply_text=logged_reply_text,
                            chat_jid=target_jid_now,
                            is_group=bool(is_group),
                            sender=m.get("sender") or contact,
                            incoming_msg_id=str(m.get("id") or ""),
                            incoming_text=in_preview[:600],
                            reply_kind=logged_kind,
                            sent_msg_id=sent_id_now,
                            reply_reason=reason_now,
                            quote_text=quote_snip_now,
                        )
                        repaired_action = ""
                        if logged_kind == "text" and sent_id_now:
                            repaired_action = self._maybe_post_send_rogue_repair(
                                reply_id=rid,
                                chat_name=contact,
                                chat_jid=target_jid_now,
                                is_group=bool(is_group),
                                sender=m.get("sender") or contact,
                                sent_msg_id=sent_id_now,
                                sent_text=logged_reply_text,
                                incoming_text=in_preview,
                                incoming_msg_id=str(m.get("id") or ""),
                            )
                        if logged_kind == "text" and repaired_action != "deleted":
                            threading.Thread(
                                target=maybe_track_commitment,
                                kwargs={
                                    "db": db,
                                    "brain": self.brain,
                                    "chat_name": contact,
                                    "chat_jid": target_jid_now,
                                    "is_group": bool(is_group),
                                    "counterparty": m.get("sender") or contact,
                                    "text": logged_reply_text,
                                    "source": "bot_reply",
                                },
                                daemon=True,
                            ).start()
                    except Exception as br_err:
                        print(f"   ⚠️ [Bot Replies Log] Note: {br_err}")

            check_for_alarms(reply, m["sender"], m["text"], self.bot)

        AdminNotifier.process_notifications(self.bot)

        self.bot.close_chat()

    def _maybe_post_send_rogue_repair(
        self,
        reply_id,
        chat_name: str,
        chat_jid: str,
        is_group: bool,
        sender: str,
        sent_msg_id: str,
        sent_text: str,
        incoming_text: str = "",
        incoming_msg_id: str = "",
    ) -> str:
        """
        Post-send safety net (<1s): if a hard-rogue signature somehow slipped past pre-send guards,
        auto-edit in place if stripping leaked tags salvages clean text, otherwise auto-unsend immediately.
        Returns '', 'edited', or 'deleted'.
        """
        bad, reason = detect_hard_rogue_output(
            sent_text,
            user_message=incoming_text,
            allow_code_terms=("```" in str(sent_text or "")),
        )
        if not bad:
            return ""

        salvaged = strip_leaked_internal_tags(sent_text)
        salvaged_clean = bool(
            salvaged
            and salvaged != str(sent_text or "").strip()
            and not detect_hard_rogue_output(
                salvaged,
                user_message=incoming_text,
                allow_code_terms=("```" in salvaged),
            )[0]
        )
        if salvaged_clean:
            ok_e, e_err = self.bot.edit_message(chat_jid, sent_msg_id, salvaged)
            if ok_e:
                if reply_id:
                    db.mark_bot_reply_edited(reply_id, salvaged)
                record_activity("sys", f"Auto-Edit -> {chat_name}", f"{reason} | Fixed to: {salvaged[:90]}")
                AdminNotifier.queue_notification(
                    f"🛡️ *Auto-Edited Rogue Reply* in *{chat_name}*\n"
                    f"Reason: `{reason}`\nBefore: {str(sent_text)[:100]}\nAfter: {salvaged[:100]}",
                    meta={
                        "source_chat": chat_name,
                        "source_jid": chat_jid,
                        "is_group": bool(is_group),
                        "sender": sender,
                        "source_msg_id": incoming_msg_id,
                        "source_text": str(incoming_text or "")[:240],
                    },
                )
                print(f"   ✏️ [Rogue Guard] Post-send AUTO-EDITED reply #{reply_id} in '{chat_name}' ({reason})")
                return "edited"
            print(f"   ⚠️ [Rogue Guard] Post-send auto-edit failed ({e_err}); escalating to auto-delete...")

        ok_d, d_err = self.bot.delete_message(chat_jid, sent_msg_id)
        if ok_d:
            if reply_id:
                db.mark_bot_reply_deleted(reply_id, auto=True, reason=f"Auto-Unsent ({reason})")
            record_activity("sys", f"Auto-Undo -> {chat_name}", f"{reason} | Removed: {str(sent_text)[:90]}")
            AdminNotifier.queue_notification(
                f"🛡️ *Auto-Deleted Rogue Reply* in *{chat_name}*\n"
                f"Reason: `{reason}`\nRemoved: {str(sent_text)[:140]}",
                meta={
                    "source_chat": chat_name,
                    "source_jid": chat_jid,
                    "is_group": bool(is_group),
                    "sender": sender,
                    "source_msg_id": incoming_msg_id,
                    "source_text": str(incoming_text or "")[:240],
                },
            )
            print(f"   🗑️ [Rogue Guard] Post-send AUTO-DELETED reply #{reply_id} in '{chat_name}' ({reason})")
            return "deleted"
        print(f"   ⚠️ [Rogue Guard] Post-send auto-delete failed in '{chat_name}': {d_err}")
        return ""

    def _maybe_auto_repair_callout(
        self,
        m: dict,
        contact: str,
        chat_jid: str,
        resolved_chat_jid: str,
        is_group: bool,
    ) -> bool:
        """
        Autonomous Layer 2 watchdog: detects contacts calling out a glitch, AI leak, or
        wrong-target reply right after a recent Udo message (even before closer skipping),
        verifies via deterministic guard (0 calls) or free Gemini Decision 2/1 lane, and
        auto-unsends if confirmed rogue. Returns True when a rogue reply was auto-deleted
        (caller skips replying back/arguing).
        """
        sender = str(m.get("sender") or contact)
        if any(a.lower() in sender.lower() for a in Config.ADMINS):
            return False

        raw_txt = str(m.get("raw_text") or m.get("text") or "").strip()
        callout_hit, callout_reason = is_rogue_callout_message(raw_txt)
        if not callout_hit:
            return False

        target_jid = str(resolved_chat_jid or chat_jid or "").strip()
        cand = db.get_recent_sent_bot_reply_for_chat(
            chat_jid=target_jid,
            chat_name=contact,
            max_age_sec=1800.0,
        )
        if not cand:
            return False

        cand_id = int(cand["id"])
        cand_sent_id = str(cand.get("sent_msg_id") or "").strip()
        cand_jid = str(cand.get("chat_jid") or target_jid).strip()
        cand_text = str(cand.get("reply_text") or "").strip()
        if not cand_sent_id or not cand_jid or not cand_text:
            return False

        cand_age = max(0.0, time.time() - float(cand.get("created_at") or 0.0))
        q_id = str(m.get("quoted_msg_id") or "").strip()
        q_txt = str(m.get("quote") or "").strip().lower()
        reply_low = cand_text.lower()
        linked_by_quote = bool(
            (q_id and q_id == cand_sent_id)
            or m.get("is_reply_to_me")
            or (q_txt and len(q_txt) >= 3 and (q_txt[:36] in reply_low or reply_low[:36] in q_txt))
        )
        hard_on_cand, _ = detect_hard_rogue_output(
            cand_text,
            user_message=str(cand.get("incoming_text") or ""),
            allow_code_terms=False,
        )

        # Strict linkage guard so we never panic-delete an unrelated message
        if is_group:
            if not (linked_by_quote or hard_on_cand):
                return False
        else:
            strong_dm_callout = callout_reason in (
                "quoted_leaked_tag",
                "callout_quoting_leak",
                "callout_wrong_target",
                "callout_what_in_the_ai",
            )
            if not (linked_by_quote or hard_on_cand or cand_age <= 360.0 or strong_dm_callout):
                return False

        # Cooldown guard for repeated non-rogue comments on the same reply
        checked_map = getattr(self, "_watchdog_checked", None)
        if checked_map is None:
            checked_map = {}
            self._watchdog_checked = checked_map
        is_explicit_tag_callout = callout_reason in ("quoted_leaked_tag", "callout_quoting_leak")
        if (not hard_on_cand) and (not is_explicit_tag_callout):
            if (time.time() - float(checked_map.get(cand_id, 0.0))) < 120.0:
                return False

        verdict = self.brain.evaluate_rogue_callout(
            bot_reply_text=cand_text,
            origin_msg_text=str(cand.get("incoming_text") or ""),
            callout_text=raw_txt,
            is_group=is_group,
            sender=sender,
        )
        now_ts = time.time()
        if len(checked_map) > 250:
            cutoff = now_ts - 1800.0
            for k in [k for k, v in checked_map.items() if v < cutoff]:
                checked_map.pop(k, None)
        checked_map[cand_id] = now_ts

        if str(verdict.get("action") or "").upper() != "UNSEND":
            print(f"   👀 [Rogue Watchdog] Kept reply #{cand_id} in '{contact}' ({verdict.get('reason')})")
            return False

        ok_d, d_err = self.bot.delete_message(cand_jid, cand_sent_id)
        if not ok_d:
            print(f"   ⚠️ [Rogue Watchdog] Auto-delete failed for #{cand_id} in '{contact}': {d_err}")
            return False

        reason_lbl = str(verdict.get("reason") or callout_reason)
        db.mark_bot_reply_deleted(cand_id, auto=True, reason=f"Auto-Unsent ({reason_lbl})")
        record_activity(
            "sys",
            f"Auto-Undo -> {contact}",
            f"{reason_lbl} | Trigger: {raw_txt[:60]} | Removed: {cand_text[:80]}",
        )
        AdminNotifier.queue_notification(
            f"🛡️ *Auto-Deleted Rogue Reply* in *{contact}*\n"
            f"Trigger ({sender}): \"{raw_txt[:90]}\"\n"
            f"Removed: {cand_text[:140]}\n"
            f"Check: `{reason_lbl}` via `{verdict.get('source', 'watchdog')}`",
            meta={
                "source_chat": contact,
                "source_jid": cand_jid,
                "is_group": bool(is_group),
                "sender": sender,
                "source_msg_id": str(m.get("id") or ""),
                "source_text": raw_txt[:240],
            },
        )
        print(
            f"   🗑️ [Rogue Watchdog] AUTO-DELETED reply #{cand_id} in '{contact}' "
            f"({reason_lbl}, trigger='{raw_txt[:50]}')"
        )
        return True


MONITOR_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Project Udo — Live Monitor</title>
<style>
  body { margin:0; font-family:system-ui,-apple-system,Segoe UI,sans-serif; background:#0b1117; color:#e6edf3; }
  .wrap { max-width:900px; margin:24px auto; padding:0 16px; }
  .top { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:12px; border-bottom:1px solid #21262d; padding-bottom:14px; }
  .badge { display:inline-block; padding:4px 10px; border-radius:999px; font-size:12px; font-weight:700; background:#1f6feb; color:#fff; }
  .badge.ok { background:#1a7f37; }
  .badge.warn { background:#1f6feb; }
  .badge.err { background:#b91c1c; }
  .grid { display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:12px; margin:16px 0; }
  .card { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:14px; }
  .label { font-size:11px; text-transform:uppercase; color:#8b949e; letter-spacing:.05em; }
  .val { font-size:18px; font-weight:700; margin-top:4px; }
  button { cursor:pointer; border:0; border-radius:8px; padding:9px 14px; font-weight:600; background:#1a7f37; color:#fff; }
  button.sec { background:#1f6feb; }
  .qr-box { text-align:center; margin:16px 0; }
  .qr-box img { max-width:260px; border-radius:12px; background:#fff; padding:10px; }
  .code { font-size:28px; font-weight:800; letter-spacing:4px; color:#3fb950; margin:8px 0; }
  .feed { background:#161b22; border:1px solid #30363d; border-radius:10px; padding:12px; max-height:420px; overflow-y:auto; }
  .row { padding:8px 6px; border-bottom:1px solid #21262d; font-size:13px; display:flex; gap:10px; }
  .row:last-child { border-bottom:0; }
  .tag { font-weight:700; min-width:34px; }
  .tag.in { color:#58a6ff; }
  .tag.out { color:#3fb950; }
  .tag.sys { color:#8b949e; }
  .tm { color:#8b949e; font-family:monospace; }
</style>
</head>
<body>
<div class="wrap">
  <div class="top">
    <div>
      <h2 style="margin:0">Project Udo — Live Monitor</h2>
      <div style="font-size:12px;color:#8b949e;margin-top:4px">Baileys Primary Engine • Human Pacer Active • Zero Chrome RAM</div>
    </div>
    <div style="display:flex;gap:8px;align-items:center">
      <span id="status-badge" class="badge">STARTING</span>
      <button id="btn-toggle" onclick="togglePause()">Pause Bot</button>
    </div>
  </div>
  <div class="grid">
    <div class="card"><div class="label">WhatsApp Line</div><div class="val" id="phone">—</div></div>
    <div class="card"><div class="label">Replies (10m)</div><div class="val" id="rate">0 · Unlimited</div></div>
    <div class="card"><div class="label">Known Contacts / Groups</div><div class="val" id="dir">0 / 0</div></div>
    <div class="card"><div class="label">Bot State</div><div class="val" id="pause-state">Active</div></div>
  </div>
  <div id="qr-panel" class="card qr-box" style="display:none">
    <div class="label">Link WhatsApp Device</div>
    <div id="pair-code" class="code" style="display:none"></div>
    <img id="qr-img" src="" alt="WhatsApp QR" style="display:none">
    <div style="font-size:12px;color:#8b949e;margin-top:8px">Open WhatsApp &rarr; Linked Devices &rarr; Link a Device</div>
  </div>
  <h3 style="margin:16px 0 8px;font-size:14px;color:#8b949e">Live Activity Feed</h3>
  <div id="feed" class="feed"><div style="color:#8b949e;font-size:13px">Waiting for messages...</div></div>
</div>
<script>
let isPaused = false;
async function togglePause() {
  await fetch(isPaused ? '/api/resume' : '/api/pause', { method: 'POST' });
  refresh();
}
function esc(s){return String(s||'').replace(/[&<>"]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[m]));}
async function refresh() {
  try {
    const r = await fetch('/api/monitor');
    const d = await r.json();
    const st = d.worker?.status || 'OFFLINE';
    const b = document.getElementById('status-badge');
    b.textContent = st;
    b.className = 'badge ' + (d.worker?.connected ? 'ok' : (st === 'NEEDS_QR' ? 'warn' : 'err'));
    document.getElementById('phone').textContent = d.worker?.phone || 'Not linked';
    const isUnlim = Boolean(d.pacer?.unlimited) || Number(d.pacer?.max_replies_10m || 0) <= 0;
    document.getElementById('rate').textContent = isUnlim
      ? `${d.pacer?.replies_last_10m ?? 0} · Unlimited`
      : `${d.pacer?.replies_last_10m ?? 0} / ${d.pacer?.max_replies_10m}`;
    document.getElementById('dir').textContent = `${d.worker?.contacts_count || 0} / ${d.worker?.groups_count || 0}`;
    isPaused = Boolean(d.pause_mode);
    document.getElementById('pause-state').textContent = isPaused ? `Paused (${d.pause_mode})` : (d.pacer.quiet_hours_active ? 'Quiet Hours' : 'Active');
    const btn = document.getElementById('btn-toggle');
    btn.textContent = isPaused ? 'Resume Bot' : 'Pause Bot';
    btn.className = isPaused ? 'sec' : '';
    const qp = document.getElementById('qr-panel');
    const qi = document.getElementById('qr-img');
    const pc = document.getElementById('pair-code');
    if (st === 'NEEDS_QR' && (d.worker?.qr_file || d.worker?.pairing_code)) {
      qp.style.display = 'block';
      if (d.worker.pairing_code) { pc.style.display = 'block'; pc.textContent = d.worker.pairing_code; }
      else { pc.style.display = 'none'; }
      if (d.worker.qr_file) { qi.style.display = 'inline-block'; qi.src = '/qr.png?t=' + Date.now(); }
      else { qi.style.display = 'none'; }
    } else {
      qp.style.display = 'none';
    }
    const feed = document.getElementById('feed');
    if (d.activity && d.activity.length) {
      feed.innerHTML = d.activity.map(a =>
        `<div class="row"><span class="tm">${esc(a.time)}</span><span class="tag ${esc(a.dir)}">${esc(a.dir.toUpperCase())}</span><div><strong>${esc(a.contact)}</strong>: ${esc(a.text)}</div></div>`
      ).join('');
    }
  } catch(e) {}
}
refresh();
setInterval(refresh, 2500);
</script>
</body>
</html>
"""


_DYNAMIC_PROJECT_PATH_RE = re.compile(r"^/project-([a-z0-9][a-z0-9\-]{0,48})/?$", re.IGNORECASE)


def _project_name_for_user(user) -> str:
    """Computes the dynamic app title ('Project <DisplayName>') for the logged-in user (default: Project Udo)."""
    if isinstance(user, dict):
        raw = str(user.get("display_name") or user.get("username") or "").strip()
    elif isinstance(user, str):
        raw = user.strip()
    else:
        raw = ""
    if not raw:
        return "Project Udo"
    stripped = re.sub(r"^project[\s\-_]+", "", raw, flags=re.IGNORECASE).strip()
    if not stripped:
        return "Project Udo"
    return f"Project {stripped}"


def _project_slug_for_user(user) -> str:
    """Computes the dynamic URL slug ('project-<slug>') for the logged-in user (default: project-udo)."""
    app_name = _project_name_for_user(user)
    tail = re.sub(r"^project[\s\-_]+", "", app_name, flags=re.IGNORECASE).strip().lower()
    tail_slug = re.sub(r"[^a-z0-9]+", "-", tail).strip("-")
    if len(tail_slug) > 40:
        tail_slug = tail_slug[:40].rstrip("-")
    return f"project-{tail_slug}" if tail_slug else "project-udo"


def _project_path_for_user(user) -> str:
    """Returns the dynamic URL path ('/project-<slug>') for the user (default: /project-udo)."""
    return "/" + _project_slug_for_user(user)


def _project_name_from_path(path_only: str) -> str:
    """Parses a dynamic '/project-<slug>' path into a title like 'Project Daniel', or '' if not a project path."""
    m = _DYNAMIC_PROJECT_PATH_RE.fullmatch(str(path_only or "").strip())
    if not m:
        return ""
    words = [w for w in m.group(1).split("-") if w]
    if not words:
        return ""
    pretty = " ".join(w[0].upper() + w[1:].lower() for w in words)
    return f"Project {pretty}"


def _is_dynamic_project_path(path_only: str) -> bool:
    return bool(_DYNAMIC_PROJECT_PATH_RE.fullmatch(str(path_only or "").strip()))


def _render_branded_index_html(raw_html: str, app_name: str) -> bytes:
    """Injects the resolved dynamic app name into <title> and OpenGraph meta tags safely."""
    safe_name = html.escape(str(app_name or "Project Udo"), quote=True)
    rendered = re.sub(
        r"<title>[^<]*</title>",
        lambda _m: f"<title>{safe_name} — Live Monitor</title>",
        raw_html,
        count=1,
    )
    rendered = re.sub(
        r'(<meta\s+property="og:title"\s+content=")[^"]*(")',
        lambda m: f"{m.group(1)}{safe_name} — Live Monitor{m.group(2)}",
        rendered,
        count=1,
    )
    rendered = re.sub(
        r'(<meta\s+property="og:description"\s+content=")[^"]*(")',
        lambda m: f"{m.group(1)}{safe_name} live dashboard &amp; autonomous WhatsApp assistant.{m.group(2)}",
        rendered,
        count=1,
    )
    return rendered.encode("utf-8")


def _start_callback_and_monitor_server(
    port: int,
    secret: str,
    processor: UdoBaileysProcessor,
    bot: BaileysBot,
    pacer: HumanPacer,
    bind_host: str = "127.0.0.1",
) -> ThreadingHTTPServer:
    qr_path = os.path.join(bot.project_dir, "whatsapp_qr.png")
    index_path = os.path.join(bot.project_dir, "index.html")
    data_dir_env = (os.getenv("UDO_DATA_DIR") or "").strip()
    default_auth_dir = os.path.join(data_dir_env, "baileys_auth") if data_dir_env else os.path.join(bot.project_dir, "baileys_auth")
    auth_dir = os.path.abspath(os.getenv("BAILEYS_AUTH_DIR") or default_auth_dir)
    worker_ctrl_lock = threading.Lock()
    keys_ctrl_lock = threading.Lock()
    location_cache_lock = threading.Lock()
    _LAST_GPS_POST_CACHE = {}
    pairing_state = {"pending": False, "phone": "", "started_at": 0.0}
    status_dir = os.path.abspath(
        os.path.join(data_dir_env, "statuses") if data_dir_env else os.path.join(bot.project_dir, "statuses")
    )
    allowed_media_dirs = [
        status_dir,
        os.path.abspath(os.path.join(bot.project_dir, "downloads")),
    ]
    if data_dir_env:
        allowed_media_dirs.append(os.path.abspath(os.path.join(data_dir_env, "downloads")))

    _CHAT_LOG_LINE_RE = re.compile(r"^\[([^\]]+)\]\s+([^:]{1,80}):\s*(.*)$")
    _CHAT_QUOTE_RE = re.compile(r"^\[Quoting:\s*([^\]]+)\]\s*(.*)$")

    def _parse_chat_log_line(raw_line: str) -> dict:
        line = str(raw_line or "").strip()
        if not line:
            return None
        m = _CHAT_LOG_LINE_RE.match(line)
        if not m:
            return {"ts": "", "sender": "System", "is_me": False, "quote": "", "text": line}
        ts_str, sender_str, body = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        quote_str = ""
        qm = _CHAT_QUOTE_RE.match(body)
        if qm:
            quote_str = qm.group(1).strip()
            body = qm.group(2).strip()
        is_me = sender_str.lower() in ("me", "you", "udo", "bot")
        return {
            "ts": ts_str,
            "sender": sender_str,
            "is_me": is_me,
            "quote": quote_str,
            "text": body,
        }

    def _is_path_in_allowed_dirs(fp: str, dirs_list: list) -> bool:
        ap = os.path.abspath(str(fp or ""))
        for d in dirs_list:
            ad = os.path.abspath(d)
            if ap == ad or ap.startswith(ad + os.sep):
                return True
        return False

    def _sync_status_config_to_worker(settings_dict=None):
        try:
            cfg = settings_dict if isinstance(settings_dict, dict) else Config.get_bot_settings(db=db)
            if hasattr(bot, "sync_status_config"):
                return bot.sync_status_config(
                    enabled=bool(cfg.get("status_saver_enabled", False)),
                    stealth_mode=bool(cfg.get("status_stealth_mode", True)),
                    watch_contacts=cfg.get("status_watch_contacts") or [],
                )
        except Exception as sync_err:
            print(f"   ⚠️ [Status Saver] Worker config sync note: {sync_err}")
        return {"ok": False}

    def _serialize_keys_payload(user_id=None) -> dict:
        entries = Config.get_api_key_entries(db=db, user_id=user_id)
        st = processor.brain.get_key_status()
        owner = db.get_owner_user()
        is_owner_scope = (user_id is None) or (owner is None) or (int(user_id) == int(owner["id"]))
        active_idx = st.get("active_index", -1) if is_owner_scope else (0 if entries else -1)
        public_keys = []
        for idx, entry in enumerate(entries):
            public_keys.append({
                "id": entry["id"],
                "index": idx,
                "masked": entry["masked"],
                "label": entry.get("label") or "",
                "source": entry.get("source") or "dashboard",
                "active": idx == active_idx,
                "created_at": entry.get("created_at"),
            })
        return {
            "ok": True,
            "configured": bool(public_keys),
            "count": len(public_keys),
            "active_index": active_idx,
            "active_model": st.get("active_model") or "",
            "available_models": st.get("available_models") or [],
            "client_ready": bool(st.get("client_ready")) if is_owner_scope else bool(public_keys),
            "last_error": (st.get("last_error") or "") if is_owner_scope else "",
            "keys": public_keys,
        }

    def _normalize_pair_phone(raw_phone: str) -> str:
        digits = re.sub(r"\D", "", str(raw_phone or ""))
        if not digits:
            return ""
        if digits.startswith("00") and len(digits) > 4:
            digits = digits[2:]
        if len(digits) == 11 and digits.startswith("0") and digits[1] in ("7", "8", "9"):
            digits = "234" + digits[1:]
        elif len(digits) == 10 and digits[0] in ("7", "8", "9"):
            digits = "234" + digits
        elif len(digits) == 14 and digits.startswith("2340"):
            digits = "234" + digits[4:]
        if digits.startswith("0") or len(digits) < 10 or len(digits) > 15:
            return ""
        return digits

    def _set_companion_mode(mode: str):
        clean_mode = "android" if str(mode or "").strip().lower() == "android" else "web"
        try:
            mode_file = os.path.join(os.path.dirname(auth_dir), "companion_mode.json")
            os.makedirs(os.path.dirname(mode_file), exist_ok=True)
            tmp_file = f"{mode_file}.tmp"
            with open(tmp_file, "w", encoding="utf-8") as mf:
                json.dump({"mode": clean_mode, "updated_at": time.time()}, mf)
            os.replace(tmp_file, mode_file)
        except Exception as exc:
            record_activity("sys", "System", f"Companion mode save warning: {exc}")
        return clean_mode

    def _restart_worker(pair_phone: str = "", clear_auth: bool = False, companion_mode: str = ""):
        with worker_ctrl_lock:
            clean_phone = _normalize_pair_phone(pair_phone) if pair_phone else ""
            pairing_state["pending"] = bool(clean_phone)
            pairing_state["phone"] = clean_phone
            pairing_state["started_at"] = time.time() if clean_phone else 0.0
            bot.quit()
            if companion_mode:
                saved_mode = _set_companion_mode(companion_mode)
                record_activity("sys", "Pairing", f"Companion mode set to: {saved_mode}")
            if clear_auth:
                try:
                    if os.path.isdir(auth_dir):
                        shutil.rmtree(auth_dir, ignore_errors=True)
                    os.makedirs(auth_dir, exist_ok=True)
                    if os.path.exists(qr_path):
                        os.remove(qr_path)
                except Exception as exc:
                    record_activity("sys", "System", f"Auth reset warning: {exc}")
            bot.pair_phone = clean_phone
            FATAL_EVENT_FLAG["code"] = 0
            FATAL_EVENT_FLAG["reason"] = ""
            bot.start_worker()
            # Clear pair_phone immediately so future cloud auto-restarts NEVER spam WhatsApp pairing requests
            bot.pair_phone = ""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def _send_json(self, code: int, obj: dict, extra_headers=None):
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers:
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _extract_session_token(self) -> str:
            auth_hdr = str(self.headers.get("Authorization") or "").strip()
            if auth_hdr.lower().startswith("bearer "):
                tok = auth_hdr[7:].strip()
                if tok:
                    return tok
            raw_cookie = str(self.headers.get("Cookie") or "")
            if raw_cookie:
                for part in raw_cookie.split(";"):
                    if "=" in part:
                        ck, cv = part.split("=", 1)
                        if ck.strip() == "bailey_session":
                            val = urllib.parse.unquote(cv.strip())
                            if val:
                                return val
            return ""

        def _get_current_user(self):
            tok = self._extract_session_token()
            if not tok:
                return None
            return db.get_session_user(tok)

        def _require_auth(self, require_owner: bool = False):
            user = self._get_current_user()
            if not user:
                self._send_json(401, {
                    "ok": False,
                    "error": "Please sign in to continue.",
                    "login_required": True,
                    "has_users": db.count_users() > 0,
                })
                return None
            if require_owner and user.get("role") != "owner":
                self._send_json(403, {
                    "ok": False,
                    "error": "Only the bot owner account can control WhatsApp pairing or pause state.",
                })
                return None
            return user

        def _require_owner_or_automation_auth(self, query_params=None):
            expected_key, _ = _get_or_create_automation_key(rotate=False)
            candidates = []
            for hdr in ("X-Automation-Key", "X-Udo-Key", "X-API-Key"):
                v = str(self.headers.get(hdr) or "").strip()
                if v:
                    candidates.append(v)
            auth_h = str(self.headers.get("Authorization") or "").strip()
            if auth_h.lower().startswith("bearer "):
                bv = auth_h[7:].strip()
                if bv:
                    candidates.append(bv)
            if isinstance(query_params, dict):
                qv = str((query_params.get("key") or [""])[0] or "").strip()
                if qv:
                    candidates.append(qv)
            for cand in candidates:
                if expected_key and hmac.compare_digest(cand, expected_key):
                    return {"id": 0, "username": "automation", "role": "automation"}
            return self._require_auth(require_owner=True)

        def _session_cookie_header(self, token: str, clear: bool = False):
            is_https = (
                str(self.headers.get("X-Forwarded-Proto") or "").lower() == "https"
                or bool(os.getenv("RAILWAY_PUBLIC_DOMAIN"))
            )
            secure_flag = "; Secure" if is_https else ""
            if clear:
                return ("Set-Cookie", f"bailey_session=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0{secure_flag}")
            return ("Set-Cookie", f"bailey_session={urllib.parse.quote(token)}; Path=/; HttpOnly; SameSite=Lax; Max-Age=7776000{secure_flag}")

        def _read_json_body(self, max_bytes: int = 262144):
            length = int(self.headers.get("Content-Length", "0") or 0)
            if length > max_bytes:
                return None, "Payload too large"
            raw = self.rfile.read(length) if length > 0 else b"{}"
            if not raw.strip():
                return {}, None
            try:
                data = json.loads(raw.decode("utf-8"))
                if not isinstance(data, dict):
                    return None, "JSON body must be an object"
                return data, None
            except Exception:
                return None, "Invalid JSON body"

        def _handle_delete_keys(self, user: dict, payload: dict, query_params: dict, path_id: str = ""):
            clear_all = bool(payload.get("all")) or str(query_params.get("all", [""])[0]).lower() in ("1", "true", "yes")
            target_id = str(payload.get("id") or path_id or query_params.get("id", [""])[0] or "").strip()
            uid = int(user["id"])
            is_owner = user.get("role") == "owner"

            with keys_ctrl_lock:
                if clear_all:
                    removed = Config.clear_all_api_keys(db=db, user_id=uid)
                    if is_owner:
                        processor.brain.reload_keys(db=db)
                    record_activity("sys", "API Keys", f"@{user['username']} deleted all Gemini API keys ({removed} removed)")
                    resp = _serialize_keys_payload(user_id=uid)
                    resp["deleted"] = removed
                    resp["message"] = f"Deleted {removed} API key(s)." if removed else "No API keys to delete."
                    return self._send_json(200, resp)

                if not target_id:
                    return self._send_json(400, {"ok": False, "error": "Provide a key id or set all=true."})

                removed = Config.delete_api_key_entry(target_id, db=db, user_id=uid)
                if not removed:
                    return self._send_json(404, {"ok": False, "error": "API key not found."})

                if is_owner:
                    processor.brain.reload_keys(db=db)
                resp = _serialize_keys_payload(user_id=uid)
                rem_count = resp["count"]
                record_activity("sys", "API Keys", f"@{user['username']} deleted 1 Gemini API key ({rem_count} active)")
                resp["deleted"] = 1
                resp["message"] = f"API key deleted. {rem_count} active in pool."
                return self._send_json(200, resp)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path or "/")
            path_only = parsed.path
            query_params = urllib.parse.parse_qs(parsed.query)
            clean_path = path_only.rstrip("/") or "/"
            is_settings_sub = clean_path.endswith("/settings") and _is_dynamic_project_path(clean_path[:-len("/settings")])
            if clean_path in ("/", "/index.html", "/monitor", "/settings") or _is_dynamic_project_path(clean_path) or is_settings_sub:
                if os.path.exists(index_path):
                    raw_html = open(index_path, "r", encoding="utf-8").read()
                else:
                    raw_html = MONITOR_HTML
                session_user = self._get_current_user()
                if session_user:
                    page_app_name = _project_name_for_user(session_user)
                else:
                    base_p = clean_path[:-len("/settings")] if is_settings_sub else clean_path
                    page_app_name = _project_name_from_path(base_p) or "Project Udo"
                body = _render_branded_index_html(raw_html, page_app_name)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                return

            if path_only == "/health":
                st = bot.get_status()
                return self._send_json(200, {
                    "ok": True,
                    "app": "autobot-bailey",
                    "engine": "baileys",
                    "login_required": True,
                    "has_users": db.count_users() > 0,
                    "api_keys_configured": bool(Config.ALL_KEYS),
                    "api_keys_count": len(Config.ALL_KEYS),
                    "worker_status": st.get("status", "STARTING"),
                    "connected": bool(st.get("connected")),
                    "offline_sync_done": bool(st.get("offline_sync_done", False)),
                    "offline_batches_requested": int(st.get("offline_batches_requested", 0) or 0),
                    "status_stanzas_acked": int(st.get("status_stanzas_acked", 0) or 0),
                    "native_status_handler": bool(st.get("native_status_handler", False)),
                    "status_stanzas_received": int(st.get("status_stanzas_received", 0) or 0),
                    "last_inbound_at": int(st.get("last_inbound_at", 0) or 0),
                })

            if path_only == "/api/auth/me":
                user = self._get_current_user()
                return self._send_json(200, {
                    "ok": True,
                    "authenticated": bool(user),
                    "has_users": db.count_users() > 0,
                    "user": user,
                    "app_name": _project_name_for_user(user),
                    "app_path": _project_path_for_user(user),
                })

            if path_only == "/api/keys":
                user = self._require_auth()
                if not user:
                    return
                with keys_ctrl_lock:
                    return self._send_json(200, _serialize_keys_payload(user_id=user["id"]))

            if path_only == "/api/location":
                user = self._require_auth()
                if not user:
                    return
                loc_info = Config.get_live_location(db=db, user_id=user["id"])
                return self._send_json(200, {
                    "ok": True,
                    **loc_info,
                    "user": user,
                    "app_name": _project_name_for_user(user),
                    "app_path": _project_path_for_user(user),
                })

            if path_only == "/api/location/places":
                user = self._require_auth()
                if not user:
                    return
                places = db.list_user_places(int(user["id"]))
                return self._send_json(200, {"ok": True, "places": places})

            if path_only == "/api/settings":
                user = self._require_auth()
                if not user:
                    return
                settings = Config.get_bot_settings(db=db, user_id=int(user["id"]))
                return self._send_json(200, {
                    "ok": True,
                    "settings": settings,
                    "defaults": dict(db.DEFAULT_BOT_SETTINGS),
                })

            if path_only == "/api/groups":
                user = self._require_auth()
                if not user:
                    return
                settings = Config.get_bot_settings(db=db, user_id=int(user["id"]))
                auto_learn_on = bool(settings.get("auto_learn_groups", True))
                by_jid = {}
                for row in db.list_group_engagements():
                    by_jid[row["group_jid"]] = dict(row)
                # Merge live WhatsApp directory groups so every group (incl. archived status) is visible & controllable
                try:
                    dir_res = bot._get("/chats", timeout=3.0) or {}
                    for g in (dir_res.get("groups") or []):
                        gjid = str(g.get("jid") or "").strip()
                        gname = str(g.get("name") or g.get("subject") or gjid).strip()
                        wa_arch = bool(g.get("archived", False))
                        if not gjid:
                            continue
                        if gjid not in by_jid:
                            by_jid[gjid] = {
                                "group_jid": gjid,
                                "group_name": gname,
                                "owner_msgs": 0,
                                "total_msgs": 0,
                                "last_owner_msg_at": 0.0,
                                "last_msg_at": 0.0,
                                "manual_mode": "auto",
                                "learned_score": 0.0,
                                "warm_recent": False,
                                "wa_archived": wa_arch,
                            }
                        else:
                            by_jid[gjid]["wa_archived"] = wa_arch
                            if gname and (not by_jid[gjid].get("group_name") or by_jid[gjid]["group_name"] == gjid):
                                by_jid[gjid]["group_name"] = gname
                except Exception:
                    pass

                groups_out = []
                for g in by_jid.values():
                    gname = str(g.get("group_name") or g.get("group_jid") or "")
                    mm = str(g.get("manual_mode") or "auto").lower()
                    wa_arch = bool(g.get("wa_archived", False))
                    is_arch = wa_arch or (mm == "archived")
                    score = float(g.get("learned_score") or 0.0)
                    warm = bool(g.get("warm_recent", False))
                    if mm == "muted":
                        eff = "muted"
                        badge = "Muted"
                    elif is_arch:
                        eff = "archived"
                        badge = "WA Archived · 0 AI" if wa_arch else "Archived · 0 AI"
                    elif mm == "mentions_only":
                        eff = "mentions_only"
                        badge = "Mentions Only"
                    elif mm == "active":
                        eff = "active"
                        badge = "Always Active"
                    elif auto_learn_on and (score >= 0.30 or warm):
                        eff = "active"
                        badge = "Learned Active"
                    elif int(g.get("owner_msgs") or 0) <= 0:
                        eff = "mentions_only"
                        badge = "Ignored · 0 AI (Unengaged)"
                    else:
                        eff = "mentions_only"
                        badge = "Low Activity · 0 AI"
                    g["is_seeded"] = False
                    g["wa_archived"] = wa_arch
                    g["is_archived"] = is_arch
                    g["effective_mode"] = eff
                    g["status_badge"] = badge
                    groups_out.append(g)

                groups_out.sort(
                    key=lambda x: (
                        0 if x["effective_mode"] == "active" else (1 if x["effective_mode"] == "mentions_only" else (2 if x["effective_mode"] == "archived" else 3)),
                        -int(x.get("owner_msgs") or 0),
                        -float(x.get("learned_score") or 0.0),
                        -float(x.get("last_msg_at") or 0.0),
                        str(x.get("group_name") or "").lower(),
                    )
                )
                return self._send_json(200, {"ok": True, "groups": groups_out})

            if path_only == "/api/contacts":
                user = self._require_auth()
                if not user:
                    return
                by_key = {}
                facts_grouped = db.list_all_facts_grouped() if hasattr(db, "list_all_facts_grouped") else {}

                # 1. Saved per-contact rules
                for r in (db.list_contact_rules() if hasattr(db, "list_contact_rules") else []):
                    ck = r["key"]
                    rjid = r.get("jid") or ""
                    by_key[ck] = {
                        "key": ck,
                        "name": r.get("display_name") or ck,
                        "jid": rjid,
                        "phone": r.get("phone") or "",
                        "is_group": "@g.us" in rjid,
                        "mode": r.get("mode") or "auto",
                        "no_pidgin": bool(r.get("no_pidgin", False)),
                        "relationship": r.get("relationship") or "",
                        "custom_rule": r.get("custom_rule") or "",
                        "has_rule": bool(
                            (r.get("mode") and r.get("mode") != "auto")
                            or r.get("no_pidgin")
                            or r.get("relationship")
                            or r.get("custom_rule")
                        ),
                        "facts": list(facts_grouped.get(ck) or []),
                        "updated_at": float(r.get("updated_at") or 0.0),
                    }

                # 2. Merge live WhatsApp DM & Group directory from Baileys worker (/chats)
                try:
                    chats_res = bot._get("/chats", timeout=3.0) or {}
                    for c_item in (chats_res.get("contacts") or []):
                        cjid = str(c_item.get("jid") or "").strip()
                        cname = str(c_item.get("name") or "").strip()
                        cphone = str(c_item.get("phone") or "").strip()
                        if not cname or "@g.us" in cjid or cjid == "status@broadcast":
                            continue
                        ck = db.normalize_contact_key(cname or cphone or cjid)
                        if not ck:
                            continue
                        if ck not in by_key:
                            by_key[ck] = {
                                "key": ck,
                                "name": cname,
                                "jid": cjid,
                                "phone": cphone,
                                "is_group": False,
                                "mode": "auto",
                                "no_pidgin": False,
                                "relationship": "",
                                "custom_rule": "",
                                "has_rule": False,
                                "facts": list(facts_grouped.get(ck) or []),
                                "updated_at": 0.0,
                            }
                        else:
                            if cjid and not by_key[ck]["jid"]:
                                by_key[ck]["jid"] = cjid
                            if cphone and not by_key[ck]["phone"]:
                                by_key[ck]["phone"] = cphone
                    for g_item in (chats_res.get("groups") or []):
                        gjid = str(g_item.get("jid") or "").strip()
                        gname = str(g_item.get("name") or "").strip()
                        if not gname or not gjid:
                            continue
                        ck = db.normalize_contact_key(gname or gjid)
                        if not ck:
                            continue
                        if ck not in by_key:
                            by_key[ck] = {
                                "key": ck,
                                "name": gname,
                                "jid": gjid,
                                "phone": "",
                                "is_group": True,
                                "mode": "auto",
                                "no_pidgin": False,
                                "relationship": "",
                                "custom_rule": "",
                                "has_rule": False,
                                "facts": list(facts_grouped.get(ck) or []),
                                "updated_at": 0.0,
                            }
                        else:
                            by_key[ck]["is_group"] = True
                            if gjid and not by_key[ck]["jid"]:
                                by_key[ck]["jid"] = gjid
                except Exception:
                    pass

                # 3. Ensure every contact with saved user_facts appears even if not in current worker cache
                for fk, f_list in facts_grouped.items():
                    if fk not in by_key:
                        by_key[fk] = {
                            "key": fk,
                            "name": fk,
                            "jid": "",
                            "phone": "",
                            "is_group": False,
                            "mode": "auto",
                            "no_pidgin": False,
                            "relationship": "",
                            "custom_rule": "",
                            "has_rule": False,
                            "facts": list(f_list),
                            "updated_at": 0.0,
                        }
                    else:
                        existing = set(by_key[fk]["facts"])
                        for fv in f_list:
                            if fv not in existing:
                                by_key[fk]["facts"].append(fv)

                contacts_out = list(by_key.values())
                contacts_out.sort(
                    key=lambda x: (
                        0 if x["has_rule"] else (1 if x["facts"] else 2),
                        -len(x["facts"]),
                        -float(x.get("updated_at") or 0.0),
                        str(x.get("name") or "").lower(),
                    )
                )
                stats = {
                    "total": len(contacts_out),
                    "groups": sum(1 for x in contacts_out if x.get("is_group")),
                    "with_rules": sum(1 for x in contacts_out if x["has_rule"]),
                    "with_facts": sum(1 for x in contacts_out if x["facts"]),
                    "no_pidgin": sum(1 for x in contacts_out if x["no_pidgin"]),
                    "observe_only": sum(1 for x in contacts_out if x["mode"] == "observe_only"),
                    "vip_instant": sum(1 for x in contacts_out if x["mode"] == "vip_instant"),
                    "formal_elder": sum(1 for x in contacts_out if x["mode"] == "formal_elder"),
                    "vip_hold": sum(1 for x in contacts_out if x["mode"] == "vip_hold"),
                    "muted": sum(1 for x in contacts_out if x["mode"] == "muted"),
                }
                return self._send_json(200, {"ok": True, "contacts": contacts_out[:500], "stats": stats})

            if path_only == "/api/statuses":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                mtype = str((query_params.get("type") or [""])[0] or "").strip().lower()
                q_text = str((query_params.get("q") or [""])[0] or "").strip()
                try:
                    lim = int((query_params.get("limit") or ["80"])[0] or 80)
                except Exception:
                    lim = 80
                live_settings = Config.get_bot_settings(db=db, user_id=user["id"])
                rows = db.list_whatsapp_statuses(limit=lim, media_type=mtype, search=q_text)
                counts = db.get_whatsapp_status_counts()
                # Format WAT time strings for clean UI rendering
                for r in rows:
                    try:
                        ts_v = float(r.get("status_ts") or r.get("created_at") or time.time())
                        r["wat_time"] = datetime.fromtimestamp(ts_v, WAT_TZ).strftime("%I:%M %p WAT")
                        r["wat_date"] = datetime.fromtimestamp(ts_v, WAT_TZ).strftime("%d %b")
                    except Exception:
                        r["wat_time"] = ""
                        r["wat_date"] = ""
                return self._send_json(200, {
                    "ok": True,
                    "settings": {
                        "status_saver_enabled": bool(live_settings.get("status_saver_enabled", False)),
                        "status_stealth_mode": bool(live_settings.get("status_stealth_mode", True)),
                        "status_forward_admin": bool(live_settings.get("status_forward_admin", False)),
                        "status_watch_contacts": live_settings.get("status_watch_contacts") or [],
                    },
                    "counts": counts,
                    "statuses": rows,
                })

            if path_only.startswith("/api/statuses/media/"):
                # Allow Cookie, Bearer header, or ?token=<session_token> so <video>/<audio>/<img> stream natively with HTTP Range!
                user = self._get_current_user()
                if not user:
                    q_tok = str((query_params.get("token") or [""])[0] or "").strip()
                    if q_tok:
                        user = db.get_session_user(q_tok)
                if not user:
                    return self._send_json(401, {"ok": False, "error": "Please sign in to continue.", "login_required": True})
                if user.get("role") != "owner":
                    return self._send_json(403, {"ok": False, "error": "Owner access required."})

                sid_str = path_only[len("/api/statuses/media/"):].strip("/")
                if not sid_str.isdigit():
                    return self._send_json(400, {"ok": False, "error": "Invalid status ID."})
                row = db.get_whatsapp_status_by_id(int(sid_str))
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Status not found."})
                fp = os.path.abspath(str(row.get("file_path") or ""))
                if not fp or not os.path.exists(fp) or not os.path.isfile(fp):
                    return self._send_json(404, {"ok": False, "error": "Status media file unavailable."})
                # Strict directory containment guard
                if not (fp == status_dir or fp.startswith(status_dir + os.sep)):
                    return self._send_json(403, {"ok": False, "error": "Access denied."})

                ext = os.path.splitext(fp)[1].lower()
                mime = str(row.get("mime_type") or "").strip()
                if not mime:
                    mime = {
                        ".jpg": "image/jpeg",
                        ".jpeg": "image/jpeg",
                        ".png": "image/png",
                        ".webp": "image/webp",
                        ".mp4": "video/mp4",
                        ".ogg": "audio/ogg",
                        ".opus": "audio/ogg",
                        ".mp3": "audio/mpeg",
                        ".m4a": "audio/mp4",
                    }.get(ext, "application/octet-stream")

                total_size = os.path.getsize(fp)
                force_dl = str((query_params.get("download") or [""])[0] or "").strip().lower() in ("1", "true", "yes")
                safe_sender = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(row.get("sender_name") or "status"))[:36].strip("_") or "status"
                dl_name = f"status_{safe_sender}_{row['id']}{ext or '.bin'}"
                range_hdr = str(self.headers.get("Range") or "").strip()

                start = 0
                end = total_size - 1
                is_partial = False
                if range_hdr.startswith("bytes=") and total_size > 0 and not force_dl:
                    try:
                        r_spec = range_hdr[6:].split(",")[0].strip()
                        r_start, r_end = r_spec.split("-", 1)
                        if r_start:
                            start = max(0, min(total_size - 1, int(r_start)))
                        if r_end:
                            end = max(start, min(total_size - 1, int(r_end)))
                        is_partial = True
                    except Exception:
                        start, end, is_partial = 0, total_size - 1, False

                length = max(0, end - start + 1) if total_size > 0 else 0
                self.send_response(206 if is_partial else 200)
                self.send_header("Content-Type", mime)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "private, max-age=3600")
                self.send_header("Content-Length", str(length))
                if is_partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
                if force_dl:
                    self.send_header("Content-Disposition", f'attachment; filename="{dl_name}"')
                self.end_headers()
                if self.command != "HEAD" and length > 0:
                    with open(fp, "rb") as fh:
                        fh.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = fh.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                return

            if path_only == "/api/alerts":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                cat_q = str((query_params.get("category") or [""])[0] or "").strip().lower()
                search_q = str((query_params.get("q") or [""])[0] or "").strip()
                try:
                    lim = int((query_params.get("limit") or ["120"])[0] or 120)
                except Exception:
                    lim = 120
                live_settings = Config.get_bot_settings(db=db, user_id=user["id"])
                alerts, counts = db.list_admin_alerts_vault(limit=lim, category=cat_q, search=search_q)
                for a in alerts:
                    try:
                        ts_v = float(a.get("created_at") or time.time())
                        a["wat_time"] = datetime.fromtimestamp(ts_v, WAT_TZ).strftime("%I:%M %p WAT")
                        a["wat_date"] = datetime.fromtimestamp(ts_v, WAT_TZ).strftime("%d %b")
                    except Exception:
                        a["wat_time"] = ""
                        a["wat_date"] = ""
                return self._send_json(200, {
                    "ok": True,
                    "media_token_cards_enabled": bool(live_settings.get("media_token_cards_enabled", False)),
                    "counts": counts,
                    "alerts": alerts,
                })

            if path_only == "/api/bot-replies":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                scope_q = str((query_params.get("scope") or ["all"])[0] or "all").strip().lower()
                search_q = str((query_params.get("q") or [""])[0] or "").strip()
                today_q = str((query_params.get("today") or ["0"])[0] or "0").strip().lower() in ("1", "true", "yes")
                try:
                    lim = int((query_params.get("limit") or ["150"])[0] or 150)
                except Exception:
                    lim = 150
                try:
                    after_id_q = int((query_params.get("after_id") or ["0"])[0] or 0)
                except Exception:
                    after_id_q = 0
                replies_list, counts = db.list_bot_replies(
                    limit=lim,
                    scope=scope_q,
                    search=search_q,
                    today_only=today_q,
                    after_id=after_id_q,
                )
                return self._send_json(200, {
                    "ok": True,
                    "counts": counts,
                    "replies": replies_list,
                })

            if path_only.startswith("/api/alerts/media/"):
                user = self._get_current_user()
                if not user:
                    q_tok = str((query_params.get("token") or [""])[0] or "").strip()
                    if q_tok:
                        user = db.get_session_user(q_tok)
                if not user:
                    return self._send_json(401, {"ok": False, "error": "Please sign in to continue.", "login_required": True})
                if user.get("role") != "owner":
                    return self._send_json(403, {"ok": False, "error": "Owner access required."})
                aid_str = path_only[len("/api/alerts/media/"):].strip("/")
                if not aid_str.isdigit():
                    return self._send_json(400, {"ok": False, "error": "Invalid alert ID."})
                row = db.get_admin_alert_by_id(int(aid_str))
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Alert not found."})
                fp = os.path.abspath(str(row.get("media_file") or ""))
                if not fp or not os.path.exists(fp) or not os.path.isfile(fp):
                    return self._send_json(404, {"ok": False, "error": "Alert media file unavailable."})
                if not _is_path_in_allowed_dirs(fp, allowed_media_dirs):
                    return self._send_json(403, {"ok": False, "error": "Access denied."})

                ext = os.path.splitext(fp)[1].lower()
                mime = {
                    ".jpg": "image/jpeg",
                    ".jpeg": "image/jpeg",
                    ".png": "image/png",
                    ".webp": "image/webp",
                    ".gif": "image/gif",
                    ".mp4": "video/mp4",
                    ".ogg": "audio/ogg",
                    ".opus": "audio/ogg",
                    ".mp3": "audio/mpeg",
                    ".m4a": "audio/mp4",
                }.get(ext, "application/octet-stream")
                total_size = os.path.getsize(fp)
                force_dl = str((query_params.get("download") or [""])[0] or "").strip().lower() in ("1", "true", "yes")
                safe_sender = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(row.get("sender") or row.get("source_chat") or "alert"))[:36].strip("_") or "alert"
                dl_name = f"alert_{safe_sender}_{row['id']}{ext or '.bin'}"
                range_hdr = str(self.headers.get("Range") or "").strip()

                start = 0
                end = total_size - 1
                is_partial = False
                if range_hdr.startswith("bytes=") and total_size > 0 and not force_dl:
                    try:
                        r_spec = range_hdr[6:].split(",")[0].strip()
                        r_start, r_end = r_spec.split("-", 1)
                        if r_start:
                            start = max(0, min(total_size - 1, int(r_start)))
                        if r_end:
                            end = max(start, min(total_size - 1, int(r_end)))
                        is_partial = True
                    except Exception:
                        start, end, is_partial = 0, total_size - 1, False

                length = max(0, end - start + 1) if total_size > 0 else 0
                self.send_response(206 if is_partial else 200)
                self.send_header("Content-Type", mime)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "private, max-age=3600")
                self.send_header("Content-Length", str(length))
                if is_partial:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
                if force_dl:
                    self.send_header("Content-Disposition", f'attachment; filename="{dl_name}"')
                self.end_headers()
                if self.command != "HEAD" and length > 0:
                    with open(fp, "rb") as fh:
                        fh.seek(start)
                        remaining = length
                        while remaining > 0:
                            chunk = fh.read(min(65536, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            remaining -= len(chunk)
                return

            if path_only == "/api/inbox/chats":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                q_text = str((query_params.get("q") or [""])[0] or "").strip().lower()
                # Build directory lookup (name -> {jid, is_group, phone})
                dir_by_name = {}
                dir_items = []
                try:
                    chats_res = bot._get("/chats", timeout=2.5) or {}
                    for g in (chats_res.get("groups") or []):
                        gname = str(g.get("name") or "").strip()
                        gjid = str(g.get("jid") or "").strip()
                        if gname:
                            dir_by_name[gname.lower()] = {"jid": gjid, "is_group": True, "phone": ""}
                            dir_items.append({"name": gname, "jid": gjid, "is_group": True, "phone": ""})
                    for c_it in (chats_res.get("contacts") or []):
                        cname = str(c_it.get("name") or "").strip()
                        cjid = str(c_it.get("jid") or "").strip()
                        cphone = str(c_it.get("phone") or "").strip()
                        if cname and cname.lower() not in dir_by_name:
                            dir_by_name[cname.lower()] = {"jid": cjid, "is_group": False, "phone": cphone}
                            dir_items.append({"name": cname, "jid": cjid, "is_group": False, "phone": cphone})
                except Exception:
                    pass

                chats_out = []
                seen_names = set()
                logs_dir = Config.LOGS_DIR
                if os.path.exists(logs_dir):
                    txt_files = [f for f in os.listdir(logs_dir) if f.endswith(".txt")]
                    txt_files.sort(key=lambda fn: os.path.getmtime(os.path.join(logs_dir, fn)), reverse=True)
                    for fn in txt_files[:250]:
                        cname = fn[:-4]
                        if q_text and q_text not in cname.lower():
                            continue
                        fp = os.path.join(logs_dir, fn)
                        mtime = 0.0
                        preview = ""
                        line_cnt = 0
                        try:
                            mtime = os.path.getmtime(fp)
                            with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
                                lines = [ln.strip() for ln in fh.readlines() if ln.strip()]
                                line_cnt = len(lines)
                                if lines:
                                    parsed = _parse_chat_log_line(lines[-1])
                                    if parsed:
                                        who = "You" if parsed["is_me"] else parsed["sender"]
                                        preview = f"{who}: {parsed['text']}"[:110]
                        except Exception:
                            pass
                        meta = dir_by_name.get(cname.lower()) or {}
                        wat_str = datetime.fromtimestamp(mtime, WAT_TZ).strftime("%d %b, %I:%M %p") if mtime else ""
                        chats_out.append({
                            "name": cname,
                            "jid": meta.get("jid", ""),
                            "is_group": bool(meta.get("is_group", False)),
                            "phone": meta.get("phone", ""),
                            "last_active_ts": mtime,
                            "last_active_wat": wat_str,
                            "preview": preview,
                            "line_count": line_cnt,
                            "has_history": True,
                        })
                        seen_names.add(cname.lower())

                # When user searches, also suggest matching Baileys directory contacts/groups without local logs yet
                if q_text:
                    for d_it in dir_items:
                        if d_it["name"].lower() in seen_names:
                            continue
                        if q_text in d_it["name"].lower() or (d_it["phone"] and q_text in d_it["phone"]):
                            chats_out.append({
                                "name": d_it["name"],
                                "jid": d_it["jid"],
                                "is_group": d_it["is_group"],
                                "phone": d_it["phone"],
                                "last_active_ts": 0.0,
                                "last_active_wat": "Directory",
                                "preview": "No local messages yet — send to start",
                                "line_count": 0,
                                "has_history": False,
                            })
                            seen_names.add(d_it["name"].lower())
                            if len(chats_out) >= 200:
                                break

                return self._send_json(200, {"ok": True, "chats": chats_out[:200], "total": len(chats_out)})

            if path_only == "/api/inbox/messages":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                chat_q = str((query_params.get("chat") or [""])[0] or "").strip()
                if not chat_q:
                    return self._send_json(400, {"ok": False, "error": "Missing chat parameter."})
                try:
                    lim = max(10, min(400, int((query_params.get("limit") or ["150"])[0] or 150)))
                except Exception:
                    lim = 150

                safe_base = processor.brain.history._sanitize_filename(chat_q)
                fp = os.path.abspath(os.path.join(Config.LOGS_DIR, f"{safe_base}.txt"))
                logs_abs = os.path.abspath(Config.LOGS_DIR)
                messages_out = []
                total_lines = 0
                if (fp.startswith(logs_abs + os.sep)) and os.path.exists(fp):
                    try:
                        with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
                            raw_lines = [ln.strip() for ln in fh.readlines() if ln.strip()]
                        total_lines = len(raw_lines)
                        for raw_ln in raw_lines[-lim:]:
                            p = _parse_chat_log_line(raw_ln)
                            if p:
                                messages_out.append(p)
                    except Exception:
                        pass

                resolved_jid = ""
                is_grp = False
                try:
                    resolved_jid, _ = bot.resolve_target_info(chat_q)
                    is_grp = bool(resolved_jid and resolved_jid.endswith("@g.us"))
                except Exception:
                    pass
                facts = db.get_facts_list(chat_q) if hasattr(db, "get_facts_list") else []
                rule = db.get_contact_rule(name=chat_q, jid=resolved_jid) if hasattr(db, "get_contact_rule") else None
                return self._send_json(200, {
                    "ok": True,
                    "chat": chat_q,
                    "jid": resolved_jid,
                    "is_group": is_grp,
                    "total_lines": total_lines,
                    "messages": messages_out,
                    "facts_count": len(facts),
                    "rule": rule,
                })

            if path_only == "/api/inbox/search":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                q_raw = str((query_params.get("q") or [""])[0] or "").strip()
                if len(q_raw) < 2:
                    return self._send_json(200, {"ok": True, "query": q_raw, "results": [], "searched_chats": 0})
                try:
                    lim = max(1, min(150, int((query_params.get("limit") or ["60"])[0] or 60)))
                except Exception:
                    lim = 60

                q_low = q_raw.lower()
                results = []
                searched_chats = 0
                logs_dir = Config.LOGS_DIR
                if os.path.exists(logs_dir):
                    txt_files = [f for f in os.listdir(logs_dir) if f.endswith(".txt")]
                    txt_files.sort(key=lambda fn: os.path.getmtime(os.path.join(logs_dir, fn)), reverse=True)
                    for fn in txt_files[:200]:
                        searched_chats += 1
                        cname = fn[:-4]
                        fp = os.path.join(logs_dir, fn)
                        try:
                            with open(fp, "r", encoding="utf-8", errors="ignore") as fh:
                                lines = fh.readlines()
                            # Scan newest matches first per chat (up to 6 hits per chat for balanced results)
                            chat_hits = 0
                            for raw_ln in reversed(lines[-800:]):
                                if q_low in raw_ln.lower():
                                    p = _parse_chat_log_line(raw_ln)
                                    if p:
                                        results.append({
                                            "chat_name": cname,
                                            "ts": p["ts"],
                                            "sender": p["sender"],
                                            "is_me": p["is_me"],
                                            "quote": p["quote"],
                                            "text": p["text"][:320],
                                        })
                                        chat_hits += 1
                                        if chat_hits >= 6 or len(results) >= lim:
                                            break
                        except Exception:
                            continue
                        if len(results) >= lim:
                            break
                return self._send_json(200, {
                    "ok": True,
                    "query": q_raw,
                    "results": results,
                    "searched_chats": searched_chats,
                })

            if path_only == "/api/monitor":
                user = self._require_auth()
                if not user:
                    return
                with ACTIVITY_LOCK:
                    activity = list(RECENT_ACTIVITY)
                worker_st = dict(bot.get_status() or {})
                if pairing_state["pending"]:
                    elapsed = time.time() - pairing_state["started_at"]
                    if (
                        worker_st.get("pairing_code")
                        or worker_st.get("pairing_error")
                        or worker_st.get("connected")
                        or elapsed > 20.0
                    ):
                        pairing_state["pending"] = False
                    else:
                        worker_st["pairing_code"] = ""
                        worker_st["pairing_error"] = ""
                        worker_st["pairing_pending"] = True
                        worker_st["pairing_phone"] = pairing_state["phone"]
                else:
                    worker_st["pairing_pending"] = False
                key_st = processor.brain.get_key_status()
                user_keys = Config.get_api_key_entries(db=db, user_id=user["id"])
                live_settings = Config.get_bot_settings(db=db, user_id=user["id"])
                return self._send_json(200, {
                    "ok": True,
                    "app": "autobot-bailey",
                    "app_name": _project_name_for_user(user),
                    "app_path": _project_path_for_user(user),
                    "engine": "baileys",
                    "login_required": True,
                    "user": user,
                    "api_keys_configured": bool(user_keys),
                    "api_keys_count": len(user_keys),
                    "active_model": key_st.get("active_model") or "",
                    "pause_mode": pause_mode,
                    "location": Config.get_live_location(db=db, user_id=user["id"]),
                    "bot_settings": live_settings,
                    "owner_takeover_sec": int(live_settings.get("dm_cooldown_sec", 35)),
                    "group_cooldown_sec": int(live_settings.get("group_cooldown_sec", 15)),
                    "worker": worker_st,
                    "pacer": pacer.get_stats(),
                    "activity": activity,
                    "token_usage": db.get_token_usage_summary(limit_recent=25),
                    "bot_replies_summary": db.get_bot_replies_pulse(),
                })

            if path_only == "/api/tokens":
                user = self._require_auth()
                if not user:
                    return
                limit_q = 50
                try:
                    limit_q = max(5, min(200, int(query_params.get("limit", ["50"])[0])))
                except Exception:
                    limit_q = 50
                return self._send_json(200, {"ok": True, **db.get_token_usage_summary(limit_recent=limit_q)})

            if path_only == "/api/tokens/pdf":
                user = self._require_auth()
                if not user:
                    return
                pdf_path, _, _ = _create_token_usage_pdf(
                    title=f"{_project_name_for_user(user)} Token Usage Audit",
                    limit_recent=60,
                )
                if not pdf_path or not os.path.exists(pdf_path):
                    return self._send_json(500, {"ok": False, "error": "Could not generate Token Usage PDF."})
                with open(pdf_path, "rb") as pf:
                    pdf_bytes = pf.read()
                dl_name = os.path.basename(pdf_path)
                self.send_response(200)
                self.send_header("Content-Type", "application/pdf")
                self.send_header("Content-Disposition", f'attachment; filename="{dl_name}"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(pdf_bytes)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(pdf_bytes)
                return

            if path_only == "/api/automation/config":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                api_key, env_locked = _get_or_create_automation_key(rotate=False)
                pub_dom = str(os.getenv("RAILWAY_PUBLIC_DOMAIN") or "").strip()
                host_hdr = str(self.headers.get("Host") or "").strip()
                if pub_dom:
                    base_url = f"https://{pub_dom}"
                elif host_hdr:
                    proto = str(self.headers.get("X-Forwarded-Proto") or "http").strip()
                    base_url = f"{proto}://{host_hdr}"
                else:
                    base_url = "https://autobot-web-production-215cee2a.up.railway.app"
                return self._send_json(200, {
                    "ok": True,
                    "base_url": base_url,
                    "endpoint_admin": f"{base_url}/api/admin/notify",
                    "endpoint_send": f"{base_url}/api/send",
                    "api_key": api_key,
                    "env_locked": env_locked,
                })

            if path_only == "/api/ai-news/config":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                bs = Config.get_bot_settings(db=db)
                return self._send_json(200, {
                    "ok": True,
                    "ai_news_enabled": bool(bs.get("ai_news_enabled", True)),
                    "ai_news_time_wat": str(bs.get("ai_news_time_wat") or "08:00"),
                    "ai_news_scope": str(bs.get("ai_news_scope") or "google_ai"),
                    "ai_news_mode": str(bs.get("ai_news_mode") or "grounded_ai"),
                    "ai_news_include_links": bool(bs.get("ai_news_include_links", True)),
                    "last_sent_date": str(db.get_state("ai_news_last_sent_date", "") or ""),
                    "last_sent_wat": str(db.get_state("ai_news_last_sent_wat", "") or ""),
                    "last_preview": str(db.get_state("ai_news_last_preview", "") or ""),
                })

            if path_only == "/api/commitments":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                st_q = str((query_params.get("status") or ["all"])[0] or "all").strip().lower()
                try:
                    lim = int((query_params.get("limit") or ["80"])[0] or 80)
                except Exception:
                    lim = 80
                rows = db.list_commitments(status=st_q, limit=lim)
                open_cnt = db.count_open_commitments()
                bs = Config.get_bot_settings(db=db)
                return self._send_json(200, {
                    "ok": True,
                    "enabled": bool(bs.get("commitment_tracker_enabled", True)),
                    "open_count": open_cnt,
                    "commitments": rows,
                })

            if path_only == "/api/groups/digest/config":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                bs = Config.get_bot_settings(db=db)
                active_grps = db.list_active_groups_since(hours=48, min_messages=1)
                return self._send_json(200, {
                    "ok": True,
                    "group_digest_enabled": bool(bs.get("group_digest_enabled", False)),
                    "group_digest_time_wat": str(bs.get("group_digest_time_wat") or "21:00"),
                    "group_digest_groups": list(bs.get("group_digest_groups") or []),
                    "last_sent_date": str(db.get_state("group_digest_last_sent_date", "") or ""),
                    "active_groups": active_grps[:20],
                })

            if path_only == "/api/mobile/overview":
                user = self._require_auth()
                if not user:
                    return
                st = bot.get_status()
                st_counts = db.get_whatsapp_status_counts() if hasattr(db, "get_whatsapp_status_counts") else {}
                br_list, br_counts = db.list_bot_replies(limit=4) if hasattr(db, "list_bot_replies") else ([], {})
                _, al_counts = db.list_admin_alerts_vault(limit=1) if hasattr(db, "list_admin_alerts_vault") else ([], {})
                key_st = processor.brain.get_key_status() if hasattr(processor, "brain") else {}
                user_keys = Config.get_api_key_entries(db=db, user_id=user["id"])
                live_settings = Config.get_bot_settings(db=db, user_id=user["id"])
                tok_sum = db.get_token_usage_summary(limit_recent=1) if hasattr(db, "get_token_usage_summary") else {}
                tok_today = (tok_sum or {}).get("today") or {}
                recent_replies = []
                for row in (br_list or [])[:3]:
                    recent_replies.append({
                        "chat_name": str(row.get("chat_name") or ""),
                        "sender": str(row.get("sender") or ""),
                        "is_group": bool(row.get("is_group")),
                        "reply_text": str(row.get("reply_text") or "")[:140],
                        "wat_time": str(row.get("wat_time") or ""),
                        "reply_kind": str(row.get("reply_kind") or "text"),
                        "reply_reason": str(row.get("reply_reason") or ""),
                        "quote_text": str(row.get("quote_text") or "")[:140],
                        "status": str(row.get("status") or ""),
                    })
                return self._send_json(200, {
                    "ok": True,
                    "worker_status": st.get("status", "STARTING"),
                    "connected": bool(st.get("connected")),
                    "paused": bool(pause_mode),
                    "pause_mode": pause_mode or "",
                    "saved_statuses": int((st_counts or {}).get("total", 0) or 0),
                    "open_commitments": int(db.count_open_commitments() if hasattr(db, "count_open_commitments") else 0),
                    "bot_replies_today": int((br_counts or {}).get("today", 0) or 0),
                    "alerts_total": int((al_counts or {}).get("total", 0) or 0),
                    "active_model": str((key_st or {}).get("active_model") or ""),
                    "api_keys_count": len(user_keys or []),
                    "tokens_today": int(tok_today.get("total_tokens", 0) or 0),
                    "calls_today": int(tok_today.get("calls", 0) or 0),
                    "status_saver_enabled": bool(live_settings.get("status_saver_enabled", False)),
                    "status_stealth_mode": bool(live_settings.get("status_stealth_mode", True)),
                    "recent_replies": recent_replies,
                })

            if path_only.startswith("/assets/parallax/"):
                fname = os.path.basename(urllib.parse.unquote(path_only[len("/assets/parallax/"):]))
                if (
                    fname
                    and re.match(r"^[a-zA-Z0-9._-]+$", fname)
                    and fname.lower().endswith((".webp", ".png", ".jpg", ".jpeg"))
                ):
                    asset_path = os.path.join(bot.project_dir, "assets", "parallax", fname)
                    if os.path.isfile(asset_path):
                        data = open(asset_path, "rb").read()
                        ext_l = os.path.splitext(fname)[1].lower()
                        ctype = (
                            "image/webp" if ext_l == ".webp"
                            else ("image/png" if ext_l == ".png" else "image/jpeg")
                        )
                        self.send_response(200)
                        self.send_header("Content-Type", ctype)
                        self.send_header("Cache-Control", "public, max-age=300, must-revalidate")
                        self.send_header("Content-Length", str(len(data)))
                        self.end_headers()
                        if self.command != "HEAD":
                            self.wfile.write(data)
                        return
                self.send_response(404)
                self.end_headers()
                return

            if path_only == "/qr.png":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                if os.path.exists(qr_path):
                    data = open(qr_path, "rb").read()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)
                else:
                    self.send_response(404)
                    self.end_headers()
                return

            self.send_response(404)
            self.end_headers()

        def _handle_delete_place(self, user: dict, pid_int: int):
            uid = int(user["id"])
            deleted = db.delete_user_place(uid, pid_int)
            if not deleted:
                return self._send_json(404, {"ok": False, "error": "Saved place not found."})
            with location_cache_lock:
                _LAST_GPS_POST_CACHE.pop(uid, None)
            uloc = db.get_user_location(uid)
            info = Config.get_live_location(db=db, user_id=uid)
            if uloc.get("lat") is not None and uloc.get("lon") is not None:
                try:
                    resolved = Config.reverse_geocode_coords(uloc["lat"], uloc["lon"], db=db, user_id=uid)
                    if resolved and resolved.lower() != str(uloc.get("location") or "").lower():
                        info = Config.set_live_location(
                            label=resolved,
                            lat=uloc["lat"],
                            lon=uloc["lon"],
                            source="gps",
                            db=db,
                            user_id=uid,
                        )
                        record_activity("sys", "Location", f"@{user['username']} re-resolved to '{info['location']}' after removing spot")
                except Exception:
                    pass
            print(f"   📍 [Location] @{user['username']} (uid={uid}) deleted place id={pid_int} -> now '{info.get('location')}'")
            return self._send_json(200, {"ok": True, **info, "places": db.list_user_places(uid)})

        def do_DELETE(self):
            parsed = urllib.parse.urlparse(self.path or "/")
            path_only = parsed.path
            query_params = urllib.parse.parse_qs(parsed.query)
            if path_only == "/api/keys" or path_only.startswith("/api/keys/"):
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                path_id = urllib.parse.unquote(path_only[len("/api/keys/"):]).strip() if path_only.startswith("/api/keys/") else ""
                return self._handle_delete_keys(user, payload, query_params, path_id=path_id)
            if path_only == "/api/location/places" or path_only.startswith("/api/location/places/"):
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                pid = payload.get("id") or (path_only[len("/api/location/places/"):].strip() if path_only.startswith("/api/location/places/") else "") or query_params.get("id", [""])[0]
                try:
                    pid_int = int(pid)
                except Exception:
                    return self._send_json(400, {"ok": False, "error": "Provide a valid place id."})
                return self._handle_delete_place(user, pid_int)
            self.send_response(404)
            self.end_headers()

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path or "/")
            path_only = parsed.path
            query_params = urllib.parse.parse_qs(parsed.query)

            # --- AUTHENTICATION ENDPOINTS (PUBLIC) ---
            if path_only == "/api/auth/register":
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                username = str(payload.get("username") or "").strip()
                password = str(payload.get("password") or "")
                display_name = str(payload.get("display_name") or "").strip()
                device_name = str(payload.get("device_name") or self.headers.get("User-Agent") or "device")[:80]

                user, create_err = db.create_user(username, password, display_name=display_name)
                if create_err or not user:
                    return self._send_json(400, {"ok": False, "error": create_err or "Could not register account."})

                token = db.create_session(user["id"], device_name=device_name)
                if user.get("role") == "owner":
                    Config.reload_api_keys(db=db)
                    processor.brain.reload_keys(db=db)
                record_activity("sys", "Account", f"New {user['role']} account created: @{user['username']}")
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "token": token,
                        "user": user,
                        "app_name": _project_name_for_user(user),
                        "app_path": _project_path_for_user(user),
                        "message": f"Welcome to {_project_name_for_user(user)}, {user['display_name']}!",
                    },
                    extra_headers=[self._session_cookie_header(token)],
                )

            if path_only == "/api/auth/login":
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                username = str(payload.get("username") or "").strip()
                password = str(payload.get("password") or "")
                device_name = str(payload.get("device_name") or self.headers.get("User-Agent") or "device")[:80]

                user = db.authenticate_user(username, password)
                if not user:
                    return self._send_json(401, {"ok": False, "error": "Invalid username or password."})

                token = db.create_session(user["id"], device_name=device_name)
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "token": token,
                        "user": user,
                        "app_name": _project_name_for_user(user),
                        "app_path": _project_path_for_user(user),
                        "message": f"Signed in to {_project_name_for_user(user)} as @{user['username']}.",
                    },
                    extra_headers=[self._session_cookie_header(token)],
                )

            if path_only == "/api/auth/profile":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                new_display = str(payload.get("display_name") or payload.get("name") or "").strip()
                updated_user, upd_err = db.update_user_display_name(int(user["id"]), new_display)
                if upd_err or not updated_user:
                    return self._send_json(400, {"ok": False, "error": upd_err or "Could not update name."})
                app_name = _project_name_for_user(updated_user)
                app_path = _project_path_for_user(updated_user)
                record_activity("sys", "Account", f"@{updated_user['username']} updated app name to {app_name} ({app_path})")
                return self._send_json(
                    200,
                    {
                        "ok": True,
                        "user": updated_user,
                        "app_name": app_name,
                        "app_path": app_path,
                        "message": f"App renamed to {app_name} ({app_path})!",
                    },
                )

            if path_only == "/api/auth/logout":
                tok = self._extract_session_token()
                if tok:
                    db.delete_session(tok)
                return self._send_json(
                    200,
                    {"ok": True, "message": "Signed out."},
                    extra_headers=[self._session_cookie_header("", clear=True)],
                )

            # --- AUTHENTICATED USER CONTROLS ---
            if path_only == "/api/pause":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                set_pause("pause", "monitor")
                return self._send_json(200, {"ok": True, "pause_mode": pause_mode})
            if path_only == "/api/resume":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                set_pause("resume", "monitor")
                return self._send_json(200, {"ok": True, "pause_mode": pause_mode})
            if path_only == "/api/location":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                uid = int(user["id"])
                raw_label = str(payload.get("location") or payload.get("label") or "").strip()
                raw_lat = payload.get("lat")
                raw_lon = payload.get("lon")
                raw_acc = payload.get("accuracy_m") if payload.get("accuracy_m") is not None else payload.get("accuracy")
                acc_val = None
                if raw_acc is not None and str(raw_acc) != "":
                    try:
                        parsed_acc = float(raw_acc)
                        if parsed_acc >= 0 and parsed_acc < 1_000_000:
                            acc_val = parsed_acc
                    except Exception:
                        acc_val = None
                lat_val = None
                lon_val = None
                if raw_lat is not None and raw_lon is not None and str(raw_lat) != "" and str(raw_lon) != "":
                    try:
                        lat_val = float(raw_lat)
                        lon_val = float(raw_lon)
                        if not (-90.0 <= lat_val <= 90.0 and -180.0 <= lon_val <= 180.0):
                            return self._send_json(400, {"ok": False, "error": "Invalid GPS coordinates."})
                    except Exception:
                        return self._send_json(400, {"ok": False, "error": "Invalid GPS coordinates."})
                if not raw_label and (lat_val is None or lon_val is None):
                    return self._send_json(400, {"ok": False, "error": "Provide a location name or GPS coordinates (lat, lon)."})
                source = str(payload.get("source") or ("gps" if lat_val is not None else "manual")).strip().lower()
                save_as_lodge = bool(payload.get("save_as_lodge"))
                if save_as_lodge:
                    if lat_val is None or lon_val is None:
                        return self._send_json(400, {"ok": False, "error": "GPS coordinates are required to save your lodge spot."})
                    # Remove any conflicting 'home'/'my house' pin at the exact same spot (<150m)
                    for existing_p in db.list_user_places(uid):
                        try:
                            if Config.is_home_location(existing_p.get("name")) and Config._haversine_meters(
                                lat_val, lon_val, float(existing_p["lat"]), float(existing_p["lon"])
                            ) <= 150.0:
                                db.delete_user_place(uid, int(existing_p["id"]))
                        except Exception:
                            pass
                    info = Config.set_lodge_coords(lat_val, lon_val, db=db, user_id=uid)
                    with location_cache_lock:
                        _LAST_GPS_POST_CACHE.pop(uid, None)
                    print(f"   📍 [Location] @{user['username']} (uid={uid}) saved lodge spot ({lat_val:.5f},{lon_val:.5f}, acc={acc_val})")
                    record_activity("sys", "Location", f"@{user['username']} saved lodge spot — replies \"I'm in my lodge.\"")
                    return self._send_json(200, {
                        "ok": True,
                        **info,
                        "message": "Saved! Whenever you're here, Udo will reply: \"I'm in my lodge.\".",
                    })
                prev_loc_info = Config.get_live_location(db=db, user_id=uid)
                prev_loc_name = str(prev_loc_info.get("location") or "").strip()
                now_ts = time.time()

                # Hold existing location when a background GPS fix is wildly coarse (e.g. >800m cell-tower jump)
                if (
                    source == "gps"
                    and not raw_label
                    and acc_val is not None
                    and acc_val > 800.0
                    and prev_loc_info.get("configured")
                ):
                    print(
                        f"   📍 [Location] @{user['username']} (uid={uid}) ignored coarse GPS fix "
                        f"acc={acc_val:.0f}m > 800m (kept '{prev_loc_name}')"
                    )
                    return self._send_json(200, {
                        "ok": True,
                        **prev_loc_info,
                        "ignored_coarse": True,
                        "message": f"Kept \"{prev_loc_info['reply_preview']}\" (weak GPS accuracy ±{int(acc_val)}m)",
                    })

                # Server-side GPS spam shield: absorb rapid-fire / jittering GPS pings (e.g. phone cell vs GPS ping-pong)
                if source == "gps" and not raw_label and lat_val is not None and lon_val is not None:
                    with location_cache_lock:
                        cached_gps = _LAST_GPS_POST_CACHE.get(uid)
                    if cached_gps:
                        age_s = now_ts - float(cached_gps.get("updated_at") or 0.0)
                        try:
                            moved_m = Config._haversine_meters(
                                lat_val, lon_val, float(cached_gps["lat"]), float(cached_gps["lon"])
                            )
                        except Exception:
                            moved_m = 9999.0
                        if age_s < 60.0 and moved_m < 400.0 and cached_gps.get("info"):
                            cached_info = cached_gps["info"]
                            return self._send_json(200, {
                                "ok": True,
                                **cached_info,
                                "deduped": True,
                                "message": f"Location synced: \"{cached_info['reply_preview']}\"",
                            })

                geo_diag = {}
                if not raw_label and lat_val is not None and lon_val is not None:
                    resolved_name = Config.reverse_geocode_coords(
                        lat_val,
                        lon_val,
                        db=db,
                        user_id=uid,
                        accuracy_m=acc_val,
                        diag=geo_diag,
                    )
                    if not resolved_name:
                        return self._send_json(422, {
                            "ok": False,
                            "error": "Couldn't detect the neighborhood name automatically. Tap a quick place button or pin this spot.",
                        })
                    raw_label = resolved_name
                info = Config.set_live_location(
                    label=raw_label,
                    lat=lat_val,
                    lon=lon_val,
                    source=source,
                    db=db,
                    user_id=uid,
                )
                src_pretty = "GPS Area" if source == "gps" else "Manual"
                new_loc_name = str(info.get("location") or "").strip()
                place_changed = new_loc_name.lower() != prev_loc_name.lower()
                should_log_activity = (source != "gps") or place_changed
                with location_cache_lock:
                    prev_logged_at = float((_LAST_GPS_POST_CACHE.get(uid) or {}).get("logged_at") or 0.0)
                    if not should_log_activity and (now_ts - prev_logged_at) >= 1800.0:
                        should_log_activity = True
                    if lat_val is not None and lon_val is not None and source == "gps":
                        _LAST_GPS_POST_CACHE[uid] = {
                            "lat": lat_val,
                            "lon": lon_val,
                            "updated_at": now_ts,
                            "logged_at": now_ts if should_log_activity else prev_logged_at,
                            "info": dict(info),
                        }
                    else:
                        _LAST_GPS_POST_CACHE.pop(uid, None)
                near_pin = geo_diag.get("nearest_pin")
                near_dist = geo_diag.get("nearest_dist_m")
                miss_note = ""
                if near_pin and near_dist is not None and near_dist <= 1500.0 and geo_diag.get("resolver") != "saved_pin":
                    miss_note = f" | missed '{near_pin}' (dist={near_dist}m > rad={geo_diag.get('nearest_rad_m')}m)"
                if should_log_activity or miss_note:
                    print(
                        f"   📍 [Location] @{user['username']} (uid={uid}) '{prev_loc_name}' -> '{new_loc_name}' "
                        f"({src_pretty}, via={geo_diag.get('resolver') or source}, acc={acc_val}){miss_note}"
                    )
                if should_log_activity:
                    record_activity("sys", "Location", f"@{user['username']} -> '{info['location']}' ({src_pretty}) -> \"{info['reply_preview']}\"")
                return self._send_json(200, {
                    "ok": True,
                    **info,
                    "message": f"Updated! Udo will now reply: \"{info['reply_preview']}\"",
                })
            if path_only == "/api/location/places":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                uid = int(user["id"])
                name = Config.normalize_simple_location(str(payload.get("name") or payload.get("label") or ""))
                if not name:
                    return self._send_json(400, {"ok": False, "error": "Enter a short place name (e.g. home, my house, my lodge, school, Orba, Hilltop)."})
                try:
                    lat_val = float(payload.get("lat"))
                    lon_val = float(payload.get("lon"))
                    radius_m = float(payload.get("radius_m") or 260.0)
                    if not (-90.0 <= lat_val <= 90.0 and -180.0 <= lon_val <= 180.0):
                        raise ValueError("out of range")
                except Exception:
                    return self._send_json(400, {"ok": False, "error": "Valid GPS coordinates (lat, lon) are required."})
                radius_m = max(40.0, min(radius_m, 3000.0))
                # If pinning family house / home at coordinates where 'my lodge' was accidentally saved (<150m), clear that overlapping lodge spot
                if Config.is_home_location(name):
                    lodge_c = Config.get_lodge_coords(db=db, user_id=uid)
                    if lodge_c and Config._haversine_meters(lat_val, lon_val, lodge_c["lat"], lodge_c["lon"]) <= 150.0:
                        db.clear_user_lodge_coords(uid)
                elif Config.is_lodge_location(name):
                    for existing_p in db.list_user_places(uid):
                        try:
                            if Config.is_home_location(existing_p.get("name")) and Config._haversine_meters(
                                lat_val, lon_val, float(existing_p["lat"]), float(existing_p["lon"])
                            ) <= 150.0:
                                db.delete_user_place(uid, int(existing_p["id"]))
                        except Exception:
                            pass
                saved = db.upsert_user_place(uid, name, lat_val, lon_val, radius_m=radius_m)
                if Config.is_lodge_location(name):
                    info = Config.set_lodge_coords(lat_val, lon_val, db=db, user_id=uid)
                else:
                    info = Config.set_live_location(label=name, lat=lat_val, lon=lon_val, source="gps", db=db, user_id=uid)
                # Always invalidate the 60s GPS dedupe cache so an immediate follow-up ping never snaps back to the old cached place
                with location_cache_lock:
                    _LAST_GPS_POST_CACHE.pop(uid, None)
                owner_u = db.get_owner_user()
                is_owner = (owner_u is None) or (int(owner_u["id"]) == uid)
                print(
                    f"   📍 [Location] @{user['username']} (uid={uid}, owner={is_owner}) pinned '{name}' "
                    f"at ({lat_val:.5f},{lon_val:.5f}, rad={radius_m:.0f}m) -> '{info.get('location')}'"
                )
                record_activity("sys", "Location", f"@{user['username']} pinned spot '{name}' -> \"{info['reply_preview']}\"")
                return self._send_json(200, {
                    "ok": True,
                    "place": saved,
                    "places": db.list_user_places(uid),
                    **info,
                    "message": f"Pinned '{name}'! Whenever you're here, Udo will reply: \"{info['reply_preview']}\"",
                })
            if path_only == "/api/location/places/delete":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                try:
                    pid_int = int(payload.get("id"))
                except Exception:
                    return self._send_json(400, {"ok": False, "error": "Provide a valid place id."})
                return self._handle_delete_place(user, pid_int)
            if path_only == "/api/settings":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                uid = int(user["id"])
                if payload.get("reset"):
                    updates = dict(db.DEFAULT_BOT_SETTINGS)
                else:
                    updates = payload
                saved = Config.save_bot_settings(updates, db=db, user_id=uid)
                if user.get("role") == "owner":
                    processor.owner_takeover_sec = int(saved.get("dm_cooldown_sec", 35))
                    threading.Thread(target=_sync_status_config_to_worker, args=(saved,), daemon=True).start()
                record_activity(
                    "sys",
                    "Settings",
                    f"@{user['username']} updated prompt/behavior (group pause {saved['group_cooldown_sec']}s, DM pause {saved['dm_cooldown_sec']}s, engagement: {saved['group_engagement']}, vibe: {saved['vibe_style']})",
                )
                return self._send_json(200, {
                    "ok": True,
                    "settings": saved,
                    "defaults": dict(db.DEFAULT_BOT_SETTINGS),
                    "message": "Bot prompt & behavior settings saved and applied live.",
                })
            if path_only == "/api/groups/mode":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                gjid = str(payload.get("group_jid") or payload.get("jid") or "").strip()
                gname = str(payload.get("group_name") or payload.get("name") or "").strip()
                mode = str(payload.get("mode") or payload.get("manual_mode") or "auto").strip().lower()
                if not gjid and not gname:
                    return self._send_json(400, {"ok": False, "error": "Provide a group_jid or group_name."})
                if mode not in ("auto", "active", "mentions_only", "archived", "muted"):
                    return self._send_json(400, {"ok": False, "error": "Invalid mode. Use auto, active, mentions_only, archived, or muted."})
                updated = db.set_group_mode(gjid, mode, group_name=gname)
                label_map = {
                    "auto": "Auto-Learn",
                    "active": "Always Active",
                    "mentions_only": "Mentions Only",
                    "archived": "Archived (0 AI)",
                    "muted": "Muted",
                }
                disp_name = updated.get("group_name") or gname or gjid
                record_activity(
                    "sys",
                    disp_name,
                    f"@{user['username']} set group mode to {label_map.get(mode, mode)}",
                )
                return self._send_json(200, {
                    "ok": True,
                    "group": updated,
                    "message": f"'{disp_name}' set to {label_map.get(mode, mode)}.",
                })
            if path_only == "/api/contacts/rule":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                cname = str(payload.get("name") or payload.get("display_name") or "").strip()
                ckey = str(payload.get("key") or payload.get("contact_key") or "").strip()
                cjid = str(payload.get("jid") or "").strip()
                cphone = str(payload.get("phone") or "").strip()
                mode = str(payload.get("mode") or "auto").strip().lower()
                no_pidgin = bool(payload.get("no_pidgin", False))
                relationship = str(payload.get("relationship") or "").strip()
                custom_rule = str(payload.get("custom_rule") or "").strip()
                if not cname and not ckey:
                    return self._send_json(400, {"ok": False, "error": "Provide a contact name."})
                if mode not in ("auto", "observe_only", "vip_instant", "formal_elder", "vip_hold", "muted"):
                    return self._send_json(400, {"ok": False, "error": "Invalid mode. Use auto, observe_only, vip_instant, formal_elder, vip_hold, or muted."})
                saved = db.upsert_contact_rule(
                    display_name=cname or ckey,
                    contact_key=ckey,
                    jid=cjid,
                    phone=cphone,
                    mode=mode,
                    no_pidgin=no_pidgin,
                    relationship=relationship,
                    custom_rule=custom_rule,
                )
                if not saved:
                    return self._send_json(400, {"ok": False, "error": "Could not save contact rule."})
                record_activity("sys", saved["display_name"], f"@{user['username']} updated contact rule (mode={mode}, no_pidgin={no_pidgin})")
                return self._send_json(200, {
                    "ok": True,
                    "rule": saved,
                    "message": f"Saved rule for '{saved['display_name']}'.",
                })
            if path_only == "/api/contacts/fact/add":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                cname = str(payload.get("name") or payload.get("key") or "").strip()
                fact = str(payload.get("fact") or "").strip()[:300]
                if not cname or not fact:
                    return self._send_json(400, {"ok": False, "error": "Provide both contact name and fact."})
                added = db.add_fact(cname, fact)
                facts_now = db.get_facts_list(cname)
                record_activity("sys", cname, f"@{user['username']} saved memory: {fact[:80]}")
                return self._send_json(200, {
                    "ok": True,
                    "added": bool(added),
                    "facts": facts_now,
                    "message": f"Memory saved for '{cname}'." if added else "That memory already exists.",
                })
            if path_only == "/api/contacts/fact/delete":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                cname = str(payload.get("name") or payload.get("key") or "").strip()
                fact = str(payload.get("fact") or "").strip()
                if not cname or not fact:
                    return self._send_json(400, {"ok": False, "error": "Provide both contact name and fact."})
                deleted = db.delete_fact(cname, fact)
                facts_now = db.get_facts_list(cname)
                return self._send_json(200, {
                    "ok": True,
                    "deleted": bool(deleted),
                    "facts": facts_now,
                    "message": "Memory removed." if deleted else "Memory not found.",
                })
            if path_only == "/api/statuses/config":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                updates = {}
                for k in ("status_saver_enabled", "status_stealth_mode", "status_forward_admin", "status_watch_contacts"):
                    if k in payload:
                        updates[k] = payload[k]
                saved = Config.save_bot_settings(updates, db=db, user_id=int(user["id"]))
                sync_res = _sync_status_config_to_worker(saved)
                record_activity(
                    "sys",
                    "Status Saver",
                    f"Saver={'ON' if saved.get('status_saver_enabled') else 'OFF'}, Stealth={'ON' if saved.get('status_stealth_mode') else 'OFF'}, AdminFwd={'ON' if saved.get('status_forward_admin') else 'OFF'}",
                )
                return self._send_json(200, {
                    "ok": True,
                    "settings": {
                        "status_saver_enabled": bool(saved.get("status_saver_enabled", False)),
                        "status_stealth_mode": bool(saved.get("status_stealth_mode", True)),
                        "status_forward_admin": bool(saved.get("status_forward_admin", False)),
                        "status_watch_contacts": saved.get("status_watch_contacts") or [],
                    },
                    "worker_synced": bool((sync_res or {}).get("ok")),
                })
            if path_only == "/api/statuses/forward":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                sid = payload.get("id")
                row = db.get_whatsapp_status_by_id(sid)
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Status not found."})
                ok_fwd = processor.forward_status_to_admin(row)
                return self._send_json(200 if ok_fwd else 500, {
                    "ok": bool(ok_fwd),
                    "message": f"Sent {row.get('sender_name') or 'contact'}'s status to Nexus-prime." if ok_fwd else "Could not forward status right now.",
                })
            if path_only == "/api/statuses/mark-seen":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                row = db.get_whatsapp_status_by_id(payload.get("id"))
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Status not found."})
                participant = row.get("raw_participant") or row.get("sender_jid") or ""
                res = bot.mark_status_seen(row.get("msg_id") or "", participant)
                if (res or {}).get("ok"):
                    db.mark_whatsapp_status_viewed(int(row["id"]))
                    record_activity("sys", "Status Marked Seen", f"{row.get('sender_name') or 'contact'} (#{row['id']})")
                    return self._send_json(200, {"ok": True, "message": "Marked as seen on WhatsApp."})
                return self._send_json(502, {"ok": False, "error": str((res or {}).get("error") or "Worker could not mark seen.")})
            if path_only == "/api/statuses/delete":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                if bool(payload.get("all")):
                    files = db.clear_all_whatsapp_statuses()
                    for fp in files:
                        try:
                            ap = os.path.abspath(fp)
                            if (ap == status_dir or ap.startswith(status_dir + os.sep)) and os.path.exists(ap):
                                os.remove(ap)
                        except Exception:
                            pass
                    return self._send_json(200, {"ok": True, "cleared": len(files), "message": "All saved statuses cleared."})
                ok_del, fp = db.delete_whatsapp_status(payload.get("id"))
                if ok_del and fp:
                    try:
                        ap = os.path.abspath(fp)
                        if (ap == status_dir or ap.startswith(status_dir + os.sep)) and os.path.exists(ap):
                            os.remove(ap)
                    except Exception:
                        pass
                return self._send_json(200, {"ok": bool(ok_del), "message": "Status deleted." if ok_del else "Status not found."})
            if path_only == "/api/alerts/token-cards":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                enabled = bool(payload.get("enabled", False))
                saved = Config.save_bot_settings({"media_token_cards_enabled": enabled}, db=db, user_id=int(user["id"]))
                record_activity(
                    "sys",
                    "Alerts",
                    f"Media token WhatsApp cards -> Admin set to {'ON' if saved.get('media_token_cards_enabled') else 'OFF'}",
                )
                return self._send_json(200, {
                    "ok": True,
                    "media_token_cards_enabled": bool(saved.get("media_token_cards_enabled", False)),
                    "message": "Media token cards to Admin turned ON." if enabled else "Media token cards silenced (still logging silently to Dashboard & PDF).",
                })
            if path_only == "/api/alerts/reply":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                row = db.get_admin_alert_by_id(payload.get("id"))
                out_text = str(payload.get("text") or "").strip()
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Alert not found."})
                if not out_text:
                    return self._send_json(400, {"ok": False, "error": "Type a reply message first."})
                src_chat = str(row.get("source_chat") or "").strip()
                src_jid = str(row.get("source_jid") or "").strip()
                src_is_grp = bool(row.get("is_group", False)) or src_jid.endswith("@g.us")
                src_msg_id = str(row.get("source_msg_id") or "").strip()
                src_text = str(row.get("source_text") or "").strip()
                src_sender = str(row.get("sender") or src_chat).strip()
                ok_s, target_jid, canonical_name, send_err = bot.send_text_to_target(
                    src_chat,
                    out_text,
                    target_jid_override=src_jid,
                    reply_to_id=src_msg_id,
                    expected_quote_text=src_text,
                    is_group=src_is_grp,
                    require_quote=bool(src_is_grp and src_msg_id),
                    allow_same_chat=True,
                )
                if not ok_s:
                    return self._send_json(502, {"ok": False, "error": f"Send failed ({send_err or 'unknown'})."})
                final_chat = canonical_name or src_chat
                try:
                    q_line = f"{src_sender}|{src_text[:120]}" if src_text else None
                    processor.brain.history.save_chat(final_chat, "Me", out_text, quote=q_line)
                except Exception:
                    pass
                processor.record_dashboard_manual_send(target_jid or src_jid, is_group=src_is_grp)
                db.mark_admin_alert_replied(int(row["id"]))
                record_activity("out", f"Vault -> {final_chat}", out_text)
                return self._send_json(200, {
                    "ok": True,
                    "chat": final_chat,
                    "message": f"Replied to {final_chat}.",
                })
            if path_only == "/api/alerts/analyze":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                row = db.get_admin_alert_by_id(payload.get("id"))
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Alert not found."})
                ok_a, kind, text_out, ana_err = processor.analyze_alert_media_on_demand(row)
                if not ok_a:
                    return self._send_json(400, {"ok": False, "error": ana_err or "Analysis failed."})
                return self._send_json(200, {
                    "ok": True,
                    "kind": kind,
                    "analysis": text_out,
                })
            if path_only == "/api/alerts/delete":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                if bool(payload.get("all")):
                    n = db.clear_admin_alerts()
                    return self._send_json(200, {"ok": True, "cleared": n, "message": f"Cleared {n} alert(s)."})
                ok_del = db.delete_admin_alert(payload.get("id"))
                return self._send_json(200, {"ok": bool(ok_del), "message": "Alert deleted." if ok_del else "Alert not found."})
            if path_only == "/api/bot-replies/followup":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                row = db.get_bot_reply_by_id(payload.get("id"))
                out_text = str(payload.get("text") or "").strip()
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Bot reply entry not found."})
                if not out_text:
                    return self._send_json(400, {"ok": False, "error": "Type a follow-up or correction message first."})
                src_chat = str(row.get("chat_name") or "").strip()
                src_jid = str(row.get("chat_jid") or "").strip()
                src_is_grp = bool(row.get("is_group", False)) or src_jid.endswith("@g.us")
                src_msg_id = str(row.get("incoming_msg_id") or "").strip()
                src_text = str(row.get("incoming_text") or "").strip()
                src_sender = str(row.get("sender") or src_chat).strip()
                use_quote = bool(payload.get("quote", src_is_grp))
                ok_s, target_jid, canonical_name, send_err = bot.send_text_to_target(
                    src_chat,
                    out_text,
                    target_jid_override=src_jid,
                    reply_to_id=(src_msg_id if use_quote else ""),
                    expected_quote_text=(src_text if use_quote else ""),
                    is_group=src_is_grp,
                    require_quote=False,
                    allow_same_chat=True,
                )
                if not ok_s:
                    return self._send_json(502, {"ok": False, "error": f"Send failed ({send_err or 'unknown'})."})
                final_chat = canonical_name or src_chat
                try:
                    q_line = f"{src_sender}|{src_text[:120]}" if (use_quote and src_text) else None
                    processor.brain.history.save_chat(final_chat, "Me", out_text, quote=q_line)
                except Exception:
                    pass
                processor.record_dashboard_manual_send(target_jid or src_jid, is_group=src_is_grp)
                db.mark_bot_reply_followed_up(int(row["id"]), out_text)
                record_activity("out", f"Follow-Up -> {final_chat}", out_text)
                return self._send_json(200, {
                    "ok": True,
                    "chat": final_chat,
                    "followup_text": out_text,
                    "followup_wat_time": datetime.now(WAT_TZ).strftime("%I:%M %p WAT"),
                    "message": f"Sent follow-up to {final_chat}.",
                })
            if path_only == "/api/bot-replies/delete":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                if bool(payload.get("all")):
                    n = db.clear_bot_replies()
                    return self._send_json(200, {"ok": True, "cleared": n, "message": f"Cleared {n} bot reply entry(s)."})
                ok_del = db.delete_bot_reply(payload.get("id"))
                return self._send_json(200, {"ok": bool(ok_del), "message": "Entry removed." if ok_del else "Entry not found."})
            if path_only == "/api/bot-replies/unsend":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                row = db.get_bot_reply_by_id(payload.get("id"))
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Bot reply entry not found."})
                sent_id = str(row.get("sent_msg_id") or "").strip()
                src_jid = str(row.get("chat_jid") or "").strip()
                if not sent_id or not src_jid:
                    return self._send_json(400, {"ok": False, "error": "No WhatsApp message ID stored for this older reply."})
                ok_d, d_err = bot.delete_message(src_jid, sent_id)
                if not ok_d:
                    return self._send_json(502, {"ok": False, "error": f"Unsend failed ({d_err})."})
                db.mark_bot_reply_deleted(int(row["id"]))
                record_activity("sys", f"Unsent -> {row.get('chat_name')}", (row.get("reply_text") or "")[:120])
                return self._send_json(200, {"ok": True, "status": "deleted", "message": f"Deleted from WhatsApp in {row.get('chat_name')}."})
            if path_only == "/api/bot-replies/edit":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                row = db.get_bot_reply_by_id(payload.get("id"))
                new_text = str(payload.get("text") or "").strip()
                if not row:
                    return self._send_json(404, {"ok": False, "error": "Bot reply entry not found."})
                if not new_text:
                    return self._send_json(400, {"ok": False, "error": "Type the edited message first."})
                sent_id = str(row.get("sent_msg_id") or "").strip()
                src_jid = str(row.get("chat_jid") or "").strip()
                if not sent_id or not src_jid:
                    return self._send_json(400, {"ok": False, "error": "No WhatsApp message ID stored for this older reply."})
                ok_e, e_err = bot.edit_message(src_jid, sent_id, new_text)
                if not ok_e:
                    return self._send_json(502, {"ok": False, "error": f"Edit failed ({e_err}). WhatsApp only allows edits within ~15 mins — try Unsend instead."})
                db.mark_bot_reply_edited(int(row["id"]), new_text)
                record_activity("sys", f"Edited -> {row.get('chat_name')}", new_text[:120])
                return self._send_json(200, {"ok": True, "status": "edited", "reply_text": new_text, "message": f"Edited message in {row.get('chat_name')}."})
            if path_only == "/api/inbox/send":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                target = str(payload.get("target") or payload.get("chat") or "").strip()
                jid_ov = str(payload.get("jid") or "").strip()
                out_text = str(payload.get("text") or "").strip()
                if (not target and not jid_ov) or not out_text:
                    return self._send_json(400, {"ok": False, "error": "Choose a chat and enter a message."})
                is_grp = bool(payload.get("is_group", False)) or jid_ov.endswith("@g.us")
                ok_s, target_jid, canonical_name, send_err = bot.send_text_to_target(
                    target,
                    out_text,
                    target_jid_override=jid_ov,
                    is_group=is_grp,
                    allow_same_chat=True,
                )
                if not ok_s:
                    return self._send_json(502, {"ok": False, "error": f"Could not send message ({send_err or 'failed'})."})
                final_chat = canonical_name or target or target_jid
                try:
                    processor.brain.history.save_chat(final_chat, "Me", out_text)
                except Exception:
                    pass
                processor.record_dashboard_manual_send(target_jid or jid_ov, is_group=(is_grp or str(target_jid).endswith("@g.us")))
                record_activity("out", f"Inbox -> {final_chat}", out_text)
                return self._send_json(200, {
                    "ok": True,
                    "chat": final_chat,
                    "jid": target_jid,
                    "ts": datetime.now(WAT_TZ).strftime("%Y-%m-%d %H:%M"),
                    "message": f"Sent to {final_chat}.",
                })
            if path_only == "/api/keys":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                raw_keys = payload.get("keys")
                if raw_keys is None:
                    raw_keys = payload.get("api_keys")
                if raw_keys is None:
                    raw_keys = payload.get("api_key", "")
                label = str(payload.get("label") or "").strip()
                uid = int(user["id"])
                is_owner = user.get("role") == "owner"

                with keys_ctrl_lock:
                    result = Config.add_api_keys(raw_keys, label=label, db=db, user_id=uid)
                    if result["added"] == 0 and result["duplicates"] == 0:
                        return self._send_json(400, {
                            "ok": False,
                            "error": "Paste at least one valid Gemini API key (10+ characters, one per line or comma-separated).",
                            "invalid": result["invalid"],
                        })
                    if is_owner:
                        processor.brain.reload_keys(db=db)
                    if result["added"] > 0:
                        record_activity(
                            "sys",
                            "API Keys",
                            f"@{user['username']} added {result['added']} Gemini API key(s) ({result['total']} active)",
                        )
                    parts = []
                    if result["added"]:
                        parts.append(f"Added {result['added']} key(s)")
                    if result["duplicates"]:
                        parts.append(f"{result['duplicates']} duplicate(s) skipped")
                    if result["invalid"]:
                        parts.append(f"{result['invalid']} invalid entry(s) ignored")
                    msg = (". ".join(parts) + ".") if parts else "No changes made."
                    resp = _serialize_keys_payload(user_id=uid)
                    resp.update({
                        "added": result["added"],
                        "duplicates": result["duplicates"],
                        "invalid": result["invalid"],
                        "message": msg,
                    })
                    return self._send_json(200, resp)
            if path_only == "/api/keys/delete":
                user = self._require_auth()
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                return self._handle_delete_keys(user, payload, query_params)
            if path_only == "/api/keys/activate":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                uid = int(user["id"])
                with keys_ctrl_lock:
                    entries = Config.get_api_key_entries(db=db, user_id=uid)
                    target_idx = None
                    if payload.get("id"):
                        tid = str(payload.get("id")).strip()
                        for idx, entry in enumerate(entries):
                            if entry["id"] == tid:
                                target_idx = idx
                                break
                    elif payload.get("index") is not None:
                        try:
                            cand = int(payload.get("index"))
                            if 0 <= cand < len(entries):
                                target_idx = cand
                        except Exception:
                            target_idx = None
                    if target_idx is None:
                        return self._send_json(404, {"ok": False, "error": "API key not found."})
                    processor.brain.reload_keys(preferred_index=target_idx, db=db)
                    record_activity("sys", "API Keys", f"Switched active Gemini key to #{target_idx + 1}")
                    resp = _serialize_keys_payload(user_id=uid)
                    resp["message"] = f"Switched active key to #{target_idx + 1}."
                    return self._send_json(200, resp)
            if path_only == "/api/pair":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except Exception:
                    return self._send_json(400, {"ok": False, "error": "Invalid JSON body"})
                digits = _normalize_pair_phone(payload.get("phone") or "")
                if not digits:
                    return self._send_json(400, {"ok": False, "error": "Enter a valid WhatsApp phone number with country code (e.g. 2348012345678)."})
                comp_mode = str(payload.get("companion_mode") or "").strip().lower()
                comp_mode = comp_mode if comp_mode in ("web", "android") else ""
                effective_mode = comp_mode
                if not effective_mode:
                    try:
                        mode_file = os.path.join(os.path.dirname(auth_dir), "companion_mode.json")
                        if os.path.exists(mode_file):
                            with open(mode_file, "r", encoding="utf-8") as mf:
                                effective_mode = str(json.load(mf).get("mode") or "web").strip().lower()
                    except Exception:
                        effective_mode = "web"
                if effective_mode == "android":
                    return self._send_json(400, {
                        "ok": False,
                        "phone": digits,
                        "error": "WhatsApp does not support 8-digit phone-number pairing codes in Android Companion mode (returns error 400: bad-request). Scan the QR code to pair in Android Companion mode, or switch Companion Mode to Standard Web to use the 8-digit code.",
                    })
                record_activity("sys", "Pairing", f"Requesting verified 8-digit code for +{digits}" + (f" ({comp_mode})" if comp_mode else ""))
                _restart_worker(pair_phone=digits, clear_auth=True, companion_mode=comp_mode)

                deadline = time.time() + 12.0
                while time.time() < deadline:
                    time.sleep(0.35)
                    st = bot.get_status()
                    if st.get("connected"):
                        pairing_state["pending"] = False
                        return self._send_json(200, {"ok": True, "connected": True, "phone": digits, "message": "WhatsApp is already connected."})
                    if st.get("pairing_code"):
                        pairing_state["pending"] = False
                        return self._send_json(200, {
                            "ok": True,
                            "phone": digits,
                            "pairing_code": st["pairing_code"],
                            "message": f"WhatsApp confirmed 8-digit code for +{digits}. Enter it now.",
                        })
                    if st.get("pairing_error"):
                        pairing_state["pending"] = False
                        return self._send_json(400, {
                            "ok": False,
                            "phone": digits,
                            "error": st["pairing_error"],
                        })
                return self._send_json(200, {
                    "ok": True,
                    "pending": True,
                    "phone": digits,
                    "message": f"Waiting for WhatsApp to confirm 8-digit code for +{digits}...",
                })
            if path_only == "/api/reset-session":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8")) if raw.strip() else {}
                except Exception:
                    payload = {}
                comp_mode = str(payload.get("companion_mode") or "").strip().lower()
                comp_mode = comp_mode if comp_mode in ("web", "android") else ""
                record_activity("sys", "System", "Resetting WhatsApp session & generating fresh QR" + (f" ({comp_mode})" if comp_mode else ""))
                threading.Thread(
                    target=_restart_worker,
                    kwargs={"pair_phone": "", "clear_auth": True, "companion_mode": comp_mode},
                    daemon=True,
                ).start()
                return self._send_json(200, {"ok": True, "message": "Session reset. Fresh QR generating..."})
            if path_only == "/api/tokens/send-admin-pdf":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                pdf_path, caption, summary = _create_token_usage_pdf(
                    title=f"{_project_name_for_user(user)} Token Usage Audit",
                    limit_recent=60,
                )
                if not pdf_path or not os.path.exists(pdf_path):
                    return self._send_json(500, {"ok": False, "error": "Could not generate Token Usage PDF."})
                worker_st = bot.get_status() or {}
                if not worker_st.get("connected"):
                    return self._send_json(503, {"ok": False, "error": "WhatsApp is not connected right now. Try Download PDF instead."})
                with processor._process_lock:
                    sent = AdminNotifier.send_pdf_to_admin(bot, pdf_path, caption=caption)
                if not sent:
                    return self._send_json(502, {"ok": False, "error": "Could not deliver PDF to Admin WhatsApp chat."})
                record_activity("sys", "Tokens PDF", "Sent Token Usage Audit PDF to Admin on WhatsApp")
                return self._send_json(200, {
                    "ok": True,
                    "filename": os.path.basename(pdf_path),
                    "message": "Token Usage Audit PDF sent to Admin on WhatsApp!",
                    "summary": summary,
                })
            if path_only in ("/api/admin/notify", "/api/send"):
                caller = self._require_owner_or_automation_auth(query_params=query_params)
                if not caller:
                    return
                payload, err = self._read_json_body(max_bytes=524288)
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                default_target = "Nexus-prime"
                target = str(payload.get("target") or payload.get("to") or payload.get("phone") or default_target).strip()
                msg_body = str(
                    payload.get("message")
                    or payload.get("text")
                    or payload.get("summary")
                    or payload.get("body")
                    or ""
                ).strip()
                title = str(payload.get("title") or "").strip()
                as_pdf = bool(payload.get("as_pdf"))
                pdf_title = str(payload.get("pdf_title") or "").strip()
                pdf_content = str(payload.get("pdf_content") or "").strip()
                code, resp_obj = _send_automation_whatsapp(
                    bot,
                    processor,
                    target=target,
                    message=msg_body,
                    title=title,
                    as_pdf=as_pdf,
                    pdf_title=pdf_title,
                    pdf_content=pdf_content,
                )
                return self._send_json(code, resp_obj)
            if path_only == "/api/automation/rotate-key":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                api_key, env_locked = _get_or_create_automation_key(rotate=True)
                if env_locked:
                    return self._send_json(409, {
                        "ok": False,
                        "error": "Key is managed by Railway env var UDO_AUTOMATION_KEY. Update it in Railway Variables to rotate.",
                        "api_key": api_key,
                        "env_locked": True,
                    })
                record_activity("sys", "Automation API", "Rotated Automation Webhook Key")
                return self._send_json(200, {"ok": True, "api_key": api_key, "env_locked": False, "message": "Automation key rotated."})
            if path_only == "/api/automation/test":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                code, resp_obj = _send_automation_whatsapp(
                    bot,
                    processor,
                    target="Nexus-prime",
                    title="Automation Webhook Connected",
                    message="Your Project Udo webhook is live and ready to deliver AI news & scheduled briefings straight to Admin.",
                )
                return self._send_json(code, resp_obj)
            if path_only == "/api/ai-news/config":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                cur = Config.get_bot_settings(db=db)
                updates = dict(cur)
                if "ai_news_enabled" in payload:
                    updates["ai_news_enabled"] = bool(payload.get("ai_news_enabled"))
                if "ai_news_time_wat" in payload:
                    updates["ai_news_time_wat"] = str(payload.get("ai_news_time_wat") or "08:00").strip()
                if "ai_news_scope" in payload:
                    updates["ai_news_scope"] = str(payload.get("ai_news_scope") or "google_ai").strip().lower()
                if "ai_news_mode" in payload:
                    updates["ai_news_mode"] = str(payload.get("ai_news_mode") or "grounded_ai").strip().lower()
                if "ai_news_include_links" in payload:
                    updates["ai_news_include_links"] = bool(payload.get("ai_news_include_links"))
                saved = Config.save_bot_settings(updates, db=db, user_id=int(user["id"]))
                record_activity(
                    "sys",
                    "AI News",
                    f"Schedule {'ON' if saved.get('ai_news_enabled') else 'OFF'} at {saved.get('ai_news_time_wat')} WAT ({saved.get('ai_news_scope')}, {saved.get('ai_news_mode')})",
                )
                return self._send_json(200, {
                    "ok": True,
                    "ai_news_enabled": bool(saved.get("ai_news_enabled", True)),
                    "ai_news_time_wat": str(saved.get("ai_news_time_wat") or "08:00"),
                    "ai_news_scope": str(saved.get("ai_news_scope") or "google_ai"),
                    "ai_news_mode": str(saved.get("ai_news_mode") or "grounded_ai"),
                    "ai_news_include_links": bool(saved.get("ai_news_include_links", True)),
                    "last_sent_wat": str(db.get_state("ai_news_last_sent_wat", "") or ""),
                    "message": "Daily AI News schedule saved!",
                })
            if path_only == "/api/ai-news/send-now":
                caller = self._require_owner_or_automation_auth(query_params=query_params)
                if not caller:
                    return
                payload, err = self._read_json_body()
                if err:
                    payload = {}
                scope_ov = str((payload or {}).get("scope") or "").strip().lower() or None
                mode_ov = str((payload or {}).get("mode") or "").strip().lower() or None
                links_ov = payload.get("include_links") if isinstance(payload, dict) and "include_links" in payload else None
                target_ov = str((payload or {}).get("target") or "Nexus-prime").strip() or "Nexus-prime"
                code, resp_obj = send_ai_news_briefing(
                    bot=bot,
                    processor=processor,
                    db=db,
                    send_fn=_send_automation_whatsapp,
                    scope=scope_ov,
                    mode=mode_ov,
                    include_links=links_ov,
                    target=target_ov,
                    only_new=False,
                    trigger="dashboard_btn",
                )
                if code == 200 and resp_obj.get("ok"):
                    resp_obj["last_sent_wat"] = str(db.get_state("ai_news_last_sent_wat", "") or "")
                return self._send_json(code, resp_obj)

            if path_only == "/api/commitments/add":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                p_text = str(payload.get("promise_text") or payload.get("text") or "").strip()
                c_name = str(payload.get("chat_name") or "Personal Reminder").strip() or "Personal Reminder"
                when_hint = str(payload.get("due_hint") or "").strip()
                if not p_text:
                    return self._send_json(400, {"ok": False, "error": "Enter a promise or reminder first."})
                due_at, due_lbl = parse_due_time_wat(f"{p_text} {when_hint}".strip())
                row = db.add_commitment(
                    chat_name=c_name,
                    promise_text=p_text,
                    source="owner_cmd",
                    raw_message=p_text,
                    due_at=due_at,
                    due_label=due_lbl,
                )
                if not row:
                    return self._send_json(500, {"ok": False, "error": "Could not save commitment."})
                record_activity("sys", "Promises", f"Added #{row['id']}: {row['promise_text'][:80]}")
                return self._send_json(200, {"ok": True, "commitment": row, "message": f"Saved reminder #{row['id']} ({due_lbl})."})

            if path_only == "/api/commitments/update":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                cid = payload.get("id")
                st_val = str(payload.get("status") or "done").strip().lower()
                snooze_s = int(payload.get("snooze_sec") or 3600)
                ok_u = db.update_commitment_status(cid, st_val, snooze_sec=snooze_s)
                if not ok_u:
                    return self._send_json(404, {"ok": False, "error": "Commitment not found or invalid status."})
                return self._send_json(200, {"ok": True, "id": cid, "status": st_val, "message": f"Updated #{cid} ({st_val})."})

            if path_only == "/api/commitments/delete":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                ok_d = db.delete_commitment(payload.get("id"))
                return self._send_json(200 if ok_d else 404, {"ok": bool(ok_d), "message": "Deleted." if ok_d else "Not found."})

            if path_only == "/api/commitments/clear":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, _ = self._read_json_body()
                only_done = bool((payload or {}).get("only_completed", True))
                n = db.clear_commitments(only_completed=only_done)
                return self._send_json(200, {"ok": True, "cleared": n, "message": f"Cleared {n} item(s)."})

            if path_only == "/api/groups/digest/config":
                user = self._require_auth(require_owner=True)
                if not user:
                    return
                payload, err = self._read_json_body()
                if err:
                    return self._send_json(400, {"ok": False, "error": err})
                updates = {}
                if "group_digest_enabled" in payload:
                    updates["group_digest_enabled"] = bool(payload.get("group_digest_enabled"))
                if "group_digest_time_wat" in payload:
                    updates["group_digest_time_wat"] = str(payload.get("group_digest_time_wat") or "21:00").strip()
                if "group_digest_groups" in payload:
                    updates["group_digest_groups"] = payload.get("group_digest_groups")
                saved = Config.save_bot_settings(updates, db=db, user_id=int(user["id"]))
                record_activity(
                    "sys",
                    "Group Digest",
                    f"Nightly Group Digest {'ON' if saved.get('group_digest_enabled') else 'OFF'} at {saved.get('group_digest_time_wat')} WAT",
                )
                return self._send_json(200, {
                    "ok": True,
                    "group_digest_enabled": bool(saved.get("group_digest_enabled", False)),
                    "group_digest_time_wat": str(saved.get("group_digest_time_wat") or "21:00"),
                    "group_digest_groups": list(saved.get("group_digest_groups") or []),
                    "message": "Group Catch-Up Digest schedule saved!",
                })

            if path_only == "/api/groups/summary":
                caller = self._require_owner_or_automation_auth(query_params=query_params)
                if not caller:
                    return
                payload, err = self._read_json_body()
                if err:
                    payload = {}
                g_query = str((payload or {}).get("group") or (payload or {}).get("group_query") or "").strip()
                try:
                    hrs = max(1, min(168, int((payload or {}).get("hours") or 24)))
                except Exception:
                    hrs = 24
                send_wa = bool((payload or {}).get("send_to_admin", False))
                if send_wa:
                    code, resp_obj = send_group_digest_whatsapp(
                        bot=bot,
                        processor=processor,
                        db=db,
                        brain=processor.brain,
                        send_fn=_send_automation_whatsapp,
                        group_query=g_query,
                        hours=hrs,
                        target="Nexus-prime",
                        trigger="dashboard_btn",
                    )
                    return self._send_json(code, resp_obj)
                res = generate_group_summary(db=db, brain=processor.brain, group_query=g_query, hours=hrs)
                return self._send_json(200, res)

            # Internal worker -> Python endpoints require shared X-Udo-Secret
            if secret and self.headers.get("X-Udo-Secret", "") != secret:
                return self._send_json(401, {"ok": False, "error": "unauthorized"})

            length = int(self.headers.get("Content-Length", "0") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                data = json.loads(raw.decode("utf-8"))
            except Exception:
                return self._send_json(400, {"ok": False, "error": "bad_json"})

            if path_only == "/inbound":
                processor.enqueue_inbound(data)
            elif path_only == "/owner-reply":
                processor.handle_owner_reply(data)
            elif path_only == "/owner-location":
                threading.Thread(
                    target=processor.handle_owner_location,
                    args=(data,),
                    daemon=True,
                ).start()
            elif path_only == "/owner-command":
                threading.Thread(
                    target=processor.handle_owner_command,
                    args=(data,),
                    daemon=True,
                ).start()
            elif path_only == "/history-sync":
                threading.Thread(
                    target=processor.handle_history_sync,
                    args=(data.get("items") or [],),
                    daemon=True,
                ).start()
            elif path_only == "/message-revoked":
                threading.Thread(
                    target=processor.handle_message_revoked,
                    args=(data,),
                    daemon=True,
                ).start()
            elif path_only == "/message-edited":
                threading.Thread(
                    target=processor.handle_message_edited,
                    args=(data,),
                    daemon=True,
                ).start()
            elif path_only == "/call-event":
                threading.Thread(
                    target=processor.handle_call_event,
                    args=(data,),
                    daemon=True,
                ).start()
            elif path_only == "/status-captured":
                threading.Thread(
                    target=processor.handle_status_captured,
                    args=(data,),
                    daemon=True,
                ).start()
            elif path_only == "/event":
                ev_type = data.get("type", "")
                if ev_type == "online":
                    phone = data.get("phone") or data.get("user_jid")
                    pairing_state["pending"] = False
                    print(f"🟢 [Baileys] Socket online ({phone})")
                    record_activity("sys", "Baileys", f"Online as {phone}")
                    threading.Thread(target=_sync_status_config_to_worker, daemon=True).start()
                elif ev_type == "pairing_code":
                    pairing_state["pending"] = False
                    record_activity("sys", "Pairing", f"WhatsApp confirmed code {data.get('code')} for +{data.get('phone')}")
                elif ev_type == "pairing_error":
                    pairing_state["pending"] = False
                    record_activity("sys", "Pairing", f"Rejected: {data.get('error')}")
                elif ev_type == "pairing_accepted":
                    pairing_state["pending"] = False
                    record_activity("sys", "Pairing", "Pairing accepted on phone! Finalizing encrypted session...")
                elif ev_type in ("logged_out", "fatal_disconnect"):
                    msg = data.get("message") or ev_type
                    pairing_state["pending"] = False
                    FATAL_EVENT_FLAG["code"] = 42
                    FATAL_EVENT_FLAG["reason"] = msg
                    record_activity("sys", "Baileys", f"Fatal event: {msg}")
                elif ev_type == "reconnecting":
                    record_activity("sys", "Baileys", f"Reconnecting (attempt {data.get('attempt')})")

            return self._send_json(200, {"ok": True})

    server = ThreadingHTTPServer((bind_host, port), Handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


def main():
    env_port = os.getenv("PORT", "").strip()
    is_cloud_default = bool(env_port or os.getenv("RAILWAY_ENVIRONMENT") or os.getenv("RAILWAY_PROJECT_ID"))

    parser = argparse.ArgumentParser(description="Project Udo — Baileys Engine")
    parser.add_argument("--pair-phone", default=os.getenv("BAILEYS_PAIR_PHONE", ""), help="Optional phone number (e.g. 2348012345678) for 8-digit pairing code")
    parser.add_argument("--worker-port", type=int, default=8765, help="Preferred local port for Node Baileys bridge")
    parser.add_argument("--callback-port", type=int, default=int(env_port) if env_port.isdigit() else 8766, help="Port for Live Monitor & receiver")
    parser.add_argument("--host", default="0.0.0.0" if is_cloud_default else "127.0.0.1", help="HTTP bind host")
    parser.add_argument("--cloud", action="store_true", default=is_cloud_default, help="Keep web monitor alive continuously on cloud hosts")
    args = parser.parse_args()

    callback_port = args.callback_port if args.cloud else _find_free_port(args.callback_port)
    worker_pref = args.worker_port if args.worker_port != callback_port else (callback_port + 1)
    worker_port = _find_free_port(worker_pref)

    print("============================================================")
    print("🤖 PROJECT UDO — DYNAMIC WHATSAPP BOT (Human Pacer + Live Monitor)")
    print(f"   Live Monitor UI : http://{args.host}:{callback_port}/")
    print(f"   Worker Bridge   : http://127.0.0.1:{worker_port}")
    print(f"   Mode            : {'CLOUD (24/7 Web UI)' if args.cloud else 'LOCAL'}")
    print("============================================================")

    if keyboard and not args.cloud:
        try:
            keyboard.add_hotkey("ctrl+alt+p", lambda: set_pause("pause", "keyboard"))
            keyboard.add_hotkey("ctrl+alt+r", lambda: set_pause("resume", "keyboard"))
            print("⌨️  Hotkeys active: Ctrl+Alt+P (Pause) | Ctrl+Alt+R (Resume)")
        except Exception:
            pass

    brain = AIBrain()
    pacer = HumanPacer()
    shared_secret = secrets.token_urlsafe(24)
    callback_url = f"http://127.0.0.1:{callback_port}"

    bot = BaileysBot(
        worker_port=worker_port,
        callback_url=callback_url,
        secret=shared_secret,
        pair_phone=args.pair_phone,
        project_dir=os.getcwd(),
        spawn_worker=False,
        pacer=pacer,
        activity_hook=record_activity,
    )
    processor = UdoBaileysProcessor(bot, brain, pacer)
    http_srv = _start_callback_and_monitor_server(
        callback_port, shared_secret, processor, bot, pacer, bind_host=args.host
    )
    record_activity("sys", "System", "Project Udo monitor started")
    bot.start_worker()

    exit_code = 0
    schedule_started = False
    try:
        if not args.cloud:
            if not bot.wait_for_login(timeout=300):
                rc = bot.proc.returncode if (bot.proc and bot.proc.poll() is not None) else 42
                print(f"❌ Baileys login failed/exited (code={rc}).")
                exit_code = 42 if rc in (42, 43) else rc
                return
            print(f"🚀 Project Udo is ONLINE! Open http://127.0.0.1:{callback_port}/ to monitor live.")
            start_schedule_checker(bot)
            start_ai_news_scheduler(bot, processor, db, _send_automation_whatsapp)
            schedule_started = True
        else:
            print(f"🌐 Cloud Monitor LIVE on http://{args.host}:{callback_port}/ — scan QR or enter 8-digit pairing code in browser.")

        while True:
            time.sleep(5)
            # Self-healing stuck-processing watchdog: if any chat turn ever wedges _process_lock > 360s
            # (giving coding/assignment deep-work turns generous room up to 180s + PDF build),
            # exit cleanly so Railway auto-restarts Udo in ~3s instead of staying silently frozen!
            proc_started = float(getattr(processor, "_processing_started_at", 0.0) or 0.0)
            if proc_started > 0.0 and (time.time() - proc_started) > 360.0:
                stuck_sec = int(time.time() - proc_started)
                stuck_chat = getattr(processor, "_processing_chat", "unknown") or "unknown"
                print(
                    f"🚨 [Watchdog] Processing stuck on '{stuck_chat}' for {stuck_sec}s (>360s) — "
                    f"restarting container cleanly so Udo resumes immediately!",
                    flush=True,
                )
                sys.stdout.flush()
                sys.stderr.flush()
                os._exit(1)

            if not schedule_started:
                st = bot.get_status()
                if st.get("connected"):
                    start_schedule_checker(bot)
                    start_ai_news_scheduler(bot, processor, db, _send_automation_whatsapp)
                    start_group_digest_scheduler(bot, processor, db, brain, _send_automation_whatsapp)
                    start_commitment_reminder_scheduler(bot, processor, db, _send_automation_whatsapp)
                    schedule_started = True

            if FATAL_EVENT_FLAG["code"] == 42:
                if args.cloud:
                    print(f"⚠️ Baileys session logged out/disconnected ({FATAL_EVENT_FLAG['reason']}). Waiting for re-pair via web UI...")
                    FATAL_EVENT_FLAG["code"] = 0
                    FATAL_EVENT_FLAG["reason"] = ""
                else:
                    print(f"⚠️ Fatal Baileys disconnect ({FATAL_EVENT_FLAG['reason']}). Exiting with code 42 for failover.")
                    exit_code = 42
                    break

            if bot.proc and bot.proc.poll() is not None:
                rc = bot.proc.returncode
                if args.cloud:
                    print(f"⚠️ [Cloud] Baileys worker exited (code {rc}). Restarting worker in 8s...")
                    record_activity("sys", "Baileys", f"Worker exited (code {rc}); restarting...")
                    time.sleep(8)
                    bot.start_worker()
                    continue
                if rc == 42:
                    print("⚠️ Baileys worker exited with code 42 (logged out / max retries). Signaling failover.")
                    exit_code = 42
                    break
                if rc == 43:
                    print("⚠️ Another Project Bailey instance already holds the auth lock. Exiting cleanly.")
                    exit_code = 43
                    break
                print(f"⚠️ Baileys worker exited unexpectedly (code {rc}). Restarting in 5s...")
                time.sleep(5)
                bot.start_worker()
                if not bot.wait_for_login(timeout=180):
                    exit_code = 42
                    break
                continue

            if pause_mode not in ("keyboard", "monitor") and schedule_started:
                due_msgs = db.get_due_scheduled_messages()
                if due_msgs:
                    with processor._process_lock:
                        for msg in due_msgs:
                            msg_id, target, text = msg
                            print(f"   ⏰ Executing Scheduled Msg to: {target}")
                            if bot.search_and_open_chat(target):
                                sent_sched = bot.send_msg(text, typing_time=1.5, is_group=False)
                                db.mark_scheduled_message_sent(msg_id)
                                if sent_sched:
                                    try:
                                        brain.history.save_chat(bot.current_contact or target, "Me", text)
                                    except Exception:
                                        pass
                                    try:
                                        sched_jid = getattr(bot, "current_jid", "") or ""
                                        db.add_bot_reply(
                                            chat_name=bot.current_contact or target,
                                            reply_text=text,
                                            chat_jid=sched_jid,
                                            is_group=str(sched_jid).endswith("@g.us"),
                                            sender=bot.current_contact or target,
                                            incoming_text="[Scheduled Message]",
                                            reply_kind="scheduled",
                                        )
                                    except Exception:
                                        pass
                                bot.close_chat()
                                AdminNotifier.queue_notification(f"✅ Delivered message to *{target}*:\n\"{text}\"")
                            else:
                                db.mark_scheduled_message_sent(msg_id)
                                AdminNotifier.queue_notification(
                                    f"⚠️ Failed to deliver to *{target}*: Could not resolve WhatsApp JID."
                                )
                        AdminNotifier.process_notifications(bot)

    except KeyboardInterrupt:
        print("\n🛑 Stopping Project Bailey...")
    finally:
        try:
            http_srv.shutdown()
        except Exception:
            pass
        bot.quit()
        if exit_code:
            sys.exit(exit_code)


if __name__ == "__main__":
    main()
