import hashlib
import json
import math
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
    def get_api_key_entries(cls, db=None, user_id=None):
        """Returns active API key entries combining user's dashboard SQLite keys and env/my_keys.py."""
        if db is None:
            try:
                from database import UdoDB
                db = UdoDB()
            except Exception:
                db = None

        owner = db.get_owner_user() if db else None
        is_owner_scope = (user_id is None) or (owner is None) or (int(user_id) == int(owner["id"]))
        disabled_hashes = db.get_disabled_env_key_hashes() if (db and is_owner_scope) else set()
        if db:
            if user_id is not None:
                saved_rows = db.get_api_keys(user_id=user_id) if is_owner_scope else [
                    r for r in db.get_api_keys() if int(r.get("user_id") or 0) == int(user_id)
                ]
            elif owner is not None:
                saved_rows = db.get_api_keys(user_id=owner["id"])
            else:
                saved_rows = db.get_api_keys()
        else:
            saved_rows = []
        base_entries = _collect_base_key_entries() if is_owner_scope else []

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
    def reload_api_keys(cls, db=None, user_id=None):
        """Refreshes Config.ALL_KEYS in-place from owner's SQLite keys + env/my_keys.py."""
        entries = cls.get_api_key_entries(db=db, user_id=user_id)
        new_keys = [e["raw_key"] for e in entries]
        cls.ALL_KEYS[:] = new_keys
        cls.GEMINI_API_KEY = cls.ALL_KEYS[0] if cls.ALL_KEYS else None
        return list(cls.ALL_KEYS)

    @classmethod
    def add_api_keys(cls, raw_input, label="", db=None, user_id=0):
        """Parses, persists, and activates one or multiple Gemini API keys for a unique user."""
        if db is None:
            from database import UdoDB
            db = UdoDB()

        valid_keys, rejected = parse_api_keys_input(raw_input)
        if not valid_keys:
            return {"added": 0, "duplicates": 0, "invalid": len(rejected), "total": len(cls.ALL_KEYS)}

        owner = db.get_owner_user()
        uid = int(user_id or (owner["id"] if owner else 0))
        is_owner_scope = (owner is None) or (uid == int(owner["id"]))

        clean_label = str(label or "").strip()[:40]
        active_set = {e["raw_key"] for e in cls.get_api_key_entries(db=db, user_id=uid if uid else None)}
        disabled_hashes = db.get_disabled_env_key_hashes() if is_owner_scope else set()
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

        if disabled_changed and is_owner_scope:
            db.set_disabled_env_key_hashes(disabled_hashes)

        added = 0
        if to_insert:
            res = db.add_api_keys(to_insert, user_id=uid)
            added = res.get("added", 0)
            duplicates += res.get("duplicates", 0)

        if is_owner_scope:
            cls.reload_api_keys(db=db)
        total_for_user = len(cls.get_api_key_entries(db=db, user_id=uid if uid else None))
        return {
            "added": added,
            "duplicates": duplicates,
            "invalid": len(rejected),
            "total": total_for_user,
        }

    @classmethod
    def delete_api_key_entry(cls, entry_id: str, db=None, user_id=None):
        """Deletes a dashboard key or disables an env/my_keys.py key by its public ID."""
        if db is None:
            from database import UdoDB
            db = UdoDB()

        owner = db.get_owner_user()
        is_owner_scope = (user_id is None) or (owner is None) or (int(user_id) == int(owner["id"]))

        target_id = str(entry_id or "").strip()
        entries = cls.get_api_key_entries(db=db, user_id=user_id)
        match = next((e for e in entries if e["id"] == target_id), None)
        if not match:
            return False

        raw_key = match["raw_key"]
        if target_id.startswith("db:"):
            try:
                db.delete_api_key(int(target_id.split(":", 1)[1]), user_id=user_id)
            except Exception:
                db.delete_api_key_by_value(raw_key, user_id=user_id)
        else:
            db.delete_api_key_by_value(raw_key, user_id=user_id)

        if is_owner_scope:
            base_keys = {b["raw_key"] for b in _collect_base_key_entries()}
            if raw_key in base_keys:
                disabled_hashes = db.get_disabled_env_key_hashes()
                disabled_hashes.add(hash_api_key(raw_key))
                db.set_disabled_env_key_hashes(disabled_hashes)
            cls.reload_api_keys(db=db)
        return True

    @classmethod
    def clear_all_api_keys(cls, db=None, user_id=None):
        """Removes all dashboard keys for a user (and disables env keys if owner)."""
        if db is None:
            from database import UdoDB
            db = UdoDB()

        owner = db.get_owner_user()
        is_owner_scope = (user_id is None) or (owner is None) or (int(user_id) == int(owner["id"]))

        prev_count = len(cls.get_api_key_entries(db=db, user_id=user_id))
        db.clear_api_keys(user_id=user_id)
        if is_owner_scope:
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
    MY_FULL_NAME = "Eze Udochukwu"
    MY_ACCOUNT_ALIASES = ["Eze Udochukwu", "Dani Yung", "Daniel Eze", "Dani Eze", "Daniel", "Udo"]
    TRIBE = "Igbo"
    STATE = "ENUGU"
    VIBE = "Nigerian student (Default to clean casual English — never flip into Pidgin over a hint of slang; even on sustained Pidgin stay mostly casual English with at most light natural restraint, and strictly zero Pidgin in forbidden/VIP/Elder chats)"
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

    @staticmethod
    def _haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
        import math
        r = 6371000.0
        p1, p2 = math.radians(lat1), math.radians(lat2)
        dp = math.radians(lat2 - lat1)
        dl = math.radians(lon2 - lon1)
        a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
        return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))

    HOME_PLACE_NAMES = (
        "home", "at home", "my house", "house", "family house",
        "our house", "parents house", "my parents house", "home house",
    )
    LODGE_PLACE_NAMES = (
        "lodge", "my lodge", "hostel", "my hostel", "my room", "room",
    )

    @classmethod
    def is_home_location(cls, loc: str) -> bool:
        """True when location refers to the user's family house / home outside school (NOT their student lodge)."""
        low = str(loc or "").strip().lower()
        return low in cls.HOME_PLACE_NAMES

    @classmethod
    def is_lodge_location(cls, loc: str) -> bool:
        """True when location refers to the user's student lodge / hostel near school."""
        low = str(loc or "").strip().lower()
        return low in cls.LODGE_PLACE_NAMES

    @classmethod
    def normalize_simple_location(cls, raw: str) -> str:
        """Cleans user-entered or geocoded location into a short, natural place name while keeping 'home'/'my house' (outside school) strictly distinct from 'my lodge' (at school)."""
        s = re.sub(r"\s+", " ", str(raw or "")).strip(" .,!?;:\"'")
        if not s:
            return ""
        # Strip leading conversational prefixes if user typed "I'm in hilltop" or "i dey nsukka market"
        s = re.sub(
            r"^(?:i'?m\s+(?:in|at)|im\s+(?:in|at)|i\s+am\s+(?:in|at)|i\s+dey|currently\s+(?:in|at)|right\s+now\s+(?:in|at))\s+",
            "",
            s,
            flags=re.IGNORECASE,
        ).strip(" .,!?;:\"'")
        low = s.lower()
        if low in ("lodge", "hostel", "my hostel", "my room", "room", "my lodge", "at lodge", "in lodge", "in my lodge"):
            return "my lodge"
        if low in ("home", "at home", "in home", "back home", "my home"):
            return "home"
        if low in ("house", "my house", "at house", "in house", "at the house", "in the house", "in my house", "at my house"):
            return "my house"
        if low in ("family house", "our house", "parents house", "my parents house", "home house"):
            return "family house"
        # Trim verbose administrative suffixes
        s = re.sub(r"\b(?:local\s+government\s+area|l\.?g\.?a\.?|municipal|metropolis)\b", "", s, flags=re.IGNORECASE)
        s = re.sub(r"\s+", " ", s).strip(" ,.-")
        return s

    @classmethod
    def format_location_reply_preview(cls, loc: str) -> str:
        clean = str(loc or "").strip()
        if not clean or clean.lower() == "unknown":
            return "I'm out."
        low = clean.lower()
        if low in ("lodge", "my lodge", "hostel", "my hostel"):
            return "I'm in my lodge."
        if low in ("home", "at home", "family house", "our house", "parents house", "my parents house", "home house"):
            return "I'm at home."
        if low in ("my house", "house"):
            return "I'm at home (my house)."
        return f"I'm in {low}."

    # Verified local Nsukka / UNN / Orba place zones (checked after user's personal saved spots)
    LOCAL_PLACE_ZONES = [
        {"name": "Nsukka market", "lat": 6.8511, "lon": 7.3996, "radius_m": 450.0},
        {"name": "Odim", "lat": 6.8716, "lon": 7.4142, "radius_m": 500.0},
        {"name": "Hilltop", "lat": 6.8541, "lon": 7.4190, "radius_m": 750.0},
        {"name": "school", "lat": 6.8641, "lon": 7.4097, "radius_m": 820.0},
        {"name": "Orba", "lat": 6.8568, "lon": 7.4588, "radius_m": 2200.0},
    ]

    @classmethod
    def get_lodge_coords(cls, db=None, user_id=None):
        """Returns saved Lodge GPS coordinates dict {'lat': float, 'lon': float} for a user."""
        try:
            target_db = db
            if target_db is None:
                from database import UdoDB
                target_db = UdoDB()
            if user_id is not None:
                uloc = target_db.get_user_location(int(user_id))
                if uloc.get("lodge_lat") is not None and uloc.get("lodge_lon") is not None:
                    return {"lat": float(uloc["lodge_lat"]), "lon": float(uloc["lodge_lon"])}
                for p in target_db.list_user_places(int(user_id)):
                    if str(p.get("name") or "").lower() in ("my lodge", "lodge"):
                        return {"lat": float(p["lat"]), "lon": float(p["lon"])}
                return None
            raw = target_db.get_state("lodge_gps_coords")
            if raw:
                parsed = json.loads(raw)
                if isinstance(parsed, dict) and parsed.get("lat") is not None and parsed.get("lon") is not None:
                    return {"lat": float(parsed["lat"]), "lon": float(parsed["lon"])}
        except Exception:
            pass
        return None

    @classmethod
    def set_lodge_coords(cls, lat, lon, db=None, user_id=None) -> dict:
        """Saves a user's Lodge GPS spot so future GPS checks automatically resolve to 'my lodge'."""
        lat_f = round(float(lat), 6)
        lon_f = round(float(lon), 6)
        target_db = db
        try:
            if target_db is None:
                from database import UdoDB
                target_db = UdoDB()
            owner = target_db.get_owner_user()
            is_owner_scope = (user_id is None) or (owner is None) or (int(user_id) == int(owner["id"]))
            if user_id is not None:
                target_db.set_user_lodge_coords(int(user_id), lat_f, lon_f)
            if is_owner_scope:
                target_db.set_state("lodge_gps_coords", json.dumps({"lat": lat_f, "lon": lon_f}))
        except Exception:
            pass
        return cls.set_live_location(label="my lodge", lat=lat_f, lon=lon_f, source="gps", db=target_db, user_id=user_id)

    @classmethod
    def reverse_geocode_coords(cls, lat, lon, db=None, user_id=None, accuracy_m=None, diag: dict = None) -> str:
        """
        Resolves GPS coordinates into ONE short, casual local place name (e.g. 'home', 'my house', 'my lodge', 'school', 'Hilltop', 'Orba', 'Nsukka market'):
        1. User's custom saved places (closest match; if two spots overlap at the same building within 40m, the most recently pinned spot wins)
        2. Legacy saved Lodge spot fallback (<= 160m, only if no saved place already matched)
        3. Built-in Nsukka / UNN / Hilltop / Odim / Nsukka market / Orba zones
        4. OpenStreetMap Nominatim short neighborhood/town name
        """
        try:
            lat_f = float(lat)
            lon_f = float(lon)
        except Exception:
            return ""

        acc_bonus = 0.0
        if accuracy_m is not None:
            try:
                acc_val = float(accuracy_m)
                if math.isfinite(acc_val) and acc_val > 0:
                    acc_bonus = min(acc_val, 350.0)
            except Exception:
                acc_bonus = 0.0

        if isinstance(diag, dict):
            diag.clear()
            diag["accuracy_m"] = round(acc_bonus, 1) if accuracy_m is not None else None

        target_db = db
        if target_db is None:
            try:
                from database import UdoDB
                target_db = UdoDB()
            except Exception:
                target_db = None

        # 1. Check user's saved GPS spots FIRST (includes 'my house', 'home', 'my lodge', etc.)
        user_has_lodge_pin = False
        if target_db is not None:
            lookup_uid = user_id
            if lookup_uid is None:
                try:
                    owner = target_db.get_owner_user()
                    if owner:
                        lookup_uid = int(owner["id"])
                except Exception:
                    lookup_uid = None
            if lookup_uid is not None:
                matches = []
                nearest_miss = None
                for p in target_db.list_user_places(int(lookup_uid)):
                    try:
                        norm_name = cls.normalize_simple_location(p["name"])
                        if not norm_name:
                            continue
                        if cls.is_lodge_location(norm_name):
                            user_has_lodge_pin = True
                        d = cls._haversine_meters(lat_f, lon_f, float(p["lat"]), float(p["lon"]))
                        rad = max(40.0, float(p.get("radius_m") or 220.0))
                        eff_rad = rad + acc_bonus
                        if d <= eff_rad:
                            matches.append((
                                d,
                                float(p.get("created_at") or 0.0),
                                int(p.get("id") or 0),
                                norm_name,
                                rad,
                            ))
                        elif nearest_miss is None or d < nearest_miss[0]:
                            nearest_miss = (d, rad, norm_name)
                    except Exception:
                        continue
                if isinstance(diag, dict) and nearest_miss is not None:
                    diag["nearest_pin"] = nearest_miss[2]
                    diag["nearest_dist_m"] = round(nearest_miss[0], 1)
                    diag["nearest_rad_m"] = round(nearest_miss[1], 1)
                if matches:
                    min_dist = min(m[0] for m in matches)
                    # Among spots within 40m of the closest match (overlapping pins at the same building),
                    # prefer the most recently saved/updated pin so a newer 'my house' pin beats an accidental older 'my lodge' pin.
                    near_best = [m for m in matches if (m[0] - min_dist) <= 40.0]
                    near_best.sort(key=lambda m: (-m[1], -m[2], m[0]))
                    if isinstance(diag, dict):
                        diag["resolver"] = "saved_pin"
                        diag["matched_dist_m"] = round(near_best[0][0], 1)
                        diag["matched_rad_m"] = round(near_best[0][4], 1)
                    return near_best[0][3]

        # 2. Fallback to legacy saved Lodge coords only if no saved place matched and no explicit lodge pin exists
        if not user_has_lodge_pin:
            lodge = cls.get_lodge_coords(db=target_db, user_id=user_id)
            if lodge and cls._haversine_meters(lat_f, lon_f, lodge["lat"], lodge["lon"]) <= (160.0 + acc_bonus):
                if isinstance(diag, dict):
                    diag["resolver"] = "legacy_lodge"
                return "my lodge"

        # 3. Check verified Nsukka / UNN / Hilltop / Odim / Nsukka market / Orba zones
        best_zone = None
        best_zone_dist = float("inf")
        for z in cls.LOCAL_PLACE_ZONES:
            d = cls._haversine_meters(lat_f, lon_f, z["lat"], z["lon"])
            if d <= z["radius_m"] and d < best_zone_dist:
                best_zone_dist = d
                best_zone = z["name"]
        if best_zone:
            if isinstance(diag, dict):
                diag["resolver"] = "local_zone"
            return best_zone

        if isinstance(diag, dict):
            diag["resolver"] = "nominatim"

        # 4. Fallback to OpenStreetMap Nominatim (single short neighborhood/town name anywhere in the world)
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
                return ""
            data = r.json() if r.content else {}
            addr = data.get("address") or {}
            for key in (
                "neighbourhood",
                "quarter",
                "suburb",
                "amenity",
                "commercial",
                "retail",
                "university",
                "college",
                "hamlet",
                "village",
                "road",
                "town",
                "city",
            ):
                val = cls.normalize_simple_location(str(addr.get(key) or ""))
                if val:
                    if "university of nigeria" in val.lower():
                        return "school"
                    return val
            display = str(data.get("display_name") or "").strip()
            if display:
                first_part = cls.normalize_simple_location(display.split(",")[0])
                if first_part:
                    return first_part
        except Exception:
            pass
        return ""

    @classmethod
    def set_live_location(cls, label: str = "", lat=None, lon=None, source: str = "manual", db=None, user_id=None) -> dict:
        """Updates real location as a simple place name per unique user (and syncs owner's location to the active bot)."""
        target_db = db
        if target_db is None:
            try:
                from database import UdoDB
                target_db = UdoDB()
            except Exception:
                target_db = None

        clean_label = cls.normalize_simple_location(label)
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
            clean_label = cls.reverse_geocode_coords(lat_val, lon_val, db=target_db, user_id=user_id)

        if not clean_label:
            existing = (
                target_db.get_user_location(int(user_id)).get("location", "Unknown")
                if (target_db is not None and user_id is not None)
                else str(cls.CURRENT_LOCATION or "").strip()
            )
            clean_label = existing if (existing and existing.lower() != "unknown") else "Unknown"

        owner = target_db.get_owner_user() if target_db else None
        is_owner_scope = (user_id is None) or (owner is None) or (int(user_id) == int(owner["id"]))
        now_ts = int(time.time())
        meta = {
            "location": clean_label,
            "lat": lat_val,
            "lon": lon_val,
            "source": str(source or "manual").strip(),
            "updated_at": now_ts,
        }

        if target_db is not None:
            try:
                if user_id is not None:
                    target_db.set_user_location(int(user_id), clean_label, lat=lat_val, lon=lon_val, source=meta["source"])
                elif owner is not None:
                    target_db.set_user_location(int(owner["id"]), clean_label, lat=lat_val, lon=lon_val, source=meta["source"])
                if is_owner_scope:
                    target_db.set_state("current_location", clean_label)
                    target_db.set_state("current_location_meta", json.dumps(meta))
            except Exception:
                pass

        if is_owner_scope:
            cls.CURRENT_LOCATION = clean_label
            cls.CURRENT_LOCATION_META = meta

        return cls.get_live_location(db=target_db, user_id=user_id)

    @classmethod
    def get_live_location(cls, db=None, user_id=None) -> dict:
        """Returns simple location, reply preview, saved lodge status, and custom places for a user (or owner)."""
        target_db = db
        if target_db is None and user_id is not None:
            try:
                from database import UdoDB
                target_db = UdoDB()
            except Exception:
                target_db = None

        if target_db is not None and user_id is not None:
            uloc = target_db.get_user_location(int(user_id))
            loc = str(uloc.get("location") or "Unknown").strip() or "Unknown"
            places = target_db.list_user_places(int(user_id))
            lodge_saved = bool(uloc.get("lodge_lat") is not None and uloc.get("lodge_lon") is not None) or any(
                str(p.get("name") or "").lower() in ("my lodge", "lodge") for p in places
            )
            return {
                "location": loc,
                "configured": bool(loc and loc.lower() != "unknown"),
                "reply_preview": cls.format_location_reply_preview(loc),
                "lodge_saved": lodge_saved,
                "places": places,
                "source": uloc.get("source") or ("manual" if loc.lower() != "unknown" else "unset"),
                "updated_at": int(uloc.get("updated_at") or 0),
            }

        loc = str(cls.CURRENT_LOCATION or "Unknown").strip() or "Unknown"
        meta = dict(cls.CURRENT_LOCATION_META or {})
        if target_db is not None and (not meta or loc == "Unknown"):
            try:
                owner = target_db.get_owner_user()
                if owner is not None:
                    uloc = target_db.get_user_location(int(owner["id"]))
                    if uloc.get("location") and uloc["location"].lower() != "unknown":
                        loc = str(uloc["location"]).strip()
                        cls.CURRENT_LOCATION = loc
                        meta = {
                            "location": loc,
                            "lat": uloc.get("lat"),
                            "lon": uloc.get("lon"),
                            "source": uloc.get("source") or "manual",
                            "updated_at": int(uloc.get("updated_at") or 0),
                        }
                        cls.CURRENT_LOCATION_META = meta
                if loc == "Unknown":
                    saved = target_db.get_state("current_location", loc)
                    if saved:
                        loc = str(saved).strip()
                        cls.CURRENT_LOCATION = loc
                    raw_meta = target_db.get_state("current_location_meta")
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
            "reply_preview": cls.format_location_reply_preview(loc),
            "lodge_saved": bool(cls.get_lodge_coords(db=target_db)),
            "places": [],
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
        "Highlight/Epic/Big Time cards CAN be reset and trained.",
        "Bebe is my brother (male — he/him; NEVER confuse 'Bebe' with 'babe' or treat him as female)."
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
    ENABLE_IMAGE_ANALYSIS_GROUP = True

    # --- 📄 DOCUMENT ANALYSIS CONFIG ---
    ENABLE_DOCUMENT_ANALYSIS_DM = True
    ENABLE_DOCUMENT_ANALYSIS_GROUP = False

    # --- 🎤 AUDIO ANALYSIS CONFIG ---
    ENABLE_AUDIO_ANALYSIS_DM = True
    ENABLE_AUDIO_ANALYSIS_GROUP = True
    MAX_VOICE_NOTE_SECONDS = 180  # Never download voice notes longer than 3 minutes (180s)

    # --- 🛟 REPLY QUALITY FLOOR ---
    # When every flagship Gemini model is out of quota, Udo stays silent (DMs get marked unread + Admin alert)
    # instead of sending weak Flash-Lite replies. Flash-Lite still powers analysis/vision/memory lanes.
    # Set UDO_REPLY_LITE_FALLBACK=1 to re-allow Flash-Lite as a last-resort reply model.
    REPLY_LITE_FALLBACK = os.getenv("UDO_REPLY_LITE_FALLBACK", "0").strip() == "1"
    # Gemma 4 is blocked from WRITING replies (owner decision: weak, bot-like output).
    # When flagship Gemini is exhausted Udo stays silent. Gemma may still do silent
    # memory work (image descriptions, daily summaries). Set UDO_REPLY_GEMMA_FALLBACK=1 to re-allow.
    REPLY_GEMMA_FALLBACK = os.getenv("UDO_REPLY_GEMMA_FALLBACK", "0").strip() == "1"
    # Continuous reply rotation (no cooldown): when every flagship key x model pair returns 429/503,
    # Udo starts another full sweep after a short pause and keeps looping until a reply lands or the
    # owner replies manually. UDO_REPLY_ROTATION_MAX_S caps one reply's loop (0 = no cap) so a truly
    # dead quota can't pin worker threads forever; per-minute limits clear well within the default.
    REPLY_ROTATION_MAX_S = max(0.0, float(os.getenv("UDO_REPLY_ROTATION_MAX_S", "300") or 0))
    REPLY_SWEEP_PAUSE_S = max(0.5, float(os.getenv("UDO_REPLY_SWEEP_PAUSE_S", "3") or 3))
    # Google Search Grounding has 0 quota on Gemini 3.x/4.x Free Tier (paid Tier 1+ only).
    # Attaching tools=[{"type": "google_search"}] to free-tier keys causes instant 429 quota errors
    # even when normal model quota is unused. Keep disabled by default; set UDO_ENABLE_SEARCH_GROUNDING=1
    # only on billed Tier 1+ projects.
    ENABLE_SEARCH_GROUNDING = os.getenv("UDO_ENABLE_SEARCH_GROUNDING", "0").strip() == "1"

    # --- PATHS ---
    DATA_DIR = os.path.abspath(os.getenv("UDO_DATA_DIR")) if os.getenv("UDO_DATA_DIR") else ""
    LOGS_DIR = os.path.join(DATA_DIR, "chat_logs") if DATA_DIR else "chat_logs"
    MEMORY_FILE = os.path.join(DATA_DIR, "udo_memory.xlsx") if DATA_DIR else "udo_memory.xlsx"
    CONTACT_LIST_FILE = os.path.join(DATA_DIR, "contact_list.xlsx") if DATA_DIR else "contact_list.xlsx"
    CLASS_LIST_FILE = CONTACT_LIST_FILE  # Backwards compatibility alias
    SCHEDULE_FILE = os.path.join(DATA_DIR, "schedule.xlsx") if DATA_DIR else "schedule.xlsx"

    # --- ⛔ BANNED INPUTS ⛔ ---
    BANNED_INPUTS = [
        "happy birthday", "hbd", "long life", "llnp", "age with grace", "age gracefully",
        "more years", "plus one", "+1", "birthday blessings", "happy womb escape",
        "happy earth strong", "more grace", "mgl",
        "happy new year", "hny", "merry christmas", "merry xmas", "happy christmas",
        "happy xmas", "happy boxing day", "compliments of the season", "season's greetings",
        "season greetings", "feliz navidad", "happy yuletide", "blessed christmas", "xmas greetings",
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
                "my network is acting up rn", "efootball is showing 2 bars for me today",
                "let me check if my network is stable enough", "my data is acting up",
                "give me a bit, busy rn", "konami servers are acting up today",
                "network is pretty bad on my side rn", "seeing 2 bars, not sure i can play rn"
            ],
            # Add files named like this to your voice_bank folder
            "audio": ["gaming_network_check.ogg", "data_finished.ogg", "netwok_check.ogg"]
        },
        "[GENERAL_EXCUSE]": {
            "alarm_msg": "⏳ GENERAL/URGENT REQUEST!",
            "replies": [
                "hold on a bit", "im doing something, give me a few mins", "im a bit busy rn",
                "my network is acting up", "cant type right now, give me a bit",
                "give me a minute", "ill reply properly in a bit"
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
    # Hardcoded target groups removed: active groups are now strictly self-learned
    # from owner participation (score >= 0.30 or warm_recent) or manually pinned in SQLite.
    TARGET_GROUPS = []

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
    OWNER_TAKEOVER_COOLDOWN_SEC = 35  # Default DM step-back (seconds) after you reply manually
    GROUP_OWNER_COOLDOWN_SEC = 15     # Default Group step-back (seconds) after you reply manually
    PACER_QUIET_HOURS_ENABLED = False # Set True to slow replies late at night
    PACER_QUIET_START_HOUR = 1        # 1:00 AM
    PACER_QUIET_END_HOUR = 6          # 6:00 AM
    PACER_QUIET_MULTIPLIER = 2.2      # Delay multiplier during quiet hours

    NO_PIDGIN_CHATS = []              # Extra contact/group names where Pidgin is strictly forbidden (in addition to DM_VIPS & ELDERS)

    @classmethod
    def get_bot_settings(cls, db=None, user_id=None) -> dict:
        try:
            if db is None:
                from database import UdoDB
                db = UdoDB()
            return db.get_bot_settings(user_id=user_id)
        except Exception:
            return {
                "custom_prompt": "",
                "vibe_style": "match",
                "no_pidgin_chats": list(cls.NO_PIDGIN_CHATS),
                "reply_length": "short",
                "group_engagement": "balanced",
                "auto_learn_groups": True,
                "group_cooldown_sec": int(cls.GROUP_OWNER_COOLDOWN_SEC),
                "dm_cooldown_sec": int(cls.OWNER_TAKEOVER_COOLDOWN_SEC),
                "always_reply_mentions": True,
                "group_audio_analysis": bool(cls.ENABLE_AUDIO_ANALYSIS_GROUP),
                "group_image_analysis": bool(cls.ENABLE_IMAGE_ANALYSIS_GROUP),
            }

    @classmethod
    def save_bot_settings(cls, updates: dict, db=None, user_id=None) -> dict:
        if db is None:
            from database import UdoDB
            db = UdoDB()
        uid = int(user_id) if user_id is not None else 0
        if uid <= 0:
            owner = db.get_owner_user()
            uid = int(owner["id"]) if owner else 0
        return db.save_bot_settings(uid, updates or {})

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