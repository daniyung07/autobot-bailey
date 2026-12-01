import os
import time
import random
import logging
import pyperclip
import emoji
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.common.exceptions import TimeoutException
from selenium.webdriver import ActionChains

from config import Config
from media_handler import MediaHandler
from bot_setup import init_driver, kill_zombies
from bot_scanner import BotScannerMixin

# Suppress noisy logs from the driver
logging.getLogger('uc').setLevel(logging.ERROR)


class WhatsAppBot(BotScannerMixin):
    def __init__(self):
        print("ðŸš€ Initializing Udo Bot (Modular Mode)...")
        kill_zombies()
        self.driver = init_driver()

        # --- FIX: Session Memory for Media ---
        self.processed_media = set()

        # --- FIX: Track Chat State ---
        self.is_current_chat_loaded_as_restricted = False

        if self.driver:
            self.wait = WebDriverWait(self.driver, 120)
            self.media_handler = MediaHandler(self.driver)
        else:
            print("âŒ Failed to initialize driver.")
            exit()

    def wait_for_login(self):
        if not self.driver: return False
        print("\nðŸ”´ ACTION REQUIRED: Check the Chrome window. Scan QR Code if needed.")
        try:
            self.wait.until(EC.presence_of_element_located((By.XPATH, Config.SELECTORS["CHAT_LIST"])))
            print("âœ… Logged in! Udo is active.")
            return True
        except:
            print("âš ï¸ Login Timed Out.")
            return False

    def open_chat(self, element):
        self.is_current_chat_loaded_as_restricted = False
        try:
            # 1. Dismiss any stale overlays/menus left from the previous chat
            try:
                ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
            except:
                pass

            # 2. Scroll the badge into the visible area of the chat list, then click
            try:
                self.driver.execute_script(
                    "arguments[0].scrollIntoView({block:'nearest', inline:'nearest'});", element)
            except:
                pass

            element.click()

            # 3. Wait for the conversation pane to load
            try:
                WebDriverWait(self.driver, 10).until(
                    EC.presence_of_element_located((By.XPATH, Config.SELECTORS["INPUT_BOX"])))
                return True
            except TimeoutException:
                try:
                    self.driver.find_element(By.XPATH, Config.SELECTORS["HEADER_NAME"])
                    print("   âš ï¸ Chat opened but no input box found (Read-Only/Restricted).")
                    self.is_current_chat_loaded_as_restricted = True
                    return True
                except:
                    return True
        except Exception as e:
            print(f"   âš ï¸ Error clicking chat: {e}")
            return False

    def _find_active_chat_element(self):
        """Finds the currently active chat element in the sidebar using multiple fallback strategies."""
        selectors = [
            Config.SELECTORS.get("ACTIVE_CHAT", "//div[@id='pane-side']//div[@aria-selected='true']"),
            "//div[@id='pane-side']//div[@aria-selected='true']",
            "//div[@aria-label='Chat list']//div[@aria-selected='true']",
            "//div[@id='side']//div[@aria-selected='true']",
            "//div[@data-testid='cell-frame-container'][ancestor::div[@aria-selected='true'] or @aria-selected='true']",
            "//div[@role='listitem' and @aria-selected='true']",
            "//div[@id='pane-side']//div[contains(@class, 'active') or contains(@class, 'selected')]"
        ]
        for sel in selectors:
            try:
                elements = self.driver.find_elements(By.XPATH, sel)
                if elements and elements[0].is_displayed():
                    return elements[0]
            except Exception:
                pass

        # Fallback: Find chat matching the currently open chat header title
        try:
            header_elements = self.driver.find_elements(By.XPATH, Config.SELECTORS["HEADER_NAME"])
            if header_elements:
                chat_title = header_elements[0].text.strip()
                if chat_title:
                    clean_digits = re.sub(r'\D', '', chat_title)
                    title_selectors = [
                        f"//div[@aria-label='Chat list']//span[@title='{chat_title}']/ancestor::div[@data-testid='cell-frame-container' or @role='listitem'][1]",
                        f"//div[@id='pane-side']//span[@title='{chat_title}']/ancestor::div[@data-testid='cell-frame-container' or @role='listitem'][1]",
                        f"//div[@id='pane-side']//span[contains(@title, '{chat_title}')]/ancestor::div[@data-testid='cell-frame-container' or @role='listitem'][1]",
                        f"//div[@id='pane-side']//div[@data-testid='cell-frame-container'][contains(., '{chat_title}')]"
                    ]
                    if clean_digits and len(clean_digits) >= 8:
                        title_selectors.append(f"//div[@id='pane-side']//div[@data-testid='cell-frame-container'][contains(., '{clean_digits[-8:]}')]")

                    for tsel in title_selectors:
                        try:
                            found = self.driver.find_elements(By.XPATH, tsel)
                            if found and found[0].is_displayed():
                                return found[0]
                        except Exception:
                            pass
        except Exception:
            pass

        return None

    def _find_mark_unread_menu_item(self):
        """Finds the 'Mark as unread' item in the opened context menu."""
        selectors = [
            Config.SELECTORS.get("MARK_UNREAD_OPTION", "//span[contains(text(), 'Mark as unread')]"),
            "//div[@role='application']//*[translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='mark as unread']",
            "//ul[@role='menu']//*[translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='mark as unread']",
            "//*[contains(@class, 'menu')]//*[translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='mark as unread']",
            "//span[@data-icon='chat-unread-refreshed']/ancestor::*[@role='button' or @role='menuitem' or self::li][1]",
            "//*[@aria-label='Mark as unread']",
            "//div[contains(text(), 'Mark as unread') or contains(., 'Mark as unread')]",
            "//li[contains(text(), 'Mark as unread') or contains(., 'Mark as unread')]",
            "//span[contains(text(), 'Mark as unread') or contains(., 'Mark as unread')]"
        ]
        for sel in selectors:
            try:
                elements = self.driver.find_elements(By.XPATH, sel)
                for el in elements:
                    if el.is_displayed():
                        return el
            except Exception:
                pass
        return None

    def _find_mark_read_menu_item(self):
        """Checks if context menu displays 'Mark as read', indicating chat is already marked unread."""
        selectors = [
            "//div[@role='application']//*[translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='mark as read']",
            "//ul[@role='menu']//*[translate(text(), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz')='mark as read']",
            "//div[text()='Mark as read' or contains(text(), 'Mark as read')]",
            "//li[text()='Mark as read' or contains(text(), 'Mark as read')]"
        ]
        for sel in selectors:
            try:
                elements = self.driver.find_elements(By.XPATH, sel)
                for el in elements:
                    if el.is_displayed():
                        return el
            except Exception:
                pass
        return None

    def _is_active_chat_marked_unread(self):
        """Checks whether the active chat row in the sidebar displays an unread badge or dot."""
        try:
            active_chat = self._find_active_chat_element()
            if active_chat:
                indicators = active_chat.find_elements(
                    By.XPATH,
                    ".//*[@data-testid='icon-unread-count'] | "
                    ".//span[@data-icon='chat-unread-refreshed'] | "
                    ".//*[contains(@aria-label, 'unread')]"
                )
                if indicators and any(ind.is_displayed() for ind in indicators):
                    return True
        except Exception:
            pass
        return False

    def mark_as_unread(self):
        """
        Robustly marks the currently active chat as unread on WhatsApp Web.
        Uses a 3-tier strategy:
        1. Native Keyboard Shortcut (Ctrl + Alt + Shift + U)
        2. Direct Context Menu click via ActionChains context_click
        3. Synthetic DOM contextmenu event dispatch with resilient multi-selector fallback
        """
        print("   🔵 Attempting to mark active chat as unread...")

        # --- STRATEGY 1: Native Keyboard Shortcut (Ctrl + Alt + Shift + U) ---
        try:
            # Unfocus input box if focused by pressing Escape once
            try:
                body = self.driver.find_element(By.TAG_NAME, 'body')
                body.send_keys(Keys.ESCAPE)
                time.sleep(0.2)
            except Exception:
                pass

            ActionChains(self.driver) \
                .key_down(Keys.CONTROL) \
                .key_down(Keys.ALT) \
                .key_down(Keys.SHIFT) \
                .send_keys('u') \
                .key_up(Keys.SHIFT) \
                .key_up(Keys.ALT) \
                .key_up(Keys.CONTROL) \
                .perform()
            time.sleep(0.5)

            if self._is_active_chat_marked_unread():
                print("   ✅ Successfully marked active chat as unread via keyboard shortcut.")
                return True
        except Exception as sc_err:
            print(f"   ℹ️ Keyboard shortcut attempt note: {sc_err}")

        # --- STRATEGY 2: Context Menu via Right-Click ---
        try:
            active_chat = self._find_active_chat_element()
            if not active_chat:
                print("   ⚠️ Could not locate active chat element in sidebar.")
                return False

            # Scroll into visible area
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});", active_chat)
                time.sleep(0.3)
            except Exception:
                pass

            # Step 2a: Right-click active chat
            try:
                ActionChains(self.driver).context_click(active_chat).perform()
                time.sleep(0.5)
            except Exception as rc_err:
                print(f"   ℹ️ ActionChains context_click note: {rc_err}, trying JS event...")
                self.driver.execute_script(
                    "var evt = new MouseEvent('contextmenu', {bubbles: true, cancelable: true, view: window, buttons: 2});"
                    "arguments[0].dispatchEvent(evt);", active_chat
                )
                time.sleep(0.5)

            # Step 2b: Locate 'Mark as unread' in the context menu
            mark_btn = self._find_mark_unread_menu_item()
            if mark_btn:
                try:
                    mark_btn.click()
                except Exception:
                    self.driver.execute_script("arguments[0].click();", mark_btn)
                print("   ✅ Successfully marked active chat as unread via context menu.")
                time.sleep(0.5)
                return True
            else:
                # Check if it's already marked unread (menu displays 'Mark as read')
                if self._find_mark_read_menu_item():
                    print("   ℹ️ Chat is ALREADY marked as unread. Dismissing menu.")
                    try:
                        ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
                    except Exception:
                        pass
                    return True

                # Step 2c: Fallback hover down-arrow chevron button
                try:
                    ActionChains(self.driver).move_to_element(active_chat).perform()
                    time.sleep(0.3)
                    chevron_btn = active_chat.find_element(
                        By.XPATH,
                        ".//span[@data-icon='down-context' or @data-icon='down'] | .//div[@role='button'][contains(@aria-label, 'menu') or contains(@aria-label, 'context')]"
                    )
                    chevron_btn.click()
                    time.sleep(0.5)
                    mark_btn = self._find_mark_unread_menu_item()
                    if mark_btn:
                        try:
                            mark_btn.click()
                        except Exception:
                            self.driver.execute_script("arguments[0].click();", mark_btn)
                        print("   ✅ Successfully marked active chat as unread via chevron menu.")
                        time.sleep(0.5)
                        return True
                except Exception:
                    pass

                print("   ⚠️ 'Mark as unread' menu option not found in context menu.")
                # Dismiss any stale context menu
                try:
                    ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
                except Exception:
                    pass
        except Exception as e:
            print(f"   ⚠️ Failed to mark as unread via context menu: {e}")
            try:
                ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
            except Exception:
                pass

        return False

    def react_to_message(self, message_element, emoji_char=None):
        return self.media_handler.react_to_message(message_element, emoji_char)

    # --- UPDATED: Direct Dropdown Media Download Method ---
    def download_media_via_dropdown(self, message_element, category="misc"):
        """Downloads media or documents directly via the message bubble dropdown menu."""
        return self.media_handler.download_via_dropdown(message_element, category=category)

    def send_voice_note(self, filename):
        full_path = os.path.join(Config.VOICE_BANK_DIR, filename)
        if not os.path.exists(full_path):
            print(f"   âš ï¸ Audio file not found: {full_path}")
            return False
        return self.media_handler.send_attachment(full_path)

    # --- ORIGINAL (COMMENTED OUT) ---
    # def send_msg(self, text, quote_el=None, typing_time=0.0, reply_to_id=None, is_group=False):
    #     if not text: return False
    #     
    #     # Strip alarm tags before sending so the user doesn't see them
    #     clean_text = text.replace("[GAME_EXCUSE]", "").replace("[GENERAL_EXCUSE]", "").replace("[PERSONAL_ALARM]", "").strip()
    # 
    #     # --- NEW: VOICE NOTE HANDLING ---
    #     if text.startswith("AUDIO::"):
    #         filename = text.split("::")[1]
    #         return self.send_voice_note(filename)
    # 
    #     try:
    #         # 1. Handle Quoting
    #         if quote_el:
    #             try:
    #                 self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", quote_el)
    #                 time.sleep(0.5)
    #                 self.driver.execute_script(
    #                     "var evt = new MouseEvent('dblclick', {'view': window,'bubbles': true,'cancelable': true}); arguments[0].dispatchEvent(evt);",
    #                     quote_el)
    #                 time.sleep(0.8)
    #             except:
    #                 pass

    # --- UPDATED: send_msg with Quote-Verification & Scroll-Recovery Guard ---
    def send_msg(self, text, quote_el=None, typing_time=0.0, reply_to_id=None, is_group=False, expected_quote_text=None):
        if not text: return False

        # Strip alarm tags before sending so the user doesn't see them
        clean_text = text.replace("[GAME_EXCUSE]", "").replace("[GENERAL_EXCUSE]", "").replace("[PERSONAL_ALARM]", "").strip()

        # --- NEW: VOICE NOTE HANDLING ---
        if text.startswith("AUDIO::"):
            filename = text.split("::")[1]
            return self.send_voice_note(filename)

        try:
            # 0. Scroll Recovery: Check if chat is scrolled up
            try:
                scroll_btn = self.driver.find_elements(By.XPATH, Config.SELECTORS.get("SCROLL_BOTTOM_BTN", '//button[@aria-label="Scroll to bottom"]'))
                if scroll_btn and scroll_btn[0].is_displayed():
                    print("   ⬇️ [Scroll Recovery] Chat was scrolled up. Returning to bottom...")
                    scroll_btn[0].click()
                    time.sleep(0.3)
            except Exception:
                pass

            # 1. Handle Quoting with Strict Verification
            if quote_el:
                try:
                    # Target inner msg-container for clean click
                    try:
                        target = quote_el.find_element(By.XPATH, './/div[@data-testid="msg-container"]')
                    except Exception:
                        target = quote_el

                    self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
                    time.sleep(0.3)
                    self.driver.execute_script(
                        "var evt = new MouseEvent('dblclick', {'view': window,'bubbles': true,'cancelable': true}); arguments[0].dispatchEvent(evt);",
                        target)
                    time.sleep(0.5)

                    # Verify footer quote preview banner
                    quote_box = self.driver.find_elements(By.XPATH, Config.SELECTORS.get("QUOTE_CONTAINER_FOOTER", '//footer//div[@aria-label="Quoted message"]'))
                    if quote_box:
                        text_els = quote_box[0].find_elements(By.XPATH, Config.SELECTORS.get("QUOTE_TEXT_FOOTER", './/*[@data-testid="selectable-text"]'))
                        actual_quote = text_els[0].text.strip() if text_els else ""
                        if expected_quote_text:
                            act_clean = ''.join(e for e in actual_quote.lower() if e.isalnum())
                            exp_full_clean = ''.join(e for e in expected_quote_text.lower() if e.isalnum())

                            is_quote_verified = False
                            if act_clean and exp_full_clean:
                                # 1. Direct match: actual quote is part of expected text or vice-versa
                                if act_clean[:20] in exp_full_clean or exp_full_clean[:20] in act_clean:
                                    is_quote_verified = True
                                else:
                                    # 2. Line-by-line check across collapsed burst messages
                                    for line in expected_quote_text.split('\n'):
                                        line_clean = ''.join(e for e in line.lower() if e.isalnum())
                                        if line_clean and (act_clean[:20] in line_clean or line_clean[:20] in act_clean):
                                            is_quote_verified = True
                                            break

                            if not is_quote_verified and act_clean and exp_full_clean:
                                print(f"   ⚠️ [Quote Verification Guard] Mismatch! Quoted '{actual_quote[:25]}' but expected '{expected_quote_text[:25]}'. Dismissing quote.")
                                cancel_btns = self.driver.find_elements(By.XPATH, Config.SELECTORS.get("QUOTE_CANCEL_BTN", '//footer//button[@aria-label="Cancel"]'))
                                if cancel_btns:
                                    cancel_btns[0].click()
                                    time.sleep(0.2)
                            elif is_quote_verified:
                                print(f"   ✅ [Quote Verification Guard] Verified quote matching '{actual_quote[:25]}'.")
                except Exception as q_err:
                    print(f"   ℹ️ Quoting setup note: {q_err}")

            # 2. Focus Input
            input_box = self.wait.until(EC.presence_of_element_located((By.XPATH, Config.SELECTORS["INPUT_BOX"])))
            self.driver.execute_script("arguments[0].focus();", input_box)
            try:
                input_box.click()
            except:
                pass

            # 3. Typing Logic
            has_emoji = emoji.emoji_count(clean_text) > 0

            if has_emoji:
                if typing_time > 0:
                    print(f"   âŒ¨ï¸  Thinking (Emoji mode) for {typing_time:.1f}s...")
                    time.sleep(typing_time)

                pyperclip.copy(clean_text)
                input_box.send_keys(Keys.CONTROL, "v")

            else:
                if typing_time > 0.5:
                    print(f"   âŒ¨ï¸  Typing animation for {typing_time:.1f}s...")
                    words = clean_text.split(" ")

                    # Type first word
                    for char in words[0]:
                        input_box.send_keys(char)
                        time.sleep(0.05)

                    # Type rest with pauses
                    remaining_words = words[1:]
                    if remaining_words:
                        input_box.send_keys(" ")
                        total_pauses = len(remaining_words)
                        avg_pause = (typing_time * 0.8) / total_pauses if total_pauses > 0 else 0
                        if avg_pause > 1.5: avg_pause = 1.5

                        for word in remaining_words:
                            time.sleep(avg_pause)
                            for char in word:
                                input_box.send_keys(char)
                                time.sleep(random.uniform(0.04, 0.08))
                            input_box.send_keys(" ")
                else:
                    input_box.send_keys(clean_text)

            time.sleep(0.3)
            try:
                btn = self.wait.until(EC.element_to_be_clickable((By.XPATH, Config.SELECTORS["SEND_BTN"])))
                btn.click()
            except:
                input_box.send_keys(Keys.ENTER)

            print(f"   âœ… Sent: {clean_text}")
            return True

        except Exception as e:
            print(f"   âŒ Send Error: {e}")
            return False

    def close_chat(self):
        print("   🚪 Closing chat...")
        try:
            time.sleep(0.5)
            body = self.driver.find_element(By.TAG_NAME, 'body')
            body.send_keys(Keys.ESCAPE)
            time.sleep(0.2)
            body.send_keys(Keys.ESCAPE)
        except Exception as e:
            print(f"   âš ï¸ Close chat failed: {e}")
            try:
                ActionChains(self.driver).send_keys(Keys.ESCAPE).send_keys(Keys.ESCAPE).perform()
            except:
                pass

    def quit(self):
        try:
            self.driver.quit()
        except:
            pass

    def try_save_whatsapp_contact(self, name=None):
        """
        Attempts to click WhatsApp Web's native 'Add to contacts' button if present.
        If a dialog/input opens, fills the name and saves.
        """
        if not self.driver: return False
        try:
            add_btns = self.driver.find_elements(
                By.XPATH,
                '//button[contains(., "Add to contacts") or contains(., "Add contact") or contains(., "Save contact")] | '
                '//span[contains(., "Add to contacts") or contains(., "Add contact")]'
            )
            for btn in add_btns:
                if btn.is_displayed():
                    btn.click()
                    time.sleep(0.8)
                    if name:
                        try:
                            name_input = self.driver.find_element(
                                By.XPATH,
                                '//input[@type="text" or @aria-label="First name" or @aria-label="Name"]'
                            )
                            name_input.clear()
                            name_input.send_keys(name)
                            time.sleep(0.4)
                            save_btn = self.driver.find_element(
                                By.XPATH,
                                '//button[contains(., "Save") or contains(., "Done")]'
                            )
                            save_btn.click()
                            print(f"   📇 Saved contact '{name}' via native WhatsApp Web dialog.")
                            return True
                        except Exception:
                            pass
                    return True
        except Exception:
            pass
        return False

    def search_and_open_chat(self, target_name):
        try:
            from bot_utils import resolve_contact_name
            target_name = resolve_contact_name(target_name)
            print(f"   🔎 Searching for contact: '{target_name}'")

            # 1. Focus search box via WhatsApp shortcuts
            try:
                ActionChains(self.driver).send_keys(Keys.CONTROL, Keys.ALT, "/").perform()
                time.sleep(0.3)
            except:
                pass

            # Target search box
            search_box = self.wait.until(EC.element_to_be_clickable((By.XPATH, Config.SELECTORS["SEARCH_BOX"])))
            search_box.click()

            # Clear existing search text
            search_box.send_keys(Keys.CONTROL, "a")
            search_box.send_keys(Keys.BACKSPACE)
            time.sleep(0.3)

            # Type target name
            search_box.send_keys(target_name)
            time.sleep(2.0)  # Wait for WhatsApp to search contacts

            # 2. Check for "No chats, contacts or messages found"
            no_results = self.driver.find_elements(
                By.XPATH,
                "//*[contains(text(), 'No chats, contacts or messages found') or contains(text(), 'No results found')]"
            )
            if any(nr.is_displayed() for nr in no_results):
                print(f"   ❌ Contact not found: '{target_name}' (No search results).")
                ActionChains(self.driver).send_keys(Keys.ESCAPE).send_keys(Keys.ESCAPE).perform()
                return False

            # 3. Look for a search result whose title matches target_name (Avoid clicking message snippets!)
            results = self.driver.find_elements(By.XPATH, Config.SELECTORS["SEARCH_RESULT"])
            clicked_result = False
            target_clean = ''.join(c.lower() for c in target_name if c.isalnum())

            for r in results:
                if not r.is_displayed():
                    continue
                try:
                    title_spans = r.find_elements(By.XPATH, './/span[@title] | .//div[@title] | .//*[@dir="auto"]')
                    for ts in title_spans:
                        t_val = ts.get_attribute("title") or ts.text
                        t_clean = ''.join(c.lower() for c in t_val if c.isalnum())
                        if target_clean in t_clean or t_clean in target_clean:
                            r.click()
                            clicked_result = True
                            print(f"   👉 Clicked matching contact result: '{t_val}'")
                            break
                    if clicked_result:
                        break
                except:
                    pass

            if not clicked_result:
                # Do NOT blindly press enter if no contact title matched target_name
                print(f"   ❌ No contact title matching '{target_name}' found in search results. Aborting to avoid opening wrong group.")
                ActionChains(self.driver).send_keys(Keys.ESCAPE).send_keys(Keys.ESCAPE).perform()
                return False

            time.sleep(1.5)  # Wait for pane to load

            # 4. CRITICAL VERIFICATION: Ensure chat pane header actually switched!
            header_name = ""
            for _ in range(5):
                try:
                    header_el = self.driver.find_element(By.XPATH, Config.SELECTORS["HEADER_NAME"])
                    header_name = header_el.text.strip()
                    if header_name: break
                except:
                    time.sleep(0.3)

            header_clean = ''.join(c.lower() for c in header_name if c.isalnum())

            is_admin_header = any(admin.lower() in header_name.lower() for admin in Config.ADMINS)
            target_is_admin = any(admin.lower() in target_name.lower() for admin in Config.ADMINS)

            # Prevent false-positive sending back to Admin!
            if is_admin_header and not target_is_admin:
                print(f"   ❌ Search failed to switch chat! Active header is still '{header_name}' (Admin). Aborting.")
                ActionChains(self.driver).send_keys(Keys.ESCAPE).send_keys(Keys.ESCAPE).perform()
                return False

            if target_clean not in header_clean and header_clean not in target_clean:
                print(f"   ❌ Search opened wrong chat: Expected '{target_name}', got '{header_name}'. Aborting.")
                ActionChains(self.driver).send_keys(Keys.ESCAPE).send_keys(Keys.ESCAPE).perform()
                return False

            print(f"   ✅ Successfully opened and verified chat for: '{header_name}'")
            return True

        except Exception as e:
            print(f"   ⚠️ Failed to search/open chat for {target_name}: {e}")
            try:
                ActionChains(self.driver).send_keys(Keys.ESCAPE).send_keys(Keys.ESCAPE).perform()
            except:
                pass
            return False
