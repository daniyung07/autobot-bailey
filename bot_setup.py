import os
import time
import subprocess
import undetected_chromedriver as uc
import logging

# Suppress noisy logs from the driver
logging.getLogger('uc').setLevel(logging.ERROR)


def kill_zombies():
    """Kills old Chrome and ChromeDriver processes to prevent conflicts."""
    try:
        subprocess.call("taskkill /f /im chromedriver.exe >nul 2>&1", shell=True)
    except Exception:
        pass

    try:
        import psutil
        current_pid = os.getpid()
        for p in psutil.process_iter(['pid', 'name', 'cmdline']):
            try:
                if p.info['pid'] != current_pid and p.info['name'] and 'chrome' in p.info['name'].lower():
                    cmd = ' '.join(p.info['cmdline'] or [])
                    if 'chrome-data' in cmd:
                        p.kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        time.sleep(1)
    except Exception:
        pass


def get_chrome_major_version():
    """Dynamically detects the installed Google Chrome major version."""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon")
        version, _ = winreg.QueryValueEx(key, "version")
        return int(version.split('.')[0])
    except Exception:
        pass
    try:
        import subprocess
        for p in [r"C:\Program Files\Google\Chrome\Application\chrome.exe", r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]:
            if os.path.exists(p):
                cmd = f'(Get-Item "{p}").VersionInfo.ProductVersion'
                res = subprocess.check_output(["powershell", "-NoProfile", "-Command", cmd], text=True).strip()
                return int(res.split('.')[0])
    except Exception:
        pass
    return None


def init_driver():
    """Launches Chrome locally with your saved profile."""
    # Instantly kill any zombie browsers from the previous run
    kill_zombies()

    base_dir = os.getcwd()
    download_dir = os.path.join(base_dir, "downloads")
    if not os.path.exists(download_dir):
        os.makedirs(download_dir)

    profile_path = os.path.join(base_dir, 'chrome-data')

    options = uc.ChromeOptions()
    options.add_argument(f"--user-data-dir={profile_path}")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-gpu")
    options.add_argument("--log-level=3")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--remote-allow-origins=*")
    options.add_argument("--remote-debugging-port=9223")

    prefs = {
        "download.default_directory": download_dir,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
        "profile.default_content_setting_values.automatic_downloads": 1,
        "plugins.always_open_pdf_externally": True
    }
    options.add_experimental_option("prefs", prefs)

    chrome_version = get_chrome_major_version()
    print(f"   🚀 Launching Stealth Browser (Chrome v{chrome_version or 'auto'})...")
    try:
        if chrome_version:
            driver = uc.Chrome(options=options, version_main=chrome_version, use_subprocess=False)
        else:
            driver = uc.Chrome(options=options, use_subprocess=False)

        try:
            driver.execute_cdp_cmd("Page.setDownloadBehavior", {
                "behavior": "allow",
                "downloadPath": download_dir
            })
            print(f"   📂 Enforced Download Path: {download_dir}")
        except Exception as cdp_error:
            print(f"   ⚠️ CDP Path Set Failed: {cdp_error}")

        # --- MCP DEVTOOLS PORT AUTO-SYNC ---
        try:
            dbg_addr = driver.capabilities.get("goog:chromeOptions", {}).get("debuggerAddress")
            if dbg_addr and ":" in dbg_addr:
                active_port = dbg_addr.split(":")[-1]
                devtools_file = os.path.join(profile_path, "DevToolsActivePort")
                with open(devtools_file, "w", encoding="utf-8") as f:
                    f.write(f"{active_port}\n/devtools/browser\n")
                print(f"   🔌 [MCP Sync] Synced DevToolsActivePort to {active_port}")
        except Exception as sync_err:
            pass

        driver.maximize_window()
        time.sleep(1)

        driver.get("https://web.whatsapp.com")

        print("   ✅ Browser Warmed Up.")

        return driver
    except Exception as e:
        print(f"❌ Driver Launch Error: {e}")
        return None
