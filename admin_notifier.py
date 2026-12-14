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
    def queue_notification(cls, message):
        """Adds a message to the notification queue (thread-safe)."""
        if not message:
            return
        with cls._lock:
            if message not in cls._queue:
                cls._queue.append(message)
                print(f"   📥 Queued Admin Notification: {message[:55].replace(chr(10), ' ')}...")

    @classmethod
    def process_notifications(cls, bot, admin_name="Nexus-prime"):
        """Searches for the admin, sends all queued messages, and restores prior chat context."""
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
            try:
                from data_managers import HistoryManager
                hist_mgr = HistoryManager()
            except Exception:
                hist_mgr = None

            for msg in pending:
                raw_msg = str(msg or "").strip()
                # Telemetry/usage cards already carry their own clear header; avoid false emergency sirens
                is_telemetry_card = raw_msg.startswith(("📊", "🖼️", "🎙️", "🎬", "📄"))
                if is_telemetry_card:
                    final_msg = raw_msg
                else:
                    final_msg = f"🚨 *UDO SYSTEM ALERT* 🚨\n\n{raw_msg}"
                bot.send_msg(final_msg, typing_time=0.0)
                # Persist operational alerts (mentions, alarms, deliveries) to Admin chat history
                # so replying right under an alert gives Udo full context of who/which group was alerted.
                if (not is_telemetry_card) and hist_mgr is not None and raw_msg:
                    try:
                        compact_alert = " | ".join(
                            ln.strip() for ln in raw_msg.splitlines() if ln.strip()
                        )[:320]
                        hist_mgr.save_chat(admin_name, "Me", f"[Admin Alert]: {compact_alert}")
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