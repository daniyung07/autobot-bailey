#database.py

import sys
try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
except:
    pass

import sqlite3
import os
import time
from datetime import datetime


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
                            created_at REAL
                        )''')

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
    def get_api_keys(self):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("SELECT id, api_key, label, created_at FROM gemini_api_keys ORDER BY id ASC")
                rows = c.fetchall()
                return [
                    {"id": r[0], "api_key": r[1], "label": r[2] or "", "created_at": r[3]}
                    for r in rows
                ]
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return []

    def add_api_keys(self, entries):
        """Inserts a list of (api_key, label) tuples. Returns {'added': int, 'duplicates': int}."""
        now = time.time()
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                added = 0
                duplicates = 0
                for api_key, label in entries:
                    c.execute(
                        "INSERT OR IGNORE INTO gemini_api_keys (api_key, label, created_at) VALUES (?, ?, ?)",
                        (api_key, label or "", now),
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

    def delete_api_key(self, key_id):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM gemini_api_keys WHERE id = ?", (int(key_id),))
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def delete_api_key_by_value(self, api_key):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
                c.execute("DELETE FROM gemini_api_keys WHERE api_key = ?", (str(api_key),))
                conn.commit()
                return c.rowcount > 0
            finally:
                conn.close()
        try:
            return self._execute_with_retry(op)
        except Exception:
            return False

    def clear_api_keys(self):
        def op():
            conn = self._connect()
            try:
                c = conn.cursor()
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

