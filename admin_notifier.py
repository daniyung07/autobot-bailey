import time
try:
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.support.ui import WebDriverWait
    from selenium.webdriver.support import expected_conditions as EC
except ImportError:
    By = Keys = WebDriverWait = EC = None


class AdminNotifier:
    _queue = []

    @classmethod
    def queue_notification(cls, message):
        """Adds a message to the notification queue."""
        if message not in cls._queue:
            cls._queue.append(message)
            print(f"   📥 Queued Admin Notification: {message[:40]}...")

    @classmethod
    def process_notifications(cls, bot, admin_name="Nexus-prime"):
        """Searches for the admin, sends all queued messages, and closes the chat."""
        if not cls._queue:
            return

        print(f"   👑 Processing {len(cls._queue)} Admin Notifications to '{admin_name}'...")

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
            for msg in cls._queue:
                # We use send_msg directly. Typing time is 0.0 so it sends instantly.
                bot.send_msg(f"🚨 *UDO SYSTEM ALERT* 🚨\n\n{msg}", typing_time=0.0)
                time.sleep(1.0)

            print("   ✅ Admin Notifications Sent Successfully.")

        except Exception as e:
            print(f"   ❌ Failed to send admin notification: {e}")
        finally:
            # 5. Always clear the queue to prevent infinite alert loops
            cls._queue.clear()
            # 6. Close the chat / restore prior Baileys chat context
            if getattr(bot, "engine", None) == "baileys":
                bot.current_jid = prev_jid
                bot.current_contact = prev_contact
                bot.current_msg_id = prev_msg_id
            else:
                bot.close_chat()
                time.sleep(0.5)