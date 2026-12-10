import hashlib
import json
import os
import re
import time

# --- IMPORT KEYS ---
try:
    from my_keys import ALL_KEYS as _FILE_KEYS
except ImportError:
    _FILE_KEYS = []


def hash_api_key(key: str) -> str:
    return hashlib.sha256(str(key or "").encode("utf-8")).hexdigest()


def mask_api_key(key: str) -> str:
    s = str(key or "").strip()
    if len(s) >= 12:
        return f"{s[:6]}••••••{s[-4:]}"
    if len(s) >= 6:
        return f"{s[:2]}••••{s[-2:]}"
    return "••••••"


def parse_api_keys_input(raw_input):
    """Parses one or more API keys from multiline/comma-separated text or a list."""
    if isinstance(raw_input, (list, tuple)):
        chunks = [str(x or "") for x in raw_input]
    else:
        chunks = [str(raw_input or "")]

    valid = []
    rejected = []
    seen = set()
    ignore_noise = {"all_keys", "gemini_api_keys", "gemini_api_key", "=", "[", "]"}

    for chunk in chunks:
        for raw_tok in re.split(r"[\r\n,;\s]+", chunk):
            tok = raw_tok.strip(" \"'`[](){}")
            if not tok or tok.lower() in ignore_noise or tok.startswith("#"):
                continue
            if tok == "YOUR_GEMINI_API_KEY_HERE" or len(tok) < 10 or any(ord(c) < 33 or ord(c) > 126 for c in tok):
                rejected.append(tok)
                continue
            if tok not in seen:
                seen.add(tok)
                valid.append(tok)

    return valid, rejected


def _collect_base_key_entries():
    entries = []
    seen = set()

    for raw in (_FILE_KEYS or []):
        k = str(raw or "").strip()
        if k and k != "YOUR_GEMINI_API_KEY_HERE" and k not in seen:
            seen.add(k)
            entries.append({"raw_key": k, "source": "my_keys.py", "label": ""})

    env_combined = ",".join(
        part for part in (os.getenv("GEMINI_API_KEYS", ""), os.getenv("GEMINI_API_KEY", "")) if part
    )
    if env_combined:
        env_keys, _ = parse_api_keys_input(env_combined)
        for k in env_keys:
            if k not in seen:
                seen.add(k)
                entries.append({"raw_key": k, "source": "env", "label": ""})

    return entries


ALL_KEYS = [e["raw_key"] for e in _collect_base_key_entries()]


class Config:
    # --- API KEYS (Combined Pool — no more paid/free split) ---
    ALL_KEYS = ALL_KEYS
    GEMINI_API_KEY = ALL_KEYS[0] if ALL_KEYS else None

    @classmethod
    def get_api_key_entries(cls, db=None):
        """Returns active API key entries combining dashboard SQLite keys and env/my_keys.py."""
        if db is None:
            try:
                from database import UdoDB
                db = UdoDB()
            except Exception:
                db = None

        disabled_hashes = db.get_disabled_env_key_hashes() if db else set()
        saved_rows = db.get_api_keys() if db else []
        base_entries = _collect_base_key_entries()

        entries = []
        seen_keys = set()

        # Dashboard-saved keys take precedence for metadata/labels
        for row in saved_rows:
            k = str(row.get("api_key") or "").strip()
            if not k or k in seen_keys:
                continue
            seen_keys.add(k)
            entries.append({
                "id": f"db:{row['id']}",
                "raw_key": k,
                "masked": mask_api_key(k),
                "label": str(row.get("label") or "").strip(),
                "source": "dashboard",
                "created_at": row.get("created_at"),
            })

        # Add active env / my_keys.py keys not already in dashboard and not disabled
        for base in base_entries:
            k = base["raw_key"]
            if k in seen_keys:
                continue
            h = hash_api_key(k)
            if h in disabled_hashes:
                continue
            seen_keys.add(k)
            entries.append({
                "id": f"env:{h[:16]}",
                "raw_key": k,
                "masked": mask_api_key(k),
                "label": base.get("label") or "",
                "source": base["source"],
                "created_at": None,
            })

        return entries

    @classmethod
    def reload_api_keys(cls, db=None):
        """Refreshes Config.ALL_KEYS in-place from SQLite + env/my_keys.py."""
        entries = cls.get_api_key_entries(db=db)
        new_keys = [e["raw_key"] for e in entries]
        cls.ALL_KEYS[:] = new_keys
        cls.GEMINI_API_KEY = cls.ALL_KEYS[0] if cls.ALL_KEYS else None
        return list(cls.ALL_KEYS)

    @classmethod
    def add_api_keys(cls, raw_input, label="", db=None):
        """Parses, persists, and activates one or multiple Gemini API keys."""
        if db is None:
            from database import UdoDB
            db = UdoDB()

        valid_keys, rejected = parse_api_keys_input(raw_input)
        if not valid_keys:
            return {"added": 0, "duplicates": 0, "invalid": len(rejected), "total": len(cls.ALL_KEYS)}

        clean_label = str(label or "").strip()[:40]
        active_set = {e["raw_key"] for e in cls.get_api_key_entries(db=db)}
        disabled_hashes = db.get_disabled_env_key_hashes()
        disabled_changed = False

        to_insert = []
        duplicates = 0
        for idx, k in enumerate(valid_keys):
            if k in active_set:
                duplicates += 1
                continue
            h = hash_api_key(k)
            if h in disabled_hashes:
                disabled_hashes.discard(h)
                disabled_changed = True
            entry_label = clean_label if (clean_label and len(valid_keys) == 1) else (
                f"{clean_label} #{idx + 1}" if clean_label else ""
            )
            to_insert.append((k, entry_label))

        if disabled_changed:
            db.set_disabled_env_key_hashes(disabled_hashes)

        added = 0
        if to_insert:
            res = db.add_api_keys(to_insert)
            added = res.get("added", 0)
            duplicates += res.get("duplicates", 0)

        cls.reload_api_keys(db=db)
        return {
            "added": added,
            "duplicates": duplicates,
            "invalid": len(rejected),
            "total": len(cls.ALL_KEYS),
        }

    @classmethod
    def delete_api_key_entry(cls, entry_id: str, db=None):
        """Deletes a dashboard key or disables an env/my_keys.py key by its public ID."""
        if db is None:
            from database import UdoDB
            db = UdoDB()

        target_id = str(entry_id or "").strip()
        entries = cls.get_api_key_entries(db=db)
        match = next((e for e in entries if e["id"] == target_id), None)
        if not match:
            return False

        raw_key = match["raw_key"]
        if target_id.startswith("db:"):
            try:
                db.delete_api_key(int(target_id.split(":", 1)[1]))
            except Exception:
                db.delete_api_key_by_value(raw_key)
        else:
            db.delete_api_key_by_value(raw_key)

        base_keys = {b["raw_key"] for b in _collect_base_key_entries()}
        if raw_key in base_keys:
            disabled_hashes = db.get_disabled_env_key_hashes()
            disabled_hashes.add(hash_api_key(raw_key))
            db.set_disabled_env_key_hashes(disabled_hashes)

        cls.reload_api_keys(db=db)
        return True

    @classmethod
    def clear_all_api_keys(cls, db=None):
        """Removes all dashboard keys and disables any active env/my_keys.py keys."""
        if db is None:
            from database import UdoDB
            db = UdoDB()

        prev_count = len(cls.get_api_key_entries(db=db))
        db.clear_api_keys()
        base_entries = _collect_base_key_entries()
        if base_entries:
            disabled_hashes = db.get_disabled_env_key_hashes()
            for b in base_entries:
                disabled_hashes.add(hash_api_key(b["raw_key"]))
            db.set_disabled_env_key_hashes(disabled_hashes)

        cls.reload_api_keys(db=db)
        return prev_count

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
    CURRENT_LOCATION_META = {}

    @classmethod
    def reverse_geocode_coords(cls, lat, lon) -> str:
        """Resolves GPS latitude/longitude into a human-friendly real place name via OpenStreetMap Nominatim."""
        try:
            lat_f = float(lat)
            lon_f = float(lon)
        except Exception:
            return ""
        fallback = f"{lat_f:.4f}, {lon_f:.4f}"
        try:
            import requests
            r = requests.get(
                "https://nominatim.openstreetmap.org/reverse",
                params={
                    "format": "jsonv2",
                    "lat": f"{lat_f:.6f}",
                    "lon": f"{lon_f:.6f}",
                    "zoom": "16",
                    "addressdetails": "1",
                },
                headers={
                    "User-Agent": "ProjectBailey-UdoBot/1.0 (https://github.com/daniyung07/autobot-bailey)",
                    "Accept-Language": "en",
                },
                timeout=6.0,
            )
            if not r.ok:
                return fallback
            data = r.json() if r.content else {}
            addr = data.get("address") or {}
            parts = []
            for key in (
                "amenity",
                "building",
                "university",
                "college",
                "neighbourhood",
                "suburb",
                "quarter",
                "village",
                "town",
                "city",
                "county",
                "state",
            ):
                val = str(addr.get(key) or "").strip()
                if val and val.lower() not in [p.lower() for p in parts]:
                    parts.append(val)
                if len(parts) >= 3:
                    break
            if parts:
                return ", ".join(parts)
            display = str(data.get("display_name") or "").strip()
            if display:
                short_parts = [p.strip() for p in display.split(",") if p.strip()][:3]
                if short_parts:
                    return ", ".join(short_parts)
        except Exception:
            pass
        return fallback

    @classmethod
    def set_live_location(cls, label: str = "", lat=None, lon=None, source: str = "manual", db=None) -> dict:
        """Updates Udo's real live location in memory and SQLite (supports GPS coords and manual place names)."""
        clean_label = str(label or "").strip()
        lat_val = None
        lon_val = None
        if lat is not None and lon is not None:
            try:
                lat_val = round(float(lat), 6)
                lon_val = round(float(lon), 6)
            except Exception:
                lat_val = None
                lon_val = None

        if not clean_label and lat_val is not None and lon_val is not None:
            clean_label = cls.reverse_geocode_coords(lat_val, lon_val)

        if not clean_label:
            clean_label = "Unknown"

        now_ts = int(time.time())
        meta = {
            "location": clean_label,
            "lat": lat_val,
            "lon": lon_val,
            "source": str(source or "manual").strip(),
            "updated_at": now_ts,
        }
        cls.CURRENT_LOCATION = clean_label
        cls.CURRENT_LOCATION_META = meta

        try:
            target_db = db
            if target_db is None:
                from database import UdoDB
                target_db = UdoDB()
            target_db.set_state("current_location", clean_label)
            target_db.set_state("current_location_meta", json.dumps(meta))
        except Exception:
            pass

        return cls.get_live_location(db=None)

    @classmethod
    def get_live_location(cls, db=None) -> dict:
        """Returns the current real location and metadata."""
        loc = str(cls.CURRENT_LOCATION or "Unknown").strip() or "Unknown"
        meta = dict(cls.CURRENT_LOCATION_META or {})
        if db is not None and (not meta or loc == "Unknown"):
            try:
                saved = db.get_state("current_location", loc)
                if saved:
                    loc = str(saved).strip()
                    cls.CURRENT_LOCATION = loc
                raw_meta = db.get_state("current_location_meta")
                if raw_meta:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        meta = parsed
                        cls.CURRENT_LOCATION_META = meta
            except Exception:
                pass
        return {
            "location": loc,
            "configured": bool(loc and loc.lower() != "unknown"),
            "lat": meta.get("lat"),
            "lon": meta.get("lon"),
            "source": meta.get("source") or ("manual" if loc.lower() != "unknown" else "unset"),
            "updated_at": meta.get("updated_at") or 0,
        }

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

    # --- HUMAN PACER & MANUAL-TAKEOVER SETTINGS ---
    PACER_MAX_REPLIES_10M = 0         # 0 = Unlimited replies (multi-key API pool handles rotation)
    PACER_MIN_CROSS_CHAT_GAP = 1.8    # Gentle spacing (seconds) between replies to different chats
    OWNER_TAKEOVER_COOLDOWN_SEC = 180 # Seconds to pause bot in a chat after you reply manually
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
    Config.get_live_location(db=_db)
    Config.reload_api_keys(db=_db)
except Exception as e:
    pass

if not Config.ALL_KEYS:
    print("⚠️ WARNING: No Gemini API keys found (add keys via the API Keys tab, GEMINI_API_KEYS env var, or local my_keys.py).")