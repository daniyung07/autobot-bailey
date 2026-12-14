"""
human_pacer.py
Shared Human Pacing & Rate-Guard Engine for Project Bailey (autobot-bailey).
Works across both Baileys (primary) and Selenium (fallback) to ensure Udo
never sends robotic 0-second replies, never replies to two chats in the same
millisecond, and respects realistic notice/reading/typing/quiet-hour rhythms.
"""

import random
import threading
import time
from collections import deque
from datetime import datetime

from config import Config


class HumanPacer:
    def __init__(self):
        self._lock = threading.Lock()
        self._last_chat_activity = {}      # chat_key -> epoch timestamp
        self._last_global_send = 0.0       # last outgoing send across ANY chat
        self._recent_sends = deque()       # sliding 10-minute window of send timestamps

        # Configurable via config.py (PACER_MAX_REPLIES_10M = 0 means unlimited replies)
        self.max_replies_per_10m = int(getattr(Config, "PACER_MAX_REPLIES_10M", 0))
        self.min_cross_chat_gap = float(getattr(Config, "PACER_MIN_CROSS_CHAT_GAP", 1.8))
        self.quiet_hours_enabled = bool(getattr(Config, "PACER_QUIET_HOURS_ENABLED", False))
        self.quiet_start_hour = int(getattr(Config, "PACER_QUIET_START_HOUR", 1))   # 1:00 AM
        self.quiet_end_hour = int(getattr(Config, "PACER_QUIET_END_HOUR", 6))       # 6:00 AM
        self.quiet_multiplier = float(getattr(Config, "PACER_QUIET_MULTIPLIER", 2.2))

    def is_quiet_hours(self) -> bool:
        if not self.quiet_hours_enabled:
            return False
        hr = datetime.now().hour
        if self.quiet_start_hour < self.quiet_end_hour:
            return self.quiet_start_hour <= hr < self.quiet_end_hour
        return hr >= self.quiet_start_hour or hr < self.quiet_end_hour

    def notice_delay(self, chat_key: str, is_admin: bool = False) -> float:
        """
        Brief natural delay before starting generation (message remains unread / grey ticks
        until the reply is ready to trigger blue ticks + live typing animation).
        """
        if is_admin:
            return random.uniform(0.2, 0.5)

        now = time.time()
        with self._lock:
            last_ts = self._last_chat_activity.get(chat_key, 0.0)
        idle = now - last_ts if last_ts else 9999.0

        if idle < 120:
            delay = random.uniform(0.5, 1.3)
        elif idle < 600:
            delay = random.uniform(1.0, 2.2)
        else:
            delay = random.uniform(1.5, 3.2)

        if self.is_quiet_hours():
            delay *= self.quiet_multiplier
        return round(min(delay, 12.0), 2)

    def reading_delay(self, incoming_text: str, is_admin: bool = False) -> float:
        """Natural pause between opening/reading a message and starting to type."""
        if is_admin:
            return random.uniform(0.2, 0.5)
        words = max(1, len(str(incoming_text or "").split()))
        base = min(3.8, max(0.6, words * random.uniform(0.035, 0.06)))
        jitter = random.uniform(-0.15, 0.45)
        return round(max(0.5, base + jitter), 2)

    def build_typing_segments_ms(self, reply_text: str, base_typing_sec: float = 0.0) -> list:
        """
        Produces a realistic typing cadence:
        - Short replies (<= 14 words): single [typing_ms] segment (at least 1.2s so WhatsApp renders 'typing...')
        - Longer replies (> 14 words): [typing_part1_ms, pause_ms, typing_part2_ms]
          so WhatsApp shows composing -> brief thinking pause -> composing -> send!
        """
        total_sec = float(base_typing_sec or 0.0)
        if total_sec <= 0.0:
            return []

        words = len(str(reply_text or "").split())
        total_ms = int(max(1200, min(total_sec * 1000.0, 16000.0)))

        if words > 14 and total_ms >= 2600:
            split_ratio = random.uniform(0.38, 0.58)
            part1 = int(total_ms * split_ratio)
            pause_ms = random.randint(650, 1350)
            part2 = max(700, total_ms - part1)
            return [part1, pause_ms, part2]

        return [total_ms]

    def _prune_window(self, now: float):
        cutoff = now - 600.0
        while self._recent_sends and self._recent_sends[0] < cutoff:
            self._recent_sends.popleft()

    def wait_for_send_slot(self, chat_key: str, is_admin: bool = False) -> dict:
        """
        Enforces gentle cross-chat minimum spacing AND optional 10-minute sliding rate cap.
        When max_replies_per_10m <= 0, replies are unlimited.
        Returns {"allowed": bool, "waited_sec": float, "count_10m": int}.
        """
        now = time.time()
        wait_needed = 0.0
        with self._lock:
            self._prune_window(now)
            count = len(self._recent_sends)
            if not is_admin and self.max_replies_per_10m > 0 and count >= self.max_replies_per_10m:
                return {"allowed": False, "waited_sec": 0.0, "count_10m": count}

            elapsed_global = now - self._last_global_send
            min_gap = 0.5 if is_admin else random.uniform(self.min_cross_chat_gap, self.min_cross_chat_gap + 1.0)
            if elapsed_global < min_gap:
                wait_needed = min_gap - elapsed_global

        if wait_needed > 0:
            time.sleep(wait_needed)

        with self._lock:
            now2 = time.time()
            self._prune_window(now2)
            self._last_global_send = now2
            self._last_chat_activity[chat_key] = now2
            self._recent_sends.append(now2)
            return {"allowed": True, "waited_sec": round(wait_needed, 2), "count_10m": len(self._recent_sends)}

    def record_inbound(self, chat_key: str):
        """Updates chat activity timestamp only after notice_delay is evaluated."""
        with self._lock:
            self._last_chat_activity[chat_key] = time.time()

    def record_sent(self, chat_key: str):
        """Updates last-sent timestamps after an outbound cross-chat or direct delivery succeeds."""
        now = time.time()
        with self._lock:
            self._last_global_send = now
            if chat_key:
                self._last_chat_activity[chat_key] = now
            # Avoid double-counting if wait_for_send_slot already appended within the last 10s
            if not self._recent_sends or (now - self._recent_sends[-1]) > 10.0:
                self._prune_window(now)
                self._recent_sends.append(now)

    def get_stats(self) -> dict:
        now = time.time()
        with self._lock:
            self._prune_window(now)
            return {
                "replies_last_10m": len(self._recent_sends),
                "max_replies_10m": self.max_replies_per_10m,
                "unlimited": self.max_replies_per_10m <= 0,
                "quiet_hours_active": self.is_quiet_hours(),
                "tracked_chats": len(self._last_chat_activity),
            }
