"""
Hybrid face recognition memory for Project Udo (Option 2a + Option 1).

Primary (Option 2a): OpenCV DNN YuNet face detector + SFace 128-dim embeddings
  -> ~0 extra LLM image tokens on matches, fast CPU cosine comparison.
Fallback (Option 1): Tiny 256px reference JPEG thumbnails compared by Gemini/Gemma Vision
  -> kicks in automatically when OpenCV/ONNX models aren't available, no frontal face
     is detected (side profile, beanie, low light), or SFace cosine score is ambiguous.

Admin-only learning: ONLY the owner (Nexus-prime DM) can enroll, list, or delete faces.
Asking "who is this?" never enrolls an unknown face.
"""

import io
import json
import os
import re
import threading
import uuid
from typing import Callable, Dict, List, Optional, Tuple

try:
    from PIL import Image, ImageOps
except Exception:
    Image = None
    ImageOps = None

try:
    import cv2
    import numpy as np
except Exception:
    cv2 = None
    np = None

_MODELS_DIR = os.environ.get("UDO_FACE_MODELS_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "models"))
_YUNET_FILE = os.path.join(_MODELS_DIR, "face_detection_yunet_2023mar.onnx")
_SFACE_FILE = os.path.join(_MODELS_DIR, "face_recognition_sface_2021dec.onnx")

# Thresholds tuned around OpenCV Zoo SFace cosine similarity (standard match = 0.363)
SFACE_STRONG_THRESHOLD = 0.42
SFACE_AMBIGUOUS_THRESHOLD = 0.26
SFACE_MARGIN_MIN = 0.04

_INIT_LOCK = threading.Lock()
_DETECT_LOCK = threading.Lock()
_DETECTOR = None
_RECOGNIZER = None
_MODEL_INIT_TRIED = False
_MODEL_STATUS = "not_initialized"


def _is_valid_onnx(path: str, min_bytes: int) -> bool:
    if not path or not os.path.isfile(path):
        return False
    try:
        sz = os.path.getsize(path)
        if sz < min_bytes:
            return False
        with open(path, "rb") as f:
            head = f.read(64)
        # Reject Git LFS pointers and HTML error pages
        if head.startswith(b"version https://git-lfs") or head.lstrip().startswith(b"<"):
            return False
        return True
    except OSError:
        return False


def _ensure_models() -> Tuple[Optional[object], Optional[object]]:
    global _DETECTOR, _RECOGNIZER, _MODEL_INIT_TRIED, _MODEL_STATUS
    if _MODEL_INIT_TRIED:
        return _DETECTOR, _RECOGNIZER
    with _INIT_LOCK:
        if _MODEL_INIT_TRIED:
            return _DETECTOR, _RECOGNIZER
        _MODEL_INIT_TRIED = True
        if cv2 is None or np is None:
            _MODEL_STATUS = "opencv_missing"
            return None, None
        if not (_is_valid_onnx(_YUNET_FILE, 100_000) and _is_valid_onnx(_SFACE_FILE, 20_000_000)):
            _MODEL_STATUS = "onnx_models_missing"
            print(f"   ℹ️ [FaceMemory] Local ONNX models not ready in {_MODELS_DIR} — using Option 1 Vision fallback.")
            return None, None
        try:
            _DETECTOR = cv2.FaceDetectorYN.create(_YUNET_FILE, "", (320, 320), 0.6, 0.3, 5000)
            _RECOGNIZER = cv2.FaceRecognizerSF.create(_SFACE_FILE, "")
            _MODEL_STATUS = "sface_ready"
            print("   👤 [FaceMemory] Local YuNet + SFace face recognizer ready (0-token matching active).")
        except Exception as err:
            _DETECTOR = None
            _RECOGNIZER = None
            _MODEL_STATUS = f"init_error:{err}"
            print(f"   ⚠️ [FaceMemory] Failed to load YuNet/SFace ({err}) — falling back to Vision thumbnails.")
        return _DETECTOR, _RECOGNIZER


def get_status() -> str:
    _ensure_models()
    return _MODEL_STATUS


def _faces_dir(db) -> str:
    db_path = (
        getattr(db, "db_name", "")
        or getattr(db, "db_path", "")
        or os.getenv("UDO_DB_PATH")
        or ""
    )
    if db_path:
        base = os.path.dirname(os.path.abspath(db_path))
    else:
        base = os.getenv("UDO_DATA_DIR") or "."
    path = os.path.join(base, "known_faces")
    os.makedirs(path, exist_ok=True)
    return path


def _pil_to_rgb(img_obj):
    if Image is None or img_obj is None:
        return None
    try:
        if isinstance(img_obj, (bytes, bytearray)):
            im = Image.open(io.BytesIO(img_obj))
        elif isinstance(img_obj, str):
            if not os.path.isfile(img_obj):
                return None
            im = Image.open(img_obj)
        else:
            im = img_obj.copy() if hasattr(img_obj, "copy") else img_obj
        if ImageOps is not None:
            im = ImageOps.exif_transpose(im)
        return im.convert("RGB")
    except Exception:
        return None


def _make_thumbnail(pil_rgb, max_side: int = 256):
    im = pil_rgb.copy()
    im.thumbnail((max_side, max_side))
    return im


def _extract_embedding(pil_rgb) -> Tuple[Optional[List[float]], int]:
    """
    Returns (l2_normalized_128d_list, num_faces_detected).
    Picks the largest high-confidence face in the photo.
    """
    detector, recognizer = _ensure_models()
    if detector is None or recognizer is None or cv2 is None or np is None or pil_rgb is None:
        return None, 0
    try:
        # Cap working side at 960px to keep RAM & CPU tiny on 1GB containers
        work = pil_rgb.copy()
        work.thumbnail((960, 960))
        arr = np.asarray(work)
        bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        if h < 20 or w < 20:
            return None, 0
        with _DETECT_LOCK:
            detector.setInputSize((w, h))
            _, faces = detector.detect(bgr)
            if faces is None or len(faces) == 0:
                return None, 0
            # Pick largest face weighted by confidence
            best_face = max(faces, key=lambda f: float(f[2]) * float(f[3]) * float(f[14] if len(f) > 14 else 1.0))
            aligned = recognizer.alignCrop(bgr, best_face)
            feat = recognizer.feature(aligned)
        vec = feat.flatten().astype("float32")
        norm = float(np.linalg.norm(vec))
        if norm <= 1e-8:
            return None, int(len(faces))
        vec = vec / norm
        return [round(float(x), 6) for x in vec.tolist()], int(len(faces))
    except Exception as err:
        print(f"   ⚠️ [FaceMemory] Embedding extraction error: {err}")
        return None, 0


def _extract_all_embeddings(pil_rgb, max_faces: int = 4) -> List[List[float]]:
    """Extracts up to max_faces embeddings for group/multi-person checks."""
    detector, recognizer = _ensure_models()
    if detector is None or recognizer is None or cv2 is None or np is None or pil_rgb is None:
        return []
    try:
        work = pil_rgb.copy()
        work.thumbnail((960, 960))
        arr = np.asarray(work)
        bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
        h, w = bgr.shape[:2]
        if h < 20 or w < 20:
            return []
        with _DETECT_LOCK:
            detector.setInputSize((w, h))
            _, faces = detector.detect(bgr)
            if faces is None or len(faces) == 0:
                return []
            ordered = sorted(
                list(faces),
                key=lambda f: float(f[2]) * float(f[3]) * float(f[14] if len(f) > 14 else 1.0),
                reverse=True,
            )[:max_faces]
            out: List[List[float]] = []
            for f in ordered:
                aligned = recognizer.alignCrop(bgr, f)
                feat = recognizer.feature(aligned)
                vec = feat.flatten().astype("float32")
                norm = float(np.linalg.norm(vec))
                if norm > 1e-8:
                    out.append((vec / norm).tolist())
            return out
    except Exception as err:
        print(f"   ⚠️ [FaceMemory] Multi-face extraction error: {err}")
        return []


def _cosine(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return -1.0
    if np is not None:
        va = np.asarray(a, dtype="float32")
        vb = np.asarray(b, dtype="float32")
        na = float(np.linalg.norm(va))
        nb = float(np.linalg.norm(vb))
        if na <= 1e-8 or nb <= 1e-8:
            return -1.0
        return float(np.dot(va, vb) / (na * nb))
    # Pure-Python fallback
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a) ** 0.5
    nb = sum(y * y for y in b) ** 0.5
    return (dot / (na * nb)) if (na > 1e-8 and nb > 1e-8) else -1.0


def normalize_person_name(raw: str) -> str:
    s = re.sub(r"\s+", " ", str(raw or "")).strip(" .,!?;:\"'`()[]{}")
    if not s:
        return ""
    if s.lower() in ("me", "myself", "udo", "daniel", "dani", "daniel eze", "dani yung", "eze udochukwu"):
        return "Udo"
    return " ".join(w[:1].upper() + w[1:] if len(w) > 1 else w.upper() for w in s.split())[:40]


def enroll_face(db, name: str, image_obj, source: str = "admin") -> dict:
    """
    Saves BOTH a compact 256px reference JPEG (Option 1) and an SFace embedding (Option 2a)
    if YuNet/SFace is available and detects a clear face.
    """
    clean_name = normalize_person_name(name)
    if not clean_name:
        return {"ok": False, "error": "Provide a valid person name."}
    pil_rgb = _pil_to_rgb(image_obj)
    if pil_rgb is None:
        return {"ok": False, "error": "Could not decode image."}

    # Save thumbnail (Option 1)
    folder = _faces_dir(db)
    fname = f"{uuid.uuid4().hex[:12]}.jpg"
    fpath = os.path.join(folder, fname)
    thumb = _make_thumbnail(pil_rgb, max_side=256)
    thumb.save(fpath, format="JPEG", quality=82, optimize=True)

    # Extract embedding (Option 2a)
    emb, face_count = _extract_embedding(pil_rgb)
    rec = db.add_known_face(
        name=clean_name,
        image_path=fpath,
        embedding=emb,
        source=source,
    )
    return {
        "ok": True,
        "id": rec.get("id"),
        "name": clean_name,
        "image_path": fpath,
        "embedding_saved": bool(emb),
        "faces_detected": face_count,
        "model_status": get_status(),
    }


def _load_ref_thumbnails(rows: List[dict], max_refs: int = 4) -> List[Tuple[str, object]]:
    seen_names = set()
    refs: List[Tuple[str, object]] = []
    for r in rows:
        nm = str(r.get("name") or "").strip()
        fp = str(r.get("image_path") or "").strip()
        if not nm or nm.lower() in seen_names or not fp or not os.path.isfile(fp):
            continue
        im = _pil_to_rgb(fp)
        if im is not None:
            seen_names.add(nm.lower())
            refs.append((nm, _make_thumbnail(im, max_side=256)))
            if len(refs) >= max_refs:
                break
    return refs


def identify_faces(db, image_obj, include_vision_fallback: bool = False, max_refs: int = 4) -> dict:
    """
    2-tier hybrid lookup against saved known_faces:
      1) Local YuNet + SFace cosine matching (0 extra LLM image tokens).
      2) Only when include_vision_fallback=True (e.g. user asks 'who is this?'):
         returns up to max_refs tiny 256px reference thumbnails for Gemini/Gemma Vision.
    """
    empty = {
        "mode": "none",
        "matches": [],
        "candidates": [],
        "ref_images": [],
        "prompt_note": "",
        "model_status": get_status(),
    }
    if db is None or not hasattr(db, "list_known_faces"):
        return empty
    rows = db.list_known_faces()
    if not rows:
        return empty

    pil_rgb = _pil_to_rgb(image_obj)
    if pil_rgb is None:
        return empty

    emb_rows = [r for r in rows if r.get("embedding")]
    query_embs = _extract_all_embeddings(pil_rgb, max_faces=3) if emb_rows else []

    if query_embs and emb_rows:
        strong_matches: List[dict] = []
        best_overall_per_person: Dict[str, dict] = {}

        for q_emb in query_embs:
            # Best similarity per unique person for this face
            scores_by_person: Dict[str, Tuple[float, dict]] = {}
            for r in emb_rows:
                sim = _cosine(q_emb, r["embedding"])
                key = str(r.get("norm_name") or r.get("name") or "").lower()
                if key and (key not in scores_by_person or sim > scores_by_person[key][0]):
                    scores_by_person[key] = (sim, r)
            ranked = sorted(scores_by_person.items(), key=lambda kv: -kv[1][0])
            if not ranked:
                continue
            top_score, top_row = ranked[0][1]
            runner_score = ranked[1][1][0] if len(ranked) > 1 else -1.0
            for key, (sim, row) in ranked:
                if key not in best_overall_per_person or sim > best_overall_per_person[key]["score"]:
                    best_overall_per_person[key] = {"name": row["name"], "score": round(sim, 3), "row": row}
            if top_score >= SFACE_STRONG_THRESHOLD and (len(ranked) == 1 or (top_score - runner_score) >= SFACE_MARGIN_MIN):
                if all(m["name"].lower() != top_row["name"].lower() for m in strong_matches):
                    strong_matches.append({"name": top_row["name"], "score": round(top_score, 3)})

        if strong_matches:
            lbls = ", ".join(f"{m['name']} (cosine={m['score']:.2f})" for m in strong_matches)
            return {
                "mode": "embedding_match",
                "matches": strong_matches,
                "candidates": sorted(
                    [{"name": v["name"], "score": v["score"]} for v in best_overall_per_person.values()],
                    key=lambda x: -x["score"],
                )[:max_refs],
                "ref_images": [],
                "prompt_note": (
                    f"[KNOWN FACE MATCH (Local SFace Biometric)]: {lbls}. "
                    "Use this verified name naturally if relevant — no extra guessing."
                ),
                "model_status": _MODEL_STATUS,
            }

        # Ambiguous zone -> Option 1 Vision comparison with ONLY top closest candidates
        sorted_cands = sorted(best_overall_per_person.values(), key=lambda x: -x["score"])
        ambig = [c for c in sorted_cands if c["score"] >= SFACE_AMBIGUOUS_THRESHOLD][:max_refs]
        if include_vision_fallback and ambig:
            cand_rows = [c["row"] for c in ambig]
            refs = _load_ref_thumbnails(cand_rows, max_refs=min(3, max_refs))
            if refs:
                ref_desc = ", ".join(f"Image {i+2} = saved photo of {nm}" for i, (nm, _) in enumerate(refs))
                return {
                    "mode": "vision_candidates",
                    "matches": [],
                    "candidates": [{"name": c["name"], "score": c["score"]} for c in ambig],
                    "ref_images": refs,
                    "prompt_note": (
                        f"[KNOWN FACE COMPARISON (Option 1 Fallback)]: Local SFace score was uncertain. "
                        f"Image 1 is the photo to identify. Reference thumbnails attached: {ref_desc}. "
                        "Compare facial features carefully — ONLY name a match if you are genuinely confident it's the same person; otherwise say you don't recognize them."
                    ),
                    "model_status": _MODEL_STATUS,
                }

    # Option 1 fallback when YuNet detected no clear face (side profile/beanie/low light) or OpenCV/models missing
    if include_vision_fallback:
        refs = _load_ref_thumbnails(rows, max_refs=max_refs)
        if refs:
            ref_desc = ", ".join(f"Image {i+2} = saved photo of {nm}" for i, (nm, _) in enumerate(refs))
            return {
                "mode": "vision_fallback",
                "matches": [],
                "candidates": [{"name": nm, "score": None} for nm, _ in refs],
                "ref_images": refs,
                "prompt_note": (
                    f"[KNOWN FACE COMPARISON (Option 1 Fallback)]: Image 1 is the photo to identify. "
                    f"Reference thumbnails attached: {ref_desc}. "
                    "Compare carefully — ONLY name someone if it clearly looks like the same person; otherwise say you don't recognize them."
                ),
                "model_status": _MODEL_STATUS,
            }

    return empty


def is_identity_question(message: str, decide_choice_fn: Optional[Callable] = None) -> bool:
    clean = re.sub(r"\[[^\]]*\]", " ", str(message or "")).strip()
    low = clean.lower()
    if not low:
        return False
    if re.search(
        r"\b(?:who(?:'?s|\s+is|\s+be|\s+was)?\s+(?:this|that|he|she|the\s+guy|the\s+girl|this\s+person|that\s+person)|"
        r"do\s+you\s+(?:know|recogni[sz]e)\s+(?:him|her|this|that|them|who)|"
        r"can\s+you\s+(?:recogni[sz]e|id|identify)|name\s+this\s+person)\b",
        low,
    ):
        return True
    if decide_choice_fn and len(clean.split()) <= 12 and ("?" in clean or any(w in low for w in ("who", "know", "recognize", "recognise", "face", "person", "guy", "girl"))):
        try:
            res = decide_choice_fn(
                text_input=f"Message accompanying a photo: {clean[:200]}",
                instructions="Is the sender asking to identify who a person in the photo is (IDENTITY_Q) or something else (OTHER)?",
                criteria={
                    "IDENTITY_Q": "Asking who the person in the photo is, whether you recognize them, or naming/identifying them.",
                    "OTHER": "Everything else (screenshots, objects, banter, memes, coding, questions unrelated to recognizing a person's face).",
                },
                task_label="Face Identity Q Triage",
            )
            if res and str(res.get("choice") or "").upper() == "IDENTITY_Q" and float(res.get("confidence") or 0.0) >= 0.70:
                return True
        except Exception:
            pass
    return False


def classify_admin_face_command(
    message: str,
    has_fresh_image: bool = False,
    has_quoted_or_recent_image: bool = False,
    decide_choice_fn: Optional[Callable] = None,
) -> Tuple[str, str]:
    """
    Admin-only (Nexus-prime DM) face memory command parser.
    Returns (action, name_arg) where action in {'enroll', 'list', 'delete', 'none'}.
    Never treats 'who is this?' or screenshot/bug captions as enrollments.
    """
    raw = re.sub(r"\[(?:Image|Photo|Forwarded|Media)[^\]]*\]", " ", str(message or ""), flags=re.IGNORECASE).strip()
    low = raw.lower().strip(" .,!?")
    if not low:
        return "none", ""

    if low in ("list faces", "saved faces", "known faces", "udo faces", "show faces", "who do you know"):
        return "list", ""

    m_del = re.match(r"^(?:forget|delete|remove)\s+(?:face|photo)\s+(?:of\s+)?(.+)$", low)
    if m_del:
        return "delete", m_del.group(1).strip()

    # Never enroll on identity questions
    if "?" in raw or is_identity_question(raw):
        return "none", ""

    # Explicit phrasing works on BOTH fresh photos and quoted/recent photos (e.g. "This is Udo")
    if has_fresh_image or has_quoted_or_recent_image:
        m_exp = re.match(
            r"^(?:this\s+(?:is|one\s+is)|that\s*(?:is|'s)|thats|he\s+is|she\s+is|"
            r"save\s+(?:this\s+)?(?:face|photo|person)\s+(?:as|for)|"
            r"remember\s+(?:this\s+)?(?:face|person|him|her)\s+as|"
            r"learn\s+(?:face\s+)?(?:as\s+)?|label\s+(?:as\s+)?)\s+(.+)$",
            raw.strip(" .!"),
            flags=re.IGNORECASE,
        )
        if m_exp:
            cand = m_exp.group(1).strip(" .,!?;:\"'")
            # Ignore generic non-name phrases like "this is wild", "this is crazy", "this is a screenshot"
            bad_vals = {
                "wild", "crazy", "mad", "funny", "it", "nice", "good", "bad", "true", "cap",
                "fake", "real", "a test", "testing", "fine", "cool", "hard", "sad", "fire",
                "a screenshot", "screenshot", "the bug", "the error", "a meme", "meme",
                "what i meant", "my phone", "my laptop", "mine",
            }
            if cand and cand.lower() not in bad_vals and len(cand.split()) <= 4 and not any(c.isdigit() for c in cand):
                # For 1-2 word explicit "this is X", confirm with Decision 2 only if it looks ambiguous; allow clean names immediately
                if decide_choice_fn and len(cand.split()) >= 2 and cand.lower() not in ("young dave", "daniel eze", "dani yung", "eze udochukwu"):
                    try:
                        res = decide_choice_fn(
                            text_input=f"Admin caption on a photo: {raw[:160]}",
                            instructions="Is the admin naming a specific person/contact to save their face (PERSON_NAME) or making a comment/joke/description (COMMENT)?",
                            criteria={
                                "PERSON_NAME": "Literally stating a person's real name, nickname, or family role (e.g. 'This is Udo', 'This is Young Dave', 'This is Mum', 'This is my brother').",
                                "COMMENT": "A joke, reaction, compliment, description, or non-person label (e.g. 'this is so funny', 'this is pure madness', 'this is my setup').",
                            },
                            task_label="Face Enroll Triage",
                        )
                        if res and str(res.get("choice") or "").upper() != "PERSON_NAME":
                            return "none", ""
                    except Exception:
                        pass
                return "enroll", cand

    # Bare short caption on a FRESH photo (e.g. sending Young Dave's pic with caption "youngdave")
    if has_fresh_image:
        words = raw.split()
        stop_verbs = {
            "check", "fix", "read", "see", "look", "analyze", "analyse", "describe", "transcribe",
            "solve", "explain", "send", "tell", "reply", "what", "who", "why", "where", "how",
            "when", "make", "write", "build", "create", "delete", "remove", "stop", "start",
            "test", "ok", "okay", "yes", "no", "lol", "wild", "crazy", "nice", "cool", "fire",
            "this", "that", "here", "help", "bug", "error", "code", "pdf", "receipt", "screenshot",
            "status", "nko", "abeg", "omo", "sha", "bro",
        }
        if 1 <= len(words) <= 3 and not any(w.lower().strip(".,!?") in stop_verbs for w in words):
            if not re.search(r"[/\\:@#]|https?://|\d", raw) and len(raw) <= 32:
                # Use Decision 2 when available so random captions like "new haircut" don't save as people
                if decide_choice_fn is not None:
                    try:
                        res = decide_choice_fn(
                            text_input=f"Admin sent a photo with short caption: \"{raw}\"",
                            instructions=(
                                "Is this short caption strictly a person's name/nickname/family label to enroll their face "
                                "(PERSON_NAME, e.g. 'youngdave', 'Young Dave', 'Udo', 'Mum', 'Chidi') or something else (OTHER, e.g. 'nice vibe', 'new drip', 'good morning')?"
                            ),
                            criteria={
                                "PERSON_NAME": "A person's name, handle, nickname, or family label meant to label who is in the photo.",
                                "OTHER": "A greeting, compliment, caption about an object/place/event, reaction, or question.",
                            },
                            task_label="Face Caption Triage",
                        )
                        if res and str(res.get("choice") or "").upper() == "PERSON_NAME" and float(res.get("confidence") or 0.0) >= 0.70:
                            return "enroll", raw.strip(" .,!?;:\"'")
                        return "none", ""
                    except Exception:
                        pass
                # Without Decision 2, only allow single-token alpha names if no spaces/noise
                if len(words) == 1 and re.fullmatch(r"[A-Za-z][A-Za-z_-]{1,20}", raw):
                    return "enroll", raw

    return "none", ""
