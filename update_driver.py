import os
import re
import winreg
import zipfile
import requests
import io

def get_chrome_version():
    """Gets the installed Chrome version from the Windows Registry."""
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Google\Chrome\BLBeacon")
        version, _ = winreg.QueryValueEx(key, "version")
        return version
    except Exception as e:
        print(f"[-] Could not read Chrome version from registry: {e}")
        return None

def download_chromedriver():
    print("[*] Starting ChromeDriver Auto-Updater...")
    
    # 1. Get Local Chrome Version
    version = get_chrome_version()
    if not version:
        print("[-] Cannot proceed without Chrome version.")
        return
        
    print(f"[+] Detected local Google Chrome version: {version}")
    major_version = version.split('.')[0]
    
    # 2. Fetch Google's Official Chrome for Testing JSON
    print("[*] Fetching available ChromeDriver versions from Google...")
    url = "https://googlechromelabs.github.io/chrome-for-testing/known-good-versions-with-downloads.json"
    
    try:
        response = requests.get(url, timeout=10)
        response.raise_for_status()
        data = response.json()
    except Exception as e:
        print(f"[-] Failed to fetch versions list: {e}")
        return

    # 3. Find the closest matching version
    print(f"[*] Searching for driver matching Major Version: {major_version}")
    target_url = None
    
    # Search backwards (latest first) to find the exact or closest match for the major version
    for item in reversed(data['versions']):
        if item['version'].startswith(major_version):
            if 'chromedriver' in item['downloads']:
                for download in item['downloads']['chromedriver']:
                    if download['platform'] == 'win64':
                        target_url = download['url']
                        break
            if target_url:
                print(f"[+] Found compatible driver: version {item['version']}")
                break
                
    if not target_url:
        print(f"[-] Could not find a win64 chromedriver for Chrome version {major_version}.")
        return

    # 4. Download and Extract
    print(f"[*] Downloading from: {target_url}")
    try:
        zip_resp = requests.get(target_url, timeout=30)
        zip_resp.raise_for_status()
        
        print("[*] Extracting chromedriver.exe...")
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as z:
            # The zip contains a folder like 'chromedriver-win64/chromedriver.exe'
            for file_info in z.infolist():
                if file_info.filename.endswith('chromedriver.exe'):
                    # Extract directly to the current working directory
                    file_info.filename = 'chromedriver.exe'
                    z.extract(file_info, os.getcwd())
                    print(f"[+] Successfully updated: {os.path.abspath('chromedriver.exe')}")
                    return True
    except Exception as e:
        print(f"[-] Failed to download or extract: {e}")
        return False

if __name__ == '__main__':
    download_chromedriver()
    print("[*] Update process finished.")
