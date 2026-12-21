"""
Admin-only, read-only CODE_MAP.md symbol lookup for Project Udo.

Allows the owner (Nexus-prime DM) to ask Udo about its own functions, classes,
and files while injecting ONLY the relevant CODE_MAP slice instead of full files.
Non-admins and group chats are strictly blocked at entry.
"""

import os
import re
from typing import Callable, Dict, List, Optional, Tuple

_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_CACHE: Dict[str, object] = {"path": "", "mtime": 0.0, "entries": []}

_DENIED_SUBSTRINGS = (
    ".env",
    "my_keys",
    "credential",
    "auth_info",
    "secret",
    "session",
    ".git",
    "udo_brain.db",
)
_DENIED_EXTS = (".db", ".sqlite", ".sqlite3", ".wal", ".shm", ".key", ".pem", ".p12", ".jks", ".apk")

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "into", "your", "you", "are",
    "where", "what", "when", "which", "how", "does", "show", "find", "check", "look",
    "file", "code", "line", "lines", "func", "function", "method", "class", "def",
    "udo", "bot", "repo", "codebase", "inside", "about", "there", "have", "has",
    "why", "can", "will", "not", "but", "was", "were", "its", "our", "his", "her",
    "me", "my", "is", "in", "on", "of", "to", "at", "by", "it", "be", "as", "an",
    "or", "if", "do", "so", "up", "no", "we", "us", "explain", "read", "open",
    "get", "set", "bug", "fix", "work", "works", "working", "handle", "handles",
}

_SECTION_RE = re.compile(r"^##\s+([^\s(]+)\s+\(\d+\)\s*$")
_ENTRY_RE = re.compile(r"^-\s+`(?:\s*)(?:class\s+|def\s+|function\s+|async\s+)?([A-Za-z0-9_.$<>:-]+)`\s+\(L(\d+)(?:-(\d+))?\)\s*$")


def _is_safe_rel_path(rel_path: str, repo_root: str) -> Optional[str]:
    clean = str(rel_path or "").strip().replace("\\", "/")
    if not clean or clean.startswith("/") or ".." in clean.split("/"):
        return None
    low = clean.lower()
    if any(tok in low for tok in _DENIED_SUBSTRINGS):
        return None
    if low.endswith(_DENIED_EXTS):
        return None
    root_real = os.path.realpath(repo_root)
    abs_path = os.path.realpath(os.path.join(root_real, clean))
    if not (abs_path == root_real or abs_path.startswith(root_real + os.sep)):
        return None
    if not os.path.isfile(abs_path):
        return None
    return abs_path


def _tokenize(text: str) -> List[str]:
    # Split camelCase / snake_case / punctuation into lowercase stems
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", str(text or ""))
    tokens = re.findall(r"[A-Za-z0-9]{2,}", spaced.lower())
    return [t for t in tokens if t not in _STOPWORDS]


def load_code_map(repo_root: Optional[str] = None) -> List[dict]:
    root = os.path.realpath(repo_root or _REPO_ROOT)
    map_path = os.path.join(root, "CODE_MAP.md")
    if not os.path.isfile(map_path):
        return []
    try:
        mtime = os.path.getmtime(map_path)
    except OSError:
        return []
    if _CACHE.get("path") == map_path and _CACHE.get("mtime") == mtime:
        return list(_CACHE.get("entries") or [])

    entries: List[dict] = []
    cur_file = ""
    try:
        with open(map_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                sm = _SECTION_RE.match(s)
                if sm:
                    cur_file = sm.group(1).strip()
                    continue
                if not cur_file:
                    continue
                em = _ENTRY_RE.match(s)
                if em:
                    sym = em.group(1).strip()
                    start = int(em.group(2))
                    end = int(em.group(3)) if em.group(3) else 0
                    short_sym = sym.split(".")[-1]
                    entries.append({
                        "file": cur_file,
                        "symbol": sym,
                        "short": short_sym,
                        "start": start,
                        "end": end,
                        "tokens": set(_tokenize(cur_file.replace("/", " ").replace(".", " ") + " " + sym)),
                    })
    except OSError:
        return []

    _CACHE["path"] = map_path
    _CACHE["mtime"] = mtime
    _CACHE["entries"] = entries
    return list(entries)


def _match_entries(query: str, entries: List[dict], max_matches: int = 3) -> Tuple[List[dict], bool]:
    """
    Returns (matches, had_exact_match).
    Exact matches check full symbol names (len >= 5) or exact indexed file basenames.
    """
    q_low = str(query or "").lower()
    if not q_low or not entries:
        return [], False

    exact_hits: List[Tuple[int, dict]] = []
    seen_keys = set()
    for e in entries:
        sym_low = e["symbol"].lower()
        short_low = e["short"].lower()
        file_low = e["file"].lower()
        base_low = os.path.basename(file_low)
        key = (e["file"], e["symbol"], e["start"])
        if key in seen_keys:
            continue
        score = 0
        if len(sym_low) >= 5 and re.search(rf"(?<![A-Za-z0-9_]){re.escape(sym_low)}(?![A-Za-z0-9_])", q_low):
            score = 100
        elif len(short_low) >= 5 and "_" in short_low and re.search(rf"(?<![A-Za-z0-9_]){re.escape(short_low)}(?![A-Za-z0-9_])", q_low):
            score = 90
        elif len(short_low) >= 7 and re.search(rf"(?<![A-Za-z0-9_]){re.escape(short_low)}(?![A-Za-z0-9_])", q_low):
            score = 75
        elif len(base_low) >= 5 and "." in base_low and base_low in q_low:
            # Prefer top-level overview matches for a mentioned file
            score = 10
        if score > 0:
            seen_keys.add(key)
            exact_hits.append((score, e))

    if exact_hits:
        exact_hits.sort(key=lambda pair: (-pair[0], pair[1]["start"]))
        top_score = exact_hits[0][0]
        if top_score >= 75:
            return [h[1] for h in exact_hits[:max_matches]], True
        # File-only mention: combine with query token overlap to pick the right function(s) in that file
        mentioned_files = {h[1]["file"] for h in exact_hits}
        q_tokens = set(_tokenize(query))
        scoped = []
        for e in entries:
            if e["file"] not in mentioned_files:
                continue
            ov = len(q_tokens & e["tokens"])
            scoped.append((ov, e))
        scoped.sort(key=lambda pair: (-pair[0], pair[1]["start"]))
        if scoped and scoped[0][0] >= 1:
            return [s[1] for s in scoped[:max_matches]], True
        return [s[1] for s in scoped[:max_matches]], True

    q_tokens = set(_tokenize(query))
    if not q_tokens:
        return [], False

    scored: List[Tuple[float, dict]] = []
    for e in entries:
        overlap = q_tokens & e["tokens"]
        if not overlap:
            continue
        sym_toks = set(_tokenize(e["short"]))
        sym_overlap = q_tokens & sym_toks
        score = len(overlap) * 1.0 + len(sym_overlap) * 1.5
        if score >= 2.5 or (len(sym_overlap) >= 1 and len(q_tokens) <= 2):
            scored.append((score, e))

    scored.sort(key=lambda pair: (-pair[0], len(pair[1]["short"]), pair[1]["start"]))
    if not scored:
        return [], False
    # Require strong relevance when there's no exact symbol/file hit
    if scored[0][0] < 3.0 and len(q_tokens) > 2:
        return [], False
    return [s[1] for s in scored[:max_matches]], False


def _read_slice(abs_path: str, start: int, end: int, max_lines: int = 120) -> str:
    s = max(1, int(start))
    e = int(end) if int(end) >= s else (s + 59)
    capped_end = min(e, s + max_lines - 1)
    out: List[str] = []
    try:
        with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
            for idx, line in enumerate(f, start=1):
                if idx < s:
                    continue
                if idx > capped_end:
                    break
                out.append(f"{idx}: {line.rstrip()}")
    except OSError:
        return ""
    if e > capped_end:
        out.append(f"... [trimmed at L{capped_end} of L{e}]")
    return "\n".join(out)


def _should_lookup_semantically(
    query: str,
    is_deep_work: bool,
    decide_choice_fn: Optional[Callable] = None,
) -> bool:
    if decide_choice_fn is None:
        return bool(is_deep_work)
    q_clean = str(query or "").strip()
    if len(q_clean) < 6:
        return False
    low = q_clean.lower()
    # Only spend a Decision 2 call when the message plausibly asks about Udo's own code/architecture
    repo_cues = (
        "udo", "code", "function", "method", "class", "file", "line", "bug", "error",
        "where is", "show me", "implemented", "logic", "prompt", "location", "quote",
        "map", "module", "handler", "endpoint", "database", "baileys", "worker",
    )
    if not (is_deep_work or any(c in low for c in repo_cues)):
        return False
    try:
        res = decide_choice_fn(
            text_input=f"Admin message to Project Udo bot: {q_clean[:350]}",
            instructions=(
                "Decide whether the bot owner is asking to inspect Project Udo's own source code, "
                "functions, files, line numbers, or internal implementation (REPO_LOOKUP) vs anything else (OTHER)."
            ),
            criteria={
                "REPO_LOOKUP": (
                    "Asking where a bot feature/function/file lives in Project Udo, asking to show/explain/check "
                    "a specific function or bug inside Udo's own codebase (e.g. quote reply, location sync, DB, worker)."
                ),
                "OTHER": (
                    "General chat, greetings, asking where the owner physically is, writing standalone/external code "
                    "unrelated to Udo's repo, math/assignments, or WhatsApp alerts/contacts."
                ),
            },
            task_label="Admin CodeMap Triage",
        )
        if not res or not res.get("choice"):
            return False
        choice = str(res["choice"]).upper()
        conf = float(res.get("confidence") or 0.0)
        if choice == "REPO_LOOKUP" and conf >= 0.65:
            print(
                f"   🗺️ [CodeMap Triage | {res.get('model')} K#{res.get('key_num')} | "
                f"{res.get('latency_ms')}ms | conf={conf:.2f}] -> REPO_LOOKUP"
            )
            return True
        return False
    except Exception as err:
        print(f"   ⚠️ [CodeMap Triage] Skipped ({err})")
        return False


def lookup_code_context(
    query: str,
    is_admin: bool = False,
    is_dm: bool = False,
    is_deep_work: bool = False,
    decide_choice_fn: Optional[Callable] = None,
    repo_root: Optional[str] = None,
    max_matches: int = 3,
    max_lines_total: int = 240,
) -> str:
    """
    Returns a compact, read-only CODE_MAP slice for admin DMs (Nexus-prime) ONLY.
    Always returns '' for non-admins and group chats.
    """
    if not (is_admin and is_dm):
        return ""
    clean_q = str(query or "").strip()
    if not clean_q:
        return ""

    root = os.path.realpath(repo_root or _REPO_ROOT)
    entries = load_code_map(root)
    if not entries:
        return ""

    # Fast exact symbol/file check (0 API calls)
    matches, had_exact = _match_entries(clean_q, entries, max_matches=max_matches)
    if not had_exact:
        if not _should_lookup_semantically(clean_q, is_deep_work=is_deep_work, decide_choice_fn=decide_choice_fn):
            return ""
        if not matches:
            return ""

    # If the user asked for a specific file without a specific function, also list its outline lines concisely
    blocks: List[str] = []
    lines_used = 0
    for m in matches:
        abs_path = _is_safe_rel_path(m["file"], root)
        if not abs_path:
            continue
        remaining = max_lines_total - lines_used
        if remaining <= 10:
            break
        per_sym_cap = min(120, remaining)
        snippet = _read_slice(abs_path, m["start"], m["end"], max_lines=per_sym_cap)
        if not snippet:
            continue
        line_range = f"L{m['start']}-L{m['end']}" if m["end"] >= m["start"] else f"L{m['start']}+"
        blocks.append(f"### {m['file']} :: `{m['symbol']}` ({line_range})\n```code\n{snippet}\n```")
        lines_used += len(snippet.splitlines())

    if not blocks:
        return ""
    print(f"   🗺️ [CodeMap Lookup] Served {len(blocks)} slice(s), {lines_used} lines for admin DM")
    return (
        "*** UDO REPO CODE_MAP SLICE (ADMIN READ-ONLY — EXACT LIVE CODE) ***\n"
        + "\n\n".join(blocks)
        + "\n"
    )
