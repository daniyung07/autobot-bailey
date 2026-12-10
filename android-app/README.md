# Project Bailey Android App (`ProjectBailey-Udo.apk`)

Native Android companion app for Project Bailey with **unique user login**, **24/7 screen-lock background location tracking**, **personal saved GPS spots**, and the embedded **Live Bot Dashboard**.

## Features
- **Unique User Login / Account Creation**: Sign in or create an account; your current location, saved Lodge spot, custom pinned places, and API keys are stored privately under your account on the persistent Railway volume.
- **24/7 Screen-Lock Location Sync**: Runs a low-battery Android Foreground Service (`foregroundServiceType="location"`) that updates only when you move ≥120m (or every 15 minutes) and auto-restarts after phone reboot.
- **Simple Natural Replies**: Resolves GPS silently to a short local area name (`"im in my lodge"`, `"im in school"`, `"im in hilltop"`, `"im in orba"`, `"im in nsukka market"`). Never shares map pins or coordinates with WhatsApp contacts.
- **Built-In Bot Dashboard**: Auto-signed-in WebView tab for pairing WhatsApp, adding Gemini API keys, pausing/resuming Udo, and viewing the live activity feed.

## First-Time Setup on Your Phone
1. Install `ProjectBailey-Udo.apk` (allow *Install unknown apps* if prompted).
2. Open **Project Bailey** and create your account (first account becomes the Bot Owner) or sign in.
3. Under **Screen-Lock Reliability Checklist**, tap each amber item until all 4 are green:
   - **Location Permission** → Allow while using the app
   - **Background Location** → **Allow all the time**
   - **Service Notification** → Allow
   - **Battery Unrestricted** → Allow (prevents Android/Tecno/Infinix/Samsung from stopping sync when screen is off)
4. Stand at your lodge and tap **Save My Lodge** once, then flip **24/7 Screen-Lock Location** ON.

## Build Locally
```bash
cd android-app
ANDROID_HOME=/opt/android-sdk gradle assembleRelease --no-daemon
```
Output APK: `android-app/app/build/outputs/apk/release/app-release.apk`.
