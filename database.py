#database.py

import sys
try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
except:
    pass

import sqlite3
import os
import re
import time
import hashlib
import hmac
import secrets
from datetime import datetime, timezone, timedelta


class UdoDB:
    _db_initialized = False
    _initialized_paths = set()

    @staticmethod
    def _resolve_default_db_path() -> str:
        explicit = (os.getenv("UDO_DB_PATH") or "").strip()
        if explicit:
            return explicit
        data_dir = (os.getenv("UDO_DATA_DIR") or "").strip()
        if data_dir:
            return os.path.join(data_dir, "udo_brain.db")
        return "udo_brain.db"

    def __init__(self, db_name=None):
        resolved = db_name or self._resolve_default_db_path()
        self.db_name = resolved
        abs_path = os.path.abspath(resolved)
        parent = os.path.dirname(abs_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if abs_path not in UdoDB._initialized_paths:
            self._init_db()
            UdoDB._initialized_paths.add(abs_path)
            UdoDB._db_initialized = True

    # --- ORIGINAL (COMMENTED OUT) ---
    # def _connect(self):
    #     conn = sqlite3.connect(self.db_name, timeout=30.0)
    #     conn.execute("PRAGMA journal_mode=WAL;")
    #     conn.execute("PRAGMA synchronous=NORMAL;")
    #     return conn

    # --- UPDATED: Robust Connection with busy_timeout and retry helper ---
    def _connect(self):
        conn = sqlite3.connect(self.db_name, timeout=30.0, check_same_thread=False)
        try:
            conn.execute("PRAGMA busy_timeout = 30000;")
            conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass
        return conn

    def _execute_with_retry(self, operation, max_retries=5, initial_delay=0.1):
        """Executes a DB operation with retry logic to gracefully handle transient SQLite database locks."""
        import random
        for attempt in range(max_retries):
            try:
                return operation()
            except sqlite3.OperationalError as e:
                if "locked" in str(e).lower() and attempt < max_retries - 1:
                    sleep_time = initial_delay * (2 ** attempt) + random.uniform(0.05, 0.15)
                    time.sleep(sleep_time)
                else:
                    raise

    def _init_db(self):
        """Creates tables if they don't exist."""
        conn = self._connect()
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            c = conn.cursor()

            # 1. Processed Messages (For Deduplication)
            c.execute('''CREATE TABLE IF NOT EXISTS processed_messages (
                            signature TEXT PRIMARY KEY,
                            sender TEXT,
                            timestamp TEXT,
                            processed_at REAL
                        )''')

            # 2. User Facts (Memory)
            c.execute('''CREATE TABLE IF NOT EXISTS user_facts (
                            user_id TEXT,
                            fact TEXT,
                            UNIQUE(user_id, fact)
                        )''')

            # 3. Schedule
            c.execute('''CREATE TABLE IF NOT EXISTS schedule (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            event TEXT,
                            course TEXT,
                            date_str TEXT,
                            time_str TEXT,
                            note TEXT,
                            UNIQUE(event, date_str)
                        )''')

            # 4. Bot State (Mood/Battery Persistence)
            c.execute('''CREATE TABLE IF NOT EXISTS bot_state (
                            key TEXT PRIMARY KEY,
                            value TEXT
                        )''')

            # 5. Known Contacts (Name Learning)
            c.execute('''CREATE TABLE IF NOT EXISTS known_contacts (
                            phone TEXT PRIMARY KEY,
                            name TEXT,
                            gender TEXT
                        )''')

            # 6. Chat Summaries (Long-Term Memory) -- NEW
            c.execute('''CREATE TABLE IF NOT EXISTS chat_summaries (
                            chat_name TEXT PRIMARY KEY,
                            summary TEXT,
                            last_updated REAL
                        )''')

            # 7. Admin Scheduled Messages
            c.execute('''CREATE TABLE IF NOT EXISTS admin_scheduled_messages (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            target_name TEXT,
                            message_text TEXT,
                            scheduled_time REAL,
                            status TEXT DEFAULT 'pending'
                        )''')

            # 8. Dashboard-Managed Gemini API Keys
            c.execute('''CREATE TABLE IF NOT EXISTS gemini_api_keys (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            api_key TEXT UNIQUE NOT NULL,
                            label TEXT DEFAULT '',
                            created_at REAL,
                            user_id INTEGER DEFAULT 0
                        )''')
            # Safe migration for existing databases lacking user_id on gemini_api_keys
            c.execute("PRAGMA table_info(gemini_api_keys)")
            key_cols = {row[1] for row in c.fetchall()}
            if "user_id" not in key_cols:
                c.execute("ALTER TABLE gemini_api_keys ADD COLUMN user_id INTEGER DEFAULT 0")

            # 9. User Accounts (Unique Login Per User)
            c.execute('''CREATE TABLE IF NOT EXISTS users (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            username TEXT UNIQUE NOT NULL,
                            display_name TEXT DEFAULT '',
                            password_hash TEXT NOT NULL,
                            role TEXT DEFAULT 'owner',
                            created_at REAL
                        )''')

            # 10. Persistent Auth Sessions (Bearer Token + Cookie)
            c.execute('''CREATE TABLE IF NOT EXISTS auth_sessions (
                            token_hash TEXT PRIMARY KEY,
                            user_id INTEGER NOT NULL,
                            device_name TEXT DEFAULT '',
                            created_at REAL,
                            last_seen REAL,
                            expires_at REAL
                        )''')

            # 11. Per-User Real Location & Lodge GPS Spot
            c.execute('''CREATE TABLE IF NOT EXISTS user_locations (
                            user_id INTEGER PRIMARY KEY,
                            location TEXT DEFAULT 'Unknown',
                            lat REAL,
                            lon REAL,
                            source TEXT DEFAULT 'unset',
                            updated_at REAL,
                            lodge_lat REAL,
                            lodge_lon REAL
                        )''')

            # 12. Per-User Saved GPS Places (e.g. My Lodge, School, Hilltop, Orba)
            c.execute('''CREATE TABLE IF NOT EXISTS user_saved_places (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            user_id INTEGER NOT NULL,
                            name TEXT NOT NULL,
                            lat REAL NOT NULL,
                            lon REAL NOT NULL,
                            radius_m REAL DEFAULT 220.0,
                            created_at REAL,
                            UNIQUE(user_id, name)
                        )''')

            # 13. Self-Learned Group Engagement (Auto-learns casual vs passive groups)
            c.execute('''CREATE TABLE IF NOT EXISTS group_engagement (
                            group_jid TEXT PRIMARY KEY,
                            group_name TEXT DEFAULT '',
                            owner_msgs INTEGER DEFAULT 0,
                            total_msgs INTEGER DEFAULT 0,
                            last_owner_msg_at REAL DEFAULT 0,
                            last_msg_at REAL DEFAULT 0,
                            manual_mode TEXT DEFAULT 'auto',
                            learned_score REAL DEFAULT 0.0,
                            updated_at REAL
                        )''')

            # 14. Per-User Live Bot Prompt & Behavior Settings
            c.execute('''CREATE TABLE IF NOT EXISTS user_bot_settings (
                            user_id INTEGER PRIMARY KEY,
                            settings_json TEXT NOT NULL,
                            updated_at REAL
                        )''')

            # 15. Cross-Chat Relays (Tracks requests sent to another contact/group so answers report back)
            c.execute('''CREATE TABLE IF NOT EXISTS cross_chat_relays (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            requester_chat TEXT NOT NULL,
                            requester_jid TEXT DEFAULT '',
                            requester_sender TEXT DEFAULT '',
                            target_chat TEXT NOT NULL,
                            target_jid TEXT DEFAULT '',
                            sent_message TEXT NOT NULL,
                            topic_summary TEXT DEFAULT '',
                            status TEXT DEFAULT 'open',
                            created_at REAL,
                            completed_at REAL DEFAULT 0
                        )''')

            # 16. Token Usage Logs (Exact per-call & modality token tracking for Image, Audio/VN & Text)
            c.execute('''CREATE TABLE IF NOT EXISTS token_usage_logs (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            created_at REAL NOT NULL,
                            category TEXT NOT NULL,
                            chat_name TEXT DEFAULT '',
                            sender TEXT DEFAULT '',
                            is_group INTEGER DEFAULT 0,
                            model TEXT DEFAULT '',
                            key_num INTEGER DEFAULT 0,
                            prompt_tokens INTEGER DEFAULT 0,
                            text_tokens INTEGER DEFAULT 0,
                            image_tokens INTEGER DEFAULT 0,
                            audio_tokens INTEGER DEFAULT 0,
                            thoughts_tokens INTEGER DEFAULT 0,
                            output_tokens INTEGER DEFAULT 0,
                            total_tokens INTEGER DEFAULT 0,
                            latency_ms INTEGER DEFAULT 0,
                            media_info TEXT DEFAULT '',
                            content_summary TEXT DEFAULT ''
                        )''')
            try:
                c.execute("ALTER TABLE token_usage_logs ADD COLUMN content_summary TEXT DEFAULT ''")
            except Exception:
                pass
            c.execute('''CREATE INDEX IF NOT EXISTS idx_token_usage_created
                         ON token_usage_logs(created_at DESC)''')

            # 16. Admin Alerts (tracks exact source Group/DM JID, sender, and message ID for direct quote-replies from Admin chat)
            c.execute('''CREATE TABLE IF NOT EXISTS admin_alerts (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            created_at REAL NOT NULL,
                            admin_msg_id TEXT DEFAULT '',
                            source_chat TEXT NOT NULL,
                            source_jid TEXT DEFAULT '',
                            is_group INTEGER DEFAULT 0,
                            sender TEXT DEFAULT '',
                            source_msg_id TEXT DEFAULT '',
                            source_text TEXT DEFAULT '',
                            alert_text TEXT DEFAULT '',
                            replied INTEGER DEFAULT 0,
                            media_file TEXT DEFAULT '',
                            media_type TEXT DEFAULT '',
                            media_msg_id TEXT DEFAULT ''
                        )''')
            for _col_ddl in (
                "ALTER TABLE admin_alerts ADD COLUMN media_file TEXT DEFAULT ''",
                "ALTER TABLE admin_alerts ADD COLUMN media_type TEXT DEFAULT ''",
                "ALTER TABLE admin_alerts ADD COLUMN media_msg_id TEXT DEFAULT ''",
            ):
                try:
                    c.execute(_col_ddl)
                except Exception:
                    pass
            c.execute('''CREATE INDEX IF NOT EXISTS idx_admin_alerts_created
                         ON admin_alerts(created_at DESC)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_admin_alerts_admin_msg
                         ON admin_alerts(admin_msg_id)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_admin_alerts_media_msg
                         ON admin_alerts(media_msg_id)''')

            # 17. Chat Message ID Index (maps historical messages across all chats -> WhatsApp msg_id for far-previous quotes & anti-delete)
            c.execute('''CREATE TABLE IF NOT EXISTS chat_msg_index (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            created_at REAL NOT NULL,
                            msg_id TEXT NOT NULL,
                            chat_name TEXT NOT NULL,
                            chat_jid TEXT DEFAULT '',
                            is_group INTEGER DEFAULT 0,
                            sender TEXT DEFAULT '',
                            text TEXT DEFAULT ''
                        )''')
            c.execute('''CREATE UNIQUE INDEX IF NOT EXISTS idx_chat_msg_unique_id
                         ON chat_msg_index(msg_id)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_chat_msg_chat_time
                         ON chat_msg_index(chat_name, created_at DESC)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_chat_msg_jid_time
                         ON chat_msg_index(chat_jid, created_at DESC)''')

            # 18. Per-Contact Rules & Overrides (Dashboard Contacts & Memory tab)
            c.execute('''CREATE TABLE IF NOT EXISTS contact_rules (
                            contact_key TEXT PRIMARY KEY,
                            display_name TEXT NOT NULL,
                            jid TEXT DEFAULT '',
                            phone TEXT DEFAULT '',
                            mode TEXT DEFAULT 'auto',
                            no_pidgin INTEGER DEFAULT 0,
                            relationship TEXT DEFAULT '',
                            custom_rule TEXT DEFAULT '',
                            updated_at REAL NOT NULL
                        )''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_contact_rules_jid
                         ON contact_rules(jid)''')

            # 19. WhatsApp Status Saver & Stealth Viewer
            c.execute('''CREATE TABLE IF NOT EXISTS whatsapp_statuses (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            msg_id TEXT UNIQUE NOT NULL,
                            sender_jid TEXT DEFAULT '',
                            raw_participant TEXT DEFAULT '',
                            sender_phone TEXT DEFAULT '',
                            sender_name TEXT DEFAULT '',
                            media_type TEXT DEFAULT 'text',
                            caption TEXT DEFAULT '',
                            bg_color TEXT DEFAULT '',
                            file_path TEXT DEFAULT '',
                            mime_type TEXT DEFAULT '',
                            file_size INTEGER DEFAULT 0,
                            duration_sec INTEGER DEFAULT 0,
                            viewed_by_bot INTEGER DEFAULT 0,
                            forwarded_admin INTEGER DEFAULT 0,
                            status_ts REAL NOT NULL,
                            created_at REAL NOT NULL
                        )''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_whatsapp_statuses_ts
                         ON whatsapp_statuses(status_ts DESC, id DESC)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_whatsapp_statuses_type
                         ON whatsapp_statuses(media_type, status_ts DESC)''')

            # 20. Autonomous Bot Replies Feed (tracks ONLY replies sent by Udo — never owner manual texts)
            c.execute('''CREATE TABLE IF NOT EXISTS bot_replies (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            created_at REAL NOT NULL,
                            chat_name TEXT NOT NULL,
                            chat_jid TEXT DEFAULT '',
                            is_group INTEGER DEFAULT 0,
                            sender TEXT DEFAULT '',
                            incoming_msg_id TEXT DEFAULT '',
                            incoming_text TEXT DEFAULT '',
                            reply_text TEXT NOT NULL,
                            reply_kind TEXT DEFAULT 'text',
                            followed_up INTEGER DEFAULT 0,
                            followup_text TEXT DEFAULT '',
                            followed_up_at REAL DEFAULT 0,
                            sent_msg_id TEXT DEFAULT '',
                            status TEXT DEFAULT '',
                            reply_reason TEXT DEFAULT '',
                            quote_text TEXT DEFAULT ''
                        )''')
            for col_name, col_def in (
                ("sent_msg_id", "TEXT DEFAULT ''"),
                ("status", "TEXT DEFAULT ''"),
                ("reply_reason", "TEXT DEFAULT ''"),
                ("quote_text", "TEXT DEFAULT ''"),
            ):
                try:
                    c.execute(f"ALTER TABLE bot_replies ADD COLUMN {col_name} {col_def}")
                except Exception:
                    pass
            c.execute('''CREATE INDEX IF NOT EXISTS idx_bot_replies_created
                         ON bot_replies(created_at DESC, id DESC)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_bot_replies_scope
                         ON bot_replies(is_group, created_at DESC)''')

            # 21. Auto Commitment & Promise Tracker
            c.execute('''CREATE TABLE IF NOT EXISTS commitments (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            created_at REAL NOT NULL,
                            chat_name TEXT NOT NULL,
                            chat_jid TEXT DEFAULT '',
                            is_group INTEGER DEFAULT 0,
                            counterparty TEXT DEFAULT '',
                            source TEXT DEFAULT 'owner_manual',
                            promise_text TEXT NOT NULL,
                            raw_message TEXT DEFAULT '',
                            due_at REAL DEFAULT 0,
                            due_label TEXT DEFAULT '',
                            status TEXT DEFAULT 'open',
                            reminded_at REAL DEFAULT 0,
                            completed_at REAL DEFAULT 0
                        )''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_commitments_status_due
                         ON commitments(status, due_at ASC, id DESC)''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_commitments_chat_created
                         ON commitments(chat_name, created_at DESC)''')

            # 22. Admin-Enrolled Known Faces (Option 1 thumbnail + Option 2a SFace 128-dim embedding)
            c.execute('''CREATE TABLE IF NOT EXISTS known_faces (
                            id INTEGER PRIMARY KEY AUTOINCREMENT,
                            name TEXT NOT NULL,
                            norm_name TEXT NOT NULL,
                            image_path TEXT DEFAULT '',
                            embedding_json TEXT DEFAULT '',
                            source TEXT DEFAULT 'admin',
                            created_at REAL NOT NULL
                        )''')
            c.execute('''CREATE INDEX IF NOT EXISTS idx_known_faces_norm_name
                         ON known_faces(norm_name, created_at DESC)''')

            # One-time migration: retire temporary WhatsApp media token usage cards by default
            # (full token logs & `udo tokens` PDF stay active; owner can still re-enable in Settings)
            try:
                c.execute("SELECT value FROM bot_state WHERE key = ?", ("migration_retire_media_token_cards_v1",))
                if not c.fetchone():
                    import json as _json
                    c.execute("SELECT user_id, settings_json FROM user_bot_settings")
                    for _uid, _sjson in c.fetchall():
                        try:
                            _obj = _json.loads(_sjson or "{}")
                            if isinstance(_obj, dict) and _obj.get("media_token_cards_enabled") is not False:
                                _obj["media_token_cards_enabled"] = False
                                c.execute(
                                    "UPDATE user_bot_settings SET settings_json = ?, updated_at = ? WHERE user_id = ?",
                                    (_json.dumps(_obj, ensure_ascii=False), time.time(), _uid),
                                )
                        except Exception:
                            pass
                    c.execute(
                        "INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, ?)",
                        ("migration_retire_media_token_cards_v1", "1"),
                    )
            except Exception:
                pass

            conn.commit()
        finally:
            conn.close()
        print(f"   💾 Database Initialized ({self.db_name})")

    # --- STATE MANAGEMENT ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def get_state(self, key, default=None):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("SELECT value FROM bot_state WHERE key = ?", (key,))
    #     row = c.fetchone()
    #     conn.close()
    #     return row[0] if row else default
    # 
    # def set_state(self, key, value):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, ?)", (str(key), str(value)))
    #     conn.commit()
    #     conn.close()

    # --- UPDATED: Safe Retry State Management ---
    def get_state(self, key, default=None):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT value FROM bot_state WHERE key = ?", (key,))
                row = c.fetchone()
                return row[0] if row else default
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return default

    def set_state(self, key, value):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT OR REPLACE INTO bot_state (key, value) VALUES (?, ?)", (str(key), str(value)))
                conn.commit()
                return True
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- CONTACT MANAGEMENT ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def get_contact(self, phone):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("SELECT name, gender FROM known_contacts WHERE phone = ?", (phone,))
    #     row = c.fetchone()
    #     conn.close()
    #     return row if row else (None, None)
    # 
    # def save_contact(self, phone, name, gender="Unknown"):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("INSERT OR REPLACE INTO known_contacts (phone, name, gender) VALUES (?, ?, ?)", (phone, name, gender))
    #     conn.commit()
    #     conn.close()
    #     return True

    # --- UPDATED: Safe Retry Contact Management ---
    def get_contact(self, phone):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT name, gender FROM known_contacts WHERE phone = ?", (phone,))
                row = c.fetchone()
                return row if row else (None, None)
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return (None, None)

    def save_contact(self, phone, name, gender="Unknown"):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT OR REPLACE INTO known_contacts (phone, name, gender) VALUES (?, ?, ?)", (phone, name, gender))
                conn.commit()
                return True
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- DEDUPLICATION LOGIC ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def is_message_processed(self, sender, timestamp, text_snippet):
    #     clean_text = text_snippet[:50].replace("|", "")
    #     signature = f"{sender}|{timestamp}|{clean_text}"
    # 
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("SELECT 1 FROM processed_messages WHERE signature = ?", (signature,))
    #     result = c.fetchone()
    #     conn.close()
    #     return result is not None
    # 
    # def mark_message_processed(self, sender, timestamp, text_snippet):
    #     clean_text = text_snippet[:50].replace("|", "")
    #     signature = f"{sender}|{timestamp}|{clean_text}"
    # 
    #     try:
    #         conn = self._connect()
    #         c = conn.cursor()
    #         c.execute("INSERT INTO processed_messages (signature, sender, timestamp, processed_at) VALUES (?, ?, ?, ?)",
    #                   (signature, sender, timestamp, time.time()))
    #         conn.commit()
    #         conn.close()
    #         return True
    #     except sqlite3.IntegrityError:
    #         return False

    # --- UPDATED: Lock-Resistant Message Deduplication ---
    def is_message_processed(self, sender, timestamp, text_snippet):
        clean_text = text_snippet[:50].replace("|", "")
        signature = f"{sender}|{timestamp}|{clean_text}"

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT 1 FROM processed_messages WHERE signature = ?", (signature,))
                result = c.fetchone()
                return result is not None
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def mark_message_processed(self, sender, timestamp, text_snippet):
        clean_text = text_snippet[:50].replace("|", "")
        signature = f"{sender}|{timestamp}|{clean_text}"

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT INTO processed_messages (signature, sender, timestamp, processed_at) VALUES (?, ?, ?, ?)",
                          (signature, sender, timestamp, time.time()))
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- MEMORY LOGIC ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def add_fact(self, user, fact):
    #     clean_user = ''.join(e for e in user if e.isalnum()).lower()
    #     try:
    #         conn = self._connect()
    #         c = conn.cursor()
    #         c.execute("INSERT INTO user_facts (user_id, fact) VALUES (?, ?)", (clean_user, fact))
    #         conn.commit()
    #         conn.close()
    #         return True
    #     except sqlite3.IntegrityError:
    #         return False
    #
    # def get_facts(self, user):
    #     clean_user = ''.join(e for e in user if e.isalnum()).lower()
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("SELECT fact FROM user_facts WHERE user_id = ?", (clean_user,))
    #     rows = c.fetchall()
    #     conn.close()
    #     if not rows:
    #         return ""
    #     facts_list = [r[0] for r in rows]
    #     return f"*** BACKGROUND CONTEXT FOR {user} ***\n" + "\n".join([f"- {f}" for f in facts_list])

    # --- UPDATED: Safe Retry Memory Logic ---
    def add_fact(self, user, fact):
        clean_user = ''.join(e for e in user if e.isalnum()).lower()
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT INTO user_facts (user_id, fact) VALUES (?, ?)", (clean_user, fact))
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def get_facts(self, user):
        clean_user = ''.join(e for e in user if e.isalnum()).lower()
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT fact FROM user_facts WHERE user_id = ?", (clean_user,))
                rows = c.fetchall()
                if not rows:
                    return ""
                facts_list = [r[0] for r in rows]
                return f"*** BACKGROUND CONTEXT FOR {user} ***\n" + "\n".join([f"- {f}" for f in facts_list])
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return ""

    def get_facts_list(self, user: str):
        clean_user = ''.join(e for e in str(user or '') if e.isalnum()).lower()
        if not clean_user:
            return []

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT fact FROM user_facts WHERE user_id = ? ORDER BY rowid DESC", (clean_user,))
                return [r[0] for r in c.fetchall() if r and r[0]]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def delete_fact(self, user: str, fact: str) -> bool:
        clean_user = ''.join(e for e in str(user or '') if e.isalnum()).lower()
        clean_fact = str(fact or '').strip()
        if not clean_user or not clean_fact:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM user_facts WHERE user_id = ? AND fact = ?", (clean_user, clean_fact))
                deleted = c.rowcount > 0
                conn.commit()
                return deleted
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def list_all_facts_grouped(self) -> dict:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT user_id, fact FROM user_facts ORDER BY rowid DESC")
                grouped = {}
                for uid, fact in c.fetchall():
                    if not uid or not fact:
                        continue
                    grouped.setdefault(str(uid), []).append(str(fact))
                return grouped
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {}

    # --- SCHEDULE LOGIC ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def add_event(self, event, course, date_str, time_str, note):
    #     try:
    #         conn = self._connect()
    #         c = conn.cursor()
    #         c.execute("INSERT INTO schedule (event, course, date_str, time_str, note) VALUES (?, ?, ?, ?, ?)",
    #                   (event, course, date_str, time_str, note))
    #         conn.commit()
    #         conn.close()
    #         return True
    #     except sqlite3.IntegrityError:
    #         return False
    #
    # def get_upcoming_events(self):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("SELECT date_str, time_str, course, event, note FROM schedule ORDER BY id DESC LIMIT 10")
    #     rows = c.fetchall()
    #     conn.close()
    #     if not rows:
    #         return "No upcoming events found."
    #     text = "*** 📅 UPCOMING SCHEDULE ***\n"
    #     for r in rows:
    #         text += f"- {r[0]} @ {r[1]} | {r[2]}: {r[3]} ({r[4]})\n"
    #     return text

    # --- UPDATED: Safe Retry Schedule Logic ---
    def add_event(self, event, course, date_str, time_str, note):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT INTO schedule (event, course, date_str, time_str, note) VALUES (?, ?, ?, ?, ?)",
                          (event, course, date_str, time_str, note))
                conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def get_upcoming_events(self):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT date_str, time_str, course, event, note FROM schedule ORDER BY id DESC LIMIT 10")
                rows = c.fetchall()
                if not rows:
                    return "No upcoming events found."
                text = "*** 📅 UPCOMING SCHEDULE ***\n"
                for r in rows:
                    text += f"- {r[0]} @ {r[1]} | {r[2]}: {r[3]} ({r[4]})\n"
                return text
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return "No upcoming events found."

    def get_all_schedule_events(self):
        """Thread-safe and lock-resistant retrieval of all events for background schedule checking."""
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT id, event, course, date_str, time_str, note FROM schedule")
                return c.fetchall()
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    # --- CHAT SUMMARY LOGIC (NEW) ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def get_chat_summary(self, chat_name):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("SELECT summary, last_updated FROM chat_summaries WHERE chat_name = ?", (chat_name,))
    #     row = c.fetchone()
    #     conn.close()
    #     return row if row else (None, 0)
    #
    # def save_chat_summary(self, chat_name, summary):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("INSERT OR REPLACE INTO chat_summaries (chat_name, summary, last_updated) VALUES (?, ?, ?)",
    #               (chat_name, summary, time.time()))
    #     conn.commit()
    #     conn.close()

    # --- UPDATED: Safe Retry Chat Summary Logic ---
    def get_chat_summary(self, chat_name):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT summary, last_updated FROM chat_summaries WHERE chat_name = ?", (chat_name,))
                row = c.fetchone()
                return row if row else (None, 0)
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return (None, 0)

    def save_chat_summary(self, chat_name, summary):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT OR REPLACE INTO chat_summaries (chat_name, summary, last_updated) VALUES (?, ?, ?)",
                          (chat_name, summary, time.time()))
                conn.commit()
                return True
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- ADMIN SCHEDULED MESSAGES ---
    # --- ORIGINAL (COMMENTED OUT) ---
    # def add_scheduled_message(self, target_name, message_text, scheduled_time):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("INSERT INTO admin_scheduled_messages (target_name, message_text, scheduled_time) VALUES (?, ?, ?)",
    #               (target_name, message_text, scheduled_time))
    #     conn.commit()
    #     conn.close()
    #
    # def get_due_scheduled_messages(self):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     current_time = time.time()
    #     c.execute("SELECT id, target_name, message_text FROM admin_scheduled_messages WHERE status = 'pending' AND scheduled_time <= ?", (current_time,))
    #     rows = c.fetchall()
    #     conn.close()
    #     return rows
    #
    # def mark_scheduled_message_sent(self, msg_id):
    #     conn = self._connect()
    #     c = conn.cursor()
    #     c.execute("UPDATE admin_scheduled_messages SET status = 'sent' WHERE id = ?", (msg_id,))
    #     conn.commit()
    #     conn.close()

    # --- UPDATED: Safe Retry Scheduled Messages Logic ---
    def add_scheduled_message(self, target_name, message_text, scheduled_time):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("INSERT INTO admin_scheduled_messages (target_name, message_text, scheduled_time) VALUES (?, ?, ?)",
                          (target_name, message_text, scheduled_time))
                conn.commit()
                return True
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def get_due_scheduled_messages(self):
        current_time = time.time()
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT id, target_name, message_text FROM admin_scheduled_messages WHERE status = 'pending' AND scheduled_time <= ?", (current_time,))
                return c.fetchall()
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def mark_scheduled_message_sent(self, msg_id):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("UPDATE admin_scheduled_messages SET status = 'sent' WHERE id = ?", (msg_id,))
                conn.commit()
                return True
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- GEMINI API KEY MANAGEMENT ---
    def get_api_keys(self, user_id=None):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if user_id is not None:
                    c.execute(
                        "SELECT id, api_key, label, created_at, user_id FROM gemini_api_keys WHERE user_id = ? OR user_id = 0 ORDER BY id ASC",
                        (int(user_id),),
                    )
                else:
                    c.execute("SELECT id, api_key, label, created_at, user_id FROM gemini_api_keys ORDER BY id ASC")
                rows = c.fetchall()
                return [
                    {"id": r[0], "api_key": r[1], "label": r[2] or "", "created_at": r[3], "user_id": r[4] or 0}
                    for r in rows
                ]
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def add_api_keys(self, entries, user_id=0):
        """Inserts a list of (api_key, label) tuples. Returns {'added': int, 'duplicates': int}."""
        now = time.time()
        uid = int(user_id or 0)
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                added = 0
                duplicates = 0
                for api_key, label in entries:
                    c.execute(
                        "INSERT OR IGNORE INTO gemini_api_keys (api_key, label, created_at, user_id) VALUES (?, ?, ?, ?)",
                        (api_key, label or "", now, uid),
                    )
                    if c.rowcount > 0:
                        added += 1
                    else:
                        duplicates += 1
                conn.commit()
                return {"added": added, "duplicates": duplicates}
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return {"added": 0, "duplicates": 0}

    def delete_api_key(self, key_id, user_id=None):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if user_id is not None:
                    c.execute(
                        "DELETE FROM gemini_api_keys WHERE id = ? AND (user_id = ? OR user_id = 0)",
                        (int(key_id), int(user_id)),
                    )
                else:
                    c.execute("DELETE FROM gemini_api_keys WHERE id = ?", (int(key_id),))
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def delete_api_key_by_value(self, api_key, user_id=None):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if user_id is not None:
                    c.execute(
                        "DELETE FROM gemini_api_keys WHERE api_key = ? AND (user_id = ? OR user_id = 0)",
                        (str(api_key), int(user_id)),
                    )
                else:
                    c.execute("DELETE FROM gemini_api_keys WHERE api_key = ?", (str(api_key),))
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def clear_api_keys(self, user_id=None):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if user_id is not None:
                    c.execute("DELETE FROM gemini_api_keys WHERE user_id = ? OR user_id = 0", (int(user_id),))
                else:
                    c.execute("DELETE FROM gemini_api_keys")
                deleted = c.rowcount
                conn.commit()
                return max(0, deleted)
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return 0

    def get_disabled_env_key_hashes(self):
        import json
        raw = self.get_state("disabled_env_api_key_hashes", "[]")
        try:
            data = json.loads(raw)
            if isinstance(data, list):
                return set(str(x) for x in data if x)
        except Exception:
            pass
        return set()

    def set_disabled_env_key_hashes(self, hashes):
        import json
        return self.set_state("disabled_env_api_key_hashes", json.dumps(sorted(set(hashes))))

    # --- USER ACCOUNTS & AUTH SESSIONS (UNIQUE PER-USER DATA) ---
    @staticmethod
    def _hash_password(password: str, salt_hex: str = "") -> str:
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return f"pbkdf2_sha256$200000${salt.hex()}${dk.hex()}"

    @staticmethod
    def _verify_password(password: str, stored_hash: str) -> bool:
        try:
            parts = str(stored_hash or "").split("$")
            if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
                return False
            iters = int(parts[1])
            salt = bytes.fromhex(parts[2])
            expected = bytes.fromhex(parts[3])
            actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters)
            return hmac.compare_digest(actual, expected)
        except Exception:
            return False

    @staticmethod
    def _hash_token(raw_token: str) -> str:
        return hashlib.sha256(str(raw_token or "").encode("utf-8")).hexdigest()

    def count_users(self) -> int:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM users")
                row = c.fetchone()
                return int(row[0] if row else 0)
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return 0

    def get_owner_user(self):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT id, username, display_name, role, created_at FROM users WHERE role = 'owner' ORDER BY id ASC LIMIT 1")
                row = c.fetchone()
                if not row:
                    c.execute("SELECT id, username, display_name, role, created_at FROM users ORDER BY id ASC LIMIT 1")
                    row = c.fetchone()
                if not row:
                    return None
                return {"id": row[0], "username": row[1], "display_name": row[2] or row[1], "role": row[3] or "owner", "created_at": row[4]}
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def create_user(self, username: str, password: str, display_name: str = ""):
        clean_user = str(username or "").strip().lower()
        clean_display = str(display_name or "").strip() or str(username or "").strip()
        if not clean_user or len(clean_user) < 3 or len(clean_user) > 40:
            return None, "Username must be 3 to 40 characters."
        import re as _re
        if not _re.match(r"^[a-z0-9._@-]+$", clean_user):
            return None, "Username can only contain letters, numbers, and . _ @ -"
        if not password or len(password) < 6:
            return None, "Password must be at least 6 characters."

        pw_hash = self._hash_password(password)
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM users")
                existing_count = int((c.fetchone() or [0])[0])
                role = "owner" if existing_count == 0 else "user"
                c.execute(
                    "INSERT INTO users (username, display_name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?)",
                    (clean_user, clean_display, pw_hash, role, now),
                )
                uid = c.lastrowid
                # If first owner account, adopt any pre-existing legacy state/keys cleanly
                if role == "owner":
                    c.execute("UPDATE gemini_api_keys SET user_id = ? WHERE user_id = 0", (uid,))
                    c.execute("SELECT value FROM bot_state WHERE key = 'current_location'")
                    loc_row = c.fetchone()
                    legacy_loc = (loc_row[0] if loc_row and loc_row[0] else "Unknown")
                    c.execute(
                        "INSERT OR IGNORE INTO user_locations (user_id, location, source, updated_at) VALUES (?, ?, ?, ?)",
                        (uid, legacy_loc, "manual" if legacy_loc.lower() != "unknown" else "unset", now),
                    )
                else:
                    c.execute(
                        "INSERT OR IGNORE INTO user_locations (user_id, location, source, updated_at) VALUES (?, 'Unknown', 'unset', ?)",
                        (uid, now),
                    )
                conn.commit()
                return {
                    "id": uid,
                    "username": clean_user,
                    "display_name": clean_display,
                    "role": role,
                    "created_at": now,
                }, None
            except sqlite3.IntegrityError:
                return None, "That username is already taken."
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception as exc:
            return None, f"Could not create account: {exc}"

    def authenticate_user(self, username: str, password: str):
        clean_user = str(username or "").strip().lower()
        if not clean_user or not password:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "SELECT id, username, display_name, password_hash, role, created_at FROM users WHERE username = ?",
                    (clean_user,),
                )
                row = c.fetchone()
                if not row:
                    return None
                if not self._verify_password(password, row[3]):
                    return None
                return {
                    "id": row[0],
                    "username": row[1],
                    "display_name": row[2] or row[1],
                    "role": row[4] or "user",
                    "created_at": row[5],
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def create_session(self, user_id: int, device_name: str = "", ttl_days: int = 90) -> str:
        raw_token = secrets.token_urlsafe(32)
        tok_hash = self._hash_token(raw_token)
        now = time.time()
        exp = now + max(1, int(ttl_days)) * 86400

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now,))
                c.execute(
                    "INSERT INTO auth_sessions (token_hash, user_id, device_name, created_at, last_seen, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (tok_hash, int(user_id), str(device_name or "")[:80], now, now, exp),
                )
                conn.commit()
            finally:
                conn.close()

        self._execute_with_retry(op)
        return raw_token

    def get_session_user(self, raw_token: str):
        if not raw_token:
            return None
        tok_hash = self._hash_token(raw_token)
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT u.id, u.username, u.display_name, u.role, u.created_at, s.expires_at
                    FROM auth_sessions s
                    JOIN users u ON u.id = s.user_id
                    WHERE s.token_hash = ?
                    """,
                    (tok_hash,),
                )
                row = c.fetchone()
                if not row:
                    return None
                if float(row[5] or 0) < now:
                    c.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (tok_hash,))
                    conn.commit()
                    return None
                c.execute("UPDATE auth_sessions SET last_seen = ? WHERE token_hash = ?", (now, tok_hash))
                conn.commit()
                return {
                    "id": row[0],
                    "username": row[1],
                    "display_name": row[2] or row[1],
                    "role": row[3] or "user",
                    "created_at": row[4],
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def update_user_display_name(self, user_id: int, display_name: str):
        clean_display = " ".join(str(display_name or "").strip().split())
        if not clean_display:
            return None, "Display name cannot be empty."
        if len(clean_display) > 40:
            return None, "Display name must be 40 characters or fewer."

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("UPDATE users SET display_name = ? WHERE id = ?", (clean_display, int(user_id)))
                conn.commit()
                c.execute(
                    "SELECT id, username, display_name, role, created_at FROM users WHERE id = ?",
                    (int(user_id),),
                )
                row = c.fetchone()
                if not row:
                    return None, "User not found."
                return {
                    "id": row[0],
                    "username": row[1],
                    "display_name": row[2] or row[1],
                    "role": row[3] or "user",
                    "created_at": row[4],
                }, None
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception as exc:
            return None, f"Could not update display name: {exc}"

    def delete_session(self, raw_token: str) -> bool:
        if not raw_token:
            return False
        tok_hash = self._hash_token(raw_token)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (tok_hash,))
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- PER-USER LOCATION & SAVED GPS PLACES ---
    def get_user_location(self, user_id: int) -> dict:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "SELECT location, lat, lon, source, updated_at, lodge_lat, lodge_lon FROM user_locations WHERE user_id = ?",
                    (int(user_id),),
                )
                row = c.fetchone()
                if not row:
                    return {
                        "location": "Unknown",
                        "lat": None,
                        "lon": None,
                        "source": "unset",
                        "updated_at": 0,
                        "lodge_lat": None,
                        "lodge_lon": None,
                    }
                return {
                    "location": row[0] or "Unknown",
                    "lat": row[1],
                    "lon": row[2],
                    "source": row[3] or "unset",
                    "updated_at": int(row[4] or 0),
                    "lodge_lat": row[5],
                    "lodge_lon": row[6],
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {
                "location": "Unknown",
                "lat": None,
                "lon": None,
                "source": "unset",
                "updated_at": 0,
                "lodge_lat": None,
                "lodge_lon": None,
            }

    def set_user_location(self, user_id: int, location: str, lat=None, lon=None, source: str = "manual"):
        now = int(time.time())
        uid = int(user_id)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO user_locations (user_id, location, lat, lon, source, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        location = excluded.location,
                        lat = excluded.lat,
                        lon = excluded.lon,
                        source = excluded.source,
                        updated_at = excluded.updated_at
                    """,
                    (uid, location, lat, lon, source, now),
                )
                conn.commit()
            finally:
                conn.close()

        self._execute_with_retry(op)
        return self.get_user_location(uid)

    def set_user_lodge_coords(self, user_id: int, lat: float, lon: float):
        now = int(time.time())
        uid = int(user_id)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO user_locations (user_id, location, lat, lon, source, updated_at, lodge_lat, lodge_lon)
                    VALUES (?, 'my lodge', ?, ?, 'gps', ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        location = 'my lodge',
                        lat = excluded.lat,
                        lon = excluded.lon,
                        source = 'gps',
                        updated_at = excluded.updated_at,
                        lodge_lat = excluded.lodge_lat,
                        lodge_lon = excluded.lodge_lon
                    """,
                    (uid, lat, lon, now, lat, lon),
                )
                c.execute(
                    """
                    INSERT INTO user_saved_places (user_id, name, lat, lon, radius_m, created_at)
                    VALUES (?, 'my lodge', ?, ?, 160.0, ?)
                    ON CONFLICT(user_id, name) DO UPDATE SET
                        lat = excluded.lat,
                        lon = excluded.lon,
                        radius_m = excluded.radius_m,
                        created_at = excluded.created_at
                    """,
                    (uid, lat, lon, now),
                )
                conn.commit()
            finally:
                conn.close()

        self._execute_with_retry(op)
        return self.get_user_location(uid)

    def clear_user_lodge_coords(self, user_id: int) -> None:
        uid = int(user_id)
        owner = self.get_owner_user()
        is_owner = (owner is None) or (int(owner["id"]) == uid)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "UPDATE user_locations SET lodge_lat = NULL, lodge_lon = NULL WHERE user_id = ?",
                    (uid,),
                )
                c.execute(
                    "DELETE FROM user_saved_places WHERE user_id = ? AND lower(name) IN ('my lodge', 'lodge', 'hostel')",
                    (uid,),
                )
                if is_owner:
                    c.execute("DELETE FROM bot_state WHERE key = 'lodge_gps_coords'")
                conn.commit()
            finally:
                conn.close()

        try:
            self._execute_with_retry(op)
        except Exception:
            pass

    def list_user_places(self, user_id: int) -> list:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "SELECT id, name, lat, lon, radius_m, created_at FROM user_saved_places WHERE user_id = ? ORDER BY id ASC",
                    (int(user_id),),
                )
                return [
                    {
                        "id": r[0],
                        "name": r[1],
                        "lat": r[2],
                        "lon": r[3],
                        "radius_m": r[4],
                        "created_at": r[5],
                    }
                    for r in c.fetchall()
                ]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def upsert_user_place(self, user_id: int, name: str, lat: float, lon: float, radius_m: float = 220.0) -> dict:
        now = time.time()
        uid = int(user_id)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO user_saved_places (user_id, name, lat, lon, radius_m, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, name) DO UPDATE SET
                        lat = excluded.lat,
                        lon = excluded.lon,
                        radius_m = excluded.radius_m,
                        created_at = excluded.created_at
                    """,
                    (uid, name, float(lat), float(lon), float(radius_m), now),
                )
                conn.commit()
            finally:
                conn.close()

        self._execute_with_retry(op)
        places = self.list_user_places(uid)
        return next((p for p in places if p["name"] == name), {"name": name, "lat": lat, "lon": lon, "radius_m": radius_m})

    def delete_user_place(self, user_id: int, place_id: int) -> bool:
        uid = int(user_id)
        owner = self.get_owner_user()
        is_owner = (owner is None) or (int(owner["id"]) == uid)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "SELECT name FROM user_saved_places WHERE id = ? AND user_id = ?",
                    (int(place_id), uid),
                )
                row = c.fetchone()
                if not row:
                    return False
                deleted_name = str(row[0] or "").strip().lower()
                c.execute(
                    "DELETE FROM user_saved_places WHERE id = ? AND user_id = ?",
                    (int(place_id), uid),
                )
                if deleted_name in ("my lodge", "lodge", "hostel"):
                    c.execute(
                        "UPDATE user_locations SET lodge_lat = NULL, lodge_lon = NULL WHERE user_id = ?",
                        (uid,),
                    )
                    if is_owner:
                        c.execute("DELETE FROM bot_state WHERE key = 'lodge_gps_coords'")
                conn.commit()
                return True
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- SELF-LEARNED GROUP ENGAGEMENT ---
    @staticmethod
    def _compute_group_score(owner_msgs: int, total_msgs: int, last_owner_msg_at: float, now: float = None) -> float:
        """
        Computes a 0.0..1.0 casual engagement score for a group based purely on
        whether and how recently the owner actually participates in it.
        """
        if owner_msgs <= 0:
            return 0.0
        now_ts = float(now if now is not None else time.time())
        ratio = owner_msgs / max(float(total_msgs or owner_msgs), 1.0)
        ratio_score = min(1.0, ratio * 5.0)       # >= 20% participation -> 1.0
        volume_score = min(1.0, owner_msgs / 3.0) # 1 msg -> 0.33, 3+ msgs -> 1.0
        base = (0.55 * volume_score) + (0.45 * ratio_score)

        age_sec = max(0.0, now_ts - float(last_owner_msg_at or 0.0))
        if last_owner_msg_at and age_sec <= 1800:         # Chatted in last 30m (warm!)
            recency = 0.40
        elif last_owner_msg_at and age_sec <= 86400:      # Chatted in last 24h
            recency = 0.25
        elif last_owner_msg_at and age_sec <= 14 * 86400: # Chatted in last 14d
            recency = 0.12
        else:
            recency = 0.0
        return round(min(1.0, max(0.0, base + recency)), 3)

    def record_group_activity(self, group_jid: str, group_name: str = "", is_owner: bool = False, ts: float = None) -> dict:
        gjid = str(group_jid or "").strip()
        gname = str(group_name or "").strip()
        if not gjid and not gname:
            return {}
        key = gjid or f"name:{gname.lower()}"
        now = time.time()
        event_ts = float(ts if ts is not None else now)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, manual_mode
                    FROM group_engagement WHERE group_jid = ?
                    """,
                    (key,),
                )
                row = c.fetchone()
                if row:
                    cur_name = gname or row[0] or key
                    owner_msgs = int(row[1] or 0) + (1 if is_owner else 0)
                    total_msgs = int(row[2] or 0) + 1
                    last_owner = max(float(row[3] or 0.0), event_ts) if is_owner else float(row[3] or 0.0)
                    last_msg = max(float(row[4] or 0.0), event_ts)
                    manual_mode = row[5] or "auto"
                else:
                    cur_name = gname or key
                    owner_msgs = 1 if is_owner else 0
                    total_msgs = 1
                    last_owner = event_ts if is_owner else 0.0
                    last_msg = event_ts
                    manual_mode = "auto"

                score = self._compute_group_score(owner_msgs, total_msgs, last_owner, now=now)
                c.execute(
                    """
                    INSERT INTO group_engagement
                        (group_jid, group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, manual_mode, learned_score, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(group_jid) DO UPDATE SET
                        group_name = excluded.group_name,
                        owner_msgs = excluded.owner_msgs,
                        total_msgs = excluded.total_msgs,
                        last_owner_msg_at = excluded.last_owner_msg_at,
                        last_msg_at = excluded.last_msg_at,
                        learned_score = excluded.learned_score,
                        updated_at = excluded.updated_at
                    """,
                    (key, cur_name, owner_msgs, total_msgs, last_owner, last_msg, manual_mode, score, now),
                )
                conn.commit()
                return {
                    "group_jid": key,
                    "group_name": cur_name,
                    "owner_msgs": owner_msgs,
                    "total_msgs": total_msgs,
                    "last_owner_msg_at": last_owner,
                    "last_msg_at": last_msg,
                    "manual_mode": manual_mode,
                    "learned_score": score,
                    "warm_recent": bool(last_owner and (now - last_owner) <= 1800),
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {}

    def set_group_mode(self, group_jid: str, manual_mode: str, group_name: str = "") -> dict:
        gjid = str(group_jid or "").strip()
        gname = str(group_name or "").strip()
        mode = str(manual_mode or "auto").strip().lower()
        if mode not in ("auto", "active", "mentions_only", "archived", "muted"):
            mode = "auto"
        key = gjid or (f"name:{gname.lower()}" if gname else "")
        if not key:
            return {}
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, learned_score
                    FROM group_engagement WHERE group_jid = ?
                    """,
                    (key,),
                )
                row = c.fetchone()
                if row:
                    cur_name = gname or row[0] or key
                    c.execute(
                        "UPDATE group_engagement SET manual_mode = ?, group_name = ?, updated_at = ? WHERE group_jid = ?",
                        (mode, cur_name, now, key),
                    )
                else:
                    cur_name = gname or key
                    c.execute(
                        """
                        INSERT INTO group_engagement
                            (group_jid, group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, manual_mode, learned_score, updated_at)
                        VALUES (?, ?, 0, 0, 0, 0, ?, 0.0, ?)
                        """,
                        (key, cur_name, mode, now),
                    )
                conn.commit()
            finally:
                conn.close()

        self._execute_with_retry(op)
        return self.get_group_engagement(key, group_name=gname)

    def get_group_engagement(self, group_jid: str = "", group_name: str = "") -> dict:
        gjid = str(group_jid or "").strip()
        gname = str(group_name or "").strip()
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                row = None
                if gjid:
                    c.execute(
                        """
                        SELECT group_jid, group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, manual_mode
                        FROM group_engagement WHERE group_jid = ?
                        """,
                        (gjid,),
                    )
                    row = c.fetchone()
                if not row and gname:
                    c.execute(
                        """
                        SELECT group_jid, group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, manual_mode
                        FROM group_engagement WHERE lower(group_name) = lower(?)
                        ORDER BY owner_msgs DESC, last_msg_at DESC LIMIT 1
                        """,
                        (gname,),
                    )
                    row = c.fetchone()
                if not row:
                    return {
                        "group_jid": gjid,
                        "group_name": gname,
                        "owner_msgs": 0,
                        "total_msgs": 0,
                        "last_owner_msg_at": 0.0,
                        "last_msg_at": 0.0,
                        "manual_mode": "auto",
                        "learned_score": 0.0,
                        "warm_recent": False,
                    }
                owner_msgs = int(row[2] or 0)
                total_msgs = int(row[3] or 0)
                last_owner = float(row[4] or 0.0)
                score = self._compute_group_score(owner_msgs, total_msgs, last_owner, now=now)
                return {
                    "group_jid": row[0],
                    "group_name": row[1] or gname or row[0],
                    "owner_msgs": owner_msgs,
                    "total_msgs": total_msgs,
                    "last_owner_msg_at": last_owner,
                    "last_msg_at": float(row[5] or 0.0),
                    "manual_mode": row[6] or "auto",
                    "learned_score": score,
                    "warm_recent": bool(last_owner and (now - last_owner) <= 1800),
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {
                "group_jid": gjid,
                "group_name": gname,
                "owner_msgs": 0,
                "total_msgs": 0,
                "last_owner_msg_at": 0.0,
                "last_msg_at": 0.0,
                "manual_mode": "auto",
                "learned_score": 0.0,
                "warm_recent": False,
            }

    def list_group_engagements(self) -> list:
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT group_jid, group_name, owner_msgs, total_msgs, last_owner_msg_at, last_msg_at, manual_mode
                    FROM group_engagement
                    ORDER BY
                        CASE manual_mode WHEN 'active' THEN 0 WHEN 'auto' THEN 1 WHEN 'mentions_only' THEN 2 ELSE 3 END,
                        owner_msgs DESC,
                        last_msg_at DESC
                    """
                )
                rows = []
                for r in c.fetchall():
                    owner_msgs = int(r[2] or 0)
                    total_msgs = int(r[3] or 0)
                    last_owner = float(r[4] or 0.0)
                    score = self._compute_group_score(owner_msgs, total_msgs, last_owner, now=now)
                    rows.append({
                        "group_jid": r[0],
                        "group_name": r[1] or r[0],
                        "owner_msgs": owner_msgs,
                        "total_msgs": total_msgs,
                        "last_owner_msg_at": last_owner,
                        "last_msg_at": float(r[5] or 0.0),
                        "manual_mode": r[6] or "auto",
                        "learned_score": score,
                        "warm_recent": bool(last_owner and (now - last_owner) <= 1800),
                    })
                return rows
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    # --- LIVE PROMPT & BOT BEHAVIOR SETTINGS ---
    DEFAULT_BOT_SETTINGS = {
        "custom_prompt": "",
        "vibe_style": "match",          # match | pidgin | casual_english | pure_english
        "no_pidgin_chats": [],          # Contact/group names where Pidgin is strictly forbidden
        "reply_length": "short",        # ultra_short | short | natural
        "group_engagement": "balanced", # chill | balanced | active
        "auto_learn_groups": True,
        "group_cooldown_sec": 15,
        "dm_cooldown_sec": 35,
        "always_reply_mentions": True,
        "group_audio_analysis": True,
        "group_image_analysis": True,
        "anti_delete_enabled": True,
        "anti_edit_enabled": True,
        "call_guard_enabled": True,
        "call_auto_reply_enabled": True,
        "status_saver_enabled": False,
        "status_stealth_mode": True,
        "status_forward_admin": False,
        "status_watch_contacts": [],
        "media_token_cards_enabled": False,
        "ai_news_enabled": True,
        "ai_news_time_wat": "08:00",
        "ai_news_scope": "google_ai",
        "ai_news_mode": "grounded_ai",
        "ai_news_include_links": True,
        "group_digest_enabled": False,
        "group_digest_time_wat": "21:00",
        "group_digest_groups": [],
        "commitment_tracker_enabled": True,
    }

    @classmethod
    def sanitize_bot_settings(cls, raw: dict) -> dict:
        out = dict(cls.DEFAULT_BOT_SETTINGS)
        out["no_pidgin_chats"] = []
        out["status_watch_contacts"] = []
        out["group_digest_groups"] = []
        if not isinstance(raw, dict):
            return out
        if "custom_prompt" in raw:
            out["custom_prompt"] = str(raw.get("custom_prompt") or "").strip()[:2000]
        if str(raw.get("vibe_style") or "").strip().lower() in ("match", "pidgin", "casual_english", "pure_english"):
            out["vibe_style"] = str(raw["vibe_style"]).strip().lower()
        if "no_pidgin_chats" in raw:
            raw_list = raw.get("no_pidgin_chats")
            if isinstance(raw_list, str):
                items = re.split(r"[,\n;]+", raw_list)
            elif isinstance(raw_list, (list, tuple)):
                items = [str(x or "") for x in raw_list]
            else:
                items = []
            cleaned = []
            seen = set()
            for item in items:
                s = item.strip()[:80]
                if not s:
                    continue
                low = s.lower()
                if low not in seen:
                    seen.add(low)
                    cleaned.append(s)
                if len(cleaned) >= 100:
                    break
            out["no_pidgin_chats"] = cleaned
        if str(raw.get("reply_length") or "").strip().lower() in ("ultra_short", "short", "natural"):
            out["reply_length"] = str(raw["reply_length"]).strip().lower()
        if str(raw.get("group_engagement") or "").strip().lower() in ("chill", "balanced", "active"):
            out["group_engagement"] = str(raw["group_engagement"]).strip().lower()
        if "auto_learn_groups" in raw:
            out["auto_learn_groups"] = bool(raw.get("auto_learn_groups"))
        if "always_reply_mentions" in raw:
            out["always_reply_mentions"] = bool(raw.get("always_reply_mentions"))
        if "group_audio_analysis" in raw:
            out["group_audio_analysis"] = bool(raw.get("group_audio_analysis"))
        if "group_image_analysis" in raw:
            out["group_image_analysis"] = bool(raw.get("group_image_analysis"))
        if "anti_delete_enabled" in raw:
            out["anti_delete_enabled"] = bool(raw.get("anti_delete_enabled"))
        if "anti_edit_enabled" in raw:
            out["anti_edit_enabled"] = bool(raw.get("anti_edit_enabled"))
        if "call_guard_enabled" in raw:
            out["call_guard_enabled"] = bool(raw.get("call_guard_enabled"))
        if "call_auto_reply_enabled" in raw:
            out["call_auto_reply_enabled"] = bool(raw.get("call_auto_reply_enabled"))
        if "status_saver_enabled" in raw:
            out["status_saver_enabled"] = bool(raw.get("status_saver_enabled"))
        if "status_stealth_mode" in raw:
            out["status_stealth_mode"] = bool(raw.get("status_stealth_mode"))
        if "status_forward_admin" in raw:
            out["status_forward_admin"] = bool(raw.get("status_forward_admin"))
        if "media_token_cards_enabled" in raw:
            out["media_token_cards_enabled"] = bool(raw.get("media_token_cards_enabled"))
        if "ai_news_enabled" in raw:
            out["ai_news_enabled"] = bool(raw.get("ai_news_enabled"))
        if "ai_news_time_wat" in raw:
            raw_t = str(raw.get("ai_news_time_wat") or "").strip()
            m_t = re.match(r"^(\d{1,2}):(\d{2})$", raw_t)
            if m_t:
                hh = max(0, min(23, int(m_t.group(1))))
                mm = max(0, min(59, int(m_t.group(2))))
                out["ai_news_time_wat"] = f"{hh:02d}:{mm:02d}"
        if str(raw.get("ai_news_scope") or "").strip().lower() in ("google_ai", "all_ai"):
            out["ai_news_scope"] = str(raw["ai_news_scope"]).strip().lower()
        if str(raw.get("ai_news_mode") or "").strip().lower() in ("grounded_ai", "raw_rss"):
            out["ai_news_mode"] = str(raw["ai_news_mode"]).strip().lower()
        if "ai_news_include_links" in raw:
            out["ai_news_include_links"] = bool(raw.get("ai_news_include_links"))
        if "group_digest_enabled" in raw:
            out["group_digest_enabled"] = bool(raw.get("group_digest_enabled"))
        if "group_digest_time_wat" in raw:
            raw_gt = str(raw.get("group_digest_time_wat") or "").strip()
            m_gt = re.match(r"^(\d{1,2}):(\d{2})$", raw_gt)
            if m_gt:
                hh = max(0, min(23, int(m_gt.group(1))))
                mm = max(0, min(59, int(m_gt.group(2))))
                out["group_digest_time_wat"] = f"{hh:02d}:{mm:02d}"
        if "group_digest_groups" in raw:
            raw_gd = raw.get("group_digest_groups")
            if isinstance(raw_gd, str):
                gd_items = re.split(r"[,\n;]+", raw_gd)
            elif isinstance(raw_gd, (list, tuple)):
                gd_items = [str(x or "") for x in raw_gd]
            else:
                gd_items = []
            gd_cleaned = []
            gd_seen = set()
            for item in gd_items:
                s = item.strip()[:80]
                if not s:
                    continue
                low = s.lower()
                if low not in gd_seen:
                    gd_seen.add(low)
                    gd_cleaned.append(s)
                if len(gd_cleaned) >= 50:
                    break
            out["group_digest_groups"] = gd_cleaned
        if "commitment_tracker_enabled" in raw:
            out["commitment_tracker_enabled"] = bool(raw.get("commitment_tracker_enabled"))
        if "status_watch_contacts" in raw:
            raw_sw = raw.get("status_watch_contacts")
            if isinstance(raw_sw, str):
                sw_items = re.split(r"[,\n;]+", raw_sw)
            elif isinstance(raw_sw, (list, tuple)):
                sw_items = [str(x or "") for x in raw_sw]
            else:
                sw_items = []
            sw_cleaned = []
            sw_seen = set()
            for item in sw_items:
                s = item.strip()[:80]
                if not s:
                    continue
                low = s.lower()
                if low not in sw_seen:
                    sw_seen.add(low)
                    sw_cleaned.append(s)
                if len(sw_cleaned) >= 100:
                    break
            out["status_watch_contacts"] = sw_cleaned
        for key, lo, hi in (("group_cooldown_sec", 0, 180), ("dm_cooldown_sec", 0, 180)):
            if key in raw and raw.get(key) is not None and str(raw.get(key)).strip() != "":
                try:
                    val = int(float(raw.get(key)))
                    out[key] = max(lo, min(hi, val))
                except Exception:
                    pass
        return out

    def get_bot_settings(self, user_id: int = None) -> dict:
        import json as _json
        uid = int(user_id) if user_id is not None else 0
        if uid <= 0:
            owner = self.get_owner_user()
            uid = int(owner["id"]) if owner else 0

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT settings_json FROM user_bot_settings WHERE user_id = ?", (uid,))
                row = c.fetchone()
                if not row and uid != 0:
                    c.execute("SELECT settings_json FROM user_bot_settings ORDER BY updated_at DESC LIMIT 1")
                    row = c.fetchone()
                if row and row[0]:
                    return self.sanitize_bot_settings(_json.loads(row[0]))
                return dict(self.DEFAULT_BOT_SETTINGS)
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return dict(self.DEFAULT_BOT_SETTINGS)

    def save_bot_settings(self, user_id: int, updates: dict) -> dict:
        import json as _json
        uid = int(user_id)
        current = self.get_bot_settings(uid)
        merged = dict(current)
        if isinstance(updates, dict):
            merged.update(updates)
        clean = self.sanitize_bot_settings(merged)
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO user_bot_settings (user_id, settings_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        settings_json = excluded.settings_json,
                        updated_at = excluded.updated_at
                    """,
                    (uid, _json.dumps(clean), now),
                )
                conn.commit()
            finally:
                conn.close()

        self._execute_with_retry(op)
        return clean

    # --- CROSS-CHAT RELAY TRACKING (CONNECTED CHATS) ---
    def add_cross_chat_relay(
        self,
        requester_chat: str,
        target_chat: str,
        sent_message: str,
        requester_jid: str = "",
        requester_sender: str = "",
        target_jid: str = "",
        topic_summary: str = "",
    ):
        now = time.time()
        req_c = str(requester_chat or "").strip()
        tgt_c = str(target_chat or "").strip()
        msg_c = str(sent_message or "").strip()
        if not req_c or not tgt_c or not msg_c:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO cross_chat_relays
                        (requester_chat, requester_jid, requester_sender, target_chat, target_jid,
                         sent_message, topic_summary, status, created_at, completed_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, 0)
                    """,
                    (
                        req_c,
                        str(requester_jid or "").strip(),
                        str(requester_sender or "").strip(),
                        tgt_c,
                        str(target_jid or "").strip(),
                        msg_c[:500],
                        str(topic_summary or msg_c)[:240],
                        now,
                    ),
                )
                conn.commit()
                return c.lastrowid
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_open_relays_for_target(self, target_chat: str, target_jid: str = "", max_age_sec: float = 86400.0):
        cutoff = time.time() - float(max_age_sec)
        t_chat_low = str(target_chat or "").strip().lower()
        t_jid_low = str(target_jid or "").strip().lower()
        t_clean = re.sub(r"[^a-z0-9]", "", t_chat_low)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, requester_chat, requester_jid, requester_sender,
                           target_chat, target_jid, sent_message, topic_summary, created_at
                    FROM cross_chat_relays
                    WHERE status = 'open' AND created_at >= ?
                    ORDER BY created_at DESC LIMIT 20
                    """,
                    (cutoff,),
                )
                rows = c.fetchall()
                matches = []
                for r in rows:
                    row_tgt = str(r[4] or "").strip().lower()
                    row_jid = str(r[5] or "").strip().lower()
                    row_clean = re.sub(r"[^a-z0-9]", "", row_tgt)
                    matched = False
                    if t_jid_low and row_jid and t_jid_low == row_jid:
                        matched = True
                    elif t_chat_low and row_tgt and (
                        t_chat_low == row_tgt
                        or (len(t_clean) >= 3 and len(row_clean) >= 3 and (t_clean in row_clean or row_clean in t_clean))
                    ):
                        matched = True
                    if matched:
                        matches.append({
                            "id": r[0],
                            "requester_chat": r[1],
                            "requester_jid": r[2],
                            "requester_sender": r[3],
                            "target_chat": r[4],
                            "target_jid": r[5],
                            "sent_message": r[6],
                            "topic_summary": r[7],
                            "created_at": r[8],
                        })
                return matches[:5]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def get_open_relays_for_requester(self, requester_chat: str, requester_jid: str = "", max_age_sec: float = 86400.0):
        cutoff = time.time() - float(max_age_sec)
        r_chat_low = str(requester_chat or "").strip().lower()
        r_jid_low = str(requester_jid or "").strip().lower()
        r_clean = re.sub(r"[^a-z0-9]", "", r_chat_low)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, requester_chat, requester_jid, requester_sender,
                           target_chat, target_jid, sent_message, topic_summary, created_at
                    FROM cross_chat_relays
                    WHERE status = 'open' AND created_at >= ?
                    ORDER BY created_at DESC LIMIT 20
                    """,
                    (cutoff,),
                )
                rows = c.fetchall()
                matches = []
                for r in rows:
                    row_req = str(r[1] or "").strip().lower()
                    row_jid = str(r[2] or "").strip().lower()
                    row_clean = re.sub(r"[^a-z0-9]", "", row_req)
                    matched = False
                    if r_jid_low and row_jid and r_jid_low == row_jid:
                        matched = True
                    elif r_chat_low and row_req and (
                        r_chat_low == row_req
                        or (len(r_clean) >= 3 and len(row_clean) >= 3 and (r_clean in row_clean or row_clean in r_clean))
                    ):
                        matched = True
                    if matched:
                        matches.append({
                            "id": r[0],
                            "requester_chat": r[1],
                            "requester_jid": r[2],
                            "requester_sender": r[3],
                            "target_chat": r[4],
                            "target_jid": r[5],
                            "sent_message": r[6],
                            "topic_summary": r[7],
                            "created_at": r[8],
                        })
                return matches[:5]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def complete_cross_chat_relay(self, relay_id: int) -> bool:
        now = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "UPDATE cross_chat_relays SET status = 'completed', completed_at = ? WHERE id = ?",
                    (now, int(relay_id)),
                )
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    # --- TOKEN USAGE TRACKING (EXACT MODALITY & MODEL TELEMETRY) ---
    @staticmethod
    def _wat_tz():
        return timezone(timedelta(hours=1))

    @classmethod
    def format_wat_time(cls, epoch_ts: float = None, include_date: bool = True) -> str:
        ts = time.time() if epoch_ts is None else float(epoch_ts)
        dt = datetime.fromtimestamp(ts, tz=cls._wat_tz())
        if include_date:
            return dt.strftime("%d %b %Y, %I:%M:%S %p WAT")
        return dt.strftime("%I:%M:%S %p WAT")

    def log_token_usage(
        self,
        category: str,
        chat_name: str = "",
        sender: str = "",
        is_group: bool = False,
        model: str = "",
        key_num: int = 0,
        prompt_tokens: int = 0,
        text_tokens: int = 0,
        image_tokens: int = 0,
        audio_tokens: int = 0,
        thoughts_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int = 0,
        latency_ms: int = 0,
        media_info: str = "",
        content_summary: str = "",
        created_at: float = None,
    ):
        ts = time.time() if created_at is None else float(created_at)
        p_tok = max(0, int(prompt_tokens or 0))
        img_tok = max(0, int(image_tokens or 0))
        aud_tok = max(0, int(audio_tokens or 0))
        txt_tok = max(0, int(text_tokens or 0))
        if txt_tok == 0 and p_tok > (img_tok + aud_tok):
            txt_tok = p_tok - img_tok - aud_tok
        thk_tok = max(0, int(thoughts_tokens or 0))
        out_tok = max(0, int(output_tokens or 0))
        tot_tok = max(0, int(total_tokens or 0))
        if tot_tok == 0:
            tot_tok = p_tok + thk_tok + out_tok
        clean_summary = " ".join(str(content_summary or "").split())[:1600]

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO token_usage_logs (
                        created_at, category, chat_name, sender, is_group, model, key_num,
                        prompt_tokens, text_tokens, image_tokens, audio_tokens,
                        thoughts_tokens, output_tokens, total_tokens, latency_ms, media_info, content_summary
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts,
                        str(category or "text_reply")[:48],
                        str(chat_name or "")[:120],
                        str(sender or "")[:120],
                        1 if is_group else 0,
                        str(model or "")[:80],
                        int(key_num or 0),
                        p_tok,
                        txt_tok,
                        img_tok,
                        aud_tok,
                        thk_tok,
                        out_tok,
                        tot_tok,
                        max(0, int(latency_ms or 0)),
                        str(media_info or "")[:160],
                        clean_summary,
                    ),
                )
                conn.commit()
                return c.lastrowid
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_token_usage_summary(self, limit_recent: int = 40):
        """
        Returns today's (Nigeria WAT midnight+) and all-time token totals broken down
        by modality (Image, Audio/VN, Video, Text, Thinking, Output), by model, and recent calls.
        """
        wat_now = datetime.now(self._wat_tz())
        today_start_epoch = wat_now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

        def _empty_bucket():
            return {
                "calls": 0,
                "image_calls": 0,
                "audio_calls": 0,
                "video_calls": 0,
                "text_calls": 0,
                "prompt_tokens": 0,
                "text_tokens": 0,
                "image_tokens": 0,
                "video_tokens": 0,
                "audio_tokens": 0,
                "thoughts_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "image_analysis_total_tokens": 0,
                "audio_analysis_total_tokens": 0,
                "video_analysis_total_tokens": 0,
            }

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()

                def _agg_since(cutoff: float):
                    b = _empty_bucket()
                    c.execute(
                        """
                        SELECT
                            COUNT(*),
                            COALESCE(SUM(prompt_tokens), 0),
                            COALESCE(SUM(text_tokens), 0),
                            COALESCE(SUM(CASE WHEN category NOT IN ('video_analysis', 'owner_video_analysis') THEN image_tokens ELSE 0 END), 0),
                            COALESCE(SUM(audio_tokens), 0),
                            COALESCE(SUM(thoughts_tokens), 0),
                            COALESCE(SUM(output_tokens), 0),
                            COALESCE(SUM(total_tokens), 0),
                            COALESCE(SUM(CASE WHEN category NOT IN ('video_analysis', 'owner_video_analysis') AND (category IN ('image_analysis', 'owner_image_analysis', 'sticker_analysis', 'owner_sticker_analysis') OR image_tokens > 0) THEN 1 ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN category IN ('audio_analysis', 'owner_audio_analysis') OR audio_tokens > 0 THEN 1 ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN category NOT IN ('video_analysis', 'owner_video_analysis') AND (category IN ('image_analysis', 'owner_image_analysis', 'sticker_analysis', 'owner_sticker_analysis') OR image_tokens > 0) THEN total_tokens ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN category IN ('audio_analysis', 'owner_audio_analysis') OR audio_tokens > 0 THEN total_tokens ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN category IN ('video_analysis', 'owner_video_analysis') THEN 1 ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN category IN ('video_analysis', 'owner_video_analysis') THEN total_tokens ELSE 0 END), 0),
                            COALESCE(SUM(CASE WHEN category IN ('video_analysis', 'owner_video_analysis') THEN image_tokens ELSE 0 END), 0)
                        FROM token_usage_logs
                        WHERE created_at >= ?
                        """,
                        (float(cutoff),),
                    )
                    r = c.fetchone()
                    if r:
                        b["calls"] = int(r[0] or 0)
                        b["prompt_tokens"] = int(r[1] or 0)
                        b["text_tokens"] = int(r[2] or 0)
                        b["image_tokens"] = int(r[3] or 0)
                        b["audio_tokens"] = int(r[4] or 0)
                        b["thoughts_tokens"] = int(r[5] or 0)
                        b["output_tokens"] = int(r[6] or 0)
                        b["total_tokens"] = int(r[7] or 0)
                        b["image_calls"] = int(r[8] or 0)
                        b["audio_calls"] = int(r[9] or 0)
                        b["image_analysis_total_tokens"] = int(r[10] or 0)
                        b["audio_analysis_total_tokens"] = int(r[11] or 0)
                        b["video_calls"] = int(r[12] or 0)
                        b["video_analysis_total_tokens"] = int(r[13] or 0)
                        b["video_tokens"] = int(r[14] or 0)
                        b["text_calls"] = max(0, b["calls"] - b["image_calls"] - b["audio_calls"] - b["video_calls"])
                    return b

                today_stats = _agg_since(today_start_epoch)
                all_time_stats = _agg_since(0.0)

                c.execute(
                    """
                    SELECT
                        model,
                        COUNT(*) AS calls,
                        COALESCE(SUM(image_tokens), 0),
                        COALESCE(SUM(audio_tokens), 0),
                        COALESCE(SUM(text_tokens), 0),
                        COALESCE(SUM(thoughts_tokens), 0),
                        COALESCE(SUM(output_tokens), 0),
                        COALESCE(SUM(total_tokens), 0)
                    FROM token_usage_logs
                    GROUP BY model
                    ORDER BY SUM(total_tokens) DESC
                    LIMIT 15
                    """
                )
                by_model = [
                    {
                        "model": row[0] or "unknown",
                        "calls": int(row[1] or 0),
                        "image_tokens": int(row[2] or 0),
                        "audio_tokens": int(row[3] or 0),
                        "text_tokens": int(row[4] or 0),
                        "thoughts_tokens": int(row[5] or 0),
                        "output_tokens": int(row[6] or 0),
                        "total_tokens": int(row[7] or 0),
                    }
                    for row in c.fetchall()
                ]

                def _row_to_dict(r):
                    ts = float(r[1] or 0.0)
                    dt_wat = datetime.fromtimestamp(ts, tz=self._wat_tz()) if ts > 0 else wat_now
                    return {
                        "id": int(r[0]),
                        "created_at": ts,
                        "time_wat": dt_wat.strftime("%d %b, %I:%M:%S %p"),
                        "full_time_wat": dt_wat.strftime("%d %b %Y, %I:%M:%S %p WAT"),
                        "category": r[2] or "text_reply",
                        "chat_name": r[3] or "",
                        "sender": r[4] or "",
                        "is_group": bool(r[5]),
                        "model": r[6] or "",
                        "key_num": int(r[7] or 0),
                        "prompt_tokens": int(r[8] or 0),
                        "text_tokens": int(r[9] or 0),
                        "image_tokens": int(r[10] or 0),
                        "audio_tokens": int(r[11] or 0),
                        "thoughts_tokens": int(r[12] or 0),
                        "output_tokens": int(r[13] or 0),
                        "total_tokens": int(r[14] or 0),
                        "latency_ms": int(r[15] or 0),
                        "media_info": r[16] or "",
                        "content_summary": (r[17] or "") if len(r) > 17 else "",
                    }

                c.execute(
                    """
                    SELECT id, created_at, category, chat_name, sender, is_group, model, key_num,
                           prompt_tokens, text_tokens, image_tokens, audio_tokens,
                           thoughts_tokens, output_tokens, total_tokens, latency_ms, media_info,
                           COALESCE(content_summary, '')
                    FROM token_usage_logs
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (max(1, int(limit_recent)),),
                )
                recent = [_row_to_dict(r) for r in c.fetchall()]

                c.execute(
                    """
                    SELECT id, created_at, category, chat_name, sender, is_group, model, key_num,
                           prompt_tokens, text_tokens, image_tokens, audio_tokens,
                           thoughts_tokens, output_tokens, total_tokens, latency_ms, media_info,
                           COALESCE(content_summary, '')
                    FROM token_usage_logs
                    WHERE category IN ('image_analysis', 'owner_image_analysis', 'sticker_analysis', 'owner_sticker_analysis', 'audio_analysis', 'owner_audio_analysis', 'video_analysis', 'owner_video_analysis')
                       OR image_tokens > 0 OR audio_tokens > 0
                    ORDER BY created_at DESC, id DESC
                    LIMIT 40
                    """
                )
                recent_media = [_row_to_dict(r) for r in c.fetchall()]

                return {
                    "today": today_stats,
                    "all_time": all_time_stats,
                    "by_model": by_model,
                    "recent": recent,
                    "recent_media": recent_media,
                    "generated_at_wat": wat_now.strftime("%d %b %Y, %I:%M:%S %p WAT"),
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {
                "today": _empty_bucket(),
                "all_time": _empty_bucket(),
                "by_model": [],
                "recent": [],
                "recent_media": [],
                "generated_at_wat": wat_now.strftime("%d %b %Y, %I:%M:%S %p WAT"),
            }

    def build_token_usage_report_text(self, limit_recent: int = 40) -> str:
        """Builds a clean structured report body for PDFGenerator covering Image, Audio/VN, Video & All AI token usage."""
        data = self.get_token_usage_summary(limit_recent=limit_recent)
        t = data["today"]
        a = data["all_time"]
        lines = [
            f"Report Time: {data['generated_at_wat']}",
            "",
            "## 1. Today's Summary (Nigeria WAT)",
            f"- Total AI Calls Today: {t['calls']:,} (Images: {t['image_calls']:,} | Audio/VNs: {t['audio_calls']:,} | Videos: {t.get('video_calls', 0):,} | Text/Other: {t['text_calls']:,})",
            f"- Image Analysis Tokens (Exact Image Modality): {t['image_tokens']:,} tokens (Full Image Call Total incl. prompt/reply: {t['image_analysis_total_tokens']:,})",
            f"- Audio/VN Analysis Tokens (Exact Audio Modality): {t['audio_tokens']:,} tokens (Full Audio Call Total incl. prompt/reply: {t['audio_analysis_total_tokens']:,})",
            f"- Video Analysis Calls Today: {t.get('video_calls', 0):,} (Frame Tokens: {t.get('video_tokens', 0):,} | Full Video Calls Total: {t.get('video_analysis_total_tokens', 0):,} tokens)",
            f"- Text/Prompt Input Tokens: {t['text_tokens']:,}",
            f"- Thinking/Reasoning Tokens: {t['thoughts_tokens']:,}",
            f"- Output Reply Tokens: {t['output_tokens']:,}",
            f"- GRAND TOTAL TODAY: {t['total_tokens']:,} tokens",
            "",
            "## 2. All-Time Recorded Totals",
            f"- Total AI Calls: {a['calls']:,} (Images: {a['image_calls']:,} | Audio/VNs: {a['audio_calls']:,} | Videos: {a.get('video_calls', 0):,} | Text/Other: {a['text_calls']:,})",
            f"- All-Time Image Modality Tokens: {a['image_tokens']:,} (Full Image Calls Total: {a['image_analysis_total_tokens']:,})",
            f"- All-Time Audio Modality Tokens: {a['audio_tokens']:,} (Full Audio Calls Total: {a['audio_analysis_total_tokens']:,})",
            f"- All-Time Video Analysis Calls: {a.get('video_calls', 0):,} (Frame Tokens: {a.get('video_tokens', 0):,} | Full Video Calls Total: {a.get('video_analysis_total_tokens', 0):,} tokens)",
            f"- All-Time Text Input Tokens: {a['text_tokens']:,} | Thinking: {a['thoughts_tokens']:,} | Output: {a['output_tokens']:,}",
            f"- GRAND TOTAL ALL-TIME: {a['total_tokens']:,} tokens",
            "",
            "## 3. Breakdown by Model",
        ]
        if data["by_model"]:
            for m in data["by_model"]:
                lines.append(
                    f"- {m['model']}: {m['calls']:,} calls | Total: {m['total_tokens']:,} "
                    f"(Img: {m['image_tokens']:,}, Aud: {m['audio_tokens']:,}, Txt: {m['text_tokens']:,}, "
                    f"Think: {m['thoughts_tokens']:,}, Out: {m['output_tokens']:,})"
                )
        else:
            lines.append("- No AI token records recorded yet.")

        lines.append("")
        lines.append("## 4. Image, Voice Note & Video Analysis Log (Most Recent First)")
        media_rows = data.get("recent_media") or []
        if media_rows:
            for row in media_rows:
                kind = row["category"].replace("_", " ").title()
                scope = "Group" if row["is_group"] else "DM"
                media_bit = f" | Media: {row['media_info']}" if row["media_info"] else ""
                lat_s = f"{row['latency_ms'] / 1000.0:.1f}s" if row["latency_ms"] else "-"
                lines.append(
                    f"- [{row['full_time_wat']}] {kind} | Sender: {row['sender'] or 'Unknown'} | "
                    f"Chat: {row['chat_name'] or 'Unknown'} ({scope}){media_bit}"
                )
                lines.append(
                    f"  Model: {row['model']} (Key #{row['key_num']}) | Speed: {lat_s} | "
                    f"Tokens -> Image: {row['image_tokens']:,}, Audio: {row['audio_tokens']:,}, "
                    f"Text: {row['text_tokens']:,}, Think: {row['thoughts_tokens']:,}, "
                    f"Out: {row['output_tokens']:,} | TOTAL: {row['total_tokens']:,}"
                )
                summary_txt = str(row.get("content_summary") or "").strip()
                if summary_txt:
                    cat_l = str(row.get("category") or "").lower()
                    if "audio" in cat_l or row.get("audio_tokens", 0) > 0:
                        lbl = "Transcript"
                    elif cat_l == "video_analysis":
                        lbl = "Video Analysis"
                    else:
                        lbl = "Visual Analysis"
                    clipped = summary_txt if len(summary_txt) <= 650 else (summary_txt[:647] + "...")
                    lines.append(f"  {lbl}: {clipped}")
        else:
            lines.append("- No image, voice note, or video analyses recorded yet.")

        lines.append("")
        lines.append("## 5. Recent AI Calls (All Types)")
        recent_rows = data.get("recent") or []
        if recent_rows:
            for row in recent_rows[:25]:
                kind = row["category"].replace("_", " ").title()
                scope = "Group" if row["is_group"] else "DM"
                lat_s = f"{row['latency_ms'] / 1000.0:.1f}s" if row["latency_ms"] else "-"
                lines.append(
                    f"- [{row['time_wat']}] {kind} | {row['sender'] or 'System'} @ {row['chat_name'] or '-'} ({scope}) | "
                    f"{row['model']} K#{row['key_num']} ({lat_s}) -> "
                    f"Total {row['total_tokens']:,} (Img {row['image_tokens']:,}, Aud {row['audio_tokens']:,}, "
                    f"Txt {row['text_tokens']:,}, Thk {row['thoughts_tokens']:,}, Out {row['output_tokens']:,})"
                )
        else:
            lines.append("- No AI calls recorded yet.")

        return "\n".join(lines)

    # --- ADMIN ALERTS (EXACT GROUP / DM QUOTE-REPLY TARGETING & ON-DEMAND MEDIA ANALYSIS FROM ADMIN CHAT) ---
    def add_admin_alert(
        self,
        source_chat: str,
        source_jid: str = "",
        is_group: bool = False,
        sender: str = "",
        source_msg_id: str = "",
        source_text: str = "",
        alert_text: str = "",
        admin_msg_id: str = "",
        created_at: float = None,
        media_file: str = "",
        media_type: str = "",
        media_msg_id: str = "",
    ):
        ts = time.time() if created_at is None else float(created_at)

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO admin_alerts (
                        created_at, admin_msg_id, source_chat, source_jid, is_group,
                        sender, source_msg_id, source_text, alert_text, replied,
                        media_file, media_type, media_msg_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        ts,
                        str(admin_msg_id or "")[:120],
                        str(source_chat or "")[:140],
                        str(source_jid or "")[:140],
                        1 if is_group else 0,
                        str(sender or "")[:140],
                        str(source_msg_id or "")[:140],
                        " ".join(str(source_text or "").split())[:400],
                        " ".join(str(alert_text or "").split())[:400],
                        str(media_file or "")[:500],
                        str(media_type or "")[:32],
                        str(media_msg_id or "")[:120],
                    ),
                )
                conn.commit()
                return c.lastrowid
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    @staticmethod
    def _admin_alert_row_to_dict(r):
        if not r:
            return None
        return {
            "id": int(r[0]),
            "created_at": float(r[1] or 0.0),
            "admin_msg_id": r[2] or "",
            "source_chat": r[3] or "",
            "source_jid": r[4] or "",
            "is_group": bool(r[5]),
            "sender": r[6] or "",
            "source_msg_id": r[7] or "",
            "source_text": r[8] or "",
            "alert_text": r[9] or "",
            "replied": bool(r[10]),
            "media_file": (r[11] or "") if len(r) > 11 else "",
            "media_type": (r[12] or "") if len(r) > 12 else "",
            "media_msg_id": (r[13] or "") if len(r) > 13 else "",
        }

    def get_admin_alert_by_id(self, alert_id: int):
        try:
            aid = int(alert_id)
        except Exception:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, admin_msg_id, source_chat, source_jid, is_group,
                           sender, source_msg_id, source_text, alert_text, replied,
                           media_file, media_type, media_msg_id
                    FROM admin_alerts
                    WHERE id = ?
                    """,
                    (aid,),
                )
                return self._admin_alert_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_admin_alert_by_admin_msg_id(self, admin_msg_id: str):
        mid = str(admin_msg_id or "").strip()
        if not mid:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, admin_msg_id, source_chat, source_jid, is_group,
                           sender, source_msg_id, source_text, alert_text, replied,
                           media_file, media_type, media_msg_id
                    FROM admin_alerts
                    WHERE admin_msg_id = ? OR media_msg_id = ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                    """,
                    (mid, mid),
                )
                return self._admin_alert_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_latest_media_admin_alert(self, max_age_sec: int = 1800):
        cutoff = time.time() - max(60, int(max_age_sec or 1800))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, admin_msg_id, source_chat, source_jid, is_group,
                           sender, source_msg_id, source_text, alert_text, replied,
                           media_file, media_type, media_msg_id
                    FROM admin_alerts
                    WHERE created_at >= ? AND media_file != ''
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                    """,
                    (cutoff,),
                )
                return self._admin_alert_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_recent_admin_alerts(self, max_age_sec: int = 7200, limit: int = 8):
        cutoff = time.time() - max(60, int(max_age_sec or 7200))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, admin_msg_id, source_chat, source_jid, is_group,
                           sender, source_msg_id, source_text, alert_text, replied,
                           media_file, media_type, media_msg_id
                    FROM admin_alerts
                    WHERE created_at >= ?
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (cutoff, max(1, int(limit or 8))),
                )
                return [self._admin_alert_row_to_dict(r) for r in c.fetchall()]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def mark_admin_alert_replied(self, alert_id: int):
        try:
            aid = int(alert_id)
        except Exception:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("UPDATE admin_alerts SET replied = 1 WHERE id = ?", (aid,))
                conn.commit()
                return True
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    @staticmethod
    def classify_admin_alert(alert: dict) -> str:
        """Classifies an admin_alerts row into deleted | edited | view_once | missed_call | status | vip | mention | other."""
        txt = f"{alert.get('alert_text') or ''} {alert.get('source_text') or ''}".lower()
        if "deleted message caught" in txt or "delete for everyone" in txt:
            return "deleted"
        if "edited message caught" in txt:
            return "edited"
        if "view once" in txt or "viewonce" in str(alert.get("media_file") or "").lower():
            return "view_once"
        if "missed voice call" in txt or "missed video call" in txt or "missed call" in txt:
            return "missed_call"
        if "whatsapp status saved" in txt:
            return "status"
        if "vip" in txt or "royalty" in txt or "manual hold" in txt:
            return "vip"
        if "mentioned" in txt or "tagged" in txt or "mention" in txt:
            return "mention"
        return "other"

    def list_admin_alerts_vault(self, limit: int = 120, category: str = "", search: str = ""):
        """Returns (alerts_list, counts_dict) for the Dashboard Alerts Vault (newest first)."""
        lim = max(1, min(300, int(limit or 120)))
        cat_filter = str(category or "").strip().lower()
        q = str(search or "").strip().lower()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, admin_msg_id, source_chat, source_jid, is_group,
                           sender, source_msg_id, source_text, alert_text, replied,
                           media_file, media_type, media_msg_id
                    FROM admin_alerts
                    ORDER BY created_at DESC, id DESC
                    LIMIT 400
                    """
                )
                all_rows = [self._admin_alert_row_to_dict(r) for r in c.fetchall()]
                counts = {
                    "total": 0,
                    "deleted": 0,
                    "edited": 0,
                    "view_once": 0,
                    "missed_call": 0,
                    "vip": 0,
                    "mention": 0,
                    "status": 0,
                    "with_media": 0,
                }
                filtered = []
                for a in all_rows:
                    if not a:
                        continue
                    cat = self.classify_admin_alert(a)
                    mf = str(a.get("media_file") or "").strip()
                    has_file = bool(mf and os.path.exists(mf))
                    a["category"] = cat
                    a["has_file"] = has_file
                    counts["total"] += 1
                    if cat in counts:
                        counts[cat] += 1
                    if has_file:
                        counts["with_media"] += 1

                    if cat_filter and cat_filter != "all":
                        if cat_filter == "media":
                            if not has_file:
                                continue
                        elif cat != cat_filter:
                            continue
                    if q:
                        hay = f"{a.get('source_chat') or ''} {a.get('sender') or ''} {a.get('source_text') or ''} {a.get('alert_text') or ''}".lower()
                        if q not in hay:
                            continue
                    if len(filtered) < lim:
                        filtered.append(a)
                return filtered, counts
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return [], {"total": 0, "deleted": 0, "edited": 0, "view_once": 0, "missed_call": 0, "vip": 0, "mention": 0, "status": 0, "with_media": 0}

    def delete_admin_alert(self, alert_id: int) -> bool:
        try:
            aid = int(alert_id)
        except Exception:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM admin_alerts WHERE id = ?", (aid,))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def clear_admin_alerts(self) -> int:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM admin_alerts")
                n = int(c.rowcount or 0)
                conn.commit()
                return n
            finally:
                conn.close()

        try:
            return int(self._execute_with_retry(op))
        except Exception:
            return 0

    def find_matching_admin_alert(
        self,
        target_hint: str = "",
        quote_text: str = "",
        quoted_msg_id: str = "",
        user_text: str = "",
        max_age_sec: int = 86400,
    ):
        """
        Finds the exact Admin Alert Daniel is replying to:
        1. Exact WhatsApp swipe-reply match via quoted_msg_id == admin_msg_id (UNLIMITED age).
        2. Quote-text match (when Daniel swipe-replied to an alert bubble, checks recent + archive up to 200 alerts).
        3. Name/sender/chat match against alerts within max_age_sec (default 24h; prefers unreplied, newest first;
           supports short prefixes like 'emma' -> 'EMMANUEL Class Rep').
        """
        import re as _re

        if quoted_msg_id:
            exact = self.get_admin_alert_by_admin_msg_id(quoted_msg_id)
            if exact:
                return exact

        alerts = self.get_recent_admin_alerts(max_age_sec=max_age_sec, limit=40)

        # 2. Match quote_text if Daniel swipe-replied to an alert bubble (even if >24h old!)
        q_low = str(quote_text or "").strip().lower()
        if q_low and len(q_low) >= 6:
            search_pool = list(alerts)
            if len(search_pool) < 200:
                archive_alerts = self.get_recent_admin_alerts(max_age_sec=365 * 86400, limit=200)
                seen_ids = {a["id"] for a in search_pool}
                for aa in archive_alerts:
                    if aa["id"] not in seen_ids:
                        search_pool.append(aa)
            for a in search_pool:
                st = str(a.get("source_text") or "").strip().lower()
                at = str(a.get("alert_text") or "").strip().lower()
                sc = str(a.get("source_chat") or "").strip().lower()
                sn = str(a.get("sender") or "").strip().lower()
                if (st and len(st) >= 6 and (st[:32] in q_low or q_low[:32] in st)):
                    return a
                if (at and len(at) >= 12 and (at[:40] in q_low or q_low[:40] in at)):
                    return a
                if sc and sn and (sc in q_low) and (sn[:12] in q_low):
                    return a

        if not alerts:
            return None

        # 3. Match target_hint or user_text against sender / source_chat (unreplied first, then replied)
        probe_str = " ".join(x for x in (str(target_hint or "").strip(), str(user_text or "").strip()) if x).lower()
        if not probe_str:
            return None

        stop = {
            "tell", "send", "reply", "answer", "message", "text", "what", "ever", "whatever",
            "want", "just", "that", "this", "them", "with", "from", "have", "about", "group",
            "chat", "back", "again", "please", "abeg", "anything", "something", "nothing",
        }
        probe_clean = _re.sub(r"[^a-z0-9]", "", probe_str)
        probe_words = [w for w in _re.findall(r"[a-z0-9]{4,}", probe_str) if w not in stop]

        ordered = [a for a in alerts if not a.get("replied")] + [a for a in alerts if a.get("replied")]

        # 3A. Explicit sender/chat name match ALWAYS wins over generic pronoun fallback
        # (e.g. 'Tell Emma what ever you want to tell him' must match Emma, NOT a newer alert from someone else!)
        for a in ordered:
            s_low = str(a.get("sender") or "").lower()
            c_low = str(a.get("source_chat") or "").lower()
            s_clean = _re.sub(r"[^a-z0-9]", "", s_low)
            c_clean = _re.sub(r"[^a-z0-9]", "", c_low)
            s_words = [w for w in _re.findall(r"[a-z0-9]{4,}", s_low) if w not in ("class", "group")]
            c_words = [w for w in _re.findall(r"[a-z0-9]{4,}", c_low) if w not in ("class", "group")]

            # Exact clean match
            if target_hint:
                th_clean = _re.sub(r"[^a-z0-9]", "", str(target_hint).lower())
                if th_clean and len(th_clean) >= 4 and (th_clean in s_clean or s_clean in th_clean or th_clean in c_clean):
                    return a

            # Prefix/word match (e.g. 'emma' -> 'emmanuel', 'dave' -> 'young dave')
            for pw in probe_words:
                if any(sw.startswith(pw) or pw.startswith(sw) for sw in s_words):
                    return a
                if any(cw.startswith(pw) or pw.startswith(cw) for cw in c_words):
                    return a
                if len(pw) >= 4 and ((s_clean and pw in s_clean) or (c_clean and pw in c_clean)):
                    return a

        # 3B. Pronoun-only fallback ("reply him", "tell him I'm busy", "answer her") -> latest alert within 20 min
        pronoun_reply = bool(
            not target_hint
            and _re.search(r"\b(?:reply|tell|answer|respond\s+to)\s+(?:him|her|them)\b", probe_str)
        )
        if pronoun_reply and ordered and (time.time() - float(ordered[0].get("created_at") or 0.0)) <= 1200.0:
            return ordered[0]

        return None

    # --- CHAT MESSAGE ID INDEX (FAR-PREVIOUS QUOTE-REPLY LOOKUP) ---
    def record_chat_message_id(
        self,
        msg_id: str,
        chat_name: str,
        chat_jid: str = "",
        is_group: bool = False,
        sender: str = "",
        text: str = "",
        created_at: float = None,
    ):
        mid = str(msg_id or "").strip()
        cname = str(chat_name or "").strip()
        if not mid or not cname:
            return False
        ts = float(created_at or time.time())

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT OR REPLACE INTO chat_msg_index
                        (created_at, msg_id, chat_name, chat_jid, is_group, sender, text)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts,
                        mid[:120],
                        cname[:160],
                        str(chat_jid or "").strip()[:120],
                        1 if is_group else 0,
                        str(sender or "").strip()[:160],
                        str(text or "").strip()[:600],
                    ),
                )
                # Keep table bounded to latest 20,000 indexed messages (lightweight ~3 MB max)
                c.execute("SELECT COUNT(*) FROM chat_msg_index")
                cnt = int((c.fetchone() or [0])[0] or 0)
                if cnt > 20500:
                    c.execute(
                        """
                        DELETE FROM chat_msg_index
                        WHERE id NOT IN (
                            SELECT id FROM chat_msg_index ORDER BY created_at DESC, id DESC LIMIT 20000
                        )
                        """
                    )
                conn.commit()
                return True
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def find_chat_message_for_quote(
        self,
        chat_name: str = "",
        chat_jid: str = "",
        sender_hint: str = "",
        text_hint: str = "",
        limit: int = 250,
    ):
        """
        Finds a historical WhatsApp message (msg_id, chat_jid, text, sender) from chat_msg_index
        so Udo can accurately native quote-reply even far-previous messages that weren't Admin Alerts.
        """
        import re as _re

        cname = str(chat_name or "").strip().lower()
        cjid = str(chat_jid or "").strip()
        if not cname and not cjid:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if cjid:
                    c.execute(
                        """
                        SELECT msg_id, chat_name, chat_jid, is_group, sender, text, created_at
                        FROM chat_msg_index
                        WHERE chat_jid = ? OR LOWER(chat_name) = ?
                        ORDER BY created_at DESC, id DESC
                        LIMIT ?
                        """,
                        (cjid, cname, max(20, int(limit or 250))),
                    )
                else:
                    c.execute(
                        """
                        SELECT msg_id, chat_name, chat_jid, is_group, sender, text, created_at
                        FROM chat_msg_index
                        WHERE LOWER(chat_name) = ? OR LOWER(chat_name) LIKE ?
                        ORDER BY created_at DESC, id DESC
                        LIMIT ?
                        """,
                        (cname, f"%{cname}%", max(20, int(limit or 250))),
                    )
                return c.fetchall()
            finally:
                conn.close()

        try:
            rows = self._execute_with_retry(op)
        except Exception:
            return None
        if not rows:
            return None

        s_hint = _re.sub(r"[^a-z0-9]", "", str(sender_hint or "").lower())
        t_words = [w for w in _re.findall(r"[a-z0-9]{3,}", str(text_hint or "").lower()) if w not in ("the", "and", "for", "that", "this", "with", "you")]

        best_row = None
        best_score = -1
        for r in rows:
            mid, r_chat, r_jid, r_grp, r_sender, r_text, r_ts = r
            score = 0
            rs_clean = _re.sub(r"[^a-z0-9]", "", str(r_sender or "").lower())
            rt_low = str(r_text or "").lower()
            if s_hint:
                if s_hint in rs_clean or rs_clean in s_hint:
                    score += 4
                else:
                    continue
            if t_words:
                hits = sum(1 for w in t_words if w in rt_low)
                if hits == 0:
                    continue
                score += hits * 3
            if score > best_score:
                best_score = score
                best_row = {
                    "msg_id": mid,
                    "chat_name": r_chat,
                    "chat_jid": r_jid,
                    "is_group": bool(r_grp),
                    "sender": r_sender,
                    "text": r_text,
                    "created_at": float(r_ts or 0.0),
                }
        return best_row

    def get_chat_message_by_id(self, msg_id: str):
        mid = str(msg_id or "").strip()
        if not mid:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT msg_id, chat_name, chat_jid, is_group, sender, text, created_at
                    FROM chat_msg_index
                    WHERE msg_id = ?
                    LIMIT 1
                    """,
                    (mid,),
                )
                r = c.fetchone()
                if not r:
                    return None
                return {
                    "msg_id": r[0] or "",
                    "chat_name": r[1] or "",
                    "chat_jid": r[2] or "",
                    "is_group": bool(r[3]),
                    "sender": r[4] or "",
                    "text": r[5] or "",
                    "created_at": float(r[6] or 0.0),
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def update_chat_message_text(self, msg_id: str, new_text: str) -> bool:
        mid = str(msg_id or "").strip()
        txt = " ".join(str(new_text or "").split())[:500]
        if not mid or not txt:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("UPDATE chat_msg_index SET text = ? WHERE msg_id = ?", (txt, mid))
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    # --- PER-CONTACT RULES & OVERRIDES (CONTACTS & MEMORY TAB) ---
    @staticmethod
    def normalize_contact_key(name_or_jid: str) -> str:
        raw = str(name_or_jid or "").strip().lower()
        if "@" in raw:
            raw = raw.split("@", 1)[0].split(":", 1)[0]
        clean = "".join(c for c in raw if c.isalnum())
        return clean[:80]

    @staticmethod
    def _contact_rule_row_to_dict(r):
        if not r:
            return None
        return {
            "key": r[0] or "",
            "display_name": r[1] or "",
            "jid": r[2] or "",
            "phone": r[3] or "",
            "mode": (r[4] or "auto").lower(),
            "no_pidgin": bool(r[5]),
            "relationship": r[6] or "",
            "custom_rule": r[7] or "",
            "updated_at": float(r[8] or 0.0),
        }

    def upsert_contact_rule(
        self,
        display_name: str,
        contact_key: str = "",
        jid: str = "",
        phone: str = "",
        mode: str = "auto",
        no_pidgin: bool = False,
        relationship: str = "",
        custom_rule: str = "",
    ):
        clean_name = str(display_name or "").strip()[:120]
        clean_key = self.normalize_contact_key(contact_key or clean_name or phone or jid)
        if not clean_key:
            return None
        clean_mode = str(mode or "auto").strip().lower()
        if clean_mode not in ("auto", "observe_only", "vip_instant", "formal_elder", "vip_hold", "muted"):
            clean_mode = "auto"
        clean_jid = str(jid or "").strip()[:140]
        clean_phone = "".join(ch for ch in str(phone or "") if ch.isdigit())[:24]
        clean_rel = str(relationship or "").strip()[:80]
        clean_rule = str(custom_rule or "").strip()[:500]
        now_ts = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO contact_rules (
                        contact_key, display_name, jid, phone, mode,
                        no_pidgin, relationship, custom_rule, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(contact_key) DO UPDATE SET
                        display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE contact_rules.display_name END,
                        jid = CASE WHEN excluded.jid != '' THEN excluded.jid ELSE contact_rules.jid END,
                        phone = CASE WHEN excluded.phone != '' THEN excluded.phone ELSE contact_rules.phone END,
                        mode = excluded.mode,
                        no_pidgin = excluded.no_pidgin,
                        relationship = excluded.relationship,
                        custom_rule = excluded.custom_rule,
                        updated_at = excluded.updated_at
                    """,
                    (
                        clean_key,
                        clean_name or clean_key,
                        clean_jid,
                        clean_phone,
                        clean_mode,
                        1 if no_pidgin else 0,
                        clean_rel,
                        clean_rule,
                        now_ts,
                    ),
                )
                conn.commit()
                c.execute(
                    """
                    SELECT contact_key, display_name, jid, phone, mode,
                           no_pidgin, relationship, custom_rule, updated_at
                    FROM contact_rules
                    WHERE contact_key = ?
                    """,
                    (clean_key,),
                )
                return self._contact_rule_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def delete_contact_rule(self, contact_key: str) -> bool:
        clean_key = self.normalize_contact_key(contact_key)
        if not clean_key:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM contact_rules WHERE contact_key = ?", (clean_key,))
                deleted = c.rowcount > 0
                conn.commit()
                return deleted
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def list_contact_rules(self):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT contact_key, display_name, jid, phone, mode,
                           no_pidgin, relationship, custom_rule, updated_at
                    FROM contact_rules
                    ORDER BY updated_at DESC, LOWER(display_name) ASC
                    """
                )
                return [self._contact_rule_row_to_dict(r) for r in c.fetchall()]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def get_contact_rule(self, name: str = "", jid: str = "", phone: str = ""):
        clean_key = self.normalize_contact_key(name)
        clean_jid = str(jid or "").strip()
        clean_phone = "".join(ch for ch in str(phone or "") if ch.isdigit())
        if not clean_phone and clean_jid and "@" in clean_jid:
            jid_digits = clean_jid.split("@", 1)[0].split(":", 1)[0]
            if jid_digits.isdigit():
                clean_phone = jid_digits
        if not clean_key and not clean_jid and not clean_phone:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if clean_jid:
                    c.execute(
                        """
                        SELECT contact_key, display_name, jid, phone, mode,
                               no_pidgin, relationship, custom_rule, updated_at
                        FROM contact_rules
                        WHERE jid = ?
                        LIMIT 1
                        """,
                        (clean_jid,),
                    )
                    r = c.fetchone()
                    if r:
                        return self._contact_rule_row_to_dict(r)
                if clean_key:
                    c.execute(
                        """
                        SELECT contact_key, display_name, jid, phone, mode,
                               no_pidgin, relationship, custom_rule, updated_at
                        FROM contact_rules
                        WHERE contact_key = ?
                        LIMIT 1
                        """,
                        (clean_key,),
                    )
                    r = c.fetchone()
                    if r:
                        return self._contact_rule_row_to_dict(r)
                if clean_phone and len(clean_phone) >= 7:
                    tail = clean_phone[-10:]
                    c.execute(
                        """
                        SELECT contact_key, display_name, jid, phone, mode,
                               no_pidgin, relationship, custom_rule, updated_at
                        FROM contact_rules
                        WHERE phone != '' AND (phone = ? OR phone LIKE ?)
                        LIMIT 1
                        """,
                        (clean_phone, f"%{tail}"),
                    )
                    r = c.fetchone()
                    if r:
                        return self._contact_rule_row_to_dict(r)
                return None
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    # --- WHATSAPP STATUS SAVER & STEALTH VIEWER ---

    @staticmethod
    def _status_row_to_dict(row):
        if not row:
            return None
        file_path = str(row[9] or "")
        return {
            "id": int(row[0]),
            "msg_id": str(row[1] or ""),
            "sender_jid": str(row[2] or ""),
            "raw_participant": str(row[3] or ""),
            "sender_phone": str(row[4] or ""),
            "sender_name": str(row[5] or ""),
            "media_type": str(row[6] or "text"),
            "caption": str(row[7] or ""),
            "bg_color": str(row[8] or ""),
            "file_path": file_path,
            "has_file": bool(file_path and os.path.exists(file_path)),
            "mime_type": str(row[10] or ""),
            "file_size": int(row[11] or 0),
            "duration_sec": int(row[12] or 0),
            "viewed_by_bot": bool(row[13]),
            "forwarded_admin": bool(row[14]),
            "status_ts": float(row[15] or 0.0),
            "created_at": float(row[16] or 0.0),
        }

    def save_whatsapp_status(
        self,
        msg_id: str,
        sender_jid: str = "",
        raw_participant: str = "",
        sender_phone: str = "",
        sender_name: str = "",
        media_type: str = "text",
        caption: str = "",
        bg_color: str = "",
        file_path: str = "",
        mime_type: str = "",
        file_size: int = 0,
        duration_sec: int = 0,
        viewed_by_bot: bool = False,
        forwarded_admin: bool = False,
        status_ts: float = None,
        max_keep: int = 150,
        max_age_sec: int = 48 * 3600,
    ):
        """
        Saves a captured WhatsApp status (deduped by msg_id) and auto-prunes old statuses (>48h or >max_keep).
        Returns (saved_dict_or_None, inserted_new: bool, pruned_file_paths: list[str]).
        """
        mid = str(msg_id or "").strip()
        if not mid:
            return None, False, []
        now = time.time()
        ts = float(status_ts) if status_ts else now
        mtype = str(media_type or "text").strip().lower()
        if mtype not in ("image", "video", "audio", "text"):
            mtype = "text"

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, msg_id, sender_jid, raw_participant, sender_phone, sender_name,
                           media_type, caption, bg_color, file_path, mime_type, file_size,
                           duration_sec, viewed_by_bot, forwarded_admin, status_ts, created_at
                    FROM whatsapp_statuses
                    WHERE msg_id = ?
                    LIMIT 1
                    """,
                    (mid,),
                )
                existing = c.fetchone()
                inserted_new = False
                if existing:
                    # Update viewed flag or file_path if previously missing
                    upd_file = str(file_path or "").strip() or str(existing[9] or "")
                    upd_viewed = 1 if (existing[13] or viewed_by_bot) else 0
                    upd_fwd = 1 if (existing[14] or forwarded_admin) else 0
                    c.execute(
                        """
                        UPDATE whatsapp_statuses
                        SET file_path = ?, viewed_by_bot = ?, forwarded_admin = ?
                        WHERE id = ?
                        """,
                        (upd_file, upd_viewed, upd_fwd, existing[0]),
                    )
                    row_id = existing[0]
                else:
                    c.execute(
                        """
                        INSERT INTO whatsapp_statuses (
                            msg_id, sender_jid, raw_participant, sender_phone, sender_name,
                            media_type, caption, bg_color, file_path, mime_type, file_size,
                            duration_sec, viewed_by_bot, forwarded_admin, status_ts, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            mid,
                            str(sender_jid or "").strip()[:120],
                            str(raw_participant or "").strip()[:120],
                            str(sender_phone or "").strip()[:40],
                            str(sender_name or "").strip()[:120],
                            mtype,
                            str(caption or "").strip()[:2000],
                            str(bg_color or "").strip()[:20],
                            str(file_path or "").strip()[:500],
                            str(mime_type or "").strip()[:80],
                            max(0, int(file_size or 0)),
                            max(0, int(duration_sec or 0)),
                            1 if viewed_by_bot else 0,
                            1 if forwarded_admin else 0,
                            ts,
                            now,
                        ),
                    )
                    row_id = c.lastrowid
                    inserted_new = True

                # Auto-prune statuses older than max_age_sec or exceeding max_keep
                pruned_files = []
                cutoff = now - float(max_age_sec)
                c.execute(
                    "SELECT id, file_path FROM whatsapp_statuses WHERE created_at < ? AND id != ?",
                    (cutoff, row_id),
                )
                old_rows = c.fetchall()
                if old_rows:
                    old_ids = [r[0] for r in old_rows]
                    pruned_files.extend(str(r[1]) for r in old_rows if r[1])
                    c.execute(
                        f"DELETE FROM whatsapp_statuses WHERE id IN ({','.join('?' for _ in old_ids)})",
                        old_ids,
                    )

                c.execute(
                    """
                    SELECT id, file_path FROM whatsapp_statuses
                    WHERE id NOT IN (
                        SELECT id FROM whatsapp_statuses ORDER BY status_ts DESC, id DESC LIMIT ?
                    )
                    """,
                    (max(20, int(max_keep)),),
                )
                overflow_rows = c.fetchall()
                if overflow_rows:
                    ov_ids = [r[0] for r in overflow_rows]
                    pruned_files.extend(str(r[1]) for r in overflow_rows if r[1])
                    c.execute(
                        f"DELETE FROM whatsapp_statuses WHERE id IN ({','.join('?' for _ in ov_ids)})",
                        ov_ids,
                    )

                conn.commit()
                c.execute(
                    """
                    SELECT id, msg_id, sender_jid, raw_participant, sender_phone, sender_name,
                           media_type, caption, bg_color, file_path, mime_type, file_size,
                           duration_sec, viewed_by_bot, forwarded_admin, status_ts, created_at
                    FROM whatsapp_statuses
                    WHERE id = ?
                    """,
                    (row_id,),
                )
                return self._status_row_to_dict(c.fetchone()), inserted_new, pruned_files
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None, False, []

    def list_whatsapp_statuses(self, limit: int = 80, media_type: str = "", search: str = ""):
        lim = max(1, min(200, int(limit or 80)))
        mtype = str(media_type or "").strip().lower()
        q = str(search or "").strip().lower()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                clauses = []
                params = []
                if mtype in ("image", "video", "audio", "text"):
                    clauses.append("media_type = ?")
                    params.append(mtype)
                if q:
                    clauses.append("(LOWER(sender_name) LIKE ? OR LOWER(sender_phone) LIKE ? OR LOWER(caption) LIKE ?)")
                    like = f"%{q}%"
                    params.extend([like, like, like])
                where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                params.append(lim)
                c.execute(
                    f"""
                    SELECT id, msg_id, sender_jid, raw_participant, sender_phone, sender_name,
                           media_type, caption, bg_color, file_path, mime_type, file_size,
                           duration_sec, viewed_by_bot, forwarded_admin, status_ts, created_at
                    FROM whatsapp_statuses
                    {where_sql}
                    ORDER BY status_ts DESC, id DESC
                    LIMIT ?
                    """,
                    params,
                )
                return [self._status_row_to_dict(r) for r in c.fetchall()]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def get_whatsapp_status_counts(self):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT media_type, COUNT(*) FROM whatsapp_statuses GROUP BY media_type")
                counts = {"total": 0, "image": 0, "video": 0, "audio": 0, "text": 0}
                for mtype, cnt in c.fetchall():
                    n = int(cnt or 0)
                    counts["total"] += n
                    if mtype in counts:
                        counts[mtype] = n
                return counts
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {"total": 0, "image": 0, "video": 0, "audio": 0, "text": 0}

    def get_whatsapp_status_by_id(self, status_id: int):
        try:
            sid = int(status_id)
        except Exception:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, msg_id, sender_jid, raw_participant, sender_phone, sender_name,
                           media_type, caption, bg_color, file_path, mime_type, file_size,
                           duration_sec, viewed_by_bot, forwarded_admin, status_ts, created_at
                    FROM whatsapp_statuses
                    WHERE id = ?
                    LIMIT 1
                    """,
                    (sid,),
                )
                return self._status_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def mark_whatsapp_status_viewed(self, status_id: int) -> bool:
        try:
            sid = int(status_id)
        except Exception:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("UPDATE whatsapp_statuses SET viewed_by_bot = 1 WHERE id = ?", (sid,))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def mark_whatsapp_status_forwarded(self, status_id: int) -> bool:
        try:
            sid = int(status_id)
        except Exception:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("UPDATE whatsapp_statuses SET forwarded_admin = 1 WHERE id = ?", (sid,))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def delete_whatsapp_status(self, status_id: int):
        """Deletes a saved status row and returns its file_path (or None if not found)."""
        try:
            sid = int(status_id)
        except Exception:
            return False, ""

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT file_path FROM whatsapp_statuses WHERE id = ?", (sid,))
                row = c.fetchone()
                if not row:
                    return False, ""
                fp = str(row[0] or "")
                c.execute("DELETE FROM whatsapp_statuses WHERE id = ?", (sid,))
                conn.commit()
                return True, fp
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return False, ""

    def clear_all_whatsapp_statuses(self):
        """Deletes all saved status rows and returns list of file_paths for disk cleanup."""
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT file_path FROM whatsapp_statuses WHERE file_path != ''")
                files = [str(r[0]) for r in c.fetchall() if r and r[0]]
                c.execute("DELETE FROM whatsapp_statuses")
                conn.commit()
                return files
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    # --- AUTONOMOUS BOT REPLIES FEED (STRICTLY BOT-ONLY REPLIES, SEPARATE FROM OWNER MANUAL TEXTS) ---
    @staticmethod
    def _bot_reply_row_to_dict(row):
        if not row:
            return None
        wat_tz = timezone(timedelta(hours=1))
        ts_val = float(row[1] or 0.0)
        fu_ts = float(row[12] or 0.0)
        try:
            dt_wat = datetime.fromtimestamp(ts_val, wat_tz)
            wat_time = dt_wat.strftime("%I:%M %p WAT")
            wat_date = dt_wat.strftime("%d %b")
            wat_day_key = dt_wat.strftime("%Y-%m-%d")
        except Exception:
            wat_time, wat_date, wat_day_key = "", "", ""
        fu_wat = ""
        if fu_ts > 0:
            try:
                fu_wat = datetime.fromtimestamp(fu_ts, wat_tz).strftime("%I:%M %p WAT")
            except Exception:
                fu_wat = ""
        return {
            "id": int(row[0]),
            "created_at": ts_val,
            "chat_name": str(row[2] or ""),
            "chat_jid": str(row[3] or ""),
            "is_group": bool(row[4]),
            "sender": str(row[5] or ""),
            "incoming_msg_id": str(row[6] or ""),
            "incoming_text": str(row[7] or ""),
            "reply_text": str(row[8] or ""),
            "reply_kind": str(row[9] or "text"),
            "followed_up": bool(row[10]),
            "followup_text": str(row[11] or ""),
            "followed_up_at": fu_ts,
            "followup_wat_time": fu_wat,
            "wat_time": wat_time,
            "wat_date": wat_date,
            "wat_day_key": wat_day_key,
            "sent_msg_id": str(row[13] or "") if len(row) > 13 else "",
            "status": str(row[14] or "") if len(row) > 14 else "",
            "reply_reason": str(row[15] or "") if len(row) > 15 else "",
            "quote_text": str(row[16] or "") if len(row) > 16 else "",
        }

    def add_bot_reply(
        self,
        chat_name: str,
        reply_text: str,
        chat_jid: str = "",
        is_group: bool = False,
        sender: str = "",
        incoming_msg_id: str = "",
        incoming_text: str = "",
        reply_kind: str = "text",
        created_at: float = None,
        sent_msg_id: str = "",
        reply_reason: str = "",
        quote_text: str = "",
    ) -> int:
        clean_chat = str(chat_name or "").strip()
        clean_reply = str(reply_text or "").strip()
        if not clean_chat or not clean_reply:
            return 0
        now_ts = float(created_at if created_at is not None else time.time())
        clean_jid = str(chat_jid or "").strip()
        grp_flag = 1 if (bool(is_group) or clean_jid.endswith("@g.us")) else 0
        clean_sender = str(sender or clean_chat).strip()[:120]
        clean_msg_id = str(incoming_msg_id or "").strip()[:160]
        clean_in = str(incoming_text or "").strip()[:800]
        clean_out = clean_reply[:1600]
        clean_kind = str(reply_kind or "text").strip().lower()[:32] or "text"
        clean_sent_id = str(sent_msg_id or "").strip()[:160]
        clean_reason = str(reply_reason or "").strip()[:120]
        clean_quote = str(quote_text or "").strip()[:300]

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO bot_replies (
                        created_at, chat_name, chat_jid, is_group, sender,
                        incoming_msg_id, incoming_text, reply_text, reply_kind,
                        followed_up, followup_text, followed_up_at,
                        sent_msg_id, status, reply_reason, quote_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, '', 0, ?, '', ?, ?)
                    """,
                    (
                        now_ts, clean_chat[:140], clean_jid[:140], grp_flag, clean_sender,
                        clean_msg_id, clean_in, clean_out, clean_kind, clean_sent_id,
                        clean_reason, clean_quote,
                    ),
                )
                rid = int(c.lastrowid or 0)
                # Keep table compact (retain newest 600 autonomous replies)
                c.execute(
                    """
                    DELETE FROM bot_replies
                    WHERE id NOT IN (
                        SELECT id FROM bot_replies ORDER BY created_at DESC, id DESC LIMIT 600
                    )
                    """
                )
                conn.commit()
                return rid
            finally:
                conn.close()

        try:
            return int(self._execute_with_retry(op) or 0)
        except Exception:
            return 0

    def get_bot_reply_by_id(self, reply_id):
        try:
            rid = int(reply_id)
        except Exception:
            return None

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, chat_name, chat_jid, is_group, sender,
                           incoming_msg_id, incoming_text, reply_text, reply_kind,
                           followed_up, followup_text, followed_up_at,
                           sent_msg_id, status, reply_reason, quote_text
                    FROM bot_replies
                    WHERE id = ?
                    """,
                    (rid,),
                )
                return self._bot_reply_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_bot_replies_pulse(self) -> dict:
        """Fast lightweight summary for /api/monitor polling (detects new bot replies with minimal work)."""
        wat_tz = timezone(timedelta(hours=1))
        now_wat = datetime.now(wat_tz)
        today_start = now_wat.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        COALESCE(MAX(id), 0) AS latest_id,
                        SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS today_total,
                        SUM(CASE WHEN created_at >= ? AND is_group = 0 THEN 1 ELSE 0 END) AS today_dm,
                        SUM(CASE WHEN created_at >= ? AND is_group = 1 THEN 1 ELSE 0 END) AS today_group
                    FROM bot_replies
                    """,
                    (today_start, today_start, today_start),
                )
                r = c.fetchone() or (0, 0, 0, 0, 0)
                return {
                    "total": int(r[0] or 0),
                    "latest_id": int(r[1] or 0),
                    "today": int(r[2] or 0),
                    "today_dm": int(r[3] or 0),
                    "today_group": int(r[4] or 0),
                }
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return {"total": 0, "latest_id": 0, "today": 0, "today_dm": 0, "today_group": 0}

    def list_bot_replies(
        self,
        limit: int = 120,
        scope: str = "all",
        search: str = "",
        today_only: bool = False,
        after_id: int = 0,
    ):
        """Returns (replies_list, counts_dict) for the Dashboard Bot Replies Feed (newest first unless after_id > 0)."""
        lim = max(1, min(300, int(limit or 120)))
        sc = str(scope or "all").strip().lower()
        q = str(search or "").strip().lower()
        min_id = max(0, int(after_id or 0))
        wat_tz = timezone(timedelta(hours=1))
        today_key = datetime.now(wat_tz).strftime("%Y-%m-%d")

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if min_id > 0:
                    c.execute(
                        """
                        SELECT id, created_at, chat_name, chat_jid, is_group, sender,
                               incoming_msg_id, incoming_text, reply_text, reply_kind,
                               followed_up, followup_text, followed_up_at,
                               sent_msg_id, status, reply_reason, quote_text
                        FROM bot_replies
                        WHERE id > ?
                        ORDER BY id ASC
                        LIMIT ?
                        """,
                        (min_id, lim),
                    )
                    inc_rows = [it for it in (self._bot_reply_row_to_dict(r) for r in c.fetchall()) if it]
                    latest_seen = max([it["id"] for it in inc_rows] or [min_id])
                    return inc_rows, {
                        "total": len(inc_rows),
                        "today": len(inc_rows),
                        "dm": sum(1 for it in inc_rows if not it["is_group"]),
                        "group": sum(1 for it in inc_rows if it["is_group"]),
                        "followed_up": sum(1 for it in inc_rows if it["followed_up"]),
                        "unique_chats_today": len({it["chat_name"].lower() for it in inc_rows}),
                        "latest_id": latest_seen,
                    }

                c.execute(
                    """
                    SELECT id, created_at, chat_name, chat_jid, is_group, sender,
                           incoming_msg_id, incoming_text, reply_text, reply_kind,
                           followed_up, followup_text, followed_up_at,
                           sent_msg_id, status, reply_reason, quote_text
                    FROM bot_replies
                    ORDER BY created_at DESC, id DESC
                    LIMIT 400
                    """
                )
                all_rows = [self._bot_reply_row_to_dict(r) for r in c.fetchall()]
                counts = {
                    "total": 0,
                    "today": 0,
                    "dm": 0,
                    "group": 0,
                    "followed_up": 0,
                    "unique_chats_today": 0,
                    "latest_id": 0,
                }
                today_chats = set()
                filtered = []
                for item in all_rows:
                    if not item:
                        continue
                    is_today = (item.get("wat_day_key") == today_key)
                    item["is_today"] = is_today
                    counts["total"] += 1
                    if item["id"] > counts["latest_id"]:
                        counts["latest_id"] = item["id"]
                    if item["is_group"]:
                        counts["group"] += 1
                    else:
                        counts["dm"] += 1
                    if item["followed_up"]:
                        counts["followed_up"] += 1
                    if is_today:
                        counts["today"] += 1
                        today_chats.add(item["chat_name"].lower())

                    if today_only and not is_today:
                        continue
                    if sc == "dm" and item["is_group"]:
                        continue
                    if sc == "group" and not item["is_group"]:
                        continue
                    if q:
                        hay = (
                            f"{item.get('chat_name') or ''} {item.get('sender') or ''} "
                            f"{item.get('incoming_text') or ''} {item.get('reply_text') or ''} "
                            f"{item.get('followup_text') or ''} {item.get('reply_reason') or ''} "
                            f"{item.get('quote_text') or ''}"
                        ).lower()
                        if q not in hay:
                            continue
                    if len(filtered) < lim:
                        filtered.append(item)
                counts["unique_chats_today"] = len(today_chats)
                return filtered, counts
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return [], {"total": 0, "today": 0, "dm": 0, "group": 0, "followed_up": 0, "unique_chats_today": 0, "latest_id": min_id}

    def mark_bot_reply_followed_up(self, reply_id, followup_text: str = "") -> bool:
        try:
            rid = int(reply_id)
        except Exception:
            return False
        ft = str(followup_text or "").strip()[:800]
        now_ts = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    UPDATE bot_replies
                    SET followed_up = 1, followup_text = ?, followed_up_at = ?
                    WHERE id = ?
                    """,
                    (ft, now_ts, rid),
                )
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def get_latest_sent_bot_reply(self):
        """Returns the newest non-deleted bot reply that has a sent WhatsApp message ID."""
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, chat_name, chat_jid, is_group, sender,
                           incoming_msg_id, incoming_text, reply_text, reply_kind,
                           followed_up, followup_text, followed_up_at,
                           sent_msg_id, status, reply_reason, quote_text
                    FROM bot_replies
                    WHERE sent_msg_id != '' AND chat_jid != '' AND COALESCE(status, '') NOT IN ('deleted', 'auto_deleted')
                    ORDER BY created_at DESC, id DESC
                    LIMIT 1
                    """
                )
                return self._bot_reply_row_to_dict(c.fetchone())
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def get_recent_sent_bot_reply_for_chat(
        self,
        chat_jid: str = "",
        chat_name: str = "",
        max_age_sec: float = 1800.0,
    ):
        """Returns the newest non-deleted sent text bot reply for this chat within max_age_sec."""
        clean_jid = str(chat_jid or "").strip()
        clean_name = str(chat_name or "").strip()
        if not clean_jid and not clean_name:
            return None
        cutoff = time.time() - max(10.0, float(max_age_sec or 1800.0))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                row = None
                if clean_jid:
                    c.execute(
                        """
                        SELECT id, created_at, chat_name, chat_jid, is_group, sender,
                               incoming_msg_id, incoming_text, reply_text, reply_kind,
                               followed_up, followup_text, followed_up_at,
                               sent_msg_id, status, reply_reason, quote_text
                        FROM bot_replies
                        WHERE chat_jid = ?
                          AND sent_msg_id != ''
                          AND reply_kind IN ('text', 'image', 'voice_note', 'video', 'sticker', 'document')
                          AND COALESCE(status, '') NOT IN ('deleted', 'auto_deleted')
                          AND created_at >= ?
                        ORDER BY created_at DESC, id DESC
                        LIMIT 1
                        """,
                        (clean_jid, cutoff),
                    )
                    row = c.fetchone()
                if row is None and clean_name:
                    c.execute(
                        """
                        SELECT id, created_at, chat_name, chat_jid, is_group, sender,
                               incoming_msg_id, incoming_text, reply_text, reply_kind,
                               followed_up, followup_text, followed_up_at,
                               sent_msg_id, status, reply_reason, quote_text
                        FROM bot_replies
                        WHERE LOWER(chat_name) = LOWER(?)
                          AND sent_msg_id != ''
                          AND reply_kind IN ('text', 'image', 'voice_note', 'video', 'sticker', 'document')
                          AND COALESCE(status, '') NOT IN ('deleted', 'auto_deleted')
                          AND created_at >= ?
                        ORDER BY created_at DESC, id DESC
                        LIMIT 1
                        """,
                        (clean_name, cutoff),
                    )
                    row = c.fetchone()
                return self._bot_reply_row_to_dict(row)
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def mark_bot_reply_edited(self, reply_id, new_text: str) -> bool:
        try:
            rid = int(reply_id)
        except Exception:
            return False
        nt = str(new_text or "").strip()[:1600]
        if not nt:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    "UPDATE bot_replies SET reply_text = ?, status = 'edited' WHERE id = ?",
                    (nt, rid),
                )
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def mark_bot_reply_deleted(self, reply_id, auto: bool = False, reason: str = "") -> bool:
        try:
            rid = int(reply_id)
        except Exception:
            return False
        new_status = "auto_deleted" if auto else "deleted"
        clean_reason = str(reason or "").strip()[:120]

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if auto and clean_reason:
                    c.execute(
                        "UPDATE bot_replies SET status = ?, reply_reason = ? WHERE id = ?",
                        (new_status, clean_reason, rid),
                    )
                else:
                    c.execute("UPDATE bot_replies SET status = ? WHERE id = ?", (new_status, rid))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def delete_bot_reply(self, reply_id) -> bool:
        try:
            rid = int(reply_id)
        except Exception:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM bot_replies WHERE id = ?", (rid,))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def clear_bot_replies(self) -> int:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM bot_replies")
                n = int(c.rowcount or 0)
                conn.commit()
                return n
            finally:
                conn.close()

        try:
            return int(self._execute_with_retry(op))
        except Exception:
            return 0

    # --- GROUP CATCH-UP DIGEST QUERIES (chat_msg_index) ---
    def list_active_groups_since(self, hours: int = 24, min_messages: int = 3):
        cutoff = time.time() - max(1, int(hours or 24)) * 3600.0
        min_m = max(1, int(min_messages or 1))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT chat_name, chat_jid, COUNT(*) AS cnt, MAX(created_at) AS last_ts
                    FROM chat_msg_index
                    WHERE is_group = 1 AND created_at >= ? AND TRIM(text) != ''
                    GROUP BY LOWER(chat_name)
                    HAVING cnt >= ?
                    ORDER BY cnt DESC, last_ts DESC
                    LIMIT 30
                    """,
                    (cutoff, min_m),
                )
                return [
                    {
                        "chat_name": r[0] or "",
                        "chat_jid": r[1] or "",
                        "message_count": int(r[2] or 0),
                        "last_ts": float(r[3] or 0.0),
                    }
                    for r in c.fetchall()
                ]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def list_recent_group_messages(self, group_query: str = "", hours: int = 24, limit: int = 160):
        """
        Finds the best-matching group name for `group_query` and returns
        (matched_group_name: str, rows: list[dict]) ordered chronologically (oldest -> newest).
        """
        q = str(group_query or "").strip()
        q_low = q.lower()
        q_norm = self.normalize_contact_key(q)
        cutoff = time.time() - max(1, int(hours or 24)) * 3600.0
        lim = max(1, min(400, int(limit or 160)))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT DISTINCT chat_name, chat_jid, COUNT(*) AS cnt, MAX(created_at) AS last_ts
                    FROM chat_msg_index
                    WHERE is_group = 1 AND created_at >= ?
                    GROUP BY chat_name
                    ORDER BY last_ts DESC
                    """,
                    (cutoff,),
                )
                candidates = c.fetchall()
                if not candidates:
                    return "", []

                matched_name = ""
                if not q:
                    matched_name = candidates[0][0]
                else:
                    # 1. Exact case-insensitive match
                    for cname, cjid, cnt, lts in candidates:
                        if (cname or "").strip().lower() == q_low or (cjid or "").strip().lower() == q_low:
                            matched_name = cname
                            break
                    # 2. Substring match
                    if not matched_name:
                        for cname, cjid, cnt, lts in candidates:
                            if q_low in (cname or "").lower():
                                matched_name = cname
                                break
                    # 3. Alphanumeric normalized match (handles emojis/punctuation in group names)
                    if not matched_name and q_norm:
                        for cname, cjid, cnt, lts in candidates:
                            if q_norm in self.normalize_contact_key(cname):
                                matched_name = cname
                                break

                if not matched_name:
                    return "", []

                c.execute(
                    """
                    SELECT msg_id, chat_name, chat_jid, sender, text, created_at
                    FROM chat_msg_index
                    WHERE is_group = 1 AND LOWER(chat_name) = LOWER(?) AND created_at >= ? AND TRIM(text) != ''
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (matched_name, cutoff, lim),
                )
                rows = [
                    {
                        "msg_id": r[0] or "",
                        "chat_name": r[1] or matched_name,
                        "chat_jid": r[2] or "",
                        "sender": r[3] or "Someone",
                        "text": r[4] or "",
                        "created_at": float(r[5] or 0.0),
                    }
                    for r in c.fetchall()
                ]
                rows.reverse()  # Chronological order
                return matched_name, rows
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return "", []

    # --- AUTO COMMITMENT & PROMISE TRACKER ---
    @staticmethod
    def _commitment_row_to_dict(r):
        if not r:
            return None
        return {
            "id": int(r[0]),
            "created_at": float(r[1] or 0.0),
            "chat_name": r[2] or "",
            "chat_jid": r[3] or "",
            "is_group": bool(r[4]),
            "counterparty": r[5] or "",
            "source": r[6] or "owner_manual",
            "promise_text": r[7] or "",
            "raw_message": r[8] or "",
            "due_at": float(r[9] or 0.0),
            "due_label": r[10] or "",
            "status": r[11] or "open",
            "reminded_at": float(r[12] or 0.0),
            "completed_at": float(r[13] or 0.0),
        }

    def add_commitment(
        self,
        chat_name: str,
        promise_text: str,
        chat_jid: str = "",
        is_group: bool = False,
        counterparty: str = "",
        source: str = "owner_manual",
        raw_message: str = "",
        due_at: float = 0.0,
        due_label: str = "",
    ):
        c_chat = str(chat_name or "Personal").strip()[:120]
        c_prom = str(promise_text or "").strip()[:240]
        if not c_prom:
            return None
        c_jid = str(chat_jid or "").strip()[:140]
        c_party = str(counterparty or c_chat).strip()[:120]
        c_src = str(source or "owner_manual").strip().lower()[:32]
        if c_src not in ("owner_manual", "bot_reply", "owner_cmd"):
            c_src = "owner_manual"
        c_raw = str(raw_message or c_prom).strip()[:450]
        c_due = float(due_at or 0.0)
        c_dlbl = str(due_label or "").strip()[:80]
        now_ts = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                # Deduplicate identical/near-identical open commitments in the same chat within 2h
                c.execute(
                    """
                    SELECT id, created_at, chat_name, chat_jid, is_group, counterparty,
                           source, promise_text, raw_message, due_at, due_label, status,
                           reminded_at, completed_at
                    FROM commitments
                    WHERE LOWER(chat_name) = LOWER(?) AND status IN ('open', 'reminded') AND created_at >= ?
                    ORDER BY id DESC
                    LIMIT 10
                    """,
                    (c_chat, now_ts - 7200.0),
                )
                norm_new = self.normalize_contact_key(c_prom)
                for ex in c.fetchall():
                    if self.normalize_contact_key(ex[7]) == norm_new:
                        d = self._commitment_row_to_dict(ex)
                        d["_created_new"] = False
                        return d

                c.execute(
                    """
                    INSERT INTO commitments (
                        created_at, chat_name, chat_jid, is_group, counterparty,
                        source, promise_text, raw_message, due_at, due_label, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open')
                    """,
                    (
                        now_ts, c_chat, c_jid, 1 if is_group else 0, c_party,
                        c_src, c_prom, c_raw, c_due, c_dlbl,
                    ),
                )
                new_id = int(c.lastrowid)
                # Keep table tidy (max 300 entries)
                c.execute(
                    """
                    DELETE FROM commitments WHERE id NOT IN (
                        SELECT id FROM commitments ORDER BY id DESC LIMIT 300
                    )
                    """
                )
                conn.commit()
                c.execute(
                    """
                    SELECT id, created_at, chat_name, chat_jid, is_group, counterparty,
                           source, promise_text, raw_message, due_at, due_label, status,
                           reminded_at, completed_at
                    FROM commitments WHERE id = ?
                    """,
                    (new_id,),
                )
                d = self._commitment_row_to_dict(c.fetchone())
                if d:
                    d["_created_new"] = True
                return d
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return None

    def list_commitments(self, status: str = "all", limit: int = 60):
        st = str(status or "all").strip().lower()
        lim = max(1, min(200, int(limit or 60)))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if st == "active":
                    c.execute(
                        """
                        SELECT id, created_at, chat_name, chat_jid, is_group, counterparty,
                               source, promise_text, raw_message, due_at, due_label, status,
                               reminded_at, completed_at
                        FROM commitments
                        WHERE status IN ('open', 'reminded')
                        ORDER BY CASE WHEN due_at > 0 THEN due_at ELSE 9999999999 END ASC, id DESC
                        LIMIT ?
                        """,
                        (lim,),
                    )
                elif st in ("open", "reminded", "done", "dismissed"):
                    c.execute(
                        """
                        SELECT id, created_at, chat_name, chat_jid, is_group, counterparty,
                               source, promise_text, raw_message, due_at, due_label, status,
                               reminded_at, completed_at
                        FROM commitments
                        WHERE status = ?
                        ORDER BY id DESC
                        LIMIT ?
                        """,
                        (st, lim),
                    )
                else:
                    c.execute(
                        """
                        SELECT id, created_at, chat_name, chat_jid, is_group, counterparty,
                               source, promise_text, raw_message, due_at, due_label, status,
                               reminded_at, completed_at
                        FROM commitments
                        ORDER BY
                            CASE status WHEN 'open' THEN 0 WHEN 'reminded' THEN 1 ELSE 2 END ASC,
                            CASE WHEN due_at > 0 THEN due_at ELSE 9999999999 END ASC,
                            id DESC
                        LIMIT ?
                        """,
                        (lim,),
                    )
                return [self._commitment_row_to_dict(r) for r in c.fetchall()]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def get_due_commitments(self, now_ts: float = None, lead_sec: int = 300):
        t = float(now_ts if now_ts is not None else time.time())
        cutoff = t + max(0, int(lead_sec or 0))

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    SELECT id, created_at, chat_name, chat_jid, is_group, counterparty,
                           source, promise_text, raw_message, due_at, due_label, status,
                           reminded_at, completed_at
                    FROM commitments
                    WHERE status = 'open' AND due_at > 0 AND due_at <= ?
                    ORDER BY due_at ASC, id ASC
                    LIMIT 15
                    """,
                    (cutoff,),
                )
                return [self._commitment_row_to_dict(r) for r in c.fetchall()]
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def count_open_commitments(self) -> int:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT COUNT(*) FROM commitments WHERE status IN ('open', 'reminded')")
                row = c.fetchone()
                return int(row[0] or 0) if row else 0
            finally:
                conn.close()

        try:
            return int(self._execute_with_retry(op))
        except Exception:
            return 0

    def update_commitment_status(self, commitment_id, status: str, snooze_sec: int = 0) -> bool:
        try:
            cid = int(commitment_id)
        except Exception:
            return False
        st = str(status or "").strip().lower()
        if st not in ("open", "reminded", "done", "dismissed", "snooze"):
            return False
        now_ts = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if st == "snooze":
                    add_s = max(300, int(snooze_sec or 3600))
                    new_due = now_ts + add_s
                    wat_lbl = self.format_wat_time(new_due, include_date=True)
                    c.execute(
                        "UPDATE commitments SET status = 'open', due_at = ?, due_label = ? WHERE id = ?",
                        (new_due, f"Snoozed ({wat_lbl})", cid),
                    )
                elif st == "reminded":
                    c.execute(
                        "UPDATE commitments SET status = 'reminded', reminded_at = ? WHERE id = ?",
                        (now_ts, cid),
                    )
                elif st in ("done", "dismissed"):
                    c.execute(
                        "UPDATE commitments SET status = ?, completed_at = ? WHERE id = ?",
                        (st, now_ts, cid),
                    )
                else:
                    c.execute("UPDATE commitments SET status = 'open' WHERE id = ?", (cid,))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def delete_commitment(self, commitment_id) -> bool:
        try:
            cid = int(commitment_id)
        except Exception:
            return False

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM commitments WHERE id = ?", (cid,))
                ok = c.rowcount > 0
                conn.commit()
                return ok
            finally:
                conn.close()

        try:
            return bool(self._execute_with_retry(op))
        except Exception:
            return False

    def clear_commitments(self, only_completed: bool = True) -> int:
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if only_completed:
                    c.execute("DELETE FROM commitments WHERE status IN ('done', 'dismissed')")
                else:
                    c.execute("DELETE FROM commitments")
                n = int(c.rowcount or 0)
                conn.commit()
                return n
            finally:
                conn.close()

        try:
            return int(self._execute_with_retry(op))
        except Exception:
            return 0

    def add_known_face(self, name: str, image_path: str = "", embedding=None, source: str = "admin") -> dict:
        import json as _json
        clean_name = str(name or "").strip()[:40]
        norm_name = clean_name.lower()
        emb_json = _json.dumps(embedding) if embedding else ""
        now_ts = time.time()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute(
                    """
                    INSERT INTO known_faces (name, norm_name, image_path, embedding_json, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (clean_name, norm_name, str(image_path or ""), emb_json, str(source or "admin"), now_ts),
                )
                rid = int(c.lastrowid or 0)
                conn.commit()
                return rid
            finally:
                conn.close()

        rid = self._execute_with_retry(op)
        return {
            "id": rid,
            "name": clean_name,
            "norm_name": norm_name,
            "image_path": str(image_path or ""),
            "embedding": list(embedding) if embedding else [],
            "source": str(source or "admin"),
            "created_at": now_ts,
        }

    def list_known_faces(self, name: str = None) -> list:
        import json as _json
        norm_filter = str(name or "").strip().lower()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                if norm_filter:
                    c.execute(
                        "SELECT id, name, norm_name, image_path, embedding_json, source, created_at "
                        "FROM known_faces WHERE norm_name = ? ORDER BY created_at DESC, id DESC",
                        (norm_filter,),
                    )
                else:
                    c.execute(
                        "SELECT id, name, norm_name, image_path, embedding_json, source, created_at "
                        "FROM known_faces ORDER BY created_at DESC, id DESC"
                    )
                rows = []
                for r in c.fetchall():
                    emb = []
                    if r[4]:
                        try:
                            parsed = _json.loads(r[4])
                            if isinstance(parsed, list):
                                emb = parsed
                        except Exception:
                            emb = []
                    rows.append({
                        "id": int(r[0]),
                        "name": r[1],
                        "norm_name": r[2],
                        "image_path": r[3] or "",
                        "embedding": emb,
                        "source": r[5] or "admin",
                        "created_at": float(r[6] or 0.0),
                    })
                return rows
            finally:
                conn.close()

        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def delete_known_face(self, face_id=None, name: str = None) -> int:
        norm_name = str(name or "").strip().lower()

        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                paths = []
                if face_id is not None:
                    c.execute("SELECT image_path FROM known_faces WHERE id = ?", (int(face_id),))
                    paths = [r[0] for r in c.fetchall() if r[0]]
                    c.execute("DELETE FROM known_faces WHERE id = ?", (int(face_id),))
                elif norm_name:
                    c.execute(
                        "SELECT image_path FROM known_faces WHERE norm_name = ? OR lower(name) LIKE ?",
                        (norm_name, f"%{norm_name}%"),
                    )
                    paths = [r[0] for r in c.fetchall() if r[0]]
                    c.execute(
                        "DELETE FROM known_faces WHERE norm_name = ? OR lower(name) LIKE ?",
                        (norm_name, f"%{norm_name}%"),
                    )
                else:
                    return 0, []
                removed = int(c.rowcount or 0)
                conn.commit()
                return removed, paths
            finally:
                conn.close()

        try:
            removed, paths = self._execute_with_retry(op)
            for p in paths:
                try:
                    if p and os.path.isfile(p):
                        os.remove(p)
                except OSError:
                    pass
            return int(removed or 0)
        except Exception:
            return 0









