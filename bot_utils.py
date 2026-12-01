import re

# The Heavy Duty JS Scraper to extract Quote, Time, Sender Name
SCRAPER_SCRIPT = r"""
    var bubble = arguments[0];
    var result = {quote: "", reply: "", sender_in_bubble: "", time: ""};

    var rmBtn = bubble.querySelector('div.read-more-button, [role="button"][aria-label*="Read more"]');
    if (rmBtn) {
        try { rmBtn.click(); } catch(e) {}
    }

    var copyable = bubble.querySelector('.copyable-text');
    if (copyable) {
        var metadata = copyable.getAttribute('data-pre-plain-text');
        if (metadata) {
            var parts = metadata.split(']');
            if (parts.length > 1) { result.time = parts[0].replace('[', '').trim(); }
        }
    }

    var quoteNode = bubble.querySelector('[aria-label*="uoted"]'); 
    if (quoteNode) { result.quote = quoteNode.innerText.replace(/[\r\n]+/g, "|"); }

    var clone = bubble.cloneNode(true);
    var quoteInClone = clone.querySelector('[aria-label*="uoted"]');
    if (quoteInClone) { quoteInClone.remove(); }

    var metas = clone.querySelectorAll('div[data-testid="msg-meta"], div[data-testid="reaction-bubble"], span[data-testid="tail-in"], span[data-testid="tail-out"]');
    metas.forEach(e => e.remove());

    var potentialName = clone.querySelector('span[style*="color"]');
    if (potentialName) {
         result.sender_in_bubble = potentialName.innerText;
         potentialName.remove();
    } else {
        var possibleHeaders = clone.querySelectorAll('span[dir="auto"]');
        for (var i = 0; i < possibleHeaders.length; i++) {
            var txt = possibleHeaders[i].innerText;
            if (txt.length < 30 && !/\d{1,2}:\d{2}/.test(txt) && !/^[0-9+\-*\/().\s]+$/.test(txt)) { 
                result.sender_in_bubble = txt;
                possibleHeaders[i].remove(); 
                break; 
            }
        }
    }

    // --- AUDIO/VOICE NOTE DETECTION ---
    var audio = clone.querySelector('[data-icon*="audio"], [data-testid*="audio"], [data-icon*="ptt"], [data-testid*="ptt"]');
    if (audio) { result.reply = "[Voice Note]"; return result; }

    // --- ROBUST STICKER DETECTION ---
    // Matches standard img stickers and new sticker containers (canvas removed to prevent matching audio waveforms)
    var sticker = clone.querySelector('img[src*="sticker"], img[alt*="Sticker"], span[data-icon="sticker"], [data-testid*="sticker"]');
    if (sticker) { result.reply = "[Sticker]"; return result; }

    var videoIcon = clone.querySelector('span[data-icon="video-play"]');
    if (videoIcon) { result.reply = "[Video Attached]"; return result; }

    var docThumb = clone.querySelector('[data-testid="document-thumb"]');
    if (docThumb) { 
        var docTitle = docThumb.getAttribute("title") || "Document";
        docTitle = docTitle.replace(/^View "/, "").replace(/"$/, "");
        result.reply = "[Document Attached: " + docTitle + "]"; 
        return result; 
    }

    // Matches standard images that are not stickers
    var image = clone.querySelector('img[src^="blob:"]');
    if (image && !sticker) {
        result.reply = "[Image Attached]"; 
        return result;
    }

    function getDeepText(node) {
        if (!node) return "";
        if (node.nodeType === Node.TEXT_NODE) return node.textContent;
        if (node.nodeName === "IMG") { 
            var alt = node.getAttribute("alt");
            return alt ? alt : ""; 
        } 
        var text = "";
        for (var child of node.childNodes) { text += getDeepText(child) + " "; }
        return text;
    }

    var copyableClone = clone.querySelector('div.copyable-text');
    var finalText = "";

    if (copyableClone) {
        var selectable = copyableClone.querySelector('span.selectable-text');
        if (selectable) { finalText = getDeepText(selectable); } 
        else { finalText = getDeepText(copyableClone); }
    } else { finalText = getDeepText(clone); }

    finalText = finalText.replace(/\s+/g, ' ').trim();
    if (result.sender_in_bubble && finalText.startsWith(result.sender_in_bubble)) {
        finalText = finalText.replace(result.sender_in_bubble, "").trim();
    }

    if (finalText === "" && result.sender_in_bubble && result.reply !== "[Sticker]" && result.reply !== "[Video Attached]") {
        finalText = result.sender_in_bubble;
        result.sender_in_bubble = "Unknown"; 
    }

    result.reply = finalText;
    return result;
"""

# Ultra-fast Batch JS Scraper: scrapes an entire list of message bubbles in ONE remote round-trip
BATCH_SCRAPER_SCRIPT = r"""
    var bubbles = arguments[0];
    var results = [];

    function getDeepText(node) {
        if (!node) return "";
        if (node.nodeType === Node.TEXT_NODE) return node.textContent;
        if (node.nodeName === "IMG") return node.getAttribute("alt") || "";
        var text = "";
        for (var child of node.childNodes) { text += getDeepText(child) + " "; }
        return text;
    }

    for (var b = 0; b < bubbles.length; b++) {
        var bubble = bubbles[b];
        var item = {
            id: "",
            is_outgoing: false,
            time: "",
            quote: "",
            reply: "",
            sender: "Unknown",
            clean_data: {quote: "", reply: "", sender_in_bubble: "", time: ""}
        };

        if (!bubble) {
            results.push(item);
            continue;
        }

        item.id = bubble.getAttribute("data-testid") || "";
        if (bubble.querySelector('span[data-testid="tail-out"]') ||
            bubble.classList.contains('message-out') ||
            (bubble.closest && bubble.closest('div.message-out')) ||
            bubble.querySelector('span[data-testid="msg-check"], span[data-testid="msg-dblcheck"], span[data-testid="msg-dblcheck-ack"], [data-icon="msg-check"], [data-icon="msg-dblcheck"], [data-icon="msg-dblcheck-ack"]')) {
            item.is_outgoing = true;
        }

        // Auto click read-more client side instantly
        var rmBtn = bubble.querySelector('div.read-more-button, [role="button"][aria-label*="Read more"]');
        if (rmBtn) {
            try { rmBtn.click(); } catch(e) {}
        }

        var copyable = bubble.querySelector('.copyable-text');
        var metadata = copyable ? copyable.getAttribute('data-pre-plain-text') : bubble.getAttribute('data-pre-plain-text');
        if (metadata) {
            var parts = metadata.split('] ');
            if (parts.length > 1) {
                item.sender = parts[1].split(':', 1)[0].trim();
                item.time = parts[0].replace('[', '').trim();
            } else {
                var pBracket = metadata.split(']');
                if (pBracket.length > 1) item.time = pBracket[0].replace('[', '').trim();
            }
        }

        if (item.sender.indexOf('~') !== -1) {
            var sParts = item.sender.split('~');
            item.sender = sParts[sParts.length - 1].trim();
        }

        if (item.sender.toLowerCase() === "you" || item.sender.toLowerCase() === "me") {
            item.is_outgoing = true;
        }

        // Pushname fallback in DOM
        if (item.sender === "Unknown" || item.sender.startsWith("+") || /^[0-9+\-()\s]+$/.test(item.sender)) {
            var spans = bubble.querySelectorAll("span");
            for (var s = 0; s < spans.length; s++) {
                var stxt = spans[s].innerText || "";
                if (stxt.startsWith("~")) {
                    var pn = stxt.replace("~", "").trim();
                    if (pn) { item.sender = pn; break; }
                }
            }
        }

        var quoteNode = bubble.querySelector('[aria-label*="uoted"]');
        if (quoteNode) {
            item.quote = quoteNode.innerText.replace(/[\r\n]+/g, "|");
        }

        var clone = bubble.cloneNode(true);
        var quoteInClone = clone.querySelector('[aria-label*="uoted"]');
        if (quoteInClone) quoteInClone.remove();

        var metas = clone.querySelectorAll('div[data-testid="msg-meta"], div[data-testid="reaction-bubble"], span[data-testid="tail-in"], span[data-testid="tail-out"]');
        metas.forEach(function(e) { e.remove(); });

        var potentialName = clone.querySelector('span[style*="color"]');
        var sender_in_bubble = "";
        if (potentialName) {
            sender_in_bubble = potentialName.innerText.trim();
            potentialName.remove();
        } else {
            var possibleHeaders = clone.querySelectorAll('span[dir="auto"]');
            for (var i = 0; i < possibleHeaders.length; i++) {
                var txt = possibleHeaders[i].innerText;
                if (txt.length < 30 && !/\d{1,2}:\d{2}/.test(txt) && !/^[0-9+\-*\/().\s]+$/.test(txt)) {
                    sender_in_bubble = txt;
                    possibleHeaders[i].remove();
                    break;
                }
            }
        }

        if (item.sender === "Unknown" && sender_in_bubble && !/^\d{1,2}:\d{2}/.test(sender_in_bubble)) {
            item.sender = sender_in_bubble;
        }

        var audio = clone.querySelector('[data-icon*="audio"], [data-testid*="audio"], [data-icon*="ptt"], [data-testid*="ptt"]');
        if (audio) {
            item.reply = "[Voice Note]";
        } else {
            var sticker = clone.querySelector('img[src*="sticker"], img[alt*="Sticker"], span[data-icon="sticker"], [data-testid*="sticker"]');
            if (sticker) {
                item.reply = "[Sticker]";
            } else {
                var videoIcon = clone.querySelector('span[data-icon="video-play"]');
                if (videoIcon) {
                    item.reply = "[Video Attached]";
                } else {
                    var docThumb = clone.querySelector('[data-testid="document-thumb"]');
                    if (docThumb) {
                        var docTitle = docThumb.getAttribute("title") || "Document";
                        docTitle = docTitle.replace(/^View "/, "").replace(/"$/, "");
                        item.reply = "[Document Attached: " + docTitle + "]";
                    } else {
                        var image = clone.querySelector('img[src^="blob:"]');
                        if (image) {
                            item.reply = "[Image Attached]";
                        }
                    }
                }
            }
        }

        if (!item.reply) {
            var copyableClone = clone.querySelector('div.copyable-text');
            var finalText = "";
            if (copyableClone) {
                var selectable = copyableClone.querySelector('span.selectable-text');
                finalText = selectable ? getDeepText(selectable) : getDeepText(copyableClone);
            } else {
                finalText = getDeepText(clone);
            }
            finalText = finalText.replace(/\s+/g, ' ').trim();
            if (sender_in_bubble && finalText.startsWith(sender_in_bubble)) {
                finalText = finalText.replace(sender_in_bubble, "").trim();
            }
            if (finalText === "" && sender_in_bubble && item.reply !== "[Sticker]" && item.reply !== "[Video Attached]") {
                finalText = sender_in_bubble;
            }
            item.reply = finalText;
        }

        item.clean_data = {
            quote: item.quote,
            reply: item.reply,
            sender_in_bubble: sender_in_bubble,
            time: item.time
        };
        results.push(item);
    }
    return results;
"""


def sanitize_message(text):
    """
    Cleans up WhatsApp system messages and formatting.
    """
    if not text: return ""
    text = re.sub(r'\s+', ' ', text).strip()

    if "wds-ic-view-once" in text or "view once message" in text: return "[View Once Detected]"

    # FIX: Don't aggressively replace text if it just contains video keywords.
    # Only return [Video Attached] if the text is mostly empty or system noise.
    if ("video-pip" in text or "media-play" in text or "msg-video" in text) and len(text) < 20:
        return "[Video Attached]"

    if "Sticker with no label" in text or "Sticker with" in text: return "[Sticker]"
    if "audio-play" in text or "ptt-status" in text: return "[Voice Note]"
    text = text.replace("tail-in", "").replace("tail-out", "")
    text = re.sub(r'media-cancel@\d+@~?', '', text)
    text = re.sub(r'\d{1,2}:\d{2}\s?[APap][Mm].*?$', '', text)
    return text.strip()

def resolve_contact_name(target_name):
    """
    Resolves contact aliases (e.g. 'Daddy' -> 'Dad', 'Mummy' -> 'Lovely Mum')
    using known contact logs in chat_logs/ and common familial aliases.
    """
    import os
    if not target_name:
        return target_name

    clean = target_name.strip()
    clean_lower = clean.lower()

    # Common familial aliases
    if clean_lower in ["daddy", "dad", "father", "papa", "pops"]:
        for f in ["Dad", "Daddy", "Father"]:
            if os.path.exists(os.path.join("chat_logs", f"{f}.txt")):
                return f
        return "Dad"

    if clean_lower in ["mummy", "mum", "mom", "mother", "mama"]:
        for f in ["Lovely Mum", "Mum", "Mom", "Mummy"]:
            if os.path.exists(os.path.join("chat_logs", f"{f}.txt")):
                return f
        return "Lovely Mum"

    # Match against existing chat_logs/ files
    try:
        if os.path.exists("chat_logs"):
            logs = [os.path.splitext(f)[0] for f in os.listdir("chat_logs") if f.endswith(".txt")]
            for l in logs:
                if l.lower() == clean_lower:
                    return l
            clean_alnum = ''.join(c for c in clean_lower if c.isalnum())
            for l in logs:
                log_alnum = ''.join(c for c in l.lower() if c.isalnum())
                if clean_alnum == log_alnum:
                    return l
    except Exception:
        pass

    return clean
