/**
 * udo_worker.mjs
 * Production-hardened Baileys WhatsApp WebSocket worker for Project Bailey (autobot-bailey).
 *
 * Capabilities:
 * - Single-instance lockfile (baileys_auth/.worker.lock) prevents Signal key / Bad MAC corruption
 * - Automatic creds.json backup (baileys_auth_backup/) on every clean ONLINE boot
 * - Persistent JID/Contact/Group directory (jid_directory.json) across restarts
 * - Filtered 48-hour silent history backfill (messaging-history.set -> Python /history-sync)
 * - Auto-invalidates WA version cache on 405 / handshake failures + jittered reconnect backoff
 * - Exit code 42 on fatal logout / unrecoverable protocol failure so run_udo.py can auto-failover
 * - Multi-segment human typing cadence (composing -> thinking pause -> composing -> send)
 * - Privacy-safe View Once detection (emits "[View Once Detected]" without extracting media)
 */

import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import baileysPkg, * as baileysNs from "@whiskeysockets/baileys";
const {
  Browsers,
  DisconnectReason,
  areJidsSameUser,
  downloadMediaMessage,
  extractMessageContent,
  fetchLatestBaileysVersion,
  fetchLatestWaWebVersion,
  getStatusMention,
  hasGroupStatusWrapper,
  isGroupStatusMessage,
  jidNormalizedUser,
  makeCacheableSignalKeyStore,
  normalizeMessageContent,
  useMultiFileAuthState,
} = baileysNs;
import pino from "pino";
import QRCode from "qrcode";

const makeWASocket =
  typeof baileysPkg === "function" ? baileysPkg : (baileysPkg?.default || baileysNs?.makeWASocket || baileysNs?.default);

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg.startsWith("--") && i + 1 < argv.length && !argv[i + 1].startsWith("--")) {
      out[arg.slice(2)] = argv[i + 1];
      i++;
    }
  }
  return out;
}

const args = parseArgs(process.argv.slice(2));
const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const PROJECT_DIR = path.resolve(args["project-dir"] || path.resolve(SCRIPT_DIR, ".."));
const DATA_DIR = process.env.UDO_DATA_DIR ? path.resolve(process.env.UDO_DATA_DIR) : PROJECT_DIR;
try { fs.mkdirSync(DATA_DIR, { recursive: true }); } catch {}
const AUTH_DIR = path.resolve(args["auth-dir"] || process.env.BAILEYS_AUTH_DIR || path.join(DATA_DIR, "baileys_auth"));
const AUTH_BACKUP_DIR = path.join(DATA_DIR, "baileys_auth_backup");
const LOCK_FILE = path.join(AUTH_DIR, ".worker.lock");
const DIR_FILE = path.join(DATA_DIR, "jid_directory.json");
const QUOTE_STORE_FILE = path.join(DATA_DIR, "quote_store.json");
const VERSION_CACHE_FILE = path.join(PROJECT_DIR, "baileys_worker", "_baileys_version_cache.json");
const QR_FILE = path.resolve(args["qr-file"] || process.env.WHATSAPP_QR_FILE || path.join(PROJECT_DIR, "whatsapp_qr.png"));
const DOWNLOADS_DIR = path.resolve(args["downloads-dir"] || path.join(PROJECT_DIR, "downloads"));
const IMAGES_DIR = path.join(DOWNLOADS_DIR, "images");
const AUDIO_DIR = path.join(DOWNLOADS_DIR, "audio");
const VIDEOS_DIR = path.join(DOWNLOADS_DIR, "videos");
const VIEWONCE_DIR = path.join(DOWNLOADS_DIR, "viewonce");
const RECOVERED_DIR = path.join(DOWNLOADS_DIR, "recovered");
const DOCS_DIR = path.join(DOWNLOADS_DIR, "documents");
const STATUS_DIR = path.join(DATA_DIR, "statuses");

const WORKER_PORT = Number(args["worker-port"] || process.env.BAILEYS_WORKER_PORT || "8765");
const PYTHON_CALLBACK_URL = String(
  args["callback-url"] || process.env.UDO_CALLBACK_URL || "http://127.0.0.1:8766"
).replace(/\/+$/, "");
const BRIDGE_SECRET = String(args["secret"] || process.env.UDO_BRIDGE_SECRET || "").trim();
function normalizeWaPairPhone(rawPhone) {
  let digits = String(rawPhone || "").replace(/\D/g, "");
  if (!digits) return "";
  if (digits.startsWith("00") && digits.length > 4) {
    digits = digits.slice(2);
  }
  if (digits.length === 11 && digits.startsWith("0") && "789".includes(digits[1])) {
    digits = "234" + digits.slice(1);
  } else if (digits.length === 10 && "789".includes(digits[0])) {
    digits = "234" + digits;
  } else if (digits.length === 14 && digits.startsWith("2340")) {
    digits = "234" + digits.slice(4);
  }
  if (digits.startsWith("0") || digits.length < 10 || digits.length > 15) {
    return "";
  }
  return digits;
}

const RAW_PAIR_PHONE = String(args["pair-phone"] || process.env.BAILEYS_PAIR_PHONE || "").trim();
let activePairPhone = normalizeWaPairPhone(RAW_PAIR_PHONE);
const HISTORY_HOURS = Math.max(1, Number(args["history-hours"] || process.env.BAILEYS_HISTORY_HOURS || "48"));
const MAX_RECONNECTS = Math.max(3, Number(args["max-reconnects"] || process.env.BAILEYS_MAX_RECONNECTS || "6"));
const IS_CLOUD_ENV = Boolean(process.env.RAILWAY_ENVIRONMENT || process.env.RAILWAY_PROJECT_ID || process.env.PORT);

for (const dir of [AUTH_DIR, AUTH_BACKUP_DIR, DOWNLOADS_DIR, IMAGES_DIR, AUDIO_DIR, VIDEOS_DIR, VIEWONCE_DIR, RECOVERED_DIR, DOCS_DIR, STATUS_DIR]) {
  fs.mkdirSync(dir, { recursive: true });
}

const logger = pino({ level: process.env.BAILEYS_LOG_LEVEL || "silent" });

function log(msg, ...rest) {
  const ts = new Date().toTimeString().slice(0, 8);
  console.log(`${ts} [Baileys] ${msg}`, ...rest);
}

function logWarn(msg, ...rest) {
  const ts = new Date().toTimeString().slice(0, 8);
  console.warn(`${ts} [Baileys WARN] ${msg}`, ...rest);
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function unlinkSafe(filePath) {
  try {
    if (filePath && fs.existsSync(filePath)) fs.unlinkSync(filePath);
  } catch {}
}

function wipeDirContents(dirPath) {
  try {
    fs.rmSync(dirPath, { recursive: true, force: true });
  } catch {}
  try {
    fs.mkdirSync(dirPath, { recursive: true });
  } catch {}
}

// --- SINGLE-INSTANCE LOCKFILE (PREVENTS SIGNAL KEY / BAD MAC CORRUPTION) ---
function isPidAlive(pid) {
  if (!pid || pid <= 0 || pid === process.pid) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch {
    return false;
  }
}

function acquireAuthLock() {
  try {
    if (fs.existsSync(LOCK_FILE)) {
      const prev = JSON.parse(fs.readFileSync(LOCK_FILE, "utf8"));
      if (prev?.pid && isPidAlive(Number(prev.pid))) {
        logWarn(
          "Another Baileys worker (PID %d) is already using %s. Exiting to prevent Signal key corruption!",
          prev.pid,
          AUTH_DIR
        );
        process.exit(43);
      }
    }
  } catch {}
  try {
    fs.writeFileSync(
      LOCK_FILE,
      JSON.stringify({ pid: process.pid, started_at: new Date().toISOString(), port: WORKER_PORT }),
      "utf8"
    );
  } catch {}
}

function releaseAuthLock() {
  try {
    if (fs.existsSync(LOCK_FILE)) {
      const cur = JSON.parse(fs.readFileSync(LOCK_FILE, "utf8"));
      if (Number(cur?.pid) === process.pid) {
        fs.unlinkSync(LOCK_FILE);
      }
    }
  } catch {}
}

function backupAuthCreds() {
  try {
    const credsSrc = path.join(AUTH_DIR, "creds.json");
    if (!fs.existsSync(credsSrc)) return;
    fs.mkdirSync(AUTH_BACKUP_DIR, { recursive: true });
    const tmp = path.join(AUTH_BACKUP_DIR, `creds.json.tmp.${process.pid}`);
    const dst = path.join(AUTH_BACKUP_DIR, "creds.json");
    fs.copyFileSync(credsSrc, tmp);
    fs.renameSync(tmp, dst);
  } catch (err) {
    logWarn("Auth backup skipped: %s", err?.message || err);
  }
}

function isLidJid(jid) {
  return String(jid || "").trim().toLowerCase().endsWith("@lid");
}

function jidToPhone(jid) {
  if (!jid || isLidJid(jid)) return "";
  const bare = String(jid).split("@")[0].split(":")[0].replace(/\D/g, "");
  return bare ? `+${bare}` : "";
}

function cleanAlnum(str) {
  return String(str || "").toLowerCase().replace(/[^a-z0-9]/g, "");
}

function sanitizeFilename(name, fallback = "file") {
  const cleaned = String(name || fallback).replace(/[\\/:*?"<>|]+/g, "_").trim();
  return (cleaned || fallback).slice(0, 120);
}

// --- BOUNDED CACHES + PERSISTENT JID DIRECTORY & QUOTE STORE ---
const MAX_RAW_MSGS = 8000;
const MAX_PERSISTED_QUOTES = 15000;
const MAX_DOWNLOADED_MEDIA = 500;
const MAX_AUDIO_SECONDS = Math.max(1, Number(process.env.MAX_VOICE_NOTE_SECONDS || "180"));
const MAX_VIDEO_SECONDS = Math.max(1, Number(process.env.MAX_VIDEO_SECONDS || "60"));
const MAX_VIDEO_BYTES = Math.max(1024 * 1024, Number(process.env.MAX_VIDEO_BYTES || String(16 * 1024 * 1024)));
const rawMessageById = new Map();       // msgId -> full WAMessage (RAM)
const quoteStubById = new Map();        // msgId -> lightweight Baileys WAMessage stub (persisted on /data)
const downloadedMediaById = new Map();  // msgId -> { file_path, media_type, bytes, mime }
const lastMessageByChat = new Map();    // chatJid -> latest incoming WAMessage
const sentMessageIds = new Set();       // our own outgoing IDs
const recentBotSends = [];              // { keys: Set<string>, text: string, ts: number }
const lastManualOwnerReplyByChat = new Map(); // normalized key -> epoch ms
const contactNameByJid = new Map();     // normalized jid -> best known display name
const lidToPhoneMap = new Map();        // lid jid or lid digits -> normalized phone jid
const groupMetaCache = new Map();       // groupJid -> { subject, announce, archived, fetchedAt }
const archivedChatJids = new Set();     // normalized chat/group JIDs currently archived on WhatsApp
let archiveSnapshotSynced = false;      // one-time full regular_low snapshot replay to backfill pre-existing archives
let archivedSyncInFlight = false;
const typingStateByChat = new Map();    // chatJid -> { typing: bool, updatedAt: ms, participant: string }
let socketOnlineSinceMs = 0;

function extractArchivedFlag(chatObj) {
  if (!chatObj || typeof chatObj !== "object") return null;
  if (typeof chatObj.archived === "boolean") return chatObj.archived;
  if (typeof chatObj.archive === "boolean") return chatObj.archive;
  return null;
}

function isChatArchived(rawJid) {
  if (!rawJid) return false;
  const s = String(rawJid).trim();
  const norm = jidNormalizedUser(s) || s;
  if (archivedChatJids.has(norm) || archivedChatJids.has(s)) return true;
  const gMeta = groupMetaCache.get(norm) || groupMetaCache.get(s);
  return Boolean(gMeta && gMeta.archived === true);
}

function setChatArchived(rawJid, archivedVal) {
  if (!rawJid || typeof archivedVal !== "boolean") return false;
  const s = String(rawJid).trim();
  const norm = jidNormalizedUser(s) || s;
  const prev = archivedChatJids.has(norm);
  if (archivedVal) archivedChatJids.add(norm);
  else archivedChatJids.delete(norm);
  const gMeta = groupMetaCache.get(norm);
  if (gMeta) {
    groupMetaCache.set(norm, { ...gMeta, archived: archivedVal });
  }
  if (prev !== archivedVal) {
    if (norm.endsWith("@g.us")) {
      const lbl = gMeta?.subject || norm;
      log("%s group detected: %s", archivedVal ? "🗄️ Archived" : "📤 Unarchived", lbl);
    }
    scheduleSaveDirectory();
    return true;
  }
  return false;
}

function pruneOldVideos(maxKeep = 25) {
  try {
    const files = fs.readdirSync(VIDEOS_DIR)
      .map((f) => {
        const full = path.join(VIDEOS_DIR, f);
        try {
          const st = fs.statSync(full);
          return st.isFile() ? { full, mtime: st.mtimeMs } : null;
        } catch {
          return null;
        }
      })
      .filter(Boolean)
      .sort((a, b) => b.mtime - a.mtime);
    for (let i = maxKeep; i < files.length; i++) {
      try { fs.unlinkSync(files[i].full); } catch {}
    }
  } catch {}
}

function rememberDownloadedMedia(msgId, info) {
  if (!msgId || !info?.file_path) return;
  downloadedMediaById.set(msgId, info);
  if (downloadedMediaById.size > MAX_DOWNLOADED_MEDIA) {
    const oldestKey = downloadedMediaById.keys().next().value;
    if (oldestKey) downloadedMediaById.delete(oldestKey);
  }
}

async function downloadMessageMediaToDisk(sock, msg, expectedType = "") {
  if (!sock || !msg?.message) {
    return { ok: false, error: "missing_message" };
  }
  if (isViewOnceWrapper(msg.message)) {
    return { ok: false, error: "view_once_blocked" };
  }
  const msgId = String(msg?.key?.id || "").trim();
  if (msgId && downloadedMediaById.has(msgId)) {
    const cached = downloadedMediaById.get(msgId);
    if (cached?.file_path && fs.existsSync(cached.file_path)) {
      const typeOk =
        !expectedType ||
        cached.media_type === expectedType ||
        (expectedType === "image" && cached.media_type === "sticker");
      if (typeOk) {
        return { ok: true, ...cached, cached: true };
      }
    } else {
      downloadedMediaById.delete(msgId);
    }
  }

  const content = unwrapNormalMessage(msg.message);
  let detectedType = "";
  let mime = "";
  let maxBytes = 0;
  let targetDir = DOWNLOADS_DIR;
  let filePrefix = "file";
  let fallbackExt = ".bin";
  let explicitName = "";
  let isAnimated = false;
  let mediaSeconds = 0;

  if (content.audioMessage) {
    const audioSecs = Number(content.audioMessage.seconds || 0);
    if (audioSecs > MAX_AUDIO_SECONDS) {
      return {
        ok: false,
        error: "audio_too_long",
        seconds: audioSecs,
        max_seconds: MAX_AUDIO_SECONDS,
      };
    }
    detectedType = "audio";
    mime = String(content.audioMessage.mimetype || "audio/ogg");
    maxBytes = 15 * 1024 * 1024;
    targetDir = AUDIO_DIR;
    filePrefix = "vn";
    fallbackExt = ".ogg";
    mediaSeconds = audioSecs;
  } else if (content.videoMessage) {
    const videoSecs = Number(content.videoMessage.seconds || 0);
    const declaredBytes = Number(content.videoMessage.fileLength?.low ?? content.videoMessage.fileLength ?? 0);
    if (videoSecs > MAX_VIDEO_SECONDS) {
      return {
        ok: false,
        error: "video_too_long",
        seconds: videoSecs,
        max_seconds: MAX_VIDEO_SECONDS,
      };
    }
    if (declaredBytes > MAX_VIDEO_BYTES) {
      return {
        ok: false,
        error: "video_too_large",
        bytes: declaredBytes,
        max_bytes: MAX_VIDEO_BYTES,
      };
    }
    detectedType = "video";
    mime = String(content.videoMessage.mimetype || "video/mp4");
    maxBytes = MAX_VIDEO_BYTES;
    targetDir = VIDEOS_DIR;
    filePrefix = "vid";
    fallbackExt = ".mp4";
    isAnimated = Boolean(content.videoMessage.gifPlayback);
    mediaSeconds = videoSecs;
  } else if (content.imageMessage) {
    detectedType = "image";
    mime = String(content.imageMessage.mimetype || "image/jpeg");
    maxBytes = 12 * 1024 * 1024;
    targetDir = IMAGES_DIR;
    filePrefix = "img";
    fallbackExt = ".jpg";
  } else if (content.stickerMessage) {
    detectedType = "sticker";
    mime = String(content.stickerMessage.mimetype || "image/webp");
    maxBytes = 5 * 1024 * 1024;
    targetDir = IMAGES_DIR;
    filePrefix = "stk";
    fallbackExt = ".webp";
    isAnimated = Boolean(content.stickerMessage.isAnimated);
  } else if (content.documentMessage) {
    detectedType = "document";
    mime = String(content.documentMessage.mimetype || "application/octet-stream");
    maxBytes = 20 * 1024 * 1024;
    targetDir = DOCS_DIR;
    filePrefix = "doc";
    fallbackExt = ".pdf";
    explicitName = String(content.documentMessage.fileName || "").trim();
  } else {
    return { ok: false, error: "no_downloadable_media" };
  }

  if (
    expectedType &&
    expectedType !== detectedType &&
    !(expectedType === "image" && detectedType === "sticker")
  ) {
    return { ok: false, error: `media_type_mismatch:${detectedType}` };
  }

  const buf = await downloadMediaMessage(
    msg,
    "buffer",
    {},
    { logger, reuploadRequest: sock.updateMediaMessage }
  );
  if (!Buffer.isBuffer(buf) || buf.length === 0) {
    return { ok: false, error: "empty_media_buffer" };
  }
  if (buf.length > maxBytes) {
    return { ok: false, error: "media_too_large", bytes: buf.length };
  }

  const tsTag = new Date().toISOString().replace(/[-:T.Z]/g, "").slice(0, 14);
  const idTag = sanitizeFilename(msgId || String(Date.now()), "msg").slice(-10);
  const ext = guessExtFromMime(mime, fallbackExt);
  const filename = explicitName
    ? sanitizeFilename(explicitName, `${filePrefix}_${tsTag}_${idTag}${ext}`)
    : `${filePrefix}_${tsTag}_${idTag}${ext}`;
  const outPath = path.join(targetDir, filename);
  fs.writeFileSync(outPath, buf);
  if (detectedType === "video") {
    pruneOldVideos(25);
  }

  const info = {
    file_path: outPath,
    media_type: detectedType,
    bytes: buf.length,
    mime,
    is_animated: isAnimated,
    seconds: mediaSeconds,
  };
  if (msgId) rememberDownloadedMedia(msgId, info);
  return { ok: true, ...info, cached: false };
}

function chatLookupKeys(jids) {
  const keys = new Set();
  const list = Array.isArray(jids) ? jids : [jids];
  for (const raw of list) {
    if (!raw) continue;
    const s = String(raw).trim();
    if (!s) continue;
    keys.add(s);
    const norm = jidNormalizedUser(s) || s;
    keys.add(norm);
    if (!norm.endsWith("@g.us") && !isLidJid(norm)) {
      const digits = norm.split("@")[0].split(":")[0].replace(/\D/g, "");
      if (digits.length >= 10) keys.add(`phone:${digits.slice(-10)}`);
    }
  }
  return keys;
}

function trackPendingBotSend(jids, text = "") {
  const now = Date.now();
  while (recentBotSends.length > 0 && now - recentBotSends[0].ts > 15000) {
    recentBotSends.shift();
  }
  recentBotSends.push({
    keys: chatLookupKeys(jids),
    text: String(text || "").trim(),
    ts: now,
  });
  if (recentBotSends.length > 80) recentBotSends.shift();
}

function isMatchingRecentBotSend(jids, text = "") {
  const now = Date.now();
  while (recentBotSends.length > 0 && now - recentBotSends[0].ts > 15000) {
    recentBotSends.shift();
  }
  const needleKeys = chatLookupKeys(jids);
  const cleanText = String(text || "").trim();
  for (let i = recentBotSends.length - 1; i >= 0; i--) {
    const entry = recentBotSends[i];
    let keyOverlap = false;
    for (const k of needleKeys) {
      if (entry.keys.has(k)) {
        keyOverlap = true;
        break;
      }
    }
    if (!keyOverlap) continue;
    if (!entry.text || !cleanText || entry.text === cleanText) {
      recentBotSends.splice(i, 1);
      return true;
    }
  }
  return false;
}

function recordManualOwnerReply(jids, tsMs = Date.now()) {
  for (const k of chatLookupKeys(jids)) {
    const prev = lastManualOwnerReplyByChat.get(k) || 0;
    if (tsMs > prev) lastManualOwnerReplyByChat.set(k, tsMs);
  }
}

function hasManualOwnerReplySince(jid, sinceMs, extraJids = []) {
  const cutoff = Number(sinceMs || 0);
  if (cutoff <= 0) return false;
  for (const k of chatLookupKeys([jid, ...(Array.isArray(extraJids) ? extraJids : [])])) {
    const ts = lastManualOwnerReplyByChat.get(k) || 0;
    if (ts >= cutoff) return true;
  }
  return false;
}

let dirSaveTimer = null;
function loadPersistentDirectory() {
  try {
    if (!fs.existsSync(DIR_FILE)) return;
    const data = JSON.parse(fs.readFileSync(DIR_FILE, "utf8"));
    archiveSnapshotSynced = Boolean(data?.archive_snapshot_synced_v1);
    for (const [jid, name] of Object.entries(data?.contacts || {})) {
      if (jid && name) contactNameByJid.set(jid, String(name));
    }
    for (const rawArchived of data?.archived_chats || []) {
      if (rawArchived) archivedChatJids.add(String(rawArchived));
    }
    for (const [jid, meta] of Object.entries(data?.groups || {})) {
      if (jid && meta?.subject) {
        const isArch = Boolean(meta.archived || archivedChatJids.has(jid));
        if (isArch) archivedChatJids.add(jid);
        groupMetaCache.set(jid, {
          subject: String(meta.subject),
          announce: Boolean(meta.announce),
          archived: isArch,
          fetchedAt: Number(meta.fetchedAt || 0),
        });
      }
    }
    log(
      "Loaded persistent directory (%d contacts, %d groups, %d archived).",
      contactNameByJid.size,
      groupMetaCache.size,
      archivedChatJids.size
    );
  } catch {}
}

function scheduleSaveDirectory() {
  if (dirSaveTimer) return;
  dirSaveTimer = setTimeout(() => {
    dirSaveTimer = null;
    try {
      const payload = {
        updated_at: new Date().toISOString(),
        archive_snapshot_synced_v1: archiveSnapshotSynced,
        contacts: Object.fromEntries(contactNameByJid.entries()),
        groups: Object.fromEntries(groupMetaCache.entries()),
        archived_chats: Array.from(archivedChatJids.values()),
      };
      const tmp = `${DIR_FILE}.tmp.${process.pid}`;
      fs.writeFileSync(tmp, JSON.stringify(payload, null, 2), "utf8");
      fs.renameSync(tmp, DIR_FILE);
    } catch {}
  }, 1500);
}

let quoteSaveTimer = null;
let quoteStoreDirty = false;

function buildLightQuoteStub(msg) {
  try {
    const k = msg?.key;
    if (!k?.id || !k?.remoteJid || !msg?.message) return null;
    const key = {
      remoteJid: String(k.remoteJid),
      id: String(k.id),
      fromMe: Boolean(k.fromMe),
    };
    if (k.participant) key.participant = String(k.participant);
    if (k.participantAlt) key.participantAlt = String(k.participantAlt);
    if (k.remoteJidAlt) key.remoteJidAlt = String(k.remoteJidAlt);

    const isVo = isViewOnceWrapper(msg.message);
    const content = unwrapNormalMessage(msg.message);
    if (!content || typeof content !== "object") return null;

    const pickMentions = (carrier) => {
      const m = carrier?.contextInfo?.mentionedJid;
      return Array.isArray(m) && m.length > 0 ? { contextInfo: { mentionedJid: m.slice(0, 25).map(String) } } : {};
    };

    let lightMsg = null;
    if (typeof content.conversation === "string") {
      lightMsg = { conversation: content.conversation.slice(0, 1000) };
    } else if (content.extendedTextMessage) {
      lightMsg = {
        extendedTextMessage: {
          text: String(content.extendedTextMessage.text || "").slice(0, 1000),
          ...pickMentions(content.extendedTextMessage),
        },
      };
    } else if (content.imageMessage) {
      lightMsg = {
        imageMessage: {
          mimetype: String(content.imageMessage.mimetype || "image/jpeg"),
          ...(content.imageMessage.caption ? { caption: String(content.imageMessage.caption).slice(0, 600) } : {}),
          ...pickMentions(content.imageMessage),
        },
      };
    } else if (content.videoMessage) {
      lightMsg = {
        videoMessage: {
          mimetype: String(content.videoMessage.mimetype || "video/mp4"),
          seconds: Number(content.videoMessage.seconds || 0),
          ...(content.videoMessage.caption ? { caption: String(content.videoMessage.caption).slice(0, 600) } : {}),
          ...pickMentions(content.videoMessage),
        },
      };
    } else if (content.audioMessage) {
      lightMsg = {
        audioMessage: {
          mimetype: String(content.audioMessage.mimetype || "audio/ogg; codecs=opus"),
          seconds: Number(content.audioMessage.seconds || 0),
          ptt: Boolean(content.audioMessage.ptt),
        },
      };
    } else if (content.stickerMessage) {
      lightMsg = {
        stickerMessage: {
          mimetype: String(content.stickerMessage.mimetype || "image/webp"),
          isAnimated: Boolean(content.stickerMessage.isAnimated),
        },
      };
    } else if (content.documentMessage) {
      lightMsg = {
        documentMessage: {
          mimetype: String(content.documentMessage.mimetype || "application/octet-stream"),
          fileName: String(content.documentMessage.fileName || "document").slice(0, 180),
          ...(content.documentMessage.caption ? { caption: String(content.documentMessage.caption).slice(0, 500) } : {}),
        },
      };
    } else if (content.locationMessage || content.liveLocationMessage) {
      const loc = content.locationMessage || content.liveLocationMessage;
      lightMsg = {
        locationMessage: {
          degreesLatitude: Number(loc.degreesLatitude || 0),
          degreesLongitude: Number(loc.degreesLongitude || 0),
          ...(loc.name ? { name: String(loc.name).slice(0, 120) } : {}),
          ...(loc.address ? { address: String(loc.address).slice(0, 200) } : {}),
        },
      };
    } else if (content.buttonsResponseMessage?.selectedDisplayText) {
      lightMsg = {
        buttonsResponseMessage: {
          selectedDisplayText: String(content.buttonsResponseMessage.selectedDisplayText).slice(0, 300),
        },
      };
    } else if (content.listResponseMessage?.title) {
      lightMsg = {
        listResponseMessage: {
          title: String(content.listResponseMessage.title).slice(0, 300),
        },
      };
    } else {
      const txt = extractTextFromContent(content);
      if (txt) {
        lightMsg = { conversation: txt.slice(0, 1000) };
      } else {
        return null;
      }
    }

    if (isVo) {
      lightMsg = { viewOnceMessageV2: { message: lightMsg } };
    }

    const tsNum = Number(msg.messageTimestamp?.low ?? msg.messageTimestamp ?? 0) || Math.floor(Date.now() / 1000);
    return {
      key,
      message: lightMsg,
      messageTimestamp: tsNum,
      ...(msg.pushName ? { pushName: String(msg.pushName).slice(0, 80) } : {}),
    };
  } catch {
    return null;
  }
}

function loadPersistentQuoteStore() {
  try {
    if (!fs.existsSync(QUOTE_STORE_FILE)) return;
    const data = JSON.parse(fs.readFileSync(QUOTE_STORE_FILE, "utf8"));
    const items = Array.isArray(data?.items) ? data.items : [];
    for (const stub of items) {
      const sid = stub?.key?.id;
      if (sid && stub?.key?.remoteJid && stub?.message) {
        quoteStubById.set(String(sid), stub);
      }
    }
    while (quoteStubById.size > MAX_PERSISTED_QUOTES) {
      const oldestKey = quoteStubById.keys().next().value;
      if (!oldestKey) break;
      quoteStubById.delete(oldestKey);
    }
    log("Loaded persistent quote store (%d message stubs).", quoteStubById.size);
  } catch (err) {
    logWarn("Persistent quote store load skipped: %s", err?.message || err);
  }
}

function flushPersistentQuoteStore() {
  if (quoteSaveTimer) {
    clearTimeout(quoteSaveTimer);
    quoteSaveTimer = null;
  }
  if (!quoteStoreDirty) return;
  quoteStoreDirty = false;
  try {
    const payload = {
      updated_at: new Date().toISOString(),
      count: quoteStubById.size,
      items: Array.from(quoteStubById.values()),
    };
    const tmp = `${QUOTE_STORE_FILE}.tmp.${process.pid}`;
    fs.writeFileSync(tmp, JSON.stringify(payload), "utf8");
    fs.renameSync(tmp, QUOTE_STORE_FILE);
  } catch (err) {
    logWarn("Persistent quote store write failed: %s", err?.message || err);
  }
}

function scheduleSaveQuoteStore() {
  quoteStoreDirty = true;
  if (quoteSaveTimer) return;
  quoteSaveTimer = setTimeout(() => {
    quoteSaveTimer = null;
    flushPersistentQuoteStore();
  }, 2500);
}

const COMPANION_MODE_FILE = path.join(DATA_DIR, "companion_mode.json");
let activeBrowserLabel = "web";
const handledViewOnceIds = new Set();
const extractedViewOnceIds = new Set();
const viewOnceWireHints = new Map();
const viewOnceFallbackTimers = new Map();

// --- ANTI-DELETE, ANTI-EDIT & CALL GUARD CACHES ---
const recentInboundCache = new Map(); // msgId -> { id, chatJid, resolvedChatJid, contactName, senderName, isGroup, isRestrictedGroup, text, mediaType, filePath, mediaMime, mediaPtt, ts }
const MAX_RECENT_INBOUND = 1500;
const handledRevokeIds = new Set();
const handledEditKeys = new Set();
const callStates = new Map(); // callId -> { from, chatId, isVideo, isGroup, answered, reported, offerAt }

// --- WHATSAPP STATUS SAVER & STEALTH VIEWER ---
const STATUS_CONFIG_FILE = path.join(DATA_DIR, "status_config.json");
const seenStatusIds = new Set();
const statusRemoteJidById = new Map(); // msgId -> remoteJid ("status@broadcast" or "...@g.us")
let lastStatusPruneMs = 0;

function toSafeNumeric(val) {
  if (val === undefined || val === null) return 0;
  if (typeof val === "number") return Number.isFinite(val) ? val : 0;
  if (typeof val === "bigint") return Number(val);
  if (typeof val === "object") {
    if (typeof val.toNumber === "function") {
      const n = val.toNumber();
      return Number.isFinite(n) ? n : 0;
    }
    if (typeof val.low === "number") {
      const low = val.low >>> 0;
      const high = typeof val.high === "number" ? val.high : 0;
      return high ? high * 4294967296 + low : low;
    }
  }
  const n = Number(val);
  return Number.isFinite(n) ? n : 0;
}

function trackStatusRemoteJid(msgId, remoteJid) {
  if (!msgId || !remoteJid) return;
  if (statusRemoteJidById.has(msgId)) statusRemoteJidById.delete(msgId);
  statusRemoteJidById.set(msgId, remoteJid);
  while (statusRemoteJidById.size > 800) {
    const oldest = statusRemoteJidById.keys().next().value;
    if (!oldest) break;
    statusRemoteJidById.delete(oldest);
  }
}

function unwrapStatusMessage(msgObj) {
  if (!msgObj || typeof msgObj !== "object") return {};
  let cur = msgObj;
  for (let i = 0; i < 8; i++) {
    if (cur.groupStatusMessageV2?.message) cur = cur.groupStatusMessageV2.message;
    else if (cur.groupStatusMessage?.message) cur = cur.groupStatusMessage.message;
    else if (cur.ephemeralMessage?.message) cur = cur.ephemeralMessage.message;
    else if (cur.documentWithCaptionMessage?.message) cur = cur.documentWithCaptionMessage.message;
    else if (cur.deviceSentMessage?.message) cur = cur.deviceSentMessage.message;
    else if (cur.associatedChildMessage?.message) cur = cur.associatedChildMessage.message;
    else if (cur.viewOnceMessage?.message) cur = cur.viewOnceMessage.message;
    else if (cur.viewOnceMessageV2?.message) cur = cur.viewOnceMessageV2.message;
    else if (cur.viewOnceMessageV2Extension?.message) cur = cur.viewOnceMessageV2Extension.message;
    else break;
  }
  if (typeof normalizeMessageContent === "function") {
    const normalized = normalizeMessageContent(cur);
    if (normalized && typeof normalized === "object") return normalized;
  }
  return cur;
}

function classifyStatusMessage(msg) {
  const remoteJid = String(msg?.key?.remoteJid || "").trim();
  const statusKind = String(msg?.statusKind || "").trim().toLowerCase();
  if (statusKind === "channel" || remoteJid.endsWith("@newsletter")) {
    return { isStatus: true, kind: "channel" };
  }
  if (remoteJid === "status@broadcast" || statusKind === "personal") {
    return { isStatus: true, kind: "personal" };
  }
  const hasGroupWrap =
    (typeof hasGroupStatusWrapper === "function" && hasGroupStatusWrapper(msg?.message)) ||
    Boolean(msg?.message?.groupStatusMessageV2?.message || msg?.message?.groupStatusMessage?.message);
  const isGrpStatus =
    statusKind === "group" ||
    msg?.isGroupStatus === true ||
    (typeof isGroupStatusMessage === "function" && Boolean(msg) && isGroupStatusMessage(msg)) ||
    hasGroupWrap;
  if (isGrpStatus) {
    return { isStatus: true, kind: "group" };
  }
  return { isStatus: false, kind: "" };
}

function extractStatusMentionNotice(msgObj) {
  if (!msgObj || typeof msgObj !== "object") return null;
  let cur = msgObj;
  for (let i = 0; i < 6; i++) {
    if (typeof getStatusMention === "function") {
      const parsed = getStatusMention(cur);
      if (parsed) return parsed;
    }
    const gWrap = cur.groupStatusMentionMessage;
    const uWrap = cur.statusMentionMessage;
    if (gWrap || uWrap) {
      const protoMsg = (gWrap || uWrap)?.message?.protocolMessage;
      return {
        statusId: protoMsg?.key?.id || undefined,
        statusKey: protoMsg?.key || undefined,
        isGroupMention: Boolean(gWrap),
      };
    }
    if (cur.ephemeralMessage?.message) cur = cur.ephemeralMessage.message;
    else if (cur.deviceSentMessage?.message) cur = cur.deviceSentMessage.message;
    else break;
  }
  return null;
}

function sanitizeStatusConfig(raw) {
  const src = raw && typeof raw === "object" ? raw : {};
  let watch = [];
  if (Array.isArray(src.watch_contacts)) {
    watch = src.watch_contacts.map((x) => String(x || "").trim().toLowerCase()).filter(Boolean);
  } else if (typeof src.watch_contacts === "string") {
    watch = src.watch_contacts.split(/[,;\n]+/).map((x) => x.trim().toLowerCase()).filter(Boolean);
  }
  return {
    enabled: Boolean(src.enabled),
    stealth_mode: src.stealth_mode !== undefined ? Boolean(src.stealth_mode) : true,
    watch_contacts: Array.from(new Set(watch)).slice(0, 100),
  };
}

function loadStatusConfig() {
  try {
    if (fs.existsSync(STATUS_CONFIG_FILE)) {
      return sanitizeStatusConfig(JSON.parse(fs.readFileSync(STATUS_CONFIG_FILE, "utf8")));
    }
  } catch {}
  return sanitizeStatusConfig({});
}

let statusConfig = loadStatusConfig();

function saveStatusConfig(raw) {
  statusConfig = sanitizeStatusConfig(raw);
  try {
    fs.writeFileSync(STATUS_CONFIG_FILE, JSON.stringify(statusConfig, null, 2), "utf8");
  } catch (err) {
    logWarn("Could not persist status_config.json: %s", err?.message || err);
  }
  return statusConfig;
}

function argbToHex(argb) {
  if (argb === undefined || argb === null) return "";
  const num = Number(argb);
  if (!Number.isFinite(num) || num === 0) return "";
  const rgb = (num >>> 0) & 0xffffff;
  return "#" + rgb.toString(16).padStart(6, "0");
}

function pruneOldStatusFiles() {
  const now = Date.now();
  if (now - lastStatusPruneMs < 30 * 60 * 1000) return;
  lastStatusPruneMs = now;
  try {
    if (!fs.existsSync(STATUS_DIR)) return;
    const cutoff = now - 48 * 3600 * 1000;
    for (const name of fs.readdirSync(STATUS_DIR)) {
      const fp = path.join(STATUS_DIR, name);
      try {
        const st = fs.statSync(fp);
        if (st.isFile() && st.mtimeMs < cutoff) {
          fs.unlinkSync(fp);
        }
      } catch {}
    }
  } catch {}
}

async function handleStatusBroadcastMessage(sock, msg, upsertType, nowSec, statusKind = "personal") {
  try {
    if (!statusConfig.enabled) return;
    if (!msg?.message || msg?.key?.fromMe) return;
    const msgId = String(msg?.key?.id || "").trim();
    if (!msgId || seenStatusIds.has(msgId)) return;

    const msgTs = toSafeNumeric(msg.messageTimestamp) || nowSec;
    if (msgTs > 0 && msgTs < nowSec - 24 * 3600) return;

    const content = unwrapStatusMessage(msg.message);
    if (!content) return;
    if (
      content.protocolMessage ||
      content.reactionMessage ||
      content.encReactionMessage ||
      content.pollUpdateMessage ||
      (content.senderKeyDistributionMessage && Object.keys(content).length === 1)
    ) {
      return;
    }

    const remoteJid = String(msg?.key?.remoteJid || "status@broadcast").trim();
    const isGroupStatus = statusKind === "group" || remoteJid.endsWith("@g.us");
    const rawParticipant = String(msg.key.participant || msg.key.participantAlt || "").trim();
    const altParticipant = String(msg.key.participantAlt || msg.key.participant || "").trim();
    if (!rawParticipant && !altParticipant) return;

    let senderJid = altParticipant || rawParticipant;
    if (isLidJid(senderJid)) {
      senderJid = await resolveLidToPhoneJid(sock, senderJid);
    }
    senderJid = jidNormalizedUser(senderJid) || senderJid;
    const senderPhone = jidToPhone(senderJid);
    const pushName = String(msg.pushName || "").trim();
    if (pushName && senderJid && !isLidJid(senderJid)) {
      rememberContact(senderJid, pushName, false);
    }
    const baseSenderName =
      contactNameByJid.get(senderJid) ||
      contactNameByJid.get(rawParticipant) ||
      pushName ||
      senderPhone ||
      senderJid;
    let groupSubject = "";
    if (isGroupStatus && remoteJid.endsWith("@g.us")) {
      const gMeta = await resolveGroupMeta(sock, remoteJid).catch(() => null);
      groupSubject = String(gMeta?.subject || "").trim();
    }
    const senderName = groupSubject ? `${baseSenderName} · ${groupSubject}` : baseSenderName;

    // Optional contact watchlist filter (empty = capture all contacts)
    if (Array.isArray(statusConfig.watch_contacts) && statusConfig.watch_contacts.length > 0) {
      const hay = `${baseSenderName} ${groupSubject} ${senderPhone} ${senderJid} ${remoteJid}`.toLowerCase();
      const matched = statusConfig.watch_contacts.some((term) => term && hay.includes(term));
      if (!matched) return;
    }

    let mediaType = "";
    let mObj = null;
    let ext = "";
    let mimeType = "";
    let caption = "";
    let bgColor = "";
    let durationSec = 0;
    let maxBytes = 10 * 1024 * 1024;

    if (content.imageMessage) {
      mediaType = "image";
      mObj = content.imageMessage;
      mimeType = String(mObj.mimetype || "image/jpeg");
      ext = mimeType.includes("png") ? "png" : mimeType.includes("webp") ? "webp" : "jpg";
      caption = String(mObj.caption || "").trim();
      maxBytes = 10 * 1024 * 1024;
    } else if (content.videoMessage) {
      mediaType = "video";
      mObj = content.videoMessage;
      mimeType = String(mObj.mimetype || "video/mp4");
      ext = "mp4";
      caption = String(mObj.caption || "").trim();
      durationSec = Math.round(toSafeNumeric(mObj.seconds));
      maxBytes = 25 * 1024 * 1024;
    } else if (content.audioMessage) {
      mediaType = "audio";
      mObj = content.audioMessage;
      mimeType = String(mObj.mimetype || "audio/ogg");
      ext = mimeType.includes("mp4") || mimeType.includes("m4a") ? "m4a" : mimeType.includes("mpeg") ? "mp3" : "ogg";
      durationSec = Math.round(toSafeNumeric(mObj.seconds));
      maxBytes = 10 * 1024 * 1024;
    } else {
      const txt = extractTextFromContent(content);
      if (!txt) return;
      mediaType = "text";
      caption = txt;
      bgColor = argbToHex(content.extendedTextMessage?.backgroundArgb);
    }

    trackBoundedSet(seenStatusIds, msgId, 800);
    trackStatusRemoteJid(msgId, remoteJid);

    let filePath = "";
    let fileSize = 0;
    if (mObj) {
      const fileLen = toSafeNumeric(mObj.fileLength);
      if (fileLen > maxBytes) {
        logWarn("Status media from %s exceeds limit (%d bytes > %d) — saving metadata only.", senderName, fileLen, maxBytes);
      } else {
        try {
          const buf = await downloadMediaMessage(
            { ...msg, message: content },
            "buffer",
            {},
            { logger: pino({ level: "silent" }), reuploadRequest: sock.updateMediaMessage }
          );
          if (buf && Buffer.isBuffer(buf) && buf.length > 0 && buf.length <= maxBytes) {
            fs.mkdirSync(STATUS_DIR, { recursive: true });
            const safeTail = msgId.replace(/[^a-zA-Z0-9_-]/g, "").slice(-10) || "st";
            filePath = path.join(STATUS_DIR, `status_${msgTs}_${safeTail}.${ext}`);
            fs.writeFileSync(filePath, buf);
            fileSize = buf.length;
          }
        } catch (dlErr) {
          logWarn("Status media download failed (%s from %s): %s", msgId, senderName, dlErr?.message || dlErr);
        }
      }
    }

    // Stealth Mode ON -> NEVER call readMessages (poster will NOT see Daniel in 'Viewed by').
    // Stealth Mode OFF -> Auto-View mode (mark status read after a natural brief delay).
    const isLive = upsertType === "notify" && (!msgTs || msgTs >= nowSec - 900);
    let viewedByBot = false;
    if (!statusConfig.stealth_mode && isLive) {
      try {
        await sleep(900 + Math.floor(Math.random() * 1400));
        await sock.readMessages([msg.key]);
        viewedByBot = true;
      } catch (readErr) {
        logWarn("Status auto-view readMessages note (%s): %s", msgId, readErr?.message || readErr);
      }
    }

    pruneOldStatusFiles();
    log(
      "Status captured (%s, %s, %s): %s%s",
      isGroupStatus ? "group" : "personal",
      mediaType,
      viewedByBot ? "auto-viewed" : "stealth",
      senderName,
      caption ? ` — "${caption.slice(0, 60)}"` : ""
    );

    await postToPython("/status-captured", {
      msg_id: msgId,
      remote_jid: remoteJid,
      status_kind: isGroupStatus ? "group" : "personal",
      sender_jid: senderJid,
      raw_participant: rawParticipant || senderJid,
      sender_phone: senderPhone,
      sender_name: senderName,
      media_type: mediaType,
      caption,
      bg_color: bgColor,
      file_path: filePath,
      mime_type: mimeType,
      file_size: fileSize,
      duration_sec: durationSec,
      viewed_by_bot: viewedByBot,
      status_ts: msgTs,
      is_live: isLive,
    });
  } catch (err) {
    logWarn("handleStatusBroadcastMessage error: %s", err?.message || err);
  }
}

function cacheInboundForGuard(entry) {
  const id = String(entry?.id || "").trim();
  if (!id) return;
  if (recentInboundCache.has(id)) recentInboundCache.delete(id);
  recentInboundCache.set(id, { ...entry, id });
  while (recentInboundCache.size > MAX_RECENT_INBOUND) {
    const oldest = recentInboundCache.keys().next().value;
    if (!oldest) break;
    recentInboundCache.delete(oldest);
  }
}

function trackBoundedSet(setObj, key, maxSize = 600) {
  setObj.add(key);
  while (setObj.size > maxSize) {
    const oldest = setObj.values().next().value;
    if (!oldest) break;
    setObj.delete(oldest);
  }
}

async function recoverDeletedMediaIfNeeded(sock, targetId, cachedEntry) {
  try {
    if (cachedEntry?.filePath && fs.existsSync(cachedEntry.filePath)) {
      return {
        filePath: cachedEntry.filePath,
        mediaType: cachedEntry.mediaType || "",
        mediaPtt: Boolean(cachedEntry.mediaPtt),
      };
    }
    const origRaw = rawMessageById.get(targetId);
    if (!origRaw?.message) return { filePath: "", mediaType: cachedEntry?.mediaType || "", mediaPtt: Boolean(cachedEntry?.mediaPtt) };

    // If original was a View Once wrapper, unwrap it first
    const voInfo = unwrapViewOnceContainer(origRaw.message);
    const inner = voInfo.isViewOnce && voInfo.innerMsg ? voInfo.innerMsg : unwrapNormalMessage(origRaw.message);
    let mType = "";
    let mObj = null;
    let ext = "bin";
    let maxBytes = 6 * 1024 * 1024;
    if (inner?.imageMessage) {
      mType = "image"; mObj = inner.imageMessage; ext = "jpg"; maxBytes = 8 * 1024 * 1024;
    } else if (inner?.stickerMessage) {
      mType = "sticker"; mObj = inner.stickerMessage; ext = "webp"; maxBytes = 4 * 1024 * 1024;
    } else if (inner?.audioMessage) {
      mType = "audio"; mObj = inner.audioMessage; ext = "ogg"; maxBytes = 5 * 1024 * 1024;
    } else if (inner?.videoMessage) {
      mType = "video"; mObj = inner.videoMessage; ext = "mp4"; maxBytes = 14 * 1024 * 1024;
    }
    if (!mObj) {
      return { filePath: "", mediaType: cachedEntry?.mediaType || "", mediaPtt: Boolean(cachedEntry?.mediaPtt) };
    }
    const fileLen = Number(mObj.fileLength || 0);
    if (fileLen > maxBytes) {
      return { filePath: "", mediaType: mType, mediaPtt: Boolean(mObj.ptt) };
    }
    const buf = await downloadMediaMessage(
      { ...origRaw, message: inner },
      "buffer",
      {},
      { logger: pino({ level: "silent" }), reuploadRequest: sock.updateMediaMessage }
    );
    if (!buf || !Buffer.isBuffer(buf) || buf.length === 0) {
      return { filePath: "", mediaType: mType, mediaPtt: Boolean(mObj.ptt) };
    }
    fs.mkdirSync(RECOVERED_DIR, { recursive: true });
    const outPath = path.join(RECOVERED_DIR, `deleted_${Date.now()}_${targetId.slice(-6)}.${ext}`);
    fs.writeFileSync(outPath, buf);
    return { filePath: outPath, mediaType: mType, mediaPtt: Boolean(mObj.ptt) };
  } catch (err) {
    logWarn("Deleted media recovery skipped (%s): %s", targetId, err?.message || err);
    return { filePath: "", mediaType: cachedEntry?.mediaType || "", mediaPtt: Boolean(cachedEntry?.mediaPtt) };
  }
}

async function handleProtocolRevokeOrEdit(sock, protoMsg, meta = {}) {
  try {
    if (!protoMsg || typeof protoMsg !== "object") return false;
    const rawType = protoMsg.type;
    const isRevoke = rawType === 0 || rawType === "REVOKE";
    const isEdit = rawType === 14 || rawType === "MESSAGE_EDIT" || Boolean(protoMsg.editedMessage);
    if (!isRevoke && !isEdit) return false;

    const targetKey = protoMsg.key || {};
    const targetId = String(targetKey.id || "").trim();
    if (!targetId) return true;
    if (targetKey.fromMe || sentMessageIds.has(targetId) || meta.fromMe) return true;

    const cached = recentInboundCache.get(targetId) || null;
    const stub = quoteStubById.get(targetId) || null;
    const rawOrig = rawMessageById.get(targetId) || null;

    let chatJid = meta.chatJid || targetKey.remoteJid || cached?.chatJid || stub?.key?.remoteJid || "";
    chatJid = chatJid ? (jidNormalizedUser(chatJid) || chatJid) : "";
    if (!chatJid || chatJid === "status@broadcast" || chatJid.endsWith("@newsletter")) return true;

    const isGroup = chatJid.endsWith("@g.us");
    let resolvedChatJid = meta.resolvedChatJid || cached?.resolvedChatJid || chatJid;
    if (!isGroup && isLidJid(resolvedChatJid)) {
      resolvedChatJid = await resolveLidToPhoneJid(sock, resolvedChatJid);
    }

    let contactName = meta.contactName || cached?.contactName || "";
    let isRestrictedGroup = Boolean(meta.isRestrictedGroup || cached?.isRestrictedGroup);
    if (!contactName) {
      if (isGroup) {
        const gMeta = await resolveGroupMeta(sock, chatJid);
        contactName = gMeta?.subject || chatJid;
        isRestrictedGroup = Boolean(gMeta?.announce);
      } else {
        contactName = contactNameByJid.get(resolvedChatJid) || contactNameByJid.get(chatJid) || jidToPhone(resolvedChatJid) || chatJid;
      }
    }
    let senderName = meta.senderName || cached?.senderName || "";
    if (!senderName) {
      const pRaw = targetKey.participant || meta.participant || resolvedChatJid;
      const pRes = await resolveLidToPhoneJid(sock, pRaw);
      const pNorm = jidNormalizedUser(pRes) || pRes;
      senderName = contactNameByJid.get(pNorm) || jidToPhone(pNorm) || contactName || "Someone";
    }

    let origText = cached?.text || "";
    if (!origText && stub?.message) {
      origText = extractTextFromContent(unwrapNormalMessage(stub.message));
    }
    if (!origText && rawOrig?.message) {
      origText = extractTextFromContent(unwrapNormalMessage(rawOrig.message));
    }

    if (isRevoke) {
      if (handledRevokeIds.has(targetId)) return true;
      trackBoundedSet(handledRevokeIds, targetId, 600);
      const recMedia = await recoverDeletedMediaIfNeeded(sock, targetId, cached);
      log(
        "Caught DELETED message in %s from %s (id=%s, media=%s, text=%s)",
        contactName,
        senderName,
        targetId,
        recMedia.mediaType || "none",
        (origText || "(lookup in DB)").slice(0, 60)
      );
      await postToPython("/message-revoked", {
        msg_id: targetId,
        chat_jid: resolvedChatJid || chatJid,
        raw_chat_jid: chatJid,
        contact: contactName,
        sender: senderName,
        is_group: isGroup,
        is_restricted_group: isRestrictedGroup,
        original_text: origText,
        media_type: recMedia.mediaType || "",
        recovered_file_path: recMedia.filePath || "",
        media_ptt: Boolean(recMedia.mediaPtt),
        original_ts: Number(cached?.ts || 0),
      });
      return true;
    }

    if (isEdit) {
      const editedInner = unwrapNormalMessage(protoMsg.editedMessage || {});
      const newText = extractTextFromContent(editedInner);
      if (!newText) return true;
      const editDedupKey = `${targetId}:${newText}`;
      if (handledEditKeys.has(editDedupKey)) return true;
      trackBoundedSet(handledEditKeys, editDedupKey, 600);

      // Update cache so subsequent edits show exact previous version
      if (cached) {
        cached.text = newText;
        recentInboundCache.set(targetId, cached);
      }
      log(
        "Caught EDITED message in %s from %s (id=%s): '%s' -> '%s'",
        contactName,
        senderName,
        targetId,
        (origText || "(lookup in DB)").slice(0, 45),
        newText.slice(0, 45)
      );
      await postToPython("/message-edited", {
        msg_id: targetId,
        chat_jid: resolvedChatJid || chatJid,
        raw_chat_jid: chatJid,
        contact: contactName,
        sender: senderName,
        is_group: isGroup,
        is_restricted_group: isRestrictedGroup,
        old_text: origText,
        new_text: newText,
      });
      return true;
    }
    return false;
  } catch (err) {
    logWarn("Anti-delete/edit handler note: %s", err?.message || err);
    return false;
  }
}

function markViewOnceHandled(id) {
  const key = String(id || "").trim();
  if (!key) return;
  handledViewOnceIds.add(key);
  if (handledViewOnceIds.size > 500) {
    const oldest = handledViewOnceIds.values().next().value;
    if (oldest) handledViewOnceIds.delete(oldest);
  }
  const timer = viewOnceFallbackTimers.get(key);
  if (timer) {
    clearTimeout(timer);
    viewOnceFallbackTimers.delete(key);
  }
}

function markViewOnceExtracted(id) {
  const key = String(id || "").trim();
  if (!key) return;
  if (extractedViewOnceIds.has(key)) extractedViewOnceIds.delete(key);
  extractedViewOnceIds.add(key);
  if (extractedViewOnceIds.size > 500) {
    const oldest = extractedViewOnceIds.values().next().value;
    if (oldest) extractedViewOnceIds.delete(oldest);
  }
}

function recordViewOnceWireHint(id, info) {
  const key = String(id || "").trim();
  if (!key) return;
  if (viewOnceWireHints.has(key)) viewOnceWireHints.delete(key);
  viewOnceWireHints.set(key, info);
  if (viewOnceWireHints.size > 300) {
    const oldest = viewOnceWireHints.keys().next().value;
    if (oldest) viewOnceWireHints.delete(oldest);
  }
}

function normalizeCompanionMode(raw) {
  const s = String(raw || "").trim().toLowerCase();
  return s === "android" ? "android" : "web";
}

function readCompanionMode() {
  const envMode = String(process.env.UDO_COMPANION_MODE || "").trim().toLowerCase();
  if (envMode === "android" || envMode === "web") return envMode;
  try {
    if (fs.existsSync(COMPANION_MODE_FILE)) {
      const data = JSON.parse(fs.readFileSync(COMPANION_MODE_FILE, "utf8"));
      return normalizeCompanionMode(data?.mode);
    }
  } catch {}
  return "web";
}

function writeCompanionMode(mode) {
  const clean = normalizeCompanionMode(mode);
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    const tmp = `${COMPANION_MODE_FILE}.tmp.${process.pid}`;
    fs.writeFileSync(tmp, JSON.stringify({ mode: clean, updated_at: new Date().toISOString() }, null, 2), "utf8");
    fs.renameSync(tmp, COMPANION_MODE_FILE);
  } catch (err) {
    logWarn("Failed to persist companion_mode (%s): %s", clean, err?.message || err);
  }
  return clean;
}

function resolveSocketBrowser(_creds) {
  const envMode = String(process.env.UDO_COMPANION_MODE || "").trim().toLowerCase();
  if (envMode === "android") {
    return { mode: "android", browser: Browsers.android("Chrome"), source: "env" };
  }
  if (envMode === "web") {
    return { mode: "web", browser: Browsers.macOS("Chrome"), source: "env" };
  }
  const pref = readCompanionMode();
  if (pref === "android") {
    return { mode: "android", browser: Browsers.android("Chrome"), source: "pref" };
  }
  return { mode: "web", browser: Browsers.macOS("Chrome"), source: "pref" };
}

function unwrapViewOnceContainer(msgObj) {
  let cur = msgObj;
  for (let i = 0; i < 6 && cur && typeof cur === "object"; i++) {
    const viewOnceWrapper =
      cur.viewOnceMessage ||
      cur.viewOnceMessageV2 ||
      cur.viewOnceMessageV2Extension;
    if (viewOnceWrapper?.message) {
      const innerMsg = viewOnceWrapper.message;
      const mediaType = innerMsg.imageMessage
        ? "image"
        : innerMsg.videoMessage
          ? "video"
          : innerMsg.ptvMessage
            ? "video"
            : innerMsg.audioMessage
              ? "audio"
              : null;
      return {
        isViewOnce: true,
        wrapper: viewOnceWrapper,
        innerMsg,
        mediaType,
        ptv: Boolean(innerMsg.ptvMessage),
      };
    }
    const inner = cur.ephemeralMessage?.message
      || cur.deviceSentMessage?.message
      || cur.groupMentionedMessage?.message
      || cur.documentWithCaptionMessage?.message;
    if (inner && typeof inner === "object") {
      cur = inner;
      continue;
    }
    break;
  }
  const extracted = (typeof extractMessageContent === "function" ? extractMessageContent(msgObj) : null) || unwrapNormalMessage(msgObj);
  if (extracted && typeof extracted === "object") {
    const flagType = extracted.imageMessage?.viewOnce
      ? "image"
      : extracted.videoMessage?.viewOnce
        ? "video"
        : extracted.ptvMessage?.viewOnce
          ? "video"
          : extracted.audioMessage?.viewOnce
            ? "audio"
            : null;
    if (flagType) {
      return {
        isViewOnce: true,
        wrapper: null,
        innerMsg: extracted,
        mediaType: flagType,
        ptv: Boolean(extracted.ptvMessage),
      };
    }
  }
  return { isViewOnce: false, wrapper: null, innerMsg: null, mediaType: null, ptv: false };
}

function cacheRawMessage(msg) {
  const id = msg?.key?.id;
  const chatJid = msg?.key?.remoteJid ? (jidNormalizedUser(msg.key.remoteJid) || msg.key.remoteJid) : "";
  if (id) {
    rawMessageById.set(id, msg);
    if (rawMessageById.size > MAX_RAW_MSGS) {
      const oldestKey = rawMessageById.keys().next().value;
      if (oldestKey) rawMessageById.delete(oldestKey);
    }
    const stub = buildLightQuoteStub(msg);
    if (stub) {
      if (quoteStubById.has(id)) quoteStubById.delete(id);
      quoteStubById.set(id, stub);
      if (quoteStubById.size > MAX_PERSISTED_QUOTES) {
        const oldestStubKey = quoteStubById.keys().next().value;
        if (oldestStubKey) quoteStubById.delete(oldestStubKey);
      }
      scheduleSaveQuoteStore();
    }
  }
  if (chatJid && !msg?.key?.fromMe) {
    lastMessageByChat.set(chatJid, msg);
  }
}

function trackSentId(id) {
  if (!id) return;
  sentMessageIds.add(id);
  if (sentMessageIds.size > 600) {
    const oldest = sentMessageIds.values().next().value;
    if (oldest) sentMessageIds.delete(oldest);
  }
}

function rememberContact(jid, name, overwrite = false) {
  if (!jid || !name) return;
  const norm = jidNormalizedUser(jid) || jid;
  const clean = String(name).trim();
  if (!clean || clean === "Unknown") return;
  if (!overwrite && contactNameByJid.has(norm)) return;
  if (contactNameByJid.get(norm) !== clean) {
    contactNameByJid.set(norm, clean);
    scheduleSaveDirectory();
  }
}

async function getCachedBaileysVersion(forceRefresh = false) {
  if (forceRefresh) {
    unlinkSafe(VERSION_CACHE_FILE);
  }
  try {
    if (!forceRefresh && fs.existsSync(VERSION_CACHE_FILE)) {
      const cached = JSON.parse(fs.readFileSync(VERSION_CACHE_FILE, "utf8"));
      if (
        cached?.cache_tag === 2 &&
        Array.isArray(cached.version) &&
        cached.version.length === 3 &&
        typeof cached.fetched_at === "number" &&
        Date.now() - cached.fetched_at < 6 * 60 * 60 * 1000
      ) {
        return cached.version;
      }
    }
  } catch {}

  for (const fetcher of [fetchLatestWaWebVersion, fetchLatestBaileysVersion]) {
    try {
      const fetched = await Promise.race([
        fetcher(),
        new Promise((_, reject) => setTimeout(() => reject(new Error("timeout")), 2500)),
      ]);
      if (fetched?.version && Array.isArray(fetched.version)) {
        try {
          fs.writeFileSync(
            VERSION_CACHE_FILE,
            JSON.stringify({ cache_tag: 2, version: fetched.version, fetched_at: Date.now() }),
            "utf8"
          );
        } catch {}
        return fetched.version;
      }
    } catch {}
  }
  return undefined;
}

// --- VIEW ONCE UNWRAPPING & MEDIA EXTRACTION ---
function isViewOnceWrapper(msgObj) {
  if (!msgObj || typeof msgObj !== "object") return false;
  return unwrapViewOnceContainer(msgObj).isViewOnce;
}

async function handleViewOnce(sock, msg, outDir = VIEWONCE_DIR) {
  if (!sock || !msg?.message) {
    if (msg?.key?.isViewOnce) {
      logWarn("Received empty view-once stub (check browser config / re-pair)");
    }
    return null;
  }

  const parsed = unwrapViewOnceContainer(msg.message);
  if (!parsed.isViewOnce || !parsed.innerMsg || !parsed.mediaType) return null;

  const { innerMsg, mediaType, ptv } = parsed;
  const mediaObj =
    mediaType === "image"
      ? innerMsg.imageMessage
      : mediaType === "video"
        ? (innerMsg.videoMessage || innerMsg.ptvMessage)
        : innerMsg.audioMessage;

  if (!mediaObj?.mediaKey || (Buffer.isBuffer(mediaObj.mediaKey) && mediaObj.mediaKey.length === 0)) {
    logWarn("View-once %s has empty mediaKey (WhatsApp stripped key on linked device)", mediaType);
    return null;
  }

  const buffer = await downloadMediaMessage(
    { ...msg, message: innerMsg },
    "buffer",
    {},
    {
      logger: pino({ level: "silent" }),
      reuploadRequest: sock.updateMediaMessage,
    }
  );

  fs.mkdirSync(outDir, { recursive: true });
  const mimetype = String(
    mediaObj?.mimetype ||
      (mediaType === "image"
        ? "image/jpeg"
        : mediaType === "video"
          ? "video/mp4"
          : "audio/ogg; codecs=opus")
  );
  const ext = mediaType === "image" ? "jpg" : mediaType === "video" ? "mp4" : "ogg";
  const filePath = path.join(outDir, `viewonce_${Date.now()}.${ext}`);
  fs.writeFileSync(filePath, buffer);

  const caption = mediaObj?.caption || "";
  const ptt = Boolean(mediaType === "audio" && (mediaObj?.ptt ?? true));

  return {
    mediaType,
    filePath,
    buffer,
    caption,
    mimetype,
    ptt,
    ptv: Boolean(ptv),
  };
}

const IGNORED_ASSOCIATION_TYPES = new Set([
  3, "EVENT_COVER_IMAGE",
  5, "HD_VIDEO_DUAL_UPLOAD",
  7, "MEDIA_POLL",
  10, "HD_IMAGE_DUAL_UPLOAD",
  11, "STICKER_ANNOTATION",
  12, "MOTION_PHOTO",
  19, "HEVC_VIDEO_DUAL_UPLOAD",
  20, "POLL_ADD_OPTION",
  21, "AV1_VIDEO_DUAL_UPLOAD",
  22, "STREAMED_HD_VIDEO_DUAL_UPLOAD",
  23, "ORIGINAL_VIDEO_DUAL_UPLOAD",
  24, "ORIGINAL_IMAGE_DUAL_UPLOAD",
  25, "STREAMED_HEVC_VIDEO_DUAL_UPLOAD",
]);

function isMediaAlbumAssociation(assocType) {
  if (assocType === 1) return true;
  if (assocType === null || assocType === undefined) return false;
  const s = String(assocType).trim().toUpperCase();
  return s === "1" || s === "MEDIA_ALBUM";
}

function extractMessageAssociation(rawMsgObj) {
  if (!rawMsgObj || typeof rawMsgObj !== "object") {
    return { associationType: null, parentMessageKey: null, viaAssociatedChildWrapper: false };
  }
  let cur = rawMsgObj;
  let associationType = null;
  let parentMessageKey = null;
  let viaAssociatedChildWrapper = false;
  for (let i = 0; i < 8; i++) {
    if (!cur || typeof cur !== "object") break;
    const assoc = cur.messageContextInfo?.messageAssociation;
    if (assoc && typeof assoc === "object") {
      if (associationType === null && assoc.associationType !== undefined && assoc.associationType !== null) {
        associationType = assoc.associationType;
      }
      if (!parentMessageKey && assoc.parentMessageKey) {
        parentMessageKey = assoc.parentMessageKey;
      }
    }
    if (cur.ephemeralMessage?.message) cur = cur.ephemeralMessage.message;
    else if (cur.documentWithCaptionMessage?.message) cur = cur.documentWithCaptionMessage.message;
    else if (cur.deviceSentMessage?.message) cur = cur.deviceSentMessage.message;
    else if (cur.associatedChildMessage?.message) {
      viaAssociatedChildWrapper = true;
      cur = cur.associatedChildMessage.message;
    } else if (cur.viewOnceMessage?.message) cur = cur.viewOnceMessage.message;
    else if (cur.viewOnceMessageV2?.message) cur = cur.viewOnceMessageV2.message;
    else if (cur.viewOnceMessageV2Extension?.message) cur = cur.viewOnceMessageV2Extension.message;
    else break;
  }
  return { associationType, parentMessageKey, viaAssociatedChildWrapper };
}

function getIgnoredCompanionAssociation(rawMsgObj) {
  const info = extractMessageAssociation(rawMsgObj);
  const { associationType, viaAssociatedChildWrapper } = info;
  if (associationType !== null && associationType !== undefined) {
    if (isMediaAlbumAssociation(associationType)) return null;
    const rawStr = String(associationType).trim();
    const upper = rawStr.toUpperCase();
    const num = rawStr === "" ? NaN : Number(rawStr);
    if (
      IGNORED_ASSOCIATION_TYPES.has(associationType) ||
      IGNORED_ASSOCIATION_TYPES.has(upper) ||
      (Number.isFinite(num) && IGNORED_ASSOCIATION_TYPES.has(num)) ||
      upper.includes("DUAL_UPLOAD")
    ) {
      return info;
    }
  }
  if (viaAssociatedChildWrapper && !isMediaAlbumAssociation(associationType)) {
    return {
      ...info,
      associationType: associationType ?? "ASSOCIATED_CHILD_NON_ALBUM",
    };
  }
  return null;
}

function unwrapNormalMessage(msgObj) {
  if (!msgObj || typeof msgObj !== "object") return {};
  let cur = msgObj;
  for (let i = 0; i < 6; i++) {
    if (cur.ephemeralMessage?.message) cur = cur.ephemeralMessage.message;
    else if (cur.documentWithCaptionMessage?.message) cur = cur.documentWithCaptionMessage.message;
    else if (cur.deviceSentMessage?.message) cur = cur.deviceSentMessage.message;
    else if (cur.associatedChildMessage?.message) cur = cur.associatedChildMessage.message;
    else break;
  }
  return cur;
}

function extractTextFromContent(content) {
  if (!content) return "";
  if (typeof content.conversation === "string") return content.conversation.trim();
  if (typeof content.extendedTextMessage?.text === "string") return content.extendedTextMessage.text.trim();
  if (typeof content.imageMessage?.caption === "string") return content.imageMessage.caption.trim();
  if (typeof content.videoMessage?.caption === "string") return content.videoMessage.caption.trim();
  if (typeof content.documentMessage?.caption === "string") return content.documentMessage.caption.trim();
  if (typeof content.buttonsResponseMessage?.selectedDisplayText === "string") {
    return content.buttonsResponseMessage.selectedDisplayText.trim();
  }
  if (typeof content.listResponseMessage?.title === "string") {
    return content.listResponseMessage.title.trim();
  }
  return "";
}

function normalizeQuoteCompare(str) {
  return String(str || "")
    .replace(/\[(?:Image|Photo|Video|Sticker|Voice Note|Document|View Once)[^\]]*\]/gi, " ")
    .replace(/@\S+/g, " ")
    .toLowerCase()
    .replace(/[^a-z0-9]/g, "");
}

function resolveMentionsInTextSync(sock, rawText, ctx, ownJid, ownLid) {
  let out = String(rawText || "");
  const mentions = Array.isArray(ctx?.mentionedJid) ? ctx.mentionedJid : [];
  if (!out || mentions.length === 0) return out;
  for (const mJid of mentions) {
    const rawId = String(mJid || "").split("@")[0].split(":")[0].trim();
    if (!rawId || !out.includes(`@${rawId}`)) continue;
    let label = "";
    if (
      (ownJid && areJidsSameUser(mJid, ownJid)) ||
      (ownLid && areJidsSameUser(mJid, ownLid))
    ) {
      label = String(sock?.user?.name || "").trim() || "Udo";
    } else {
      const lidDigits = rawId.replace(/\D/g, "");
      const mappedPhone = lidToPhoneMap.get(mJid) || (lidDigits ? lidToPhoneMap.get(lidDigits) : "") || "";
      const normMapped = mappedPhone ? (jidNormalizedUser(mappedPhone) || mappedPhone) : "";
      const normRaw = jidNormalizedUser(mJid) || mJid;
      label =
        (normMapped && contactNameByJid.get(normMapped)) ||
        contactNameByJid.get(normRaw) ||
        "";
    }
    if (label) {
      out = out.split(`@${rawId}`).join(`@${label}`);
    }
  }
  return out;
}

async function sendWithPreservedQuoteMentions(sock, jid, content, sendOpts) {
  const quoted = sendOpts?.quoted;
  const qInner = quoted?.message ? unwrapNormalMessage(quoted.message) : null;
  const qContentKey = qInner
    ? Object.keys(qInner).find((k) => Array.isArray(qInner[k]?.contextInfo?.mentionedJid) && qInner[k].contextInfo.mentionedJid.length > 0)
    : null;
  const origMentions = qContentKey ? qInner[qContentKey]?.contextInfo?.mentionedJid : null;
  const genMsg = baileysNs?.generateWAMessage || baileysPkg?.generateWAMessage;
  const genMsgId = baileysNs?.generateMessageIDV2 || baileysPkg?.generateMessageIDV2;

  if (
    origMentions &&
    origMentions.length > 0 &&
    typeof genMsg === "function" &&
    typeof sock?.relayMessage === "function"
  ) {
    try {
      const userJid = sock?.user?.id || "";
      const fullMsg = await genMsg(jid, content, {
        logger: sock?.logger || pino({ level: "silent" }),
        userJid,
        upload: sock.waUploadToServer,
        messageId: typeof genMsgId === "function" ? genMsgId(userJid) : undefined,
        ...sendOpts,
      });
      const outerInner = unwrapNormalMessage(fullMsg?.message);
      const outerKey = outerInner
        ? Object.keys(outerInner).find((k) => outerInner[k]?.contextInfo?.quotedMessage)
        : null;
      const qMsgObj = outerKey ? outerInner[outerKey]?.contextInfo?.quotedMessage : null;
      if (qMsgObj && qMsgObj[qContentKey] && typeof qMsgObj[qContentKey] === "object") {
        // Upstream Baileys deletes quotedContent.contextInfo (wiping mentionedJid -> raw @LID display on Android).
        // Restore ONLY mentionedJid so WhatsApp renders the native green @Name mention without recursive quotes.
        qMsgObj[qContentKey].contextInfo = {
          ...(qMsgObj[qContentKey].contextInfo || {}),
          mentionedJid: [...origMentions],
        };
        await sock.relayMessage(jid, fullMsg.message, { messageId: fullMsg.key.id });
        return fullMsg;
      }
    } catch (err) {
      logWarn("Quote mention preservation fallback to sendMessage: %s", err?.message || err);
    }
  }
  return await sock.sendMessage(jid, content, sendOpts);
}

function verifyQuotedMessage(replyToId, jid, extraChatJids, expectedQuoteText, requireQuote) {
  if (!replyToId) {
    return requireQuote ? { ok: false, reason: "quote_missing_id" } : { ok: true, quoted: null, source: "" };
  }
  let quoted = rawMessageById.get(replyToId);
  let source = quoted ? "ram" : "";
  if (!quoted) {
    quoted = quoteStubById.get(replyToId);
    if (quoted) source = "disk";
  }
  if (!quoted) {
    return requireQuote ? { ok: false, reason: "quote_not_in_cache" } : { ok: true, quoted: null, source: "" };
  }
  const qRawJid = quoted?.key?.remoteJid || "";
  const qAltJid = quoted?.key?.remoteJidAlt || "";
  const qNormJid = qRawJid ? (jidNormalizedUser(qRawJid) || qRawJid) : "";
  const qAltNorm = qAltJid ? (jidNormalizedUser(qAltJid) || qAltJid) : "";
  const qMappedPhone = (qNormJid && lidToPhoneMap.get(qNormJid)) || (qRawJid && lidToPhoneMap.get(qRawJid)) || "";
  const allowedList = [jid, ...(Array.isArray(extraChatJids) ? extraChatJids : [])];
  for (const cand of [...allowedList]) {
    const nc = cand ? (jidNormalizedUser(cand) || cand) : "";
    const mp = (nc && lidToPhoneMap.get(nc)) || "";
    if (mp) allowedList.push(mp);
  }
  const allowedKeys = chatLookupKeys(allowedList);
  const qKeys = chatLookupKeys([qRawJid, qNormJid, qAltJid, qAltNorm, qMappedPhone]);
  let sameChat = false;
  for (const k of qKeys) {
    if (allowedKeys.has(k)) {
      sameChat = true;
      break;
    }
  }
  if (!sameChat) {
    return { ok: false, reason: "quote_chat_mismatch" };
  }
  if (expectedQuoteText) {
    const qUnwrapped = unwrapNormalMessage(quoted.message);
    const qCtx = extractContextInfo(qUnwrapped);
    const actualRaw = extractTextFromContent(qUnwrapped);
    const ownJidNow = activeSock?.user?.id ? (jidNormalizedUser(activeSock.user.id) || activeSock.user.id) : "";
    const ownLidNow = activeSock?.user?.lid ? (jidNormalizedUser(activeSock.user.lid) || activeSock.user.lid) : "";
    const actualResolved = resolveMentionsInTextSync(activeSock, actualRaw, qCtx, ownJidNow, ownLidNow);
    const actCandidates = [normalizeQuoteCompare(actualRaw), normalizeQuoteCompare(actualResolved)].filter((s) => s.length >= 4);
    const expClean = normalizeQuoteCompare(expectedQuoteText);
    if (actCandidates.length > 0 && expClean.length >= 4) {
      const eHead = expClean.slice(0, 24);
      const matchedAny = actCandidates.some((actClean) => {
        const aHead = actClean.slice(0, 24);
        const linesMatch = String(expectedQuoteText)
          .split("\n")
          .some((ln) => {
            const lc = normalizeQuoteCompare(ln);
            return lc.length >= 4 && (actClean.includes(lc.slice(0, 24)) || lc.includes(aHead));
          });
        return actClean.includes(eHead) || expClean.includes(aHead) || linesMatch;
      });
      if (!matchedAny) {
        return { ok: false, reason: "quote_text_mismatch" };
      }
    }
  }
  return { ok: true, quoted, source };
}

function extractLocationFromContent(content) {
  if (!content || typeof content !== "object") return null;
  const loc = content.locationMessage || content.liveLocationMessage;
  if (!loc) return null;
  const lat = Number(loc.degreesLatitude);
  const lon = Number(loc.degreesLongitude);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  return {
    lat,
    lon,
    name: String(loc.name || loc.caption || "").trim(),
    address: String(loc.address || "").trim(),
    is_live: Boolean(content.liveLocationMessage),
  };
}

function extractContextInfo(content) {
  if (!content || typeof content !== "object") return null;
  const carriers = [
    content.extendedTextMessage,
    content.imageMessage,
    content.videoMessage,
    content.documentMessage,
    content.audioMessage,
    content.stickerMessage,
  ];
  for (const c of carriers) {
    if (c?.contextInfo) return c.contextInfo;
  }
  return null;
}

function guessExtFromMime(mime, fallback = ".bin") {
  const m = String(mime || "").toLowerCase().split(";")[0].trim();
  const map = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "audio/ogg": ".ogg",
    "audio/opus": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/x-m4a": ".m4a",
    "audio/aac": ".aac",
    "audio/amr": ".amr",
    "audio/wav": ".wav",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "video/webm": ".webm",
    "video/3gpp": ".3gp",
    "application/pdf": ".pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
    "application/msword": ".doc",
    "text/plain": ".txt",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
  };
  return map[m] || fallback;
}

function guessMimeFromPath(filePath) {
  const ext = path.extname(filePath || "").toLowerCase();
  const map = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".ogg": "audio/ogg; codecs=opus",
    ".opus": "audio/ogg; codecs=opus",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".mp4": "video/mp4",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".doc": "application/msword",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".txt": "text/plain",
    ".zip": "application/zip",
  };
  return map[ext] || "application/octet-stream";
}

// --- IDLE PRESENCE TIMER ---
let idleOfflineTimer = null;
function scheduleIdleUnavailable(sock, delayMs = 15000) {
  if (idleOfflineTimer) clearTimeout(idleOfflineTimer);
  idleOfflineTimer = setTimeout(() => {
    if (sock && activeSock === sock && connStatus === "ONLINE") {
      sock.sendPresenceUpdate("unavailable").catch(() => {});
    }
  }, delayMs);
}

// --- PYTHON CALLBACK HELPER ---
async function postToPython(endpoint, payload, timeoutMs = 15000) {
  if (!PYTHON_CALLBACK_URL) return null;
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const headers = { "Content-Type": "application/json" };
    if (BRIDGE_SECRET) headers["X-Udo-Secret"] = BRIDGE_SECRET;
    const res = await fetch(`${PYTHON_CALLBACK_URL}${endpoint}`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
      signal: ctrl.signal,
    });
    if (!res.ok) {
      logWarn("postToPython(%s) HTTP %d", endpoint, res.status);
      return null;
    }
    return await res.json().catch(() => ({ ok: true }));
  } catch (err) {
    logWarn("postToPython(%s) error: %s", endpoint, err?.message || err);
    return null;
  } finally {
    clearTimeout(timer);
  }
}

// --- SOCKET STATE ---
let activeSock = null;
let connStatus = "STARTING";
let pairingCodeStr = "";
let pairingPhoneStr = "";
let pairingErrorStr = "";
let pairingIssuedAt = 0;
let ownPhoneStr = "";
let shuttingDown = false;
let reconnectAttempts = 0;
let everOpened = false;
let forceVersionRefreshNext = false;
let httpServer = null;
let offlineSyncDone = false;
let offlineBatchesRequested = 0;
let statusStanzasAcked = 0;
let nativeStatusHandlerActive = false;
let statusStanzasReceived = 0;
let lastInboundAtMs = 0;

function hasPairedCreds(creds) {
  return Boolean(creds && (creds.registered === true || creds.account));
}

function clearUnpairedAuthResidue(authDir) {
  const credsPath = path.join(authDir, "creds.json");
  try {
    if (!fs.existsSync(credsPath)) return false;
    const raw = fs.readFileSync(credsPath, "utf8");
    const parsed = JSON.parse(raw);
    if (!hasPairedCreds(parsed) && (parsed?.me || parsed?.pairingCode)) {
      log("Clearing stale unpaired creds.json residue before fresh registration handshake.");
      wipeDirContents(authDir);
      return true;
    }
  } catch (err) {
    logWarn("Unreadable creds.json detected (%s); resetting auth dir.", err?.message || err);
    wipeDirContents(authDir);
    return true;
  }
  return false;
}

function formatWaPairingError(phoneDigits, code, text) {
  const c = String(code || "").trim();
  const t = String(text || "").trim();
  if (t === "android-pairing-code-unsupported" || (c === "400" && activeBrowserLabel === "android")) {
    return "WhatsApp does not support 8-digit pairing codes in Android Companion mode (error 400: bad-request). Scan the QR code for Android Companion, or switch Companion Mode to Standard Web for an 8-digit code.";
  }
  if (c === "429") {
    return `WhatsApp temporarily rate-limited 8-digit codes for +${phoneDigits} (error 429). Wait a few minutes or scan the QR code instead.`;
  }
  if (c === "400" || c === "401" || c === "404" || c === "406") {
    return `WhatsApp rejected +${phoneDigits} for code pairing (error ${c}${t ? `: ${t}` : ""}). Double-check the number with country code, or scan the QR code.`;
  }
  if (c || t) {
    return `WhatsApp pairing code rejected (${c ? `error ${c}` : "error"}${t ? `: ${t}` : ""}). Retry in a moment or scan the QR code.`;
  }
  return "WhatsApp closed before confirming the 8-digit code. Click Get 8-Digit Code to retry or scan the QR code.";
}

async function requestPairingCodeVerified(sock, phoneDigits) {
  if (activeBrowserLabel === "android") {
    return {
      code: "",
      ack: { ok: false, code: "400", text: "android-pairing-code-unsupported" },
    };
  }
  if (!sock?.ws?.isOpen) {
    throw new Error("WhatsApp WebSocket is not open yet.");
  }

  let settled = false;
  let resolveAck;
  const ackPromise = new Promise((resolve) => {
    resolveAck = (val) => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
  });

  const onFrame = (frame) => {
    if (!frame || frame instanceof Uint8Array || frame.tag !== "iq") return;
    const iqType = String(frame.attrs?.type || "").toLowerCase();
    if (iqType === "result") {
      resolveAck({ ok: true, kind: "result" });
      return;
    }
    if (iqType === "error") {
      const children = Array.isArray(frame.content) ? frame.content : [];
      const errNode = children.find((n) => n && n.tag === "error");
      const code = String(errNode?.attrs?.code || frame.attrs?.code || "").trim();
      const text = String(errNode?.attrs?.text || "").trim();
      resolveAck({ ok: false, code, text });
    }
  };
  const onClose = () => {
    resolveAck({ ok: false, code: "closed", text: "socket closed" });
  };

  sock.ws.on("frame", onFrame);
  sock.ws.on("close", onClose);

  let code = "";
  let timer = null;
  try {
    code = String((await sock.requestPairingCode(phoneDigits)) || "").trim();
    const ack = await Promise.race([
      ackPromise,
      new Promise((resolve) => {
        timer = setTimeout(() => {
          resolve(
            sock?.ws?.isOpen
              ? { ok: true, kind: "timeout_open" }
              : { ok: false, code: "closed", text: "socket closed" }
          );
        }, 5500);
      }),
    ]);
    return { code, ack };
  } finally {
    if (timer) clearTimeout(timer);
    try { sock.ws.off("frame", onFrame); } catch {}
    try { sock.ws.off("close", onClose); } catch {}
  }
}

async function resolveGroupMeta(sock, groupJid) {
  const cached = groupMetaCache.get(groupJid);
  if (cached && Date.now() - cached.fetchedAt < 10 * 60 * 1000) {
    return cached;
  }
  try {
    const meta = await sock.groupMetadata(groupJid);
    const entry = {
      subject: String(meta?.subject || groupJid),
      announce: Boolean(meta?.announce),
      archived: isChatArchived(groupJid),
      fetchedAt: Date.now(),
    };
    groupMetaCache.set(groupJid, entry);
    scheduleSaveDirectory();
    return entry;
  } catch {
    return cached || { subject: groupJid, announce: false, archived: isChatArchived(groupJid), fetchedAt: 0 };
  }
}

async function refreshGroupsDirectory(sock) {
  try {
    const groups = await sock.groupFetchAllParticipating();
    for (const [jid, meta] of Object.entries(groups || {})) {
      const norm = jidNormalizedUser(jid) || jid;
      const prev = groupMetaCache.get(norm);
      groupMetaCache.set(norm, {
        subject: String(meta?.subject || norm),
        announce: Boolean(meta?.announce),
        archived: Boolean(prev?.archived || isChatArchived(norm)),
        fetchedAt: Date.now(),
      });
    }
    scheduleSaveDirectory();
    log("Synced %d WhatsApp groups into persistent directory.", groupMetaCache.size);
  } catch (err) {
    logWarn("Group directory sync skipped: %s", err?.message || err);
  }
}

async function syncArchivedChatsFromAppState(sock, authState, { force = false } = {}) {
  if (!sock || shuttingDown || activeSock !== sock || !hasPairedCreds(authState?.creds)) return false;
  if (typeof sock.resyncAppState !== "function" || !authState?.keys?.get || !authState?.keys?.set) return false;
  if ((archiveSnapshotSynced && !force) || archivedSyncInFlight) return false;

  archivedSyncInFlight = true;
  let prevRegularLow = null;
  let cleared = false;
  try {
    const existing = await authState.keys.get("app-state-sync-version", ["regular_low"]);
    prevRegularLow = existing?.regular_low || null;
    await authState.keys.set({ "app-state-sync-version": { regular_low: null } });
    cleared = true;

    log("🗄️ Syncing full WhatsApp archive state (regular_low snapshot)...");
    await sock.resyncAppState(["regular_low"], false);

    const after = await authState.keys.get("app-state-sync-version", ["regular_low"]);
    const afterState = after?.regular_low || null;
    if (!afterState || typeof afterState.version !== "number" || afterState.version <= 0) {
      if (prevRegularLow) {
        await authState.keys.set({ "app-state-sync-version": { regular_low: prevRegularLow } });
      }
      logWarn("Archived snapshot resync did not advance regular_low; restored previous cursor.");
      return false;
    }

    archiveSnapshotSynced = true;
    scheduleSaveDirectory();
    const archGroupNames = [];
    for (const jid of archivedChatJids) {
      if (jid.endsWith("@g.us")) {
        archGroupNames.push(groupMetaCache.get(jid)?.subject || jid);
      }
    }
    log(
      "🗄️ App-state archive sync complete: %d archived chat(s), %d archived group(s)%s",
      archivedChatJids.size,
      archGroupNames.length,
      archGroupNames.length ? ` -> ${archGroupNames.join(", ")}` : ""
    );
    return true;
  } catch (err) {
    if (cleared && prevRegularLow) {
      try {
        await authState.keys.set({ "app-state-sync-version": { regular_low: prevRegularLow } });
      } catch {}
    }
    logWarn("Archived snapshot resync failed (cursor restored): %s", err?.message || err);
    return false;
  } finally {
    archivedSyncInFlight = false;
  }
}

async function resolveLidToPhoneJid(sock, jid) {
  if (!jid || !isLidJid(jid)) return jid;
  const cached = lidToPhoneMap.get(jid);
  if (cached) return cached;
  try {
    const mappedPn = await sock.signalRepository?.lidMapping?.getPNForLID?.(jid);
    if (mappedPn && !isLidJid(mappedPn)) {
      const normPn = jidNormalizedUser(mappedPn) || mappedPn;
      lidToPhoneMap.set(jid, normPn);
      const lidDigits = String(jid).split("@")[0].split(":")[0].replace(/\D/g, "");
      if (lidDigits) lidToPhoneMap.set(lidDigits, normPn);
      return normPn;
    }
  } catch {}
  return jid;
}

function findMatchingJid(query) {
  const raw = String(query || "").trim();
  if (!raw) return null;
  if (raw.includes("@s.whatsapp.net") || raw.includes("@g.us") || raw.includes("@lid")) {
    return raw;
  }
  const digits = raw.replace(/\D/g, "");
  if (digits.length >= 10 && digits.length <= 15 && /^[\d+\s\-()]+$/.test(raw)) {
    let intl = digits;
    if (intl.length === 11 && intl.startsWith("0")) {
      intl = "234" + intl.slice(1);
    }
    return `${intl}@s.whatsapp.net`;
  }

  const targetClean = cleanAlnum(raw);
  if (!targetClean || targetClean.length < 2) return null;

  // 1. Exact alphanumeric match first
  for (const [jid, name] of contactNameByJid.entries()) {
    if (cleanAlnum(name) === targetClean) return jid;
  }
  for (const [jid, meta] of groupMetaCache.entries()) {
    if (cleanAlnum(meta.subject) === targetClean) return jid;
  }

  // 2. Prefix / containment match (only when both strings are >= 3 chars to avoid stray hits)
  if (targetClean.length >= 3) {
    for (const [jid, name] of contactNameByJid.entries()) {
      const nClean = cleanAlnum(name);
      if (nClean.length >= 3 && (nClean.startsWith(targetClean) || targetClean.startsWith(nClean))) {
        return jid;
      }
    }
    for (const [jid, meta] of groupMetaCache.entries()) {
      const sClean = cleanAlnum(meta.subject);
      if (sClean.length >= 3 && (sClean.startsWith(targetClean) || targetClean.startsWith(sClean))) {
        return jid;
      }
    }
    for (const [jid, name] of contactNameByJid.entries()) {
      const nClean = cleanAlnum(name);
      if (nClean.length >= 4 && nClean.includes(targetClean)) {
        return jid;
      }
    }
    for (const [jid, meta] of groupMetaCache.entries()) {
      const sClean = cleanAlnum(meta.subject);
      if (sClean.length >= 4 && sClean.includes(targetClean)) {
        return jid;
      }
    }
  }
  return null;
}

// --- DEFERRED READ HELPER (BLUE TICKS RIGHT BEFORE TYPING/SEND) ---
async function markReadByIds(sock, jid, msgIds) {
  if (!sock || connStatus !== "ONLINE") return 0;
  const keys = [];
  const ids = Array.isArray(msgIds) ? msgIds : (msgIds ? [msgIds] : []);
  for (const id of ids) {
    const raw = rawMessageById.get(id);
    if (raw?.key) keys.push(raw.key);
  }
  if (keys.length === 0 && jid) {
    const norm = jidNormalizedUser(jid) || jid;
    const last = lastMessageByChat.get(norm);
    if (last?.key) keys.push(last.key);
  }
  if (keys.length > 0) {
    await sock.sendPresenceUpdate("available", jid || undefined).catch(() => {});
    await sock.readMessages(keys).catch(() => {});
  }
  return keys.length;
}

// --- MULTI-SEGMENT HUMAN TYPING HELPER (INTERRUPTIBLE ON MANUAL OWNER REPLY) ---
async function sleepInterruptible(ms, shouldAbortFn) {
  let remaining = Math.max(0, Number(ms || 0));
  while (remaining > 0) {
    if (typeof shouldAbortFn === "function" && shouldAbortFn()) return false;
    const step = Math.min(remaining, 200);
    await sleep(step);
    remaining -= step;
  }
  return !(typeof shouldAbortFn === "function" && shouldAbortFn());
}

async function playTypingCadence(sock, jid, typingMs, typingSegments, shouldAbortFn = null) {
  const segs = Array.isArray(typingSegments) && typingSegments.length > 0
    ? typingSegments.map((n) => Math.max(0, Math.min(Number(n || 0), 12000)))
    : (typingMs > 0 ? [Math.min(typingMs, 16000)] : []);

  if (segs.length === 0) return true;

  await sock.sendPresenceUpdate("available", jid).catch(() => {});

  // Even index = composing duration; odd index = brief natural thinking pause
  for (let idx = 0; idx < segs.length; idx++) {
    if (typeof shouldAbortFn === "function" && shouldAbortFn()) {
      await sock.sendPresenceUpdate("paused", jid).catch(() => {});
      return false;
    }
    const dur = segs[idx];
    if (dur <= 0) continue;
    const isPause = idx % 2 === 1;
    if (isPause) {
      await sock.sendPresenceUpdate("paused", jid).catch(() => {});
      const ok = await sleepInterruptible(dur, shouldAbortFn);
      if (!ok) {
        await sock.sendPresenceUpdate("paused", jid).catch(() => {});
        return false;
      }
    } else {
      await sock.sendPresenceUpdate("composing", jid).catch(() => {});
      let remaining = dur;
      while (remaining > 0) {
        const chunk = Math.min(remaining, 5000);
        const ok = await sleepInterruptible(chunk, shouldAbortFn);
        if (!ok) {
          await sock.sendPresenceUpdate("paused", jid).catch(() => {});
          return false;
        }
        remaining -= chunk;
        if (remaining > 0 && activeSock === sock && connStatus === "ONLINE") {
          await sock.sendPresenceUpdate("composing", jid).catch(() => {});
        }
      }
    }
  }

  await sock.sendPresenceUpdate("paused", jid).catch(() => {});
  const ok = await sleepInterruptible(150, shouldAbortFn);
  return ok;
}

// --- LOCAL HTTP CONTROL SERVER ---
function readJsonBody(req) {
  return new Promise((resolve, reject) => {
    const chunks = [];
    let total = 0;
    req.on("data", (c) => {
      total += c.length;
      if (total > 8 * 1024 * 1024) {
        reject(new Error("Payload too large"));
        req.destroy();
        return;
      }
      chunks.push(c);
    });
    req.on("end", () => {
      try {
        const raw = Buffer.concat(chunks).toString("utf8").trim();
        resolve(raw ? JSON.parse(raw) : {});
      } catch (e) {
        reject(e);
      }
    });
    req.on("error", reject);
  });
}

function sendJson(res, status, obj) {
  res.writeHead(status, { "Content-Type": "application/json", Connection: "close" });
  res.end(JSON.stringify(obj));
}

function startControlServer() {
  if (httpServer) return;
  httpServer = http.createServer(async (req, res) => {
    try {
      if (BRIDGE_SECRET) {
        const provided = String(req.headers["x-udo-secret"] || "").trim();
        if (provided !== BRIDGE_SECRET) {
          return sendJson(res, 401, { ok: false, error: "unauthorized" });
        }
      }

      const urlObj = new URL(req.url || "/", `http://127.0.0.1:${WORKER_PORT}`);
      const pathname = urlObj.pathname;

      if (req.method === "GET" && pathname === "/status") {
        const wsOpen = Boolean(activeSock?.ws?.isOpen === true && activeSock?.ws?.socket?.readyState === 1);
        return sendJson(res, 200, {
          ok: true,
          status: connStatus,
          connected: connStatus === "ONLINE" && wsOpen,
          phone: ownPhoneStr,
          user_jid: activeSock?.user?.id || "",
          companion_mode: activeBrowserLabel,
          configured_companion_mode: readCompanionMode(),
          creds_platform: activeSock?.authState?.creds?.platform || "",
          pairing_code: pairingCodeStr,
          pairing_phone: pairingPhoneStr,
          pairing_error: pairingErrorStr,
          pairing_issued_at: pairingIssuedAt,
          qr_file: fs.existsSync(QR_FILE) ? QR_FILE : "",
          contacts_count: contactNameByJid.size,
          groups_count: groupMetaCache.size,
          reconnect_attempts: reconnectAttempts,
          offline_sync_done: offlineSyncDone,
          offline_batches_requested: offlineBatchesRequested,
          status_stanzas_acked: statusStanzasAcked,
          native_status_handler: nativeStatusHandlerActive,
          status_stanzas_received: statusStanzasReceived,
          last_inbound_at: lastInboundAtMs,
          status_saver_enabled: statusConfig.enabled,
          status_stealth_mode: statusConfig.stealth_mode,
        });
      }

      if (req.method === "POST" && pathname === "/status-config") {
        const body = await readJsonBody(req);
        const saved = saveStatusConfig(body);
        log(
          "Updated status saver config: enabled=%s, stealth=%s, watch=%d",
          saved.enabled,
          saved.stealth_mode,
          saved.watch_contacts.length
        );
        return sendJson(res, 200, { ok: true, config: saved });
      }

      if (req.method === "POST" && pathname === "/status-mark-seen") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const msgId = String(body.msg_id || "").trim();
        const participant = String(body.participant || body.sender_jid || "").trim();
        if (!msgId || !participant) {
          return sendJson(res, 400, { ok: false, error: "missing_msg_id_or_participant" });
        }
        const remoteJid =
          String(body.remote_jid || "").trim() ||
          statusRemoteJidById.get(msgId) ||
          "status@broadcast";
        try {
          await activeSock.readMessages([
            {
              remoteJid,
              id: msgId,
              participant,
              fromMe: false,
            },
          ]);
          log("Status manually marked seen (%s, remote=%s, participant=%s)", msgId, remoteJid, participant);
          return sendJson(res, 200, { ok: true, msg_id: msgId, remote_jid: remoteJid });
        } catch (err) {
          return sendJson(res, 500, { ok: false, error: err?.message || String(err) });
        }
      }

      if (req.method === "POST" && pathname === "/companion-mode") {
        const body = await readJsonBody(req);
        const mode = writeCompanionMode(body.mode);
        log("Updated companion_mode preference to %s (takes effect on fresh re-pair).", mode);
        return sendJson(res, 200, { ok: true, companion_mode: mode });
      }

      if (req.method === "GET" && pathname === "/chats") {
        const contacts = Array.from(contactNameByJid.entries()).map(([jid, name]) => ({
          jid,
          name,
          is_group: false,
          phone: jidToPhone(jid),
        }));
        const groups = Array.from(groupMetaCache.entries()).map(([jid, meta]) => ({
          jid,
          name: meta.subject,
          is_group: true,
          announce: meta.announce,
          archived: Boolean(meta.archived || isChatArchived(jid)),
        }));
        return sendJson(res, 200, { ok: true, contacts, groups });
      }

      if (req.method === "GET" && pathname === "/resolve-jid") {
        const q = urlObj.searchParams.get("query") || "";
        const jid = findMatchingJid(q);
        let name = "";
        if (jid) {
          const norm = jidNormalizedUser(jid) || jid;
          if (jid.endsWith("@g.us")) {
            name = groupMetaCache.get(jid)?.subject || groupMetaCache.get(norm)?.subject || "";
          } else {
            name = contactNameByJid.get(norm) || contactNameByJid.get(jid) || "";
          }
        }
        return sendJson(res, 200, { ok: Boolean(jid), jid: jid || "", name: name || "" });
      }

      if (req.method === "GET" && pathname === "/typing") {
        const jid = urlObj.searchParams.get("jid") || "";
        const norm = jid ? (jidNormalizedUser(jid) || jid) : "";
        const st = typingStateByChat.get(norm);
        const fresh = Boolean(st && st.typing && Date.now() - st.updatedAt < 12000);
        return sendJson(res, 200, { ok: true, is_typing: fresh, participant: st?.participant || "" });
      }

      if (req.method === "POST" && pathname === "/read") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const ids = Array.isArray(body.msg_ids) ? body.msg_ids : (body.msg_id ? [body.msg_id] : []);
        const readCount = await markReadByIds(activeSock, body.jid || undefined, ids);
        if (readCount > 0) scheduleIdleUnavailable(activeSock);
        return sendJson(res, 200, { ok: true, read_count: readCount });
      }

      if (req.method === "POST" && pathname === "/presence") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const type = String(body.type || "available");
        const jid = body.jid || undefined;
        await activeSock.sendPresenceUpdate(type, jid).catch(() => {});
        if (type !== "unavailable") scheduleIdleUnavailable(activeSock);
        return sendJson(res, 200, { ok: true });
      }

      if (req.method === "POST" && pathname === "/send-text") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const jid = body.jid ? (jidNormalizedUser(body.jid) || body.jid) : "";
        const text = String(body.text || "").trim();
        const typingMs = Math.max(0, Math.min(Number(body.typing_ms || 0), 20000));
        const typingSegments = Array.isArray(body.typing_segments) ? body.typing_segments : null;
        const replyToId = String(body.reply_to_id || "").trim();
        const readMsgIds = Array.isArray(body.read_msg_ids) ? body.read_msg_ids : [];
        const readJid = body.read_jid ? (jidNormalizedUser(body.read_jid) || body.read_jid) : jid;
        const extraJids = Array.isArray(body.extra_jids) ? body.extra_jids : [];
        const abortAfterMs = Number(body.abort_if_owner_replied_after_ms || 0);
        if (!jid || !text) {
          return sendJson(res, 400, { ok: false, error: "jid and text required" });
        }

        const checkOwnerReplied = () =>
          abortAfterMs > 0 && hasManualOwnerReplySince(jid, abortAfterMs, [readJid, ...extraJids]);

        if (checkOwnerReplied()) {
          return sendJson(res, 200, { ok: false, aborted: "owner_replied" });
        }

        // Send blue ticks right as we begin typing (never prematurely during AI think time)
        if (readMsgIds.length > 0) {
          await markReadByIds(activeSock, readJid, readMsgIds);
        }

        const completedTyping = await playTypingCadence(
          activeSock,
          jid,
          typingMs,
          typingSegments,
          checkOwnerReplied
        );
        if (!completedTyping || checkOwnerReplied()) {
          await activeSock.sendPresenceUpdate("paused", jid).catch(() => {});
          return sendJson(res, 200, { ok: false, aborted: "owner_replied" });
        }

        const sendOpts = {};
        let quoteSource = "";
        const expectedQuoteText = String(body.expected_quote_text || "").trim();
        const requireQuote = Boolean(body.require_quote);
        if (replyToId || requireQuote) {
          const qCheck = verifyQuotedMessage(replyToId, jid, [readJid, ...extraJids], expectedQuoteText, requireQuote);
          if (!qCheck.ok) {
            log(`Quote guard blocked /send-text (${qCheck.reason}) for ${jid} replyToId=${replyToId}`);
            return sendJson(res, 200, { ok: false, aborted: qCheck.reason, quoted_attached: false });
          }
          if (qCheck.quoted) {
            sendOpts.quoted = qCheck.quoted;
            quoteSource = qCheck.source || "ram";
          }
        }

        trackPendingBotSend([jid, readJid, ...extraJids], text);
        const sent = await sendWithPreservedQuoteMentions(activeSock, jid, { text }, sendOpts);
        trackSentId(sent?.key?.id);
        if (sent?.key?.id) cacheRawMessage(sent);
        scheduleIdleUnavailable(activeSock);
        return sendJson(res, 200, {
          ok: true,
          id: sent?.key?.id || "",
          quoted_attached: Boolean(sendOpts.quoted),
          quote_source: quoteSource,
        });
      }

      if (req.method === "POST" && pathname === "/delete-message") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const jid = body.jid ? (jidNormalizedUser(body.jid) || body.jid) : "";
        const msgId = String(body.msg_id || "").trim();
        if (!jid || !msgId) {
          return sendJson(res, 400, { ok: false, error: "jid and msg_id required" });
        }
        try {
          const cached = rawMessageById.get(msgId);
          const key = cached?.key
            ? { ...cached.key, remoteJid: jid, fromMe: true, id: msgId }
            : { remoteJid: jid, fromMe: true, id: msgId };
          await activeSock.sendMessage(jid, { delete: key });
          log(`🗑️ [Delete] Revoked bot message ${msgId} in ${jid}`);
          return sendJson(res, 200, { ok: true, id: msgId, jid });
        } catch (err) {
          const msg = String(err?.message || err || "delete_failed");
          log(`Delete failed for ${msgId} in ${jid}: ${msg}`);
          return sendJson(res, 500, { ok: false, error: msg });
        }
      }

      if (req.method === "POST" && pathname === "/edit-message") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const jid = body.jid ? (jidNormalizedUser(body.jid) || body.jid) : "";
        const msgId = String(body.msg_id || "").trim();
        const text = String(body.text || "").trim();
        if (!jid || !msgId || !text) {
          return sendJson(res, 400, { ok: false, error: "jid, msg_id, and text required" });
        }
        try {
          const cached = rawMessageById.get(msgId);
          const key = cached?.key
            ? { ...cached.key, remoteJid: jid, fromMe: true, id: msgId }
            : { remoteJid: jid, fromMe: true, id: msgId };
          trackPendingBotSend([jid], text);
          const edited = await activeSock.sendMessage(jid, { text, edit: key });
          trackSentId(edited?.key?.id);
          trackSentId(msgId);
          log(`✏️ [Edit] Edited bot message ${msgId} in ${jid}`);
          return sendJson(res, 200, { ok: true, id: msgId, jid });
        } catch (err) {
          const msg = String(err?.message || err || "edit_failed");
          log(`Edit failed for ${msgId} in ${jid}: ${msg}`);
          return sendJson(res, 500, { ok: false, error: msg });
        }
      }

      if (req.method === "POST" && pathname === "/send-file") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const jid = body.jid ? (jidNormalizedUser(body.jid) || body.jid) : "";
        const filePath = String(body.file_path || "").trim();
        const caption = String(body.caption || "").trim();
        const asPtt = Boolean(body.as_ptt);
        const replyToId = String(body.reply_to_id || "").trim();
        const expectedQuoteText = String(body.expected_quote_text || "").trim();
        const requireQuote = Boolean(body.require_quote);
        const readMsgIds = Array.isArray(body.read_msg_ids) ? body.read_msg_ids : [];
        const readJid = body.read_jid ? (jidNormalizedUser(body.read_jid) || body.read_jid) : jid;
        const extraJids = Array.isArray(body.extra_jids) ? body.extra_jids : [];
        const abortAfterMs = Number(body.abort_if_owner_replied_after_ms || 0);

        if (!jid || !filePath || !fs.existsSync(filePath)) {
          return sendJson(res, 400, { ok: false, error: "valid jid and existing file_path required" });
        }

        const checkOwnerReplied = () =>
          abortAfterMs > 0 && hasManualOwnerReplySince(jid, abortAfterMs, [readJid, ...extraJids]);
        if (checkOwnerReplied()) {
          return sendJson(res, 200, { ok: false, aborted: "owner_replied" });
        }

        if (readMsgIds.length > 0) {
          await markReadByIds(activeSock, readJid, readMsgIds);
        }

        const buf = fs.readFileSync(filePath);
        const fileName = path.basename(filePath);
        const mimetype = guessMimeFromPath(filePath);
        const sendOpts = {};
        let quoteSource = "";
        if (replyToId || requireQuote) {
          const qCheck = verifyQuotedMessage(replyToId, jid, [readJid, ...extraJids], expectedQuoteText, requireQuote);
          if (!qCheck.ok) {
            log(`Quote guard blocked /send-file (${qCheck.reason}) for ${jid} replyToId=${replyToId}`);
            return sendJson(res, 200, { ok: false, aborted: qCheck.reason, quoted_attached: false });
          }
          if (qCheck.quoted) {
            sendOpts.quoted = qCheck.quoted;
            quoteSource = qCheck.source || "ram";
          }
        }

        let payload;
        if (asPtt || mimetype.startsWith("audio/")) {
          await activeSock.sendPresenceUpdate("recording", jid).catch(() => {});
          const okRec = await sleepInterruptible(
            Math.min(Math.max(Number(body.recording_ms || 1400), 600), 4500),
            checkOwnerReplied
          );
          await activeSock.sendPresenceUpdate("paused", jid).catch(() => {});
          if (!okRec) return sendJson(res, 200, { ok: false, aborted: "owner_replied" });
          payload = { audio: buf, mimetype, ptt: asPtt || filePath.toLowerCase().endsWith(".ogg") };
        } else if (mimetype.startsWith("image/") && !body.as_document) {
          payload = { image: buf, mimetype, caption: caption || undefined };
        } else if (mimetype.startsWith("video/") && !body.as_document) {
          payload = { video: buf, mimetype, caption: caption || undefined };
        } else {
          payload = { document: buf, mimetype, fileName, caption: caption || undefined };
        }

        if (checkOwnerReplied()) {
          return sendJson(res, 200, { ok: false, aborted: "owner_replied" });
        }

        trackPendingBotSend([jid, readJid, ...extraJids], caption || "");
        const sent = await sendWithPreservedQuoteMentions(activeSock, jid, payload, sendOpts);
        trackSentId(sent?.key?.id);
        if (sent?.key?.id) cacheRawMessage(sent);
        scheduleIdleUnavailable(activeSock);
        return sendJson(res, 200, {
          ok: true,
          id: sent?.key?.id || "",
          quoted_attached: Boolean(sendOpts.quoted),
          quote_source: quoteSource,
        });
      }

      if (req.method === "POST" && pathname === "/react") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const jid = body.jid ? (jidNormalizedUser(body.jid) || body.jid) : "";
        const emoji = String(body.emoji || "👍");
        const msgId = String(body.msg_id || "").trim();
        const readMsgIds = Array.isArray(body.read_msg_ids) ? body.read_msg_ids : [];
        const readJid = body.read_jid ? (jidNormalizedUser(body.read_jid) || body.read_jid) : jid;
        const extraJids = Array.isArray(body.extra_jids) ? body.extra_jids : [];
        const abortAfterMs = Number(body.abort_if_owner_replied_after_ms || 0);
        const raw =
          (msgId && (rawMessageById.get(msgId) || quoteStubById.get(msgId))) ||
          (jid && lastMessageByChat.get(jid));
        if (!jid || !raw?.key) {
          return sendJson(res, 400, { ok: false, error: "target message key not found" });
        }
        if (abortAfterMs > 0 && hasManualOwnerReplySince(jid, abortAfterMs, [readJid, ...extraJids])) {
          return sendJson(res, 200, { ok: false, aborted: "owner_replied" });
        }
        if (readMsgIds.length > 0) {
          await markReadByIds(activeSock, readJid, readMsgIds);
        }
        await activeSock.sendMessage(jid, { react: { text: emoji, key: raw.key } });
        scheduleIdleUnavailable(activeSock);
        return sendJson(res, 200, { ok: true, emoji });
      }

      if (req.method === "POST" && pathname === "/mark-unread") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const jid = body.jid ? (jidNormalizedUser(body.jid) || body.jid) : "";
        const msgId = String(body.msg_id || "").trim();
        const raw =
          (msgId && (rawMessageById.get(msgId) || quoteStubById.get(msgId))) ||
          (jid && lastMessageByChat.get(jid));
        if (!jid || !raw?.key) {
          return sendJson(res, 400, { ok: false, error: "chat or message not found for mark-unread" });
        }
        const lastMsgPayload = {
          key: raw.key,
          messageTimestamp: Number(raw.messageTimestamp || Math.floor(Date.now() / 1000)),
        };
        await activeSock.chatModify({ markRead: false, lastMessages: [lastMsgPayload] }, jid);
        return sendJson(res, 200, { ok: true });
      }

      if (req.method === "POST" && pathname === "/download-media") {
        const body = await readJsonBody(req);
        if (!activeSock || connStatus !== "ONLINE") {
          return sendJson(res, 503, { ok: false, error: "not_connected" });
        }
        const msgId = String(body.msg_id || "").trim();
        const expectedType = String(body.media_type || "").trim().toLowerCase();
        if (!msgId) {
          return sendJson(res, 400, { ok: false, error: "msg_id required" });
        }
        const raw = rawMessageById.get(msgId);
        if (!raw) {
          return sendJson(res, 404, { ok: false, error: "message_not_in_cache" });
        }
        const dl = await downloadMessageMediaToDisk(activeSock, raw, expectedType);
        if (!dl.ok) {
          return sendJson(res, 200, dl);
        }
        if (!dl.cached) {
          log(
            "On-demand downloaded %s (%s KB, mime=%s): %s",
            dl.media_type,
            (dl.bytes / 1024).toFixed(1),
            dl.mime || "?",
            path.basename(dl.file_path)
          );
        }
        return sendJson(res, 200, dl);
      }

      if (req.method === "POST" && pathname === "/shutdown") {
        req.resume();
        sendJson(res, 200, { ok: true });
        setTimeout(() => shutdown("Shutdown requested by Python", 0), 80);
        return;
      }

      return sendJson(res, 404, { ok: false, error: "not_found" });
    } catch (err) {
      return sendJson(res, 500, { ok: false, error: err?.message || "internal_error" });
    }
  });

  httpServer.listen(WORKER_PORT, "127.0.0.1", () => {
    log("Control bridge listening on http://127.0.0.1:%d", WORKER_PORT);
  });
}

function shutdown(reason = "Stopped", exitCode = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  connStatus = "STOPPED";
  if (idleOfflineTimer) clearTimeout(idleOfflineTimer);
  if (dirSaveTimer) clearTimeout(dirSaveTimer);
  flushPersistentQuoteStore();
  unlinkSafe(QR_FILE);
  releaseAuthLock();
  log("Shutting down (code=%d): %s", exitCode, reason);
  try {
    activeSock?.ws?.close();
  } catch {}
  try {
    httpServer?.closeAllConnections?.();
    httpServer?.close();
  } catch {}
  setTimeout(() => process.exit(exitCode), 150);
}

process.on("SIGINT", () => shutdown("SIGINT", 0));
process.on("SIGTERM", () => shutdown("SIGTERM", 0));
process.on("exit", () => releaseAuthLock());

// --- MAIN BAILEYS SOCKET ---
async function startSocket() {
  if (shuttingDown) return;
  startControlServer();
  connStatus = "STARTING";
  pairingCodeStr = "";
  pairingIssuedAt = 0;

  // Never reload a half-baked creds.json (creds.me/pairingCode set while unregistered)
  clearUnpairedAuthResidue(AUTH_DIR);

  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const version = await getCachedBaileysVersion(forceVersionRefreshNext);
  forceVersionRefreshNext = false;
  if (shuttingDown) return;

  log(
    "Starting WhatsApp socket (version=%s, pairMode=%s, registered=%s)",
    Array.isArray(version) ? version.join(".") : "default",
    activePairPhone ? `+${activePairPhone}` : "qr",
    hasPairedCreds(state.creds)
  );

  const resolvedBrowser = resolveSocketBrowser(state.creds);
  activeBrowserLabel = resolvedBrowser.mode;
  log(
    "Using WhatsApp browser mode=%s (source=%s, creds.platform=%s)",
    resolvedBrowser.mode,
    resolvedBrowser.source,
    state?.creds?.platform || "(unregistered)"
  );

  const sockConfig = {
    auth: {
      creds: state.creds,
      keys: makeCacheableSignalKeyStore(state.keys, logger),
    },
    logger,
    browser: resolvedBrowser.browser,
    printQRInTerminal: false,
    syncFullHistory: false,
    shouldSyncHistoryMessage: () => true, // Allow recent initial chunk, filtered strictly to last 48h below
    markOnlineOnConnect: false,
    generateHighQualityLinkPreview: false,
    connectTimeoutMs: 30000,
    defaultQueryTimeoutMs: 30000,
    getMessage: async (key) => {
      const cached = key?.id ? rawMessageById.get(key.id) : null;
      if (!cached?.message) return undefined;
      if (
        key?.fromMe !== undefined &&
        cached?.key?.fromMe !== undefined &&
        Boolean(cached.key.fromMe) !== Boolean(key.fromMe)
      ) {
        return undefined;
      }
      return cached.message;
    },
  };
  if (version) sockConfig.version = version;

  const sock = makeWASocket(sockConfig);

  // Wire-level watcher for withheld View Once stanzas (catches both <unavailable type="view_once"/> and view_once_unavailable_fanout)
  if (sock?.ws?.on) {
    sock.ws.on("CB:message", (node) => {
      try {
        if (!node || !Array.isArray(node.content)) return;
        const attrs = node.attrs || {};
        const msgId = String(attrs.id || "").trim();
        const rawFrom = String(attrs.from || "").trim();
        if (
          !rawFrom ||
          rawFrom === "status@broadcast" ||
          rawFrom.endsWith("@broadcast") ||
          rawFrom.endsWith("@newsletter") ||
          attrs.recipient ||
          String(attrs.category || "") === "peer"
        ) {
          return;
        }
        const unavailChild = node.content.find(
          (c) => c?.tag === "unavailable" && String(c?.attrs?.type || "").toLowerCase().includes("view_once")
        );
        if (!unavailChild) return;
        const hasDecryptable = node.content.some((c) => c?.tag === "enc" || c?.tag === "plaintext");
        if (hasDecryptable) return;

        const unavailType = String(unavailChild.attrs?.type || "view_once");
        const wireTs = Number(attrs.t || 0) || Math.floor(Date.now() / 1000);
        const rawParticipant = String(attrs.participant || "").trim();
        const senderPn = String(attrs.sender_pn || "").trim();
        const senderLid = String(attrs.sender_lid || "").trim();
        const notifyName = String(attrs.notify || "").trim();

        logWarn(
          "[ViewOnce Wire] Received <unavailable type=%s> from=%s participant=%s id=%s browser=%s",
          unavailType,
          rawFrom,
          rawParticipant || "-",
          msgId || "-",
          activeBrowserLabel
        );

        if (msgId) {
          recordViewOnceWireHint(msgId, {
            unavailType,
            from: rawFrom,
            participant: rawParticipant,
            senderPn,
            senderLid,
            notify: notifyName,
            ts: wireTs,
          });
          if (!handledViewOnceIds.has(msgId) && !viewOnceFallbackTimers.has(msgId)) {
            const timer = setTimeout(async () => {
              viewOnceFallbackTimers.delete(msgId);
              if (handledViewOnceIds.has(msgId) || shuttingDown || activeSock !== sock) return;
              const ageSec = Math.floor(Date.now() / 1000) - wireTs;
              if (ageSec > 180) return;
              markViewOnceHandled(msgId);

              const chatJid = jidNormalizedUser(rawFrom) || rawFrom;
              const isGroup = chatJid.endsWith("@g.us");
              const rawSender = isGroup
                ? (senderPn || rawParticipant || senderLid || chatJid)
                : (senderPn || senderLid || chatJid);
              const normSender = jidNormalizedUser(rawSender) || rawSender;
              const resolvedChatJid =
                !isGroup && senderPn && !isLidJid(senderPn)
                  ? (jidNormalizedUser(senderPn) || senderPn)
                  : !isGroup && isLidJid(chatJid) && lidToPhoneMap.get(chatJid)
                    ? lidToPhoneMap.get(chatJid)
                    : chatJid;

              const ownJidNow = sock?.user?.id ? (jidNormalizedUser(sock.user.id) || sock.user.id) : "";
              const ownLidNow = sock?.user?.lid ? (jidNormalizedUser(sock.user.lid) || sock.user.lid) : "";
              const myIds = chatLookupKeys([ownJidNow, ownLidNow, sock?.user?.id, sock?.user?.lid]);
              if (myIds.has(normSender)) return;

              const senderPhone = jidToPhone(
                senderPn || (!isLidJid(normSender) ? normSender : lidToPhoneMap.get(normSender) || "")
              );
              let groupMeta = isGroup ? groupMetaCache.get(chatJid) : null;
              if (isGroup && !groupMeta) {
                groupMeta = await resolveGroupMeta(sock, chatJid).catch(() => null);
              }
              const contactName = isGroup
                ? (groupMeta?.subject || chatJid)
                : (contactNameByJid.get(resolvedChatJid) || contactNameByJid.get(chatJid) || notifyName || senderPhone || chatJid);
              const senderName =
                contactNameByJid.get(normSender) ||
                contactNameByJid.get(resolvedChatJid) ||
                notifyName ||
                senderPhone ||
                "Unknown";

              logWarn(
                "[ViewOnce Wire] Fallback emitting [View Once Detected] for %s in %s (id=%s, type=%s)",
                senderName,
                contactName,
                msgId,
                unavailType
              );
              await postToPython("/inbound", {
                chat_jid: chatJid,
                resolved_chat_jid: resolvedChatJid,
                sender_jid: normSender,
                sender_phone: senderPhone,
                push_name: notifyName,
                contact: contactName,
                sender: senderName,
                is_group: isGroup,
                is_restricted_group: isGroup ? Boolean(groupMeta?.announce) : false,
                msg_id: msgId,
                timestamp_epoch: wireTs,
                text: "[View Once Detected]",
                quote_text: "",
                quoted_msg_id: "",
                quoted_media_type: "",
                location: null,
                is_reply_to_me: false,
                mentioned_bot: false,
                image_path: "",
                document_path: "",
                audio_path: "",
                video_path: "",
                media_type: "viewonce",
                media_mime: "",
                media_seconds: 0,
                media_bytes: 0,
                media_filename: "",
                media_is_animated: false,
                view_once_withheld: true,
                view_once_forwarded: false,
              }).catch(() => {});
            }, 900);
            viewOnceFallbackTimers.set(msgId, timer);
          }
        }
      } catch (cbErr) {
        logWarn("CB:message view-once watcher error: %s", cbErr?.message || cbErr);
      }
    });
  }
  activeSock = sock;

  // --- NATIVE BAILEYS 7.2+ <status> DECODER & MULTI-BATCH OFFLINE CATCH-UP ---
  // Baileys 7.2.4+ natively registers CB:status (decrypting top-level <status> stanzas for
  // personal & group statuses) AND natively drains multi-batch offline queues in socket.js.
  // Only activate the legacy plain-ack & manual offline_batch shims if running an older Baileys.
  const hasNativeStatusHandler = Boolean(
    sock.ws && typeof sock.ws.listenerCount === "function" && sock.ws.listenerCount("CB:status") > 0
  );
  nativeStatusHandlerActive = hasNativeStatusHandler;
  let sockStatusAcked = 0;

  if (hasNativeStatusHandler) {
    log("Native Baileys CB:status decoder & multi-batch offline catch-up active (personal + group statuses enabled).");
  } else if (sock.ws && typeof sock.ws.on === "function") {
    const sendPlainStatusAck = async (node) => {
      if (typeof sock.sendMessageAck === "function") {
        await sock.sendMessageAck(node);
        return;
      }
      const attrs = node?.attrs || {};
      const ackAttrs = { id: attrs.id, to: attrs.from, class: node?.tag || "status" };
      if (attrs.participant) ackAttrs.participant = attrs.participant;
      if (attrs.recipient) ackAttrs.recipient = attrs.recipient;
      if (attrs.type) ackAttrs.type = attrs.type;
      await sock.sendNode({ tag: "ack", attrs: ackAttrs });
    };
    sock.ws.on("CB:status", (node) => {
      if (shuttingDown || activeSock !== sock || !node?.attrs?.id) return;
      sockStatusAcked += 1;
      statusStanzasAcked += 1;
      if (sockStatusAcked === 1 || sockStatusAcked % 50 === 0) {
        log(
          "Acking top-level <status> stanza #%d (type=%s, offline=%s)",
          sockStatusAcked,
          node.attrs?.type || "?",
          node.attrs?.offline !== undefined ? String(node.attrs.offline) : "live"
        );
      }
      sendPlainStatusAck(node).catch((err) => {
        logWarn("Failed acking <status> stanza: %s", err?.message || err);
      });
    });
  }

  let offlineStanzas = 0;
  let sockOfflineBatches = 0;
  let sockOfflineDone = false;
  let offlineDrainTimer = null;
  offlineSyncDone = false;
  offlineBatchesRequested = 0;
  const MAX_OFFLINE_BATCH_REQS = 80;

  const stopOfflineDrain = () => {
    sockOfflineDone = true;
    if (offlineDrainTimer) {
      clearInterval(offlineDrainTimer);
      offlineDrainTimer = null;
    }
  };

  const requestNextOfflineBatch = async (reason) => {
    if (shuttingDown || activeSock !== sock || sockOfflineDone || !sock?.ws?.isOpen) return;
    if (sockOfflineBatches >= MAX_OFFLINE_BATCH_REQS) {
      logWarn("Reached max offline_batch requests (%d); stopping drain loop.", MAX_OFFLINE_BATCH_REQS);
      stopOfflineDrain();
      return;
    }
    offlineStanzas = 0;
    sockOfflineBatches += 1;
    offlineBatchesRequested = sockOfflineBatches;
    log("Requesting offline_batch #%d (%s)...", sockOfflineBatches, reason);
    try {
      await sock.sendNode({
        tag: "ib",
        attrs: {},
        content: [{ tag: "offline_batch", attrs: { count: "100" } }],
      });
    } catch (err) {
      logWarn("Failed requesting offline_batch: %s", err?.message || err);
    }
  };

  if (sock.ws) {
    if (!hasNativeStatusHandler) {
      sock.ws.on("frame", (frame) => {
        if (sockOfflineDone || shuttingDown || activeSock !== sock) return;
        if (!frame || frame instanceof Uint8Array || frame.attrs?.offline === undefined) return;
        offlineStanzas += 1;
        if (offlineStanzas >= 100) {
          void requestNextOfflineBatch("100 offline stanzas received");
        }
      });
    }

    sock.ws.on("CB:ib,,offline_preview", (node) => {
      if (shuttingDown || activeSock !== sock) return;
      const previewChild = Array.isArray(node?.content)
        ? node.content.find((c) => c?.tag === "offline_preview")
        : null;
      const attrs = previewChild?.attrs || {};
      log(
        "Offline preview received (total=%s, messages=%s, receipts=%s, notifs=%s, status=%s)",
        attrs.count ?? "?",
        attrs.message ?? "0",
        attrs.receipt ?? "0",
        attrs.notification ?? "0",
        attrs.status ?? "0"
      );
      sockOfflineDone = false;
      offlineSyncDone = false;
      offlineStanzas = 0;
      sockOfflineBatches = 0;
      offlineBatchesRequested = 0;
      if (offlineDrainTimer) {
        clearInterval(offlineDrainTimer);
        offlineDrainTimer = null;
      }
      if (!hasNativeStatusHandler) {
        // Legacy fallback only: poll every 6s if an older Baileys stalls after batch #1
        offlineDrainTimer = setInterval(() => {
          if (shuttingDown || activeSock !== sock || sockOfflineDone) {
            if (offlineDrainTimer) {
              clearInterval(offlineDrainTimer);
              offlineDrainTimer = null;
            }
            return;
          }
          void requestNextOfflineBatch("offline catch-up still pending");
        }, 6000);
      }
    });

    sock.ws.on("CB:ib,,offline", (node) => {
      if (shuttingDown || activeSock !== sock) return;
      const offChild = Array.isArray(node?.content)
        ? node.content.find((c) => c?.tag === "offline")
        : null;
      offlineSyncDone = true;
      stopOfflineDrain();
      log(
        "Offline catch-up complete (handled=%s, statuses_received=%d, fallback_batches=%d, fallback_status_acked=%d) — live messages flowing!",
        offChild?.attrs?.count ?? "?",
        statusStanzasReceived,
        sockOfflineBatches,
        sockStatusAcked
      );
    });

    sock.ws.on("CB:stream:error", (node) => {
      if (shuttingDown || activeSock !== sock) return;
      try {
        logWarn(
          "WhatsApp stream:error detail: %s",
          JSON.stringify({ attrs: node?.attrs || {}, content: node?.content || [] })
        );
      } catch {}
    });
  }

  let pairingRequested = false;
  let sawNewLogin = false;
  let credsSaveQueue = Promise.resolve();

  if (RAW_PAIR_PHONE && !activePairPhone) {
    pairingErrorStr = "Invalid WhatsApp number format. Include full country code without leading 0 (e.g. 2348012345678).";
    logWarn("Invalid RAW_PAIR_PHONE=%s", RAW_PAIR_PHONE);
  }

  async function maybeRequestPairingCode() {
    const targetPhone = activePairPhone;
    if (!targetPhone || pairingRequested || hasPairedCreds(state.creds) || shuttingDown || activeSock !== sock) return;
    pairingRequested = true;
    pairingErrorStr = "";
    try {
      // Wait briefly after QR so Noise handshake and pair-device IQ result finish flushing
      await sleep(600);
      if (shuttingDown || activeSock !== sock || !sock?.ws?.isOpen) {
        pairingRequested = false;
        return;
      }
      log("Requesting WhatsApp-verified 8-digit pairing code for +%s...", targetPhone);
      const { code, ack } = await requestPairingCodeVerified(sock, targetPhone);
      if (shuttingDown || activeSock !== sock) return;

      if (!ack?.ok) {
        const errMsg = formatWaPairingError(targetPhone, ack?.code, ack?.text);
        pairingCodeStr = "";
        pairingPhoneStr = "";
        pairingIssuedAt = 0;
        pairingErrorStr = errMsg;
        activePairPhone = "";
        logWarn("WhatsApp rejected pairing code for +%s (code=%s text=%s)", targetPhone, ack?.code, ack?.text);
        postToPython("/event", {
          type: "pairing_error",
          error: errMsg,
          code: ack?.code || "",
          phone: targetPhone,
        }).catch(() => {});
        return;
      }

      const clean = String(code || "").replace(/[^A-Za-z0-9]/g, "").toUpperCase();
      if (clean.length < 8) {
        const errMsg = "Could not generate a valid 8-digit WhatsApp code. Try again or scan the QR code.";
        pairingCodeStr = "";
        pairingPhoneStr = "";
        pairingIssuedAt = 0;
        pairingErrorStr = errMsg;
        activePairPhone = "";
        logWarn("Unexpected short pairing code from Baileys: %s", code);
        postToPython("/event", { type: "pairing_error", error: errMsg, phone: targetPhone }).catch(() => {});
        return;
      }

      const displayCode = clean.length === 8 ? `${clean.slice(0, 4)}-${clean.slice(4)}` : clean;
      pairingCodeStr = displayCode;
      pairingPhoneStr = targetPhone;
      pairingErrorStr = "";
      pairingIssuedAt = Date.now();
      log("============================================================");
      log("8-DIGIT LINKED DEVICE CODE CONFIRMED (%s) FOR +%s:  %s", ack.kind, targetPhone, displayCode);
      log("WhatsApp -> Linked Devices -> Link a Device -> Link with phone number");
      log("============================================================");
      postToPython("/event", {
        type: "pairing_code",
        code: displayCode,
        phone: targetPhone,
        ack: ack.kind,
      }).catch(() => {});
    } catch (err) {
      pairingRequested = false;
      const errMsg = `Could not request 8-digit code (${err?.message || "network error"}). Retry or scan the QR code.`;
      pairingCodeStr = "";
      pairingPhoneStr = "";
      pairingIssuedAt = 0;
      pairingErrorStr = errMsg;
      activePairPhone = "";
      logWarn("Pairing code request failed: %s", err?.message || err);
      postToPython("/event", { type: "pairing_error", error: errMsg, phone: targetPhone }).catch(() => {});
    }
  }

  sock.ev.on("creds.update", () => {
    credsSaveQueue = credsSaveQueue
      .then(() => saveCreds())
      .catch((err) => logWarn("Failed persisting WhatsApp creds: %s", err?.message || err));
  });

  // Sync contact names & chats into persistent directory
  sock.ev.on("contacts.upsert", (contacts) => {
    for (const c of contacts || []) {
      const best = c?.name || c?.verifiedName || c?.notify || "";
      if (c?.id && best) rememberContact(c.id, best, Boolean(c?.name));
    }
  });
  sock.ev.on("contacts.update", (updates) => {
    for (const c of updates || []) {
      const best = c?.name || c?.verifiedName || c?.notify || "";
      if (c?.id && best) rememberContact(c.id, best, Boolean(c?.name));
    }
  });

  sock.ev.on("chats.upsert", (chats) => {
    for (const ch of chats || []) {
      const archVal = extractArchivedFlag(ch);
      if (ch?.id && archVal !== null) setChatArchived(ch.id, archVal);
    }
  });
  sock.ev.on("chats.update", (updates) => {
    for (const ch of updates || []) {
      const archVal = extractArchivedFlag(ch);
      if (ch?.id && archVal !== null) setChatArchived(ch.id, archVal);
    }
  });

  // Filtered 48-hour silent history backfill (no auto-replies!)
  sock.ev.on("messaging-history.set", async ({ contacts, chats, messages }) => {
    try {
      for (const c of contacts || []) {
        const best = c?.name || c?.verifiedName || c?.notify || "";
        if (c?.id && best) rememberContact(c.id, best, Boolean(c?.name));
      }
      for (const ch of chats || []) {
        const archVal = extractArchivedFlag(ch);
        if (ch?.id && archVal !== null) setChatArchived(ch.id, archVal);
        if (ch?.id?.endsWith("@g.us") && ch?.name) {
          const normCh = jidNormalizedUser(ch.id) || ch.id;
          const prevCh = groupMetaCache.get(normCh);
          groupMetaCache.set(normCh, {
            subject: String(ch.name),
            announce: Boolean(prevCh?.announce),
            archived: archVal !== null ? archVal : Boolean(prevCh?.archived || isChatArchived(normCh)),
            fetchedAt: Date.now(),
          });
        } else if (ch?.id && ch?.name) {
          rememberContact(ch.id, ch.name, true);
        }
      }
      scheduleSaveDirectory();

      const cutoffEpoch = Math.floor(Date.now() / 1000) - HISTORY_HOURS * 3600;
      const items = [];
      for (const msg of messages || []) {
        const ts = Number(msg?.messageTimestamp || 0);
        if (!ts || ts < cutoffEpoch) continue;
        const rJid = msg?.key?.remoteJid;
        if (!rJid || rJid === "status@broadcast" || rJid.endsWith("@broadcast") || rJid.endsWith("@newsletter")) {
          continue;
        }
        if (isViewOnceWrapper(msg.message)) continue;
        const content = unwrapNormalMessage(msg.message);
        const text = extractTextFromContent(content);
        if (!text) continue;

        const normChat = jidNormalizedUser(rJid) || rJid;
        const isGroup = normChat.endsWith("@g.us");
        const fromMe = Boolean(msg.key.fromMe);
        const rawSender = isGroup ? (msg.key.participantAlt || msg.key.participant || normChat) : (msg.key.remoteJidAlt || normChat);
        const normSender = jidNormalizedUser(rawSender) || rawSender;
        const chatTitle = isGroup
          ? (groupMetaCache.get(normChat)?.subject || normChat)
          : (contactNameByJid.get(normChat) || msg.pushName || jidToPhone(normChat) || normChat);
        const senderTitle = fromMe
          ? "Me"
          : (contactNameByJid.get(normSender) || msg.pushName || jidToPhone(normSender) || "Unknown");

        items.push({
          chat_jid: normChat,
          contact: chatTitle,
          sender: senderTitle,
          sender_phone: jidToPhone(normSender),
          text,
          timestamp_epoch: ts,
        });
        if (items.length >= 250) break;
      }

      if (items.length > 0) {
        log("Forwarding %d recent messages (<%dh) for silent history backfill...", items.length, HISTORY_HOURS);
        await postToPython("/history-sync", { items }, 20000);
      }
    } catch (err) {
      logWarn("History backfill note: %s", err?.message || err);
    }
  });

  // Track real-time typing indicators from contacts
  sock.ev.on("presence.update", (update) => {
    try {
      const chatJid = update?.id ? (jidNormalizedUser(update.id) || update.id) : "";
      if (!chatJid) return;
      const presences = update?.presences || {};
      let isTyping = false;
      let who = "";
      for (const [pJid, pInfo] of Object.entries(presences)) {
        const st = String(pInfo?.lastKnownPresence || "").toLowerCase();
        if (st === "composing" || st === "recording") {
          isTyping = true;
          who = pJid;
          break;
        }
      }
      typingStateByChat.set(chatJid, { typing: isTyping, updatedAt: Date.now(), participant: who });
    } catch {}
  });

  // Track incoming / missed WhatsApp voice & video calls (Call Guard)
  sock.ev.on("call", async (events) => {
    if (shuttingDown || activeSock !== sock) return;
    for (const ev of events || []) {
      try {
        const callId = String(ev?.id || "").trim();
        if (!callId) continue;
        const status = String(ev?.status || "").toLowerCase();
        const prev = callStates.get(callId) || {
          from: String(ev?.from || ""),
          chatId: String(ev?.chatId || ev?.from || ""),
          isVideo: Boolean(ev?.isVideo),
          isGroup: Boolean(ev?.isGroup),
          answered: false,
          reported: false,
          offerAt: Date.now(),
        };
        if (ev?.from) prev.from = String(ev.from);
        if (ev?.chatId) prev.chatId = String(ev.chatId);
        if (ev?.isVideo) prev.isVideo = true;
        if (ev?.isGroup) prev.isGroup = true;
        if (status === "accept") {
          prev.answered = true;
        }
        callStates.set(callId, prev);
        while (callStates.size > 300) {
          const oldest = callStates.keys().next().value;
          if (!oldest) break;
          callStates.delete(oldest);
        }

        const isMissedOrRejected =
          status === "timeout" ||
          status === "reject" ||
          (status === "terminate" && !prev.answered);

        if (isMissedOrRejected && !prev.reported && !ev?.offline) {
          prev.reported = true;
          callStates.set(callId, prev);

          const rawFrom = prev.from || prev.chatId || "";
          if (!rawFrom || rawFrom === "status@broadcast") continue;
          const resolvedFrom = await resolveLidToPhoneJid(sock, rawFrom);
          const normFrom = jidNormalizedUser(resolvedFrom) || resolvedFrom;
          const callerPhone = jidToPhone(normFrom);
          const callerName =
            contactNameByJid.get(normFrom) ||
            contactNameByJid.get(rawFrom) ||
            callerPhone ||
            normFrom;
          const rawChat = prev.chatId || normFrom;
          const isGroupCall = Boolean(prev.isGroup || rawChat.endsWith("@g.us"));
          let chatName = callerName;
          if (isGroupCall) {
            const gMeta = await resolveGroupMeta(sock, rawChat);
            chatName = gMeta?.subject || rawChat;
          }
          log(
            "📞 Missed/ended %s call (%s) from %s (%s)",
            prev.isVideo ? "video" : "voice",
            status,
            callerName,
            normFrom
          );
          await postToPython("/call-event", {
            call_id: callId,
            status,
            caller_jid: normFrom,
            raw_caller_jid: rawFrom,
            caller_phone: callerPhone,
            caller_name: callerName,
            is_video: Boolean(prev.isVideo),
            is_group: isGroupCall,
            chat_jid: isGroupCall ? rawChat : normFrom,
            chat_name: chatName,
            ts_epoch: Math.floor(Date.now() / 1000),
          });
        }
      } catch (callErr) {
        logWarn("Call event note: %s", callErr?.message || callErr);
      }
    }
  });

  // Catch revokes/edits that arrive via messages.update in addition to messages.upsert
  sock.ev.on("messages.update", async (updates) => {
    if (shuttingDown || activeSock !== sock) return;
    for (const u of updates || []) {
      try {
        const upd = u?.update || {};
        const key = u?.key || {};
        if (key?.fromMe) continue;
        const msgObj = upd?.message;
        const protoMsg =
          msgObj?.protocolMessage ||
          msgObj?.editedMessage?.message?.protocolMessage ||
          (upd?.messageStubType === 1 ? { type: 0, key } : null);
        if (protoMsg) {
          await handleProtocolRevokeOrEdit(sock, protoMsg, {
            chatJid: key?.remoteJid || "",
            participant: key?.participant || "",
            fromMe: Boolean(key?.fromMe),
          });
        }
      } catch {}
    }
  });

  sock.ev.on("connection.update", async (update) => {
    if (shuttingDown || activeSock !== sock) return;
    const { connection, lastDisconnect, qr, isNewLogin } = update;

    if (isNewLogin) {
      sawNewLogin = true;
      connStatus = "RECONNECTING";
      pairingCodeStr = "";
      pairingErrorStr = "";
      pairingIssuedAt = 0;
      activePairPhone = "";
      log("WhatsApp pairing accepted on phone (isNewLogin=true). Saving credentials before reconnect...");
      postToPython("/event", { type: "pairing_accepted" }).catch(() => {});
    }

    if (qr) {
      connStatus = "NEEDS_QR";
      try {
        const tmpQr = `${QR_FILE}.tmp.${process.pid}.png`;
        await QRCode.toFile(tmpQr, qr, { type: "png", scale: 6, margin: 4, errorCorrectionLevel: "L" });
        fs.renameSync(tmpQr, QR_FILE);
      } catch {}
      if (!IS_CLOUD_ENV && process.stdout.isTTY) {
        try {
          const ascii = await QRCode.toString(qr, { type: "terminal", small: true });
          console.log("\n=== SCAN THIS WHATSAPP QR CODE (Linked Devices -> Link a Device) ===");
          console.log(ascii);
          console.log(`(Live QR also viewable at your local monitor & saved at: ${QR_FILE})\n`);
        } catch {
          log("QR code saved to %s", QR_FILE);
        }
      } else {
        log("Fresh QR code ready at %s", QR_FILE);
      }
      postToPython("/event", { type: "qr", qr_file: QR_FILE }).catch(() => {});
      if (activePairPhone && !hasPairedCreds(state.creds) && !pairingRequested) {
        maybeRequestPairingCode().catch(() => {});
      }
    }

    if (connection === "open") {
      everOpened = true;
      reconnectAttempts = 0;
      connStatus = "ONLINE";
      socketOnlineSinceMs = Date.now();
      pairingCodeStr = "";
      pairingPhoneStr = "";
      pairingErrorStr = "";
      pairingIssuedAt = 0;
      activePairPhone = "";
      ownPhoneStr = jidToPhone(sock.user?.id || "");
      unlinkSafe(QR_FILE);
      await credsSaveQueue;
      backupAuthCreds();
      log("ONLINE as %s (%s). Auth backup saved.", ownPhoneStr || "WhatsApp", sock.user?.id || "");
      refreshGroupsDirectory(sock)
        .catch(() => {})
        .finally(() => {
          syncArchivedChatsFromAppState(sock, state).catch(() => {});
        });
      postToPython("/event", { type: "online", phone: ownPhoneStr, user_jid: sock.user?.id || "" }).catch(() => {});
    }

    if (connection === "close") {
      stopOfflineDrain();
      const statusCode = lastDisconnect?.error?.output?.statusCode;
      const errMsg = lastDisconnect?.error?.message || "Connection closed";

      await credsSaveQueue;

      if (statusCode === DisconnectReason.loggedOut) {
        connStatus = "DISCONNECTED";
        pairingCodeStr = "";
        pairingIssuedAt = 0;
        activePairPhone = "";
        logWarn("Logged out from WhatsApp (401). Clearing baileys_auth and signaling failover (code 42).");
        wipeDirContents(AUTH_DIR);
        postToPython("/event", { type: "logged_out", message: errMsg }).catch(() => {});
        shutdown("Logged out (401)", 42);
        return;
      }

      // Auto-invalidate WA version cache on 405 / handshake rejection
      if (statusCode === 405 || /connection failure/i.test(errMsg)) {
        logWarn("Protocol/version mismatch detected (code=%s). Refreshing WA Web version cache...", statusCode);
        forceVersionRefreshNext = true;
      }

      const isRestartRequired = statusCode === DisconnectReason.restartRequired || statusCode === 515;
      if (isRestartRequired) {
        connStatus = "RECONNECTING";
        log("Socket closed with 515 restartRequired. Creds flushed; reconnecting in 700ms...");
        postToPython("/event", { type: "reconnecting", attempt: 0, message: "Completing pairing handshake..." }).catch(() => {});
        setTimeout(() => {
          startSocket().catch((e) => logWarn("Reconnect error: %s", e?.message || e));
        }, 700);
        return;
      }

      const isQrTimeout = statusCode === DisconnectReason.timedOut || statusCode === 408;
      if (!everOpened && !sawNewLogin && !hasPairedCreds(state.creds)) {
        // Clear unpaired residue (creds.me/pairingCode) so reconnect never triggers 401
        clearUnpairedAuthResidue(AUTH_DIR);
        if (activePairPhone || pairingCodeStr) {
          pairingErrorStr = "Previous 8-digit code expired before it was entered. Click Get 8-Digit Code to generate a fresh one.";
          activePairPhone = "";
          pairingCodeStr = "";
          pairingPhoneStr = "";
          pairingIssuedAt = 0;
        }
      }

      if (isQrTimeout && IS_CLOUD_ENV && !everOpened) {
        reconnectAttempts = 0;
        connStatus = "RECONNECTING";
        log("QR/pairing window timed out (408). Refreshing clean QR session in 5s...");
        setTimeout(() => {
          startSocket().catch((e) => logWarn("Reconnect error: %s", e?.message || e));
        }, 5000);
        return;
      }

      reconnectAttempts += 1;

      if (reconnectAttempts > MAX_RECONNECTS) {
        connStatus = "OFFLINE";
        logWarn("Max reconnects (%d) exceeded (%s). Signaling failover (code 42).", MAX_RECONNECTS, errMsg);
        postToPython("/event", { type: "fatal_disconnect", message: errMsg }).catch(() => {});
        shutdown("Max reconnects reached", 42);
        return;
      }

      connStatus = "RECONNECTING";
      const baseDelay = Math.min(60000, Math.pow(2, reconnectAttempts) * 1800);
      const jitter = Math.floor(Math.random() * 1200);
      const backoffMs = baseDelay + jitter;
      logWarn(
        "Socket closed (code=%s: %s). Reconnecting in %dms (attempt %d/%d)...",
        statusCode,
        errMsg,
        backoffMs,
        reconnectAttempts,
        MAX_RECONNECTS
      );
      postToPython("/event", { type: "reconnecting", attempt: reconnectAttempts, message: errMsg }).catch(() => {});
      setTimeout(() => {
        startSocket().catch((e) => logWarn("Reconnect error: %s", e?.message || e));
      }, backoffMs);
    }
  });

  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (shuttingDown || !Array.isArray(messages)) return;
    if (type !== "notify" && type !== "append") return;

    const ownJid = sock.user?.id ? jidNormalizedUser(sock.user.id) : "";
    const rawOwnLid = sock.user?.lid || sock.authState?.creds?.me?.lid || "";
    const ownLid = rawOwnLid ? jidNormalizedUser(rawOwnLid) : "";
    const nowSec = Math.floor(Date.now() / 1000);
    const offlineBackfillItems = [];

    for (const msg of messages) {
      try {
        const rawMsgId = String(msg?.key?.id || "").trim();
        const wireHint = rawMsgId ? viewOnceWireHints.get(rawMsgId) : null;
        const stubParam0 = Array.isArray(msg?.messageStubParameters) ? String(msg.messageStubParameters[0] || "") : "";
        const isStubViewOnce = !msg?.message && (
          Boolean(msg?.key?.isViewOnce) ||
          Boolean(wireHint) ||
          stubParam0.toLowerCase().includes("view_once")
        );
        if ((!msg?.message && !isStubViewOnce) || !msg?.key?.remoteJid) continue;
        const ignoredCompanion = msg?.message ? getIgnoredCompanionAssociation(msg.message) : null;
        if (ignoredCompanion) {
          log(
            "Skipping WhatsApp companion media (type=%s, parent=%s, fromMe=%s) in %s",
            String(ignoredCompanion.associationType),
            String(ignoredCompanion.parentMessageKey?.id || "none"),
            Boolean(msg.key.fromMe),
            msg.key.remoteJid
          );
          if (rawMsgId) markViewOnceHandled(rawMsgId);
          continue;
        }
        const remoteJid = msg.key.remoteJid;
        const statusInfo = classifyStatusMessage(msg);
        if (statusInfo.isStatus) {
          if (statusInfo.kind === "personal" || statusInfo.kind === "group") {
            statusStanzasReceived += 1;
            if (statusConfig.enabled && msg?.message && !msg?.key?.fromMe) {
              await handleStatusBroadcastMessage(sock, msg, type, nowSec, statusInfo.kind);
            }
          }
          if (rawMsgId) markViewOnceHandled(rawMsgId);
          continue;
        }
        if (remoteJid.endsWith("@broadcast") || remoteJid.endsWith("@newsletter")) {
          if (rawMsgId) markViewOnceHandled(rawMsgId);
          continue;
        }
        const statusMention = msg?.message ? extractStatusMentionNotice(msg.message) : null;
        if (statusMention) {
          log(
            "Status mention notice in %s (statusId=%s, group=%s) — skipping chat pipeline.",
            remoteJid,
            statusMention.statusId || "?",
            Boolean(statusMention.isGroupMention)
          );
          if (rawMsgId) markViewOnceHandled(rawMsgId);
          continue;
        }
        if (msg.key.id && sentMessageIds.has(msg.key.id)) continue;

        const msgTs = Number(msg.messageTimestamp || nowSec);
        const fromMe = Boolean(msg.key.fromMe);
        const chatJid = jidNormalizedUser(remoteJid) || remoteJid;
        const isGroup = chatJid.endsWith("@g.us");

        if (isStubViewOnce && type !== "notify") {
          if (rawMsgId) markViewOnceHandled(rawMsgId);
          continue;
        }

        // Offline caught-up incoming messages ('append') or stale backlog bursts (>15m old):
        // cache them & backfill silently into chat history without firing stale auto-replies!
        // Exception: a brand-new DM sent <= 60s ago during a brief deploy/reconnect blip still gets answered
        // (Python's persistent id:{msg_id} dedup guarantees already-answered DMs are never replied to twice).
        const isFreshDmCatchup = type === "append" && !fromMe && !isGroup && msgTs > 0 && msgTs >= nowSec - 60;
        const isStaleNotify = type === "notify" && !fromMe && msgTs > 0 && msgTs < nowSec - 900;
        if ((type === "append" && !fromMe && !isFreshDmCatchup) || isStaleNotify) {
          cacheRawMessage(msg);
          if (!isViewOnceWrapper(msg.message) && msgTs >= nowSec - HISTORY_HOURS * 3600) {
            const content = unwrapNormalMessage(msg.message);
            const txt = extractTextFromContent(content);
            if (txt) {
              const rawSender = isGroup ? (msg.key.participantAlt || msg.key.participant || chatJid) : (msg.key.remoteJidAlt || chatJid);
              const resolvedSender = await resolveLidToPhoneJid(sock, rawSender);
              const normSender = jidNormalizedUser(resolvedSender) || resolvedSender;
              const pushName = String(msg.pushName || "").trim();
              if (pushName) rememberContact(normSender, pushName, false);
              const chatTitle = isGroup
                ? ((await resolveGroupMeta(sock, chatJid)).subject || chatJid)
                : (contactNameByJid.get(normSender) || contactNameByJid.get(chatJid) || pushName || jidToPhone(normSender) || chatJid);
              const senderTitle = contactNameByJid.get(normSender) || pushName || jidToPhone(normSender) || "Unknown";
              offlineBackfillItems.push({
                chat_jid: chatJid,
                contact: chatTitle,
                sender: senderTitle,
                sender_phone: jidToPhone(normSender),
                text: txt,
                timestamp_epoch: msgTs,
              });
            }
          }
          continue;
        }

        // For "append" fromMe events, ONLY process fresh live echoes from the owner's primary phone
        if (type === "append" && fromMe) {
          if (!socketOnlineSinceMs || Date.now() - socketOnlineSinceMs < 4000) continue;
          if (msgTs < nowSec - 25) continue;
        }

        // --- OWNER MANUAL REPLY / SELF-CHAT LOCATION & COMMAND DETECTION ---
        if (fromMe) {
          if (isStubViewOnce) {
            if (rawMsgId) markViewOnceHandled(rawMsgId);
            logWarn("Detected withheld fromMe View Once stub in %s (msgId=%s).", chatJid, rawMsgId);
            continue;
          }
          const content = unwrapNormalMessage(msg.message);
          if (
            content.protocolMessage ||
            content.reactionMessage ||
            (content.senderKeyDistributionMessage && Object.keys(content).length === 1)
          ) {
            continue;
          }

          let resolvedChatJid = chatJid;
          if (!isGroup) {
            const alt = msg.key.remoteJidAlt || msg.message?.deviceSentMessage?.destinationJid || chatJid;
            const resolved = await resolveLidToPhoneJid(sock, alt);
            const normRes = jidNormalizedUser(resolved) || resolved;
            if (isLidJid(chatJid) && !isLidJid(normRes)) {
              resolvedChatJid = normRes;
            }
          }

          const outText = extractTextFromContent(content);
          const outLoc = extractLocationFromContent(content);
          const hasMedia = Boolean(
            content.imageMessage || content.videoMessage || content.audioMessage ||
            content.documentMessage || content.stickerMessage || outLoc || isViewOnceWrapper(msg.message)
          );
          if (!outText && !hasMedia) continue;

          // Ignore our own bot's outgoing send (race-safe check before trackSentId completes)
          if (isMatchingRecentBotSend([chatJid, resolvedChatJid], outText)) {
            trackSentId(msg.key.id);
            continue;
          }

          const isSelfChat = Boolean(
            !isGroup && (
              (ownJid && (areJidsSameUser(chatJid, ownJid) || areJidsSameUser(resolvedChatJid, ownJid))) ||
              (ownLid && (areJidsSameUser(chatJid, ownLid) || areJidsSameUser(resolvedChatJid, ownLid)))
            )
          );

          if (isSelfChat) {
            if (outLoc) {
              log("Owner shared WhatsApp %slocation pin in self-chat (%s, %s).", outLoc.is_live ? "live " : "", Number(outLoc.lat || 0).toFixed(5), Number(outLoc.lon || 0).toFixed(5));
              await postToPython("/owner-location", {
                ...outLoc,
                chat_jid: chatJid,
                resolved_chat_jid: resolvedChatJid,
                msg_id: msg.key.id || "",
                source: "whatsapp_pin",
              });
            } else if (
              outText &&
              (outText.toLowerCase().startsWith("udo ") ||
                /^\/(?:research|deepresearch)\b/i.test(outText.trim()) ||
                /^(?:ai\s+news|google\s+ai\s+news|send\s+ai\s+news|ai\s+news\s+brief)\b/i.test(outText.trim()) ||
                /^(?:token\s+(?:report|usage|pdf)|tokens\s+pdf|send\s+token\s+pdf)\b/i.test(outText.trim()))
            ) {
              await postToPython("/owner-command", {
                chat_jid: chatJid,
                resolved_chat_jid: resolvedChatJid,
                text: outText,
                msg_id: msg.key.id || "",
              });
            }
            continue;
          }

          // Owner replied manually on their phone in a DM or Group -> immediately pause bot for this chat!
          recordManualOwnerReply([chatJid, resolvedChatJid], Date.now());
          await sock.sendPresenceUpdate("paused", chatJid).catch(() => {});
          cacheRawMessage(msg);

          let outContactName = "";
          if (isGroup) {
            const gMeta = await resolveGroupMeta(sock, chatJid);
            outContactName = gMeta.subject || chatJid;
          } else {
            outContactName =
              contactNameByJid.get(resolvedChatJid) ||
              contactNameByJid.get(chatJid) ||
              jidToPhone(resolvedChatJid) ||
              chatJid;
          }

          // Extract full quote context & resolve @LID mentions in owner's manual reply
          let ownerText = outText || "";
          let ownerQuoteText = "";
          const outCtx = extractContextInfo(content);
          if (outCtx) {
            if (Array.isArray(outCtx.mentionedJid) && ownerText) {
              ownerText = resolveMentionsInTextSync(sock, ownerText, outCtx, ownJid, ownLid);
            }
            if (outCtx.quotedMessage) {
              const qInner = unwrapNormalMessage(outCtx.quotedMessage);
              const qTxt =
                extractTextFromContent(qInner) ||
                (isViewOnceWrapper(outCtx.quotedMessage)
                  ? "[View Once]"
                  : qInner.imageMessage
                    ? "[Image]"
                    : qInner.audioMessage
                      ? "[Voice Note]"
                      : qInner.videoMessage
                        ? "[Video]"
                        : qInner.documentMessage
                          ? "[Document]"
                          : "");
              const qPartRaw = outCtx.participant || "";
              const qPartResolved = qPartRaw ? await resolveLidToPhoneJid(sock, qPartRaw) : "";
              if (
                (ownJid && qPartResolved && areJidsSameUser(qPartResolved, ownJid)) ||
                (ownLid && qPartRaw && areJidsSameUser(qPartRaw, ownLid))
              ) {
                ownerQuoteText = qTxt ? `You|${qTxt}` : "You";
              } else if (qTxt) {
                const qAuthor =
                  contactNameByJid.get(jidNormalizedUser(qPartResolved) || qPartResolved) ||
                  jidToPhone(qPartResolved) ||
                  outContactName;
                ownerQuoteText = `${qAuthor}|${qTxt}`;
              }
            }
          }

          // Identify owner media type thoroughly (photos, voice notes, documents, locations, videos, stickers, view-once)
          let ownerMediaType = "";
          let ownerMediaSeconds = 0;
          let ownerMediaFilename = "";
          let downloadKind = "";
          let ownerVoParsed = null;
          if (isViewOnceWrapper(msg.message)) {
            ownerMediaType = "viewonce";
            ownerVoParsed = unwrapViewOnceContainer(msg.message);
            const voInnerType = ownerVoParsed?.mediaType || "";
            const voInnerMsg = ownerVoParsed?.innerMsg || {};
            const voCap = String(voInnerMsg.imageMessage?.caption || voInnerMsg.videoMessage?.caption || "").trim();
            if (voCap && !ownerText) ownerText = voCap;
            if (voInnerType === "audio") {
              ownerMediaSeconds = Number(voInnerMsg.audioMessage?.seconds || 0);
              if (ownerMediaSeconds <= MAX_AUDIO_SECONDS) downloadKind = "audio";
            } else if (voInnerType === "video") {
              const voVidObj = voInnerMsg.videoMessage || voInnerMsg.ptvMessage || {};
              ownerMediaSeconds = Number(voVidObj.seconds || 0);
              const voBytes = Number(voVidObj.fileLength?.low ?? voVidObj.fileLength ?? 0);
              if (ownerMediaSeconds <= MAX_VIDEO_SECONDS && voBytes <= MAX_VIDEO_BYTES) downloadKind = "video";
            } else if (voInnerType === "image") {
              downloadKind = "image";
            }
          } else if (content.imageMessage) {
            ownerMediaType = "image";
            downloadKind = "image";
          } else if (content.audioMessage) {
            ownerMediaType = "audio";
            ownerMediaSeconds = Number(content.audioMessage.seconds || 0);
            if (ownerMediaSeconds <= MAX_AUDIO_SECONDS) {
              downloadKind = "audio";
            }
          } else if (content.documentMessage) {
            ownerMediaType = "document";
            ownerMediaFilename = sanitizeFilename(
              content.documentMessage.fileName ||
                `owner_doc_${Date.now()}${guessExtFromMime(content.documentMessage.mimetype, ".pdf")}`
            );
            downloadKind = "document";
          } else if (content.videoMessage) {
            ownerMediaType = "video";
            ownerMediaSeconds = Number(content.videoMessage.seconds || 0);
            const ownerVideoBytes = Number(content.videoMessage.fileLength?.low ?? content.videoMessage.fileLength ?? 0);
            if (!isGroup && ownerMediaSeconds <= MAX_VIDEO_SECONDS && ownerVideoBytes <= MAX_VIDEO_BYTES) {
              downloadKind = "video";
            }
          } else if (content.stickerMessage) {
            ownerMediaType = "sticker";
            if (!isGroup) {
              downloadKind = "sticker";
            }
          } else if (outLoc) {
            ownerMediaType = "location";
          }

          let displayOut = ownerText;
          if (ownerMediaType === "image") {
            displayOut = ownerText ? `[Photo Sent by You] ${ownerText}` : "[Photo Sent by You]";
          } else if (ownerMediaType === "audio") {
            displayOut = ownerMediaSeconds > 0 ? `[Voice Note Sent by You (${ownerMediaSeconds}s)]` : "[Voice Note Sent by You]";
          } else if (ownerMediaType === "document") {
            displayOut = ownerText
              ? `[Document Sent by You: ${ownerMediaFilename}] ${ownerText}`
              : `[Document Sent by You: ${ownerMediaFilename}]`;
          } else if (ownerMediaType === "video") {
            displayOut = ownerText ? `[Video Sent by You] ${ownerText}` : "[Video Sent by You]";
          } else if (ownerMediaType === "sticker") {
            displayOut = "[Sticker Sent by You]";
          } else if (ownerMediaType === "location") {
            const locLabel = [outLoc?.name, outLoc?.address].filter(Boolean).join(" - ");
            displayOut = locLabel ? `[Location Shared: ${locLabel}]` : "[Location Shared]";
          } else if (ownerMediaType === "viewonce") {
            const voKind = ownerVoParsed?.mediaType || "media";
            displayOut = ownerText
              ? `[View Once Sent by You: ${voKind}] ${ownerText}`
              : `[View Once Sent by You: ${voKind}]`;
          }
          displayOut = displayOut || "[Media]";

          log("Detected manual owner reply in %s (%s) — suppressing bot double-reply & recording.", outContactName, ownerMediaType || "text");
          await postToPython("/owner-reply", {
            chat_jid: chatJid,
            resolved_chat_jid: resolvedChatJid,
            contact: outContactName,
            text: displayOut,
            caption: ownerText,
            quote: ownerQuoteText,
            media_type: ownerMediaType,
            media_seconds: ownerMediaSeconds,
            media_filename: ownerMediaFilename,
            media_pending: Boolean(downloadKind),
            is_group: isGroup,
            msg_id: msg.key.id || "",
            timestamp_epoch: msgTs,
          });

          // Asynchronously download owner's outgoing photo / sticker / video / voice note / document / view-once so Python analyzes & records it!
          if (downloadKind) {
            (async () => {
              try {
                let dl = { ok: false, file_path: "", bytes: 0, is_animated: false };
                if (ownerMediaType === "viewonce") {
                  if (rawMsgId) markViewOnceHandled(rawMsgId);
                  const voRes = await handleViewOnce(sock, msg);
                  if (voRes?.filePath) {
                    dl = {
                      ok: true,
                      file_path: voRes.filePath,
                      bytes: voRes.buffer?.length || 0,
                      is_animated: false,
                    };
                  }
                } else {
                  dl = await downloadMessageMediaToDisk(sock, msg, downloadKind);
                }
                if (dl.ok && dl.file_path) {
                  log(
                    "Downloaded owner outgoing %s%s (%s KB) in %s: %s",
                    ownerMediaType === "viewonce" ? "view-once " : "",
                    downloadKind,
                    ((dl.bytes || 0) / 1024).toFixed(1),
                    outContactName,
                    path.basename(dl.file_path)
                  );
                  await postToPython("/owner-reply", {
                    chat_jid: chatJid,
                    resolved_chat_jid: resolvedChatJid,
                    contact: outContactName,
                    text: displayOut,
                    caption: ownerText,
                    quote: ownerQuoteText,
                    media_type: ownerMediaType,
                    media_seconds: ownerMediaSeconds,
                    media_filename: ownerMediaFilename,
                    media_is_animated: Boolean(dl.is_animated),
                    media_followup: true,
                    image_path: (downloadKind === "image" || downloadKind === "sticker") ? dl.file_path : "",
                    audio_path: downloadKind === "audio" ? dl.file_path : "",
                    video_path: downloadKind === "video" ? dl.file_path : "",
                    document_path: downloadKind === "document" ? dl.file_path : "",
                    is_group: isGroup,
                    msg_id: msg.key.id || "",
                    timestamp_epoch: msgTs,
                  });
                } else {
                  await postToPython("/owner-reply", {
                    chat_jid: chatJid,
                    resolved_chat_jid: resolvedChatJid,
                    contact: outContactName,
                    media_followup: true,
                    is_group: isGroup,
                    timestamp_epoch: msgTs,
                  });
                }
              } catch (err) {
                logWarn("Owner outgoing %s download skipped: %s", downloadKind, err?.message || err);
                await postToPython("/owner-reply", {
                  chat_jid: chatJid,
                  resolved_chat_jid: resolvedChatJid,
                  contact: outContactName,
                  media_followup: true,
                  is_group: isGroup,
                  timestamp_epoch: msgTs,
                }).catch(() => {});
              }
            })();
          }
          continue;
        }

        if (type !== "notify" && !isFreshDmCatchup) continue;

        cacheRawMessage(msg);

        let senderJid = isGroup
          ? msg.key.participantAlt || msg.key.participant || chatJid
          : msg.key.remoteJidAlt || chatJid;
        senderJid = await resolveLidToPhoneJid(sock, senderJid);
        const normSenderJid = jidNormalizedUser(senderJid) || senderJid;

        let resolvedChatJid = chatJid;
        if (!isGroup && isLidJid(chatJid) && !isLidJid(normSenderJid)) {
          resolvedChatJid = normSenderJid;
        }

        const senderPhone = jidToPhone(normSenderJid);
        const pushName = String(msg.pushName || "").trim();
        if (pushName) {
          rememberContact(normSenderJid, pushName, false);
          if (!isGroup) rememberContact(chatJid, pushName, false);
        }

        let contactName = "";
        let isRestrictedGroup = false;
        let isArchivedGroup = false;
        if (isGroup) {
          const gMeta = await resolveGroupMeta(sock, chatJid);
          contactName = gMeta.subject || chatJid;
          isRestrictedGroup = Boolean(gMeta.announce);
          isArchivedGroup = Boolean(gMeta.archived || isChatArchived(chatJid) || isChatArchived(resolvedChatJid));
        } else {
          contactName =
            contactNameByJid.get(normSenderJid) ||
            contactNameByJid.get(chatJid) ||
            pushName ||
            senderPhone ||
            chatJid;
        }
        const senderName =
          contactNameByJid.get(normSenderJid) ||
          pushName ||
          senderPhone ||
          "Unknown";

        let text = "";
        let imagePath = "";
        let documentPath = "";
        let audioPath = "";
        let videoPath = "";
        let mediaType = "";
        let mediaMime = "";
        let mediaSeconds = 0;
        let mediaBytes = 0;
        let mediaFilename = "";
        let mediaIsAnimated = false;
        let quoteText = "";
        let quotedMsgId = "";
        let quotedMediaType = "";
        let locationInfo = null;
        let isReplyToMe = false;
        let mentionedBot = false;

        // View Once detection (forwards opened media to owner self-chat & passes file path to Python for Admin delivery)
        let viewOnceForwarded = false;
        let viewOnceWithheld = false;
        let viewOnceInnerType = "";
        let viewOnceCaption = "";
        let viewOnceFilePath = "";
        let viewOncePtt = false;
        const isDecryptedViewOnce = Boolean(msg?.message && isViewOnceWrapper(msg.message));
        if (isDecryptedViewOnce || isStubViewOnce) {
          if (rawMsgId) {
            if (isStubViewOnce && (handledViewOnceIds.has(rawMsgId) || extractedViewOnceIds.has(rawMsgId))) {
              continue;
            }
            if (isDecryptedViewOnce && extractedViewOnceIds.has(rawMsgId)) {
              log("Skipping duplicate View Once media payload (msgId=%s) in %s.", rawMsgId, contactName);
              continue;
            }
            markViewOnceHandled(rawMsgId);
          }
          mediaType = "viewonce";
          text = "[View Once Detected]";
          if (isStubViewOnce) {
            viewOnceWithheld = true;
            logWarn(
              "Detected withheld View Once stub from %s in %s (msgId=%s, key.isViewOnce=%s, wireHint=%s, browser=%s) — WhatsApp withheld media from linked device.",
              senderName,
              contactName,
              rawMsgId || "-",
              Boolean(msg?.key?.isViewOnce),
              Boolean(wireHint),
              activeBrowserLabel
            );
          } else {
            if (rawMsgId) markViewOnceExtracted(rawMsgId);
            log(
              "Detected View Once media payload from %s in %s (msgId=%s, browser=%s) — extracting & forwarding...",
              senderName,
              contactName,
              rawMsgId || "-",
              activeBrowserLabel
            );
            try {
              const viewOnceResult = await handleViewOnce(sock, msg);
              if (viewOnceResult) {
                viewOnceInnerType = viewOnceResult.mediaType || "";
                viewOnceCaption = viewOnceResult.caption || "";
                viewOnceFilePath = viewOnceResult.filePath || "";
                viewOncePtt = Boolean(viewOnceResult.ptt);
                mediaMime = viewOnceResult.mimetype || mediaMime;
                mediaBytes = viewOnceResult.buffer?.length || mediaBytes;
                const srcLabel = isGroup ? `${senderName} in ${contactName}` : senderName;
                const selfTargetRaw = ownJid || sock.user?.id || "";
                const selfJid = selfTargetRaw ? (jidNormalizedUser(selfTargetRaw) || selfTargetRaw) : "";
                if (selfJid) {
                  try {
                    const payload = { [viewOnceResult.mediaType]: viewOnceResult.buffer };
                    if (viewOnceResult.mediaType === "audio") {
                      payload.mimetype = viewOnceResult.mimetype || "audio/ogg; codecs=opus";
                      payload.ptt = Boolean(viewOnceResult.ptt);
                    } else {
                      payload.caption = viewOnceResult.caption
                        ? `view once (${srcLabel}): ${viewOnceResult.caption}`
                        : `opened view once (${srcLabel})`;
                    }
                    trackPendingBotSend([selfJid], payload.caption || "");
                    const sentVo = await sock.sendMessage(selfJid, payload);
                    if (sentVo?.key?.id) {
                      trackSentId(sentVo.key.id);
                      cacheRawMessage(sentVo);
                    }
                    log(
                      "Forwarded opened view-once (%s) from %s to self (%s)",
                      viewOnceResult.mediaType,
                      srcLabel,
                      path.basename(viewOnceResult.filePath)
                    );
                  } catch (selfErr) {
                    logWarn("View-once self-chat backup send failed (Admin delivery still proceeding): %s", selfErr?.message || selfErr);
                  }
                }
                if (viewOnceFilePath || selfJid) {
                  viewOnceForwarded = true;
                  text = viewOnceCaption
                    ? `[View Once Forwarded: ${viewOnceInnerType || "media"}] ${viewOnceCaption}`
                    : `[View Once Forwarded: ${viewOnceInnerType || "media"}]`;
                }
              } else if (rawMsgId) {
                extractedViewOnceIds.delete(rawMsgId);
              }
            } catch (voErr) {
              if (rawMsgId && !viewOnceForwarded) extractedViewOnceIds.delete(rawMsgId);
              logWarn("View-once extract/forward failed: %s", voErr?.stack || voErr?.message || voErr);
            }
          }
        } else {
          const content = unwrapNormalMessage(msg.message);
          const inlineProto =
            content.protocolMessage ||
            content.editedMessage?.message?.protocolMessage ||
            null;
          if (inlineProto) {
            await handleProtocolRevokeOrEdit(sock, inlineProto, {
              chatJid,
              resolvedChatJid,
              contactName,
              senderName,
              isRestrictedGroup,
              participant: normSenderJid,
              fromMe: Boolean(msg?.key?.fromMe),
            });
            continue;
          }
          if (
            content.reactionMessage ||
            (content.senderKeyDistributionMessage && Object.keys(content).length === 1)
          ) {
            continue;
          }

          text = extractTextFromContent(content);
          locationInfo = extractLocationFromContent(content);
          if (locationInfo && !text) {
            const locLabel = [locationInfo.name, locationInfo.address].filter(Boolean).join(" - ");
            text = locLabel ? `[Location Shared: ${locLabel}]` : "[Location Shared]";
          }

          const ctx = extractContextInfo(content);
          if (ctx) {
            if (ctx.stanzaId) {
              quotedMsgId = String(ctx.stanzaId).trim();
            }
            if (ctx.quotedMessage) {
              const qInner = unwrapNormalMessage(ctx.quotedMessage);
              if (isViewOnceWrapper(ctx.quotedMessage)) quotedMediaType = "viewonce";
              else if (qInner.videoMessage) quotedMediaType = "video";
              else if (qInner.audioMessage) quotedMediaType = "audio";
              else if (qInner.imageMessage) quotedMediaType = "image";
              else if (qInner.documentMessage) quotedMediaType = "document";
              const qDocName = qInner.documentMessage
                ? String(qInner.documentMessage.fileName || qInner.documentMessage.title || "PDF").trim()
                : "";
              const qRawTxt = extractTextFromContent(qInner);
              const qTxt = qInner.documentMessage
                ? (qRawTxt ? `[Document: ${qDocName}] ${qRawTxt}` : `[Document: ${qDocName}]`)
                : (
                    qRawTxt ||
                    (quotedMediaType === "viewonce"
                      ? "[View Once Detected]"
                      : quotedMediaType === "video"
                        ? "[Video Attached]"
                        : qInner.imageMessage
                          ? "[Image]"
                          : qInner.audioMessage
                            ? "[Voice Note]"
                            : "")
                  );
              const qPartRaw = ctx.participant || "";
              const qPartResolved = await resolveLidToPhoneJid(sock, qPartRaw);
              if (
                (ownJid && qPartResolved && areJidsSameUser(qPartResolved, ownJid)) ||
                (ownLid && qPartRaw && areJidsSameUser(qPartRaw, ownLid))
              ) {
                isReplyToMe = true;
                quoteText = qTxt ? `You|${qTxt}` : "You (Quote Fallback)";
              } else if (qTxt) {
                const qAuthor = contactNameByJid.get(jidNormalizedUser(qPartResolved) || qPartResolved) || jidToPhone(qPartResolved) || "Someone";
                quoteText = `${qAuthor}|${qTxt}`;
              }
            }

            if (Array.isArray(ctx.mentionedJid)) {
              for (const mJid of ctx.mentionedJid) {
                if (
                  (ownJid && areJidsSameUser(mJid, ownJid)) ||
                  (ownLid && areJidsSameUser(mJid, ownLid))
                ) {
                  mentionedBot = true;
                  break;
                }
              }
              if (text) {
                text = resolveMentionsInTextSync(sock, text, ctx, ownJid, ownLid);
              }
            }
          }

          const tsTag = new Date().toISOString().replace(/[-:T.Z]/g, "").slice(0, 14);
          const idTag = sanitizeFilename(msg.key.id || String(Date.now()), "msg").slice(-10);

          if (content.stickerMessage) {
            mediaType = "sticker";
            mediaMime = String(content.stickerMessage.mimetype || "image/webp");
            mediaBytes = Number(content.stickerMessage.fileLength?.low ?? content.stickerMessage.fileLength ?? 0);
            mediaIsAnimated = Boolean(content.stickerMessage.isAnimated);
            if (!isGroup) {
              try {
                const dl = await downloadMessageMediaToDisk(sock, msg, "sticker");
                if (dl.ok && dl.file_path) {
                  imagePath = dl.file_path;
                  mediaBytes = dl.bytes || mediaBytes;
                  log(
                    "Downloaded DM %s sticker (%s KB): %s",
                    mediaIsAnimated ? "animated" : "static",
                    (dl.bytes / 1024).toFixed(1),
                    path.basename(imagePath)
                  );
                }
              } catch (err) {
                logWarn("Sticker download skipped: %s", err?.message || err);
              }
            }
            text = text || "[Sticker]";
          } else if (content.videoMessage) {
            mediaType = "video";
            mediaMime = String(content.videoMessage.mimetype || "video/mp4");
            mediaSeconds = Number(content.videoMessage.seconds || 0);
            mediaBytes = Number(content.videoMessage.fileLength?.low ?? content.videoMessage.fileLength ?? 0);
            mediaIsAnimated = Boolean(content.videoMessage.gifPlayback);
            if (!isGroup) {
              if (mediaSeconds > MAX_VIDEO_SECONDS) {
                log("Skipping DM video download (%ds > %ds limit).", mediaSeconds, MAX_VIDEO_SECONDS);
              } else if (mediaBytes > MAX_VIDEO_BYTES) {
                log("Skipping DM video download (%s MB > %s MB limit).", (mediaBytes / (1024 * 1024)).toFixed(1), (MAX_VIDEO_BYTES / (1024 * 1024)).toFixed(1));
              } else {
                try {
                  const dl = await downloadMessageMediaToDisk(sock, msg, "video");
                  if (dl.ok && dl.file_path) {
                    videoPath = dl.file_path;
                    mediaBytes = dl.bytes || mediaBytes;
                    log(
                      "Downloaded DM %s (%ds, %s MB): %s",
                      mediaIsAnimated ? "GIF video" : "video",
                      mediaSeconds,
                      ((dl.bytes || 0) / (1024 * 1024)).toFixed(2),
                      path.basename(videoPath)
                    );
                  }
                } catch (err) {
                  logWarn("Video download skipped: %s", err?.message || err);
                }
              }
            }
            text = text ? `[Video Attached] ${text}` : "[Video Attached]";
          } else if (content.audioMessage) {
            mediaType = "audio";
            mediaMime = String(content.audioMessage.mimetype || "audio/ogg");
            mediaSeconds = Number(content.audioMessage.seconds || 0);
            mediaBytes = Number(content.audioMessage.fileLength?.low ?? content.audioMessage.fileLength ?? 0);
            if (!isGroup) {
              if (mediaSeconds > MAX_AUDIO_SECONDS) {
                log("Skipping DM audio download (%ds > %ds limit).", mediaSeconds, MAX_AUDIO_SECONDS);
              } else {
                try {
                  const dl = await downloadMessageMediaToDisk(sock, msg, "audio");
                  if (dl.ok && dl.file_path) {
                    audioPath = dl.file_path;
                    mediaBytes = dl.bytes || mediaBytes;
                    log("Downloaded DM audio (%s KB, mime=%s): %s", (dl.bytes / 1024).toFixed(1), dl.mime || "audio/ogg", path.basename(audioPath));
                  }
                } catch (err) {
                  logWarn("Audio download skipped: %s", err?.message || err);
                }
              }
            }
            text = text || "[Voice Note]";
          } else if (content.imageMessage) {
            mediaType = "image";
            mediaMime = String(content.imageMessage.mimetype || "image/jpeg");
            mediaBytes = Number(content.imageMessage.fileLength?.low ?? content.imageMessage.fileLength ?? 0);
            if (!isGroup) {
              try {
                const dl = await downloadMessageMediaToDisk(sock, msg, "image");
                if (dl.ok && dl.file_path) {
                  imagePath = dl.file_path;
                  mediaBytes = dl.bytes || mediaBytes;
                }
              } catch (err) {
                logWarn("Image download skipped: %s", err?.message || err);
              }
            }
            text = text ? `[Image Attached] ${text}` : "[Image Attached]";
          } else if (content.documentMessage) {
            const origName = sanitizeFilename(content.documentMessage.fileName || `doc_${tsTag}_${idTag}${guessExtFromMime(content.documentMessage.mimetype, ".pdf")}`);
            mediaType = "document";
            mediaMime = String(content.documentMessage.mimetype || "application/octet-stream");
            mediaBytes = Number(content.documentMessage.fileLength?.low ?? content.documentMessage.fileLength ?? 0);
            mediaFilename = origName;
            if (!isGroup) {
              try {
                const dl = await downloadMessageMediaToDisk(sock, msg, "document");
                if (dl.ok && dl.file_path) {
                  documentPath = dl.file_path;
                  mediaBytes = dl.bytes || mediaBytes;
                }
              } catch (err) {
                logWarn("Document download skipped: %s", err?.message || err);
              }
            }
            text = text ? `[Document Attached: ${origName}] ${text}` : `[Document Attached: ${origName}]`;
          }
        }

        if (!text && !imagePath && !documentPath && !audioPath && !videoPath && !locationInfo && !mediaType) continue;

        typingStateByChat.set(chatJid, { typing: false, updatedAt: Date.now(), participant: "" });
        lastInboundAtMs = Date.now();

        if (msg?.key?.id) {
          cacheInboundForGuard({
            id: msg.key.id,
            chatJid,
            resolvedChatJid,
            contactName,
            senderName,
            isGroup,
            isRestrictedGroup,
            text,
            mediaType: viewOnceInnerType || mediaType || "",
            filePath: viewOnceFilePath || imagePath || audioPath || videoPath || documentPath || "",
            mediaMime,
            mediaPtt: Boolean(viewOncePtt || (mediaType === "audio")),
            ts: msgTs,
          });
        }

        await postToPython("/inbound", {
          chat_jid: chatJid,
          resolved_chat_jid: resolvedChatJid,
          sender_jid: normSenderJid,
          sender_phone: senderPhone,
          push_name: pushName,
          contact: contactName,
          sender: senderName,
          is_group: isGroup,
          is_restricted_group: isRestrictedGroup,
          is_archived_group: isArchivedGroup,
          msg_id: msg.key.id || "",
          timestamp_epoch: msgTs,
          text,
          quote_text: quoteText,
          quoted_msg_id: quotedMsgId,
          quoted_media_type: quotedMediaType,
          location: locationInfo,
          is_reply_to_me: isReplyToMe,
          mentioned_bot: mentionedBot,
          image_path: imagePath,
          document_path: documentPath,
          audio_path: audioPath,
          video_path: videoPath,
          media_type: mediaType,
          media_mime: mediaMime,
          media_seconds: mediaSeconds,
          media_bytes: mediaBytes,
          media_filename: mediaFilename,
          media_is_animated: mediaIsAnimated,
          view_once_forwarded: viewOnceForwarded,
          view_once_withheld: viewOnceWithheld,
          view_once_inner_type: viewOnceInnerType,
          view_once_caption: viewOnceCaption,
          view_once_file_path: viewOnceFilePath,
          view_once_ptt: viewOncePtt,
        });
      } catch (err) {
        logWarn("Inbound error: %s", err?.message || err);
      }
    }

    if (offlineBackfillItems.length > 0) {
      log("Silently synced %d offline caught-up message(s) to history (no stale auto-replies).", offlineBackfillItems.length);
      await postToPython("/history-sync", { items: offlineBackfillItems.slice(0, 200) }, 20000);
    }
  });
}

acquireAuthLock();
loadPersistentDirectory();
loadPersistentQuoteStore();
startSocket().catch((err) => {
  logWarn("Fatal startup error: %s", err?.message || err);
  shutdown("Fatal startup error", 42);
});
