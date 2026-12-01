"""
=============================================================================
  UDO BOT — LIVE WEB INSPECTOR & SELECTOR DEBUGGER
  Launches Chrome with your authenticated autobot 'chrome-data' profile
  with Chrome DevTools automatically opened side-by-side.
=============================================================================
"""
import sys
import os
import time
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.common.action_chains import ActionChains

sys.stdout.reconfigure(encoding='utf-8')

from config import Config
from bot_setup import init_driver
from bot import WhatsAppBot
import bot_utils

def main():
    print("=" * 65)
    print("  🔍 UDO BOT — WHATSAPP WEB INSPECTOR & SELECTOR DEBUGGER")
    print("  Profile: chrome-data (Authenticated WhatsApp Session)")
    print("=" * 65)
    print("🚀 Launching Chrome with your saved bot session and DevTools...")

    bot = WhatsAppBot()
    if not bot.wait_for_login():
        print("❌ Login timed out. Please scan QR or check internet.")
        return

    print("\n✅ WhatsApp Web loaded successfully!")
    print("🛠️ You can now inspect elements visually with F12 or use commands below:\n")
    print("  COMMANDS:")
    print("    xpath <query>  -> Test an XPath selector live on the open page")
    print("    bubbles        -> Scrape message bubbles in active chat via BATCH_SCRAPER_SCRIPT")
    print("    unread         -> Test mark_as_unread() on the active chat")
    print("    badges         -> List all unread badges found in sidebar")
    print("    js <script>    -> Execute arbitrary JavaScript and print result")
    print("    q              -> Quit inspector and close browser\n")

    while True:
        try:
            cmd = input("inspect> ").strip()
            if not cmd:
                continue
            if cmd.lower() in ['q', 'exit', 'quit']:
                print("Closing inspector...")
                bot.quit()
                break

            elif cmd.lower() == 'unread':
                print("Testing mark_as_unread()...")
                res = bot.mark_as_unread()
                print(f"Result: {res}")

            elif cmd.lower() == 'badges':
                badges = bot.get_unread()
                print(f"Found {len(badges)} unread badge(s) in sidebar.")
                for i, b in enumerate(badges):
                    try:
                        print(f"  [{i+1}] Tag: {b.tag_name}, Class: {b.get_attribute('class')}")
                    except:
                        pass

            elif cmd.lower() == 'bubbles':
                msgs = bot.driver.find_elements(By.XPATH, Config.SELECTORS["MSG_BUBBLES"])
                print(f"Found {len(msgs)} message bubble(s) in DOM.")
                if msgs:
                    scraped = bot.driver.execute_script(bot_utils.BATCH_SCRAPER_SCRIPT, msgs[-10:])
                    for item in scraped:
                        print(f"  [{item.get('time', '')}] {item.get('sender', 'Unknown')}: {item.get('reply', '')[:80]}")

            elif cmd.startswith('xpath '):
                query = cmd[6:].strip()
                try:
                    elements = bot.driver.find_elements(By.XPATH, query)
                    print(f"Found {len(elements)} matching element(s) for XPath: {query}")
                    for i, el in enumerate(elements[:10]):
                        txt = el.text.strip().replace('\n', ' ')[:60]
                        tag = el.tag_name
                        print(f"  [{i+1}] <{tag}>: '{txt}'")
                except Exception as xe:
                    print(f"❌ XPath Error: {xe}")

            elif cmd.startswith('js '):
                script = cmd[3:].strip()
                try:
                    res = bot.driver.execute_script(script)
                    print(f"JS Result: {res}")
                except Exception as je:
                    print(f"❌ JS Error: {je}")

            else:
                print(f"Unknown command: '{cmd}'. Available: xpath <query>, bubbles, unread, badges, js <script>, q")

        except KeyboardInterrupt:
            print("\nExiting...")
            bot.quit()
            break
        except Exception as e:
            print(f"⚠️ Error: {e}")

if __name__ == '__main__':
    main()
