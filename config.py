import os

# --- IMPORT KEYS ---
try:
    from my_keys import ALL_KEYS
except ImportError:
    ALL_KEYS = []

# Support cloud environment variables (Railway / Docker) without committing keys
if not ALL_KEYS:
    _env_keys = os.getenv("GEMINI_API_KEYS", "") or os.getenv("GEMINI_API_KEY", "")
    ALL_KEYS = [k.strip() for k in _env_keys.replace("\n", ",").split(",") if k.strip()]
    if not ALL_KEYS:
        print("⚠️ WARNING: No Gemini API keys found (set GEMINI_API_KEYS env var or local my_keys.py).")


class Config:
    # --- API KEYS (Combined Pool — no more paid/free split) ---
    ALL_KEYS = ALL_KEYS
    GEMINI_API_KEY = ALL_KEYS[0] if ALL_KEYS else None

    # --- IDENTITY ---
    MY_NAME = "Udo"
    # STRICT NICKNAMES (User Request)
    MY_NICKNAMES = ["Udo", "Dani Eze", "Dani"]
    TRIBE = "Igbo"
    STATE = "ENUGU"
    VIBE = "Nigerian boy (You speak good English but prefer pidgin for casual replies)"
    SCHOOL = "UNN (University of Nigeria, Nsukka)"
    DEPARTMENT = "Mechatronics Engineering"
    LODGE_LOCATION = "https://maps.app.goo.gl/tn1HkV6jr2brotGA6"

    # --- DEPLOYMENT / ENVIRONMENT ---
    # Set to False to disable Windows sounds/popups (ideal for quiet mode or cloud deployment)
    ENABLE_PC_ALARM = False

    # --- 📁 MEDIA PATHS ---
    MEDIA_DIR = "bot_media"

    # Base Download Directory
    DOWNLOADS_DIR = os.path.join(os.getcwd(), "downloads")

    # Subdirectories for organized storage
    IMAGES_DIR = os.path.join(DOWNLOADS_DIR, "images")
    AUDIO_DIR = os.path.join(DOWNLOADS_DIR, "audio")
    DOCUMENTS_DIR = os.path.join(DOWNLOADS_DIR, "documents")

    # NEW: Voice Bank Directory
    VOICE_BANK_DIR = os.path.join(os.getcwd(), "voice_bank")

    FILE_MAP = {
        "timetable": "unn_mechatronics_timetable.pdf",
        "result": "last_semester_results.jpg",
        "map": "unn_campus_map.png",
        "assignment": "mct202_solution.docx"
    }

    # --- 🌍 REAL-WORLD CONTEXT ---
    # Default fallback, will be overwritten by DB at bottom of file
    CURRENT_LOCATION = "Unknown"

    # --- 🎮 E-FOOTBALL KNOWLEDGE ---
    GAME_KNOWLEDGE = [
        "Coinami prices change everyday, so I cannot guess the price.",
        "Fabio Capello, Klopp, Ten Hag are STRICTLY MANAGERS.",
        "Xabi Alonso, Gattuso, Guardiola, Lampard, Gerrard exist as BOTH Players (Legend/Epic) AND Managers.",
        "If context is 'Speed', 'Passing', 'Finishing', 'Runs' -> They are talking about the PLAYER card.",
        "If context is 'Tactics', 'QC', 'LBC', 'Boost', 'Formation' -> They are talking about the MANAGER.",
        "If someone says a MANAGER is 'nerfed', they mean the Tactics or Stat Boosts are worse.",
        "POTW (Player of the Week) cards CANNOT be edited/reset. Stats are static.",
        "Highlight/Epic/Big Time cards CAN be reset and trained."
    ]

    # --- 📚 ACADEMIC KNOWLEDGE (UNN MECHATRONICS) ---
    COURSE_KNOWLEDGE = {
        "ECE 311": "Circuit Theory I",
        "ECE 331": "Electromagnetic Fields and Waves I",
        "EEE 361": "Electrical Machines I",
        "MCT 311": "Electronics I",
        "MCT 321": "Mechatronic Engineering Design",
        "MCT 351": "Computer Software Engineering I",
        "MEC 351": "Mechanics of Fluids",
        "CED 341": "Introduction to Entrepreneurship",
        "STA 205": "Statistics for Physical Sciences and Engineering I"
    }

    # --- ⏱️ BOT SPEED CONTROL ---
    TYPING_WPM = 85          # Natural human typing speed (prevents bot detection)

    # --- 🖼️ IMAGE ANALYSIS CONFIG ---
    ENABLE_IMAGE_ANALYSIS_DM = True
    ENABLE_IMAGE_ANALYSIS_GROUP = False

    # --- 📄 DOCUMENT ANALYSIS CONFIG ---
    ENABLE_DOCUMENT_ANALYSIS_DM = True
    ENABLE_DOCUMENT_ANALYSIS_GROUP = False

    # --- 🎤 AUDIO ANALYSIS CONFIG ---
    ENABLE_AUDIO_ANALYSIS_DM = True
    ENABLE_AUDIO_ANALYSIS_GROUP = False

    # --- PATHS ---
    LOGS_DIR = "chat_logs"
    MEMORY_FILE = "udo_memory.xlsx"
    CONTACT_LIST_FILE = "contact_list.xlsx"
    CLASS_LIST_FILE = CONTACT_LIST_FILE  # Backwards compatibility alias
    SCHEDULE_FILE = "schedule.xlsx"

    # --- ⛔ BANNED INPUTS ⛔ ---
    BANNED_INPUTS = [
        "happy birthday", "hbd", "long life", "llnp", "age with grace", "age gracefully",
        "more years", "plus one", "+1", "birthday blessings", "happy womb escape",
        "happy earth strong", "more grace", "mgl",
        "happy new year", "hny", "merry christmas", "happy christmas",
        "happy xmas", "compliments of the season", "season's greetings",
        "happy holidays", "detty december", "see you next year",
        "happy new month", "happy sunday", "happy new week", "happy weekend",
        "tgif", "blessed week", "have a nice week",
        "congratulations", "congrats", "big ups", "happy married life", "hml",
        "happy anniversary", "happy convocation", "happy matriculation",
        "happy graduation", "safe journey", "journey mercies",
        "happy easter", "eid mubarak", "barka da sallah", "ramadan kareem",
        "happy valentine", "happy val", "happy independence"
    ]

    # --- 🚀 DYNAMIC EXCUSE & ALARM SYSTEM (UPDATED WITH AUDIO) 🚀 ---
    EXCUSE_SYSTEM = {
        "[GAME_EXCUSE]": {
            "alarm_msg": "🎮 GAMING REQUEST!",
            "replies": [
                "omo my net dey misbehave", "efootball dey show 2 bar for me today",
                "make i check if my network go gree me play", "my data dey mess up",
                "i dey come give me small time", "coinami server don start again today",
                "network bad for my side right now", "omo i dey see 2 bar i no sure say i fit play"
            ],
            # Add files named like this to your voice_bank folder
            "audio": ["gaming_network_check.ogg", "data_finished.ogg", "netwok_check.ogg"]
        },
        "[GENERAL_EXCUSE]": {
            "alarm_msg": "⏳ GENERAL/URGENT REQUEST!",
            "replies": [
                "i dey come", "im doing something give me a few mins", "i dey slightly busy now",
                "my network dey trip", "cant type now give me a bit",
                "hold on small", "i go reply you properly later"
            ],
            "audio": ["busy_delay.ogg", "busy_later.ogg"]
        },
        "[PERSONAL_ALARM]": {
            "alarm_msg": "🚨 PERSONAL QUESTION (User Asking Details!)",
            "replies": ["[PERSONAL_ALARM]"],
            "audio": []
        }
    }

    # --- TARGETS ---
    TARGET_GROUPS = [
        "MCT 202: Group C",
        "E Football gods (MCT)",
        "CHATROOM",
        "CHATROOM...",
        "THE JUPITERS (🚀🚀🚀)",
        "🤘🤘👊"
    ]

    # --- KEYWORDS & TRIGGERS ---

    # Elders/Authority
    ELDERS = ["dad", "mum", "mom", "pop", "prof", "lecturer", "aunt", "uncle", "sir", "ma"]

    # Crush Logic
    CRUSH_TOPIC_KEYWORDS = ["who is your crush", "name of your crush", "who you like", "your babe", "ur babe",
                            "girlfriend", "girl friend", "lover", "who u love"]

    # General Hobbies/Tasks
    HUSTLE_KEYWORDS = ["assignment", "project", "homework", "pay", "help me", "write code", "programming", "who can"]

    EVENT_KEYWORDS = [
        "test", "exam", "deadline", "submission", "quiz", "meeting", "scheduled", "hold", "fixed for",
        "match", "game", "training", "jersey", "coach", "travel", "journey", "ticket", "flight",
        "bus park", "dey go", "visiting", "visit", "enter road", "show at",
        "birthday", "party", "wedding", "church", "service", "burial",
        "timetable", "calendar", "roster", "schedule"
    ]

    GAMING_KEYWORDS = ["game?", "efoot", "konami", "coinami", "efootball", "play game", "create room"]

    HOMEWORK_KEYWORDS = [
        "assignment", "solve", "calculate", "explain", "define", "summary", "summarize", "question",
        "what is", "difference between", "code", "program", "essay", "write a", "how to", "past question", "pq"
    ]

    MATCH_REQUEST_WORDS = [
        "who dey", "who wan", "wan play", "wanna play", "play ball", "play game", "play match",
        "drop code", "send code", "room code", "friend match", "make we play", "let's play",
        "1v1", "one vs one", "friendly", "invite me", "set match", "run match", "run game",
        "create room", "code"
    ]

    GROUP_GAME_TRIGGERS = ["game", "match", "who dey", "who wan play", "active?", "set?", "code", "drop code",
                           "create room"]

    URGENT_REQUEST_KEYWORDS = ["urgent", "help", "favor", "favour", "assist me", "assist with", "need you", "call me",
                               "abeg", "can you"]

    LAUGHTER_KEYWORDS = ["lol", "lmao", "dwl", "eh", "ehn"]

    VISIT_KEYWORDS = ["come", "go", "lodge", "house", "visit", "outside", "gate", "meet", "show"]

    ROAST_KEYWORDS = ["your mama", "ur mama", "your mother", "ode", "mumu", "fool", "idiot", "dey play"]

    ACHIEVEMENT_KEYWORDS = ["scored", "/15", "/20", "100%", "90%", "quiz", "won", "passed", "certificate", "legendary",
                            "icon", "stats"]

    GREETINGS = [
        "how far", "wassup", "what's up", "xup", "good morning",
        "good afternoon", "good evening", "awake", "bro", "guy", "man", "blood"
    ]

    TIME_CORRECTION_KEYWORDS = ["yesterday", "tomorrow", "today", "late", "passed", "past", "wrong date", "change",
                                "when"]

    # --- VIP LISTS ---
    VIP_PEOPLE = ["Nexus-prime", "EMMANUEL Class Rep", "YoungDavee", "RICCO Victor",
                  "Myrax Miracle", "Philip Of Philippines", "Dimichuks", "V. Valac",
                  "Dominic", "NKB", "E. Pros", "Valacinho", "Nuel Costa"]
    DM_VIPS = ["Royalty", "Enwo-irem royal"]

    # --- ADMINS ---
    ADMINS = ["Nexus-prime"]

    # --- PROJECT BAILEY (HYBRID ENGINE + HUMAN PACER) SETTINGS ---
    ENGINE = "baileys"                # "baileys" (primary) or "selenium" (emergency backup)
    HYBRID_AUTO_FAILOVER = True       # Auto-switch to Selenium if Baileys hits 401/405 fatal exit
    ADMIN_PHONE = ""                  # Optional: your admin WhatsApp number e.g. "2348012345678"
    BAILEYS_PAIR_PHONE = ""           # Optional: bot line number for 8-digit pairing code instead of QR
    BAILEYS_DM_BURST_WAIT = 2.2       # Seconds to wait for rapid DM bursts (extends while typing)
    BAILEYS_GROUP_BURST_WAIT = 1.2
    BAILEYS_HISTORY_HOURS = 48        # Silent pre-boot history backfill window (hours)
    CONTACT_JID_MAP = {}              # Optional: {"Nexus-prime": "23480...", "Royalty": "23480..."}

    # --- HUMAN PACER & RATE-GUARD SETTINGS ---
    PACER_MAX_REPLIES_10M = 18        # Sliding 10-min rate cap across all non-admin chats
    PACER_MIN_CROSS_CHAT_GAP = 2.8    # Minimum seconds between replies to different chats
    PACER_QUIET_HOURS_ENABLED = False # Set True to slow replies late at night
    PACER_QUIET_START_HOUR = 1        # 1:00 AM
    PACER_QUIET_END_HOUR = 6          # 6:00 AM
    PACER_QUIET_MULTIPLIER = 2.2      # Delay multiplier during quiet hours

    # --- ORIGINAL (COMMENTED OUT) ---
    # DEBUG_STICK_TO_CHAT = "Nexus-prime"
    DEBUG_STICK_TO_CHAT = None
    PAUSE_SCANNING = False

    # --- 🎭 REACTIONS ---
    REACTION_OPTIONS = ["👍", "❤️", "😂", "😮", "😢", "🙏"]

    # --- XPATH SELECTORS ---
    SELECTORS = {
        # --- ORIGINAL (COMMENTED OUT) ---
        # "UNREAD_BADGE": (
        #     '//div[@aria-label="Chat list"]'
        #     '//div[@data-testid="cell-frame-container"]'
        #     '[.//*[@data-testid="icon-unread-count"]]'
        # ),
        # --- UPDATED: Targets both testid badge and aria-label unread indicators ---
        "UNREAD_BADGE": (
            '//div[@aria-label="Chat list"]'
            '//div[@data-testid="cell-frame-container"]'
            '[.//*[@data-testid="icon-unread-count"] or .//*[contains(@aria-label, "unread")]]'
        ),
        "CHAT_LIST": '//div[@aria-label="Chat list"]',

        # --- ORIGINAL (COMMENTED OUT) ---
        # "HEADER_NAME": (
        #     '//div[@data-testid="conversation-info-header-chat-title"]'
        #     ' | //header//span[@dir="auto"]'
        # ),
        # --- UPDATED: Scoped to #main header to avoid left sidebar header conflicts ---
        "HEADER_NAME": (
            '//div[@data-testid="conversation-info-header-chat-title"]'
            ' | //div[@id="main"]//header//span[@dir="auto"]'
            ' | //div[@id="main"]//header//span[@title]'
        ),
        "HEADER_SUBTITLE": '//header//div[@role="button"]//span[@dir="auto"]/parent::div/following-sibling::div',

        # TARGET 1: WhatsApp replaced data-id with data-testid="conv-msg-{HASH}".
        # All message bubbles (in and out) now have this testid format.
        "MSG_BUBBLES": '//div[starts-with(@data-testid, "conv-msg-")]',

        # TARGET 2: Input box — resilient multi-selector for modern WhatsApp Web Lexical compose box
        "INPUT_BOX": '//footer//div[@contenteditable="true"] | //div[@id="main"]//footer//div[@contenteditable="true"] | //div[@data-testid="conversation-compose-box-input"] | //div[@contenteditable="true"][@data-tab="10"]',

        # Search bar for finding contacts by name
        "SEARCH_BOX": '//input[@aria-label="Search or start a new chat"] | //div[@id="side"]//div[@contenteditable="true"] | //div[@id="side"]//*[@data-tab="3"]',
        # First matching search result
        "SEARCH_RESULT": '//div[@aria-label="Search results."]//div[@data-testid="cell-frame-container"] | //div[@aria-label="Search results."]//*[@role="listitem"]',

        # --- ORIGINAL (COMMENTED OUT) ---
        # "SEND_BTN": '//button[@aria-label="Send"]',
        # --- UPDATED: Includes data-icon send parent button fallback ---
        "SEND_BTN": (
            '//button[@aria-label="Send"]'
            ' | //span[@data-icon="send"]/ancestor::button'
            ' | //button[contains(@aria-label, "Send")]'
        ),
        # --- ORIGINAL (COMMENTED OUT) ---
        # "QUOTE_CONTAINER": './/div[contains(@aria-label, "Quoted Message")]',
        # --- UPDATED: Targets both message-level and footer quote preview elements ---
        "QUOTE_CONTAINER": './/div[contains(@aria-label, "Quoted message") or contains(@aria-label, "Quoted Message")] | .//div[@data-testid="quoted-message"]',
        "QUOTE_CONTAINER_FOOTER": '//footer//div[@aria-label="Quoted message"]',
        "QUOTE_TEXT_FOOTER": '//footer//div[@aria-label="Quoted message"]//span[@data-testid="selectable-text"] | //footer//div[@aria-label="Quoted message"]//span[contains(@class, "quoted-mention")]',
        "QUOTE_AUTHOR_FOOTER": '//footer//div[@aria-label="Quoted message"]//span[@data-testid="author"]',
        "QUOTE_CANCEL_BTN": '//footer//button[@aria-label="Cancel"]',

        # Scroll to bottom button (with incoming message counter)
        "SCROLL_BOTTOM_BTN": (
            '//button[@aria-label="Scroll to bottom"]'
            ' | //button[.//*[local-name()="svg"]/*[local-name()="title" and text()="ic-chevron-down"]]'
        ),

        # Message context options & media actions
        "MEDIA_OPTIONS_BTN": (
            '//button[@aria-label="Open message options"]'
            ' | //div[@role="button"][@aria-label="Open message options"]'
            ' | //span[@data-icon="down-context"]'
        ),
        "VOICE_PLAY_BTN": '//button[@aria-label="Play voice message"]',
        "VOICE_SPEED_BTN": '//button[contains(@aria-label, "playback speed")]',

        # --- ORIGINAL (COMMENTED OUT) ---
        # "SIDEBAR_CHAT_BTN": '//div[@role="button"]//span[@data-icon="chat"]',
        # --- UPDATED: Modern button[@aria-label="Chats"] with legacy icon fallback ---
        "SIDEBAR_CHAT_BTN": (
            '//button[@aria-label="Chats" or @aria-label="Chats "]'
            ' | //div[@role="button"]//span[@data-icon="chat"]'
        ),
        "CONTENT_TEXT": ".//span[contains(@class, 'selectable-text')]",
        "HEADER_CONTAINER": "header",
        "HEADER_STATUS_TEXT": ".//span[@title]",
        "VIEWER_DOWNLOAD_BTN": (
            "//span[@data-icon='ic-download']"
            " | //div[@title='Download']"
            " | //*[@data-testid='media-state-download']"
            " | //button[contains(@aria-label,'Download')]"
            " | //span[@data-icon='download']"
        ),
        "VIEWER_CLOSE_BTN": (
            "//div[@title='Close']"
            " | //span[@data-icon='x-viewer']"
            " | //span[@data-icon='ic-close']"
            " | //span[@data-icon='x']"
            " | //button[contains(@aria-label,'Close')]"
            " | //*[@data-testid='lightbox-close']"
        ),
        "MEDIA_VIEWER_IMG": "//div[contains(@class, 'overlay')]//img | //div[@role='button']//img[contains(@src, 'blob:')]",
        "DOWNLOAD_BTN": "//span[@data-icon='ic-download'] | //div[@title='Download']",
        "MENU_BTN": "//div[@title='Menu'] | //span[@data-icon='menu'] | //span[@data-icon='down']",
        "DOWNLOAD_OPTION": "//div[text()='Download'] | //li//div[text()='Download']",
        "ACTIVE_CHAT": (
            "//div[@id='pane-side']//div[@aria-selected='true'] | "
            "//div[@aria-label='Chat list']//div[@aria-selected='true'] | "
            "//div[@data-testid='cell-frame-container'][ancestor::div[@aria-selected='true'] or @aria-selected='true'] | "
            "//div[@role='listitem' and @aria-selected='true']"
        ),
        "MARK_UNREAD_OPTION": (
            "//span[@data-icon='chat-unread-refreshed']/ancestor::*[@role='button' or @role='menuitem' or self::li] | "
            "//div[@role='application']//*[contains(text(), 'Mark as unread')] | "
            "//ul[@role='menu']//*[contains(text(), 'Mark as unread')] | "
            "//div[contains(text(), 'Mark as unread')] | "
            "//li[contains(text(), 'Mark as unread')] | "
            "//span[contains(text(), 'Mark as unread')] | "
            "//*[@aria-label='Mark as unread']"
        ),

        "REACTION_BTN_GLOBAL": (
            "//button[@aria-label='React'] | "
            "//span[@data-icon='react'] | "
            "//*[local-name()='svg']/*[local-name()='title' and text()='ic-mood']/../.."
        ),
        "REACTION_TRAY_COLLECTION": (
            "//img[@alt='👍'] | "
            "//img[@alt='❤️'] | "
            "//img[@alt='😂'] | "
            "//img[@alt='😮'] | "
            "//img[@alt='😢'] | "
            "//img[@alt='🙏']"
        ),
        "REACTION_TRAY_EMOJI": '//img[@alt="{emoji}"]',

        # --- ORIGINAL (COMMENTED OUT) ---
        # "ATTACH_MENU_BTN": "//*[@title='Attach' or @aria-label='Attach'] | //*[@data-icon='plus' or @data-icon='clip'] | //div[@role='button' and @aria-label='Attach']",
        # --- UPDATED: Prioritizes footer Attach button with fallbacks ---
        "ATTACH_MENU_BTN": (
            "//footer//button[@aria-label='Attach'] | "
            "//*[@title='Attach' or @aria-label='Attach'] | "
            "//*[@data-icon='plus' or @data-icon='clip'] | "
            "//div[@role='button' and @aria-label='Attach']"
        ),
        "ATTACH_INPUT": "//input[@type='file']",
        "SEND_ATTACHMENT_BTN": (
            '//div[@role="button" and starts-with(@aria-label, "Send")] | '
            '//*[local-name()="title" and text()="ic-send-filled"]/ancestor::div[@role="button"] | '
            '//*[@data-icon="send"] | '
            '//div[@role="button" and @aria-label="Send"]'
        )
    }


# --- DYNAMIC MEMORY LOAD ---
try:
    from database import UdoDB

    _db = UdoDB()
    _saved_loc = _db.get_state("current_location", "Unknown")
    Config.CURRENT_LOCATION = _saved_loc
except Exception as e:
    pass