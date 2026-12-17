import concurrent.futures
import email.utils
import gzip
import html as _html
import json
import re
import threading
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

WAT_TZ = timezone(timedelta(hours=1))

GOOGLE_AI_FEEDS = [
    ("Google AI", "https://blog.google/innovation-and-ai/rss/"),
    ("Gemini Models", "https://blog.google/innovation-and-ai/models-and-research/gemini-models/rss/"),
    ("Gemini App", "https://blog.google/innovation-and-ai/products/gemini-app/rss/"),
    ("DeepMind", "https://deepmind.google/blog/rss.xml"),
]

EXTRA_ALL_AI_FEEDS = [
    ("OpenAI", "https://openai.com/news/rss.xml"),
    ("TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/"),
]

ALLOWED_META_HOSTS = (
    "blog.google",
    "deepmind.google",
    "openai.com",
    "techcrunch.com",
    "huggingface.co",
)

_META_DESC_PATTERNS = (
    re.compile(
        r"""<meta[^>]+(?:property|name)=['"](?:og:description|twitter:description|description)['"][^>]+content=['"]([^'"]+)['"]""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""<meta[^>]+content=['"]([^'"]+)['"][^>]+(?:property|name)=['"](?:og:description|twitter:description|description)['"]""",
        re.IGNORECASE,
    ),
)

_ai_news_lock = threading.Lock()
_scheduler_started = False


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    txt = _html.unescape(str(raw))
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = re.sub(r"\s+", " ", txt).strip()
    return txt


def _parse_date_to_ts(raw_date: str) -> float:
    s = str(raw_date or "").strip()
    if not s:
        return 0.0
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        pass
    try:
        iso = s.replace("Z", "+00:00")
        dt = datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return 0.0


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.split("}", 1)[1].lower()
    return tag.lower()


def _is_allowed_official_url(url: str) -> bool:
    try:
        p = urllib.parse.urlparse(str(url or "").strip())
        if p.scheme != "https":
            return False
        host = (p.hostname or "").lower()
        return any(host == h or host.endswith("." + h) for h in ALLOWED_META_HOSTS)
    except Exception:
        return False


def _fetch_official_meta_description(url: str, timeout: float = 4.5) -> str:
    """Fetches <meta property="og:description"> / <meta name="description"> from official article pages."""
    if not _is_allowed_official_url(url):
        return ""
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ProjectUdo-AINews/1.0 (+https://github.com/daniyung07/autobot-bailey)",
                "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                "Accept-Encoding": "gzip, identity",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read(36_000)
            enc = str(resp.headers.get("Content-Encoding") or "").lower()
            if "gzip" in enc or raw_bytes[:2] == b"\x1f\x8b":
                try:
                    raw_bytes = gzip.decompress(raw_bytes)
                except Exception:
                    # Partial gzip read; decode safely if incomplete
                    import zlib
                    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
                    raw_bytes = d.decompress(raw_bytes)
        head_html = raw_bytes.decode("utf-8", errors="ignore")
        best = ""
        for pat in _META_DESC_PATTERNS:
            for m in pat.finditer(head_html):
                cand = _strip_html(m.group(1))
                # Strip boilerplate CTA suffixes like "Get the details."
                cand = re.sub(r"\s*Get the details\.?\s*$", "", cand, flags=re.IGNORECASE).strip()
                if len(cand) > len(best):
                    best = cand
        return best[:320]
    except Exception:
        return ""


def _enrich_missing_summaries(items: list) -> None:
    """Concurrently fills empty/short RSS descriptions (e.g. deepmind.google) from official og:description."""
    targets = [it for it in items if len(str(it.get("summary") or "").strip()) < 40 and it.get("link")]
    if not targets:
        return
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, len(targets))) as pool:
        fut_map = {pool.submit(_fetch_official_meta_description, it["link"]): it for it in targets}
        try:
            for fut in concurrent.futures.as_completed(fut_map, timeout=6.0):
                it = fut_map[fut]
                try:
                    desc = fut.result() or ""
                    if desc:
                        it["summary"] = desc
                        it["meta_enriched"] = True
                except Exception:
                    continue
        except concurrent.futures.TimeoutError:
            pass


def _fetch_single_feed(source_name: str, url: str, timeout: float = 8.0) -> list:
    items = []
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "ProjectUdo-AINews/1.0 (+https://github.com/daniyung07/autobot-bailey)",
                "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
                "Accept-Encoding": "gzip, identity",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_bytes = resp.read(2_000_000)
            enc = str(resp.headers.get("Content-Encoding") or "").lower()
            if "gzip" in enc or raw_bytes[:2] == b"\x1f\x8b":
                raw_bytes = gzip.decompress(raw_bytes)
        root = ET.fromstring(raw_bytes)
    except Exception as e:
        print(f"   ⚠️ [AI News RSS] Failed {source_name} ({url}): {e}")
        return items

    root_tag = _local_tag(root.tag)
    if root_tag == "feed":
        for entry in root:
            if _local_tag(entry.tag) != "entry":
                continue
            title = ""
            link = ""
            summary = ""
            pub_raw = ""
            for child in entry:
                ct = _local_tag(child.tag)
                if ct == "title" and not title:
                    title = _strip_html(child.text or "")
                elif ct == "link" and not link:
                    href = child.attrib.get("href") or (child.text or "")
                    if href:
                        link = href.strip()
                elif ct in ("summary", "content") and not summary:
                    summary = _strip_html(child.text or "")
                elif ct in ("published", "updated") and not pub_raw:
                    pub_raw = (child.text or "").strip()
            if not title:
                continue
            ts = _parse_date_to_ts(pub_raw)
            items.append({
                "source": source_name,
                "title": title[:220],
                "link": link[:500],
                "summary": summary[:320],
                "pub_ts": ts,
                "pub_label": datetime.fromtimestamp(ts, WAT_TZ).strftime("%d %b") if ts > 0 else "",
            })
    else:
        for item in root.iter():
            if _local_tag(item.tag) != "item":
                continue
            title = ""
            link = ""
            summary = ""
            pub_raw = ""
            for child in item:
                ct = _local_tag(child.tag)
                if ct == "title" and not title:
                    title = _strip_html(child.text or "")
                elif ct == "link" and not link:
                    link = (child.text or "").strip()
                elif ct in ("description", "encoded") and not summary:
                    summary = _strip_html(child.text or "")
                elif ct in ("pubdate", "date", "published", "updated") and not pub_raw:
                    pub_raw = (child.text or "").strip()
            if not title:
                continue
            ts = _parse_date_to_ts(pub_raw)
            items.append({
                "source": source_name,
                "title": title[:220],
                "link": link[:500],
                "summary": summary[:320],
                "pub_ts": ts,
                "pub_label": datetime.fromtimestamp(ts, WAT_TZ).strftime("%d %b") if ts > 0 else "",
            })
            if len(items) >= 25:
                break

    return items


def fetch_ai_news_items(scope: str = "google_ai", max_items: int = 14, max_age_days: int = 14) -> list:
    """Fetches, deduplicates, and sorts recent AI news articles from official RSS feeds."""
    clean_scope = str(scope or "google_ai").strip().lower()
    feeds = list(GOOGLE_AI_FEEDS)
    if clean_scope == "all_ai":
        feeds.extend(EXTRA_ALL_AI_FEEDS)

    raw_items = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(feeds))) as pool:
        futs = [pool.submit(_fetch_single_feed, name, url) for name, url in feeds]
        for fut in concurrent.futures.as_completed(futs, timeout=14):
            try:
                raw_items.extend(fut.result() or [])
            except Exception:
                continue

    raw_items.sort(key=lambda x: float(x.get("pub_ts") or 0.0), reverse=True)

    cutoff_ts = time.time() - (max_age_days * 86400)
    deduped = []
    seen_links = set()
    seen_titles = set()

    for it in raw_items:
        ts = float(it.get("pub_ts") or 0.0)
        if ts > 0 and ts < cutoff_ts:
            continue
        link_key = re.sub(r"[?#].*$", "", str(it.get("link") or "").strip().lower()).rstrip("/")
        title_key = re.sub(r"[^a-z0-9]+", "", str(it.get("title") or "").lower())[:48]
        if (link_key and link_key in seen_links) or (title_key and title_key in seen_titles):
            continue
        if link_key:
            seen_links.add(link_key)
        if title_key:
            seen_titles.add(title_key)
        deduped.append(it)
        if len(deduped) >= max_items:
            break

    if len(deduped) < 4 and raw_items:
        for it in raw_items:
            link_key = re.sub(r"[?#].*$", "", str(it.get("link") or "").strip().lower()).rstrip("/")
            title_key = re.sub(r"[^a-z0-9]+", "", str(it.get("title") or "").lower())[:48]
            if (link_key and link_key in seen_links) or (title_key and title_key in seen_titles):
                continue
            if link_key:
                seen_links.add(link_key)
            if title_key:
                seen_titles.add(title_key)
            deduped.append(it)
            if len(deduped) >= max_items:
                break

    return deduped


def _load_seen_keys(db) -> list:
    if db is None:
        return []
    try:
        raw = db.get_state("ai_news_seen_keys", "[]")
        arr = json.loads(raw) if raw else []
        return [str(x) for x in arr if str(x).strip()] if isinstance(arr, list) else []
    except Exception:
        return []


def _save_seen_keys(db, keys: list):
    if db is None:
        return
    try:
        trimmed = list(dict.fromkeys([str(k) for k in keys if str(k).strip()]))[-200:]
        db.set_state("ai_news_seen_keys", json.dumps(trimmed))
    except Exception:
        pass


def _item_keys(it: dict) -> list:
    out = []
    link = re.sub(r"[?#].*$", "", str(it.get("link") or "").strip().lower()).rstrip("/")
    if link:
        out.append(link)
    tkey = "t:" + re.sub(r"[^a-z0-9]+", "", str(it.get("title") or "").lower())[:52]
    if len(tkey) > 6:
        out.append(tkey)
    return out


def _extract_numeric_tokens(text: str) -> set:
    """Extracts numbers/percentages/prices/versions (e.g. '4', '50%', '$0.10', '256k', '3.5')."""
    if not text:
        return set()
    return set(re.findall(r"(?:\$\s*)?\d+(?:[.,]\d+)?(?:%|k|m|b|x|hz|ms)?", str(text).lower()))


def _has_ungrounded_numbers(candidate_text: str, source_text: str) -> bool:
    """Returns True if candidate_text introduces any number/stat not present in official source_text."""
    cand_nums = _extract_numeric_tokens(candidate_text)
    if not cand_nums:
        return False
    src_nums = _extract_numeric_tokens(source_text)
    src_raw_digits = set(re.findall(r"\d+(?:\.\d+)?", str(source_text).lower()))
    for tok in cand_nums:
        norm = tok.replace(" ", "").replace(",", "")
        if norm in src_nums:
            continue
        bare = re.sub(r"[^0-9.]", "", norm)
        if bare and bare in src_raw_digits:
            continue
        return True
    return False


def _format_verified_bullet(headline: str, summary: str, item: dict, include_links: bool = True) -> str:
    dt = str(item.get("pub_label") or "").strip()
    dt_part = f" ({dt})" if dt else ""
    h_clean = re.sub(r"[*\n\r]+", " ", str(headline or item.get("title") or "")).strip()[:90]
    s_clean = re.sub(r"[\n\r]+", " ", str(summary or "")).strip()[:175]
    if s_clean:
        line = f"• *{h_clean}{dt_part}:* {s_clean}"
    else:
        line = f"• *{h_clean}{dt_part}* ({item.get('source', 'AI')})"
    link = str(item.get("link") or "").strip()
    if include_links and _is_allowed_official_url(link):
        line += f"\n  🔗 {link}"
    return line


def _official_summary_for_item(item: dict) -> str:
    title = str(item.get("title") or "").strip()
    summ = str(item.get("summary") or "").strip()
    if summ and title and summ.lower().startswith(title.lower()[:28]):
        summ = summ[len(title):].lstrip(" .:-—")
    if summ:
        first_sent = re.split(r"(?<=[.!?])\s+", summ)[0][:155].strip()
        return first_sent
    return ""


def _deterministic_bullets(items: list, max_bullets: int = 6, include_links: bool = True) -> str:
    lines = []
    for it in items[:max_bullets]:
        lines.append(
            _format_verified_bullet(
                headline=it.get("title") or "",
                summary=_official_summary_for_item(it),
                item=it,
                include_links=include_links,
            )
        )
    return "\n".join(lines)


def _parse_grounded_json(raw_text: str) -> list:
    txt = str(raw_text or "").strip()
    if not txt:
        return []
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.IGNORECASE).strip()
    candidates = [txt]
    m_arr = re.search(r"\[.*\]", txt, re.DOTALL)
    if m_arr:
        candidates.append(m_arr.group(0))
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, list):
                return [x for x in obj if isinstance(x, dict)]
            if isinstance(obj, dict) and isinstance(obj.get("items"), list):
                return [x for x in obj["items"] if isinstance(x, dict)]
        except Exception:
            continue
    return []


def build_ai_news_briefing(
    brain=None,
    db=None,
    scope: str = "google_ai",
    max_bullets: int = 6,
    only_new: bool = False,
    mode: str = "grounded_ai",
    include_links: bool = True,
) -> dict:
    """
    Fetches live official AI news RSS items, enriches blank descriptions from official
    og:description tags, and produces a strictly verified WhatsApp digest with
    near-zero hallucination (temperature=0.0 + index/number verification + optional raw zero-AI mode).
    """
    clean_scope = "all_ai" if str(scope or "").strip().lower() == "all_ai" else "google_ai"
    clean_mode = "raw_rss" if str(mode or "").strip().lower() == "raw_rss" else "grounded_ai"
    scope_label = "AI News Digest" if clean_scope == "all_ai" else "Google AI News Digest"
    today_wat = datetime.now(WAT_TZ).strftime("%d %b %Y")

    items = fetch_ai_news_items(scope=clean_scope, max_items=14, max_age_days=14)
    seen_before = set(_load_seen_keys(db)) if db is not None else set()
    all_fetched_keys = []
    for it in items:
        all_fetched_keys.extend(_item_keys(it))

    if only_new and seen_before:
        unseen = [it for it in items if not any(k in seen_before for k in _item_keys(it))]
        if not unseen:
            return {
                "ok": True,
                "skipped": True,
                "reason": "no_new_items",
                "title": f"🗞️ {scope_label} ({today_wat})",
                "message": "",
                "count": 0,
                "item_keys": all_fetched_keys,
                "mode": clean_mode,
            }
        selected = unseen[:10]
    else:
        selected = items[:12]

    if not selected:
        return {
            "ok": False,
            "skipped": False,
            "error": "Could not fetch any AI news items from official RSS feeds right now.",
            "title": f"🗞️ {scope_label} ({today_wat})",
            "message": "",
            "count": 0,
            "item_keys": [],
            "mode": clean_mode,
        }

    # Safeguard 1: Enrich empty RSS descriptions (like deepmind.google) from official og:description meta tags
    _enrich_missing_summaries(selected)

    # Zero-AI mode: verbatim official RSS titles + official meta descriptions + links
    if clean_mode == "raw_rss" or brain is None:
        raw_body = _deterministic_bullets(selected, max_bullets=max_bullets, include_links=include_links)
        return {
            "ok": True,
            "skipped": False,
            "title": f"🗞️ {scope_label} ({today_wat})",
            "message": raw_body,
            "count": min(max_bullets, len(selected)),
            "item_keys": all_fetched_keys,
            "scope": clean_scope,
            "mode": "raw_rss",
            "verified": True,
        }

    # Safeguard 2: Numbered source catalog + temperature=0.0 strict JSON index mapping
    feed_lines = []
    for idx, it in enumerate(selected, 1):
        summ_bit = f" | Official summary: {it['summary'][:240]}" if it.get("summary") else ""
        feed_lines.append(f"[{idx}] ({it['source']}) Title: {it['title']}{summ_bit}")

    prompt = (
        f"You are creating a strictly factual AI news digest for Daniel (Today: {today_wat}).\n"
        "Here are REAL verified articles from official feeds:\n\n"
        + "\n".join(feed_lines)
        + "\n\n"
        f"Pick the {min(max_bullets, len(selected))} MOST IMPORTANT AI model, product, or research stories (skip minor corporate/data-center/PR posts if stronger AI launches exist).\n"
        "ANTI-HALLUCINATION RULES (MANDATORY):\n"
        "- Return ONLY a valid JSON array of objects: "
        '[{"id": 1, "headline": "Short 2-6 word title", "summary": "One factual sentence under 18 words"}]\n'
        "- Every `id` MUST match a bracketed `[N]` article above.\n"
        "- Use ONLY facts explicitly written in that article's Title and Official summary. Do NOT add outside specs, numbers, prices, dates, or URLs.\n"
        "- Output raw compact JSON ONLY (no markdown fences, no commentary)."
    )

    ai_raw = ""
    try:
        if hasattr(brain, "_generate_emergency_lifeboat"):
            ai_raw = brain._generate_emergency_lifeboat(
                prompt,
                temperature=0.0,
                long_output=False,
                deep_work=False,
                category="ai_news_briefing",
            ) or ""
        if not ai_raw and hasattr(brain, "_generate_gemma_fallback"):
            ai_raw = brain._generate_gemma_fallback(
                prompt,
                temperature=0.0,
                long_output=False,
                deep_work=False,
                category="ai_news_briefing",
                reason="ai_news",
            ) or ""
    except Exception as ai_err:
        print(f"   ⚠️ [AI News] Grounded summarizer error (using verbatim RSS fallback): {ai_err}")

    # Safeguard 3: Python verifies every single JSON item against real RSS records + checks for invented numbers
    parsed_entries = _parse_grounded_json(ai_raw)
    verified_lines = []
    used_ids = set()
    guard_replacements = 0

    for entry in parsed_entries:
        try:
            idx_val = int(entry.get("id"))
        except Exception:
            continue
        if idx_val < 1 or idx_val > len(selected) or idx_val in used_ids:
            continue
        used_ids.add(idx_val)
        src_item = selected[idx_val - 1]
        src_corpus = f"{src_item.get('title', '')} {src_item.get('summary', '')}"

        cand_head = str(entry.get("headline") or "").strip() or str(src_item.get("title") or "")
        cand_sum = str(entry.get("summary") or "").strip()

        # Drop/replace any invented numbers or ungrounded stats automatically
        if _has_ungrounded_numbers(cand_head, src_corpus):
            cand_head = str(src_item.get("title") or "")
            guard_replacements += 1
        if (not cand_sum) or _has_ungrounded_numbers(cand_sum, src_corpus):
            cand_sum = _official_summary_for_item(src_item)
            guard_replacements += 1

        verified_lines.append(
            _format_verified_bullet(
                headline=cand_head,
                summary=cand_sum,
                item=src_item,
                include_links=include_links,
            )
        )
        if len(verified_lines) >= max_bullets:
            break

    if guard_replacements:
        print(f"   🛡️ [AI News Guard] Replaced {guard_replacements} ungrounded stat/text snippet(s) with verbatim official text.")

    if len(verified_lines) >= 2:
        final_body = "\n".join(verified_lines)
        final_count = len(verified_lines)
    else:
        final_body = _deterministic_bullets(selected, max_bullets=max_bullets, include_links=include_links)
        final_count = min(max_bullets, len(selected))

    return {
        "ok": True,
        "skipped": False,
        "title": f"🗞️ {scope_label} ({today_wat})",
        "message": final_body,
        "count": final_count,
        "item_keys": all_fetched_keys,
        "scope": clean_scope,
        "mode": clean_mode,
        "verified": True,
    }


def send_ai_news_briefing(
    bot,
    processor,
    db,
    send_fn,
    scope: str = None,
    mode: str = None,
    include_links=None,
    target: str = "Nexus-prime",
    only_new: bool = False,
    trigger: str = "manual",
) -> tuple:
    """
    Fetches, verifies, summarizes, and sends the AI News Digest directly to Admin on WhatsApp.
    Returns (http_status: int, payload: dict).
    """
    if not _ai_news_lock.acquire(blocking=False):
        return 429, {"ok": False, "error": "An AI News briefing is already running right now."}
    try:
        settings = db.get_bot_settings() if (db is not None and hasattr(db, "get_bot_settings")) else {}
        chosen_scope = scope or settings.get("ai_news_scope") or "google_ai"
        chosen_mode = mode or settings.get("ai_news_mode") or "grounded_ai"
        chosen_links = (
            bool(include_links)
            if include_links is not None
            else bool(settings.get("ai_news_include_links", True))
        )
        brain = getattr(processor, "brain", None)
        res = build_ai_news_briefing(
            brain=brain,
            db=db,
            scope=chosen_scope,
            max_bullets=6,
            only_new=only_new,
            mode=chosen_mode,
            include_links=chosen_links,
        )
        if not res.get("ok"):
            return 502, {"ok": False, "error": res.get("error") or "Failed to build AI News digest."}
        if res.get("skipped"):
            return 200, {
                "ok": True,
                "skipped": True,
                "sent": False,
                "message": "No new AI news stories since your last briefing.",
            }

        code, resp = send_fn(
            bot,
            processor,
            target=target,
            title=res["title"],
            message=res["message"],
        )
        if code == 200 and resp.get("ok"):
            now_wat = datetime.now(WAT_TZ)
            if db is not None:
                db.set_state("ai_news_last_sent_date", now_wat.strftime("%Y-%m-%d"))
                db.set_state("ai_news_last_sent_wat", now_wat.strftime("%d %b %Y, %I:%M %p WAT"))
                db.set_state("ai_news_last_preview", res["message"][:300])
                existing_keys = _load_seen_keys(db)
                _save_seen_keys(db, existing_keys + (res.get("item_keys") or []))
            print(
                f"   🗞️ [AI News] Sent {res['count']} verified bullet(s) "
                f"({chosen_scope}, mode={res.get('mode')}, links={chosen_links}, trigger={trigger}) -> {target}"
            )
            resp["title"] = res["title"]
            resp["bullets"] = res["count"]
            resp["scope"] = res.get("scope", chosen_scope)
            resp["mode"] = res.get("mode", chosen_mode)
            resp["message"] = f"Sent {res['count']} verified AI news updates to {target}!"
        return code, resp
    finally:
        _ai_news_lock.release()


def _parse_hhmm_minutes(hhmm: str, default_min: int = 8 * 60) -> int:
    m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*$", str(hhmm or ""))
    if not m:
        return default_min
    hh = max(0, min(23, int(m.group(1))))
    mm = max(0, min(59, int(m.group(2))))
    return hh * 60 + mm


def start_ai_news_scheduler(bot, processor, db, send_fn):
    """Starts a lightweight 24/7 daemon checking the daily Nigeria WAT AI News schedule."""
    global _scheduler_started
    if _scheduler_started:
        return
    _scheduler_started = True

    def _loop():
        print("   🗞️ Daily AI News Briefing Scheduler Started (WAT).")
        time.sleep(15)
        while True:
            try:
                settings = db.get_bot_settings() if hasattr(db, "get_bot_settings") else {}
                if bool(settings.get("ai_news_enabled", True)):
                    now_wat = datetime.now(WAT_TZ)
                    today_str = now_wat.strftime("%Y-%m-%d")
                    last_sent_date = str(db.get_state("ai_news_last_sent_date", "") or "").strip()
                    if last_sent_date != today_str:
                        target_min = _parse_hhmm_minutes(settings.get("ai_news_time_wat") or "08:00")
                        now_min = now_wat.hour * 60 + now_wat.minute
                        if 0 <= (now_min - target_min) <= 180:
                            worker_st = bot.get_status() if hasattr(bot, "get_status") else {}
                            if worker_st.get("connected"):
                                code, resp = send_ai_news_briefing(
                                    bot=bot,
                                    processor=processor,
                                    db=db,
                                    send_fn=send_fn,
                                    scope=settings.get("ai_news_scope") or "google_ai",
                                    mode=settings.get("ai_news_mode") or "grounded_ai",
                                    include_links=bool(settings.get("ai_news_include_links", True)),
                                    target="Nexus-prime",
                                    only_new=bool(last_sent_date),
                                    trigger="daily_schedule",
                                )
                                if code == 200 and resp.get("skipped"):
                                    db.set_state("ai_news_last_sent_date", today_str)
            except Exception as e:
                print(f"   ⚠️ [AI News Scheduler] Loop error: {e}")
            time.sleep(45)

    t = threading.Thread(target=_loop, daemon=True, name="ai-news-scheduler")
    t.start()
