import sys
import time
import random
import re
import traceback
import winsound
import keyboard
from datetime import datetime

# Force UTF-8 encoding for Windows terminals to support emojis with unbuffered line output
sys.stdout.reconfigure(encoding='utf-8', line_buffering=True)

from selenium.common.exceptions import WebDriverException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains
from config import Config
from bot import WhatsAppBot
from brain import AIBrain
import dm_logic
import group_logic
from alarm_system import trigger_custom_alarm, check_for_alarms, start_schedule_checker
from database import UdoDB
from admin_notifier import AdminNotifier
from online_checker import wait_while_typing

pause_mode = None  # States: None, 'keyboard', or 'admin'

# --- GLOBAL DEDUPLICATION CACHE ---
GLOBAL_MESSAGE_CACHE = {}
# Initialize DB for persistence
db = UdoDB()


# --- 1. UTILITIES ---
def set_pause(state, method='keyboard'):
    global pause_mode
    if state == 'pause' and pause_mode != method:
        pause_mode = method
        print(f"\n⏸️ PAUSED! ({method.upper()} Method) - Udo is sleeping.")
        winsound.Beep(500, 200)
    elif state == 'resume' and pause_mode == method:
        pause_mode = None
        print(f"\n▶️ RESUMED! ({method.upper()} Method) - Udo is back to work.")
        winsound.Beep(1000, 200)


def clean_name(n):
    return ''.join(e for e in n if e.isalnum()).lower()


def extract_schedule_events(brain, m):
    text_lower = m['text'].lower()
    sender_lower = m['sender'].lower()
    is_vip = any(v.lower() in sender_lower for v in Config.VIP_PEOPLE)

    if is_vip and any(k in text_lower for k in Config.EVENT_KEYWORDS):
        event = brain.extract_event_data(m['text'], m['sender'])
        if event:
            if str(event.get('time')).upper() == "ASK":
                print(f"   ⚠️ Event detected ({event.get('event')}) but TIME missing.")
                m[
                    'text'] += " [SYSTEM: The user mentioned an event but didn't specify the TIME. Ask them 'What time?' or 'When?']"
                return None

            elif str(event.get('time')).upper() == "PASSED":
                print(f"   ⚠️ Past Event detected ({event.get('event')}).")
                m[
                    'text'] += f" [SYSTEM: The user is talking about '{event.get('event')}' which has already happened. Do NOT say it's late. Discuss the outcome/score or ask how it went.]"
                return None

            else:
                brain.schedule.add_event(event['event'], event['course'], event['date'], event['time'], event['note'])
                print(f"   ✅ Event Saved: {event['event']}")
                return event['event']
    return None


# --- 2. MAIN LOOP ---
# --- ORIGINAL (COMMENTED OUT) ---
# def sync_initial_chats(bot, brain, sync_duration=20):
#     """
#     Active Startup Synchronization:
#     Sweeps through pre-existing unread chats during the initial startup sync window,
#     backfills chat logs, and marks all existing messages as processed in the database
#     and runtime cache WITHOUT triggering any automated replies.
#     This guarantees Udo never replies to old or backlogged messages upon booting up.
#     """
#     print(f"\n⏳ [Startup Sync] Initializing active {sync_duration}s sync...")
#     print("   🛡️ Goal: Ingest and baseline existing chats without replying to old messages.")
#     start_time = time.time()
#     synced_chats = set()
# 
#     while time.time() - start_time < sync_duration:
#         try:
#             badges = bot.get_unread()
#             if not badges:
#                 time.sleep(1)
#                 continue
# 
#             for badge in badges:
#                 if time.time() - start_time >= sync_duration:
#                     break
# 
#                 try:
#                     count_el = badge.find_elements(By.XPATH, './/*[@data-testid="icon-unread-count"]')
#                     unread_count = 5
#                     if count_el:
#                         txt = count_el[0].text.strip()
#                         if "+" in txt:
#                             unread_count = 10
#                         elif txt.isdigit():
#                             unread_count = int(txt)
# 
#                     if not bot.open_chat(badge):
#                         continue
# 
#                     time.sleep(1.2)
#                     contact, _, _, _, _, _, _, _, fetched_msgs = bot.get_chat_details(
#                         brain, limit=25, unread_count=unread_count
#                     )
# 
#                     if contact not in GLOBAL_MESSAGE_CACHE:
#                         GLOBAL_MESSAGE_CACHE[contact] = set()
# 
#                     msg_count = 0
#                     if fetched_msgs:
#                         for m in fetched_msgs:
#                             msg_hash = m.get('id') if m.get('id') else (m['sender'], m['timestamp'], m['text'][:50])
#                             GLOBAL_MESSAGE_CACHE[contact].add(msg_hash)
#                             db.mark_message_processed(m['sender'], m['timestamp'], m['text'])
#                             msg_count += 1
# 
#                     is_dm_vip = any(v.lower() in contact.lower() for v in Config.DM_VIPS)
#                     if is_dm_vip:
#                         bot.mark_as_unread()
#                         print(f"   🛡️ [Startup Sync] VIP '{contact}': {msg_count} pre-existing msgs registered (preserved unread).")
#                     else:
#                         print(f"   🔄 [Startup Sync] Baseline established for '{contact}': {msg_count} pre-existing msgs marked seen (NO reply).")
# 
#                     synced_chats.add(contact)
#                     bot.close_chat()
#                     time.sleep(0.5)
# 
#                 except Exception as badge_err:
#                     print(f"   ⚠️ [Startup Sync] Chat sync note: {badge_err}")
#                     try:
#                         bot.close_chat()
#                     except:
#                         pass
# 
#         except Exception as loop_err:
#             print(f"   ⚠️ [Startup Sync] Loop note: {loop_err}")
#             time.sleep(1)
# 
#     print(f"✅ [Startup Sync] Complete! ({len(synced_chats)} pre-existing unread chats baselined).\n")

# --- UPDATED: Target-Locked Startup Synchronization ---
def sync_initial_chats(bot, brain, sync_duration=20):
    """
    Active Startup Synchronization:
    When DEBUG_STICK_TO_CHAT is active, bypasses general group sweeps completely
    to ensure the bot never clicks into or disturbs other groups (e.g., Hackathon Group, Foundave).
    """
    stick_target = getattr(Config, 'DEBUG_STICK_TO_CHAT', None)
    if stick_target:
        print(f"\n🔒 [Startup Sync] TARGET LOCK ACTIVE: Sticking strictly to '{stick_target}'.")
        print("   🛡️ Skipping all other chats and group sync sweeps.")
        return

    print(f"\n⏳ [Startup Sync] Initializing active {sync_duration}s sync...")
    print("   🛡️ Goal: Ingest and baseline existing chats without replying to old messages.")
    start_time = time.time()
    synced_chats = set()

    while time.time() - start_time < sync_duration:
        try:
            badges = bot.get_unread()
            if not badges:
                time.sleep(1)
                continue

            for badge in badges:
                if time.time() - start_time >= sync_duration:
                    break

                try:
                    count_el = badge.find_elements(By.XPATH, './/*[@data-testid="icon-unread-count"]')
                    unread_count = 5
                    if count_el:
                        txt = count_el[0].text.strip()
                        if "+" in txt:
                            unread_count = 10
                        elif txt.isdigit():
                            unread_count = int(txt)

                    if not bot.open_chat(badge):
                        continue

                    time.sleep(1.2)
                    contact, _, _, _, _, _, _, _, fetched_msgs = bot.get_chat_details(
                        brain, limit=25, unread_count=unread_count
                    )

                    if contact not in GLOBAL_MESSAGE_CACHE:
                        GLOBAL_MESSAGE_CACHE[contact] = set()

                    msg_count = 0
                    if fetched_msgs:
                        for m in fetched_msgs:
                            msg_hash = m.get('id') if m.get('id') else (m['sender'], m['timestamp'], m['text'][:50])
                            GLOBAL_MESSAGE_CACHE[contact].add(msg_hash)
                            db.mark_message_processed(m['sender'], m['timestamp'], m['text'])
                            msg_count += 1

                    is_dm_vip = any(v.lower() in contact.lower() for v in Config.DM_VIPS)
                    if is_dm_vip:
                        bot.mark_as_unread()
                        print(f"   🛡️ [Startup Sync] VIP '{contact}': {msg_count} pre-existing msgs registered (preserved unread).")
                    else:
                        print(f"   🔄 [Startup Sync] Baseline established for '{contact}': {msg_count} pre-existing msgs marked seen (NO reply).")

                    synced_chats.add(contact)
                    bot.close_chat()
                    time.sleep(0.5)

                except Exception as badge_err:
                    print(f"   ⚠️ [Startup Sync] Chat sync note: {badge_err}")
                    try:
                        bot.close_chat()
                    except:
                        pass

        except Exception as loop_err:
            print(f"   ⚠️ [Startup Sync] Loop note: {loop_err}")
            time.sleep(1)

    print(f"✅ [Startup Sync] Complete! ({len(synced_chats)} pre-existing unread chats baselined).\n")

def main():
    keyboard.add_hotkey('f9', lambda: set_pause('pause', 'keyboard'))
    keyboard.add_hotkey('f10', lambda: set_pause('resume', 'keyboard'))

    print("🛡️ Udo Anti-Crash System: ACTIVE (v274 - Strict Groups)")

    while True:
        try:
            brain = AIBrain()
            bot = WhatsAppBot()

            if not bot.wait_for_login():
                print("❌ Login failed. Retrying in 10s...")
                try:
                    bot.quit()
                except:
                    pass
                time.sleep(10)
                continue

            print("🚀 Udo is online.")

            # --- NEW: START THE SCHEDULE REMINDER THREAD ---
            start_schedule_checker(bot)

            # --- ACTIVE STARTUP SYNC: BASELINE PRE-EXISTING UNREADS WITHOUT REPLYING ---
            sync_initial_chats(bot, brain, sync_duration=20)
            print("👀 Scanning started. Listening ONLY for new incoming messages...")

            while True:
                try:
                    # Note: We still scan for badges even if paused,
                    # so we can catch the "resume" command.

                    fresh_badges = bot.get_unread()
                    if fresh_badges:
                        # 🛑 HARD SLEEP: Do absolutely nothing, don't open chats.
                        if pause_mode == 'keyboard':
                            time.sleep(0.5)
                            continue

                        # Only print "Message detected" if we aren't heavily paused
                        if not pause_mode:
                            print(f"\n🔔 Message detected!")

                        # 🛡️ ANTI-BAN HUMANIZATION: Natural human reaction jitter before clicking chat
                        time.sleep(random.uniform(1.2, 2.5))

                        # --- ORIGINAL (COMMENTED OUT) ---
                        # fresh_badges = bot.get_unread()
                        # if not fresh_badges: continue
                        # target_badge = fresh_badges[0]
                        # initial_unread_count = 5  # FIX: Default to 5 to be safe
                        # try:
                        #     # UNREAD_BADGE now returns the cell-frame-container row.
                        #     # The count is in the child icon-unread-count element.
                        #     count_el = target_badge.find_element(
                        #         By.XPATH, './/*[@data-testid="icon-unread-count"]')
                        #     txt = count_el.text.strip()
                        #     if "+" in txt:
                        #         initial_unread_count = 10
                        #     elif txt.isdigit():
                        #         initial_unread_count = int(txt)
                        # except:
                        #     pass
                        # 
                        # if not bot.open_chat(target_badge): continue

                        # --- UPDATED: Strict Target Locking (Nexus-prime Only Guard) ---
                        fresh_badges = bot.get_unread()
                        if not fresh_badges: continue

                        stick_target = getattr(Config, 'DEBUG_STICK_TO_CHAT', None)
                        if stick_target:
                            matching_badges = []
                            for b in fresh_badges:
                                try:
                                    t_el = b.find_elements(By.XPATH, './/span[@title] | .//*[@data-testid="cell-frame-title"]')
                                    title_txt = t_el[0].get_attribute('title') if t_el and t_el[0].get_attribute('title') else (t_el[0].text if t_el else b.text)
                                    if stick_target.lower() in title_txt.lower():
                                        matching_badges.append(b)
                                except Exception:
                                    pass
                            if not matching_badges:
                                # None of the unread badges belong to the locked target chat! Never click away!
                                time.sleep(1.0)
                                continue
                            target_badge = matching_badges[0]
                        else:
                            target_badge = fresh_badges[0]

                        initial_unread_count = 5  # Default safety count
                        try:
                            count_el = target_badge.find_elements(
                                By.XPATH, './/*[@data-testid="icon-unread-count"]')
                            if count_el:
                                txt = count_el[0].text.strip()
                                if "+" in txt:
                                    initial_unread_count = 10
                                elif txt.isdigit():
                                    initial_unread_count = int(txt)
                        except Exception:
                            pass

                        if not bot.open_chat(target_badge): continue
                        # 🛡️ ANTI-BAN HUMANIZATION: Natural reading pause (looks like a human reading incoming text)
                        time.sleep(random.uniform(1.0, 1.8))

                        loop_safety_limit = 5
                        loop_count = 0

                        # FIX: STRICT UNREAD COUNT
                        current_unread_limit = initial_unread_count

                        while loop_count < loop_safety_limit:
                            loop_count += 1
                            fetch_limit = 25

                            contact, last_msg, sender, target_el, is_quote, is_target_group_check, last_quote, vip_image, fetched_msgs = bot.get_chat_details(
                                brain, limit=fetch_limit, unread_count=current_unread_limit)

                            # --- 🛑 STRICT RESTRICTION CHECK (CONTEXT-AWARE) ---
                            if bot.is_current_chat_loaded_as_restricted:
                                # ONLY forward official academic/department channels containing test/exam/schedule alerts
                                is_academic_group = any(k in contact.lower() for k in ["mct", "faculty", "engineering", "300lvl", "200lvl", "department"])
                                if is_academic_group and fetched_msgs:
                                    for msg_data in fetched_msgs:
                                        msg_text = msg_data.get('text', '').replace('[Image Attached]', '').strip()
                                        has_event = any(k in msg_text.lower() for k in Config.EVENT_KEYWORDS)
                                        if has_event and msg_text:
                                            print(f"   📢 Academic Event Announcement in '{contact}'. Forwarding to Admin.")
                                            alert = f"📢 *Academic Alert ({contact})*\nFrom: {msg_data.get('sender', contact)}\n\"{msg_text[:200]}\""
                                            AdminNotifier.queue_notification(alert)

                                # Non-academic / general community broadcast channels (e.g. SEBGW, promo, betting) are ignored
                                print(f"   🚫 Chat '{contact}' is Restricted/Read-Only. Logged without spamming Admin.")
                                break  # Break out of the processing loop so we don't try to reply

                            if sender == "Me" and loop_count == 1:
                                pass

                            # --- 🛡️ ROBUST GROUP DETECTION (FIXED) ---
                            c_clean = clean_name(contact)
                            s_clean = clean_name(sender)

                            # 1. Visual/Config Check (Strongest)
                            is_group = is_target_group_check or bot.is_visual_group() or bot.is_current_chat_loaded_as_restricted

                            # 2. Logic Check (Fallback)
                            if not is_group and sender != "Unknown" and sender != "Me":
                                # If the chat name is exactly the sender's name -> DM
                                if c_clean == s_clean:
                                    is_group = False
                                # If the chat name is a phone number -> DM (Unsaved DM)
                                elif contact.startswith("+") or contact.replace(" ", "").replace("-", "").isdigit():
                                    is_group = False
                                # If chat name is a WORD but sender is a PHONE NUMBER -> Group
                                elif sender.startswith("+") or sender.replace(" ", "").replace("-", "").isdigit():
                                    is_group = True
                                # If sender doesn't match contact name (and isn't 'Me') -> Group
                                elif c_clean != s_clean:
                                    is_group = True

                            if not pause_mode:
                                print(f"   📂 Chat: {contact} {'(Group)' if is_group else '(DM)'} [Loop {loop_count}]")

                            # --- GLOBAL DEDUPLICATION LOGIC ---
                            if contact not in GLOBAL_MESSAGE_CACHE:
                                GLOBAL_MESSAGE_CACHE[contact] = set()

                            msgs_to_process = []

                            if fetched_msgs:
                                for m in fetched_msgs:
                                    # Never process the bot's own outgoing messages
                                    if m.get('sender') == "Me":
                                        continue

                                    # --- ORIGINAL (COMMENTED OUT) ---
                                    # # Create unique signature
                                    # # Use the hard 'id' (data-testid) if available, fallback to text-based if not
                                    # msg_hash = m.get('id') if m.get('id') else (m['sender'], m['timestamp'], m['text'][:50])
                                    # --- UPDATED: Robust Unique Signature (Prevents 'msg-container' collisions) ---
                                    msg_id = m.get('id', '')
                                    if msg_id and msg_id not in ('msg-container', 'msg-container-') and not msg_id.startswith('msg-container'):
                                        msg_hash = (msg_id, m['sender'], m.get('text', '')[:50])
                                    else:
                                        msg_hash = (m['sender'], m['timestamp'], m.get('text', '')[:50])

                                    # DB & Runtime Cache Check
                                    if msg_hash not in GLOBAL_MESSAGE_CACHE[contact]:
                                        if not db.is_message_processed(m['sender'], m['timestamp'], m['text']):
                                            # Skip messages from previous days or past dates
                                            ts_str = str(m.get('timestamp', '')).lower()
                                            today_str = time.strftime("%Y-%m-%d")
                                            is_past_day = ("yesterday" in ts_str) or (re.search(r'\d{4}-\d{2}-\d{2}', ts_str) and today_str not in ts_str)
                                            if is_past_day:
                                                print(f"   ⏳ [Historical] Skipping message from previous day ({m.get('sender')}: {m.get('timestamp')}).")
                                                GLOBAL_MESSAGE_CACHE[contact].add(msg_hash)
                                                db.mark_message_processed(m['sender'], m['timestamp'], m['text'])
                                                continue

                                            msgs_to_process.append(m)

                                            # Mark processed immediately
                                            GLOBAL_MESSAGE_CACHE[contact].add(msg_hash)
                                            db.mark_message_processed(m['sender'], m['timestamp'], m['text'])
                            # ----------------------------------

                            if not msgs_to_process and loop_count > 1:
                                if not pause_mode: print("   ✅ No new messages after re-scan. Closing.")
                                break

                            if not msgs_to_process and loop_count == 1:
                                if not pause_mode: print("   ⚠️ No messages found to process in Loop 1.")
                                break

                            # --- ORIGINAL (COMMENTED OUT) ---
                            # if not is_group and msgs_to_process:
                            #     if wait_while_typing(bot.driver, timeout=12, check_window=2.5):
                            #         _, _, _, _, _, _, _, _, burst_msgs = bot.get_chat_details(brain, limit=15, unread_count=current_unread_limit)
                            #         if burst_msgs:
                            #             for bm in burst_msgs:
                            #                 if bm.get('sender') == "Me":
                            #                     continue
                            #                 bm_id = bm.get('id', '')
                            #                 if bm_id and bm_id not in ('msg-container', 'msg-container-') and not bm_id.startswith('msg-container'):
                            #                     bm_hash = (bm_id, bm['sender'], bm.get('text', '')[:50])
                            #                 else:
                            #                     bm_hash = (bm['sender'], bm['timestamp'], bm.get('text', '')[:50])
                            #                 if bm_hash not in GLOBAL_MESSAGE_CACHE[contact]:
                            #                     if not db.is_message_processed(bm['sender'], bm['timestamp'], bm['text']):
                            #                         msgs_to_process.append(bm)
                            #                         GLOBAL_MESSAGE_CACHE[contact].add(bm_hash)
                            #                         db.mark_message_processed(bm['sender'], bm['timestamp'], bm['text'])

                            # --- UPDATED: Pre-Reply Burst Settle & Continuous Scan ---
                            if not is_group and msgs_to_process:
                                # 1. If typing, wait for user to finish
                                wait_while_typing(bot.driver, timeout=6.0, check_window=1.5)
                                # 2. Settle check to catch rapid consecutive messages (even without typing indicator)
                                time.sleep(0.6)
                                _, _, _, _, _, _, _, _, burst_msgs = bot.get_chat_details(brain, limit=15, unread_count=10)
                                if burst_msgs:
                                    for bm in burst_msgs:
                                        if bm.get('sender') == "Me":
                                            continue
                                        bm_id = bm.get('id', '')
                                        if bm_id and bm_id not in ('msg-container', 'msg-container-') and not bm_id.startswith('msg-container'):
                                            bm_hash = (bm_id, bm['sender'], bm.get('text', '')[:50])
                                        else:
                                            bm_hash = (bm['sender'], bm['timestamp'], bm.get('text', '')[:50])
                                        if bm_hash not in GLOBAL_MESSAGE_CACHE[contact]:
                                            if not db.is_message_processed(bm['sender'], bm['timestamp'], bm['text']):
                                                msgs_to_process.append(bm)
                                                GLOBAL_MESSAGE_CACHE[contact].add(bm_hash)
                                                db.mark_message_processed(bm['sender'], bm['timestamp'], bm['text'])

                            # --- 🛡️ BURST MESSAGE AGGREGATION & QUOTA PROTECTOR ---
                            if msgs_to_process:
                                if not is_group:
                                    # In DMs, all incoming messages belong to the same person.
                                    # Collapse all messages into 1 unified prompt so Udo replies once!
                                    if len(msgs_to_process) > 1:
                                        first_msg = msgs_to_process[0].copy()
                                        first_msg['burst_count'] = len(msgs_to_process)
                                        combined_texts = []
                                        for m in msgs_to_process:
                                            t = m.get('text', '').strip()
                                            if t: combined_texts.append(t)
                                            if m.get('image_data'): first_msg['image_data'] = m['image_data']
                                            if m.get('document_path'): first_msg['document_path'] = m['document_path']
                                            if m.get('audio_path'): first_msg['audio_path'] = m['audio_path']
                                            if m.get('element'): first_msg['element'] = m['element']
                                        first_msg['text'] = "\n".join(combined_texts)
                                        msgs_to_process = [first_msg]
                                        print(f"   📦 Collapsed {first_msg['burst_count']} DM messages into 1 unified prompt (Quota protected).")
                                else:
                                    # In Groups: Never reply to multiple messages consecutively.
                                    # Pick the directly mentioned message if present, otherwise latest.
                                    if len(msgs_to_process) > 1:
                                        target_m = None
                                        for m in msgs_to_process:
                                            if m.get('is_reply_to_me') or any(n.lower() in m.get('text', '').lower() for n in Config.MY_NICKNAMES):
                                                target_m = m
                                                break
                                        if not target_m:
                                            target_m = msgs_to_process[-1]
                                        print(f"   👥 Group burst ({len(msgs_to_process)} msgs). Selected 1 target message from {target_m['sender']}")
                                        msgs_to_process = [target_m]
                            # -----------------------------------------------------

                            # --- 🛑 ADMIN OVERRIDE: PAUSE / RESUME COMMANDS (DM ONLY) ---
                            admin_command_executed = False

                            # ONLY check for admin commands if it's a Direct Message
                            if not is_group:
                                for m in msgs_to_process:
                                    is_admin_sender = any(
                                        admin.lower() in m['sender'].lower() for admin in Config.ADMINS)
                                    if is_admin_sender:
                                        msg_text_lower = m['text'].lower()
                                        if "udo stop running" in msg_text_lower:
                                            set_pause('pause', 'admin')
                                            bot.send_msg("I don sleep.", quote_el=m.get('element'), is_group=False)
                                            admin_command_executed = True
                                        elif "udo start running" in msg_text_lower:
                                            set_pause('resume', 'admin')
                                            bot.send_msg("I don wake.", quote_el=m.get('element'), is_group=False)
                                            admin_command_executed = True
                                        elif msg_text_lower.startswith(("send ", "explain ", "tell ", "message ")):
                                            print(f"   👑 Admin Send Command Detected: {m['text']}")
                                            targets, msg_to_send, sch_time = brain.parse_admin_command(m['text'])
                                            if targets and msg_to_send:
                                                for tgt in targets:
                                                    if sch_time:
                                                        db.add_scheduled_message(tgt, msg_to_send, sch_time)
                                                    else:
                                                        db.add_scheduled_message(tgt, msg_to_send, 0) # 0 means immediate

                                                target_names_str = ", ".join(targets)
                                                if sch_time:
                                                    time_formatted = datetime.fromtimestamp(sch_time).strftime('%I:%M %p')
                                                    bot.send_msg(f"✅ Scheduled to send to {target_names_str} at {time_formatted}.", quote_el=m.get('element'), is_group=False)
                                                else:
                                                    bot.send_msg(f"✅ Queued to send immediately to {target_names_str}.", quote_el=m.get('element'), is_group=False)
                                            else:
                                                bot.send_msg("❌ Failed to parse send command. Format: send [msg] to [name1, name2] by [time]", quote_el=m.get('element'), is_group=False)
                                            admin_command_executed = True
                                        # --- NEW: ADMIN CONTACT COMMAND ---
                                        elif msg_text_lower.startswith(("save contact ", "add contact ", "update contact ", "save number ")):
                                            print(f"   👑 Admin Contact Command Detected: {m['text']}")
                                            from bot_utils import resolve_contact_name
                                            cmd_text = m['text']
                                            phone_match = re.search(r'(\+?234\s?[789][01]\d[\d\s-]{7,10}|0[789][01]\d[\d\s-]{7,9}|\+?\d[\d\s-]{9,15})', cmd_text)
                                            if phone_match:
                                                phone_val = re.sub(r'[\s-]', '', phone_match.group(1))
                                                name_candidate = re.sub(r'^(?:save\s+contact|add\s+contact|update\s+contact|save\s+number)\s+', '', cmd_text, flags=re.IGNORECASE)
                                                name_candidate = name_candidate.replace(phone_match.group(0), "").replace("for ", "").replace("as ", "").replace("to ", "").strip(" :,-")
                                                resolved_name = resolve_contact_name(name_candidate) if name_candidate else "Contact"
                                                brain.data.contacts.save_new_identity(phone_val, resolved_name)
                                                bot.send_msg(f"✅ Saved contact *{resolved_name}* with number `{phone_val}`.", quote_el=m.get('element'), is_group=False)
                                            else:
                                                bot.send_msg("❌ Please provide name and phone number (e.g. save contact Lovely Mum 08012345678)", quote_el=m.get('element'), is_group=False)
                                            admin_command_executed = True

                            if admin_command_executed:
                                # We exit the loop so it doesn't process other messages in this batch
                                break

                            # --- 💤 SOFT SLEEP (ADMIN): READ & FORWARD ONLY ---
                            if pause_mode == 'admin':
                                print(f"   💤 Bot is sleeping. Filtering {len(msgs_to_process)} messages for Admin...")
                                for m in msgs_to_process:
                                    # 1. Always check for schedules, even while sleeping
                                    scheduled_event = extract_schedule_events(brain, m)
                                    if scheduled_event:
                                        AdminNotifier.queue_notification(
                                            f"📅 *Schedule Alert (Sleeping):*\n{scheduled_event}\nFrom: {m['sender']}")

                                    # 2. Forward message to admin (FILTERED)
                                    is_admin_sender = any(
                                        admin.lower() in m['sender'].lower() for admin in Config.ADMINS)
                                    if not is_admin_sender:
                                        # ONLY forward DMs, or Group messages where the bot is specifically mentioned/quoted
                                        is_direct_mention = m.get('is_reply_to_me', False) or any(
                                            nick.lower() in m['text'].lower() for nick in Config.MY_NICKNAMES)

                                        if not is_group or is_direct_mention:
                                            chat_context = f"Group: {contact}" if is_group else "DM"
                                            AdminNotifier.queue_notification(
                                                f"💤 *Missed Msg ({chat_context}):*\nFrom: {m['sender']}\nMsg: {m['text'][:150]}")

                                break  # CRITICAL: Exit the message processing loop so AI does NOT generate replies!

                            if is_group:
                                print(f"   📝 Processing {len(msgs_to_process)} msgs...")
                            else:
                                print(f"   🔄 Processing {len(msgs_to_process)} DM msgs...")

                            for i, m in enumerate(msgs_to_process):
                                scheduled_event = extract_schedule_events(brain, m)
                                if scheduled_event:
                                    trigger_custom_alarm(bot, f"📅 Event: {scheduled_event}\nFrom: {m['sender']}")
                                    # Queue the schedule notification
                                    AdminNotifier.queue_notification(
                                        f"📅 *New Event Scheduled:*\n{scheduled_event}\nAdded by: {m['sender']}")

                                # --- UPDATE: PRINT MESSAGE WITH QUOTE ---
                                quote_info = f" [Replying to: {m['quote'][:30]}...]" if m.get('quote') else ""
                                print(f"   💬 {m['sender']}{quote_info}: {m['text']}")

                                current_msg_image = m.get('image_data')
                                current_document_path = m.get('document_path')
                                current_audio_path = m.get('audio_path')
                                current_is_reply_to_me = m.get('is_reply_to_me', False)
                                current_quote_text = m.get('quote')
                                current_msg_id = m.get('id')

                                reply = None
                                if is_group:
                                    reply = group_logic.handle_group(bot, brain, contact, m['sender'], m['text'],
                                                                     current_msg_image, quote_element=target_el,
                                                                     quote_text=current_quote_text,
                                                                     is_quote_reply_to_me=current_is_reply_to_me,
                                                                     is_target_group=is_target_group_check,
                                                                     document_path=current_document_path,
                                                                     audio_path=current_audio_path,
                                                                     quote_id=current_msg_id)
                                    if reply is None:
                                        print("        (Silent - No Trigger)")
                                        # --- ORIGINAL (COMMENTED OUT) ---
                                        # pass
                                        # --- UPDATED: Notify Nexus-prime ONLY when mentioned or replied to in groups ---
                                        is_admin_sender = any(admin.lower() in m['sender'].lower() for admin in Config.ADMINS)
                                        is_name_mentioned = any(nick.lower() in m.get('text', '').lower() for nick in Config.MY_NICKNAMES)
                                        if not is_admin_sender and (current_is_reply_to_me or is_name_mentioned):
                                            alert = f"📢 *Mentioned in '{contact}' by {m['sender']}*:\n\"{m['text'][:140]}\""
                                            AdminNotifier.queue_notification(alert)
                                else:
                                    # --- ORIGINAL (COMMENTED OUT) ---
                                    # should_quote = (m.get('burst_count', 1) > 1) or bool(current_msg_image or current_document_path or current_audio_path)
                                    # --- UPDATED: Dynamic Quoting (Burst, media, questions, or ~50% natural quote replies) ---
                                    is_question = any(q in m.get('text', '').lower() for q in ('?', 'wetin', 'how', 'why', 'who', 'where', 'when', 'what', 'describe', 'tell me'))
                                    spontaneous_quote = (random.random() < 0.50)
                                    should_quote = (m.get('burst_count', 1) > 1) or bool(current_msg_image or current_document_path or current_audio_path) or is_question or spontaneous_quote
                                    reply = dm_logic.handle_dm(bot, brain, contact, m['sender'], m['text'],
                                                               current_msg_image, quote_element=m.get('element'),
                                                               document_path=current_document_path,
                                                               audio_path=current_audio_path,
                                                               quote_id=current_msg_id,
                                                               should_quote=should_quote)

                                check_for_alarms(reply, m['sender'], m['text'], bot)

                                if not is_group and i < len(msgs_to_process) - 1:
                                    time.sleep(random.uniform(1.2, 2.0))

                            # --- 🔄 POST-REPLY IN-CHAT RESCAN (Catching Messages Sent While Bot Was Typing) ---
                            # Settle DOM so our own outgoing message bubble is committed to the page
                            time.sleep(1.2)

                            # Re-check the open chat page for any new messages sent below our reply
                            current_unread_limit = 10
                            continue

                        # 🛡️ ANTI-BAN HUMANIZATION: Natural linger before closing chat
                        time.sleep(random.uniform(0.8, 1.5))
                        # --- ORIGINAL (COMMENTED OUT) ---
                        # if not getattr(Config, 'DEBUG_STICK_TO_CHAT', None):
                        #     bot.close_chat()
                        # else:
                        #     print(f"   🔒 [Target Lock] Preserving active chat pane on '{Config.DEBUG_STICK_TO_CHAT}'.")
                        # --- UPDATED: Always cleanly exit the current chat before opening a new one ---
                        bot.close_chat()
                        time.sleep(random.uniform(0.6, 1.2))

                        # --- NEW: PROCESS ADMIN NOTIFICATIONS ---
                        # Send queued alerts unless the bot is hard-paused via keyboard
                        if pause_mode != 'keyboard':
                            AdminNotifier.process_notifications(bot)

                    else:
                        time.sleep(0.3)
                        
                        # --- EXECUTE ADMIN SCHEDULED MESSAGES ---
                        if pause_mode != 'keyboard':
                            due_msgs = db.get_due_scheduled_messages()
                            for msg in due_msgs:
                                msg_id, target, text = msg
                                print(f"   ⏰ Executing Admin Scheduled Msg to: {target}")
                                if bot.search_and_open_chat(target):
                                    bot.send_msg(text, is_group=False)
                                    db.mark_scheduled_message_sent(msg_id)
                                    bot.close_chat()
                                    time.sleep(1.0)
                                    print(f"   ✅ Message successfully sent to {target}!")
                                    AdminNotifier.queue_notification(f"✅ Delivered message to *{target}*:\n\"{text}\"")
                                else:
                                    print(f"   ❌ Could not find contact '{target}' to send scheduled message.")
                                    db.mark_scheduled_message_sent(msg_id)
                                    AdminNotifier.queue_notification(f"⚠️ Failed to deliver to *{target}*: Contact not found on WhatsApp.")

                            if due_msgs and pause_mode != 'keyboard':
                                AdminNotifier.process_notifications(bot)

                except (WebDriverException, ConnectionError, TimeoutException) as net_error:
                    print(f"\n⚠️ NETWORK ERROR: {net_error}")
                    try:
                        _ = bot.driver.window_handles
                        print("   🔄 Browser is still open. Waiting for internet connection (15s)...")
                        time.sleep(15)
                        continue
                    except:
                        print("   ❌ Browser Session Died. Restarting Bot Instance...")
                        try:
                            bot.quit()
                        except:
                            pass
                        break

                except Exception as e:
                    print(f"\n⚠️ UNEXPECTED ERROR: {e}")
                    time.sleep(5)
                    continue

        except Exception as critical:
            print(f"\n🔥 CRITICAL FAILURE: {critical}")
            print("   ⏳ Restarting in 10s...")
            try:
                bot.quit()
            except:
                pass
            time.sleep(10)


if __name__ == "__main__":
    main()