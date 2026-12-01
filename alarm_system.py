import os
try:
    import winsound
except ImportError:
    winsound = None
import time
import threading
import ctypes
from datetime import datetime, timedelta
from config import Config

stop_alarm_flag = False

# Windows API Constants
WM_CLOSE = 0x0010
MB_TOPMOST = 0x40000
MB_ICONWARNING = 0x30


def play_alarm_sound(sound_file):
    global stop_alarm_flag
    if winsound is None:
        return
    while not stop_alarm_flag:
        try:
            if os.path.exists(sound_file):
                winsound.PlaySound(sound_file, winsound.SND_FILENAME)
            else:
                winsound.Beep(1000, 500)
                time.sleep(0.5)
        except Exception:
            try:
                winsound.Beep(1000, 500)
            except Exception:
                return
            time.sleep(0.5)


def close_popup_window(title):
    """Finds a window by title and sends a close message."""
    if not hasattr(ctypes, "windll"):
        return
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, title)
        if hwnd:
            ctypes.windll.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            print(f"   💨 Auto-closed popup: {title}")
    except Exception as e:
        print(f"   ⚠️ Failed to close popup: {e}")


def timeout_monitor(bot, timeout_sec):
    """
    Waits for timeout_sec.
    If user hasn't stopped alarm by then, stops sound, marks unread, AND kills popup.
    """
    global stop_alarm_flag
    start = time.time()

    while time.time() - start < timeout_sec:
        if stop_alarm_flag:
            return  # User clicked OK, so we exit
        time.sleep(1)

    # If we get here, time is up!
    if not stop_alarm_flag:
        print(f"   ⏰ Alarm timed out ({timeout_sec}s). Stopping sound & marking unread.")
        stop_alarm_flag = True

        # 1. Kill the Sound (handled by flag)

        # 2. Mark as Unread
        if bot:
            try:
                bot.mark_as_unread()
            except Exception as e:
                print(f"   ⚠️ Could not mark unread from alarm thread: {e}")

        # 3. Kill the Popup Window (The Fix)
        # Give a split second for sound thread to die
        time.sleep(0.5)
        close_popup_window("UDO ALERT")


def trigger_custom_alarm(bot, popup_text="Udo ALERT!"):
    from admin_notifier import AdminNotifier
    AdminNotifier.queue_notification(popup_text)

    global stop_alarm_flag
    print(f"\n🚨🚨 ALERT TRIGGERED: {popup_text} 🚨🚨")

    # If PC alarm is disabled (for quiet mode or cloud deploy), we just rely on AdminNotifier and exit.
    if not getattr(Config, 'ENABLE_PC_ALARM', True):
        # Even without a popup, we might still want to mark the chat unread so the admin sees the green dot.
        if bot:
            try:
                bot.mark_as_unread()
            except:
                pass
        return

    base_dir = os.getcwd()
    sound_file = os.path.join(base_dir, "alarm.wav")

    stop_alarm_flag = False

    # 1. Start Sound Thread
    sound_thread = threading.Thread(target=play_alarm_sound, args=(sound_file,))
    sound_thread.daemon = True
    sound_thread.start()

    # 2. Start Timeout Monitor (2 Minutes = 120s)
    # Pass 'bot' so it can mark as unread AND kill the popup
    timer_thread = threading.Thread(target=timeout_monitor, args=(bot, 120))
    timer_thread.daemon = True
    timer_thread.start()

    # 3. Show Blocking Popup (Windows only)
    if hasattr(ctypes, "windll"):
        ctypes.windll.user32.MessageBoxW(0, f"{popup_text}\n\nClick OK to stop alarm.", "UDO ALERT",
                                         MB_ICONWARNING | MB_TOPMOST)
    else:
        print(f"   🔔 [CLOUD ALERT] {popup_text}")

    # 4. User Clicked OK (or window was killed)
    stop_alarm_flag = True


def start_schedule_checker(bot=None):
    """Background thread to check for upcoming scheduled events and sound the alarm."""

    def checker():
        from database import UdoDB
        db = UdoDB()
        alerted_events = set()
        print("   ⏰ Schedule Background Checker Started.")

        while True:
            try:
                # --- ORIGINAL (COMMENTED OUT) ---
                # conn = db._connect()
                # c = conn.cursor()
                # c.execute("SELECT id, event, course, date_str, time_str, note FROM schedule")
                # rows = c.fetchall()
                # conn.close()
                # --- UPDATED: Safe retry query via UdoDB method to prevent database locks ---
                rows = db.get_all_schedule_events()

                now = datetime.now()

                for row in rows:
                    event_id, event, course, date_str, time_str, note = row

                    # Skip if we already alerted for this event ID during this session
                    if event_id in alerted_events:
                        continue

                    # Skip unparseable or generic times
                    if not date_str or not time_str or time_str.upper() == "ASK" or time_str.upper() == "PASSED":
                        continue

                    try:
                        # Standardize format: YYYY-MM-DD HH:MM
                        event_datetime = datetime.strptime(f"{date_str} {time_str}", "%Y-%m-%d %H:%M")
                        time_diff = event_datetime - now
                        minutes_left = time_diff.total_seconds() / 60

                        # Alert if the event is 30 minutes or less away (and hasn't happened yet)
                        if 0 < minutes_left <= 30:
                            alert_msg = f"⏰ UPCOMING EVENT IN {int(minutes_left)} MINS!\nTitle: {event}\nCourse: {course}\nNote: {note}"
                            trigger_custom_alarm(bot, alert_msg)
                            alerted_events.add(event_id)

                        # Mark as alerted if it's already in the past to avoid looping
                        elif minutes_left <= 0:
                            alerted_events.add(event_id)

                    except Exception:
                        # If date format from AI is bad, ignore and mark as processed so it doesn't loop
                        alerted_events.add(event_id)

            except Exception as e:
                pass

            # Check every 60 seconds
            time.sleep(60)

    thread = threading.Thread(target=checker)
    thread.daemon = True
    thread.start()


def check_for_alarms(sent_reply, sender, message_text, bot=None):
    if not sent_reply: return

    if sent_reply.startswith("VIDEO::"):
        trigger_custom_alarm(bot, f"{sent_reply.split('::')[1]} sent a VIDEO!")
        return
    elif sent_reply.startswith("VIEWONCE::"):
        trigger_custom_alarm(bot, f"🤫 {sent_reply.split('::')[1]} sent a VIEW ONCE!")
        return
    elif "7-15" in sent_reply:
        trigger_custom_alarm(bot, "Udo promised 7-15 mins! (Audio Too Long)")
        return
    if "[PERSONAL_ALARM]" in sent_reply:
        trigger_custom_alarm(bot, f"🚨 PERSONAL QUESTION / FAVOR GATHERED!\n\nFrom: {sender}\nMsg: \"{message_text}\"")
        return
    elif "[SILENT_ALARM]" in sent_reply:
        trigger_custom_alarm(bot, f"🚨 URGENT INTERROGATION! (Ignored)\n\nFrom: {sender}\nMsg: \"{message_text}\"")
        return

    for tag, data in Config.EXCUSE_SYSTEM.items():
        if tag in sent_reply:
            trigger_custom_alarm(bot, f"{data['alarm_msg']}\n\nFrom: {sender}\nMsg: \"{message_text}\"\n\nBot said: \"{sent_reply.replace(tag, '').strip()}\"")
            return