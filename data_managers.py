import threading
import os
import time
import re
from datetime import datetime, timezone, timedelta
import pandas as pd
from config import Config
from database import UdoDB

WAT_TZ = timezone(timedelta(hours=1))

# Initialize DB once
db = UdoDB()


# --- 1. MOOD & BATTERY MANAGER ---
class MoodManager:
    def __init__(self):
        saved_battery = db.get_state('battery', '100')
        self.current_battery = float(saved_battery)
        last_active = db.get_state('last_active_timestamp', str(time.time()))
        self.last_active_timestamp = float(last_active)
        self._calculate_recharge()

    def _calculate_recharge(self):
        now = time.time()
        elapsed_seconds = now - self.last_active_timestamp
        
        # Only recharge if at least a minute has passed to avoid spammy micro-recharges
        if elapsed_seconds > 60:
            elapsed_minutes = elapsed_seconds / 60.0
            recharge_amount = elapsed_minutes * 2  # Recharges 2% per minute of silence
            
            old_battery = self.current_battery
            self.current_battery = min(100, self.current_battery + recharge_amount)
            
            if self.current_battery > old_battery:
                # Update last active timestamp so it doesn't infinitely compound
                self.last_active_timestamp = now
                db.set_state('last_active_timestamp', str(now))
                db.set_state('battery', str(self.current_battery))
                print(f"   🔋 Recharged +{self.current_battery - old_battery:.1f}% during silence. Current: {self.current_battery:.1f}%")

    def drain_battery(self, amount=5):
        self.current_battery = max(0, self.current_battery - amount)
        db.set_state('battery', str(self.current_battery))
        db.set_state('last_active_timestamp', str(time.time()))
        print(f"   🔋 Battery Drained -{amount}%. Current: {self.current_battery:.1f}%")

    def get_mood_instruction(self, message_text, sender, is_admin=False):
        self._calculate_recharge()
        b = self.current_battery
        msg_lower = message_text.lower()

        # --- Aggressive Date & Time Injection ---
        now = datetime.now(WAT_TZ)
        current_date_str = now.strftime("%A, %B %d, %Y")
        time_context = f"(Today is {current_date_str})"

        is_vip_dm = any(v.lower() in sender.lower() for v in Config.DM_VIPS)
        if is_vip_dm:
            if b > 20:
                return f"**💖 MOOD: SIMP / LOYAL (VIP DETECTED)** {time_context}\n- Context: Talking to your favorite person.\n- Action: Be sweet, attentive."
            else:
                return f"**💖 MOOD: TIRED BUT TRYING (VIP DETECTED)** {time_context}\n- Context: Low battery, but it's your VIP.\n- Action: Be sweet but brief."

        if is_admin:
            return f"**😎 MOOD: CASUAL FRIEND (ADMIN DETECTED)** {time_context}\n- Context: The admin is speaking. Treat him as a peer/bro.\n- Action: Be direct and normal. NEVER use titles like 'Boss', 'Sir', or 'Admin'."

        is_gaming = any(k in msg_lower for k in Config.GAMING_KEYWORDS + Config.MATCH_REQUEST_WORDS)
        if is_gaming:
            if b > 50:
                return f"**🔥 MOOD: TOXIC GAMER (HIGH ENERGY)** {time_context}\n- Action: Be cocky, confident, slightly toxic."
            else:
                return f"**🎮 MOOD: SALTY/TIRED GAMER (LOW BATTERY)** {time_context}\n- Action: Blame network, refuse matches."

        if b > 80:
            return f"**⚡ MOOD: GOOD ENERGY (BATTERY {int(b)}%)** {time_context}\n- Action: Lively, sharp, and natural (follow the chat's language mirror / no-pidgin rule — never force heavy Pidgin or spam emojis)."
        elif b > 30:
            return f"**😎 MOOD: CHILL STUDENT (BATTERY {int(b)}%)** {time_context}\n- Action: Standard vibe. Cool, calm, and natural."
        else:
            return f"**🔋 MOOD: LOW BATTERY / TIRED (BATTERY {int(b)}%)** {time_context}\n- Action: Tired. Give short, brief replies."


_excel_lock = threading.Lock()

# --- 2. CONTACT MANAGER ---
class ContactManager:
    def __init__(self, data_manager=None):
        self.data_manager = data_manager

    @staticmethod
    def _normalize_phone(raw_phone):
        if not raw_phone: return ""
        digits = re.sub(r'\D', '', str(raw_phone))
        if len(digits) >= 10:
            return digits[-10:]
        return digits

    def find_contact(self, identifier):
        if not identifier: return None
        df = DataManager.get_contact_df()
        if df is None or df.empty:
            return None

        clean_id = str(identifier).strip()
        norm_digits = self._normalize_phone(clean_id)

        for idx, row in df.iterrows():
            row_phone = str(row.get('Phone Numbers', ''))
            row_full = str(row.get('Full Name', '')).strip()
            row_wa = str(row.get('WhatsApp Name', '')).strip()
            row_nick = str(row.get('Nicknames', '')).strip()

            # Phone match
            if norm_digits and len(norm_digits) >= 8:
                row_digits = self._normalize_phone(row_phone)
                if row_digits and (norm_digits in row_digits or row_digits in norm_digits):
                    return {'index': idx, 'row': row}

            # Name match (case-insensitive)
            clean_lower = clean_id.lower()
            if row_full and row_full != 'nan' and row_full.lower() == clean_lower:
                return {'index': idx, 'row': row}
            if row_wa and row_wa != 'nan' and row_wa.lower() == clean_lower:
                return {'index': idx, 'row': row}
            if row_nick and row_nick != 'nan' and clean_lower in [n.strip().lower() for n in row_nick.split(',')]:
                return {'index': idx, 'row': row}

        return None

    def resolve_name(self, raw_contact_name):
        hit = self.find_contact(raw_contact_name)
        if hit:
            row = hit['row']
            full_name = str(row.get('Full Name', '')).strip()
            wa_name = str(row.get('WhatsApp Name', '')).strip()
            if full_name and full_name.lower() not in ['nan', 'unknown', 'no number']:
                return full_name, True
            if wa_name and wa_name.lower() not in ['nan', 'unknown', 'no number']:
                return wa_name, True

        name, gender = db.get_contact(raw_contact_name)
        if name:
            return name, True

        digits = re.sub(r'\D', '', str(raw_contact_name))
        if len(digits) >= 8:
            return raw_contact_name, False

        return raw_contact_name, True

    def check_or_add_dm_contact(self, contact, sender):
        """
        Ensures any incoming DM is recorded in contact_list.xlsx.
        RULE: Does NOT force the user for a name. If unknown, saves as phone number and WhatsApp name.
        """
        hit = self.find_contact(contact) or self.find_contact(sender)
        if hit:
            return hit['row'].to_dict()

        # Extract phone & WhatsApp name
        phone = ""
        c_digits = re.sub(r'\D', '', str(contact))
        s_digits = re.sub(r'\D', '', str(sender))

        if len(c_digits) >= 8:
            phone = str(contact).strip()
        elif len(s_digits) >= 8:
            phone = str(sender).strip()

        wa_name = ""
        if sender and sender not in ["Unknown", "Me"] and not re.match(r'^\+?\d[\d\s\-]{7,15}$', str(sender)):
            wa_name = str(sender).strip()
        elif contact and not re.match(r'^\+?\d[\d\s\-]{7,15}$', str(contact)):
            wa_name = str(contact).strip()

        full_name = wa_name if wa_name else (phone if phone else "Unknown")
        final_phone = phone if phone else "No Number"
        final_wa = wa_name if wa_name else "Unknown"

        file_path = getattr(Config, 'CONTACT_LIST_FILE', 'contact_list.xlsx')

        with _excel_lock:
            try:
                if os.path.exists(file_path):
                    df = pd.read_excel(file_path)
                else:
                    df = pd.DataFrame(columns=['Full Name', 'Phone Numbers', 'Nicknames', 'WhatsApp Name', 'Post', 'Gender'])

                new_entry = {
                    'Full Name': full_name,
                    'Phone Numbers': final_phone,
                    'Nicknames': '',
                    'WhatsApp Name': final_wa,
                    'Post': 'Contact',
                    'Gender': 'Unknown'
                }
                df = pd.concat([df, pd.DataFrame([new_entry])], ignore_index=True)
                df.to_excel(file_path, index=False)
                print(f"   📇 [Contact List] Added new DM contact to {file_path}: Name='{full_name}', Phone='{final_phone}', WA='{final_wa}'")
            except Exception as e:
                print(f"   ⚠️ Error saving contact to Excel: {e}")

        if final_phone != "No Number":
            db.save_contact(final_phone, full_name, gender="Unknown")

        DataManager.reload()
        return new_entry

    # --- ORIGINAL CODE (COMMENTED OUT) ---
    # def update_contact_info(self, contact_identifier, sender_name=None, name=None, gender=None, post=None, nickname=None):
    #     """
    #     Updates contact information in contact_list.xlsx without hallucination.
    #     Called when a user explicitly provides their name, gender, or role.
    #     """
    #     hit = self.find_contact(contact_identifier) or (self.find_contact(sender_name) if sender_name else None)
    #     file_path = getattr(Config, 'CONTACT_LIST_FILE', 'contact_list.xlsx')
    #
    #     with _excel_lock:
    #         try:
    #             if os.path.exists(file_path):
    #                 df = pd.read_excel(file_path)
    #             else:
    #                 return
    #
    #             target_idx = None
    #             if hit:
    #                 target_idx = hit['index']
    #             else:
    #                 self.check_or_add_dm_contact(contact_identifier, sender_name or "")
    #                 df = pd.read_excel(file_path)
    #                 target_idx = len(df) - 1
    #
    #             if target_idx is not None and 0 <= target_idx < len(df):
    #                 if name and str(name).strip() and str(name).upper() != "NONE":
    #                     df.at[target_idx, 'Full Name'] = str(name).strip().title()
    #                 if gender and str(gender).strip().capitalize() in ["Male", "Female"]:
    #                     df.at[target_idx, 'Gender'] = str(gender).strip().capitalize()
    #                 if post and str(post).strip() and str(post).upper() != "NONE":
    #                     df.at[target_idx, 'Post'] = str(post).strip()
    #                 if nickname and str(nickname).strip() and str(nickname).upper() != "NONE":
    #                     df.at[target_idx, 'Nicknames'] = str(nickname).strip()
    #
    #                 df.to_excel(file_path, index=False)
    #                 updated_name = df.at[target_idx, 'Full Name']
    #                 updated_phone = df.at[target_idx, 'Phone Numbers']
    #                 updated_gender = df.at[target_idx, 'Gender']
    #                 print(f"   📇 [Contact List] Updated {file_path}: Name='{updated_name}', Gender='{updated_gender}', Phone='{updated_phone}'")
    #
    #                 if updated_phone and str(updated_phone) != 'nan' and str(updated_phone) != 'No Number':
    #                     db.save_contact(str(updated_phone), str(updated_name), gender=str(updated_gender))
    #
    #         except Exception as e:
    #             print(f"   ⚠️ Error updating contact in Excel: {e}")
    #
    #     DataManager.reload()

    # --- UPDATED IMPLEMENTATION (WITH PHONE SUPPORT) ---
    def update_contact_info(self, contact_identifier, sender_name=None, name=None, phone=None, gender=None, post=None, nickname=None):
        """
        Updates contact information in contact_list.xlsx without hallucination.
        Called when a user explicitly provides their name, phone, gender, or role.
        """
        hit = self.find_contact(contact_identifier) or (self.find_contact(sender_name) if sender_name else None)
        file_path = getattr(Config, 'CONTACT_LIST_FILE', 'contact_list.xlsx')

        with _excel_lock:
            try:
                if os.path.exists(file_path):
                    df = pd.read_excel(file_path)
                else:
                    return

                target_idx = None
                if hit:
                    target_idx = hit['index']
                else:
                    self.check_or_add_dm_contact(contact_identifier, sender_name or "")
                    df = pd.read_excel(file_path)
                    target_idx = len(df) - 1

                if target_idx is not None and 0 <= target_idx < len(df):
                    if name and str(name).strip() and str(name).upper() != "NONE":
                        df.at[target_idx, 'Full Name'] = str(name).strip().title()
                    if phone and str(phone).strip() and str(phone).upper() != "NONE":
                        df.at[target_idx, 'Phone Numbers'] = str(phone).strip()
                    if gender and str(gender).strip().capitalize() in ["Male", "Female"]:
                        df.at[target_idx, 'Gender'] = str(gender).strip().capitalize()
                    if post and str(post).strip() and str(post).upper() != "NONE":
                        df.at[target_idx, 'Post'] = str(post).strip()
                    if nickname and str(nickname).strip() and str(nickname).upper() != "NONE":
                        df.at[target_idx, 'Nicknames'] = str(nickname).strip()

                    df.to_excel(file_path, index=False)
                    updated_name = df.at[target_idx, 'Full Name']
                    updated_phone = df.at[target_idx, 'Phone Numbers']
                    updated_gender = df.at[target_idx, 'Gender']
                    print(f"   📇 [Contact List] Updated {file_path}: Name='{updated_name}', Gender='{updated_gender}', Phone='{updated_phone}'")

                    if updated_phone and str(updated_phone) != 'nan' and str(updated_phone) != 'No Number':
                        db.save_contact(str(updated_phone), str(updated_name), gender=str(updated_gender))

            except Exception as e:
                print(f"   ⚠️ Error updating contact in Excel: {e}")

        DataManager.reload()

    def save_new_identity(self, phone, name, nickname=None, gender="Unknown", post="Contact"):
        """
        Saves or updates a contact identity directly in contact_list.xlsx and SQLite DB.
        Called by AI Brain, Admin command, or auto-detection.
        """
        file_path = getattr(Config, 'CONTACT_LIST_FILE', 'contact_list.xlsx')
        clean_phone = str(phone).strip() if phone else "No Number"
        clean_name = str(name).strip().title() if name else "Unknown"

        with _excel_lock:
            try:
                if os.path.exists(file_path):
                    df = pd.read_excel(file_path)
                else:
                    df = pd.DataFrame(columns=['Full Name', 'Phone Numbers', 'Nicknames', 'WhatsApp Name', 'Post', 'Gender'])

                target_idx = None
                hit = self.find_contact(clean_name) or (self.find_contact(clean_phone) if clean_phone != "No Number" else None)
                if hit:
                    target_idx = hit['index']
                else:
                    for idx, row in df.iterrows():
                        row_full = str(row.get('Full Name', '')).strip().lower()
                        row_wa = str(row.get('WhatsApp Name', '')).strip().lower()
                        if clean_name.lower() in [row_full, row_wa]:
                            target_idx = idx
                            break

                if target_idx is not None and 0 <= target_idx < len(df):
                    if clean_phone and clean_phone != "No Number":
                        df.at[target_idx, 'Phone Numbers'] = clean_phone
                    if clean_name and clean_name != "Unknown":
                        df.at[target_idx, 'Full Name'] = clean_name
                    if gender and gender != "Unknown":
                        df.at[target_idx, 'Gender'] = gender
                    if nickname:
                        df.at[target_idx, 'Nicknames'] = nickname
                    print(f"   📇 [Contact List] Updated existing contact: {clean_name} -> {clean_phone}")
                else:
                    new_entry = {
                        'Full Name': clean_name,
                        'Phone Numbers': clean_phone,
                        'Nicknames': nickname or '',
                        'WhatsApp Name': clean_name,
                        'Post': post,
                        'Gender': gender
                    }
                    df = pd.concat([df, pd.DataFrame([new_entry])], ignore_index=True)
                    print(f"   📇 [Contact List] Created new contact: {clean_name} -> {clean_phone}")

                df.to_excel(file_path, index=False)
                if clean_phone != "No Number":
                    db.save_contact(clean_phone, clean_name, gender=gender)
            except Exception as e:
                print(f"   ⚠️ Error saving contact to Excel: {e}")

        DataManager.reload()
        return True


# --- 3. SCHEDULE MANAGER ---
class ScheduleManager:
    def add_event(self, event, category, date_str, time_str, note):
        success = db.add_event(event, category, date_str, time_str, note)
        if success:
            print(f"   📅 Event Saved to DB: {event} @ {time_str}")
        return success

    def get_upcoming_events(self):
        return db.get_upcoming_events()


# --- 4. DATA MANAGER ---
class DataManager:
    _class_names_cache = None
    _combined_knowledge_cache = None
    _contact_df = None
    _lock = threading.Lock()

    def __init__(self):
        self.contacts = ContactManager(self)
        if DataManager._contact_df is None:
            DataManager._load_contact_data()

    @classmethod
    def reload(cls):
        with cls._lock:
            cls._contact_df = None
            cls._class_names_cache = None
            cls._combined_knowledge_cache = None
        cls._load_contact_data()

    @classmethod
    def get_contact_df(cls):
        if cls._contact_df is None:
            cls._load_contact_data()
        return cls._contact_df

    @classmethod
    def _load_contact_data(cls):
        cls._class_names_cache = set()
        text = ""

        # --- COURSE KNOWLEDGE ---
        if hasattr(Config, 'COURSE_KNOWLEDGE'):
            text += "*** UNN MECHATRONICS 300L COURSES ***\n"
            for code, title in Config.COURSE_KNOWLEDGE.items():
                text += f"- {code}: {title}\n"
            text += "\n"

        contact_file = getattr(Config, 'CONTACT_LIST_FILE', 'contact_list.xlsx')
        if not os.path.exists(contact_file):
            if hasattr(Config, 'CLASS_LIST_FILE') and os.path.exists(Config.CLASS_LIST_FILE):
                contact_file = Config.CLASS_LIST_FILE

        if os.path.exists(contact_file):
            try:
                if contact_file.endswith('.csv'):
                    df = pd.read_csv(contact_file)
                else:
                    df = pd.read_excel(contact_file)

                cls._contact_df = df

                text += "*** CONTACT LIST (STUDENTS & CONTACTS) ***\n"
                for _, row in df.head(300).iterrows():
                    full_name = str(row.get('Full Name', '')).strip().lower()
                    wa_name = str(row.get('WhatsApp Name', '')).strip().lower()
                    nick = str(row.get('Nicknames', '')).strip().lower()

                    if full_name and full_name != 'nan' and full_name != 'unknown':
                        cls._class_names_cache.add(full_name)
                        cls._class_names_cache.add(full_name.split()[0])

                    if wa_name and wa_name != 'nan' and wa_name != 'unknown':
                        cls._class_names_cache.add(wa_name)
                        clean_wa = ''.join(c for c in wa_name if c.isalnum() or c.isspace())
                        cls._class_names_cache.add(clean_wa.strip())

                    if nick and nick != 'nan':
                        for n in nick.split(','):
                            n_clean = n.strip().lower()
                            if n_clean: cls._class_names_cache.add(n_clean)

                    name = str(row.get('Full Name', 'Unknown'))
                    wa_display = str(row.get('WhatsApp Name', 'Unknown'))
                    phone = str(row.get('Phone Numbers', 'No Number'))
                    post = str(row.get('Post', 'Contact'))
                    gender = str(row.get('Gender', 'Unknown'))

                    if phone == 'nan': phone = "No Number"
                    if wa_display == 'nan': wa_display = "Unknown"
                    if gender == 'nan': gender = "Unknown"

                    text += f"- Name: {name} (Saved: {wa_display}) | Gender: {gender} | Post: {post} | Phone: {phone}\n"

                print(f"   👥 Loaded {len(cls._class_names_cache)} names from Contact List ({len(df)} total contacts).")
            except Exception as e:
                print(f"   ⚠️ Error loading contact list: {e}")
                cls._contact_df = pd.DataFrame()

        cls._combined_knowledge_cache = text

    def get_class_names_set(self):
        if DataManager._class_names_cache is None:
            DataManager._load_contact_data()
        return DataManager._class_names_cache

    def get_combined_knowledge(self):
        if DataManager._combined_knowledge_cache is None:
            DataManager._load_contact_data()
        return DataManager._combined_knowledge_cache

    def get_relevant_knowledge(self, chat_name: str = "", message: str = "", max_contacts: int = 12, max_chars: int = 1600) -> str:
        """
        Returns a token-efficient knowledge block for a single turn:
        - Includes UNN course list only when the chat/message looks academic/school-related.
        - Includes only contact-list rows relevant to the current chat/message (instead of dumping 300 rows every turn).
        """
        if DataManager._contact_df is None:
            DataManager._load_contact_data()

        parts = []
        combined_low = f"{chat_name} {message}".lower()

        academic_trigger = bool(
            re.search(r"\b(?:[a-z]{3}\s?\d{3}|course|exam|test|quiz|lecture|class|assignment|homework|dept|department|unn|mechatronics|faculty|lab|project|gp|cgpa|result|carryover)\b", combined_low)
        )
        if academic_trigger and hasattr(Config, "COURSE_KNOWLEDGE"):
            course_lines = [f"- {code}: {title}" for code, title in Config.COURSE_KNOWLEDGE.items()]
            parts.append("*** UNN MECHATRONICS 300L COURSES ***\n" + "\n".join(course_lines))

        df = DataManager._contact_df
        if df is not None and not df.empty:
            tokens = [t for t in re.findall(r"[a-z0-9]{3,}", combined_low) if len(t) >= 3]
            matched_rows = []
            if len(df) <= max_contacts:
                matched_rows = [row for _, row in df.iterrows()]
            elif tokens:
                for _, row in df.iterrows():
                    hay = " ".join(
                        str(row.get(col, "") or "").lower()
                        for col in ("Full Name", "WhatsApp Name", "Nicknames", "Post", "Phone Numbers")
                    )
                    if any(tok in hay for tok in tokens):
                        matched_rows.append(row)
                        if len(matched_rows) >= max_contacts:
                            break
            if matched_rows:
                c_lines = ["*** RELEVANT CONTACTS ***"]
                for row in matched_rows:
                    name = str(row.get("Full Name", "Unknown"))
                    wa_display = str(row.get("WhatsApp Name", "Unknown"))
                    phone = str(row.get("Phone Numbers", "No Number"))
                    post = str(row.get("Post", "Contact"))
                    gender = str(row.get("Gender", "Unknown"))
                    if phone == "nan":
                        phone = "No Number"
                    if wa_display == "nan":
                        wa_display = "Unknown"
                    if gender == "nan":
                        gender = "Unknown"
                    c_lines.append(f"- {name} ({wa_display}) | {gender} | {post} | {phone}")
                parts.append("\n".join(c_lines))

        out = "\n\n".join(parts)
        return out[:max_chars] if len(out) > max_chars else out


# --- 5. HISTORY MANAGER ---
class HistoryManager:
    def __init__(self):
        self.ensure_logs_dir()
        # CRITICAL FIX: Attach the database so memory compression can save!
        self.db = db

    def ensure_logs_dir(self):
        if not os.path.exists(Config.LOGS_DIR):
            os.makedirs(Config.LOGS_DIR)

    @staticmethod
    def _sanitize_filename(name):
        clean = re.sub(r'[\\/*?:"<>|]', "", str(name)).strip()
        # --- FIX: TRUNCATE FILENAME ---
        # Windows has a file path limit. If the group has 50 names, it crashes.
        # We limit the filename to 100 characters.
        if len(clean) > 100:
            clean = clean[:100]
        return clean if clean else "Unknown_Chat"

    def get_recent_contacts(self, limit=5):
        try:
            if not os.path.exists(Config.LOGS_DIR):
                return ""
            files = [f for f in os.listdir(Config.LOGS_DIR) if f.endswith(".txt")]
            files.sort(key=lambda x: os.path.getmtime(os.path.join(Config.LOGS_DIR, x)), reverse=True)
            recent = []
            for f in files[:limit]:
                name = f.replace(".txt", "")
                mod_time = os.path.getmtime(os.path.join(Config.LOGS_DIR, f))
                time_str = datetime.fromtimestamp(mod_time).strftime("%H:%M")
                recent.append(f"{name} (Active at {time_str})")
            if recent:
                return "*** RECENT ACTIVE CHATS (Meta Data) ***\n" + "\n".join([f"- {r}" for r in recent])
            return ""
        except Exception:
            return ""

    def get_recent_chat_summaries(self, limit=3, lines_per_chat=25):
        try:
            if not os.path.exists(Config.LOGS_DIR): return ""
            files = [f for f in os.listdir(Config.LOGS_DIR) if f.endswith(".txt")]
            files.sort(key=lambda x: os.path.getmtime(os.path.join(Config.LOGS_DIR, x)), reverse=True)
            summary_text = "*** ADMIN CONTEXT: CONTENT OF OTHER RECENT CHATS ***\n"
            found_any = False
            user_manager = UserManager()

            for f in files[:limit]:
                name = f.replace(".txt", "")
                filepath = os.path.join(Config.LOGS_DIR, f)
                facts = user_manager.get_facts(name)
                if facts:
                    facts = facts.replace("*** BACKGROUND CONTEXT FOR ", "Facts about ").replace(" ***", ":")

                try:
                    with open(filepath, "r", encoding="utf-8") as file:
                        all_lines = file.readlines()
                        last_lines = all_lines[-lines_per_chat:]
                        if last_lines:
                            summary_text += f"\n--- Recent Chat with {name} ---\n"
                            if facts: summary_text += f"{facts}\n"
                            summary_text += "".join(last_lines)
                            found_any = True
                except:
                    pass
            return summary_text if found_any else ""
        except Exception:
            return ""

    def get_connected_chat_context(
        self,
        current_chat: str,
        query_text: str = "",
        sender: str = "",
        is_group: bool = False,
        recent_chats_limit: int = 3,
        lines_per_recent_chat: int = 4,
        max_search_hits: int = 10,
        max_chars: int = 3400,
    ) -> str:
        """
        Connects ALL chats (DMs + Groups + Admin) into shared live memory:
        1. Open cross-chat relays (so when a target replies, Udo reports back to the requester).
        2. Bidirectional Person Link (with nickname aliases like dave<->david, emma<->emmanuel)
           plus recent Visual/Media memories from or involving that person across groups & DMs.
        3. Semantic cross-chat entity & keyword search (expands money/receipt/plan/media cues so
           e.g. 'Money wey I send nko?' finds an OPay ₦14,000 receipt posted earlier in IT settings).
        4. Cross-chat Visual & Key Events pulse (recent [Visual Memory], receipts, transfers, voice notes)
           + recent multi-chat pulse across top active chats.
        """
        sections = []
        cur_clean = re.sub(r"[^a-z0-9]", "", str(current_chat or "").lower())
        cur_san = self._sanitize_filename(current_chat or "").lower()

        # --- 1. OPEN CROSS-CHAT RELAYS ---
        try:
            incoming_relays = self.db.get_open_relays_for_target(current_chat or "")
            if incoming_relays:
                r_lines = ["*** 🔗 ACTIVE CROSS-CHAT RELAY (SOMEONE ASKED YOU TO CHECK WITH THIS CHAT) ***"]
                for rel in incoming_relays[:3]:
                    r_lines.append(
                        f"- Relay #{rel['id']}: '{rel['requester_chat']}' (sender: {rel['requester_sender'] or rel['requester_chat']}) "
                        f"asked you to message this chat -> you sent: \"{rel['sent_message'][:140]}\". "
                        f"If this chat's latest message answers that request, reply naturally here AND include "
                        f"`[CROSS_CHAT_SEND: {rel['requester_chat']} | <concise natural update with their answer>]` to report back!"
                    )
                sections.append("\n".join(r_lines))

            outgoing_relays = self.db.get_open_relays_for_requester(current_chat or "")
            if outgoing_relays:
                o_lines = ["*** 🔗 OPEN CROSS-CHAT REQUESTS YOU ARE TRACKING FOR THIS CHAT ***"]
                for rel in outgoing_relays[:3]:
                    o_lines.append(
                        f"- You messaged '{rel['target_chat']}': \"{rel['sent_message'][:140]}\" (waiting for reply / check their recent lines below)."
                    )
                sections.append("\n".join(o_lines))
        except Exception:
            pass

        if not os.path.exists(Config.LOGS_DIR):
            return "\n\n".join(sections)

        try:
            files = [f for f in os.listdir(Config.LOGS_DIR) if f.endswith(".txt")]
            files.sort(key=lambda x: os.path.getmtime(os.path.join(Config.LOGS_DIR, x)), reverse=True)
        except Exception:
            return "\n\n".join(sections)

        # Extract meaningful search tokens from query_text
        stopwords = {
            "the", "and", "for", "that", "this", "with", "from", "have", "just", "like", "what",
            "when", "where", "who", "why", "how", "you", "your", "they", "them", "their", "she",
            "him", "her", "his", "our", "are", "was", "were", "will", "would", "could", "should",
            "can", "did", "does", "done", "been", "being", "about", "into", "over", "after", "then",
            "than", "also", "very", "much", "some", "more", "most", "make", "made", "know", "think",
            "tell", "ask", "asked", "said", "says", "please", "abeg", "wetin", "dey",
            "una", "wey", "don", "shey", "abi", "sef", "sha", "omo", "bro", "guy", "man", "boss",
            "okay", "yeah", "yes", "nah", "not", "but", "all", "any", "get", "got", "one", "two",
            "check", "help", "message", "text", "reply", "chat", "talk", "talking", "photo", "voice",
            "note", "image", "attached", "quoting", "replying", "ever", "want", "whatever", "class",
            "rep", "group", "admin", "system", "unknown", "nko", "con", "oga", "ogaaa",
        }

        _NICKNAME_ALIASES = {
            "dave": ("david",),
            "david": ("dave",),
            "emma": ("emmanuel", "oselukwue", "oselukwe"),
            "emmanuel": ("emma", "oselukwue", "oselukwe"),
            "oselukwe": ("oselukwue", "emmanuel", "emma"),
            "oselukwue": ("oselukwe", "emmanuel", "emma"),
            "dani": ("daniel", "udochukwu"),
            "daniel": ("dani", "udochukwu"),
            "chris": ("christian", "christopher"),
            "sam": ("samuel", "sammy"),
            "sammy": ("samuel", "sam"),
            "samuel": ("sam", "sammy"),
            "mike": ("michael",),
            "joe": ("joseph",),
            "joseph": ("joe",),
            "ben": ("benjamin",),
            "phil": ("philip", "phillip"),
            "philip": ("phillip", "phil"),
            "phillip": ("philip", "phil"),
            "alex": ("alexander",),
            "josh": ("joshua",),
            "dan": ("daniel",),
        }

        _SEMANTIC_EXPANSIONS = {
            "money": ("receipt", "opay", "palmpay", "moniepoint", "kuda", "transfer", "ngn", "₦", "amount", "successful", "payment", "sent", "paid"),
            "cash": ("receipt", "opay", "palmpay", "moniepoint", "transfer", "ngn", "₦", "amount", "money", "paid"),
            "pay": ("receipt", "opay", "palmpay", "moniepoint", "transfer", "ngn", "₦", "amount", "paid", "payment", "plan", "card"),
            "paid": ("receipt", "opay", "palmpay", "moniepoint", "transfer", "ngn", "₦", "amount", "successful", "payment"),
            "send": ("receipt", "opay", "transfer", "ngn", "₦", "amount", "sent"),
            "sent": ("receipt", "opay", "transfer", "ngn", "₦", "amount", "successful"),
            "transfer": ("receipt", "opay", "palmpay", "moniepoint", "kuda", "ngn", "₦", "amount", "successful", "bank"),
            "alert": ("receipt", "opay", "palmpay", "moniepoint", "transfer", "ngn", "₦", "amount", "successful"),
            "receipt": ("opay", "palmpay", "moniepoint", "kuda", "transfer", "ngn", "₦", "amount", "successful"),
            "opay": ("receipt", "transfer", "ngn", "₦", "amount", "successful", "account"),
            "aza": ("account", "opay", "palmpay", "moniepoint", "kuda", "bank", "transfer", "receipt"),
            "card": ("expired", "payment", "google", "plan", "pay", "transfer"),
            "plan": ("google", "gemini", "family", "manager", "pro", "storage", "ngn", "14,250", "28,500", "invitation"),
            "gemini": ("google", "plan", "pro", "family", "manager", "storage", "14,250", "28,500", "invitation"),
            "subscription": ("plan", "google", "gemini", "family", "manager", "paid", "receipt", "ngn", "renew"),
            "buy": ("bought", "paid", "payment", "receipt", "transfer", "ngn", "₦", "amount", "plan", "price", "manager"),
            "bought": ("buy", "paid", "payment", "receipt", "transfer", "ngn", "₦", "amount", "plan", "price", "manager"),
            "purchase": ("bought", "buy", "paid", "payment", "receipt", "transfer", "ngn", "₦", "plan", "manager"),
            "purchased": ("bought", "buy", "paid", "payment", "receipt", "transfer", "ngn", "₦", "plan", "manager"),
            "email": ("gmail", "family", "invitation", "google", "account"),
            "gmail": ("email", "family", "invitation", "google", "account"),
            "family": ("google", "invitation", "email", "plan", "oselukwue", "david", "joseph"),
            "screenshot": ("visual memory", "image", "receipt", "google"),
        }

        def _extract_name_tokens(raw_name: str) -> list:
            toks = []
            for w in re.findall(r"[a-zA-Z]{4,}", str(raw_name or "").lower()):
                if w not in stopwords and w not in toks:
                    toks.append(w)
                for alias in _NICKNAME_ALIASES.get(w, ()):
                    if alias not in toks:
                        toks.append(alias)
            return toks[:6]

        raw_tokens = re.findall(r"[a-zA-Z0-9]{3,}", str(query_text or "").lower())
        query_tokens = []
        seen_tok = set()
        for tok in raw_tokens:
            if tok in stopwords or tok in seen_tok:
                continue
            seen_tok.add(tok)
            query_tokens.append(tok)
            for alias in _NICKNAME_ALIASES.get(tok, ()):
                if alias not in seen_tok:
                    seen_tok.add(alias)
                    query_tokens.append(alias)
        query_tokens = query_tokens[:14]

        # Build semantic expansion tokens for money/receipt/plan/card queries
        semantic_tokens = []
        seen_sem = set(query_tokens)
        q_low_full = str(query_text or "").lower()
        for trigger_kw, extras in _SEMANTIC_EXPANSIONS.items():
            if trigger_kw in query_tokens or re.search(rf"\b{re.escape(trigger_kw)}\b", q_low_full):
                for ex in extras:
                    if ex not in seen_sem:
                        seen_sem.add(ex)
                        semantic_tokens.append(ex)
        is_money_query = any(
            k in q_low_full for k in ("money", "cash", "pay", "paid", "buy", "bought", "purchase", "purchased", "subscribed", "transfer", "receipt", "opay", "alert", "aza", "14k", "14000", "14,000", "owe", "refund", "balance")
        ) or bool(re.search(r"\b(?:send|sent)\b", q_low_full) and any(k in q_low_full for k in ("money", "cash", "am", "nko", "pay", "alert", "receipt")))

        other_files = []
        for f in files:
            base = f[:-4]
            b_clean = re.sub(r"[^a-z0-9]", "", base.lower())
            if base.lower() == cur_san or (cur_clean and b_clean == cur_clean):
                continue
            other_files.append((base, os.path.join(Config.LOGS_DIR, f)))

        # Pre-load tail lines of the top 30 recently active chats once (fast, small files)
        loaded_chats = []
        for c_name, c_path in other_files[:30]:
            try:
                with open(c_path, "r", encoding="utf-8", errors="ignore") as fh:
                    lines = [ln.strip() for ln in fh.readlines()[-200:] if ln.strip()]
                loaded_chats.append((c_name, lines))
            except Exception:
                continue

        _KEY_EVENT_MARKERS = (
            "[visual memory", "[video memory", "[owner photo", "receipt", "opay",
            "palmpay", "moniepoint", "kuda", "₦", "ngn ", "transaction", "successful",
            "invitation", "google family", "google one", "google ai pro",
        )

        # --- 1B. BIDIRECTIONAL PERSON LINK (DM <-> GROUP FOR THE ACTIVE CONVERSATION PARTNER) ---
        person_link_blocks = []
        linked_chat_names = set()
        person_name = str(sender or "").strip() if is_group else str(current_chat or "").strip()
        person_tokens = _extract_name_tokens(person_name)
        person_clean = re.sub(r"[^a-z0-9]", "", person_name.lower())

        if person_tokens and person_name.lower() not in ("nexus-prime", "admin", "me", "you"):
            if is_group:
                # In a Group replying to Sender X -> pull X's DM history if available
                for c_name, lines in loaded_chats:
                    c_clean = re.sub(r"[^a-z0-9]", "", c_name.lower())
                    c_words = set(re.findall(r"[a-z0-9]{4,}", c_name.lower()))
                    if (person_clean and c_clean == person_clean) or any(
                        pt in c_words or (len(pt) >= 4 and pt in c_clean) for pt in person_tokens
                    ):
                        sub_dm = [ln for ln in lines if not ln.endswith(": [Sticker]")]
                        key_dm = [ln for ln in sub_dm[-100:] if any(m in ln.lower() for m in _KEY_EVENT_MARKERS)][-3:]
                        tail = sub_dm[-8:]
                        merged_dm = []
                        for ln in key_dm + tail:
                            if ln not in merged_dm:
                                merged_dm.append(ln)
                        if merged_dm:
                            linked_chat_names.add(c_name)
                            person_link_blocks.append(
                                f"--- DM with {c_name} ---\n" + "\n".join(ln[:260] for ln in merged_dm[-10:])
                            )
                        break
            else:
                # In a DM with Person X -> pull X's recent lines (+ adjacent replies & visual/receipt events) from active groups
                for c_name, lines in loaded_chats[:15]:
                    sub_lines = [ln for ln in lines if not ln.endswith(": [Sticker]")]
                    if not sub_lines:
                        continue
                    recent_slice = sub_lines[-150:]
                    hit_indices = []
                    key_event_indices = []
                    for idx_ln, ln in enumerate(recent_slice):
                        ln_low = ln.lower()
                        has_person = any(pt in ln_low for pt in person_tokens)
                        is_key_ev = any(m in ln_low for m in _KEY_EVENT_MARKERS)
                        if has_person:
                            hit_indices.append(idx_ln)
                            if is_key_ev or "[image attached]" in ln_low:
                                key_event_indices.append(idx_ln)
                    if hit_indices:
                        chosen_idx = set()
                        # Always preserve key visual/receipt events from/mentioning this person even if 10+ messages passed after!
                        for ki in key_event_indices[-4:]:
                            for off in (-1, 0, 1, 2):
                                j = ki + off
                                if 0 <= j < len(recent_slice):
                                    chosen_idx.add(j)
                        # Plus their latest 4 conversational exchanges
                        for hi in hit_indices[-4:]:
                            for off in (-1, 0, 1):
                                j = hi + off
                                if 0 <= j < len(recent_slice):
                                    chosen_idx.add(j)
                        snippet = [recent_slice[j][:260] for j in sorted(chosen_idx)[-12:]]
                        if snippet:
                            person_link_blocks.append(
                                f"--- {c_name} (Recent exchanges & media with {person_name}) ---\n" + "\n".join(snippet)
                            )
                            if len(person_link_blocks) >= 2:
                                break

        if person_link_blocks:
            hdr = (
                f"*** 🔗 CROSS-CHAT PERSON LINK (DM HISTORY WITH {person_name}) ***"
                if is_group
                else f"*** 🔗 CROSS-CHAT PERSON LINK (RECENT GROUP EXCHANGES WITH {person_name}) ***"
            )
            sections.append(hdr + "\n" + "\n".join(person_link_blocks))

        # --- 1C. CROSS-CHAT VISUAL & RECEIPT / KEY-EVENT MEMORY (NEVER MISS RECEIPTS/SCREENSHOTS FROM OTHER CHATS) ---
        visual_key_hits = []
        for rank_idx, (c_name, lines) in enumerate(loaded_chats[:15]):
            sub_lines = [ln for ln in lines if not ln.endswith(": [Sticker]")][-150:]
            for pos_idx, ln in enumerate(sub_lines):
                ln_low = ln.lower()
                if not any(m in ln_low for m in ("[visual memory", "[video memory", "[owner photo", "receipt", "transaction no")):
                    continue
                rel_score = 0
                if person_tokens and any(pt in ln_low for pt in person_tokens):
                    rel_score += 5
                if is_money_query and any(
                    mk in ln_low for mk in ("receipt", "opay", "palmpay", "moniepoint", "kuda", "transfer", "ngn", "₦", "amount", "successful", "payment")
                ):
                    rel_score += 5
                if query_tokens:
                    rel_score += sum(2 for tok in query_tokens if tok in ln_low)
                if semantic_tokens:
                    rel_score += sum(1 for tok in semantic_tokens if tok in ln_low)
                if rel_score >= 3:
                    visual_key_hits.append((rel_score, -rank_idx, pos_idx, c_name, ln[:280]))

        if visual_key_hits:
            visual_key_hits.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
            v_picked = []
            v_seen = set()
            for _, _, _, c_name, ln in visual_key_hits:
                sig = (c_name, ln[:90])
                if sig in v_seen:
                    continue
                v_seen.add(sig)
                v_picked.append(f"[{c_name}] {ln}")
                if len(v_picked) >= 5:
                    break
            if v_picked:
                sections.append(
                    "*** 🖼️💰 CROSS-CHAT VISUAL & KEY EVENTS (RECEIPTS / SCREENSHOTS / MEDIA FROM OTHER CHATS) ***\n"
                    + "\n".join(v_picked)
                )

        # --- 2. TARGETED CROSS-CHAT ENTITY & KEYWORD SEARCH ---
        matched_chat_blocks = []
        matched_chat_names = set(linked_chat_names)
        expanded_tokens = list(query_tokens)
        keyword_hits = []  # (score, recency_rank, pos_idx, chat_name, line_text)
        user_manager = UserManager()

        if query_tokens or semantic_tokens:
            # First pass: identify referenced contact/group chats & expand their canonical name tokens
            # (e.g. 'emma' -> matches 'EMMANUEL Class Rep' -> also search 'emmanuel' inside groups like IT settings!)
            for c_name, lines in loaded_chats:
                c_low = c_name.lower()
                c_clean = re.sub(r"[^a-z0-9]", "", c_low)
                c_words = set(re.findall(r"[a-z0-9]{3,}", c_low))
                name_hit = any(
                    (tok in c_words) or (len(tok) >= 4 and (tok in c_clean or (len(c_clean) >= 4 and c_clean in tok)))
                    for tok in query_tokens
                )
                if name_hit and c_name not in matched_chat_names and len(matched_chat_blocks) < 3:
                    matched_chat_names.add(c_name)
                    for alias_tok in _extract_name_tokens(c_name):
                        if alias_tok not in expanded_tokens:
                            expanded_tokens.append(alias_tok)
                    tail = [ln for ln in lines if not ln.endswith(": [Sticker]")][-8:]
                    facts = user_manager.get_facts(c_name)
                    block_lines = [f"--- Referenced Chat: {c_name} ---"]
                    if facts:
                        clean_f = facts.replace("*** BACKGROUND CONTEXT FOR ", "Facts: ").replace(" ***", "")
                        block_lines.append(clean_f.strip()[:260])
                    for ln in tail:
                        block_lines.append(ln[:260])
                    matched_chat_blocks.append("\n".join(block_lines))

            # Second pass: content search across the 25 most recently active chats using expanded + semantic tokens
            all_search_tokens = list(expanded_tokens)
            for st in semantic_tokens[:10]:
                if st not in all_search_tokens:
                    all_search_tokens.append(st)

            for rank_idx, (c_name, lines) in enumerate(loaded_chats[:25]):
                if c_name in matched_chat_names:
                    continue
                sub_lines = [ln for ln in lines if not ln.endswith(": [Sticker]")][-150:]
                for pos_idx, ln in enumerate(sub_lines):
                    ln_low = ln.lower()
                    direct_score = sum(2 for tok in expanded_tokens if tok in ln_low)
                    sem_score = sum(1 for tok in semantic_tokens[:10] if tok in ln_low)
                    score = direct_score + sem_score
                    if direct_score >= 2 or sem_score >= 2:
                        if person_tokens and any(pt in ln_low for pt in person_tokens):
                            score += 3
                        keyword_hits.append((score, -rank_idx, pos_idx, c_name, ln[:250]))

        if matched_chat_blocks:
            sections.append(
                "*** 🔗 CROSS-CHAT CONTEXT (REFERENCED CONTACTS/GROUPS) ***\n"
                + "\n".join(matched_chat_blocks)
            )

        if keyword_hits:
            keyword_hits.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
            picked = []
            seen_sig = set()
            for _, _, _, c_name, ln in keyword_hits:
                sig = (c_name, ln[:80])
                if sig in seen_sig:
                    continue
                seen_sig.add(sig)
                picked.append(f"[{c_name}] {ln}")
                if len(picked) >= max_search_hits:
                    break
            if picked:
                sections.append(
                    "*** 🔎 CROSS-CHAT MEMORY HITS (RELEVANT INFO FROM OTHER CHATS) ***\n"
                    + "\n".join(picked)
                )

        # --- 3. RECENT MULTI-CHAT PULSE (CONNECTED RECENT ACTIVITY) ---
        pulse_blocks = []
        for c_name, lines in loaded_chats:
            if c_name in matched_chat_names:
                continue
            if len(pulse_blocks) >= recent_chats_limit:
                break
            depth = 8 if len(pulse_blocks) < 1 else lines_per_recent_chat
            substantive = [ln for ln in lines if not ln.endswith(": [Sticker]")][-depth:]
            if substantive:
                pulse_blocks.append(
                    f"--- {c_name} ---\n" + "\n".join(ln[:180] for ln in substantive)
                )

        if pulse_blocks:
            sections.append(
                "*** 🌐 RECENT ACTIVITY IN OTHER CONNECTED CHATS ***\n"
                + "\n".join(pulse_blocks)
            )

        out = "\n\n".join(s for s in sections if s.strip())
        if len(out) > max_chars:
            out = out[:max_chars].rstrip() + "\n... [cross-chat context trimmed]"
        return out

    @staticmethod
    def redact_chat_log_for_stdout(text: str, max_chars: int = 280) -> str:
        """Masks obvious credentials/OTPs/tokens before mirroring chat log previews to cloud stdout."""
        s = str(text or "").replace("\n", " | ").strip()
        if not s:
            return ""
        # Known API keys / tokens / JWTs
        s = re.sub(r"\bAIza[0-9A-Za-z_\-]{20,}\b", "[REDACTED_KEY]", s)
        s = re.sub(r"\bAQ\.[0-9A-Za-z_\-.]{20,}\b", "[REDACTED_KEY]", s)
        s = re.sub(r"\bsk-[0-9A-Za-z_\-]{16,}\b", "[REDACTED_KEY]", s)
        s = re.sub(r"\b(?:ghp|gho|ghu|ghs)_[0-9A-Za-z]{20,}\b", "[REDACTED_TOKEN]", s)
        s = re.sub(r"\bgithub_pat_[0-9A-Za-z_]{20,}\b", "[REDACTED_TOKEN]", s)
        s = re.sub(r"\beyJ[0-9A-Za-z_\-]+\.[0-9A-Za-z_\-]+\.[0-9A-Za-z_\-]+\b", "[REDACTED_JWT]", s)
        # Explicit key=value / key: value secrets
        s = re.sub(
            r"(?i)\b(password|passwd|pwd|otp|pin|bvn|nin|cvv|secret|api[_\s]?key)\s*([:=])\s*(\S+)",
            r"\1\2[REDACTED]",
            s,
        )
        # Standalone 6-digit verification/OTP code messages (e.g. "118545")
        if re.fullmatch(r"\d{6}", s):
            return "[REDACTED_CODE]"
        # Standalone password-like token (single token >=8 chars with letter+digit+symbol, not URL/email/path/filename)
        if (
            " " not in s
            and len(s) >= 8
            and not s.lower().startswith(("http://", "https://", "www."))
            and "/" not in s
            and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[a-zA-Z]{2,}", s)
            and not re.fullmatch(r"[A-Za-z0-9_.-]+\.(?:jpg|jpeg|png|webp|gif|mp4|ogg|opus|mp3|m4a|pdf|txt|doc|docx|zip|apk)", s, flags=re.IGNORECASE)
            and re.search(r"[A-Za-z]", s)
            and re.search(r"\d", s)
            and re.search(r"[@#$%^&*!+=~?]", s)
        ):
            return "[REDACTED_SECRET]"
        # Long standalone card/bank-style digit runs (13-19 digits; skip filename timestamps and WhatsApp JIDs)
        s = re.sub(r"\b\d{13,19}\b(?!@)", "[REDACTED_NUM]", s)
        if len(s) > max_chars:
            s = s[:max_chars] + "…"
        return s

    @classmethod
    def _mirror_chat_log_stdout(cls, chat_name: str, sender: str, message: str, quote=None):
        if os.environ.get("UDO_CHATLOG_STDOUT", "1").strip() == "0":
            return
        msg_preview = cls.redact_chat_log_for_stdout(message, max_chars=280)
        if not msg_preview:
            return
        if quote:
            q_preview = cls.redact_chat_log_for_stdout(str(quote), max_chars=80)
            print(f"   📝 [ChatLog | {chat_name}] {sender} [Quoting: {q_preview}]: {msg_preview}")
        else:
            print(f"   📝 [ChatLog | {chat_name}] {sender}: {msg_preview}")

    def save_chat(self, chat_name, sender, message, quote=None, timestamp=None):
        if not message.strip(): return
        self.ensure_logs_dir()
        filename = f"{self._sanitize_filename(chat_name)}.txt"
        filepath = os.path.join(Config.LOGS_DIR, filename)
        final_time = timestamp if timestamp else datetime.now(WAT_TZ).strftime("[%Y-%m-%d %H:%M]")
        clean_msg = message.replace('\n', ' | ')

        if quote:
            clean_quote = quote.replace('\n', '|')
            log_entry = f"{final_time} {sender}: [Quoting: {clean_quote}] {clean_msg}"
        else:
            log_entry = f"{final_time} {sender}: {clean_msg}"

        try:
            with open(filepath, "a", encoding="utf-8") as f:
                f.write(log_entry + "\n")
            self._mirror_chat_log_stdout(chat_name, sender, clean_msg, quote=quote)
        except Exception as e:
            print(f"   ❌ Error saving chat log: {e}")

    def backfill_history(self, chat_name, messages_list):
        if not messages_list: return
        self.ensure_logs_dir()
        filename = f"{self._sanitize_filename(chat_name)}.txt"
        filepath = os.path.join(Config.LOGS_DIR, filename)
        recent_signatures = set()
        if os.path.exists(filepath):
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    lines = f.readlines()
                    tail_lines = lines[-100:]
                    for line in tail_lines:
                        match = re.search(r'\] (.*)', line.strip())
                        if match:
                            recent_signatures.add(match.group(1).strip())
                        else:
                            recent_signatures.add(line.strip())
            except Exception:
                pass

        new_entries = []
        new_meta = []
        for m in messages_list:
            sender, text, quote, msg_time = m['sender'], m['text'], m.get('quote'), m.get('timestamp')
            if not msg_time: msg_time = datetime.now(WAT_TZ).strftime("[%d/%m/%y %H:%M]")
            if not text or text == "[Content Not Read]": continue
            clean_text = text.replace('\n', ' | ')
            if quote:
                clean_quote = quote.replace('\n', '|')
                content_signature = f"{sender}: [Quoting: {clean_quote}] {clean_text}"
            else:
                content_signature = f"{sender}: {clean_text}"

            if content_signature.strip() in recent_signatures: continue
            log_entry = f"{msg_time} {content_signature}"
            new_entries.append(log_entry)
            new_meta.append((sender, clean_text, quote))
            recent_signatures.add(content_signature.strip())

        if new_entries:
            print(f"   📚 Backfilling {len(new_entries)} historical messages to {filename}...")
            try:
                with open(filepath, "a", encoding="utf-8") as f:
                    for entry in new_entries: f.write(entry + "\n")
                for sender, clean_text, quote in new_meta[:20]:
                    self._mirror_chat_log_stdout(chat_name, sender, clean_text, quote=quote)
                if len(new_meta) > 20 and os.environ.get("UDO_CHATLOG_STDOUT", "1").strip() != "0":
                    print(f"   📝 [ChatLog | {chat_name}] ... (+{len(new_meta) - 20} more backfilled entries)")
            except Exception as e:
                print(f"   ❌ Error backfilling history: {e}")

    def get_formatted_history(self, chat_name, limit=20):
        # 1. Get Recent Daily Summary from DB
        summary, last_updated = db.get_chat_summary(chat_name)

        # 2. Get Recent Logs from File
        recent_logs = self.get_full_context(chat_name, limit=limit)

        final_output = ""
        if summary:
            final_output += f"*** 📜 RECENT CHAT SUMMARY (Daily Context) ***\n{summary}\n\n"

        final_output += f"*** ⏱️ RECENT CHAT HISTORY (Last {limit} msgs) ***\n"
        final_output += recent_logs if recent_logs else "No recent history."

        return final_output

    def get_full_context(self, chat_name, limit=150, max_line_chars=450, max_total_chars=3200):
        filename = f"{self._sanitize_filename(chat_name)}.txt"
        filepath = os.path.join(Config.LOGS_DIR, filename)
        if not os.path.exists(filepath):
            return ""
        try:
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                raw_lines = f.readlines()[-limit:]
            cleaned = []
            for raw in raw_lines:
                ln = raw.rstrip("\r\n")
                if not ln.strip():
                    continue
                # Preserve voice note transcripts, video analyses, view-once analyses, sent PDF digests, and visual memories in full
                is_rich_mem = (
                    "[Voice Note" in ln
                    or "[Photo Sent" in ln
                    or "[Video Analysis" in ln
                    or "[Video Sent by You" in ln
                    or "[Video Memory]:" in ln
                    or "[View Once " in ln
                    or "[Sent PDF Content:" in ln
                    or "[Visual Memory" in ln
                )
                cap = 1400 if is_rich_mem else max_line_chars
                if len(ln) > cap:
                    ln = ln[:cap].rstrip() + " ... [trimmed long message]"
                cleaned.append(ln)
            # Keep the most recent lines within max_total_chars so recent turns & VN transcripts never get drowned out
            kept_rev = []
            total = 0
            for ln in reversed(cleaned):
                ln_len = len(ln) + 1
                if kept_rev and (total + ln_len) > max_total_chars:
                    break
                kept_rev.append(ln)
                total += ln_len
            kept_rev.reverse()
            return ("\n".join(kept_rev) + "\n") if kept_rev else ""
        except Exception:
            return ""

    def get_raw_log_for_compression(self, chat_name):
        """Reads the ENTIRE log file for compression."""
        filename = f"{self._sanitize_filename(chat_name)}.txt"
        filepath = os.path.join(Config.LOGS_DIR, filename)
        if os.path.exists(filepath):
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    return f.read()
            except Exception:
                pass
        return ""

    def get_day_log_for_compression(self, chat_name, target_date=None):
        """
        Extracts ONLY one WAT day's messages (including voice note transcripts, video analyses,
        view-once analyses, and visual memories) for lightweight daily summarization.
        Handles both `[YYYY-MM-DD HH:MM]` (save_chat) and `[DD/MM/YY HH:MM]` (backfill_history).
        Returns (iso_date_str, filtered_log_text).
        """
        t_date = target_date if target_date is not None else datetime.now(WAT_TZ).date()
        iso_date = t_date.strftime("%Y-%m-%d")
        filename = f"{self._sanitize_filename(chat_name)}.txt"
        filepath = os.path.join(Config.LOGS_DIR, filename)
        if not os.path.exists(filepath):
            return iso_date, ""

        try:
            with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()[-400:]  # Bounded read for fast daily slicing
        except Exception:
            return iso_date, ""

        iso_prefix = f"[{iso_date}"
        dmy_prefix = f"[{t_date.strftime('%d/%m/%y')}"
        ts_head_re = re.compile(r"^\[(?:\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{2})")
        selected = []
        in_target_day = False

        for raw in lines:
            ln = raw.rstrip("\r\n")
            stripped = ln.strip()
            if not stripped:
                continue
            if ts_head_re.match(stripped):
                in_target_day = stripped.startswith(iso_prefix) or stripped.startswith(dmy_prefix)
            if not in_target_day:
                continue
            # Drop bare sticker noise lines so summary tokens go strictly to real context & media analyses
            if stripped.endswith(": [Sticker]"):
                continue
            selected.append(ln)

        return iso_date, "\n".join(selected)


# --- 6. USER MANAGER ---
class UserManager:
    def get_facts(self, user_name):
        return db.get_facts(user_name)

    def add_fact(self, user_name, fact):
        fact_lower = fact.lower()
        bad_triggers = [
            "no longer", "anymore", "since", "yesterday", "today", "tomorrow",
            "needs", "wants", "asking", "just said", "is typing", "noted"
        ]
        if any(t in fact_lower for t in bad_triggers) or len(fact.split()) > 10:
            return False

        success = db.add_fact(user_name, fact)
        if success:
            print(f"   🧠 Memory Saved (DB): {fact}")
        return success