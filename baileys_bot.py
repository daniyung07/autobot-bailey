"""
baileys_bot.py
Drop-in Baileys transport adapter for Project Bailey (autobot-bailey).
Includes HumanPacer integration, persistent JID directory preloading,
1-tap .vcf contact export, and zero-orphan subprocess cleanup.
"""

import atexit
import json
import os
import random
import re
import secrets
import subprocess
import time
import urllib.parse
import requests
from PIL import Image

from config import Config
from human_pacer import HumanPacer
from rogue_guard import strip_leaked_internal_tags, detect_hard_rogue_output


def normalize_nigerian_phone_to_jid(raw_value: str) -> str:
    """Converts a phone number (+234..., 234..., 080...) into a WhatsApp JID."""
    if not raw_value:
        return ""
    s = str(raw_value).strip()
    if "@" in s:
        return s
    digits = re.sub(r"\D", "", s)
    if len(digits) == 11 and digits.startswith("0"):
        digits = "234" + digits[1:]
    elif len(digits) == 10 and digits[0] in ("7", "8", "9"):
        digits = "234" + digits
    if 10 <= len(digits) <= 15:
        return f"{digits}@s.whatsapp.net"
    return ""


def append_contact_vcf(project_dir: str, name: str, phone: str) -> bool:
    """Appends a new contact to new_contacts.vcf for 1-tap phone import."""
    if not name or not phone:
        return False
    clean_name = re.sub(r"[\r\n;]+", " ", str(name)).strip()
    clean_phone = re.sub(r"[^\d+]", "", str(phone)).strip()
    if not clean_name or len(re.sub(r"\D", "", clean_phone)) < 8:
        return False
    base_dir = (os.getenv("UDO_DATA_DIR") or "").strip() or project_dir
    os.makedirs(base_dir, exist_ok=True)
    vcf_path = os.path.join(base_dir, "new_contacts.vcf")
    try:
        if os.path.exists(vcf_path):
            existing = open(vcf_path, "r", encoding="utf-8", errors="ignore").read()
            if clean_phone[-10:] in re.sub(r"\D", "", existing):
                return False
        entry = (
            "BEGIN:VCARD\n"
            "VERSION:3.0\n"
            f"FN:{clean_name}\n"
            f"TEL;TYPE=CELL:{clean_phone}\n"
            "END:VCARD\n"
        )
        with open(vcf_path, "a", encoding="utf-8") as f:
            f.write(entry)
        print(f"   📇 Exported '{clean_name}' ({clean_phone}) to new_contacts.vcf")
        return True
    except Exception:
        return False


class BaileysMediaHandler:
    """Drop-in replacement for MediaHandler using Baileys native media endpoints."""

    def __init__(self, bot: "BaileysBot"):
        self.bot = bot
        self.save_dir = Config.DOWNLOADS_DIR
        self.images_dir = Config.IMAGES_DIR
        self.audio_dir = Config.AUDIO_DIR
        self.docs_dir = Config.DOCUMENTS_DIR
        for d in (self.save_dir, self.images_dir, self.audio_dir, self.docs_dir):
            os.makedirs(d, exist_ok=True)

    def send_attachment(
        self,
        file_path: str,
        caption: str = "",
        as_ptt: bool = False,
        reply_to_id: str = None,
        as_document: bool = False,
        expected_quote_text: str = "",
        require_quote: bool = False,
    ) -> bool:
        if not file_path or not os.path.exists(file_path):
            print(f"   ⚠️ Attachment not found: {file_path}")
            return False
        jid = self.bot.current_jid
        if not jid:
            print("   ⚠️ No active Baileys chat JID set for attachment.")
            return False
        is_admin_chat = any(
            a.lower() in (self.bot.current_contact or "").lower() for a in getattr(Config, "ADMINS", [])
        )
        if not is_admin_chat and self.bot.should_abort_reply():
            print("   ✋ [Baileys] Aborted attachment — owner already replied manually.")
            return False
        sent_read_ids = list(self.bot.pending_read_ids)
        payload = {
            "jid": jid,
            "file_path": os.path.abspath(file_path),
            "caption": caption or "",
            "as_ptt": bool(as_ptt),
            "as_document": bool(as_document),
            "reply_to_id": reply_to_id or "",
            "expected_quote_text": str(expected_quote_text or ""),
            "require_quote": bool(require_quote and reply_to_id),
            "read_msg_ids": sent_read_ids,
            "read_jid": self.bot.pending_read_jid or jid,
            "extra_jids": list(self.bot.current_extra_jids),
            "abort_if_owner_replied_after_ms": (
                int(self.bot.current_batch_received_at * 1000)
                if (not is_admin_chat and self.bot.current_batch_received_at)
                else 0
            ),
        }
        res = self.bot._post("/send-file", payload, timeout=45)
        if res and res.get("aborted") == "owner_replied":
            print("   ✋ [Baileys] Aborted attachment — owner replied manually.")
            self.bot.pending_read_ids = []
            return False
        if res and str(res.get("aborted") or "").startswith("quote_"):
            print(f"   🛑 [Quote Guard] Aborted attachment ({res.get('aborted')}) to prevent wrong message tag!")
            return False
        if res and res.get("ok"):
            self.bot.last_sent_msg_id = str(res.get("id") or "")
            if sent_read_ids:
                self.bot.read_receipts_sent_for_active_chat = True
            self.bot.pending_read_ids = []
            print(f"   📎 [Baileys] Sent attachment: {os.path.basename(file_path)}")
            self.bot._emit_activity("out", self.bot.current_contact, f"[Attachment: {os.path.basename(file_path)}]")
            return True
        print(f"   ❌ [Baileys] Attachment send failed: {res}")
        return False

    def react_to_message(self, message_element=None, emoji_char: str = None) -> bool:
        return self.bot.react_to_message(message_element=message_element, emoji_char=emoji_char)


class BaileysBot:
    """Drop-in WhatsAppBot powered by @whiskeysockets/baileys over local HTTP."""

    engine = "baileys"

    def __init__(
        self,
        worker_port: int = 8765,
        callback_url: str = "http://127.0.0.1:8766",
        secret: str = "",
        pair_phone: str = "",
        project_dir: str = "",
        spawn_worker: bool = True,
        pacer: HumanPacer = None,
        activity_hook=None,
        owner_abort_hook=None,
    ):
        self.engine = "baileys"
        self.driver = None
        self.project_dir = os.path.abspath(project_dir or os.getcwd())
        self.worker_port = int(worker_port)
        self.worker_base_url = f"http://127.0.0.1:{self.worker_port}"
        self.callback_url = callback_url.rstrip("/")
        self.secret = secret or secrets.token_urlsafe(24)
        self.pair_phone = re.sub(r"\D", "", str(pair_phone or getattr(Config, "BAILEYS_PAIR_PHONE", "") or ""))
        self.proc = None
        self.pacer = pacer or HumanPacer()
        self._activity_hook = activity_hook
        self._owner_abort_hook = owner_abort_hook

        # Active chat context
        self.current_jid = ""
        self.current_contact = ""
        self.current_msg_id = ""
        self.last_image_path = ""
        self.is_current_chat_loaded_as_restricted = False
        self.processed_media = set()
        self.pending_read_ids = []
        self.pending_read_jid = ""
        self.read_receipts_sent_for_active_chat = False
        self.current_batch_received_at = 0.0
        self.current_extra_jids = []

        self.known_jids = {}
        self.media_handler = BaileysMediaHandler(self)
        self._preload_directory()
        atexit.register(self.quit)

        if spawn_worker:
            self.start_worker()

    def set_owner_abort_hook(self, hook):
        self._owner_abort_hook = hook

    def should_abort_reply(self) -> bool:
        if not callable(self._owner_abort_hook):
            return False
        if not self.current_batch_received_at:
            return False
        try:
            return bool(
                self._owner_abort_hook(
                    self.current_jid,
                    self.pending_read_jid,
                    self.current_batch_received_at,
                )
            )
        except Exception:
            return False

    def _emit_activity(self, direction: str, contact: str, text: str):
        if callable(self._activity_hook):
            try:
                self._activity_hook(direction, contact, text)
            except Exception:
                pass

    def _preload_directory(self):
        """Cross-indexes jid_directory.json, Config.CONTACT_JID_MAP, and contact_list.xlsx on boot."""
        data_dir_env = (os.getenv("UDO_DATA_DIR") or "").strip()
        dir_file = (
            os.path.join(data_dir_env, "jid_directory.json")
            if data_dir_env and os.path.exists(os.path.join(data_dir_env, "jid_directory.json"))
            else os.path.join(self.project_dir, "jid_directory.json")
        )
        if os.path.exists(dir_file):
            try:
                data = json.load(open(dir_file, "r", encoding="utf-8"))
                for jid, name in (data.get("contacts") or {}).items():
                    self.remember_chat(name, jid)
                for jid, meta in (data.get("groups") or {}).items():
                    if isinstance(meta, dict) and meta.get("subject"):
                        self.remember_chat(meta["subject"], jid)
            except Exception:
                pass

        for name, val in (getattr(Config, "CONTACT_JID_MAP", {}) or {}).items():
            jid = normalize_nigerian_phone_to_jid(val)
            if jid:
                self.remember_chat(name, jid)

        try:
            from data_managers import DataManager
            df = DataManager.get_contact_df()
            if df is not None and not df.empty:
                for _, row in df.iterrows():
                    phone = str(row.get("Phone Numbers", "")).strip()
                    jid = normalize_nigerian_phone_to_jid(phone)
                    if not jid:
                        continue
                    for col in ("Full Name", "WhatsApp Name"):
                        nm = str(row.get(col, "")).strip()
                        if nm and nm.lower() not in ("nan", "unknown", "no number"):
                            self.remember_chat(nm, jid)
                    nicks = str(row.get("Nicknames", "")).strip()
                    if nicks and nicks.lower() != "nan":
                        for nk in nicks.split(","):
                            if nk.strip():
                                self.remember_chat(nk.strip(), jid)
        except Exception:
            pass

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.secret:
            h["X-Udo-Secret"] = self.secret
        return h

    def _get(self, path: str, timeout: float = 8.0):
        try:
            r = requests.get(f"{self.worker_base_url}{path}", headers=self._headers(), timeout=timeout)
            if r.ok:
                return r.json()
        except Exception:
            pass
        return None

    def _post(self, path: str, payload: dict, timeout: float = 30.0):
        try:
            r = requests.post(
                f"{self.worker_base_url}{path}",
                json=payload,
                headers=self._headers(),
                timeout=timeout,
            )
            try:
                return r.json()
            except Exception:
                return {"ok": r.ok, "status": r.status_code}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    def get_status(self) -> dict:
        return self._get("/status", timeout=2.5) or {"ok": False, "status": "OFFLINE", "connected": False}

    def start_worker(self):
        worker_script = os.path.join(self.project_dir, "baileys_worker", "udo_worker.mjs")
        if not os.path.exists(worker_script):
            raise FileNotFoundError(f"Baileys worker not found at {worker_script}")

        history_hrs = str(getattr(Config, "BAILEYS_HISTORY_HOURS", 48))
        cmd = [
            "node",
            worker_script,
            "--project-dir", self.project_dir,
            "--worker-port", str(self.worker_port),
            "--callback-url", self.callback_url,
            "--secret", self.secret,
            "--history-hours", history_hrs,
        ]
        if self.pair_phone:
            cmd.extend(["--pair-phone", self.pair_phone])

        print("🚀 Starting Project Bailey Worker (Direct WhatsApp WebSocket, No Chrome)...")
        self.proc = subprocess.Popen(cmd, cwd=self.project_dir)

    def wait_for_login(self, timeout: int = 300) -> bool:
        print("\n🔐 Waiting for WhatsApp Baileys connection...")
        print(f"   🖥️  Live Monitor & QR UI: {self.callback_url}/")
        deadline = time.time() + timeout
        last_status = ""
        while time.time() < deadline:
            if self.proc and self.proc.poll() is not None:
                print(f"   ❌ Baileys worker exited early with code {self.proc.returncode}.")
                return False
            st = self._get("/status", timeout=3.0)
            if st:
                cur = st.get("status", "")
                if cur and cur != last_status:
                    last_status = cur
                    if cur == "ONLINE" and st.get("connected"):
                        print(f"✅ Baileys Logged In! Active line: {st.get('phone') or st.get('user_jid')}")
                        return True
                    elif cur == "NEEDS_QR":
                        print(f"   ⏳ Waiting for QR scan or 8-digit pairing (also visible at {self.callback_url}/)...")
                if st.get("connected"):
                    print(f"✅ Baileys Logged In! Active line: {st.get('phone') or st.get('user_jid')}")
                    return True
            time.sleep(1.5)
        print("⚠️ Baileys login timed out.")
        return False

    def remember_chat(self, name: str, jid: str):
        if not name or not jid:
            return
        self.known_jids[name.strip().lower()] = jid
        clean = "".join(c.lower() for c in name if c.isalnum())
        if clean:
            self.known_jids[clean] = jid

    def set_active_chat(
        self,
        chat_jid: str,
        contact_name: str = "",
        msg_id: str = "",
        image_path: str = "",
        is_restricted: bool = False,
        pending_read_ids=None,
        pending_read_jid: str = "",
        batch_received_at: float = 0.0,
        extra_jids=None,
    ):
        self.current_jid = chat_jid or ""
        self.current_contact = contact_name or chat_jid or ""
        self.current_msg_id = msg_id or ""
        self.last_image_path = image_path or ""
        self.is_current_chat_loaded_as_restricted = bool(is_restricted)
        self.pending_read_ids = list(pending_read_ids or [])
        self.pending_read_jid = pending_read_jid or chat_jid or ""
        self.read_receipts_sent_for_active_chat = False
        self.current_batch_received_at = float(batch_received_at or 0.0)
        self.current_extra_jids = [j for j in (extra_jids or []) if j]
        if contact_name and chat_jid:
            self.remember_chat(contact_name, chat_jid)

    def is_contact_typing(self, jid: str = None) -> bool:
        target = jid or self.current_jid
        if not target:
            return False
        q = urllib.parse.quote(target, safe="")
        res = self._get(f"/typing?jid={q}", timeout=2.0)
        return bool(res and res.get("is_typing"))

    def send_presence(self, presence_type: str = "composing", jid: str = None) -> bool:
        target = jid or self.current_jid
        if not target:
            return False
        res = self._post(
            "/presence",
            {"type": str(presence_type or "composing"), "jid": target},
            timeout=2.5,
        )
        return bool(res and res.get("ok"))

    def mark_read(self, msg_ids=None, jid: str = None) -> bool:
        target = jid or self.current_jid
        if not target:
            return False
        ids = []
        if isinstance(msg_ids, str) and msg_ids:
            ids = [msg_ids]
        elif isinstance(msg_ids, (list, tuple)):
            ids = [x for x in msg_ids if x]
        elif self.current_msg_id:
            ids = [self.current_msg_id]
        res = self._post("/read", {"jid": target, "msg_ids": ids}, timeout=8.0)
        ok = bool(res and res.get("ok"))
        if ok and ids and target == self.current_jid:
            self.read_receipts_sent_for_active_chat = True
        return ok

    def mark_as_unread(self, msg_id: str = None, force: bool = False) -> bool:
        if not self.current_jid:
            return False
        # Never call chatModify({ markRead: false }) on a chat Udo never opened/read:
        # clear any deferred read IDs so no blue ticks can leak later, and leave it as it arrived.
        if not force and not getattr(self, "read_receipts_sent_for_active_chat", False):
            self.pending_read_ids = []
            print("   🫥 [Baileys] Left chat untouched (never read — no blue ticks sent).")
            return True
        res = self._post(
            "/mark-unread",
            {"jid": self.current_jid, "msg_id": msg_id or self.current_msg_id or ""},
            timeout=8.0,
        )
        if res and res.get("ok"):
            print("   🔵 [Baileys] Marked chat as unread.")
            return True
        print(f"   ⚠️ [Baileys] Could not mark unread: {res}")
        return False

    def send_voice_note(self, filename: str) -> bool:
        full_path = os.path.join(Config.VOICE_BANK_DIR, filename)
        if not os.path.exists(full_path):
            print(f"   ⚠️ Audio file not found: {full_path}")
            return False
        return self.media_handler.send_attachment(full_path, as_ptt=True)

    @staticmethod
    def _strip_leaked_internal_tags(text: str) -> str:
        """Defense-in-depth outbound filter blocking leaked internal history/prompt brackets."""
        return strip_leaked_internal_tags(text)

    def send_msg(
        self,
        text: str,
        quote_el=None,
        typing_time: float = 0.0,
        reply_to_id: str = None,
        is_group: bool = False,
        expected_quote_text: str = None,
    ) -> bool:
        self.last_sent_msg_id = ""
        if not text:
            return False

        clean_text = (
            str(text)
            .replace("[GAME_EXCUSE]", "")
            .replace("[GENERAL_EXCUSE]", "")
            .replace("[PERSONAL_ALARM]", "")
            .strip()
        )
        is_system_alert_msg = clean_text.startswith("🚨 *UDO SYSTEM ALERT*")
        is_admin_chat = any(
            a.lower() in (self.current_contact or "").lower() for a in getattr(Config, "ADMINS", [])
        ) or is_system_alert_msg

        if clean_text and not clean_text.startswith("AUDIO::") and not is_system_alert_msg:
            clean_text = self._strip_leaked_internal_tags(clean_text)
        if not clean_text:
            return False

        if not is_admin_chat and not clean_text.startswith("AUDIO::"):
            rogue_hit, rogue_reason = detect_hard_rogue_output(
                clean_text,
                allow_code_terms=("```" in clean_text),
            )
            if rogue_hit:
                print(f"   🛑 [Rogue Guard] Blocked outbound WhatsApp send ({rogue_reason}): {clean_text[:90]}")
                self._emit_activity("sys", self.current_contact or "Rogue Guard", f"Blocked rogue outbound ({rogue_reason}): {clean_text[:80]}")
                return False

        if clean_text.startswith("AUDIO::"):
            filename = clean_text.split("::", 1)[1].strip()
            return self.send_voice_note(filename)

        if not self.current_jid:
            print("   ❌ [Baileys] Send failed: no active chat JID.")
            return False

        if not is_admin_chat and self.should_abort_reply():
            print("   ✋ [Baileys] Aborted reply — owner already replied manually.")
            self.pending_read_ids = []
            return False

        slot = self.pacer.wait_for_send_slot(self.current_jid, is_admin=is_admin_chat)
        if not slot["allowed"]:
            print(f"   🛡️ [HumanPacer] Rate guard active ({slot['count_10m']} replies/10m). Holding reply to stay safe.")
            self._emit_activity("sys", self.current_contact, "Rate guard held reply (10m cap reached)")
            return False

        if not is_admin_chat and self.should_abort_reply():
            print("   ✋ [Baileys] Aborted reply after pacing wait — owner replied manually.")
            self.pending_read_ids = []
            return False

        target_reply_id = reply_to_id or ""
        if not target_reply_id and quote_el:
            if isinstance(quote_el, str):
                target_reply_id = quote_el
            elif isinstance(quote_el, dict):
                target_reply_id = quote_el.get("id") or quote_el.get("msg_id") or ""

        # Always show natural typing animation for non-admin replies right after blue ticks
        effective_typing = float(typing_time or 0.0)
        if not is_admin_chat and effective_typing <= 0.0:
            effective_typing = 1.4

        typing_segments = self.pacer.build_typing_segments_ms(clean_text, effective_typing)
        total_typing_ms = sum(typing_segments)
        if total_typing_ms > 0:
            cadence_note = " (with mid-thought pause)" if len(typing_segments) > 1 else ""
            print(f"   ⌨️  [Baileys] Blue ticks + Human typing for {total_typing_ms / 1000.0:.1f}s{cadence_note}...")

        abort_after_ms = (
            int(self.current_batch_received_at * 1000)
            if (not is_admin_chat and self.current_batch_received_at)
            else 0
        )

        timeout_sec = max(20.0, (total_typing_ms / 1000.0) + 15.0)
        sent_read_ids = list(self.pending_read_ids)
        res = self._post(
            "/send-text",
            {
                "jid": self.current_jid,
                "text": clean_text,
                "reply_to_id": target_reply_id,
                "expected_quote_text": str(expected_quote_text or ""),
                "require_quote": bool(is_group and target_reply_id),
                "typing_ms": total_typing_ms,
                "typing_segments": typing_segments,
                "read_msg_ids": sent_read_ids,
                "read_jid": self.pending_read_jid or self.current_jid,
                "extra_jids": list(self.current_extra_jids),
                "abort_if_owner_replied_after_ms": abort_after_ms,
            },
            timeout=timeout_sec,
        )
        if res and res.get("aborted") == "owner_replied":
            print("   ✋ [Baileys] Stopped typing & aborted send — you already replied manually.")
            self.pending_read_ids = []
            return False
        if res and str(res.get("aborted") or "").startswith("quote_"):
            print(f"   🛑 [Quote Guard] Aborted send ({res.get('aborted')}) to prevent wrong message tag!")
            return False
        if res and res.get("ok"):
            self.last_sent_msg_id = str(res.get("id") or "")
            quoted_ok = bool(res.get("quoted_attached")) if "quoted_attached" in res else bool(target_reply_id)
            quote_src = str(res.get("quote_source") or "")
            self.last_quote_attached = quoted_ok
            if sent_read_ids:
                self.read_receipts_sent_for_active_chat = True
            self.pending_read_ids = []
            q_tag = f" [Quoted{f':{quote_src}' if quote_src else ''}]" if quoted_ok else (" [Unquoted]" if target_reply_id else "")
            print(f"   ✅ [Baileys] Sent{q_tag}: {clean_text}")
            self._emit_activity("out", self.current_contact, clean_text)
            return True
        print(f"   ❌ [Baileys] Send Error: {res}")
        return False

    def delete_message(self, jid: str, msg_id: str):
        """Revokes a sent bot message for everyone on WhatsApp."""
        clean_jid = str(jid or "").strip()
        clean_id = str(msg_id or "").strip()
        if not clean_jid or not clean_id:
            return False, "missing_jid_or_msg_id"
        res = self._post("/delete-message", {"jid": clean_jid, "msg_id": clean_id}, timeout=20.0)
        if isinstance(res, dict) and res.get("ok"):
            print(f"   🗑️ [Baileys] Deleted bot message {clean_id} in {clean_jid}")
            return True, ""
        err = (res or {}).get("error", "delete_failed") if isinstance(res, dict) else "delete_failed"
        print(f"   ❌ [Baileys] Delete Error ({clean_id}): {err}")
        return False, str(err)

    def edit_message(self, jid: str, msg_id: str, new_text: str):
        """Edits a sent bot message in place on WhatsApp (WhatsApp enforces a ~15m edit window)."""
        clean_jid = str(jid or "").strip()
        clean_id = str(msg_id or "").strip()
        clean_text = self._strip_leaked_internal_tags(str(new_text or "").strip())
        if not clean_jid or not clean_id or not clean_text:
            return False, "missing_jid_msg_id_or_text"
        res = self._post(
            "/edit-message",
            {"jid": clean_jid, "msg_id": clean_id, "text": clean_text},
            timeout=20.0,
        )
        if isinstance(res, dict) and res.get("ok"):
            print(f"   ✏️ [Baileys] Edited bot message {clean_id} in {clean_jid}: {clean_text[:80]}")
            return True, ""
        err = (res or {}).get("error", "edit_failed") if isinstance(res, dict) else "edit_failed"
        print(f"   ❌ [Baileys] Edit Error ({clean_id}): {err}")
        return False, str(err)

    def react_to_message(self, message_element=None, emoji_char: str = None) -> bool:
        if not self.current_jid:
            return False
        if self.should_abort_reply():
            print("   ✋ [Baileys] Aborted reaction — owner already replied manually.")
            self.pending_read_ids = []
            return False
        chosen = emoji_char or random.choice(getattr(Config, "REACTION_OPTIONS", ["👍", "❤️", "😂"]))
        msg_id = ""
        if isinstance(message_element, str):
            msg_id = message_element
        elif isinstance(message_element, dict):
            msg_id = message_element.get("id") or message_element.get("msg_id") or ""
        if not msg_id:
            msg_id = self.current_msg_id

        sent_read_ids = list(self.pending_read_ids)
        res = self._post(
            "/react",
            {
                "jid": self.current_jid,
                "msg_id": msg_id,
                "emoji": chosen,
                "read_msg_ids": sent_read_ids,
                "read_jid": self.pending_read_jid or self.current_jid,
                "extra_jids": list(self.current_extra_jids),
                "abort_if_owner_replied_after_ms": int(self.current_batch_received_at * 1000) if self.current_batch_received_at else 0,
            },
            timeout=10.0,
        )
        if res and res.get("aborted") == "owner_replied":
            print("   ✋ [Baileys] Aborted reaction — owner replied manually.")
            self.pending_read_ids = []
            return False
        if res and res.get("ok"):
            if sent_read_ids:
                self.read_receipts_sent_for_active_chat = True
            self.pending_read_ids = []
            print(f"   👍 [Baileys] Reacted with {chosen}")
            self._emit_activity("out", self.current_contact, f"[Reacted {chosen}]")
            return True
        return False

    def get_last_image(self):
        candidate = self.last_image_path
        if not candidate or not os.path.exists(candidate):
            if os.path.exists(Config.IMAGES_DIR):
                imgs = [
                    os.path.join(Config.IMAGES_DIR, f)
                    for f in os.listdir(Config.IMAGES_DIR)
                    if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
                ]
                if imgs:
                    imgs.sort(key=os.path.getmtime, reverse=True)
                    if time.time() - os.path.getmtime(imgs[0]) < 600:
                        candidate = imgs[0]
        if candidate and os.path.exists(candidate):
            try:
                img = Image.open(candidate)
                img.load()
                return img
            except Exception as e:
                print(f"   ⚠️ [Baileys] Failed opening image {candidate}: {e}")
        return None

    def download_media(self, msg_id: str, media_type: str = "") -> dict:
        """Downloads a cached WhatsApp media message (audio/image/document) on demand."""
        mid = str(msg_id or "").strip()
        if not mid:
            return {"ok": False, "error": "missing_msg_id"}
        res = self._post(
            "/download-media",
            {"msg_id": mid, "media_type": str(media_type or "").strip().lower()},
            timeout=35.0,
        )
        if isinstance(res, dict) and res.get("ok") and res.get("file_path"):
            if res.get("media_type") in ("image", "sticker"):
                self.last_image_path = res["file_path"]
            return res
        return res if isinstance(res, dict) else {"ok": False, "error": "download_failed"}

    def _resolve_target_to_jid(self, target_name: str) -> str:
        if not target_name:
            return ""
        raw = str(target_name).strip()

        direct_jid = normalize_nigerian_phone_to_jid(raw)
        if direct_jid:
            return direct_jid

        admin_aliases = {"admin", "me", "myself", "owner", "boss", "nexus", "nexus-prime"}
        if raw.lower() in admin_aliases or any(a.lower() == raw.lower() or a.lower() in raw.lower() for a in getattr(Config, "ADMINS", [])):
            admin_phone = getattr(Config, "ADMIN_PHONE", "")
            if admin_phone:
                admin_jid = normalize_nigerian_phone_to_jid(admin_phone)
                if admin_jid:
                    return admin_jid
            # Fall through to known_jids / CONTACT_JID_MAP so saved admin contacts (e.g. Nexus-prime) still resolve!

        custom_map = getattr(Config, "CONTACT_JID_MAP", {}) or {}
        for k, v in custom_map.items():
            if k.lower() == raw.lower():
                mapped = normalize_nigerian_phone_to_jid(v)
                if mapped:
                    return mapped

        low = raw.lower()
        clean = "".join(c.lower() for c in raw if c.isalnum())
        if low in self.known_jids:
            return self.known_jids[low]
        if clean in self.known_jids:
            return self.known_jids[clean]

        try:
            from bot_utils import resolve_contact_name
            from data_managers import ContactManager
            resolved_alias = resolve_contact_name(raw)
            cm = ContactManager()
            hit = cm.find_contact(resolved_alias) or cm.find_contact(raw)
            if hit:
                row_phone = str(hit["row"].get("Phone Numbers", "")).strip()
                jid = normalize_nigerian_phone_to_jid(row_phone)
                if jid:
                    return jid
        except Exception:
            pass

        q = urllib.parse.quote(raw, safe="")
        res = self._get(f"/resolve-jid?query={q}", timeout=5.0)
        if res and res.get("ok") and res.get("jid"):
            return res["jid"]

        return ""

    def resolve_target_info(self, target_name: str):
        """Resolves a target contact/group name or phone into (jid, canonical_name)."""
        if not target_name:
            return "", ""
        raw = str(target_name).strip()
        jid = self._resolve_target_to_jid(raw)
        if not jid:
            return "", ""
        canonical = raw
        try:
            q = urllib.parse.quote(raw, safe="")
            res = self._get(f"/resolve-jid?query={q}", timeout=4.0)
            if isinstance(res, dict) and res.get("ok") and res.get("name"):
                canonical = str(res["name"]).strip()
        except Exception:
            pass
        if canonical == raw:
            try:
                from data_managers import ContactManager
                hit = ContactManager().find_contact(raw)
                if hit:
                    fn = str(hit["row"].get("Full Name", "")).strip()
                    wa = str(hit["row"].get("WhatsApp Name", "")).strip()
                    if fn and fn.lower() not in ("nan", "unknown", "no number"):
                        canonical = fn
                    elif wa and wa.lower() not in ("nan", "unknown", "no number"):
                        canonical = wa
            except Exception:
                pass
        return jid, canonical

    def send_text_to_target(
        self,
        target_name: str,
        text: str,
        current_chat_jid: str = "",
        target_jid_override: str = "",
        reply_to_id: str = "",
        expected_quote_text: str = "",
        is_group: bool = None,
        require_quote: bool = None,
        allow_same_chat: bool = False,
        block_rogue: bool = False,
    ):
        """
        Sends a cross-chat message (or native WhatsApp quote-reply) directly to another contact
        or group WITHOUT altering self.current_jid / self.current_contact.
        Returns (ok: bool, target_jid: str, canonical_name: str, err: str).
        """
        clean_text = self._strip_leaked_internal_tags(str(text or "").strip())
        if (not target_name and not target_jid_override) or not clean_text:
            return False, "", str(target_name or ""), "empty_target_or_text"
        if block_rogue:
            rogue_hit, rogue_reason = detect_hard_rogue_output(
                clean_text,
                allow_code_terms=("```" in clean_text),
            )
            if rogue_hit:
                print(f"   🛑 [Rogue Guard] Blocked cross-chat send to '{target_name}' ({rogue_reason}): {clean_text[:90]}")
                return False, "", str(target_name or ""), f"rogue_blocked:{rogue_reason}"

        target_jid = str(target_jid_override or "").strip()
        canonical_name = str(target_name or "").strip()
        if not target_jid:
            target_jid, resolved_name = self.resolve_target_info(target_name)
            if resolved_name:
                canonical_name = resolved_name
        if not target_jid:
            print(f"   ⚠️ [Cross-Chat] Could not resolve target '{target_name}' in WhatsApp directory.")
            return False, "", str(target_name), "target_not_found"

        if (not allow_same_chat) and current_chat_jid and target_jid.split("@")[0] == str(current_chat_jid).split("@")[0]:
            print(f"   ⚠️ [Cross-Chat] Blocked self-bounce send to active chat '{canonical_name}'.")
            return False, target_jid, canonical_name, "same_chat_blocked"

        slot = self.pacer.wait_for_send_slot(target_jid, is_admin=False)
        if not slot["allowed"]:
            print(f"   🛡️ [Cross-Chat] Rate guard held outbound send to '{canonical_name}'.")
            return False, target_jid, canonical_name, "rate_limited"

        typing_segments = self.pacer.build_typing_segments_ms(clean_text, 1.4)
        clean_reply_id = str(reply_to_id or "").strip()
        target_is_group = (is_group is True) or target_jid.endswith("@g.us")
        strict_quote = bool(target_is_group and clean_reply_id) if require_quote is None else bool(require_quote and clean_reply_id)
        payload = {
            "jid": target_jid,
            "text": clean_text,
            "typing_ms": sum(typing_segments),
            "typing_segments": typing_segments,
        }
        if clean_reply_id:
            payload["reply_to_id"] = clean_reply_id
            payload["expected_quote_text"] = str(expected_quote_text or "")
            payload["require_quote"] = strict_quote

        res = self._post("/send-text", payload, timeout=max(30.0, (sum(typing_segments) / 1000.0) + 20.0))
        if isinstance(res, dict) and res.get("ok"):
            if hasattr(self.pacer, "record_sent"):
                self.pacer.record_sent(target_jid)
            quoted_ok = bool(res.get("quoted_attached")) if "quoted_attached" in res else bool(clean_reply_id)
            quote_src = str(res.get("quote_source") or "")
            self.last_quote_attached = quoted_ok
            q_tag = f" [Quoted{f':{quote_src}' if quote_src else ''}]" if quoted_ok else (" [Unquoted fallback]" if clean_reply_id else "")
            scope_tag = " (Group)" if target_is_group else ""
            print(f"   🔗 [Cross-Chat] Sent{q_tag} to '{canonical_name}'{scope_tag} ({target_jid}): {clean_text[:120]}")
            self._emit_activity("out", f"Cross-Chat -> {canonical_name}", clean_text)
            return True, target_jid, canonical_name, ""
        self.last_quote_attached = False
        err = (res or {}).get("error", (res or {}).get("aborted", "send_failed")) if isinstance(res, dict) else "send_failed"
        print(f"   ❌ [Cross-Chat] Send to '{canonical_name}' failed: {err}")
        return False, target_jid, canonical_name, str(err)

    def search_and_open_chat(self, target_name: str) -> bool:
        jid = self._resolve_target_to_jid(target_name)
        if not jid:
            print(f"   ❌ [Baileys] Could not resolve '{target_name}' to a WhatsApp JID.")
            print("      Tip: Set Config.ADMIN_PHONE or add their number to contact_list.xlsx.")
            return False
        self.set_active_chat(jid, contact_name=target_name)
        print(f"   🎯 [Baileys] Active chat switched to '{target_name}' ({jid})")
        return True

    def try_save_whatsapp_contact(self, name=None) -> bool:
        """Exports learned contact to new_contacts.vcf for 1-tap phone import."""
        if name and self.current_jid and "@s.whatsapp.net" in self.current_jid:
            digits = self.current_jid.split("@")[0].split(":")[0]
            if digits.isdigit():
                return append_contact_vcf(self.project_dir, name, f"+{digits}")
        return False

    def close_chat(self):
        self.current_msg_id = ""
        self.last_image_path = ""
        self.pending_read_ids = []
        self.pending_read_jid = ""
        self.current_batch_received_at = 0.0
        self.current_extra_jids = []

    def sync_status_config(self, enabled: bool, stealth_mode: bool = True, watch_contacts=None) -> dict:
        """Pushes live Status Saver & Stealth Viewer toggle config to the Baileys worker."""
        payload = {
            "enabled": bool(enabled),
            "stealth_mode": bool(stealth_mode),
            "watch_contacts": list(watch_contacts or []),
        }
        return self._post("/status-config", payload, timeout=4.0) or {"ok": False}

    def mark_status_seen(self, msg_id: str, participant: str) -> dict:
        """Optionally sends a real WhatsApp 'seen' receipt for a single captured status."""
        return self._post(
            "/status-mark-seen",
            {"msg_id": str(msg_id or "").strip(), "participant": str(participant or "").strip()},
            timeout=6.0,
        ) or {"ok": False}

    def quit(self):
        if self.proc is None:
            return
        try:
            self._post("/shutdown", {}, timeout=1.5)
        except Exception:
            pass
        if self.proc.poll() is None:
            try:
                self.proc.terminate()
                self.proc.wait(timeout=3)
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
