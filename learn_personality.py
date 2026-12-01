"""
=================================================================
  UDO BOT — PERSONALITY LEARNER
  Reads your real WhatsApp exported chats and builds an
  authentic personality profile from YOUR actual messages.

  How to export a WhatsApp chat:
    Open Chat → Three Dots → More → Export Chat → Without Media
    Save the .txt file somewhere you can find it.

  Usage:
    python learn_personality.py
=================================================================
"""
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime

sys.stdout.reconfigure(encoding='utf-8')

SAVE_PATH = os.path.join(os.path.dirname(__file__), "my_personality.json")

# --- Common English/Pidgin stop words to ignore in phrase analysis ---
STOP_WORDS = {
    "i", "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
    "of", "with", "my", "me", "you", "your", "it", "is", "was", "be", "are",
    "this", "that", "he", "she", "we", "they", "do", "did", "not", "no", "so",
    "just", "like", "if", "what", "how", "when", "then", "up", "out", "as",
    "will", "its", "am", "been", "have", "has", "had", "from", "by", "about",
    "na", "de", "dey", "make", "e", "o", "u", "dem", "dat", "dis", "wan",
    "im", "am", "go", "come", "get", "got", "them", "there", "their", "here",
    "yeah", "yes", "no", "ok", "okay", "oh", "ah", "eh", "uh", "mm", "hmm",
    "now", "still", "already", "even", "really", "very", "too", "also", "back",
    "been", "did", "can", "could", "would", "should", "may", "might", "must",
    "s", "t", "re", "ll", "ve", "d", "m", "n"
}

# Regex patterns for WhatsApp export formats
WA_PATTERNS = [
    # [01/09/2026, 14:30:00] Name: message
    r'^\[(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[APap][Mm])?)\]\s*(.+?):\s*(.*)',
    # 01/09/2026, 14:30 - Name: message
    r'^(\d{1,2}/\d{1,2}/\d{2,4}),\s*(\d{1,2}:\d{2}(?:\s*[APap][Mm])?)\s*-\s*(.+?):\s*(.*)',
]


def parse_whatsapp_txt(filepath: str) -> list[dict]:
    """Parse a WhatsApp exported .txt file into a list of message dicts."""
    messages = []
    current = None

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except UnicodeDecodeError:
        with open(filepath, "r", encoding="utf-8-sig") as f:
            lines = f.readlines()

    for line in lines:
        line = line.rstrip("\n").rstrip("\r")
        matched = False
        for pat in WA_PATTERNS:
            m = re.match(pat, line)
            if m:
                # Save previous message
                if current:
                    messages.append(current)
                # Start new message
                groups = m.groups()
                # groups: date, time, sender, text
                current = {
                    "date": groups[0],
                    "time": groups[1],
                    "sender": groups[2].strip(),
                    "text": groups[3].strip()
                }
                matched = True
                break

        if not matched and current and line.strip():
            # Continuation line (multi-line message)
            current["text"] += " " + line.strip()

    if current:
        messages.append(current)

    return messages


def extract_my_messages(messages: list[dict], my_name: str) -> list[str]:
    """Filter only the user's own messages."""
    my_name_lower = my_name.lower().strip()
    my_msgs = []
    for m in messages:
        sender = m["sender"].lower().strip()
        # Match if sender contains the user's name
        if my_name_lower in sender or sender in my_name_lower:
            text = m["text"]
            # Skip system messages and media omission notices
            if text.startswith("<") and text.endswith(">"):
                continue
            if "omitted" in text.lower():
                continue
            if text.strip():
                my_msgs.append(text.strip())
    return my_msgs


def analyze_messages(messages: list[str], label: str) -> dict:
    """Run deep analysis on a list of messages."""
    if not messages:
        return {}

    total = len(messages)
    word_counts = [len(m.split()) for m in messages]
    avg_words = sum(word_counts) / total
    one_word_pct = sum(1 for w in word_counts if w <= 2) / total * 100
    short_pct = sum(1 for w in word_counts if w <= 5) / total * 100

    # Punctuation habits
    ends_with_dot = sum(1 for m in messages if m.rstrip().endswith(".")) / total * 100
    uses_question_marks = sum(1 for m in messages if "?" in m) / total * 100
    uses_exclamation = sum(1 for m in messages if "!" in m) / total * 100

    # Capitalization
    starts_uppercase = sum(1 for m in messages if m and m[0].isupper()) / total * 100

    # Emoji extraction
    emoji_pattern = re.compile(
        "[\U0001F300-\U0001FFFF\U00002702-\U000027B0\U0000FE00-\U0000FE0F"
        "\U0001F900-\U0001F9FF\u200d]+",
        flags=re.UNICODE
    )
    all_emojis = []
    for m in messages:
        all_emojis.extend(emoji_pattern.findall(m))
    emoji_counter = Counter(all_emojis)
    top_emojis = [e for e, _ in emoji_counter.most_common(10)]

    # Word/phrase frequency (after stop word removal)
    all_words = []
    for m in messages:
        clean = re.sub(r'[^\w\s]', '', m.lower())
        words = [w for w in clean.split() if w not in STOP_WORDS and len(w) > 2]
        all_words.extend(words)
    word_freq = Counter(all_words)
    top_words = [w for w, _ in word_freq.most_common(25)]

    # Common openers (first word of message)
    openers = [m.split()[0].lower().rstrip(",.!?") for m in messages if m.split()]
    opener_freq = Counter(openers)
    top_openers = [w for w, _ in opener_freq.most_common(10) if w not in STOP_WORDS]

    # Double-text detection (2 or more consecutive messages — already filtered to just user)
    # Not applicable here since we already filtered to just user messages

    # Long message detection (>20 words)
    long_msg_pct = sum(1 for w in word_counts if w > 20) / total * 100

    return {
        f"{label}_total_messages": total,
        f"{label}_avg_words_per_msg": round(avg_words, 1),
        f"{label}_pct_one_two_word_replies": round(one_word_pct, 1),
        f"{label}_pct_short_replies_5w": round(short_pct, 1),
        f"{label}_pct_long_replies_20w": round(long_msg_pct, 1),
        f"{label}_pct_ends_with_fullstop": round(ends_with_dot, 1),
        f"{label}_pct_starts_uppercase": round(starts_uppercase, 1),
        f"{label}_pct_uses_question_marks": round(uses_question_marks, 1),
        f"{label}_top_emojis": " ".join(top_emojis) if top_emojis else "none detected",
        f"{label}_top_words_and_slang": ", ".join(top_words[:20]),
        f"{label}_common_openers": ", ".join(top_openers[:8]),
    }


def build_personality_summary(stats: dict, royalty_stats: dict) -> dict:
    """Converts raw stats into actionable personality instructions."""
    summary = {}

    # General style
    avg_general = stats.get("general_avg_words_per_msg", 5)
    short_pct = stats.get("general_pct_short_replies_5w", 70)
    long_pct = stats.get("general_pct_long_replies_20w", 5)

    if avg_general <= 4:
        summary["general_reply_length"] = "Very short. Usually 1-4 words per message. Almost never writes paragraphs."
    elif avg_general <= 8:
        summary["general_reply_length"] = f"Short to medium. Usually {round(avg_general)} words. Only goes long for homework/explanations."
    else:
        summary["general_reply_length"] = f"Medium length. Around {round(avg_general)} words on average. Sometimes explains things in detail."

    dot_pct = stats.get("general_pct_ends_with_fullstop", 50)
    if dot_pct < 15:
        summary["punctuation_style"] = "Almost never uses full stops. Drops punctuation completely."
    elif dot_pct < 40:
        summary["punctuation_style"] = "Rarely uses full stops. Loose punctuation overall."
    else:
        summary["punctuation_style"] = "Uses full stops fairly often."

    cap_pct = stats.get("general_pct_starts_uppercase", 50)
    if cap_pct < 25:
        summary["capitalization"] = "Almost always types in lowercase. Never capitalizes sentences."
    elif cap_pct < 55:
        summary["capitalization"] = "Inconsistent caps — sometimes lowercase, sometimes not."
    else:
        summary["capitalization"] = "Frequently capitalizes first letter of sentences."

    summary["general_top_slang"] = stats.get("general_top_words_and_slang", "")
    summary["general_top_emojis"] = stats.get("general_top_emojis", "")
    summary["general_common_openers"] = stats.get("general_common_openers", "")

    # Royalty-specific
    if royalty_stats:
        r_avg = royalty_stats.get("royalty_avg_words_per_msg", 5)
        r_short = royalty_stats.get("royalty_pct_short_replies_5w", 70)
        r_emojis = royalty_stats.get("royalty_top_emojis", "")
        r_slang = royalty_stats.get("royalty_top_words_and_slang", "")
        r_openers = royalty_stats.get("royalty_common_openers", "")
        r_dot = royalty_stats.get("royalty_pct_ends_with_fullstop", 50)

        if r_avg > avg_general + 2:
            summary["royalty_style_vs_general"] = "You write MORE to Royalty than usual. You engage more deeply with her."
        elif r_avg < avg_general - 1:
            summary["royalty_style_vs_general"] = "You write LESS to Royalty than usual. You play it cool and let her lead."
        else:
            summary["royalty_style_vs_general"] = "Your message length with Royalty is similar to your normal chats."

        summary["royalty_avg_words"] = round(r_avg, 1)
        summary["royalty_top_emojis"] = r_emojis
        summary["royalty_top_slang"] = r_slang
        summary["royalty_common_openers"] = r_openers
        if r_dot < 20:
            summary["royalty_punctuation"] = "Casual. No full stops, relaxed punctuation with her."
        else:
            summary["royalty_punctuation"] = "Slightly more formal/careful punctuation with her."

    return summary


def get_chat_file(label: str) -> tuple[str, str]:
    """Ask user for a chat file path and their name in that chat."""
    print(f"\n--- {label.upper()} CHAT ---")
    while True:
        path = input(f"  Paste the full path to the {label} chat .txt file: ").strip().strip('"').strip("'")
        if os.path.exists(path):
            break
        print(f"  ❌ File not found: {path}. Try again.")

    name = input(f"  What is YOUR name/number as it appears in this chat? (e.g. Udo, +234 810): ").strip()
    return path, name


def main():
    print("=" * 60)
    print("  UDO BOT — PERSONALITY LEARNER")
    print("  Reads your real WhatsApp chats to learn how YOU talk.")
    print()
    print("  Export chats from WhatsApp:")
    print("  Open Chat → ⋮ → More → Export Chat → Without Media")
    print("=" * 60)

    all_general_msgs = []
    royalty_msgs = []
    all_stats = {}

    # --- GROUP CHAT ---
    path, name = get_chat_file("Group")
    msgs = parse_whatsapp_txt(path)
    my_msgs = extract_my_messages(msgs, name)
    print(f"  ✅ Found {len(my_msgs)} of your messages in this group chat.")
    all_general_msgs.extend(my_msgs)
    group_stats = analyze_messages(my_msgs, "group")
    all_stats.update(group_stats)

    # --- CASUAL DM 1 ---
    path, name = get_chat_file("Casual DM #1")
    msgs = parse_whatsapp_txt(path)
    my_msgs = extract_my_messages(msgs, name)
    print(f"  ✅ Found {len(my_msgs)} of your messages in this DM.")
    all_general_msgs.extend(my_msgs)
    dm1_stats = analyze_messages(my_msgs, "dm1")
    all_stats.update(dm1_stats)

    # --- CASUAL DM 2 ---
    path, name = get_chat_file("Casual DM #2")
    msgs = parse_whatsapp_txt(path)
    my_msgs = extract_my_messages(msgs, name)
    print(f"  ✅ Found {len(my_msgs)} of your messages in this DM.")
    all_general_msgs.extend(my_msgs)
    dm2_stats = analyze_messages(my_msgs, "dm2")
    all_stats.update(dm2_stats)

    # Combined general stats
    general_stats = analyze_messages(all_general_msgs, "general")
    all_stats.update(general_stats)

    # --- ROYALTY CHAT ---
    path, name = get_chat_file("Royalty (Crush)")
    msgs = parse_whatsapp_txt(path)
    royalty_msgs = extract_my_messages(msgs, name)
    print(f"  ✅ Found {len(royalty_msgs)} of your messages in the Royalty chat.")
    royalty_stats = analyze_messages(royalty_msgs, "royalty")
    all_stats.update(royalty_stats)

    # --- BUILD SUMMARY ---
    print("\n⚙️  Analyzing your patterns...")
    summary = build_personality_summary(general_stats, royalty_stats)

    # Merge everything
    profile = {**all_stats, **summary}
    profile["_generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    profile["_total_messages_analyzed"] = len(all_general_msgs) + len(royalty_msgs)

    # Save
    try:
        with open(SAVE_PATH, "w", encoding="utf-8") as f:
            json.dump(profile, f, indent=2, ensure_ascii=False)
        print("\n" + "=" * 60)
        print(f"✅ Personality profile saved! ({profile['_total_messages_analyzed']} messages analyzed)")
        print(f"   Saved to: {SAVE_PATH}")
        print()
        print("📊 KEY FINDINGS:")
        print(f"   → Avg words/message (general): {profile.get('general_avg_words_per_msg', '?')}")
        print(f"   → Short replies (≤5 words): {profile.get('general_pct_short_replies_5w', '?')}%")
        print(f"   → Top slang: {profile.get('general_top_words_and_slang', '')[:60]}")
        print(f"   → Top emojis: {profile.get('general_top_emojis', 'none')}")
        print(f"   → Full stop usage: {profile.get('general_pct_ends_with_fullstop', '?')}%")
        print(f"   → Royalty vs general: {profile.get('royalty_style_vs_general', 'N/A')}")
        print()
        print("   Restart main.py — the bot now speaks from your real data.")
        print("=" * 60)
    except Exception as e:
        print(f"❌ Failed to save profile: {e}")


if __name__ == "__main__":
    main()
