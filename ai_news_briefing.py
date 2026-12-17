import concurrent.futures
import email.utils
import gzip
import html as _html
import json
import re
import threading
import time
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
        # Atom feed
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
        # RSS 2.0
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

    # Sort newest first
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

    # If strict recency cutoff returned too few items, relax age limit cleanly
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


def _deterministic_bullets(items: list, max_bullets: int = 6) -> str:
    lines = []
    for it in items[:max_bullets]:
        title = str(it.get("title") or "").strip()
        dt = str(it.get("pub_label") or "").strip()
        dt_part = f" ({dt})" if dt else ""
        summ = str(it.get("summary") or "").strip()
        if summ and summ.lower().startswith(title.lower()[:25]):
            summ = summ[len(title):].lstrip(" .:-—")
        if summ:
            # First concise sentence only
            first_sent = re.split(r"(?<=[.!?])\s+", summ)[0][:130].strip()
            lines.append(f"• *{title}{dt_part}:* {first_sent}")
        else:
            lines.append(f"• *{title}{dt_part}* ({it.get('source', 'AI')})")
    return "\n".join(lines)


def build_ai_news_briefing(
    brain=None,
    db=None,
    scope: str = "google_ai",
    max_bullets: int = 6,
    only_new: bool = False,
) -> dict:
    """
    Fetches live official AI news RSS items and condenses them into a crisp
    5-6 bullet WhatsApp summary (0 flagship Gemini quota burned).
    """
    clean_scope = "all_ai" if str(scope or "").strip().lower() == "all_ai" else "google_ai"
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
            }
        selected = unseen[:10]
    else:
        selected = items[:12]

    if not selected:
        return {
            "ok": False,
            "skipped": False,
            "error": "Could not fetch any AI news items from RSS feeds right now.",
            "title": f"🗞️ {scope_label} ({today_wat})",
            "message": "",
            "count": 0,
            "item_keys": [],
        }

    # Build compact feed context for fast Flash-Lite / Gemma 4 summarization
    feed_lines = []
    for idx, it in enumerate(selected, 1):
        dt_bit = f" [{it['pub_label']}]" if it.get("pub_label") else ""
        summ_bit = f" — {it['summary'][:220]}" if it.get("summary") else ""
        feed_lines.append(f"{idx}. ({it['source']}{dt_bit}) {it['title']}{summ_bit}")

    prompt = (
        f"You are summarizing the latest AI news for Daniel on WhatsApp (Today: {today_wat}).\n"
        f"Below are REAL verified headlines from official AI feeds:\n\n"
        + "\n".join(feed_lines)
        + "\n\n"
        f"Pick the {min(max_bullets, len(selected))} MOST IMPORTANT / EXCITING AI model, product, or research stories (skip minor local data-center or non-AI corporate posts unless nothing else exists).\n"
        "STRICT FORMAT RULES:\n"
        "- Output ONLY bullet points using `• *Short Headline (DD Mon):* One crisp plain-English sentence (under 18 words).`\n"
        "- NO intro line, NO outro line, NO URLs, NO paragraphs, NO markdown code fences.\n"
        "- Stick strictly to facts in the list above — do NOT invent release details."
    )

    summary_text = ""
    if brain is not None:
        try:
            if hasattr(brain, "_generate_emergency_lifeboat"):
                summary_text = brain._generate_emergency_lifeboat(
                    prompt,
                    long_output=False,
                    deep_work=False,
                    category="ai_news_briefing",
                ) or ""
            if not summary_text and hasattr(brain, "_generate_gemma_fallback"):
                summary_text = brain._generate_gemma_fallback(
                    prompt,
                    long_output=False,
                    deep_work=False,
                    category="ai_news_briefing",
                    reason="ai_news",
                ) or ""
        except Exception as ai_err:
            print(f"   ⚠️ [AI News] Summarizer error (using RSS fallback): {ai_err}")

    clean_summary = str(summary_text or "").strip()
    clean_summary = re.sub(r"^```[a-z]*\s*|\s*```$", "", clean_summary, flags=re.IGNORECASE).strip()
    # Normalize leading '-' or '*' bullets to WhatsApp '•'
    bullet_lines = []
    for ln in clean_summary.splitlines():
        s = ln.strip()
        if not s:
            continue
        if re.match(r"^[-*•]\s+", s):
            s = "• " + re.sub(r"^[-*•]\s+", "", s)
            bullet_lines.append(s)
    if len(bullet_lines) >= 2:
        final_body = "\n".join(bullet_lines[:max_bullets])
    else:
        final_body = _deterministic_bullets(selected, max_bullets=max_bullets)

    return {
        "ok": True,
        "skipped": False,
        "title": f"🗞️ {scope_label} ({today_wat})",
        "message": final_body,
        "count": len(bullet_lines) if len(bullet_lines) >= 2 else min(max_bullets, len(selected)),
        "item_keys": all_fetched_keys,
        "scope": clean_scope,
    }


def send_ai_news_briefing(
    bot,
    processor,
    db,
    send_fn,
    scope: str = None,
    target: str = "Nexus-prime",
    only_new: bool = False,
    trigger: str = "manual",
) -> tuple:
    """
    Fetches, summarizes, and sends the AI News Digest directly to Admin on WhatsApp.
    Returns (http_status: int, payload: dict).
    """
    if not _ai_news_lock.acquire(blocking=False):
        return 429, {"ok": False, "error": "An AI News briefing is already running right now."}
    try:
        settings = db.get_bot_settings() if (db is not None and hasattr(db, "get_bot_settings")) else {}
        chosen_scope = scope or settings.get("ai_news_scope") or "google_ai"
        brain = getattr(processor, "brain", None)
        res = build_ai_news_briefing(
            brain=brain,
            db=db,
            scope=chosen_scope,
            max_bullets=6,
            only_new=only_new,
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
            print(f"   🗞️ [AI News] Sent {res['count']} bullet(s) ({chosen_scope}, trigger={trigger}) -> {target}")
            resp["title"] = res["title"]
            resp["bullets"] = res["count"]
            resp["scope"] = res.get("scope", chosen_scope)
            resp["message"] = f"Sent {res['count']} AI news updates to {target}!"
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
        # Brief initial settle so WhatsApp socket & directory finish warming up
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
                        # Fire within 3-hour window after scheduled WAT time (catches container restarts cleanly)
                        if 0 <= (now_min - target_min) <= 180:
                            worker_st = bot.get_status() if hasattr(bot, "get_status") else {}
                            if worker_st.get("connected"):
                                code, resp = send_ai_news_briefing(
                                    bot=bot,
                                    processor=processor,
                                    db=db,
                                    send_fn=send_fn,
                                    scope=settings.get("ai_news_scope") or "google_ai",
                                    target="Nexus-prime",
                                    only_new=bool(last_sent_date),
                                    trigger="daily_schedule",
                                )
                                if code == 200 and resp.get("skipped"):
                                    # Mark today checked so we don't re-poll feeds every 30s when nothing new posted
                                    db.set_state("ai_news_last_sent_date", today_str)
            except Exception as e:
                print(f"   ⚠️ [AI News Scheduler] Loop error: {e}")
            time.sleep(45)

    t = threading.Thread(target=_loop, daemon=True, name="ai-news-scheduler")
    t.start()
