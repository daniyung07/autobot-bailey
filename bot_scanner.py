import time
import re
import io
import os
import zipfile
from PIL import Image
from selenium.webdriver.common.by import By
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import StaleElementReferenceException

from config import Config
from bot_utils import SCRAPER_SCRIPT, BATCH_SCRAPER_SCRIPT, sanitize_message


class BotScannerMixin:
    """
    Mixin class that handles reading chats, scraping messages, and analyzing content.
    Assumes access to self.driver, self.wait, self.media_handler, self.processed_media.
    """

    def get_unread(self):
        if not self.driver: return []
        try:
            return self.driver.find_elements(By.XPATH, Config.SELECTORS["UNREAD_BADGE"])
        except:
            return []

    def get_clean_text(self, bubble):
        try:
            return self.driver.execute_script(SCRAPER_SCRIPT, bubble)
        except:
            return {"quote": "", "reply": "", "sender_in_bubble": "", "time": ""}

    def is_visual_group(self):
        try:
            # Check the Header subtitle text - scoped correctly to conversation pane
            try:
                header_el = self.driver.find_element(By.XPATH, '//div[@id="main"]//header')
                lines = header_el.text.split('\n')
                if len(lines) > 1:
                    sub_txt = lines[1].lower()
                    if re.search(r',|\band \d+ others\b', sub_txt) or "group" in sub_txt or "members" in sub_txt:
                        return True
            except:
                pass

            return False
        except:
            return False

    def _extract_sender(self, msg_el, text_data=None):
        raw_sender = "Unknown"
        try:
            # 1. HIGHEST PRIORITY: Metadata (data-pre-plain-text) - 100% Accurate when present
            # WhatsApp injects this: "[10:45 AM, 2/26/2026] John Doe: "
            try:
                inner = msg_el.find_element(By.CSS_SELECTOR, "div.copyable-text")
                data = inner.get_attribute("data-pre-plain-text")
            except:
                data = msg_el.get_attribute("data-pre-plain-text")

            if data:
                parts = data.split('] ', 1)
                if len(parts) > 1:
                    name_part = parts[1].split(':', 1)[0].strip()
                    if name_part:
                        raw_sender = name_part

            # Sometimes the pushname is embedded directly in the raw data
            if "~" in raw_sender:
                parts = raw_sender.split("~")
                if len(parts) > 1:
                    pushname = parts[-1].strip()
                    if pushname:
                        raw_sender = pushname

            # 2. PUSHNAME (~ Name) EXTRACTION FROM DOM
            # If the sender is still a phone number or Unknown, look for the WhatsApp pushname (starts with ~)
            if raw_sender == "Unknown" or raw_sender.startswith("+") or raw_sender.replace(" ", "").replace("-",
                                                                                                            "").isdigit():
                try:
                    spans = msg_el.find_elements(By.XPATH, ".//span[contains(text(), '~')]")
                    for span in spans:
                        text = span.text.strip()
                        if text.startswith("~"):
                            push_name = text.replace("~", "").strip()
                            if push_name:
                                raw_sender = push_name
                            break
                except:
                    pass

            # 3. FALLBACK: Visual DOM Scrape (From bot_utils.py JS)
            if raw_sender == "Unknown" and text_data and text_data.get('sender_in_bubble'):
                s = text_data['sender_in_bubble'].strip()
                # Ensure it's not a stray timestamp or garbage
                if len(s) > 1 and not re.search(r'^\d{1,2}:\d{2}', s) and s != "??":
                    raw_sender = s

            # 4. FINAL FALLBACK: Raw Element Text Parsing
            if raw_sender == "Unknown":
                try:
                    lines = msg_el.text.strip().split('\n')
                    if lines:
                        first_line = lines[0].strip()
                        # Phone Number check
                        if re.match(r'^\+?\d[\d\s\-]{7,15}$', first_line):
                            raw_sender = first_line
                        # Pushname check
                        elif first_line.startswith("~"):
                            raw_sender = first_line.replace("~", "").strip()
                except:
                    pass

            # Clean up trailing colons or oddities just in case
            if raw_sender.endswith(":"):
                raw_sender = raw_sender[:-1].strip()

            return raw_sender

        except Exception as e:
            print(f"   ⚠️ Error extracting sender: {e}")
            return "Unknown"

    def _load_image_or_zip(self, path):
        if path.endswith('.zip'):
            with zipfile.ZipFile(path, 'r') as zip_ref:
                img_files = [f for f in zip_ref.namelist() if f.lower().endswith(('.png', '.jpg', '.jpeg'))]
                if img_files:
                    images = []
                    for img_file in img_files:
                        img_path = os.path.join(os.path.dirname(path), img_file)
                        zip_ref.extract(img_file, os.path.dirname(path))
                        images.append(Image.open(img_path))
                    return images
            raise ValueError("No valid images found in ZIP")
        return [Image.open(path)]

    def _capture_element_screenshot(self, element):
        """Try to grab actual image data from the <img> src, not a screenshot of the UI."""
        try:
            # Attempt 1: Read the image directly via its src URL using JS + canvas
            src = element.get_attribute("src") or ""
            if src.startswith("blob:") or src.startswith("http"):
                js = """
                var img = arguments[0];
                var canvas = document.createElement('canvas');
                canvas.width = img.naturalWidth || img.width;
                canvas.height = img.naturalHeight || img.height;
                var ctx = canvas.getContext('2d');
                ctx.drawImage(img, 0, 0);
                return canvas.toDataURL('image/png').split(',')[1];
                """
                b64 = self.driver.execute_script(js, element)
                if b64:
                    import base64
                    img_data = base64.b64decode(b64)
                    img = Image.open(io.BytesIO(img_data))
                    if img.width > 10 and img.height > 10:
                        return [img]
        except:
            pass
        # Attempt 2: Selenium element screenshot (captures UI around it — last resort)
        try:
            png = element.screenshot_as_png
            return [Image.open(io.BytesIO(png))]
        except:
            return None

    # --- ORIGINAL (COMMENTED OUT) ---
    # def get_last_image(self):
    #     try:
    #         # WhatsApp removed data-id. Now use conv-msg testid; exclude outgoing (tail-out).
    #         bubbles = self.driver.find_elements(
    #             By.XPATH,
    #             '//div[starts-with(@data-testid, "conv-msg-")]'
    #             '[not(.//span[@data-testid="tail-out"])]'
    #         )
    #         if not bubbles: return None
    #         last_bubble = bubbles[-1]
    #         imgs = last_bubble.find_elements(By.TAG_NAME, "img")
    #         if imgs:
    #             best_img = max(imgs, key=lambda i: i.size['width'] if i.size else 0)
    #             try:
    #                 src_key = best_img.get_attribute("src")
    #             except:
    #                 src_key = None
    #             dl_path = self.media_handler.download_image(best_img)
    #             if dl_path:
    #                 try:
    #                     msg_image_data = self._load_image_or_zip(dl_path)
    #                     print("   ✅ Loaded downloaded high-res image.")
    #                     if src_key: self.processed_media.add(src_key)
    #                     return msg_image_data
    #                 except Exception as e:
    #                     print(f"   ⚠️ Failed to open downloaded file ({e}). Taking screenshot.")
    #                     msg_image_data = self._capture_element_screenshot(best_img)
    #             else:
    #                 print("   ⚠️ Download failed. Taking screenshot.")
    #                 msg_image_data = self._capture_element_screenshot(best_img)
    #         return self._capture_element_screenshot(last_bubble)
    #     except Exception as e:
    #         print(f"   ⚠️ Error in get_last_image: {e}")
    #         pass
    #     return None

    # --- UPDATED: Robust Last Image Retrieval with Disk Cache & Modern Selectors ---
    def get_last_image(self):
        try:
            # 1. First check recent downloads in downloads/images directory (within last 15 mins)
            images_dir = os.path.join(self.media_handler.save_dir, "images")
            if os.path.exists(images_dir):
                files = [os.path.join(images_dir, f) for f in os.listdir(images_dir) if f.lower().endswith(('.jpg', '.jpeg', '.png', '.webp'))]
                if files:
                    files.sort(key=os.path.getmtime, reverse=True)
                    latest_file = files[0]
                    if (time.time() - os.path.getmtime(latest_file)) < 900:
                        print(f"   🖼️ [Image Memory] Reusing recently downloaded image: {os.path.basename(latest_file)}")
                        return self._load_image_or_zip(latest_file)

            # 2. Modern DOM query for last incoming message containing an image
            bubbles = self.driver.find_elements(
                By.XPATH,
                '//div[@id="main"]//div[@data-testid="msg-container"][not(.//span[@data-testid="tail-out"])][.//img]'
            )
            if bubbles:
                last_bubble = bubbles[-1]
                imgs = last_bubble.find_elements(By.TAG_NAME, "img")
                if imgs:
                    best_img = max(imgs, key=lambda i: i.size['width'] if i.size else 0)
                    dl_path = self.media_handler.download_via_dropdown(last_bubble, category="images")
                    if not dl_path:
                        dl_path = self.media_handler.download_image(best_img)
                    if dl_path:
                        return self._load_image_or_zip(dl_path)
                    return self._capture_element_screenshot(best_img)
                return self._capture_element_screenshot(last_bubble)
        except Exception as e:
            print(f"   ⚠️ Error in get_last_image: {e}")
        return None

    def check_image_type(self, img_element):
        return self.media_handler.check_image_type(img_element)

    def _is_same_burst_time(self, time_str1, time_str2):
        """Checks if two message timestamps belong to the same active burst session (< 30 minutes apart)."""
        if not time_str1 or not time_str2:
            return True
        try:
            t1_match = re.search(r'(\d{1,2}):(\d{2})(?:\s?([APap][Mm]))?', str(time_str1))
            t2_match = re.search(r'(\d{1,2}):(\d{2})(?:\s?([APap][Mm]))?', str(time_str2))
            if t1_match and t2_match:
                h1, m1, p1 = int(t1_match.group(1)), int(t1_match.group(2)), (t1_match.group(3) or '').upper()
                h2, m2, p2 = int(t2_match.group(1)), int(t2_match.group(2)), (t2_match.group(3) or '').upper()
                # If AM/PM differs (e.g. 8:32 PM vs 9:36 AM), they belong to separate conversation sessions
                if p1 and p2 and p1 != p2:
                    return False
                if p1 == 'PM' and h1 < 12: h1 += 12
                if p1 == 'AM' and h1 == 12: h1 = 0
                if p2 == 'PM' and h2 < 12: h2 += 12
                if p2 == 'AM' and h2 == 12: h2 = 0
                diff_minutes = abs((h1 * 60 + m1) - (h2 * 60 + m2))
                return diff_minutes <= 30
        except Exception:
            pass
        return True

    def get_chat_details(self, brain, limit=50, unread_count=1):
        contact = None
        is_target_group = False

        # --- FIX: Ensure Header is Loaded ---
        try:
            self.wait.until(EC.presence_of_element_located((By.XPATH, Config.SELECTORS["HEADER_NAME"])))
        except:
            time.sleep(1.0)

        try:
            header_el = self.driver.find_element(By.XPATH, Config.SELECTORS["HEADER_NAME"])
            contact = header_el.text.strip()
        except:
            pass

        if not contact:
            try:
                header_el = self.driver.find_element(By.XPATH, '//header//span[@title]')
                contact = header_el.get_attribute("title")
            except:
                pass

        if not contact:
            try:
                header_div = self.driver.find_element(By.XPATH, '//header//div[@role="button"]')
                imgs = header_div.find_elements(By.TAG_NAME, "img")
                contact = "".join([img.get_attribute("alt") for img in imgs])
            except:
                pass

        if not contact: contact = "Unknown_Group"
        is_target_group = any(g in contact for g in Config.TARGET_GROUPS)

        # FIX: Include restricted status in group context check
        is_group_context = is_target_group or self.is_visual_group() or self.is_current_chat_loaded_as_restricted

        quote_reply_target = None
        vip_image_file = None
        last_target_el = None
        last_msg_text = ""
        last_sender = "Unknown"
        is_quote_reply_to_me = False
        last_quote_text = None
        new_messages_list = []

        # --- ORIGINAL (COMMENTED OUT) ---
        # time.sleep(0.2)
        # msgs = self.driver.find_elements(By.XPATH, Config.SELECTORS["MSG_BUBBLES"])
        # if not msgs:
        #     time.sleep(1.0)  # Longer wait if no messages found initially
        #     msgs = self.driver.find_elements(By.XPATH, Config.SELECTORS["MSG_BUBBLES"])

        # --- UPDATED: Settle DOM & Ensure Scroll-To-Bottom for Complete Bubble Loading ---
        time.sleep(0.6)
        try:
            scroll_btns = self.driver.find_elements(By.XPATH, Config.SELECTORS.get("SCROLL_BOTTOM_BTN", '//button[@aria-label="Scroll to bottom"]'))
            if scroll_btns and scroll_btns[0].is_displayed():
                scroll_btns[0].click()
                time.sleep(0.3)
        except Exception:
            pass

        msgs = self.driver.find_elements(By.XPATH, Config.SELECTORS["MSG_BUBBLES"])
        if not msgs:
            time.sleep(1.0)
            msgs = self.driver.find_elements(By.XPATH, Config.SELECTORS["MSG_BUBBLES"])
        else:
            # Settle check: If React is rendering incoming bubbles, wait for stabilization
            time.sleep(0.4)
            latest_msgs = self.driver.find_elements(By.XPATH, Config.SELECTORS["MSG_BUBBLES"])
            if len(latest_msgs) > len(msgs):
                msgs = latest_msgs

        print(f"   🔍 [DEBUG] DOM loaded {len(msgs)} message bubbles.")

        backfill_limit = 15
        scrape_msgs = msgs[-backfill_limit:] if len(msgs) > backfill_limit else msgs

        # --- FIX: SMART BURST DETECTION (Reverse Scan) ---
        fresh_indices = set()
        msgs_len = len(scrape_msgs)
        temp_message_data = []

        # 1. Scrape all candidates first (Last 15)
        # Pre-build a normalised set of the bot's own names for fast lookup
        _my_names_norm = set(
            ''.join(c.lower() for c in n if c.isalnum())
            for n in Config.MY_NICKNAMES
        )

        batch_raw = None
        try:
            batch_raw = self.driver.execute_script(BATCH_SCRAPER_SCRIPT, scrape_msgs)
        except Exception:
            batch_raw = None

        if batch_raw and len(batch_raw) == msgs_len:
            for idx, item in enumerate(batch_raw):
                try:
                    msg_el = scrape_msgs[idx]
                    msg_id = item.get('id', '')
                    is_outgoing = item.get('is_outgoing', False)
                    sender = item.get('sender', 'Unknown')

                    if not is_outgoing and sender and sender != 'Unknown':
                        sender_norm = ''.join(c.lower() for c in sender if c.isalnum())
                        if sender_norm in _my_names_norm:
                            is_outgoing = True

                    sender_key = 'Me' if is_outgoing else sender
                    data = item.get('clean_data', {})

                    temp_message_data.append({
                        'sender': sender_key,
                        'time': item.get('time', ''),
                        'element': msg_el,
                        'clean_data': data,
                        'is_outgoing': is_outgoing,
                        'id': msg_id
                    })
                except Exception:
                    temp_message_data.append(None)
        else:
            for msg in scrape_msgs:
                try:
                    msg_id = msg.get_attribute('data-testid') or ''
                    try:
                        is_outgoing = (
                            len(msg.find_elements(By.XPATH, './/span[@data-testid="tail-out"]')) > 0 or
                            "message-out" in (msg.get_attribute("class") or "") or
                            len(msg.find_elements(By.XPATH, './/span[contains(@data-testid, "msg-check") or contains(@data-testid, "msg-dblcheck")]')) > 0
                        )
                    except:
                        is_outgoing = False

                    data = self.get_clean_text(msg)
                    sender = self._extract_sender(msg, data)

                    if not is_outgoing and sender:
                        sender_norm = ''.join(c.lower() for c in sender if c.isalnum())
                        if sender_norm in _my_names_norm:
                            is_outgoing = True

                    time_str = data.get('time', '')
                    sender_key = 'Me' if is_outgoing else sender

                    temp_message_data.append({
                        'sender': sender_key,
                        'time': time_str,
                        'element': msg,
                        'clean_data': data,
                        'is_outgoing': is_outgoing,
                        'id': msg_id
                    })
                except:
                    temp_message_data.append(None)

        # --- NEW: SENDER CLUSTER INHERITANCE ---
        # Fixes "Unknown_Member" for unloaded media or headerless messages in a continuous block
        for i, msg_info in enumerate(temp_message_data):
            if msg_info and msg_info['sender'] == "Unknown" and not msg_info['is_outgoing']:
                found_sender = "Unknown"

                # Scan backwards in the same incoming cluster
                for j in range(i - 1, -1, -1):
                    if not temp_message_data[j] or temp_message_data[j]['is_outgoing']: break
                    if temp_message_data[j]['sender'] != "Unknown":
                        found_sender = temp_message_data[j]['sender']
                        break

                # Scan forwards if not found backwards
                if found_sender == "Unknown":
                    for j in range(i + 1, len(temp_message_data)):
                        if not temp_message_data[j] or temp_message_data[j]['is_outgoing']: break
                        if temp_message_data[j]['sender'] != "Unknown":
                            found_sender = temp_message_data[j]['sender']
                            break

                if found_sender != "Unknown":
                    msg_info['sender'] = found_sender

        # 2. Mark Freshness (Backwards)
        last_fresh_info = None
        messages_marked_fresh = 0

        # --- ORIGINAL (COMMENTED OUT) ---
        # for i in range(msgs_len - 1, -1, -1):
        #     msg_info = temp_message_data[i]
        #     if not msg_info: continue
        # 
        #     # --- FIX: Skip Bot's own messages when counting unreads ---
        #     if msg_info['is_outgoing']:
        #         continue
        # 
        #     is_hit = False
        # 
        #     # Condition A: Strictly within unread count (e.g. Last 1 msg)
        #     if messages_marked_fresh < unread_count:
        #         is_hit = True
        # 
        #     # Condition B: Burst Detection
        #     elif last_fresh_info:
        #         if (msg_info['sender'] == last_fresh_info['sender'] and
        #                 msg_info['time'] == last_fresh_info['time'] and
        #                 msg_info['sender'] != "Me" and msg_info['sender'] != "Unknown"):
        #             is_hit = True
        # 
        #     if is_hit:
        #         fresh_indices.add(i)
        #         last_fresh_info = msg_info
        #         messages_marked_fresh += 1
        #     else:
        #         # Once the chain breaks (different sender or time), stop looking back.
        #         break

        # --- UPDATED: Robust Message Freshness & Unbroken Burst Scanning ---
        # Never drop previous unread messages in DMs or bursts just because of minute changes or badge desync
        for i in range(msgs_len - 1, -1, -1):
            msg_info = temp_message_data[i]
            if not msg_info: continue

            # If we hit an outgoing message from the bot:
            if msg_info['is_outgoing']:
                # Once we reach our own outgoing message, any message before that has already been replied to!
                # Even if messages_marked_fresh == 0, hitting an outgoing message at the bottom means the latest message
                # is our own reply and there are NO unreplied incoming messages. Never walk back past our own outgoing reply.
                break

            is_hit = False

            # Condition A: Within unread count (e.g. Last N msgs)
            if messages_marked_fresh < unread_count:
                is_hit = True
            # Condition B: In DMs, consecutive incoming messages belonging to the same burst session (< 30 mins)
            elif not is_group_context:
                if last_fresh_info and not self._is_same_burst_time(msg_info.get('time'), last_fresh_info.get('time')):
                    # Stop walkback across massive time gaps (e.g. 9:36 AM vs 8:32 PM from separate sessions)
                    break
                is_hit = True
            # Condition C: In Groups, collect consecutive messages from the same sender cluster
            elif last_fresh_info and msg_info['sender'] == last_fresh_info['sender'] and msg_info['sender'] not in ("Me", "Unknown"):
                is_hit = True

            if is_hit:
                fresh_indices.add(i)
                last_fresh_info = msg_info
                messages_marked_fresh += 1
            else:
                # Group chain ended from different sender
                break

        print(f"   🔍 [DEBUG] Identified {len(fresh_indices)} fresh messages (Target unread: {unread_count}).")

        # 3. Standard Forward Processing (Only for Fresh Indices)
        history_buffer = []
        scan_start_index = len(msgs) - len(scrape_msgs)

        for i, msg in enumerate(scrape_msgs):
            try:
                # Skip processing if not identified as fresh/part of burst
                is_fresh = (i in fresh_indices)

                # Retrieve pre-scraped data if available to save time
                pre_scraped = temp_message_data[i] if i < len(temp_message_data) else None

                if pre_scraped:
                    text_data = pre_scraped['clean_data']
                    sender = pre_scraped['sender']
                    msg_id = pre_scraped['id']
                else:
                    text_data = self.get_clean_text(msg)
                    sender = self._extract_sender(msg, text_data)
                    msg_id = msg.get_attribute("data-testid") or ""

                real_index = scan_start_index + i
                is_msg_reply_to_me = False

                raw_reply = text_data.get('reply', '').strip()
                full_text = sanitize_message(raw_reply)
                current_quote = text_data.get('quote', '').strip()

                # --- FIX: TIMESTAMP NORMALIZATION ---
                raw_time = text_data.get('time', '')
                try:
                    if not raw_time:
                        real_time = time.strftime("[%Y-%m-%d %H:%M]")
                    else:
                        clean_ts = raw_time.replace("[", "").replace("]", "").replace("at", "").strip()
                        if "/" in clean_ts or "-" in clean_ts:
                            # Has date already
                            if len(clean_ts.split()) == 1:
                                # Just date, append time
                                real_time = f"[{clean_ts} {time.strftime('%H:%M')}]"
                            else:
                                real_time = f"[{clean_ts}]"
                        else:
                            today_date = time.strftime("%Y-%m-%d")
                            real_time = f"[{today_date} {clean_ts}]"
                except Exception:
                    real_time = time.strftime("[%Y-%m-%d %H:%M]")

                if current_quote and (current_quote.startswith("You|") or current_quote == "You"):
                    is_msg_reply_to_me = True

                if not current_quote and full_text.startswith("You\n"):
                    lines = full_text.split('\n')
                    if len(lines) >= 3:
                        current_quote = "You (Quote Fallback)"
                        full_text = "\n".join(lines[2:]).strip()
                        is_msg_reply_to_me = True

                # --- DIRECTION CHECK (data-id is gone; use pre-scraped tail-out flag) ---
                # Primary: use the flag from scrape pass (tail-out span + nickname check)
                is_outgoing_msg = pre_scraped['is_outgoing'] if pre_scraped else False
                # Secondary: if still not flagged, check sender against bot's own names
                if not is_outgoing_msg and sender:
                    sender_norm = ''.join(c.lower() for c in sender if c.isalnum())
                    if sender_norm in _my_names_norm:
                        is_outgoing_msg = True
                # All conv-msg-{HASH} bubbles that are NOT outgoing are incoming
                is_incoming_msg = msg_id.startswith("conv-msg-") and not is_outgoing_msg

                if is_incoming_msg:
                    if sender and sender != "Unknown" and sender != contact:
                        s_clean = ''.join(char.lower() for char in sender if char.isalnum())
                        c_clean = ''.join(char.lower() for char in contact if char.isalnum())
                        if len(s_clean) > 2 and len(c_clean) > 2:
                            if s_clean not in c_clean and c_clean not in s_clean:
                                is_group_context = True

                    if (sender == "Unknown" or sender is None) and is_group_context: sender = "Unknown_Member"
                    if sender == "Unknown" and not is_group_context: sender = contact
                elif is_outgoing_msg:
                    sender = "Me"

                imgs = msg.find_elements(By.TAG_NAME, "img")
                is_sticker = False
                msg_image_data = None

                if imgs:
                    for img in imgs:
                        img_type = self.check_image_type(img)
                        try:
                            src_key = img.get_attribute("src")
                            if src_key in self.processed_media:
                                continue
                        except:
                            src_key = None

                        if img_type in ('emoji', 'avatar'):
                            continue
                        elif img_type == 'sticker':
                            print(f"   🎨 Sticker detected.")
                            if not full_text or len(full_text) < 2: full_text = "[Sticker]"
                            is_sticker = True
                            if src_key: self.processed_media.add(src_key)
                            break
                        elif img_type == 'photo':
                            if is_fresh:
                                if "[Video Attached]" in full_text or "Video" in full_text:
                                    print("   🎥 Video thumbnail detected. Skipping image download.")
                                    continue

                                # Dedup by message ID
                                img_msg_key = f"IMG_{msg_id}" if msg_id else None
                                if img_msg_key and img_msg_key in self.processed_media:
                                    print(f"   ♻️ Image(s) already downloaded this session. Skipping.")
                                    break

                                # --- ORIGINAL (COMMENTED OUT) ---
                                # allow_download = False
                                # if not is_outgoing_msg:
                                #     if is_group_context:
                                #         if Config.ENABLE_IMAGE_ANALYSIS_GROUP and is_target_group:
                                #             s_norm = ''.join(c.lower() for c in sender if c.isalnum())
                                #             for vip in Config.VIP_PEOPLE:
                                #                 v_norm = ''.join(c.lower() for c in vip if c.isalnum())
                                #                 if v_norm in s_norm:
                                #                     allow_download = True
                                #                     break
                                #     else:
                                #         if Config.ENABLE_IMAGE_ANALYSIS_DM:
                                #             allow_download = True
                                #
                                # if allow_download:
                                #     print(f"   📸 Extracting image (Blob + Dropdown fallback)...")
                                #     dl_path = self.media_handler.download_image(img)
                                #     if not dl_path:
                                #         print("   🔽 Blob extract returned none, trying Dropdown Download...")
                                #         dl_path = self.media_handler.download_via_dropdown(msg, category="images")

                                # --- UPDATED: Universal Dropdown Download as Primary Pipeline for DMs & Groups ---
                                allow_download = False
                                if not is_outgoing_msg:
                                    if is_group_context:
                                        if Config.ENABLE_IMAGE_ANALYSIS_GROUP:
                                            allow_download = True
                                    else:
                                        if Config.ENABLE_IMAGE_ANALYSIS_DM:
                                            allow_download = True

                                if allow_download:
                                    print(f"   📸 Downloading image (Dropdown first)...")
                                    dl_path = self.media_handler.download_via_dropdown(msg, category="images")
                                    if not dl_path:
                                        print("   🔽 Dropdown download returned none, falling back to Blob Viewer...")
                                        dl_path = self.media_handler.download_image(img)

                                    if msg_image_data is None:
                                        msg_image_data = []

                                    if dl_path:
                                        try:
                                            data = self._load_image_or_zip(dl_path)
                                            if isinstance(data, list):
                                                msg_image_data.extend(data)
                                            else:
                                                msg_image_data.append(data)
                                            print("   ✅ Loaded downloaded high-res image.")
                                            if src_key: self.processed_media.add(src_key)
                                        except Exception as e:
                                            print(f"   ⚠️ Failed to open file ({e}). Taking screenshot.")
                                            shot = self._capture_element_screenshot(img)
                                            if not shot:
                                                try: shot = self._capture_element_screenshot(msg)
                                                except Exception: shot = None
                                            if shot:
                                                if isinstance(shot, list):
                                                    msg_image_data.extend([x for x in shot if x is not None])
                                                else:
                                                    msg_image_data.append(shot)
                                    else:
                                        print("   ⚠️ Download failed. Taking screenshot.")
                                        shot = self._capture_element_screenshot(img)
                                        if not shot:
                                            try: shot = self._capture_element_screenshot(msg)
                                            except Exception: shot = None
                                        if shot:
                                            if isinstance(shot, list):
                                                msg_image_data.extend([x for x in shot if x is not None])
                                            else:
                                                msg_image_data.append(shot)

                                    if msg_image_data is not None and len(msg_image_data) == 0:
                                        msg_image_data = None
                                else:
                                    # Fallback
                                    pass
                                
                                # FIX: If it's an image, prevent UI text like "ic-download 40 kB" from being read as a message.
                                if not full_text or "ic-download" in full_text or "View Once" in full_text or len(full_text) < 15:
                                    full_text = "[Image Attached]"
                                elif "[Image Attached]" not in full_text:
                                    full_text += " [Image Attached]"

                            if src_key: self.processed_media.add(src_key)
                            
                            # Keep processing the next img in the album! No more break.
                    
                    # Mark the whole message as processed for images after the loop
                    if is_fresh and msg_id:
                        self.processed_media.add(f"IMG_{msg_id}")

                document_path = None
                if is_fresh and "[Document Attached" in full_text:
                    doc_signature = f"DOC_{msg_id}"
                    if doc_signature in self.processed_media:
                        print(f"   ⏭️ Document already processed: {doc_signature}")
                    else:
                        should_download = False
                        if not is_group_context and Config.ENABLE_DOCUMENT_ANALYSIS_DM:
                            should_download = True
                        elif is_group_context and Config.ENABLE_DOCUMENT_ANALYSIS_GROUP:
                            should_download = True

                        # --- ORIGINAL (COMMENTED OUT) ---
                        # if should_download:
                        #     hint = full_text.split(":", 1)[1].strip("]") if ":" in full_text else "Document"
                        #     document_path = self.media_handler.download_document(msg, filename_hint=hint)
                        #     if document_path:
                        #         self.processed_media.add(doc_signature)
                        #     else:
                        #         print("   ⚠️ Document download failed. Resetting path.")
                        #         document_path = None
                        # else:
                        #     print("   📄 Document detected but analysis disabled. Skipping download.")
                        # 
                        # audio_path = None

                        # --- UPDATED: Document & Audio Dropdown Download Pipeline ---
                        if should_download:
                            hint = full_text.split(":", 1)[1].strip("]") if ":" in full_text else "Document"
                            document_path = self.media_handler.download_document(msg, filename_hint=hint)
                            if not document_path:
                                document_path = self.media_handler.download_via_dropdown(msg, category="documents")
                            if document_path:
                                self.processed_media.add(doc_signature)
                            else:
                                print("   ⚠️ Document download failed. Resetting path.")
                                document_path = None
                        else:
                            print("   📄 Document detected but analysis disabled. Skipping download.")

                # Audio / Voice Note Detection & Dropdown Download
                audio_path = None
                is_audio_element = False
                try:
                    if msg.find_elements(By.XPATH, './/button[contains(@aria-label, "voice")] | .//audio | .//*[local-name()="svg"]/*[local-name()="title" and text()="ic-mic"]'):
                        is_audio_element = True
                except Exception:
                    pass

                if is_fresh and is_audio_element:
                    audio_sig = f"AUD_{msg_id}"
                    if audio_sig not in self.processed_media:
                        allow_audio = False
                        if not is_group_context and Config.ENABLE_AUDIO_ANALYSIS_DM:
                            allow_audio = True
                        elif is_group_context and Config.ENABLE_AUDIO_ANALYSIS_GROUP:
                            allow_audio = True

                        if allow_audio:
                            print("   🎤 Voice note detected. Triggering Dropdown Download...")
                            audio_path = self.media_handler.download_via_dropdown(msg, category="audio")
                            if audio_path:
                                self.processed_media.add(audio_sig)
                                if "[Voice Note Attached]" not in full_text:
                                    full_text = (full_text + " [Voice Note Attached]").strip()

                # Photo attached (downloaded or screenshot) — append label to text
                if msg_image_data and not is_sticker:
                    if "[Image Attached]" not in full_text:
                        full_text += " [Image Attached]"
                    vip_image_file = msg_image_data

                if not is_sticker and not full_text:
                    if "view once" in msg.text.lower():
                        full_text = "[View Once Detected]"
                    elif imgs:
                        full_text = "[Image Attached]"

                # Skip deleted messages entirely
                if "deleted this message" in full_text.lower() or "this message was deleted" in full_text.lower():
                    continue

                if full_text:
                    history_buffer.append({
                        'sender': sender, 'text': full_text, 'quote': current_quote, 'timestamp': real_time
                    })

                if is_incoming_msg:
                    if is_fresh:
                        if full_text or msg_image_data or document_path or audio_path:
                            new_messages_list.append({
                                "sender": sender,
                                "text": full_text,
                                "quote": current_quote,
                                "is_reply_to_me": is_msg_reply_to_me,
                                "image_data": msg_image_data,
                                "document_path": document_path,
                                "audio_path": audio_path,
                                "element": msg,
                                "timestamp": real_time,
                                "id": msg_id
                            })

                    if current_quote:
                        last_quote_text = current_quote
                        if is_fresh and is_msg_reply_to_me:
                            is_quote_reply_to_me = True
                            quote_reply_target = msg
                    else:
                        if is_fresh: last_quote_text = None

                    last_sender = sender
                    last_target_el = msg
                    last_msg_text = full_text

            except StaleElementReferenceException:
                # IMPORTANT: If DOM updates during loop, stop processing current batch to avoid crashes.
                # Main loop will re-scan immediately anyway.
                print(f"   ⚠️ Stale element detected at msg {i}. Stopping batch scan.")
                break
            except Exception as e:
                print(f"   ⚠️ Error processing message {i}: {e}")
                continue

        brain.history.backfill_history(contact, history_buffer)
        if is_quote_reply_to_me and quote_reply_target: last_target_el = quote_reply_target
        return contact, last_msg_text, last_sender, last_target_el, is_quote_reply_to_me, is_target_group, last_quote_text, vip_image_file, new_messages_list