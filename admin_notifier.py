import os
import time
import threading
try:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    By = Keys = WebDriverWait = EC = None


class AdminNotifier:
    _queue = []
    _lock = threading.RLock()

    @classmethod
    def queue_notification(cls, message, meta: dict = None):
        """Adds a message (and optional source alert metadata) to the notification queue (thread-safe)."""
        if not message:
            return
        clean_meta = dict(meta) if isinstance(meta, dict) else None
        with cls._lock:
            existing_msgs = [item[0] if isinstance(item, tuple) else item for item in cls._queue]
            if message not in existing_msgs:
                cls._queue.append((message, clean_meta))
                print(f"   📥 Queued Admin Notification: {message[:55].replace(chr(10), ' ')}...")

    @classmethod
    def process_notifications(cls, bot, admin_name="Nexus-prime"):
        """Searches for the admin, sends all queued messages, persists replyable alerts, and restores prior chat context."""
        with cls._lock:
            if not cls._queue:
                return
            pending = list(cls._queue)
            cls._queue.clear()

        print(f"   👑 Processing {len(pending)} Admin Notifications to '{admin_name}'...")

        prev_jid = getattr(bot, "current_jid", "")
        prev_contact = getattr(bot, "current_contact", "")
        prev_msg_id = getattr(bot, "current_msg_id", "")

        try:
            # 1. Use the robust search method from bot.py / baileys_bot.py
            success = bot.search_and_open_chat(admin_name)
            if not success:
                print(f"   ❌ Could not find admin chat: {admin_name}")
                return

            # Wait to ensure the input box of the chat is loaded (Selenium only)
            if getattr(bot, "engine", None) != "baileys" and getattr(bot, "driver", None) is not None:
                from config import Config
                WebDriverWait(bot.driver, 5).until(
                    EC.presence_of_element_located((By.XPATH, Config.SELECTORS["INPUT_BOX"]))
                )

            # 4. Send all queued messages
            hist_mgr = None
            db_ref = None
            try:
                from data_managers import HistoryManager
                hist_mgr = HistoryManager()
                db_ref = getattr(hist_mgr, "db", None)
            except Exception:
                hist_mgr = None
                db_ref = None

            for entry in pending:
                if isinstance(entry, tuple):
                    msg, meta = entry[0], (entry[1] if len(entry) > 1 and isinstance(entry[1], dict) else None)
                else:
                    msg, meta = entry, None
                raw_msg = str(msg or "").strip()
                # Telemetry/usage cards already carry their own clear header; avoid false emergency sirens
                is_telemetry_card = raw_msg.startswith(("📊", "🖼️", "🎙️", "🎬", "📄"))
                if is_telemetry_card:
                    final_msg = raw_msg
                else:
                    final_msg = f"🚨 *UDO SYSTEM ALERT* 🚨\n\n{raw_msg}"
                if hasattr(bot, "last_sent_msg_id"):
                    bot.last_sent_msg_id = ""
                media_file = str((meta or {}).get("media_file") or "").strip()
                media_type = str((meta or {}).get("media_type") or "").strip().lower()
                media_as_ptt = bool((meta or {}).get("media_as_ptt", False))
                has_media_file = bool(media_file and os.path.exists(media_file) and hasattr(bot, "media_handler"))
                sent_via_media = False
                admin_sent_id = ""
                media_sent_id = ""
                if has_media_file:
                    ext_low = os.path.splitext(media_file)[1].lower()
                    is_visual_media = (
                        media_type in ("image", "video")
                        or ext_low in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4")
                    )
                    if is_visual_media:
                        sent_via_media = bool(
                            bot.media_handler.send_attachment(
                                media_file,
                                caption=final_msg,
                                as_document=False,
                            )
                        )
                        if sent_via_media:
                            admin_sent_id = str(getattr(bot, "last_sent_msg_id", "") or "").strip()
                            media_sent_id = admin_sent_id
                    else:
                        bot.send_msg(final_msg, typing_time=0.0)
                        admin_sent_id = str(getattr(bot, "last_sent_msg_id", "") or "").strip()
                        if hasattr(bot, "last_sent_msg_id"):
                            bot.last_sent_msg_id = ""
                        bot.media_handler.send_attachment(
                            media_file,
                            as_ptt=media_as_ptt or ext_low in (".ogg", ".opus"),
                            as_document=False,
                        )
                        media_sent_id = str(getattr(bot, "last_sent_msg_id", "") or "").strip()
                        sent_via_media = True
                if not sent_via_media:
                    bot.send_msg(final_msg, typing_time=0.0)
                    admin_sent_id = str(getattr(bot, "last_sent_msg_id", "") or "").strip()

                alert_id = None
                if (not is_telemetry_card) and meta and meta.get("source_chat") and db_ref is not None and hasattr(db_ref, "add_admin_alert"):
                    try:
                        alert_id = db_ref.add_admin_alert(
                            source_chat=str(meta.get("source_chat") or "").strip(),
                            source_jid=str(meta.get("source_jid") or "").strip(),
                            is_group=bool(meta.get("is_group", False)),
                            sender=str(meta.get("sender") or "").strip(),
                            source_msg_id=str(meta.get("source_msg_id") or "").strip(),
                            source_text=str(meta.get("source_text") or "").strip(),
                            alert_text=raw_msg[:360],
                            admin_msg_id=admin_sent_id,
                            media_file=media_file if has_media_file else "",
                            media_type=media_type if has_media_file else "",
                            media_msg_id=media_sent_id,
                        )
                    except Exception:
                        alert_id = None

                # Persist operational alerts (mentions, alarms, deliveries) to Admin chat history
                # so replying right under an alert gives Udo full context of who/which group was alerted.
                if (not is_telemetry_card) and hist_mgr is not None and raw_msg:
                    try:
                        compact_alert = " | ".join(
                            ln.strip() for ln in raw_msg.splitlines() if ln.strip()
                        )[:320]
                        if alert_id and meta:
                            scope_lbl = "GROUP" if meta.get("is_group") else "DM"
                            prefix = f"[Admin Alert #{alert_id} | {scope_lbl} '{meta.get('source_chat')}' | From: {meta.get('sender') or meta.get('source_chat')}]: "
                        else:
                            prefix = "[Admin Alert]: "
                        hist_mgr.save_chat(admin_name, "Me", prefix + compact_alert)
                    except Exception:
                        pass
                time.sleep(0.6)

            print("   ✅ Admin Notifications Sent Successfully.")

        except Exception as e:
            print(f"   ❌ Failed to send admin notification: {e}")
        finally:
            # 6. Close the chat / restore prior Baileys chat context
            if getattr(bot, "engine", None) == "baileys":
                bot.current_jid = prev_jid
                bot.current_contact = prev_contact
                bot.current_msg_id = prev_msg_id
            else:
                bot.close_chat()
                time.sleep(0.5)

    @classmethod
    def send_pdf_to_admin(cls, bot, pdf_path: str, caption: str = "", admin_name: str = "Nexus-prime") -> bool:
        """Sends a generated PDF report directly to the Admin WhatsApp chat without disturbing active chats."""
        if not bot or not pdf_path or not os.path.exists(pdf_path):
            return False

        prev_jid = getattr(bot, "current_jid", "")
        prev_contact = getattr(bot, "current_contact", "")
        prev_msg_id = getattr(bot, "current_msg_id", "")

        try:
            if not bot.search_and_open_chat(admin_name):
                print(f"   ❌ [Admin PDF] Could not find admin chat: {admin_name}")
                return False
            sent = bool(
                bot.media_handler.send_attachment(
                    pdf_path,
                    caption=caption or "Project Udo Token Usage Report (PDF)",
                    as_document=True,
                )
            )
            if sent:
                print(f"   📄 [Admin PDF] Sent '{os.path.basename(pdf_path)}' to '{admin_name}'.")
            return sent
        except Exception as e:
            print(f"   ❌ [Admin PDF] Failed to send PDF to admin: {e}")
            return False
        finally:
            if getattr(bot, "engine", None) == "baileys":
                bot.current_jid = prev_jid
                bot.current_contact = prev_contact
                bot.current_msg_id = prev_msg_id
            else:
                bot.close_chat()