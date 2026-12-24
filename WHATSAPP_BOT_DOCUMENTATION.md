# 🤖 Udo WhatsApp Bot — Complete Technical Architecture & Functionality Specification

> **Workspace:** `d:\PycharmProjects\autobot - Copy`  
> **Target Platform:** WhatsApp Web (Chrome via `undetected-chromedriver`)  
> **Core Engine:** Google Gemini API (`google-genai` SDK with 11-Model Dynamic Failover)  
> **Database:** SQLite 3 (WAL Mode + `PRAGMA synchronous = NORMAL`)  
> **Runtime Environment:** Windows 11 (Python 3.14 / 3.11+)

---

## 📑 Table of Contents
1. [System Architectural Overview](#1-system-architectural-overview)
2. [High-Level Dataflow & Message Lifecycle](#2-high-level-dataflow--message-lifecycle)
3. [Module-by-Module Technical Specification](#3-module-by-module-technical-specification)
   - [3.1 `main.py` — Orchestrator & Polling Engine](#31-mainpy--orchestrator--polling-engine)
   - [3.2 `config.py` — Global Configuration & Selectors](#32-configpy--global-configuration--selectors)
   - [3.3 `bot.py` — WhatsApp Web Automation Controller](#33-botpy--whatsapp-web-automation-controller)
   - [3.4 `bot_scanner.py` — DOM Bubble Scraping Mixin](#34-bot_scannerpy--dom-bubble-scraping-mixin)
   - [3.5 `bot_setup.py` — Stealth Browser Initialization](#35-bot_setuppy--stealth-browser-initialization)
   - [3.6 `bot_utils.py` — JavaScript Injection & Scraping Engine](#36-bot_utilspy--javascript-injection--scraping-engine)
   - [3.7 `brain.py` — Multi-Model AI Brain & Reasoning Engine](#37-brainpy--multi-model-ai-brain--reasoning-engine)
   - [3.8 `personalities.py` — Persona Engine & Mode Selector](#38-personalitiespy--persona-engine--mode-selector)
   - [3.9 `dm_logic.py` — Direct Message Pipeline](#39-dm_logicpy--direct-message-pipeline)
   - [3.10 `group_logic.py` — Group Conversation Pipeline](#310-group_logicpy--group-conversation-pipeline)
   - [3.11 `data_managers.py` — Memory, Contacts & Schedules](#311-data_managerspy--memory-contacts--schedules)
   - [3.12 `database.py` — SQLite Database Architecture](#312-databasepy--sqlite-database-architecture)
   - [3.13 `admin_notifier.py` — Asynchronous Admin Alert Bus](#313-admin_notifierpy--asynchronous-admin-alert-bus)
   - [3.14 `alarm_system.py` — PC Audio & Visual Alerting Engine](#314-alarm_systempy--pc-audio--visual-alerting-engine)
   - [3.15 `media_extractor.py` — Zero-Cost Local OCR & Document Parser](#315-media_extractorpy--zero-cost-local-ocr--document-parser)
   - [3.16 `media_handler.py` — Media Ingestion, Emojis & Attachments](#316-media_handlerpy--media-ingestion-emojis--attachments)
   - [3.17 `online_checker.py` — Contact Status & Typing Monitor](#317-online_checkerpy--contact-status--typing-monitor)
   - [3.18 `pdf_generator.py` — Long Response PDF Compiler](#318-pdf_generatorpy--long-response-pdf-compiler)
   - [3.19 `learn_personality.py` — Chat Export Statistical Analyzer](#319-learn_personalitypy--chat-export-statistical-analyzer)
   - [3.20 `my_keys.py` — API Key Pool Manager](#320-my_keyspy--api-key-pool-manager)
   - [3.21 `update_driver.py` — Automated ChromeDriver Syncer](#321-update_driverpy--automated-chromedriver-syncer)
4. [Anti-Ban & Stealth Engineering](#4-anti-ban--stealth-engineering)
5. [Specialized Subsystems & Protocols](#5-specialized-subsystems--protocols)
   - [5.1 Option 3 Match Challenge & Room Code Hold](#51-option-3-match-challenge--room-code-hold)
   - [5.2 Zero-Hallucination Contact Ingestion](#52-zero-hallucination-contact-ingestion)
   - [5.3 Burst Quota Protector & Typing Synchronization](#53-burst-quota-protector--typing-synchronization)
   - [5.4 4-Tier `mark_as_unread()` Fail-Safe System](#54-4-tier-mark_as_unread-fail-safe-system)
6. [Data Directory & File Map](#6-data-directory--file-map)

---

## 1. System Architectural Overview

Udo Bot is an autonomous, stealth WhatsApp assistant designed to emulate an authentic Nigerian university student (UNN Mechatronics Engineering) and avid eFootball mobile gamer. It blends local deterministic processing (local OCR, document parsers, regex intent routing, SQLite database) with cloud LLM multimodal reasoning (Gemini API).

```
                      +---------------------------------------+
                      |         WhatsApp Web (Chrome)         |
                      |   Managed by undetected-chromedriver  |
                      +-------------------+-------------------+
                                          |
                        DOM Mutation & Polling Stream
                                          v
+-----------------------------------------------------------------------------------+
|                                 MAIN CONTROLLER                                   |
| - Startup Sync Window             - Typing Monitor & Burst Collapser              |
| - Deduplication (Cache & SQLite)  - Admin Emergency Control & Keybindings         |
+-------------------+-------------------------------------------+-------------------+
                    |                                           |
         Direct Messages (DMs)                         Group Conversations
                    v                                           v
+---------------------------------------+   +---------------------------------------+
|             `dm_logic.py`             |   |            `group_logic.py`           |
| - VIP Manual Hold (Royalty)           |   | - Target Group Whitelist Filter       |
| - Option 3 eFootball Code Hold        |   | - Mention / Quote Detector            |
| - Zero-Hallucination Contact Ingest   |   | - Dice-Roll Probability Trigger       |
| - Self-Correction / Typo Tolerance    |   | - 150+ Word Response PDF Compiler     |
+-------------------+-------------------+   +-------------------+-------------------+
                    |                                           |
                    +---------------------+---------------------+
                                          |
                                          v
+-----------------------------------------------------------------------------------+
|                        `brain.py` (AI REASONING CORE)                             |
| - 11-Model Gemini Rotator (Argon, Carbon, Hydrogen, Neon, Pro 3.1, Flash)         |
| - Zero-Cost Windows OCR (winocr) & PyMuPDF (fitz) Parsers (0 API Tokens)          |
| - Dynamic Personality Assembly (`personalities.py` + `my_personality.json`)       |
| - Context Synthesis: History, Memory Facts, Schedule, Contacts, Battery Mood      |
+-------------------+-------------------------------------------+-------------------+
                    |                                           |
                    v                                           v
+---------------------------------------+   +---------------------------------------+
|              `bot.py`                 |   |        `udo_brain.db` (SQLite)        |
| - 4-Tier `mark_as_unread()`           |   | - Processed Message Hashes (WAL Mode) |
| - Native WhatsApp Contact Saver       |   | - User Facts & Long-Term Summaries    |
| - Clipboard Instant Paste Dispatcher  |   | - Academic Schedule & Admin Messages  |
+---------------------------------------+   +---------------------------------------+
```

---

## 2. High-Level Dataflow & Message Lifecycle

```mermaid
sequenceDiagram
    autonumber
    actor WA as WhatsApp Client / Server
    participant Scanner as `bot_scanner.py` (Batch JS)
    participant Main as `main.py` (Pipeline Loop)
    participant DM as `dm_logic.py` / `group_logic.py`
    participant Brain as `brain.py` (Gemini API)
    participant Bot as `bot.py` (Selenium Web)
    actor Admin as Nexus-prime (Admin)

    WA->>Scanner: New unread message badge appears
    Scanner->>Main: Scrapes 15 bubbles in 1 JS trip via `BATCH_SCRAPER_SCRIPT`
    Main->>Main: Checks `GLOBAL_MESSAGE_CACHE` & `db.is_message_processed()`
    Main->>Main: Detects Typing / Burst -> Collapses into single prompt

    alt Is VIP (Royalty / DM VIP)
        Main->>DM: Route to `handle_dm()`
        DM->>Bot: `bot.mark_as_unread()` (Shortcut -> DOM Context Menu)
        DM->>Admin: Queue Admin Notification via `AdminNotifier`
        DM-->>Main: Returns `[VIP_MANUAL_HOLD]` (Zero reply sent)
    else Is eFootball Match / Code (Option 3)
        Main->>DM: Route to `handle_dm()`
        DM->>Bot: `bot.mark_as_unread()` (Holds green dot)
        DM->>Admin: Queue: "🎮 eFootball Match Challenge from [User]!"
        DM-->>Main: Returns `[GAME_MANUAL_HOLD]` (Zero tokens burned)
    else Regular Message
        Main->>DM: Route to `handle_dm()` / `handle_group()`
        DM->>Brain: `brain.generate_reply()`
        Brain->>Brain: Pulls DB facts, schedule, contact list, mood
        Brain->>WA: Calls Gemini SDK (`gemini-3.1-pro-preview` / `flash`)
        Brain-->>DM: Clean generated reply string
        DM->>Bot: `bot.send_msg()` (Clipboard paste + typing delay)
    end

    Main->>Bot: Post-send linger (0.8 - 1.5s) & `bot.close_chat()` (ESC x2)
    Main->>Admin: `AdminNotifier.process_notifications()` sends queued alerts
```

---

## 3. Module-by-Module Technical Specification

### 3.1 `main.py` — Orchestrator & Polling Engine
The control center of the entire application.

* **Key Global Variables:**
  * `pause_mode`: Tri-state execution flag (`None` = fully autonomous; `'admin'` = soft sleep where bot only monitors and forwards; `'keyboard'` = hard pause via `Ctrl + Shift + P`).
  * `GLOBAL_MESSAGE_CACHE`: In-memory `defaultdict(set)` caching message hashes per contact to prevent duplicate processing during DOM re-scans.
  * `DICE_TRIGGER_KEYWORDS`: Tokens like `"dani"`, `"udo"`, `"bot"` that trigger dice-roll checks in groups.
* **Core Functions:**
  * `clean_name(name_str)`: Normalizes contact names by removing emojis and whitespace for uniform logging.
  * `set_pause(state, source='admin')`: Toggles bot pause state, prints status, and updates runtime variables.
  * `listen_for_keys()`: Background daemon thread using `pynput.keyboard` to capture `Ctrl + Shift + P` (Pause/Resume) and `Ctrl + Shift + Q` (Hard Exit).
  * `extract_schedule_events(brain, m)`: Scans VIP messages for academic/event keywords and passes them to `brain.extract_event_data()` to register them into the database.
  * `sync_initial_chats(bot, brain, sync_duration=20)`: Active 20-second startup synchronization. Sweeps unread chats upon startup, backfills logs, and registers messages into the database **without triggering replies**, preventing historical message spam.
  * `main()`: Infinite runtime loop. Orchestrates:
    1. Polling for unread chat badges via `bot.get_unread()`.
    2. Dynamic typing monitor (`wait_while_typing`).
    3. Multi-message burst collapse (consolidating burst DMs into a single unified prompt to conserve Gemini API quota).
    4. Admin command parsing (`"udo stop running"`, `"udo wake up"`, `"udo i dey <location>"`).
    5. Soft-sleep forwarding to Admin.
    6. Passing messages to `dm_logic` or `group_logic`.
    7. Anti-ban humanized sleep timers between chats and actions.
    8. Calling `AdminNotifier.process_notifications(bot)` and executing due scheduled messages.

---

### 3.2 `config.py` — Global Configuration & Selectors
Central repository for all project configurations, thresholds, and DOM XPath selectors.

* **Paths & Directories:**
  * `MEDIA_DIR`, `DOWNLOADS_DIR`, `IMAGES_DIR`, `AUDIO_DIR`, `DOCUMENTS_DIR`, `VOICE_BANK_DIR`, `LOGS_DIR`.
* **Behavioral & Anti-Ban Parameters:**
  * `TYPING_WPM = 85`: Calibrated human typing rate.
  * `MIN_REPLY_DELAY = 1.2`, `MAX_REPLY_DELAY = 4.5`: Pre-typing delays.
  * `ENABLE_IMAGE_ANALYSIS_DM = True`, `ENABLE_DOCUMENT_ANALYSIS_DM = True`.
* **Domain & Academic Knowledge:**
  * `GAME_KNOWLEDGE`: Injected factual knowledge regarding eFootball mechanics (Coinami pricing, managers vs players, POTW stats, cards training).
  * `COURSE_KNOWLEDGE`: Departmental dictionary mapping course codes (`ECE 311`, `ECE 331`, `EEE 361`, `MCT 311`, `MCT 321`, `MCT 351`) to course names.
* **Excuse & Alarm System:**
  * `EXCUSE_SYSTEM`: Map containing `[GAME_EXCUSE]`, `[GENERAL_EXCUSE]`, and `[PERSONAL_ALARM]` with predefined human excuses and mapped voice note filenames (`.ogg`).
* **Lists & Triggers:**
  * `TARGET_GROUPS`: Whitelist of monitored group chats (`"MCT 202: Group C"`, `"E Football gods (MCT)"`, `"CHATROOM"`, `"THE JUPITERS (🚀🚀🚀)"`, etc.).
  * `VIP_PEOPLE`, `DM_VIPS` (`Royalty`, `Enwo-irem royal`), `ADMINS` (`Nexus-prime`).
  * `MATCH_REQUEST_WORDS`: Match challenge keywords (`"who dey"`, `"wan play"`, `"drop code"`, `"room code"`, `"1v1"`, etc.).
* **`SELECTORS` Dictionary:**
  Modernized XPath selectors for WhatsApp Web:
  * `UNREAD_BADGE`: Targets `cell-frame-container` with `data-testid="icon-unread-count"`.
  * `INPUT_BOX`: Targets `footer//div[@contenteditable="true"][@role="textbox"]`.
  * `ACTIVE_CHAT`: Robust selector for the currently open sidebar conversation row.
  * `MARK_UNREAD_OPTION`: Multi-container selector for `"Mark as unread"`.

---

### 3.3 `bot.py` — WhatsApp Web Automation Controller
Defines `WhatsAppBot`, inheriting from `BotScannerMixin`. Directly controls the Selenium `Chrome` driver.

* **Key Methods:**
  * `__init__()`: Calls `kill_zombies()`, starts Chrome with user profile, initializes `MediaHandler` and `WebDriverWait`.
  * `is_logged_in()`: Waits up to 120 seconds for the chat list sidebar to confirm authentication.
  * `open_chat(element)`: Scrolls sidebar badge into view, clicks it, and waits for `INPUT_BOX` or restricted header.
  * `close_chat()`: Dispatches two `Escape` key events via body and ActionChains to safely unfocus textboxes and close conversations.
  * `mark_as_unread()`: The 4-tier unread marking engine (Keyboard Shortcut -> Context Menu -> Synthetic JS -> State Verification).
  * `send_msg(text, quote_el=None, typing_time=0.0, reply_to_id=None, is_group=False)`:
    * Strips internal alarm tags (`[GAME_EXCUSE]`, `[PERSONAL_ALARM]`).
    * Handles `AUDIO::filename` by routing to `send_voice_note()`.
    * Performs double-click quote reply if `quote_el` is provided.
    * Uses `pyperclip.copy(clean_text)` and `Ctrl + V` for instantaneous clipboard paste (avoiding character-by-character typing bugs and missing emojis).
    * Presses `Enter` to transmit.
  * `send_voice_note(filename)`: Locates `.ogg` audio in `VOICE_BANK_DIR` and uploads it via the attach input.
  * `react_to_message(message_element, emoji_char=None)`: Dispatches reaction via `MediaHandler`.
  * `try_save_whatsapp_contact(name=None)`: Checks for native WhatsApp Web "Add to contacts" UI button and fills the name without breaking the main loop.
  * `search_and_open_chat(target_name)`: Robust search-bar automation to locate and open contacts/admins by name with anti-misdirection header verification.

---

### 3.4 `bot_scanner.py` — DOM Bubble Scraping Mixin
Provides `BotScannerMixin`, containing all DOM inspection, message extraction, and media detection logic.

* **Key Methods:**
  * `get_unread()`: Locates all visible unread conversation badges in the left sidebar.
  * `is_visual_group()`: Inspects active chat header for group icon SVG elements or member subtitle strings.
  * `get_chat_details(brain, limit=50, unread_count=1)`:
    * Extracts contact name from header (`HEADER_NAME`).
    * Finds all `MSG_BUBBLES` currently rendered in the DOM.
    * Calls `BATCH_SCRAPER_SCRIPT` via `self.driver.execute_script()` to extract metadata, quotes, senders, and timestamps from all message bubbles in **one single trip** (eliminating 120+ sequential round-trips).
    * Performs reverse-scan burst detection to collect all unread messages from the sender.
    * Backfills historical messages into `brain.history`.
  * `get_last_image()`: Clicks the newest image bubble in the chat to open the lightbox viewer, grabs the blob source, and closes the viewer via `VIEWER_CLOSE_BTN` or `Escape`.

---

### 3.5 `bot_setup.py` — Stealth Browser Initialization
Responsible for launching Google Chrome in undetectable automated mode.

* **Key Functions:**
  * `kill_zombies()`: Runs `taskkill /f /im chromedriver.exe` and a WMIC query targeting Chrome instances running with `--user-data-dir=...chrome-data...`, closing previous bot instances without touching personal user browser tabs.
  * `get_chrome_major_version()`: Queries Windows Registry (`HKCU\Software\Google\Chrome\BLBeacon`) or inspects `chrome.exe` version info via PowerShell to determine the exact installed Chrome major version.
  * `init_driver()`: Configures `undetected_chromedriver.ChromeOptions`:
    * Persists login session in local directory `chrome-data/`.
    * Enforces Chrome DevTools Protocol (`Page.setDownloadBehavior`) to force background file downloads into `downloads/` without OS save prompts.
    * Launches `https://web.whatsapp.com` maximized.

---

### 3.6 `bot_utils.py` — JavaScript Injection & Scraping Engine
Contains heavy-duty client-side JavaScript injection scripts and string sanitizers.

* **Key Assets:**
  * `SCRAPER_SCRIPT`: Single-bubble JS extractor. Automatically clicks `"Read more"` buttons, strips metadata tags (`msg-meta`, `reaction-bubble`, `tail-in`, `tail-out`), extracts quotes, parses voice notes, stickers, videos, and document titles.
  * `BATCH_SCRAPER_SCRIPT`: Highly optimized batch JS script. Processes an array of DOM message bubbles in a single browser execution, returning structured dictionaries with message IDs, directions (`is_outgoing`), senders, clean body text, and quotes.
  * `sanitize_message(text)`: Regex cleaner that purges WhatsApp artifacts (`wds-ic-view-once`, `media-cancel`, system timestamps).
  * `resolve_contact_name(target_name)`: Resolves familial aliases (`"Daddy"` -> `"Dad"`, `"Mummy"` -> `"Lovely Mum"`) using known files in `chat_logs/`.

---

### 3.7 `brain.py` — Multi-Model AI Brain & Reasoning Engine
Encapsulates `AIBrain`, driving all natural language understanding and multimodal capabilities.

* **Model Failover Pool:**
  Maintains sequential step-down failover list (switches models on the current key as quota is reached, then rotates to the next API key and resets to the primary model):
  1. `gemini-4-hydrogen`
  2. `gemini-3.8-flash`
  3. `gemini-3.6-flash`
  4. `gemini-3-flash-preview`
  5. `gemini-3.5-flash-lite`
  6. `gemini-3.1-flash-lite`
* **Key Methods:**
  * `_restore_model_from_memory()` / `_save_model_to_memory()`: Stores and resumes the last working model index in `udo_brain.db` (`bot_state` table) to avoid restarting from model index 0 across sessions.
  * `rotate_model()` / `rotate_key()`: Automatically increments model index upon HTTP 429 (quota) or 503 (overload) errors, and cycles API keys from `my_keys.py`.
  * `extract_event_data(message_text, sender)`: Zero-shot prompt asking Gemini to extract academic schedule details (`event`, `course`, `date`, `time`, `note`) in strict JSON format.
  * `extract_contact_info_from_message(message_text)`: Strict zero-hallucination identity extractor. Extracts `name`, `gender`, and `post` only if explicitly volunteered by the sender (e.g. *"my name is Sarah"*).
  * `generate_reply(chat_name, sender, message, is_must_reply, quote_text=None, image_data=None, document_path=None, audio_path=None, is_group=False)`:
    * Runs local OCR via `media_extractor.extract_image_ocr()` (0 API tokens). If homework keywords appear, activates `dynamic_homework_override`.
    * Extracts document text locally via `media_extractor.extract_document_text()` (0 API tokens).
    * Resolves sender identity via `data.contacts.resolve_name()`.
    * Assembles system prompt from `personalities.py`, combining knowledge base, schedule, user facts, chat history, battery mood, and dynamic greeting rules.
    * Calls `_safe_generate()` with multimodal payloads (audio, images, docs).
    * Post-processes outputs: extracts and saves `[MEMORY: ...]`, `[CONTACT: ...]`, and `[TRANSCRIPT: ...]`.

---

### 3.8 `personalities.py` — Persona Engine & Mode Selector
Defines `get_personality_prompt()`, shaping Udo's personality, conversational tone, and response constraints.

* **Profile Ingestion:**
  Loads `my_personality.json` (generated by `learn_personality.py`) and converts empirical metrics (average word length, signature slang, and Royalty-specific habits; capitalization/full-stop stats are no longer turned into rules) into system prompt rules.
* **Core Behavioral Rules (The 26 Commandments):**
  * Rule 1: Write like phone autocorrect: normal capitals, punctuation, and correct contractions (I'm, don't, it's). Still short and casual; never 'lol'/'lmao'.
  * Rule 4: Never use the recipient's name or title in replies.
  * Rule 5: Never admit to being an AI or bot. Accusations about Dani/Udo (even said to someone else) are triaged as `ACCUSE_BOT` and always get a flat, confident denial.
  * Rule 8: Never say *"I am fine"* (use *"im alive"*, *"managing"*, *"tired"*).
  * Rule 16: Keep messages strictly to 1 line (maximum 5–8 words).
  * Rule 26: Multi-message burst greeting filter (ignore *"how far"* if followed by a real request).
* **Modes Supported:**
  * `MODE: RECEPTIONIST & PROBLEM SOLVER`: For general requests and favors; gathers details without instant rejection.
  * `MODE: HOMEWORK HELPER`: Solves Mechatronics problems completely and step-by-step.
  * `MODE: COMPETITIVE GAMER (DEFENSIVE)`: Defensive pidgin trash-talk when mocked in eFootball.
  * `MODE: UNAVAILABLE GAMER`: Casual single-line decline for group match requests.
  * `MODE: MATCH REQUEST (DM MANUAL HOLD)`: Outputs `[GAME_MANUAL_HOLD]` in DMs so Udo remains completely silent and marks the chat unread (Option 3).
  * `MODE: ROYALTY (CRUSH)`: Strict 100% clean English only, zero Pidgin, respectful, observant.
  * `MODE: DRY DM`: Mirrors conversation killers (`"k"`, `"ok"`, `"cool"`).

---

### 3.9 `dm_logic.py` — Direct Message Pipeline
The decision engine for private one-on-one chats (`handle_dm()`).

* **Execution Order:**
  1. **Contact List Ingestion:** Calls `check_or_add_dm_contact()` and `extract_contact_info_from_message()` to ensure sender is registered in `contact_list.xlsx`.
  2. **Bot & Artifact Filtering:** Drops `"media-cancel"` and `"Meta AI"` messages.
  3. **VIP / Royalty Manual Hold:** If sender is in `Config.DM_VIPS`, calls `bot.mark_as_unread()`, alerts Admin, and exits with `[VIP_MANUAL_HOLD]`.
  4. **Security Filter:** Drops unverified links or invites via `_passes_dm_security()`.
  5. **Admin Location Updates:** Parses `"udo i dey <location>"` from Nexus-prime, updating `udo_brain.db` and `Config.CURRENT_LOCATION`.
  6. **Self-Correction (Typo) Tolerance:** Detects if user quotes their own message with 1–3 words or `*` correction, silently ignoring it to let them finish typing.
  7. **Option 3 eFootball Match Challenge Hold:** Detects 8-digit match codes (`\b\d{8}\b`) or match requests (`"wan play"`, `"drop code"`, `"1v1"`). Suppresses AI reply, calls `bot.mark_as_unread()`, queues Admin notification, and exits with `[GAME_MANUAL_HOLD]`.
  8. **Special Media Handlers:** Handles voice notes, videos, view-once media, and unanalyzed documents with natural human delays.
  9. **Brain Invocation:** Calls `brain.generate_reply()`, executes reply, and checks for alarm tags.

---

### 3.10 `group_logic.py` — Group Conversation Pipeline
The decision engine for group chats (`handle_group()`).

* **Execution Order:**
  1. **Whitelist Verification:** Ignores non-whitelisted groups (`TARGET_GROUPS`).
  2. **Security & Link Check:** Silently ignores unpermitted link broadcasts.
  3. **Direct Trigger vs Dice Roll:**
     * Replies if directly quoted or mentioned by name (`Config.MY_NICKNAMES`).
     * Otherwise, rolls a virtual 20-sided die (`random.randint(1, 20) <= 2`) to occasionally chime in on high-relevance gaming or academic topics.
  4. **Image & Media Analysis:** Downloads and inspects images if group image analysis is enabled.
  5. **Brain Generation & PDF Conversion:** If the generated reply exceeds 150 words (common for complex engineering homework), calls `PDFGenerator.create_pdf()`, uploads the response as a document, and sends a short message (*"i don solve am put for this pdf"*).

---

### 3.11 `data_managers.py` — Memory, Contacts & Schedules
Provides domain management classes:

* `ContactManager`: Manages contact resolution and updates against `contact_list.xlsx` and `known_contacts` table. Thread-safe with `_excel_lock`.
* `DataManager`: Caches combined course knowledge, student registries, and nicknames.
* `ScheduleManager`: Interfaces with the database schedule table.
* `HistoryManager`: Manages conversation history logs in `chat_logs/{contact}.txt`, provides `get_formatted_history()` with DB summaries, and handles chat backfilling.
* `UserManager`: Validates and writes permanent facts into `user_facts` in SQLite.
* `MoodManager`: Tracks Udo's social battery (0–100%). Drains battery with each sent message; recharges over time. Adjusts prompt mood from `"LIVELY"` to `"DRAINED / TIRED / LAZY"`.

---

### 3.12 `database.py` — SQLite Database Architecture
Encapsulates `UdoDB` with thread-safe connections, WAL mode (`PRAGMA journal_mode=WAL`), and normalized synchronization (`PRAGMA synchronous=NORMAL`).

* **Table Schemas:**
  ```sql
  -- Message Deduplication
  CREATE TABLE processed_messages (
      signature TEXT PRIMARY KEY,
      sender TEXT,
      timestamp TEXT,
      processed_at REAL
  );

  -- Permanent User Facts
  CREATE TABLE user_facts (
      user_id TEXT,
      fact TEXT,
      UNIQUE(user_id, fact)
  );

  -- Academic & Personal Schedule
  CREATE TABLE schedule (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      event TEXT,
      course TEXT,
      date_str TEXT,
      time_str TEXT,
      note TEXT,
      UNIQUE(event, date_str)
  );

  -- Key-Value State Store
  CREATE TABLE bot_state (
      key TEXT PRIMARY KEY,
      value TEXT
  );

  -- Known Contacts Directory
  CREATE TABLE known_contacts (
      phone TEXT PRIMARY KEY,
      name TEXT,
      gender TEXT
  );

  -- Long-Term Compressed Chat Summaries
  CREATE TABLE chat_summaries (
      chat_name TEXT PRIMARY KEY,
      summary TEXT,
      last_updated REAL
  );

  -- Admin Scheduled Outgoing Messages
  CREATE TABLE admin_scheduled_messages (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      target_name TEXT,
      message_text TEXT,
      scheduled_time REAL,
      status TEXT DEFAULT 'pending'
  );
  ```

---

### 3.13 `admin_notifier.py` — Asynchronous Admin Alert Bus
Provides `AdminNotifier`, an asynchronous alerting bus:

* `queue_notification(message)`: Appends an alert string to `_queue` (thread-safe, deduplicated).
* `process_notifications(bot, admin_name="Nexus-prime")`: Called at the end of each processing cycle in `main.py`. Opens the Admin chat, sends all queued alerts formatted with `🚨 *UDO SYSTEM ALERT* 🚨`, clears the queue, and cleanly closes the chat.

---

### 3.14 `alarm_system.py` — PC Audio & Visual Alerting Engine
Provides local alerting on the host machine:

* `play_alarm_sound(sound_file)`: Plays `alarm.wav` or system beeps via `winsound` in a background daemon thread until stopped.
* `timeout_monitor(bot, timeout_sec)`: 2-minute safety watchdog. If unacknowledged, automatically closes the popup window via `user32.PostMessageW` and marks the conversation unread.
* `trigger_custom_alarm(bot, popup_text)`: Spawns Windows API `MessageBoxW` (`MB_ICONWARNING | MB_TOPMOST`) and starts the audio loop.
* `start_schedule_checker(bot)`: Continuous 60-second background thread checking `schedule` table in SQLite; triggers audio alert when an event is within 30 minutes.
* `check_for_alarms(sent_reply, sender, message_text, bot)`: Inspects replies for tags like `[PERSONAL_ALARM]`, `[GAME_EXCUSE]`, `[GENERAL_EXCUSE]`, `VIDEO::`, `VIEWONCE::`.

---

### 3.15 `media_extractor.py` — Zero-Cost Local OCR & Document Parser
Local inspection utilities to conserve API tokens and speed up inference:

* `is_safe_domain(url)`: Checks if a shared URL belongs to a trusted platform (YouTube, GitHub, Instagram, Wikipedia).
* `extract_document_text(file_path, max_chars=4000)`:
  * Uses `pymupdf` (`fitz`) or `pypdf` for PDFs.
  * Uses `python-docx` for Word documents.
  * Reads `.txt`, `.py`, `.c`, `.cpp`, `.json`, `.csv` directly.
* `extract_image_ocr(image_input)`: Uses Windows Native OCR (`winocr`) to extract text from images in milliseconds locally with **zero API tokens**.
* `extract_link_preview(text_with_url)`: Scrapes `<title>` metadata from web links with a 3.0s timeout to enrich prompt context without external scraping services.

---

### 3.16 `media_handler.py` — Media Ingestion, Emojis & Attachments
Manages physical filesystem interaction with WhatsApp Web media:

* `_check_download_success(initial_count, category)`: Watches `downloads/` directory for Chrome downloads, detects `.crdownload` completion, and organizes files into `downloads/images`, `downloads/audio`, or `downloads/documents`.
* `download_media_element(...)`: Handles image downloads, album ZIP archives, and viewer overlays.
* `react_to_message(message_element, emoji_char)`: Simulates hovering over a message bubble, opening the reaction dock, and clicking the desired emoji (`👍`, `❤️`, `😂`, `😮`, `😢`, `🙏`).
* `send_attachment(file_path)`: Automates clicking the `+` attach button, populates the hidden `<input type="file">`, and clicks the green send button.

---

### 3.17 `online_checker.py` — Contact Status & Typing Monitor
Performs real-time user activity detection:

* `get_contact_status(driver)`: Reads conversation header text to determine if the contact is `"Online"` or `"Typing..."`.
* `wait_while_typing(driver, timeout=12, check_window=3.0)`: Checks the header every 0.8s. If typing is detected, holds execution for up to 12s until typing stops. Enables Udo to collect all incoming burst messages before answering.

---

### 3.18 `pdf_generator.py` — Long Response PDF Compiler
Provides `PDFGenerator`:

* `create_pdf(title, content)`: Uses `fpdf.FPDF` to convert detailed engineering solutions, code, or essays exceeding 150 words into clean, printable A4 PDFs stored in `downloads/Assignment_Response_{timestamp}.pdf`.

---

### 3.19 `learn_personality.py` — Chat Export Statistical Analyzer
Offline personality cloner:

* Parses exported WhatsApp `.txt` chat logs (`WA_PATTERNS`).
* Filters messages sent by the user (`extract_my_messages`).
* Computes metrics: average words per message, percentage of short replies (<=5 words), full stop usage, capitalization habits, top emojis, and slang word frequencies.
* Exports results to `my_personality.json` for live injection into `personalities.py`.

---

### 3.20 `my_keys.py` — API Key Pool Manager
Manages pool of Google Gemini API keys:

* Defines `PAID_KEYS` and `FREE_KEYS`.
* Merges and deduplicates them into `Config.ALL_KEYS`.
* Provides credentials for automatic rotation in `brain.py`.

---

### 3.21 `update_driver.py` — Automated ChromeDriver Syncer
Standalone maintenance utility:

* Queries local Chrome major version from Windows Registry.
* Fetches Google Chrome for Testing JSON metadata (`known-good-versions-with-downloads.json`).
* Downloads, extracts, and updates `chromedriver.exe` to ensure zero driver mismatch errors upon Chrome browser updates.

---

## 4. Anti-Ban & Stealth Engineering

To prevent automated WhatsApp account bans, Udo employs multi-layer human behavioral emulation:

| Anti-Ban Feature | Technical Implementation | Purpose / Rationale |
| :--- | :--- | :--- |
| **Undetected ChromeDriver** | `bot_setup.py` via `undetected_chromedriver` | Removes `navigator.webdriver = true` flags and bypasses Cloudflare/Bot-detection fingerprints. |
| **Persistent User Profile** | Local `chrome-data/` folder | Prevents repeated QR logins; maintains authentic browser cookies and indexedDB sessions. |
| **Clipboard Paste Transmission** | `bot.py` via `pyperclip` + `Ctrl + V` | Avoids Selenium `send_keys()` delays that corrupt emojis or trigger input-listener heuristics. |
| **Humanized Typing Rates** | `dm_logic.py` (`calculate_typing_delay`) | Calculates natural delay based on WPM (85 WPM) with random variance (0.9–1.1x). |
| **Natural Reading Pause** | `main.py` (`time.sleep(random.uniform(1.0, 1.8))`) | Emulates the time a human takes to read an incoming message before typing starts. |
| **Post-Send Conversation Linger** | `main.py` (`time.sleep(random.uniform(0.8, 1.5))`) | Prevents unnatural instantaneous closing of chat windows immediately after sending a message. |
| **Reaction Jitter** | `media_handler.py` (`random.uniform(1.2, 2.5)`) | Adds randomized delay before selecting emoji reactions. |
| **Single-Trip DOM Scraping** | `bot_utils.py` (`BATCH_SCRAPER_SCRIPT`) | Scrapes all bubbles in 1 remote JS execution, replacing 120+ sequential HTTP requests that trigger CPU spikes. |

---

## 5. Specialized Subsystems & Protocols

### 5.1 Option 3 Match Challenge & Room Code Hold
* **Problem:** In previous builds, Udo automatically declined match requests with *"later abeg"* or *"i no dey play now"*, denying the user opportunities to play when free.
* **Option 3 Logic:**
  1. Detects match triggers (`MATCH_REQUEST_WORDS`, `"wan play"`, `"1v1"`) or 8-digit match room codes (`\b\d{8}\b`) in DMs.
  2. Filters out academic homework queries mentioning code (e.g. *"code for MCT 311 assignment"*).
  3. Suppresses automated AI response generation (zero Gemini API tokens burned).
  4. Calls `bot.mark_as_unread()` to ensure the green unread indicator persists on phone and desktop.
  5. Queues an immediate high-priority alert to Admin Nexus-prime:
     ```text
     🎮 *eFootball Match Challenge!*
     From: *[Sender]* ([Contact])
     Msg: "[Message Preview]"

     👆 *Udo held the chat unread.* Open your phone to drop code and play!
     ```
  6. Returns `"[GAME_MANUAL_HOLD]"` to exit cleanly.

---

### 5.2 Zero-Hallucination Contact Ingestion
* **Golden Rules:**
  1. **Never hallucinate.**
  2. **Never assume.**
* **Protocol:**
  * When an unknown number messages Udo, `check_or_add_dm_contact()` records the entry in `contact_list.xlsx` using the phone number and WhatsApp pushname (`~Name`). It **never** pesters or forces the user to introduce themselves.
  * Udo only updates the full name, gender, or title if the user **explicitly volunteers it** in plaintext (e.g. *"Call me David"*, *"I am Sarah"*), parsed via `brain.extract_contact_info_from_message()`.

---

### 5.3 Burst Quota Protector & Typing Synchronization
* **Problem:** Friends often send thoughts broken across multiple consecutive bubbles (*"how far"*, *"you dey lodge?"*, *"bring my charger"*). Replying to each separately wastes API calls and sounds like a bot.
* **Solution:**
  1. `wait_while_typing()` monitors the header for active typing.
  2. If the user is typing, Udo waits up to 12s and collects all burst messages.
  3. In `main.py`, multiple messages from the same sender are collapsed into a single multi-line prompt (`first_msg['text'] = "\n".join(combined_texts)`).
  4. Udo generates **one single comprehensive reply**, preserving quota and emulating a real human conversation flow.

---

### 5.4 4-Tier `mark_as_unread()` Fail-Safe System
Implemented in `bot.py` to ensure conversation unread status is preserved without DOM selector fragility:

```mermaid
flowchart TD
    A["Trigger mark_as_unread()"] --> B["Tier 1: Native Keyboard Shortcut<br>Escape -> Ctrl + Alt + Shift + U"]
    B --> C{"Check if Unread Badge Visible"}
    C -- Yes --> D["✅ Success (0 DOM Dependency)"]
    C -- No --> E["Tier 2: Locate Active Chat Element<br>Multi-selector + Title Fallback"]
    E --> F["Tier 3: Context Menu Trigger<br>ActionChains context_click -> JS MouseEvent -> Hover Chevron"]
    F --> G["Tier 4: Context Menu Inspection"]
    G --> H{"Option Displayed?"}
    H -- "Mark as unread" --> I["Click Option (DOM / JS click)"]
    H -- "Mark as read" --> J["Chat is already unread -> Press Escape"]
    I --> K["✅ Chat Marked Unread"]
    J --> K
```

---

## 6. Data Directory & File Map

```
d:\PycharmProjects\autobot - Copy\
├── chrome-data/                  # Persistent Google Chrome session profile (cookies, indexedDB)
├── downloads/                    # Automatic CDP download destination
│   ├── audio/                    # Extracted incoming voice notes (.ogg, .mp3)
│   ├── documents/                # Ingested and generated PDF/DOCX files
│   └── images/                   # Downloaded photos and full albums
├── voice_bank/                   # Pre-recorded human voice notes for automated replies
├── chat_logs/                    # Historical conversation transcripts per contact ({name}.txt)
├── contact_list.xlsx             # Primary contact directory (Full Name, Phone, Nicknames, WA Name, Post, Gender)
├── my_personality.json           # Statistical personality profile from real WhatsApp export
├── udo_brain.db                  # Primary SQLite WAL database (messages, facts, schedule, state)
├── alarm.wav                     # Audio alert sound for urgent PC notifications
│
├── admin_notifier.py             # Asynchronous admin notification queue
├── alarm_system.py               # Visual popup & sound alert engine
├── bot.py                        # WhatsAppWeb Selenium controller
├── bot_scanner.py                # Batch JS DOM scraper mixin
├── bot_setup.py                  # Stealth undetected-chromedriver launcher
├── bot_utils.py                  # Single-trip JavaScript scrapers & sanitizers
├── brain.py                      # Multi-model Gemini reasoning engine
├── config.py                     # Global configuration, credentials, paths & selectors
├── data_managers.py              # Contacts, schedules, history, and battery managers
├── database.py                   # SQLite database controller
├── dm_logic.py                   # Private DM routing pipeline
├── group_logic.py                # Whitelisted group routing pipeline
├── learn_personality.py          # WhatsApp export chat analyzer
├── main.py                       # Main application entry point & event loop
├── media_extractor.py            # Local OCR (winocr) & PyMuPDF document extractors
├── media_handler.py              # Attachments, downloads & emoji reaction engine
├── my_keys.py                    # Gemini API credentials pool
├── online_checker.py             # Chat header typing & online status monitor
├── pdf_generator.py              # Long assignment solution PDF compiler
├── personalities.py              # Persona prompts & 26 behavioral rules
└── update_driver.py              # ChromeDriver auto-update synchronization script
```
