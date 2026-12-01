import time
from selenium.webdriver.common.by import By


def get_contact_status(driver):
    """
    Checks the chat header for 'Online' or 'typing...' status.
    Returns: "Online", "Typing...", or None.
    """
    try:
        # 1. Scope search to the Header only
        header = driver.find_element(By.TAG_NAME, "header")

        # 2. Grab all text in header
        header_text = header.text.lower()

        # OPTIONAL DEBUG: Uncomment to see what the bot sees
        # print(f"   🕵️ Header sees: {header_text.replace('\n', '|')}")

        # 3. Check for keywords (Relaxed matching)
        if "typing" in header_text:
            return "Typing..."

        elif "online" in header_text:
            return "Online"

        # Fallback: Check specific span title attributes
        try:
            # WhatsApp sometimes puts the status in the 'title' attribute of a span
            status_element = header.find_element(By.XPATH, './/span[@title]')
            title = status_element.get_attribute("title").lower()
            if "typing" in title:
                return "Typing..."
            if "online" in title:
                return "Online"
        except:
            pass

    except Exception:
        pass

    return None


def wait_while_typing(driver, timeout=12, check_window=3.0):
    """
    Scans the chat header every 0.8s for up to `check_window` seconds to see if the user is typing.
    If typing is detected, pauses and waits up to `timeout` seconds until the user stops typing,
    allowing the bot to absorb continuous messages and readjust its reply.
    Returns True if typing was observed (meaning fresh messages should be collected).
    """
    start_check = time.time()
    typing_detected = False

    while (time.time() - start_check) < check_window:
        status = get_contact_status(driver)
        if status == "Typing...":
            typing_detected = True
            break
        time.sleep(0.8)

    if not typing_detected:
        return False

    print("   👀 User is currently typing... Waiting for them to finish before replying...")
    typing_start = time.time()

    while (time.time() - typing_start) < timeout:
        status = get_contact_status(driver)
        if status != "Typing...":
            print("   ✅ User finished typing. Collecting new messages to readjust reply...")
            time.sleep(1.8)  # Allow DOM bubble to render
            return True
        time.sleep(1.0)

    print("   ⌛ Typing timeout reached. Proceeding with reply.")
    return True