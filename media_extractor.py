import os
import sys
import re
import urllib.parse
from PIL import Image
import requests

# Try to ensure UTF-8 on Windows stdout
try:
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    pass

# Try PyMuPDF, fallback to pypdf
try:
    import pymupdf as fitz
except ImportError:
    try:
        import fitz
    except ImportError:
        fitz = None

try:
    import pypdf
except ImportError:
    pypdf = None

try:
    import docx
except ImportError:
    docx = None

try:
    import winocr
except ImportError:
    winocr = None

SAFE_DOMAINS = {
    "youtube.com", "youtu.be", "instagram.com", "tiktok.com",
    "twitter.com", "x.com", "github.com", "google.com",
    "wikipedia.org", "spotify.com", "reddit.com", "stackoverflow.com",
    "linkedin.com", "facebook.com", "fb.watch", "medium.com"
}


def _safe_log(msg):
    try:
        print(msg)
    except UnicodeEncodeError:
        try:
            print(msg.encode('ascii', 'replace').decode('ascii'))
        except Exception:
            pass


def is_safe_domain(url):
    """Checks if a URL belongs to a recognized, safe platform."""
    try:
        parsed = urllib.parse.urlparse(url)
        netloc = parsed.netloc.lower()
        if netloc.startswith("www."):
            netloc = netloc[4:]
        # WhatsApp group links are often used for raid spam
        if "chat.whatsapp.com" in netloc:
            return False
        for domain in SAFE_DOMAINS:
            if netloc == domain or netloc.endswith("." + domain):
                return True
    except Exception:
        pass
    return False


def extract_document_text(file_path, max_chars=4000):
    """
    Extracts text locally from PDF, DOCX, or text files in milliseconds with 0 API tokens.
    Returns: extracted text string (or None if unreadable/scanned).
    """
    if not file_path or not os.path.exists(file_path):
        return None

    ext = os.path.splitext(file_path)[1].lower()

    # --- 1. PDF EXTRACTION ---
    if ext == ".pdf":
        # Strategy A: PyMuPDF (fastest & most accurate)
        if fitz:
            try:
                doc = fitz.open(file_path)
                text = ""
                for page in doc:
                    text += page.get_text() + "\n"
                    if len(text) >= max_chars:
                        break
                text = text.strip()
                if len(text) > 30:
                    _safe_log(f"   [LOCAL DOC] Extracted {len(text)} chars from {os.path.basename(file_path)} (0 tokens used).")
                    return text[:max_chars]
            except Exception as e:
                _safe_log(f"   [WARN] PyMuPDF extraction failed: {e}")

        # Strategy B: pypdf (pure Python fallback)
        if pypdf:
            try:
                reader = pypdf.PdfReader(file_path)
                text = ""
                for page in reader.pages:
                    t = page.extract_text()
                    if t:
                        text += t + "\n"
                    if len(text) >= max_chars:
                        break
                text = text.strip()
                if len(text) > 30:
                    _safe_log(f"   [LOCAL DOC] pypdf extracted {len(text)} chars from {os.path.basename(file_path)} (0 tokens used).")
                    return text[:max_chars]
            except Exception as e:
                _safe_log(f"   [WARN] pypdf extraction failed: {e}")

    # --- 2. DOCX EXTRACTION ---
    elif ext in [".docx", ".doc"]:
        if docx:
            try:
                doc = docx.Document(file_path)
                text = "\n".join([p.text for p in doc.paragraphs if p.text.strip()])
                text = text.strip()
                if len(text) > 20:
                    _safe_log(f"   [LOCAL DOC] docx extracted {len(text)} chars from {os.path.basename(file_path)} (0 tokens used).")
                    return text[:max_chars]
            except Exception as e:
                _safe_log(f"   [WARN] docx extraction failed: {e}")

    # --- 3. PLAIN TEXT / CODE ---
    elif ext in [".txt", ".py", ".c", ".cpp", ".java", ".json", ".md", ".csv"]:
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                text = f.read(max_chars).strip()
                if len(text) > 10:
                    _safe_log(f"   [LOCAL DOC] Plain text read: {len(text)} chars (0 tokens used).")
                    return text
        except Exception as e:
            _safe_log(f"   [WARN] Plain text read failed: {e}")

    return None


def extract_image_ocr(image_input):
    """
    Performs fast local OCR on Windows without sending to Gemini.
    `image_input` can be a file path, PIL Image, or bytes.
    Returns: extracted text string (or None).
    """
    if not winocr:
        return None

    try:
        pil_img = None
        if isinstance(image_input, str) and os.path.exists(image_input):
            pil_img = Image.open(image_input)
        elif isinstance(image_input, Image.Image):
            pil_img = image_input
        elif hasattr(image_input, 'read'):
            pil_img = Image.open(image_input)

        if pil_img:
            # Ensure RGB
            if pil_img.mode != "RGB":
                pil_img = pil_img.convert("RGB")
            ocr_res = winocr.recognize_pil_sync(pil_img)
            text = ""
            if isinstance(ocr_res, dict):
                text = ocr_res.get('text', '').strip()
            elif hasattr(ocr_res, 'text'):
                text = str(ocr_res.text).strip()

            if len(text) > 15:
                _safe_log(f"   [LOCAL OCR] Detected {len(text)} chars (0 tokens used).")
                return text
    except Exception as e:
        _safe_log(f"   [WARN] Local OCR warning: {e}")

    return None


def extract_link_preview(text_with_url):
    """
    Finds URLs in a message, safely fetches the title and summary for safe domains.
    Returns: preview string or None.
    """
    url_match = re.search(r'https?://[^\s]+', text_with_url)
    if not url_match:
        return None

    url = url_match.group(0).rstrip('.,;!?')
    if not is_safe_domain(url):
        return None

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        resp = requests.get(url, headers=headers, timeout=3.0, allow_redirects=True)
        if resp.status_code == 200:
            content = resp.text[:10000]
            title_m = re.search(r'<title[^>]*>(.*?)</title>', content, re.IGNORECASE | re.DOTALL)
            title = title_m.group(1).strip() if title_m else ""
            # Clean HTML entities
            title = re.sub(r'&[a-zA-Z0-9#]+;', ' ', title)
            if title:
                _safe_log(f"   [LINK PREVIEW] '{title[:60]}' (0 tokens used).")
                return f"[Web Link Info: {title[:120]}]"
    except Exception:
        pass

    return None
