import os
import time
import random
import shutil
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.action_chains import ActionChains
from selenium.webdriver.common.keys import Keys
from config import Config


def _safe_parent(el):
    """Return the immediate parent element, or None on any error."""
    try:
        return el.find_element(By.XPATH, "..")
    except:
        return None

class MediaHandler:
    def __init__(self, driver):
        self.driver = driver
        self.wait = WebDriverWait(self.driver, 5)  # Fast timeout for responsiveness
        self.save_dir = Config.DOWNLOADS_DIR

        # Define organized subdirectories
        self.images_dir = Config.IMAGES_DIR
        self.audio_dir = Config.AUDIO_DIR
        self.docs_dir = Config.DOCUMENTS_DIR

        # Create all directories if they don't exist
        for d in [self.save_dir, self.images_dir, self.audio_dir, self.docs_dir]:
            if not os.path.exists(d):
                os.makedirs(d)

    def _sanitize_filename(self, prefix="media"):
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        return os.path.join(self.save_dir, f"{prefix}_{timestamp}")

    def _check_download_success(self, initial_count, category="misc"):
        """
        Watches the default downloads folder for a new file.
        If found, moves it to the appropriate category subfolder.
        """
        print(f"   📂 Watching folder: {self.save_dir} (Files: {initial_count})")
        # Optimization: Fast check (0.1s interval). Wait up to 20 seconds.
        for _ in range(200):
            try:
                all_files = [os.path.join(self.save_dir, f) for f in os.listdir(self.save_dir)]
                if len(all_files) > initial_count:
                    # Find the newest file
                    newest_file = max(all_files, key=os.path.getmtime)

                    # Ignore incomplete downloads
                    if newest_file.endswith('.crdownload') or newest_file.endswith('.tmp'):
                        time.sleep(0.1)
                        continue

                    # --- MOVE LOGIC ---
                    filename = os.path.basename(newest_file)
                    target_dir = self.save_dir  # Default fallback

                    if category == "images":
                        # ZIPs from album "Download all" also go to images dir
                        target_dir = self.images_dir
                    elif category == "audio":
                        target_dir = self.audio_dir
                    elif category == "documents":
                        target_dir = self.docs_dir

                    final_path = os.path.join(target_dir, filename)

                    # Handle Duplicate Filenames (Rename if exists)
                    if os.path.exists(final_path):
                        name, ext = os.path.splitext(filename)
                        timestamp = int(time.time())
                        final_path = os.path.join(target_dir, f"{name}_{timestamp}{ext}")

                    try:
                        # Move file from default download folder to organized folder
                        shutil.move(newest_file, final_path)
                        print(f"   📦 Moved to: {final_path}")
                        return final_path
                    except Exception as e:
                        print(f"   ⚠️ Move failed ({e}). Using default path.")
                        return newest_file

            except:
                pass
            time.sleep(0.1)
        return None

    def _js_hover(self, element):
        """Forces hover event via JS (Critical for off-screen rendering)."""
        self.driver.execute_script("""
            var ev = new MouseEvent('mouseover', {
                'view': window,
                'bubbles': true,
                'cancelable': true
            });
            arguments[0].dispatchEvent(ev);
        """, element)

    def _js_click(self, element):
        """Direct JS click."""
        self.driver.execute_script("arguments[0].click();", element)

    # --- CHECK IMAGE TYPE ---
    def check_image_type(self, img_element):
        """
        Returns: 'emoji' | 'sticker' | 'photo'

        Priority order (most reliable → least reliable):
          1. data-plain-text attribute  → emoji (WhatsApp puts emoji char here)
          2. alt text content           → emoji (≤2 chars) or sticker keyword
          3. src URL patterns           → emoji/sticker/photo
          4. data-testid (self+parent)  → sticker / photo / thumb
          5. CSS class name             → emoji class
          6. Pixel width fallback       → emoji ≤22px | sticker ≤160px | photo
        """
        try:
            # ── 0. PROFILE PICTURE / AVATAR CHECK (e.g. 40x40 CDN images) ─
            try:
                sz = img_element.size
                w, h = sz.get('width', 0), sz.get('height', 0)
                src = img_element.get_attribute("src") or ""
                cls = (img_element.get_attribute("class") or "").lower()
                alt = (img_element.get_attribute("alt") or "").strip()
                
                if w <= 48 and h <= 48 and "emoji" not in cls and not alt:
                    if "cdn.whatsapp.net" in src or "profile" in src or "avatar" in cls:
                        return 'avatar'
            except:
                pass

            # ── 1. DEFINITIVE EMOJI: data-plain-text ─────────────────────
            if img_element.get_attribute("data-plain-text"):
                return 'emoji'

            # ── 2. ALT TEXT ───────────────────────────────────────────────
            alt = (img_element.get_attribute("alt") or "").strip()
            if alt:
                # Single emoji glyph (1–2 codepoints including skin-tone modifiers)
                if len(alt) <= 2:
                    return 'emoji'
                alt_lower = alt.lower()
                if "sticker" in alt_lower:
                    return 'sticker'

            # ── 3. SRC URL PATTERNS ───────────────────────────────────────
            src = img_element.get_attribute("src") or ""
            if src:
                if "/emoji/" in src or "emoji" in src.lower():
                    return 'emoji'
                if "sticker" in src.lower():
                    return 'sticker'
                if "blob:" in src:
                    # Blob URL = downloaded/cached media.
                    # Use aspect ratio + size to split sticker vs photo.
                    try:
                        sz = img_element.size
                        w, h = sz.get('width', 0), sz.get('height', 0)
                        if w > 0 and h > 0:
                            aspect = max(w, h) / min(w, h)
                            # Stickers are square (aspect ≈ 1) and small (≤ 200 px)
                            if aspect <= 1.2 and w <= 200:
                                return 'sticker'
                    except:
                        pass
                    return 'photo'

            # ── 4. data-testid (element itself, then parent) ──────────────
            for el in [img_element,
                       _safe_parent(img_element),
                       _safe_parent(_safe_parent(img_element))]:
                if el is None:
                    continue
                tid = (el.get_attribute("data-testid") or "").lower()
                if not tid:
                    continue
                if "sticker" in tid:
                    return 'sticker'
                if "image" in tid or "thumb" in tid or "media" in tid:
                    return 'photo'

            # ── 5. CSS CLASS ──────────────────────────────────────────────
            cls = (img_element.get_attribute("class") or "").lower()
            if "emoji" in cls:
                return 'emoji'

            # ── 6. PIXEL WIDTH FALLBACK ───────────────────────────────────
            try:
                w = img_element.size.get('width', 0)
                if w <= 24:    return 'emoji'
                if w <= 160:   return 'sticker'
            except:
                pass

            return 'photo'

        except:
            return 'photo'

    # --- REACT TO MESSAGE ---
    def react_to_message(self, message_element, emoji_char=None):
        print(f"   👍 Attempting Reaction...")
        try:
            # --- FIX: SCROLL TO ELEMENT FIRST ---
            # If the bubble moved up/off-screen, we must bring it back to center
            # before hovering, otherwise hover hits nothing/header.
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", message_element)
                time.sleep(0.3)
            except:
                pass

            actions = ActionChains(self.driver)

            # 1. WAKE UP HOVER (JS) - Essential for off-screen/minimized
            self._js_hover(message_element)

            # 2. SELENIUM HOVER (Standard) - Triggers the UI
            actions.move_to_element(message_element).perform()
            time.sleep(0.5)

            try:
                # 3. Find React Button
                react_btn = self.wait.until(EC.element_to_be_clickable((
                    By.XPATH, Config.SELECTORS["REACTION_BTN_GLOBAL"]
                )))

                # 4. Click React Button (Action Click)
                actions.move_to_element(react_btn).click().perform()
                print("   🖱️ Clicked React button.")

            except Exception as e:
                print(f"   ❌ Could not find/click React button: {e}")
                return False

            # 5. Wait for tray
            time.sleep(0.8)

            try:
                # 6. Grab buttons
                all_buttons = self.driver.find_elements(By.XPATH, Config.SELECTORS["REACTION_TRAY_COLLECTION"])

                # Filter visible only
                visible_buttons = [b for b in all_buttons if b.is_displayed()]

                if visible_buttons:
                    # Get the last 6 elements found (Standard Tray)
                    count = len(visible_buttons)
                    start_index = max(0, count - 6)
                    tray_candidates = visible_buttons[start_index:]

                    target_btn = random.choice(tray_candidates)

                    # 7. Click Emoji (Action Click)
                    actions.move_to_element(target_btn).click().perform()

                    print(f"   ✅ Reacted with a random emoji!")
                    return True
                else:
                    print("   ❌ No visible reaction tray buttons found.")
                    return False

            except Exception as e:
                print(f"   ❌ Error selecting emoji: {e}")
                return False

        except Exception as e:
            print(f"   ⚠️ Reaction failed: {e}")
            return False

    # --- SEND ATTACHMENT (Documents, PDFs, Voice Notes, Audio) ---
    def send_attachment(self, filepath):
        abs_path = os.path.abspath(filepath)
        filename = os.path.basename(abs_path)
        print(f"   📤 Attempting to send file: {filename}")

        if not os.path.exists(abs_path):
            print(f"   ❌ File not found at path: {abs_path}")
            return False

        try:
            # 1. Locate file inputs, opening Attach menu if not already in DOM
            inputs = self.driver.find_elements(By.XPATH, Config.SELECTORS["ATTACH_INPUT"])
            if not inputs:
                print("   ℹ️ File inputs not in DOM. Opening Attach menu...")
                try:
                    attach_btns = self.driver.find_elements(By.XPATH, Config.SELECTORS["ATTACH_MENU_BTN"])
                    clicked_menu = False
                    for ab in attach_btns:
                        if ab.is_displayed():
                            ab.click()
                            clicked_menu = True
                            break
                    if clicked_menu:
                        time.sleep(1.2)
                        inputs = self.driver.find_elements(By.XPATH, Config.SELECTORS["ATTACH_INPUT"])
                except Exception as menu_e:
                    print(f"   ⚠️ Attach menu click notice: {menu_e}")

            if not inputs:
                print("   ❌ File input element not found in DOM.")
                return False

            # 2. Select the appropriate file input (Document input vs Media input)
            ext = os.path.splitext(abs_path)[1].lower()
            is_media = ext in [".png", ".jpg", ".jpeg", ".mp4", ".gif", ".opus", ".ogg"]

            chosen_input = None
            if is_media:
                for inp in inputs:
                    accept = (inp.get_attribute("accept") or "").lower()
                    if "image" in accept or "video" in accept or "audio" in accept:
                        chosen_input = inp
                        break

            if not chosen_input:
                for inp in inputs:
                    accept = (inp.get_attribute("accept") or "").lower()
                    if accept in ["*", "*/*"] or ("image" not in accept and "video" not in accept):
                        chosen_input = inp
                        break

            if not chosen_input and inputs:
                chosen_input = inputs[-1]

            if not chosen_input:
                print("   ❌ No matching file input found.")
                return False

            # 3. Send file path to input element
            chosen_input.send_keys(abs_path)
            print("   ✅ File path injected into upload input.")

            # 4. Wait for Document/Media Preview Screen & Send Button
            send_xpaths = [
                '//div[@role="button" and starts-with(@aria-label, "Send")]',
                '//*[local-name()="title" and text()="ic-send-filled"]/ancestor::div[@role="button"]',
                "//span[@data-icon='send']/ancestor::div[@role='button']",
                "//div[@role='button'][@aria-label='Send']",
                "//span[@data-icon='send']/..",
                "//div[@aria-label='Send']",
                "//span[@data-icon='send']",
                "//*[@data-testid='send']"
            ]

            send_clicked = False
            for attempt in range(10):
                time.sleep(1)
                for xp in send_xpaths:
                    try:
                        elements = self.driver.find_elements(By.XPATH, xp)
                        for el in elements:
                            if el.is_displayed():
                                self.driver.execute_script("arguments[0].click();", el)
                                send_clicked = True
                                print("   ✅ Clicked send button in preview modal.")
                                break
                        if send_clicked:
                            break
                    except:
                        pass
                if send_clicked:
                    break

            # Fallback: Focus caption textbox in preview and press Enter
            if not send_clicked:
                print("   ⚠️ Send button not clicked directly, trying caption box Enter...")
                try:
                    caption_boxes = self.driver.find_elements(By.XPATH, "//div[@role='textbox'][@contenteditable='true']")
                    for cb in caption_boxes:
                        if cb.is_displayed():
                            cb.send_keys(Keys.ENTER)
                            send_clicked = True
                            print("   ✅ Pressed ENTER in caption textbox.")
                            break
                except Exception as cap_e:
                    print(f"   ⚠️ Caption box fallback failed: {cap_e}")

            if not send_clicked:
                print("   ⚠️ Trying ActionChains Enter as last resort...")
                ActionChains(self.driver).send_keys(Keys.ENTER).perform()

            # 5. Verify Preview Modal Closes (Confirms actual submission)
            print("   ⏳ Verifying upload submission...")
            modal_closed = False
            for _ in range(15):
                time.sleep(1)
                preview_elements = self.driver.find_elements(
                    By.XPATH,
                    "//div[contains(text(), 'No preview available')] | //span[@data-icon='send']/ancestor::div[@role='button']"
                )
                visible_previews = [p for p in preview_elements if p.is_displayed()]
                if not visible_previews:
                    modal_closed = True
                    break

            if modal_closed:
                print("   🎉 Attachment successfully sent!")
                return True
            else:
                print("   ⚠️ Upload modal remained open. Aborting via ESC...")
                ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
                time.sleep(0.5)
                return False

        except Exception as e:
            print(f"   ❌ Failed to send attachment: {e}")
            try:
                ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
            except:
                pass
            return False

    # --- DOWNLOADS ---
    def _extract_blob_to_file(self, blob_url, category="images"):
        """Extracts a blob URL from browser memory and saves it to the proper folder."""
        try:
            b64_data = self.driver.execute_async_script("""
                var uri = arguments[0];
                var callback = arguments[1];
                fetch(uri)
                    .then(res => res.blob())
                    .then(blob => {
                        var reader = new FileReader();
                        reader.onload = function() { callback(reader.result); };
                        reader.onerror = function() { callback("ERROR"); };
                        reader.readAsDataURL(blob);
                    })
                    .catch(err => callback("ERROR"));
            """, blob_url)

            if not b64_data or b64_data == "ERROR" or not b64_data.startswith("data:"):
                return None

            import base64
            import mimetypes

            header, encoded = b64_data.split(",", 1)
            mime_type = header.split(":")[1].split(";")[0]
            ext = mimetypes.guess_extension(mime_type) or ".jpg"

            target_dir = self.images_dir if category == "images" else self.save_dir
            file_name = f"WhatsApp_Image_{int(time.time()*1000)}{ext}"
            dl_path = os.path.join(target_dir, file_name)

            with open(dl_path, "wb") as f:
                f.write(base64.b64decode(encoded))

            return dl_path
        except Exception as e:
            print(f"   ❌ Blob conversion failed: {e}")
            return None

    def download_image(self, img_element):
        """
        Downloads the TRUE high-resolution image from WhatsApp Web.
        1. Attempts to open the high-res Viewer lightbox by clicking the photo container.
        2. In the Viewer, clicks the Download button or extracts the high-res viewer blob.
        3. Falls back gracefully to in-bubble extraction with full-resolution wait (rejecting 3KB thumbnails).
        """
        files_before = len(os.listdir(self.save_dir))

        # --- STRATEGY 1: FULL-RESOLUTION VIEWER LIGHTBOX ---
        viewer_opened = False
        try:
            print("   📸 Opening full-resolution Image Viewer...")
            # Stale element guard: verify element or re-locate latest incoming image
            try:
                img_element.is_displayed()
            except Exception:
                try:
                    re_imgs = self.driver.find_elements(By.XPATH, '//div[@id="main"]//div[@data-testid="msg-container"][not(.//span[@data-testid="tail-out"])]//img')
                    if re_imgs:
                        img_element = re_imgs[-1]
                except Exception:
                    pass

            # Click the clickable parent button/container (div[data-testid='image-thumb'] or div[role='button'])
            self.driver.execute_script("""
                var el = arguments[0];
                var target = el.closest('div[data-testid="image-thumb"], div[role="button"]') || el;
                target.scrollIntoView({block: 'center'});
                var evt = new MouseEvent('click', {bubbles: true, cancelable: true, view: window});
                target.dispatchEvent(evt);
            """, img_element)

            # Wait up to 3.5s for the Viewer to open
            close_xpath = "//button[@aria-label='Close' or @title='Close'] | //div[@role='dialog'] | //div[contains(@class, 'overlay')]"
            for _ in range(35):
                matching = self.driver.find_elements(By.XPATH, close_xpath)
                if any(m.is_displayed() for m in matching):
                    viewer_opened = True
                    break
                time.sleep(0.1)
        except Exception as e:
            print(f"   ⚠️ Viewer trigger attempt: {e}")

        if viewer_opened:
            print("   ✅ High-res Viewer opened. Grabbing full-resolution photo...")
            time.sleep(0.8)

            # Option A: Look for Download button inside Viewer
            try:
                dl_xpath = (
                    "//span[@data-icon='download']"
                    " | //span[@data-icon='ic-download']"
                    " | //button[@aria-label='Download']"
                    " | //div[@title='Download']"
                )
                dl_btns = self.driver.find_elements(By.XPATH, dl_xpath)
                for b in dl_btns:
                    if b.is_displayed():
                        self._js_click(b)
                        print("   ⬇️ Clicked high-res Download button in Viewer.")
                        downloaded = self._check_download_success(files_before, category="images")
                        self._close_viewer()
                        if downloaded and os.path.getsize(downloaded) > 15000:
                            print(f"   ✅ High-res image saved: {os.path.basename(downloaded)} ({round(os.path.getsize(downloaded)/1024, 1)} KB)")
                            return downloaded
            except Exception as e:
                print(f"   ⚠️ Viewer download button error: {e}")

            # Option B: Extract full-resolution Blob from Viewer image
            try:
                print("   🧪 Extracting high-res blob from Viewer element...")
                viewer_imgs = self.driver.find_elements(
                    By.XPATH,
                    "//div[@role='dialog']//img | //div[contains(@class, 'overlay')]//img | //div[contains(@data-testid, 'media-viewer')]//img"
                )
                for v_img in viewer_imgs:
                    v_src = v_img.get_attribute("src") or ""
                    if v_src.startswith("blob:"):
                        dl_path = self._extract_blob_to_file(v_src, category="images")
                        if dl_path:
                            file_size = os.path.getsize(dl_path)
                            if file_size > 15000:
                                self._close_viewer()
                                print(f"   ✅ High-res blob saved: {os.path.basename(dl_path)} ({round(file_size/1024, 1)} KB)")
                                return dl_path
            except Exception as e:
                print(f"   ⚠️ Viewer blob extraction error: {e}")

            self._close_viewer()
            time.sleep(0.5)

        # --- STRATEGY 2: IN-BUBBLE HIGH-RES BLOB EXTRACTION ---
        print("   ⏳ In-bubble extraction: Waiting for full-resolution blob to hydrate...")
        for attempt in range(40):  # Wait up to 4s for full-res blob
            try:
                # Safely re-query image element if it became stale
                target_img = img_element
                try:
                    _ = target_img.is_displayed()
                except Exception:
                    fresh_imgs = self.driver.find_elements(By.XPATH, "//div[starts-with(@data-testid,'conv-msg-')]//img")
                    if fresh_imgs:
                        target_img = fresh_imgs[-1]
                    else:
                        break

                src = target_img.get_attribute("src") or ""
                natural_w = self.driver.execute_script("return arguments[0].naturalWidth;", target_img) or 0

                if src.startswith("blob:"):
                    # Extract blob and test file size
                    dl_path = self._extract_blob_to_file(src, category="images")
                    if dl_path:
                        file_size = os.path.getsize(dl_path)
                        # If size > 15KB or width >= 500, we got the real photo!
                        if file_size > 15000 or natural_w >= 600:
                            print(f"   ✅ Full-resolution image saved: {os.path.basename(dl_path)} ({round(file_size/1024, 1)} KB)")
                            return dl_path
                        else:
                            # It's still the 3KB low-res preview, wait for WhatsApp to finish downloading
                            os.remove(dl_path)
            except Exception:
                pass
            time.sleep(0.2)

        # Final best-effort fallback if only the preview is available
        try:
            fresh_imgs = self.driver.find_elements(By.XPATH, "//div[starts-with(@data-testid,'conv-msg-')]//img")
            if fresh_imgs:
                src = fresh_imgs[-1].get_attribute("src") or ""
                if src.startswith("blob:"):
                    dl_path = self._extract_blob_to_file(src, category="images")
                    if dl_path:
                        print(f"   ⚠️ Best-effort saved: {os.path.basename(dl_path)} ({round(os.path.getsize(dl_path)/1024, 1)} KB)")
                        return dl_path
        except Exception:
            pass

        return None

    def download_document(self, doc_element, filename_hint="Document"):
        try:
            files_before = len(os.listdir(self.save_dir))
            print(f"   📄 Downloading: {filename_hint}...")

            clicked = False
            try:
                dl_btn = doc_element.find_element(By.XPATH,
                                                  ".//span[@data-icon='down'] | .//span[@data-icon='ic-download'] | .//span[@data-icon='audio-download'] | .//div[@title='Download']")
                self._js_click(dl_btn)
                print("   ⬇️ Clicked download icon (JS).")
                clicked = True
            except:
                pass

            if not clicked:
                print("   ⚠️ Download icon not found. Clicking document body (JS).")
                try:
                    self._js_click(doc_element)
                    clicked = True
                except Exception as e:
                    print(f"   ❌ Click failed: {e}")
                    return None

            if clicked:
                time.sleep(1.0)
                # Pass category to checker
                downloaded_file = self._check_download_success(files_before, category="documents")

                if downloaded_file:
                    print(f"   ✅ Document saved: {os.path.basename(downloaded_file)}")
                    return downloaded_file
                else:
                    print("   ⚠️ Document download timed out.")
                    return None
            return None
        except Exception as e:
            print(f"   ❌ Document Download Error: {e}")
            return None

    def download_audio(self, message_element):
        try:
            files_before = len(os.listdir(self.save_dir))
            print("   🎤 Audio detected. Menu download...")

            try:
                target_area = message_element.find_element(By.XPATH,
                                                           ".//div[contains(@class, '_ak4o')] | .//div[contains(@class, '_ak4q')]")
            except:
                target_area = message_element

            self._js_hover(target_area)
            time.sleep(0.3)

            menu_opened = False
            try:
                # Right-click the message bubble to open the context menu instead of hunting for the chevron
                ActionChains(self.driver).context_click(target_area).perform()
                print("   🔽 Message Right-Clicked (Menu Opened).")
                menu_opened = True
            except Exception as e:
                print(f"   ⚠️ Right-click failed: {e}")
                return None

            if not menu_opened: return None

            time.sleep(0.3)

            try:
                download_xpath = (
                    "//div[contains(text(), 'Download')]"
                    " | //span[contains(text(), 'Download')]"
                    " | //*[@aria-label='Download']"
                    " | //*[@data-icon='ic-download']"
                )
                download_option = self.wait.until(EC.element_to_be_clickable((By.XPATH, download_xpath)))
                self._js_click(download_option)
                print("   ✅ Clicked Download option (JS).")
            except Exception as e:
                print(f"   ❌ Could not find 'Download' option: {e}")
                self._close_viewer()  # Fallback
                return None

            # Pass category to checker
            downloaded_file = self._check_download_success(files_before, category="audio")

            if downloaded_file:
                print(f"   ✅ Audio saved: {os.path.basename(downloaded_file)}")
                return downloaded_file
            else:
                print("   ⚠️ Audio download timed out.")
                return None

        except Exception as e:
            print(f"   ❌ Audio Download Error: {e}")
            return None

    def _handle_viewer_download(self, files_before, category="misc"):
        try:
            try:
                print("   ⏳ Waiting for Viewer...")
                dl_btn = self.wait.until(
                    EC.presence_of_element_located((By.XPATH, Config.SELECTORS["VIEWER_DOWNLOAD_BTN"])))
            except:
                is_viewer_visible = False
                try:
                    self.driver.find_element(By.XPATH, Config.SELECTORS["VIEWER_CLOSE_BTN"])
                    is_viewer_visible = True
                except:
                    pass

                if is_viewer_visible:
                    print("   ⚠️ Viewer IS open, but no download button found.")
                    self._close_viewer()
                    return None
                else:
                    print("   🚫 Viewer did NOT open. Trying in-chat download button...")
                    # Try clicking a download/media-state icon directly in the chat bubble
                    try:
                        in_chat_dl = self.driver.find_element(
                            By.XPATH,
                            "//*[@data-testid='media-state-download']"
                            " | //span[@data-icon='ic-download']"
                            " | //span[@data-icon='media-download']"
                        )
                        self._js_click(in_chat_dl)
                        time.sleep(1.5)
                        downloaded = self._check_download_success(files_before, category=category)
                        if downloaded:
                            print(f"   ✅ In-chat download succeeded: {downloaded}")
                            return downloaded
                    except:
                        pass
                    # Returning None (not NOT_MEDIA) so bot_scanner takes a screenshot fallback
                    return None

            print("   ⬇️ Viewer button found. Clicking (JS)...")
            self._js_click(dl_btn)

            time.sleep(0.5)

            # Pass category to checker
            downloaded_file = self._check_download_success(files_before, category=category)

            self._close_viewer()

            if downloaded_file:
                print(f"   ✅ File saved: {os.path.basename(downloaded_file)}")
                return downloaded_file
            else:
                print("   ⚠️ Download clicked, but file detection timed out.")
                return None
        except Exception as e:
            print(f"   ❌ Viewer Download Error: {e}")
            try:
                self._close_viewer()
            except:
                pass
            return None

    def _close_viewer(self):
        try:
            time.sleep(0.1)
            close_btns = self.driver.find_elements(By.XPATH, Config.SELECTORS["VIEWER_CLOSE_BTN"])
            if close_btns:
                for btn in close_btns:
                    try:
                        if btn.is_displayed():
                            self._js_click(btn)
                            print("   ✅ Closed viewer (JS).")
                            time.sleep(0.1)
                            return
                    except:
                        pass

            try:
                actions = self.driver.switch_to.active_element
                actions.send_keys(Keys.ESCAPE)
            except:
                pass
        except Exception as e:
            print(f"   ❌ Failed to close viewer: {e}")

    # --- ORIGINAL (COMMENTED OUT) ---
    # def process_media(self, message_element):
    #     pass

    # --- UPDATED: Universal Dropdown Download & Wait Implementation ---
    def download_via_dropdown(self, message_element, category="misc"):
        """
        Universal dropdown download for images, videos, audio, and documents:
        1. Scrolls message into center view.
        2. Opens the message context/dropdown menu via chevron click or right-click.
        3. Locates and clicks the 'Download' menu item.
        4. Waits for the file to finish downloading (clearing .crdownload/.tmp).
        5. Organizes and returns the final filepath for AI analysis.
        """
        try:
            files_before = len(os.listdir(self.save_dir))
            print(f"   ⬇️ Initiating Dropdown Download ({category})...")

            # 1. Bring bubble into center
            try:
                self.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", message_element)
                time.sleep(0.3)
            except Exception:
                pass

            target_area = message_element
            try:
                inner = message_element.find_element(By.XPATH, './/div[@data-testid="msg-container"]')
                if inner: target_area = inner
            except Exception:
                pass

            # 1b. Direct in-bubble download button (e.g. for fresh un-downloaded media)
            download_clicked = False
            try:
                in_bubble_dl = message_element.find_elements(
                    By.XPATH,
                    ".//button[contains(@aria-label, 'Download') or @title='Download'] | .//span[@data-icon='download'] | .//div[@role='button'][contains(@aria-label, 'Download')]"
                )
                if in_bubble_dl and in_bubble_dl[0].is_displayed():
                    self._js_click(in_bubble_dl[0])
                    download_clicked = True
                    print("   ✅ Clicked direct in-bubble Download button.")
            except Exception:
                pass

            # 2. Try Opening Options Menu (Chevron or Right Click)
            menu_opened = False
            if not download_clicked:
                try:
                    self._js_hover(target_area)
                    ActionChains(self.driver).move_to_element(target_area).perform()
                    time.sleep(0.3)

                    options_btns = message_element.find_elements(
                        By.XPATH,
                        ".//button[@aria-label='Open message options'] | .//div[@role='button'][@aria-label='Open message options'] | .//span[@data-icon='down-context']"
                    )
                    if options_btns and options_btns[0].is_displayed():
                        self._js_click(options_btns[0])
                        menu_opened = True
                        time.sleep(0.4)
                except Exception:
                    pass

                if not menu_opened:
                    try:
                        ActionChains(self.driver).context_click(target_area).perform()
                        time.sleep(0.5)
                        menu_opened = True
                    except Exception as rc_e:
                        print(f"   ⚠️ Right-click context open note: {rc_e}")

            # 3. Locate and Click 'Download' Menu Item
            if not download_clicked:
                dl_selectors = [
                    "//div[@role='menu']//*[@role='menuitem' and (contains(., 'Download') or contains(., 'download'))]",
                    "//div[@role='menu']//*[@role='menuitem']//*[contains(text(), 'Download') or contains(text(), 'download') or contains(text(), 'Save')]",
                    "//div[@role='menu']//*[@role='menuitem'][.//span[@data-icon='download']]",
                    "//div[@role='menu']//*[@role='menuitem' and (contains(., 'Save') or contains(., 'save'))]",
                    "//ul[@role='menu']//*[contains(text(), 'Download') or contains(., 'Download')]",
                    "//div[contains(@class, 'menu')]//*[contains(text(), 'Download')]",
                    "//*[@aria-label='Download']",
                    "//span[text()='Download']/ancestor::li"
                ]

                for sel in dl_selectors:
                    try:
                        items = self.driver.find_elements(By.XPATH, sel)
                        for item in items:
                            if item.is_displayed():
                                self._js_click(item)
                                download_clicked = True
                                print("   ✅ Clicked 'Download' from dropdown menu.")
                                break
                        if download_clicked:
                            break
                    except Exception:
                        pass

            if not download_clicked:
                print("   ⚠️ 'Download' option not found in menu. Dismissing menu...")
                try:
                    ActionChains(self.driver).send_keys(Keys.ESCAPE).perform()
                except Exception:
                    pass
                return None

            # 4. Wait for download to finish
            print(f"   ⏳ Waiting for file download to finish in {self.save_dir}...")
            downloaded_path = self._check_download_success(files_before, category=category)
            if downloaded_path:
                file_size_kb = round(os.path.getsize(downloaded_path) / 1024, 1)
                print(f"   🎉 Download Complete: {os.path.basename(downloaded_path)} ({file_size_kb} KB)")
                return downloaded_path
            else:
                print("   ⚠️ Download timed out.")
                return None

        except Exception as e:
            print(f"   ❌ Dropdown download failed: {e}")
            return None