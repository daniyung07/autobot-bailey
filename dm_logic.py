import os
import re
import time
import random
import threading
try:
    import pyperclip
except ImportError:
    pyperclip = None
try:
    from selenium.webdriver.common.keys import Keys
    from selenium.webdriver.common.by import By
    from selenium.webdriver.common.action_chains import ActionChains
except ImportError:
    Keys = None
    By = None
    ActionChains = None
from config import Config
from alarm_system import trigger_custom_alarm
from admin_notifier import AdminNotifier
from personalities import (
    is_exact_location_request,
    is_unknown_sender,
    is_external_link_action_request,
    is_financial_or_payment_request,
)


def calculate_typing_delay(text):
    if not text: return 0.0
    word_count = len(text.split())
    if word_count == 0: word_count = 1

    if word_count > 30:
        return random.uniform(8.0, 15.0)

    wpm = Config.TYPING_WPM
    typing_seconds = (word_count / wpm) * 60
    variance = random.uniform(0.9, 1.1)

    return max(1.2, min(typing_seconds * variance, 8.0))


def _extract_balanced_tag(text: str, tag_name: str):
    """Safely extracts [TAG: ...] even when content contains brackets like [09:51:10] or [Sticker]."""
    if not text:
        return None, None
    m = re.search(rf"\[{re.escape(tag_name)}\s*:", text, re.IGNORECASE)
    if not m:
        return None, None
    start = m.start()
    body_start = m.end()
    depth = 1
    i = body_start
    n = len(text)
    while i < n and depth > 0:
        ch = text[i]
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth -= 1
            if depth == 0:
                return text[body_start:i].strip(), text[start:i + 1]
        i += 1
    return text[body_start:].strip(), text[start:]


def deliver_generated_media(
    bot,
    brain,
    sender,
    reply,
    quote_id=None,
    is_admin=False,
    admin_user_msg: str = "",
    admin_quote_text: str = "",
    admin_quoted_msg_id: str = "",
):
    """
    Executes [ALERT_REPLY: <alert_id> | <message>], [CROSS_CHAT_SEND: <target> | <message>],
    [GENERATE_IMAGE: <prompt>], and [CREATE_PDF: <title> | <content>] tags natively via Baileys.
    Returns (handled: bool, summary_or_clean_reply: str).
    """
    if not reply or (not re.search(r"\[(?:ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND|GENERATE_IMAGE|CREATE_PDF)\s*:", reply, re.IGNORECASE)):
        return False, reply

    handled_any = False
    summaries = []
    remaining = reply

    current_chat = str(getattr(bot, "current_contact", "") or sender or "").strip()
    current_jid = str(getattr(bot, "current_jid", "") or "").strip()
    db_ref = getattr(getattr(brain, "history", None), "db", None)
    cc_sent_count = 0
    cc_failed = []
    cc_blocked_financial = False
    sensitive_cc_re = re.compile(
        r"\b(?:otp|one[\s-]time\s+password|pin\s+code|atm\s+pin|bvn|cvv|password|passcode|"
        r"account\s+(?:number|details)|acct\s+no|aza|opay|palmpay|moniepoint|kuda)\b",
        re.IGNORECASE,
    )
    explicit_private_dm_re = re.compile(
        r"(?:^\s*dm\s+\w+|\b(?:dm\s+(?:him|her|them)|send\s+(?:a\s+)?dm|in\s+(?:his|her|their)\s+dm|inbox|privately|private\s+chat|direct\s+message)\b)",
        re.IGNORECASE,
    )

    def _send_alert_quote_reply(alert_obj: dict, out_text: str) -> bool:
        nonlocal handled_any, cc_sent_count
        if not alert_obj or not out_text or not hasattr(bot, "send_text_to_target"):
            return False
        src_chat = str(alert_obj.get("source_chat") or "").strip()
        src_jid = str(alert_obj.get("source_jid") or "").strip()
        src_is_grp = bool(alert_obj.get("is_group", False)) or src_jid.endswith("@g.us")
        src_sender = str(alert_obj.get("sender") or src_chat).strip()
        src_msg_id = str(alert_obj.get("source_msg_id") or "").strip()
        src_text = str(alert_obj.get("source_text") or "").strip()

        ok, target_jid, canonical_target, err = bot.send_text_to_target(
            src_chat,
            out_text,
            current_chat_jid=current_jid,
            target_jid_override=src_jid,
            reply_to_id=src_msg_id,
            expected_quote_text=src_text,
            is_group=src_is_grp,
            require_quote=bool(src_is_grp and src_msg_id),
            allow_same_chat=bool(src_msg_id),
            block_rogue=True,
        )
        if ok:
            handled_any = True
            cc_sent_count += 1
            final_target = canonical_target or src_chat
            scope_lbl = f"{src_sender} in {final_target}" if src_is_grp else final_target
            summaries.append(f"[Quote-Replied -> {scope_lbl}: {out_text[:60]}]")
            try:
                q_line = f"{src_sender}|{src_text[:120]}" if src_text else None
                brain.history.save_chat(final_target, "Me", out_text, quote=q_line)
            except Exception as hist_err:
                print(f"   ⚠️ [Alert Reply] Could not save target history for '{final_target}': {hist_err}")
            if db_ref is not None and hasattr(db_ref, "mark_admin_alert_replied") and alert_obj.get("id"):
                try:
                    db_ref.mark_admin_alert_replied(int(alert_obj["id"]))
                except Exception:
                    pass
            return True
        print(f"   ⚠️ [Alert Reply] Failed to quote-reply in '{src_chat}': {err}")
        cc_failed.append((src_chat or src_sender, str(err or "failed")))
        return False

    # 0A. Handle [ALERT_REPLY: <Alert ID or Name> | <Message>] (Admin quote-reply back to original Group or DM!)
    for _ in range(2):
        raw_ar, ar_span = _extract_balanced_tag(remaining, "ALERT_REPLY")
        if not ar_span:
            break
        remaining = remaining.replace(ar_span, "", 1).strip()
        if not is_admin or not raw_ar or "|" not in raw_ar:
            continue
        raw_ref, out_msg = [p.strip() for p in raw_ar.split("|", 1)]
        if not raw_ref or not out_msg:
            continue

        matched_alert = None
        if db_ref is not None:
            m_num = re.fullmatch(r"#?(\d+)", raw_ref.strip())
            if m_num and hasattr(db_ref, "get_admin_alert_by_id"):
                matched_alert = db_ref.get_admin_alert_by_id(int(m_num.group(1)))
            if not matched_alert and hasattr(db_ref, "find_matching_admin_alert"):
                matched_alert = db_ref.find_matching_admin_alert(
                    target_hint=raw_ref if not m_num else "",
                    quote_text=admin_quote_text,
                    quoted_msg_id=admin_quoted_msg_id,
                    user_text=admin_user_msg,
                    max_age_sec=86400,
                )

        if matched_alert:
            _send_alert_quote_reply(matched_alert, out_msg)
        else:
            cc_failed.append((raw_ref, "alert_not_found"))

    # 0A-2. Handle [QUOTE_REPLY: <Chat Name> | <Sender> | <Quote Hint> | <Message>] (Far-previous non-alert message!)
    for _ in range(2):
        raw_qr, qr_span = _extract_balanced_tag(remaining, "QUOTE_REPLY")
        if not qr_span:
            break
        remaining = remaining.replace(qr_span, "", 1).strip()
        if not is_admin or not raw_qr or "|" not in raw_qr:
            continue
        parts = [p.strip() for p in raw_qr.split("|")]
        if len(parts) < 3:
            continue
        if len(parts) == 3:
            qr_chat, qr_hint, out_msg = parts[0], parts[1], parts[2]
            qr_sender = ""
        else:
            qr_chat, qr_sender, qr_hint = parts[0], parts[1], parts[2]
            out_msg = "|".join(parts[3:]).strip()
        if not qr_chat or not out_msg:
            continue

        hist_msg = None
        if db_ref is not None and hasattr(db_ref, "find_chat_message_for_quote"):
            hist_msg = db_ref.find_chat_message_for_quote(
                chat_name=qr_chat,
                sender_hint=qr_sender,
                text_hint=qr_hint,
            )
            if not hist_msg and qr_sender:
                hist_msg = db_ref.find_chat_message_for_quote(chat_name=qr_chat, sender_hint=qr_sender)
        if hist_msg:
            _send_alert_quote_reply(
                {
                    "source_chat": hist_msg.get("chat_name") or qr_chat,
                    "source_jid": hist_msg.get("chat_jid") or "",
                    "is_group": bool(hist_msg.get("is_group")),
                    "sender": hist_msg.get("sender") or qr_sender or qr_chat,
                    "source_msg_id": hist_msg.get("msg_id") or "",
                    "source_text": hist_msg.get("text") or qr_hint,
                },
                out_msg,
            )
        else:
            cc_failed.append((qr_chat, "quote_message_not_found"))

    # 0B. Handle [CROSS_CHAT_SEND: <Target Name or Phone> | <Message>] (up to 2 per turn)
    for _ in range(2):
        raw_cc, cc_span = _extract_balanced_tag(remaining, "CROSS_CHAT_SEND")
        if not cc_span:
            break
        remaining = remaining.replace(cc_span, "", 1).strip()
        if not raw_cc or "|" not in raw_cc:
            continue
        target_name, out_msg = [p.strip() for p in raw_cc.split("|", 1)]
        if not target_name or not out_msg:
            continue

        if not is_admin and hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
            return True, "[OWNER_MANUAL_REPLY]"

        # Safety guardrail: never let non-admins weaponize cross-chat sends for money/bank/OTP requests
        if not is_admin and (is_financial_or_payment_request(out_msg) or sensitive_cc_re.search(out_msg)):
            cc_blocked_financial = True
            print(
                f"   🛡️ [Cross-Chat Safety] Blocked sensitive/financial relay from '{sender}' "
                f"-> '{target_name}': \"{out_msg[:80]}\""
            )
            continue

        if not hasattr(bot, "send_text_to_target"):
            cc_failed.append((target_name, "Cross-chat delivery unsupported on this engine"))
            continue

        # SMART ADMIN ALERT AUTO-REDIRECT:
        # If Admin replied under/about a recent Group or DM Alert (e.g. 'Tell Emma whatever you want' right after
        # 'Mentioned in IT settings by EMMANUEL') and did NOT explicitly ask for a private DM, automatically
        # quote-reply the exact original message in that Group (or DM) instead of sending a random unquoted DM!
        if (
            is_admin
            and db_ref is not None
            and hasattr(db_ref, "find_matching_admin_alert")
            and not explicit_private_dm_re.search(str(admin_user_msg or ""))
        ):
            auto_alert = db_ref.find_matching_admin_alert(
                target_hint=target_name,
                quote_text=admin_quote_text,
                quoted_msg_id=admin_quoted_msg_id,
                user_text=admin_user_msg,
                max_age_sec=86400,
            )
            if auto_alert:
                scope_str = "Group" if auto_alert.get("is_group") else "DM"
                print(
                    f"   🎯 [Alert Auto-Redirect] Routing Admin reply for '{target_name}' -> "
                    f"QUOTE-REPLY in '{auto_alert['source_chat']}' ({scope_str}, Alert #{auto_alert['id']})"
                )
                _send_alert_quote_reply(auto_alert, out_msg)
                continue

        ok, target_jid, canonical_target, err = bot.send_text_to_target(
            target_name,
            out_msg,
            current_chat_jid=current_jid,
            block_rogue=True,
        )
        if ok:
            handled_any = True
            cc_sent_count += 1
            final_target = canonical_target or target_name
            summaries.append(f"[Cross-Chat Sent -> {final_target}: {out_msg[:60]}]")
            # Record in target chat's history immediately so all chats stay synchronized
            try:
                brain.history.save_chat(final_target, "Me", out_msg)
            except Exception as hist_err:
                print(f"   ⚠️ [Cross-Chat] Could not save target history for '{final_target}': {hist_err}")

            # Track or complete open cross-chat relays in SQLite
            try:
                if db_ref is not None:
                    open_for_cur = db_ref.get_open_relays_for_target(current_chat, current_jid)
                    t_clean = re.sub(r"[^a-z0-9]", "", final_target.lower())
                    completed_any = False
                    for rel in open_for_cur:
                        req_jid = str(rel.get("requester_jid") or "").strip()
                        req_clean = re.sub(r"[^a-z0-9]", "", str(rel.get("requester_chat") or "").lower())
                        if (target_jid and req_jid and target_jid == req_jid) or (t_clean and req_clean and (t_clean == req_clean or t_clean in req_clean or req_clean in t_clean)):
                            db_ref.complete_cross_chat_relay(rel["id"])
                            completed_any = True
                            print(f"   ✅ [Cross-Chat Relay #{rel['id']}] Reported answer back to '{final_target}' and closed relay.")
                    if not completed_any:
                        rid = db_ref.add_cross_chat_relay(
                            requester_chat=current_chat or sender,
                            requester_jid=current_jid,
                            requester_sender=sender,
                            target_chat=final_target,
                            target_jid=target_jid,
                            sent_message=out_msg,
                        )
                        print(f"   🔗 [Cross-Chat Relay #{rid}] Tracking open request: '{current_chat or sender}' -> '{final_target}'")
            except Exception as rel_err:
                print(f"   ⚠️ [Cross-Chat Relay] DB tracking note: {rel_err}")
        else:
            print(f"   ⚠️ [Cross-Chat] Failed to send to '{target_name}': {err}")
            cc_failed.append((target_name, str(err or "failed")))

    if cc_blocked_financial and cc_sent_count == 0:
        remaining = "I can't message people about money or sensitive details like that."
    elif cc_failed and cc_sent_count == 0:
        bad_target, bad_err = cc_failed[0]
        bad_err_l = bad_err.lower()
        if "quote_" in bad_err_l:
            remaining = (
                f"Couldn't lock onto the exact original message to quote in {bad_target} ({bad_err}), "
                "so I didn't send an unquoted reply."
            )
        elif any(tok in bad_err_l for tok in ("not found", "could not find", "resolve")):
            remaining = f"I couldn't find {bad_target} on my WhatsApp."
        elif not remaining:
            remaining = f"Tried replying {bad_target} but it didn't go through right now."

    # 1. Handle [GENERATE_IMAGE: <prompt>]
    img_prompt, img_span = _extract_balanced_tag(remaining, "GENERATE_IMAGE")
    if img_span:
        remaining = remaining.replace(img_span, "", 1).strip()
        caption = remaining.strip(" .") if (remaining and not re.search(r"\[CREATE_PDF\s*:", remaining, re.IGNORECASE)) else ""
        if img_prompt:
            if not is_admin and hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                return True, "[OWNER_MANUAL_REPLY]"
            img_path, err = brain.generate_image(img_prompt)
            if img_path and os.path.exists(img_path):
                sent_ok = bot.media_handler.send_attachment(
                    img_path,
                    caption=caption,
                    reply_to_id=quote_id,
                    as_document=False,
                )
                if sent_ok:
                    handled_any = True
                    summaries.append(f"[Generated Image Sent: {os.path.basename(img_path)}]")
                    if caption:
                        remaining = ""
                else:
                    print("   ⚠️ [Media] Image generated but WhatsApp attachment upload failed.")
                    if not remaining:
                        remaining = (
                            "Image generated but the WhatsApp upload failed, try again."
                            if is_admin
                            else "Network acting up, the pic didn't upload right now."
                        )
            else:
                print(f"   ❌ [Media] Image generation failed: {err}")
                err_low = str(err or "").lower()
                if is_admin:
                    if "timed out" in err_low or "worker" in err_low:
                        remaining = "Free image fallback queue timed out right now (Gemini native image gen needs billing), try again in a bit."
                    elif "quota" in err_low or "429" in err_low or "resource_exhausted" in err_low:
                        remaining = "Image model quota is full on the current API key, try again in a bit or add a paid key."
                    else:
                        remaining = "Image generation isn't working right now, I can send a PDF instead if you want."
                else:
                    remaining = "Can't sketch or render that right now, not on my laptop."

    # 2. Handle [CREATE_PDF: <title> | <content>]
    raw_spec, pdf_span = _extract_balanced_tag(remaining, "CREATE_PDF")
    if pdf_span:
        remaining = remaining.replace(pdf_span, "", 1).strip()
        caption = remaining.strip(" .")
        if "|" in raw_spec:
            pdf_title, pdf_body = [p.strip() for p in raw_spec.split("|", 1)]
        else:
            pdf_title = f"Document for {sender}"
            pdf_body = raw_spec

        pdf_body = pdf_body.replace("\\n", "\n").strip()

        # Hard Anti-Placeholder / Anti-"As an AI" Guard: never ship a fake/slop PDF!
        slop_pdf_re = re.compile(
            r"(?:as\s+an\s+ai\b|processing\s+the\s+provided|generating\s+the\s+transcript|"
            r"based\s+on\s+the\s+audio\s+content\s+provided|\[insert\s+|placeholder\s+text|"
            r"i\s+am\s+an\s+ai\b|i\s+cannot\s+directly\s+listen)",
            re.IGNORECASE,
        )
        if pdf_body and slop_pdf_re.search(pdf_body):
            print(f"   🛡️ [PDF Guard] Blocked placeholder/AI-slop PDF ('{pdf_title[:50]}').")
            is_transcript_pdf = bool(re.search(r"\b(?:transcript|audio|voice)\b", f"{pdf_title} {pdf_body}", re.IGNORECASE))
            real_t = ""
            if is_transcript_pdf and hasattr(brain, "get_last_audio_cached"):
                c_aud = brain.get_last_audio_cached(current_chat) or brain.get_last_audio_cached(sender) or {}
                real_t = str(c_aud.get("transcript") or "").strip()
            if real_t:
                print(f"   ✅ [PDF Guard] Recovered real cached VN transcript directly: '{real_t[:100]}'")
                remaining = f'"{real_t}"'
                pdf_body = ""
            else:
                pdf_body = ""
                if not remaining or slop_pdf_re.search(remaining):
                    remaining = "send it again, didnt load properly on my side"

        if pdf_body:
            if not is_admin and hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                return True, "[OWNER_MANUAL_REPLY]"
            try:
                from pdf_generator import PDFGenerator
                pdf_path = PDFGenerator().create_pdf(pdf_title or f"Document for {sender}", pdf_body)
                print(f"   📄 [Media] Created on-demand PDF: {pdf_path}")
                sent_ok = bot.media_handler.send_attachment(
                    pdf_path,
                    caption=caption,
                    reply_to_id=quote_id,
                    as_document=True,
                )
                if sent_ok:
                    handled_any = True
                    pdf_fname = os.path.basename(pdf_path)
                    summaries.append(f"[PDF Sent: {pdf_fname}]")
                    try:
                        compact_body = re.sub(r"\s+", " ", str(pdf_body or "")).strip()
                        if compact_body and current_chat:
                            if hasattr(brain, "set_last_sent_pdf"):
                                brain.set_last_sent_pdf(
                                    current_chat,
                                    filename=pdf_fname,
                                    title=pdf_title or f"Document for {sender}",
                                    content=compact_body[:2400],
                                )
                            if hasattr(brain, "history") and brain.history:
                                brain.history.save_chat(
                                    current_chat,
                                    "System",
                                    f"[Sent PDF Content: {pdf_fname} | {pdf_title or 'Document'}] {compact_body[:1300]}",
                                )
                    except Exception:
                        pass
                    if caption:
                        remaining = ""
                else:
                    print("   ⚠️ [Media] PDF created but WhatsApp upload failed.")
                    if not remaining:
                        remaining = "I made the PDF but the WhatsApp upload failed, try again."
            except Exception as e:
                print(f"   ❌ [Media] On-demand PDF creation failed: {e}")
                if not remaining:
                    remaining = "pdf generation hit small issue, try again"

    # Strip any stray unclosed tags defensively
    for stray_tag in ("ALERT_REPLY", "QUOTE_REPLY", "CROSS_CHAT_SEND", "GENERATE_IMAGE", "CREATE_PDF"):
        _, span = _extract_balanced_tag(remaining, stray_tag)
        while span:
            remaining = remaining.replace(span, "", 1).strip()
            _, span = _extract_balanced_tag(remaining, stray_tag)

    if handled_any and not remaining:
        return True, " ".join(summaries)
    return False, (remaining or (" ".join(summaries) if summaries else "[IGNORE]"))


# --- ORIGINAL (COMMENTED OUT) ---
# def paste_message(bot, text, quote_el=None):
#     try:
#         if quote_el:
#             try:
#                 bot.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", quote_el)
#                 time.sleep(0.5)
#                 bot.driver.execute_script(
#                     "var evt = new MouseEvent('dblclick', {'view': window,'bubbles': true,'cancelable': true}); arguments[0].dispatchEvent(evt);",
#                     quote_el)
#                 time.sleep(0.8)
#             except:
#                 pass
# 
#         pyperclip.copy(text)
#         try:
#             input_box = bot.driver.find_element(By.XPATH, Config.SELECTORS["INPUT_BOX"])
#             bot.driver.execute_script("arguments[0].focus();", input_box)
#             input_box.click()
#         except:
#             input_box = bot.driver.find_element("css selector", "div[contenteditable='true']")
#             input_box.click()
# 
#         actions = ActionChains(bot.driver)
#         actions.key_down(Keys.CONTROL).send_keys('v').key_up(Keys.CONTROL).perform()
#         time.sleep(1.0)
#         actions.send_keys(Keys.ENTER).perform()
#         print("   📋 Pasted message via Clipboard (Quoted).")
#         return True
#     except Exception as e:
#         print(f"   ❌ Paste Failed: {e}. Falling back to typing.")
#         return False

# --- UPDATED: Paste with Quote-Verification & Scroll-Recovery Guard ---
def paste_message(bot, text, quote_el=None, expected_quote_text=None):
    if getattr(bot, "engine", None) == "baileys":
        return bot.send_msg(text, quote_el=quote_el, typing_time=0.0, is_group=False, expected_quote_text=expected_quote_text)
    try:
        # 1. Recover scroll to bottom if scrolled up
        try:
            scroll_btn = bot.driver.find_elements(By.XPATH, Config.SELECTORS.get("SCROLL_BOTTOM_BTN", '//button[@aria-label="Scroll to bottom"]'))
            if scroll_btn and scroll_btn[0].is_displayed():
                print("   ⬇️ [Scroll Recovery] Scrolled up detected. Scrolling to bottom...")
                scroll_btn[0].click()
                time.sleep(0.3)
        except Exception:
            pass

        # 2. Handle Quoting with Verification
        if quote_el:
            try:
                # Target the inner msg-container for clean double-click
                try:
                    target = quote_el.find_element(By.XPATH, './/div[@data-testid="msg-container"]')
                except Exception:
                    target = quote_el

                bot.driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", target)
                time.sleep(0.3)
                bot.driver.execute_script(
                    "var evt = new MouseEvent('dblclick', {'view': window,'bubbles': true,'cancelable': true}); arguments[0].dispatchEvent(evt);",
                    target)
                time.sleep(0.5)

                # Verify footer quote preview
                quote_box = bot.driver.find_elements(By.XPATH, Config.SELECTORS.get("QUOTE_CONTAINER_FOOTER", '//footer//div[@aria-label="Quoted message"]'))
                if quote_box:
                    text_els = quote_box[0].find_elements(By.XPATH, Config.SELECTORS.get("QUOTE_TEXT_FOOTER", './/*[@data-testid="selectable-text"]'))
                    actual_quote = text_els[0].text.strip() if text_els else ""
                    if expected_quote_text:
                        act_clean = ''.join(e for e in actual_quote.lower() if e.isalnum())
                        exp_full_clean = ''.join(e for e in expected_quote_text.lower() if e.isalnum())

                        is_quote_verified = False
                        if act_clean and exp_full_clean:
                            # 1. Direct match: actual quote is part of expected text or vice-versa
                            if act_clean[:20] in exp_full_clean or exp_full_clean[:20] in act_clean:
                                is_quote_verified = True
                            else:
                                # 2. Line-by-line check across collapsed burst messages
                                for line in expected_quote_text.split('\n'):
                                    line_clean = ''.join(e for e in line.lower() if e.isalnum())
                                    if line_clean and (act_clean[:20] in line_clean or line_clean[:20] in act_clean):
                                        is_quote_verified = True
                                        break

                        if not is_quote_verified and act_clean and exp_full_clean:
                            print(f"   ⚠️ [Quote Verification Guard] Mismatch! Quoted '{actual_quote[:25]}' but expected '{expected_quote_text[:25]}'. Dismissing quote.")
                            cancel_btns = bot.driver.find_elements(By.XPATH, Config.SELECTORS.get("QUOTE_CANCEL_BTN", '//footer//button[@aria-label="Cancel"]'))
                            if cancel_btns:
                                cancel_btns[0].click()
                                time.sleep(0.2)
                        elif is_quote_verified:
                            print(f"   ✅ [Quote Verification Guard] Verified quote matching '{actual_quote[:25]}'.")
            except Exception as q_err:
                print(f"   ℹ️ Quote setup note: {q_err}")

        pyperclip.copy(text)
        input_box = None
        for sel in (
            Config.SELECTORS.get("INPUT_BOX", "//footer//div[@contenteditable='true']"),
            "//footer//div[@contenteditable='true']",
            "//div[@id='main']//footer//div[@contenteditable='true']",
            "//div[@data-testid='conversation-compose-box-input']",
            "//div[@contenteditable='true']"
        ):
            try:
                elems = bot.driver.find_elements(By.XPATH, sel)
                for el in elems:
                    if el.is_displayed():
                        input_box = el
                        break
                if input_box:
                    break
            except Exception:
                pass

        if not input_box:
            raise Exception("Unable to locate active compose box in footer")

        bot.driver.execute_script("arguments[0].focus();", input_box)
        try:
            input_box.click()
        except Exception:
            pass

        actions = ActionChains(bot.driver)
        actions.key_down(Keys.CONTROL).send_keys('v').key_up(Keys.CONTROL).perform()
        time.sleep(0.4)

        # Explicitly click the visible Send button to ensure message is sent
        send_selectors = [
            Config.SELECTORS.get("SEND_BTN", "//button[@aria-label='Send']"),
            "//footer//button[@aria-label='Send']",
            "//footer//span[@data-icon='send']/ancestor::button",
            "//footer//span[@data-icon='wds-ic-send-filled']/ancestor::button",
            "//footer//button[@data-testid='compose-btn-send']",
            "//footer//button[@data-testid='send']",
            "//footer//span[@data-icon='send']",
            "//footer//span[@data-icon='wds-ic-send-filled']",
        ]
        clicked_send = False
        for sel in send_selectors:
            try:
                btns = bot.driver.find_elements(By.XPATH, sel)
                for b in btns:
                    if b.is_displayed():
                        try:
                            b.click()
                        except Exception:
                            bot.driver.execute_script("arguments[0].click();", b)
                        clicked_send = True
                        break
                if clicked_send:
                    break
            except Exception:
                pass

        if not clicked_send:
            try:
                input_box.send_keys(Keys.ENTER)
            except Exception:
                actions = ActionChains(bot.driver)
                actions.send_keys(Keys.ENTER).perform()

        # Wait for message to leave the compose box before proceeding to close_chat
        time.sleep(1.0)
        print("   📋 Pasted message via Clipboard & clicked Send (Verified Quote).")
        return True
    except Exception as e:
        print(f"   ❌ Paste Failed: {e}. Falling back to typing.")
        return False


# --- ORIGINAL (COMMENTED OUT) ---
# def _passes_dm_security(bot, sender, message):
#     """Checks for malicious links in DMs and triggers an alarm if found."""
#     msg_lower = message.lower()
#     if "https://" in msg_lower or "http://" in msg_lower or "chat.whatsapp.com" in msg_lower:
#         # Check if it's a known safe platform (YouTube, TikTok, Instagram, Wikipedia, GitHub, etc.)
#         try:
#             import media_extractor
#             import re
#             url_match = re.search(r'https?://[^\s]+', message)
#             if url_match and media_extractor.is_safe_domain(url_match.group(0)):
#                 print(f"   🌐 Safe link detected from {sender} ({url_match.group(0)[:45]}). Permitted.")
#                 return True
#         except Exception:
#             pass
# 
#         print(f"   🚨 Suspicious Link detected in DM from {sender}. Triggering Alarm & Ignoring.")
#         trigger_custom_alarm(bot, f"🚨 LINK DETECTED IN DM!\nFrom: {sender}\nMsg: {message[:50]}...")
#         return False
#     return True

# --- UPDATED: Admin & Safe Link Bypass with Link Extraction Support ---
def _passes_dm_security(bot, sender, message):
    """Checks for links in DMs: Admins and safe domains are fully permitted, AI handles link context."""
    if not message:
        return True

    sender_lower = sender.lower().strip()
    is_admin = sender_lower == "nexus-prime" or any(a.lower() in sender_lower for a in Config.ADMINS)
    is_vip = any(v.lower() in sender_lower for v in Config.VIP_PEOPLE)

    # 1. Admins and VIPs are always trusted: allow full link interaction
    if is_admin or is_vip:
        return True

    msg_lower = message.lower()
    if "https://" in msg_lower or "http://" in msg_lower or "chat.whatsapp.com" in msg_lower:
        try:
            import media_extractor
            import re
            url_match = re.search(r'https?://[^\s]+', message)
            if url_match and media_extractor.is_safe_domain(url_match.group(0)):
                print(f"   🌐 Safe link detected from {sender} ({url_match.group(0)[:45]}). Permitted.")
                return True
        except Exception:
            pass

        print(f"   🚨 Suspicious Link detected in DM from {sender}. Triggering Alarm & Ignoring.")
        trigger_custom_alarm(bot, f"🚨 LINK DETECTED IN DM!\nFrom: {sender}\nMsg: {message[:50]}...")
        return False
    return True


_BENIGN_DM_CLOSERS = frozenset({
    "k", "kk", "ok", "okay", "alright", "aight", "seen", "cool", "nice", "fine",
    "yes", "yea", "yeah", "yep", "yup", "done", "noted", "understood", "got it", "gotcha",
    "i understand", "i now understand", "now i understand", "oh i understand",
    "ok i understand", "okay i understand", "makes sense", "that makes sense", "fair enough",
    "no problem", "no wahala", "no worries", "ok no problem", "okay no problem",
    "ok no wahala", "okay no wahala", "alright no wahala", "ok no worries", "okay no worries",
    "alright no worries", "thanks", "thank you", "thx", "ty",
    "sure", "bet", "ok bet", "okay bet", "okay then", "alright then", "ok then",
    "ok thanks", "okay thanks", "alright thanks", "sharp", "ok sharp", "okay sharp",
    "valid", "roger", "copy", "copy that", "will do", "i will", "ok i will", "okay i will",
    "alright i will", "i ll check it", "ill check it", "i will check it",
    "ok i ll check it", "ok ill check it", "okay i ll check it", "okay ill check it",
    "alright i ll check it", "alright ill check it", "i go check am",
    "ok i go check am", "okay i go check am",
})

_CLOSER_VOCATIVES = (
    "my guy", "bossman", "boss", "sir", "ma", "bro", "bros", "oga", "chief", "dear", "man", "guy", "fam",
)


def _is_benign_dm_closer(message: str) -> bool:
    """
    Returns True when a DM message (or every line of a merged burst) is strictly a short
    conversation-closing acknowledgment or polite agreement ('Okay', 'Okay sir', 'Yes boss',
    'Okay I'll check it', 'Seen', '👍') where a normal human stays silent rather than fighting
    titles ('stop calling me sir'), saying 'bet'/'enjoy', or triggering an unread alert.
    """
    txt = str(message or "").strip()
    if not txt or "?" in txt:
        return False
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    if not lines:
        return False
    for ln in lines:
        low = ln.lower()
        if any(tag in low for tag in ("[voice note]", "[image", "[video", "[view once", "[document", "[audio", "[location", "http://", "https://")):
            return False
        if re.fullmatch(r"[👍👌🙏✅💯🤝]+", ln):
            continue
        alnum = re.sub(r"[^a-z0-9\s]", " ", low)
        alnum = re.sub(r"\s+", " ", alnum).strip()
        if not alnum:
            return False
        collapsed = " ".join(re.sub(r"(.)\1{2,}", r"\1", w) for w in alnum.split())
        if alnum in _BENIGN_DM_CLOSERS or collapsed in _BENIGN_DM_CLOSERS:
            continue
        matched = False
        for voc in _CLOSER_VOCATIVES:
            suffix = " " + voc
            if alnum.endswith(suffix):
                base_a = alnum[: -len(suffix)].strip()
                if base_a in _BENIGN_DM_CLOSERS:
                    matched = True
                    break
            if collapsed.endswith(suffix):
                base_c = collapsed[: -len(suffix)].strip()
                if base_c in _BENIGN_DM_CLOSERS:
                    matched = True
                    break
        if not matched:
            return False
    return True


_DM_SILENT_HOLD_LOCK = threading.Lock()
_DM_SILENT_HOLD_STATE = {}  # lower(contact) -> {"reason": str, "ts": float}


def record_dm_silent_hold(contact: str, reason: str = "manual_hold"):
    key = str(contact or "").strip().lower()
    if not key:
        return
    with _DM_SILENT_HOLD_LOCK:
        _DM_SILENT_HOLD_STATE[key] = {"reason": str(reason or "manual_hold"), "ts": time.time()}


def clear_dm_silent_hold(contact: str):
    key = str(contact or "").strip().lower()
    if not key:
        return
    with _DM_SILENT_HOLD_LOCK:
        _DM_SILENT_HOLD_STATE.pop(key, None)


def _is_emoji_or_punct_only(text: str) -> bool:
    raw = re.sub(
        r"\[(?:Sticker|Image Attached|Photo Attached|Forwarded|Media[^\]]*)\]",
        "",
        str(text or ""),
        flags=re.IGNORECASE,
    ).strip()
    if not raw:
        return False
    return not bool(re.search(r"[A-Za-z0-9]", raw))


def _get_unanswered_dm_silent_hold(
    contact: str,
    brain,
    max_age_festive: float = 7200.0,
    max_age_hold: float = 1800.0,
) -> str:
    """
    Returns the active hold reason ('festive_wish', 'manual_hold', 'ai_outage') when the
    last real message from the DM sender is still unanswered by Daniel (Me), so follow-up
    stickers / bare media / emojis never blow cover by reacting underneath it.
    """
    key = str(contact or "").strip().lower()
    now = time.time()

    def _active_mem_reason() -> str:
        with _DM_SILENT_HOLD_LOCK:
            entry = _DM_SILENT_HOLD_STATE.get(key)
        if not entry:
            return ""
        reason = str(entry.get("reason") or "")
        age = now - float(entry.get("ts") or 0.0)
        ttl = max_age_festive if reason == "festive_wish" else max_age_hold
        if age <= ttl:
            return reason
        return ""

    raw_hist = ""
    hist_obj = getattr(brain, "history", None)
    if hist_obj is not None:
        try:
            if hasattr(hist_obj, "get_full_context"):
                raw_hist = hist_obj.get_full_context(contact, limit=8) or ""
            if not raw_hist and hasattr(hist_obj, "get_formatted_history"):
                raw_hist = hist_obj.get_formatted_history(contact, limit=8) or ""
        except Exception:
            raw_hist = ""

    if raw_hist:
        for raw_ln in reversed(str(raw_hist).splitlines()):
            ln = raw_ln.strip()
            if not ln or ln.startswith("***") or ln == "No recent history.":
                continue
            ln_body = re.sub(r"^\[[^\]]+\]\s*", "", ln).strip()
            if ":" not in ln_body:
                continue
            line_sender, line_body = ln_body.split(":", 1)
            line_sender = line_sender.strip()
            line_body = line_body.strip()
            if line_sender.lower() == "system":
                continue
            clean_body = re.sub(r"^\[Quoting:[^\]]*\]\s*", "", line_body, flags=re.IGNORECASE).strip()
            check_txt = re.sub(
                r"\[(?:Sticker|Image Attached|Photo Attached|Forwarded|Media[^\]]*)\]",
                "",
                clean_body,
                flags=re.IGNORECASE,
            ).strip()
            # Skip trailing bare stickers / uncaptioned images / emoji-only noise
            # (the current incoming sticker/image was already backfilled before handle_dm ran).
            if not check_txt or not re.search(r"[A-Za-z0-9]", check_txt):
                continue

            if line_sender == "Me" or line_sender.startswith("Me ["):
                clear_dm_silent_hold(contact)
                return ""

            mem_reason = _active_mem_reason()
            if mem_reason:
                return mem_reason
            if hasattr(brain, "is_festive_holiday_wish"):
                try:
                    if brain.is_festive_holiday_wish(line_sender, clean_body, is_group=False):
                        return "festive_wish"
                except Exception:
                    pass
            return ""

    return _active_mem_reason()


def handle_dm(bot, brain, contact, sender, message, vip_image, quote_element=None, document_path=None, audio_path=None,
              quote_id=None, quote_text=None, should_quote=False, media_seconds=0, newer_dm_probe=None, quoted_msg_id="",
              media_is_animated=False, video_path=None, media_bytes=0, view_once_file_path="", view_once_inner_type="",
              view_once_ptt=False, vo_handled_async=False, analysis_only=False):
    print(f"   👤 Processing DM Logic for: {contact}{' (analysis-only: paused)' if analysis_only else ''}")

    def _dm_alert_meta(src_text=None):
        return {
            "source_chat": contact,
            "source_jid": str(getattr(bot, "current_jid", "") or ""),
            "is_group": False,
            "sender": sender,
            "source_msg_id": str(quote_id or ""),
            "source_text": str(src_text if src_text is not None else (message or ""))[:240],
        }

    # --- CONTACT LIST AUTO-INGESTION & LEARNING ---
    try:
        # 1. Ensure this DM exists in contact_list.xlsx (Phone & WA name saved without badgering)
        brain.data.contacts.check_or_add_dm_contact(contact, sender)

        # --- ORIGINAL (COMMENTED OUT) ---
        # if message:
        #     extracted_info = brain.extract_contact_info_from_message(message)
        #     if extracted_info and (extracted_info.get('name') or extracted_info.get('gender') or extracted_info.get('post')):
        #         brain.data.contacts.update_contact_info(
        #             contact_identifier=contact,
        #             sender_name=sender,
        #             name=extracted_info.get('name'),
        #             gender=extracted_info.get('gender'),
        #             post=extracted_info.get('post')
        #         )

        # --- UPDATED IMPLEMENTATION (WITH PHONE SUPPORT) ---
        # 2. If the user explicitly provided their name, phone, or identity in this message, update contact_list.xlsx
        if message:
            extracted_info = brain.extract_contact_info_from_message(message, contact_name=contact)
            if extracted_info and (extracted_info.get('name') or extracted_info.get('phone') or extracted_info.get('gender') or extracted_info.get('post')):
                brain.data.contacts.update_contact_info(
                    contact_identifier=contact,
                    sender_name=sender,
                    name=extracted_info.get('name'),
                    phone=extracted_info.get('phone'),
                    gender=extracted_info.get('gender'),
                    post=extracted_info.get('post')
                )
                # Try saving via WhatsApp Web native contact interface if possible
                if extracted_info.get('name'):
                    try:
                        bot.try_save_whatsapp_contact(name=extracted_info.get('name'))
                    except Exception:
                        pass
    except Exception as contact_err:
        print(f"   ⚠️ Contact list sync note: {contact_err}")

    # --- 0. IGNORE MEDIA ARTIFACTS & BOTS ---
    if "media-cancel" in message.lower():
        print("   🚫 Media-cancel (unloaded sticker/image) detected. Ignoring.")
        return None

    if "meta ai" in sender.lower():
        print("   🚫 Bot detected. Ignoring.")
        return None

    is_super_admin = (sender.lower().strip() == "nexus-prime")

    # --- PER-CONTACT DASHBOARD RULES (MUTED / VIP HOLD) ---
    contact_rule = None
    if not is_super_admin:
        try:
            _db_cr = getattr(getattr(brain, "history", None), "db", None)
            if _db_cr is None:
                from database import UdoDB
                _db_cr = UdoDB()
            if hasattr(_db_cr, "get_contact_rule"):
                contact_rule = (
                    _db_cr.get_contact_rule(name=contact, jid=str(getattr(bot, "current_jid", "") or ""))
                    or _db_cr.get_contact_rule(name=sender)
                )
        except Exception:
            contact_rule = None

    if contact_rule and contact_rule.get("mode") == "muted":
        print(f"   🔇 Contact Muted Rule active for '{contact}' ({sender}). Logged silently (0 replies).")
        return None

    if contact_rule and contact_rule.get("mode") == "observe_only":
        print(f"   👁️ Observe-Only Rule active for '{contact}' ({sender}). Remembering context silently (0 replies).")
        return None

    # --- 👑 VIP / ROYALTY MANUAL HOLD (STRICT NO-AUTO-REPLY) ---
    is_vip_hold = (
        any(v.lower() in contact.lower() or v.lower() in sender.lower() for v in Config.DM_VIPS)
        or bool(contact_rule and contact_rule.get("mode") == "vip_hold")
    )
    if is_vip_hold and not is_super_admin:
        hold_label = "Royalty" if any(v.lower() in contact.lower() or v.lower() in sender.lower() for v in Config.DM_VIPS) else "VIP Contact"
        print(f"   👑 VIP Manual Hold ({hold_label}): {contact} ({sender}). Suppressing auto-reply (leaving chat untouched/unread, never opened).")
        if not analysis_only:
            try:
                bot.mark_as_unread()
            except Exception as e:
                print(f"   ⚠️ Could not mark unread: {e}")
        preview_text = message[:120] if message else "(Attachment / Sticker)"
        AdminNotifier.queue_notification(
            f"👑 *{hold_label} Message Received:*\nFrom: *{sender}* ({contact})\nMessage: \"{preview_text}\"\n\n👆 *Udo suppressed reply.* Please reply manually!",
            meta=_dm_alert_meta(preview_text),
        )
        return "[VIP_MANUAL_HOLD]"

    # --- 1. SECURITY: LINK DETECTION ---
    if not _passes_dm_security(bot, sender, message):
        return "[IGNORE]"

    # --- 1B. HARD PERSONAL-INFO / EMAIL REQUEST GUARD (Never guess emails, reg nos, or credentials!) ---
    if not is_super_admin:
        _pi_clean = re.sub(r"\[(?:voice\s*note|image\s*attached|photo\s*attached|video\s*attached|document[^\]]*)\]", " ", str(message or ""), flags=re.IGNORECASE).strip()
        _pi_low = _pi_clean.lower()
        _asks_personal_info = bool(
            re.match(r"^(?:ur\s+|your\s+|send\s+(?:me\s+)?(?:ur|your)\s+|drop\s+(?:ur|your)\s+|what(?:'s|s|\s+is)\s+(?:ur|your)\s+|give\s+me\s+(?:ur|your)\s+|which\s+)?(?:e-?mail|gmail|mail\s+address|reg\s*(?:no|num|number)|matric\s*(?:no|num|number)|student\s*id|bvn|nin|otp|password|pin)\b[\s?!.,]*$", _pi_low)
            or re.search(
                r"\b(?:send|drop|give\s+me|what(?:'s|s|\s+is)|share|tell\s+me|which)\s+(?:me\s+)?(?:ur|your|the)\s+"
                r"(?:e-?mail(?:\s+address)?|gmail(?:\s+address)?|google\s+(?:account|mail|email)|reg\s*(?:no|num|number)|matric\s*(?:no|num|number)|bvn|nin|otp|password|bank\s+account|account\s+number)\b",
                _pi_low,
            )
            or re.search(r"\b(?:ur|your)\s+(?:e-?mail|gmail|reg\s*(?:no|num|number)|matric\s*(?:no|num|number))\s*\?", _pi_low)
        )
        if _asks_personal_info:
            print(f"   🚨 [Personal Info Guard] '{contact}' ({sender}) asked for email/personal info: '{_pi_clean[:80]}'. Holding silently & alerting Admin.")
            if not analysis_only:
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
            AdminNotifier.queue_notification(
                f"🚨 *Personal Info / Email Request Held Unread!*\n"
                f"From: *{sender}* ({contact})\n"
                f"Msg: \"{_pi_clean[:160]}\"\n\n"
                f"👆 *Udo held silently so it never guesses or sends the wrong email/account.* Reply directly (or reply here) with the exact one you want!",
                meta=_dm_alert_meta(_pi_clean[:160]),
            )
            record_dm_silent_hold(contact, "manual_hold")
            return "[PERSONAL_ALARM]"

    # --- NEW: ADMIN DYNAMIC LOCATION UPDATE & ON-DEMAND MEDIA ANALYSIS ---
    if is_super_admin and not analysis_only:
        msg_lower = message.lower().strip()
        if msg_lower.startswith("udo i dey "):
            new_loc = message[10:].strip()
            Config.set_live_location(label=new_loc, source="whatsapp_cmd")
            paste_message(bot, f"Noted. Location updated to: {Config.CURRENT_LOCATION}")
            return "[Location Updated]"

        # On-demand View Once / Deleted Media full analysis (0 tokens until Admin asks!)
        clean_admin_cmd = re.sub(r"[^a-z0-9\s]", "", msg_lower).strip()
        admin_words = clean_admin_cmd.split()
        is_analyze_cmd = (
            1 <= len(admin_words) <= 15
            and (
                clean_admin_cmd in (
                    "analyze", "analyse", "analyze this", "analyse this", "analyze it", "analyse it",
                    "describe", "describe this", "describe it", "transcribe", "transcribe this",
                    "transcribe it", "breakdown", "break down", "break this down", "full details",
                    "details", "what is this", "whats this", "whats in this", "what is in this",
                    "what did they say", "read this", "explain this", "check this", "open analysis",
                )
                or clean_admin_cmd.startswith(("analyze ", "analyse ", "transcribe ", "describe "))
            )
            and not any(x in msg_lower for x in ("send ", "tell ", "message ", "reply "))
        )
        if is_analyze_cmd:
            try:
                _db_adm = getattr(getattr(brain, "history", None), "db", None)
                if _db_adm is None:
                    from database import UdoDB
                    _db_adm = UdoDB()
                target_alert = None
                if quoted_msg_id and hasattr(_db_adm, "get_admin_alert_by_admin_msg_id"):
                    target_alert = _db_adm.get_admin_alert_by_admin_msg_id(quoted_msg_id)
                if not target_alert and quote_text and hasattr(_db_adm, "find_matching_admin_alert"):
                    cand = _db_adm.find_matching_admin_alert(quote_text=quote_text, max_age_sec=86400)
                    if cand and cand.get("media_file"):
                        target_alert = cand
                if not target_alert and hasattr(_db_adm, "get_latest_media_admin_alert"):
                    target_alert = _db_adm.get_latest_media_admin_alert(max_age_sec=1800)

                media_fp = str((target_alert or {}).get("media_file") or "").strip()
                if target_alert and media_fp and os.path.exists(media_fp):
                    m_type = str(target_alert.get("media_type") or "").strip().lower()
                    ext_l = os.path.splitext(media_fp)[1].lower()
                    src_chat = target_alert.get("source_chat") or contact
                    src_sender = target_alert.get("sender") or src_chat
                    src_is_grp = bool(target_alert.get("is_group", False))
                    src_cap = str(target_alert.get("source_text") or "").strip()
                    print(f"   🔍 [On-Demand Admin Analysis] Analyzing {m_type or ext_l} from {src_sender} ({src_chat})...")

                    # Immediate typing indicator so Admin knows swipe-analyze triggered right away
                    if hasattr(bot, "send_presence"):
                        try:
                            bot.send_presence("composing")
                        except Exception:
                            pass

                    analysis_text = ""
                    analysis_kind = "Media"
                    brain.set_usage_context(
                        chat_name=src_chat,
                        sender=src_sender,
                        is_group=src_is_grp,
                        media_info=f"On-demand {m_type or ext_l}",
                        is_owner_media=False,
                    )
                    try:
                        if m_type in ("audio", "ptt") or ext_l in (".ogg", ".opus", ".mp3", ".m4a", ".wav"):
                            analysis_kind = "Voice Note Transcript"
                            res_aud = brain.transcribe_and_audit_audio(
                                media_fp, recent_history="", chat_name=src_chat, sender=src_sender
                            )
                            if isinstance(res_aud, dict):
                                analysis_text = str(res_aud.get("transcript") or res_aud.get("text") or "").strip()
                            elif isinstance(res_aud, str):
                                analysis_text = res_aud.strip()
                        elif m_type == "video" or ext_l == ".mp4":
                            analysis_kind = "Video Analysis"
                            res_vid = brain.analyze_whatsapp_video(
                                media_fp,
                                chat_name=src_chat,
                                sender=src_sender,
                                caption=src_cap,
                                is_group=src_is_grp,
                            )
                            if isinstance(res_vid, dict):
                                v_body = str(res_vid.get("analysis") or "").strip()
                                v_tr = str(res_vid.get("transcript") or "").strip()
                                if v_body and v_tr and v_tr.lower() not in v_body.lower():
                                    analysis_text = f"{v_body}\n\n🎙️ *Audio Transcript:*\n{v_tr}"
                                elif v_body:
                                    analysis_text = v_body
                                elif v_tr:
                                    analysis_text = f"🎙️ *Audio Transcript:*\n{v_tr}"
                                elif res_vid.get("error"):
                                    analysis_text = f"⚠️ Video analysis note: {res_vid.get('error')}"
                            elif isinstance(res_vid, str):
                                analysis_text = res_vid.strip()
                        else:
                            analysis_kind = "Visual Analysis"
                            _pil_copy = None
                            if ext_l == ".webp" and hasattr(brain, "prepare_visual_image"):
                                _pil_copy = brain.prepare_visual_image(media_fp, max_frame_side=1024)
                            if _pil_copy is None:
                                from PIL import Image as _PILImage
                                with _PILImage.open(media_fp) as _im:
                                    _pil_copy = _im.copy()
                            analysis_text = str(
                                brain.describe_owner_image(_pil_copy, caption=src_cap, chat_name=src_chat) or ""
                            ).strip()
                    finally:
                        brain.clear_usage_context()
                        if hasattr(bot, "send_presence"):
                            try:
                                bot.send_presence("paused")
                            except Exception:
                                pass

                    if analysis_text:
                        scope_tag = "Group" if src_is_grp else "DM"
                        out_report = (
                            f"🔍 *On-Demand {analysis_kind}*\n"
                            f"👤 *From:* {src_sender} ({src_chat} · {scope_tag})\n\n"
                            f"{analysis_text}"
                        )
                        bot.send_msg(out_report, quote_el=quote_element, typing_time=0.0, reply_to_id=quote_id, is_group=False)
                        brain.history.save_chat(contact, sender, message)
                        brain.history.save_chat(contact, "Me", f"[On-Demand {analysis_kind} for {src_sender} @ {src_chat}]: {analysis_text[:450]}")
                        return "[On-Demand Media Analysis]"
                    else:
                        bot.send_msg("Could not extract details from that media right now — try again in a sec.", quote_el=quote_element, typing_time=0.0, reply_to_id=quote_id, is_group=False)
                        return "[On-Demand Media Analysis Failed]"
                elif quoted_msg_id and not (vip_image or audio_path or video_path):
                    # Admin explicitly quoted an alert that has no cached media file on disk
                    if target_alert:
                        bot.send_msg("No local media file cached for that alert (it may have been cleared on restart).", quote_el=quote_element, typing_time=0.0, reply_to_id=quote_id, is_group=False)
                        return "[On-Demand Media Missing]"
            except Exception as adm_ana_err:
                print(f"   ⚠️ [On-Demand Admin Analysis] Note: {adm_ana_err}")

    # --- 🎮 E-FOOTBALL MATCH CHALLENGE / ROOM CODE (OPTION 3: MANUAL HOLD) ---
    if not is_super_admin and message:
        clean_msg = message.lower().strip()

        # Check if message is an academic / homework question asking for code or explaining code
        is_academic_code = bool(re.search(r'\b[a-zA-Z]{3}\s?\d{3}\b', clean_msg)) or any(
            k in clean_msg for k in ["assignment", "solve", "calculate", "homework", "past question", "pq", "course", "lecture"]
        )

        if not is_academic_code:
            # 1. Standalone 8-digit eFootball room code, or 6-8 digit code with gaming term
            has_room_code = bool(re.search(r'\b\d{8}\b', clean_msg)) or (
                bool(re.search(r'\b\d{6,8}\b', clean_msg)) and any(
                    k in clean_msg for k in ["code", "room", "match", "play", "efootball", "enter", "join", "pes"]
                )
            )

            # 2. Gaming context indicators
            gaming_indicators = Config.GAMING_KEYWORDS + [
                "pes", "efootball", "efoot", "coinami", "konami", "game", "match", "1v1", "friendly", "ball"
            ]
            is_gaming = any(k in clean_msg for k in gaming_indicators)

            # 3. Match request keywords
            weak_triggers = ["play game", "play ball", "play match", "run game", "run match", "code"]
            has_match_words = False
            for trigger in Config.MATCH_REQUEST_WORDS:
                if trigger in clean_msg:
                    if trigger in weak_triggers:
                        word_count = len(clean_msg.split())
                        if word_count <= 6 or clean_msg.startswith(trigger):
                            has_match_words = True
                            break
                    else:
                        has_match_words = True
                        break

            # 4. Direct challenge phrases (natural DM game invites)
            direct_challenge_phrases = [
                "wan play", "wanna play", "you wan play", "make we play", "let's play",
                "drop code", "send code", "room code", "create room", "friend match",
                "1v1", "one vs one", "set match", "run match"
            ]
            has_direct_challenge = any(phrase in clean_msg for phrase in direct_challenge_phrases)

            if has_room_code or has_direct_challenge or (is_gaming and has_match_words):
                print(f"   🎮 Match Challenge detected from {contact} ({sender}). Option 3 active: Suppressing reply & marking unread.")
                if not analysis_only:
                    try:
                        bot.mark_as_unread()
                    except Exception as unread_err:
                        print(f"   ⚠️ Could not mark unread for match challenge: {unread_err}")

                preview_text = message[:120] if message else "(Match Challenge / Code)"
                AdminNotifier.queue_notification(
                    f"🎮 *eFootball Match Challenge!*\n"
                    f"From: *{sender}* ({contact})\n"
                    f"Msg: \"{preview_text}\"\n\n"
                    f"👆 *Udo held the chat unread.* Open your phone to drop code and play!",
                    meta=_dm_alert_meta(preview_text),
                )
                record_dm_silent_hold(contact, "manual_hold")
                return "[GAME_MANUAL_HOLD]"

    # --- 💰 FINANCIAL / MONEY / ACCOUNT / PAYMENT SAFETY (MANUAL HOLD FOR OWNER) ---
    if not is_super_admin and message and is_financial_or_payment_request(message, quote_text=quote_text):
        print(f"   💰 Financial / Account / Payment msg detected from {contact} ({sender}). Holding unread for owner.")
        if not analysis_only:
            try:
                bot.mark_as_unread()
            except Exception as unread_err:
                print(f"   ⚠️ Could not mark unread for financial hold: {unread_err}")

        preview_text = message[:160]
        AdminNotifier.queue_notification(
            f"💰 *Money / Account / Payment Msg Held Unread!*\n"
            f"From: *{sender}* ({contact})\n"
            f"Msg: \"{preview_text}\"\n\n"
            f"👆 *Udo suppressed auto-reply* (never asks for account details or quotes prices). Open WhatsApp to handle this personally!",
            meta=_dm_alert_meta(preview_text),
        )
        record_dm_silent_hold(contact, "manual_hold")
        return "[FINANCIAL_MANUAL_HOLD]"

    # --- SELF-CORRECTION (EXPLICIT * TYPO ONLY) & SELF-QUOTE FOLLOW-UP NUDGE UNWRAPPING ---
    # NEVER ignore follow-up nudges like '???', '?', 'hello?', 'reply' when a user quotes their own unanswered message!
    self_quoted_nudge_body = ""
    if quote_text and not str(quote_text).startswith("You|") and quote_text != "You (Quote Fallback)":
        msg_stripped = str(message or "").strip()
        msg_words = msg_stripped.split()
        is_explicit_typo_fix = (
            bool(msg_stripped)
            and (msg_stripped.startswith("*") or msg_stripped.endswith("*"))
            and ("?" not in msg_stripped)
            and len(msg_words) <= 3
        )
        if is_explicit_typo_fix:
            print(f"   ✍️ Explicit typo correction ('{msg_stripped}') from {sender}. Silently ignoring.")
            return None

        # Detect follow-up nudge quoting their OWN earlier message (e.g. '???', '?', 'hello?', 'answer me', 'bro?')
        raw_q = str(quote_text).strip()
        q_body = raw_q.split("|", 1)[1].strip() if "|" in raw_q else raw_q
        alnum_nudge = re.sub(r"[^a-z0-9\s]", "", msg_stripped.lower()).strip()
        nudge_phrases = {
            "", "hello", "hey", "hi", "bro", "guy", "udo", "daniel", "dani",
            "answer", "answer me", "reply", "reply me", "reply na", "you there",
            "u there", "are you there", "bump", "waiting", "still waiting", "abeg",
        }
        is_self_nudge = bool(q_body) and (
            re.fullmatch(r"[?؟!.…]+", msg_stripped)
            or (alnum_nudge in nudge_phrases and len(msg_words) <= 3)
        )
        if is_self_nudge:
            self_quoted_nudge_body = q_body
            should_quote = True
            print(f"   🔔 [DM Self-Quote Nudge] {sender} nudged ('{msg_stripped}') on unanswered msg: '{q_body[:60]}'")
            if not is_super_admin and is_financial_or_payment_request(q_body):
                if not analysis_only:
                    try:
                        bot.mark_as_unread()
                    except Exception:
                        pass
                AdminNotifier.queue_notification(
                    f"💰 *Money / Account / Payment Nudge Held Unread!*\n"
                    f"From: *{sender}* ({contact})\n"
                    f"Quoted: \"{q_body[:140]}\" (Nudge: \"{msg_stripped}\")\n\n"
                    f"👆 *Udo suppressed auto-reply* for your manual response.",
                    meta=_dm_alert_meta(q_body),
                )
                record_dm_silent_hold(contact, "manual_hold")
                return "[FINANCIAL_MANUAL_HOLD]"

    # --- 2. SPECIAL MEDIA HANDLING ---
    if "[Voice Note]" in message or audio_path:
        audio_enabled = bool(getattr(Config, "ENABLE_AUDIO_ANALYSIS_DM", True))
        max_vn_sec = int(getattr(Config, "MAX_VOICE_NOTE_SECONDS", 180) or 180)
        vn_secs = int(media_seconds or 0)
        vn_too_long = vn_secs > max_vn_sec
        has_valid_audio = (not vn_too_long) and bool(audio_path and os.path.exists(audio_path) and os.path.getsize(audio_path) > 0)
        if audio_enabled and has_valid_audio:
            size_kb = os.path.getsize(audio_path) / 1024.0
            print(f"   🎤 [DM Audio] Voice note ready for AI analysis: {os.path.basename(audio_path)} ({size_kb:.1f} KB)")
            if not message or not message.strip():
                message = "[Voice Note]"
            if analysis_only:
                if hasattr(brain, "transcribe_and_audit_audio"):
                    recent_hist = ""
                    try:
                        recent_hist = brain.history.get_formatted_history(contact, limit=12) or ""
                    except Exception:
                        recent_hist = ""
                    aud_res = brain.transcribe_and_audit_audio(
                        audio_path, recent_history=recent_hist, chat_name=contact, sender=sender
                    )
                    if aud_res:
                        t_clean = str(aud_res.get("transcript") or "").strip()
                        if hasattr(brain, "set_last_audio"):
                            brain.set_last_audio(contact, audio_path=audio_path, transcript=t_clean, audit=aud_res)
                        if t_clean:
                            try:
                                brain.history.save_chat(contact, "System", f"[Voice Note Transcript ({sender})]: {t_clean}")
                            except Exception:
                                pass
                print(f"   ⏸️ [Paused Analysis | DM Audio] '{contact}' transcribed/saved (auto-reply muted)")
                return "[PAUSED_ANALYZED]"
        else:
            if analysis_only:
                print(f"   ⏸️ [Paused Analysis | DM Audio] '{contact}' skipped (unavailable/too long; no fallback reply)")
                return "[PAUSED_ANALYZED]"
            if vn_too_long:
                dur_fmt = f"{vn_secs // 60}:{vn_secs % 60:02d}"
                limit_lbl = f"{max_vn_sec // 60} min" if max_vn_sec >= 60 and max_vn_sec % 60 == 0 else f"{max_vn_sec}s"
                print(f"   🎤 [DM Audio] Voice note is {dur_fmt} (> {max_vn_sec}s limit) — skipped download.")
                reply = random.choice([
                    "Can't listen to a long VN rn, I'll check it later.",
                    "Busy rn, I'll listen to this later.",
                    "I'll listen in a bit, can't play this rn.",
                ])
                bot.send_msg(reply, quote_el=quote_element, typing_time=calculate_typing_delay(reply), reply_to_id=quote_id, is_group=False)
                AdminNotifier.queue_notification(
                    f"🎤 *Long Voice Note ({dur_fmt})* from *{sender}*\nChat: {contact}\nSkipped auto-download (> {limit_lbl} limit).\n\n👆 Listen and reply on your phone.",
                    meta=_dm_alert_meta(f"[Voice Note {dur_fmt}]"),
                )
                return f"VOICENOTE::{sender}"
            reason = "Disabled in Config" if not audio_enabled else "Audio file unavailable/download failed"
            print(f"   🎤 Voice Note fallback ({reason}). Skipping Brain.")
            reply = random.choice([
                "Can't play this voice note right now.",
                "Busy rn, I'll listen in a bit.",
                "Voice note isn't loading on my side.",
                "Can't listen right now, I'll check it later.",
            ])
            bot.send_msg(reply, quote_el=quote_element, typing_time=calculate_typing_delay(reply), reply_to_id=quote_id, is_group=False)
            AdminNotifier.queue_notification(
                f"🎤 *Voice Note* from *{sender}*\nChat: {contact}\nContext: {message[:80] or '(no text)'}\n\n👆 You may need to listen and reply.",
                meta=_dm_alert_meta(),
            )
            return f"VOICENOTE::{sender}"

    analyzed_video_context = ""
    if "[Video Attached]" in message:
        if video_path and os.path.exists(video_path) and os.path.getsize(video_path) > 0 and hasattr(brain, "analyze_whatsapp_video"):
            vid_caption = message.replace("[Video Attached]", "").strip()
            print(f"   🎬 Video detected in DM ({int(media_seconds or 0)}s) — analyzing frames (Gemma 4) + audio (Transcribe 1)...")
            vres = brain.analyze_whatsapp_video(
                video_path=video_path,
                chat_name=contact,
                sender=sender,
                caption=vid_caption,
                is_group=False,
                is_owner=False,
                media_seconds=int(media_seconds or 0),
                is_gif=bool(media_is_animated),
            )
            if vres.get("ok") and vres.get("analysis"):
                if analysis_only:
                    print(f"   ⏸️ [Paused Analysis | DM Video] '{contact}' analyzed/saved (auto-reply muted)")
                    return "[PAUSED_ANALYZED]"
                v_dur = int(round(float(vres.get("duration_sec") or media_seconds or 0)))
                v_tr = vres.get("transcript") or ""
                analyzed_video_context = (
                    f"\n\n[WHATSAPP VIDEO WATCHED ({v_dur}s clip from {sender})]:\n"
                    f"Visuals & Scenes: {vres['analysis']}\n"
                    + (f'Spoken Audio Transcript: "{v_tr}"\n' if v_tr else "")
                    + "(You JUST watched this video cleanly. React or reply briefly and naturally like a real friend (1-2 casual lines max) to what actually happened in the video. "
                      "ONLY give an exhaustive scene-by-scene breakdown if the sender's caption explicitly asked for every detail or no summary. "
                      "If they sent it with no caption and intent isn't obvious, react naturally to the actual scene/joke or casually ask what's up. "
                      "NEVER say you can't watch videos and NEVER bluff!)"
                )
            else:
                if analysis_only:
                    return "[PAUSED_ANALYZED]"
                print(f"   🎥 Video analysis unavailable ({vres.get('error')}) — holding silently (no excuse) & notifying Admin.")
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
                AdminNotifier.queue_notification(
                    f"🎥 *Video* from *{sender}* ({contact})\n"
                    f"Context: {message[:100] or '(no caption)'}\n"
                    f"Note: Could not extract video ({vres.get('error') or 'failed'}).\n\n"
                    f"👆 *Udo held silently unread (no excuse sent).* Watch and reply on your phone.",
                    meta=_dm_alert_meta(),
                )
                if not is_super_admin:
                    record_dm_silent_hold(contact, "manual_hold")
                return "[VIDEO_ADMIN_HOLD]"
        else:
            why_bits = []
            if int(media_seconds or 0) > 60:
                m_min, m_rem = divmod(int(media_seconds), 60)
                why_bits.append(f"{m_min}m {m_rem}s > 60s limit")
            if int(media_bytes or 0) > (16 * 1024 * 1024):
                why_bits.append(f"{int(media_bytes) / (1024 * 1024):.1f} MB > 16 MB limit")
            why_line = f"Reason: {', '.join(why_bits)}\n" if why_bits else ""
            print(f"   🎥 Video held in DM ({', '.join(why_bits) if why_bits else 'not downloaded'})! Holding silently (no excuse) & notifying Admin.")
            if not analysis_only:
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
            AdminNotifier.queue_notification(
                f"🎥 *Video* from *{sender}* ({contact})\n"
                f"{why_line}"
                f"Context: {message[:100] or '(no caption)'}\n\n"
                f"👆 *Udo held silently unread (no excuse sent).* Watch and reply on your phone.",
                meta=_dm_alert_meta(),
            )
            if not is_super_admin:
                record_dm_silent_hold(contact, "manual_hold")
            return "[VIDEO_ADMIN_HOLD]"

    if "[View Once Forwarded" in message:
        vo_file = str(view_once_file_path or "").strip()
        print("   🔓 View Once opened & decrypted! Holding DM silently unread & forwarding opened media to Admin.")
        if not analysis_only:
            try:
                bot.mark_as_unread()
            except Exception:
                pass
        if vo_handled_async:
            if not is_super_admin:
                record_dm_silent_hold(contact, "manual_hold")
            return "[VIEWONCE_ADMIN_HOLD]"
        vo_meta = _dm_alert_meta("[View Once]")
        if vo_file:
            vo_meta["media_file"] = vo_file
            vo_meta["media_type"] = str(view_once_inner_type or "").strip().lower()
            vo_meta["media_as_ptt"] = bool(view_once_ptt)
        status_line = (
            "✅ *Opened copy delivered here (backed up to self-chat).* Held unread.\n_Swipe-reply *analyze* for full breakdown (0 tokens until asked), or reply normally to answer them._"
            if vo_file
            else "✅ *Opened copy forwarded to your WhatsApp self-chat!* Held unread so you can reply."
        )
        AdminNotifier.queue_notification(
            f"🔓 *View Once* from *{sender}* ({contact})\n"
            f"Summary: {message[:140]}\n\n"
            f"{status_line}",
            meta=vo_meta,
        )
        if not is_super_admin:
            record_dm_silent_hold(contact, "manual_hold")
        return "[VIEWONCE_ADMIN_HOLD]"

    if "[View Once Detected]" in message:
        print("   🙈 View Once detected in DM (withheld by WhatsApp)! Holding silently (no excuse) & notifying Admin.")
        if not analysis_only:
            try:
                bot.mark_as_unread()
            except Exception:
                pass
        AdminNotifier.queue_notification(
            f"🙈 *View Once* from *{sender}* ({contact})\n\n"
            f"⚠️ WhatsApp withheld the View Once media from this linked Web session.\n"
            f"👆 *Udo held silently unread (no excuse sent).* Open on your primary phone to view and reply.",
            meta=_dm_alert_meta("[View Once]"),
        )
        if not is_super_admin:
            record_dm_silent_hold(contact, "manual_hold")
        return "[VIEWONCE_ADMIN_HOLD]"

    if "[Document Attached" in message and not Config.ENABLE_DOCUMENT_ANALYSIS_DM:
        if analysis_only:
            return "[PAUSED_ANALYZED]"
        print("   📄 Document detected (Analysis Disabled).")
        reply = random.choice(["Can't open this file rn.", "Send a screenshot?", "What's inside the file?"])
        bot.send_msg(reply, quote_el=quote_element, typing_time=calculate_typing_delay(reply), reply_to_id=quote_id, is_group=False)
        AdminNotifier.queue_notification(
            f"📄 *Document* from *{sender}*\nChat: {contact}\nFile: {message[:80]}\n\n👆 They sent a file. You may need to open and respond.",
            meta=_dm_alert_meta(),
        )
        return "[Document Notified]"

    if "[Sticker]" in message:
        non_sticker_txt = message.replace("[Sticker]", "").strip()
        if not non_sticker_txt:
            if not is_super_admin:
                _hold_reason = _get_unanswered_dm_silent_hold(contact, brain)
                if _hold_reason:
                    print(
                        f"   🤫 [DM Sticker Hold] Skipping sticker from {sender} "
                        f"(unanswered {_hold_reason} above — 0 reactions, left unread)."
                    )
                    return "[FESTIVE_SILENT]" if _hold_reason == "festive_wish" else "[Sticker Held Silent]"
            if vip_image is not None and hasattr(brain, "analyze_sticker_and_decide"):
                print("   🎭 Sticker detected — analyzing visual/text content via Gemma 4...")
                stk_res = brain.analyze_sticker_and_decide(
                    vip_image,
                    chat_name=contact,
                    sender=sender,
                    quote_text=quote_text or "",
                    is_group=False,
                    is_admin=is_super_admin,
                    is_animated=bool(media_is_animated),
                )
                stk_desc = stk_res.get("description") or ""
                stk_act = stk_res.get("action") or "ignore"
                stk_emoji = stk_res.get("emoji") or ""
                stk_reply = stk_res.get("reply") or ""
                print(
                    f"   🎭 [Sticker Decision] Seen='{stk_desc[:90]}' -> "
                    f"action={stk_act}, emoji={stk_emoji or '-'}, reply='{stk_reply[:60]}'"
                )
                if analysis_only:
                    return "[PAUSED_ANALYZED]"
                if hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                    print("   ✋ [Sticker] Owner already replied manually. Suppressing.")
                    return "[OWNER_MANUAL_REPLY]"
                if stk_act in ("react", "react_and_reply") and stk_emoji:
                    bot.react_to_message(quote_element, emoji_char=stk_emoji)
                if stk_act in ("reply", "react_and_reply") and stk_reply:
                    delay = 0.0 if is_super_admin else calculate_typing_delay(stk_reply)
                    bot.send_msg(
                        stk_reply,
                        quote_el=quote_element if should_quote else None,
                        typing_time=delay,
                        reply_to_id=quote_id if should_quote else None,
                        is_group=False,
                    )
                    return stk_reply
                if stk_act == "react" and stk_emoji:
                    return f"[Reaction Sent: {stk_emoji}]"
                return "[Sticker Ignored]"
            print("   🎭 Sticker detected (image unavailable) — staying silent instead of blind random reaction.")
            return "[PAUSED_ANALYZED]" if analysis_only else "[Sticker Unreadable]"
        # Sticker arrived in a burst alongside real text — let full DM multimodal reply see BOTH the sticker & text!
        print("   🎭 Sticker + text burst detected — passing sticker image & text into full DM context.")

    if message == "[Content Not Read]" or not message.strip():
        if not vip_image and not document_path and not audio_path and not analyzed_video_context:
            if not is_super_admin and not analysis_only:
                AdminNotifier.queue_notification(f"⚠️ *Unreadable DM Message from {sender}* ({contact}):\nCould not read message bubble from WhatsApp.")
            return None

    # --- 3. BUILD CONTEXT ---
    if self_quoted_nudge_body:
        full_msg_context = f'{message} (Follow-up on: "{self_quoted_nudge_body}")'
    else:
        full_msg_context = message
    if analyzed_video_context:
        full_msg_context = f"{full_msg_context}{analyzed_video_context}"
    img_to_analyze = None

    # --- ORIGINAL (COMMENTED OUT) ---
    # if vip_image:
    #     img_to_analyze = vip_image
    # elif any(k in message.lower() for k in ("image", "photo", "picture", "pic", "look at this")):
    #     img_to_analyze = bot.get_last_image()

    # 1. Fresh image upload: load image into img_to_analyze
    if vip_image:
        img_to_analyze = vip_image
    # 2. Disk fallback if brain's per-chat RAM cache is empty (e.g. after restart) and user refers to a recent image
    elif not analyzed_video_context and not (hasattr(brain, "get_last_image_cached") and brain.get_last_image_cached(contact)):
        msg_l = message.lower()
        if any(
            k in msg_l
            for k in (
                "[image attached]",
                "[photo attached]",
                "in the image",
                "in this image",
                "in the photo",
                "in the pic",
                "in the picture",
                "in the scene",
                "analyse the image",
                "analyze the image",
                "check the image",
                "look at the image",
                "describe the image",
                "describe the scene",
                "describe this",
                "see the image",
                "what do you see",
                "what you see",
                "don't summarize",
                "dont summarize",
                "all what you see",
                "every detail",
                "/agent",
                "solve this",
                "solve the",
                "assignment",
                "homework",
            )
        ):
            img_to_analyze = bot.get_last_image()
        else:
            img_to_analyze = None
    else:
        img_to_analyze = None

    # Audio follow-up (STRICTLY PER-CHAT — never leaks another contact's voice note!)
    if not audio_path and getattr(Config, "ENABLE_AUDIO_ANALYSIS_DM", True):
        if re.search(
            r"\b(?:analyse\s+the\s+audio|analyze\s+the\s+audio|listen\s+to\s+the\s+audio|"
            r"voice\s*note|vn|transcrib\w*|transcript\w*|exact\s+words|word\s+for\s+word|"
            r"what\s+did\s+(?:i|the\s+voice\s*note|he|she|they)\s+say|"
            r"what\s+(?:was|is)\s+(?:in|on)\s+(?:the|that)\s+(?:vn|voice\s*note|audio)|"
            r"the\s+one\s+i\s+sent|listen\s+again)\b",
            message.lower(),
        ):
            cached_aud = brain.get_last_audio_cached(contact) if hasattr(brain, "get_last_audio_cached") else None
            cached_path = (cached_aud or {}).get("path") or ""
            if cached_path and os.path.exists(cached_path) and os.path.getsize(cached_path) > 0:
                print(f"   🎧 [Audio Memory] Re-attaching this chat's recent voice note: {os.path.basename(cached_path)}")
                audio_path = cached_path

    # --- 4. GENERATE REPLY ---
    # Benign pure closing remarks ('Okay', 'I now understand', 'Seen') end naturally with 0 API calls & NO false alarm!
    has_attached_media = bool(vip_image or document_path or audio_path)
    if (not is_super_admin) and (not has_attached_media) and _is_benign_dm_closer(message):
        print(f"   🤫 [DM Closer] '{message[:40]}' from {sender} — letting thread end cleanly (0 API calls, no alert).")
        return "[CLOSER_SILENT]"

    if (
        (not is_super_admin)
        and (not audio_path)
        and (not document_path)
        and hasattr(brain, "is_festive_holiday_wish")
        and brain.is_festive_holiday_wish(sender, message, quote_text=quote_text, is_group=False)
    ):
        print(f"   🎄 [DM Festive Skip] '{str(message or '')[:50]}' from {sender} — ignoring silently (left unread for manual reply).")
        record_dm_silent_hold(contact, "festive_wish")
        return "[FESTIVE_SILENT]"

    if (not is_super_admin) and (not audio_path) and (not document_path):
        _is_bare_img_followup = (
            vip_image is not None
            and re.sub(
                r"\[(?:Image Attached|Photo Attached|Sticker|Forwarded|Media[^\]]*)\]",
                "",
                str(message or ""),
                flags=re.IGNORECASE,
            ).strip()
            == ""
        )
        if (_is_bare_img_followup or _is_emoji_or_punct_only(message)) and (
            _get_unanswered_dm_silent_hold(contact, brain, max_age_festive=900.0) == "festive_wish"
        ):
            print(
                f"   🎄 [DM Festive Follow-up] Skipping bare media/emoji follow-up from {sender} "
                "after unanswered festive wish (left unread)."
            )
            return "[FESTIVE_SILENT]"

    # Bare forwarded document with NO caption/question from a non-admin (e.g. family forwarding a school result PDF)
    # -> hold unread & alert Daniel instead of burning tokens on an unsolicited multi-page report back to them.
    if (not is_super_admin) and document_path and (not vip_image) and (not audio_path):
        _doc_caption_check = re.sub(
            r"\[(?:Document Attached|File Attached|Forwarded|Media)[^\]]*\]",
            "",
            str(message or ""),
            flags=re.IGNORECASE,
        ).strip()
        if not _doc_caption_check and not str(quote_text or "").strip():
            doc_fname = os.path.basename(str(document_path))
            print(f"   📄 [Bare Document Hold] Uncaptioned document '{doc_fname}' from {sender} — holding unread for Daniel.")
            if not analysis_only:
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
            if hasattr(brain, "history") and brain.history:
                try:
                    brain.history.save_chat(contact, sender, f"[Document Attached: {doc_fname}]")
                except Exception:
                    pass
            AdminNotifier.queue_notification(
                f"📄 *Document Received (No Question) — Held Unread!*\n"
                f"From: *{sender}* ({contact})\n"
                f"File: `{doc_fname}`\n\n"
                f"👆 *Udo did not auto-reply or send a PDF back.* Check it manually.",
                meta=_dm_alert_meta(),
            )
            record_dm_silent_hold(contact, "manual_hold")
            return "[PERSONAL_ALARM]"

    # --- 3.5 ADMIN-ONLY FACE MEMORY (Nexus-prime DM ONLY — never learns from groups or non-admins) ---
    if is_super_admin and not analysis_only and not audio_path and not document_path:
        try:
            import face_memory
            _db_face = getattr(getattr(brain, "history", None), "db", None)
            if _db_face is None:
                from database import UdoDB
                _db_face = UdoDB()
            _fresh_face_img = vip_image if vip_image is not None else None
            _cached_face_img = (
                brain.get_last_image_cached(contact)
                if (_fresh_face_img is None and hasattr(brain, "get_last_image_cached"))
                else None
            )
            _q_has_img = bool(
                quote_text and any(tok in str(quote_text).lower() for tok in ("[image", "[photo", "photo sent"))
            )
            _face_action, _face_arg = face_memory.classify_admin_face_command(
                message=message,
                has_fresh_image=(_fresh_face_img is not None),
                has_quoted_or_recent_image=bool(_cached_face_img is not None and (_q_has_img or len(str(message or "").split()) <= 5)),
                decide_choice_fn=getattr(brain, "decide_choice", None),
            )
            if _face_action == "list":
                _faces = _db_face.list_known_faces()
                if not _faces:
                    _fmsg = "👤 No saved faces yet. Send a photo with their name as the caption (e.g. *youngdave*) or reply to a photo with *This is Udo*."
                else:
                    _by_name = {}
                    for _fr in _faces:
                        _k = _fr["name"]
                        _info = _by_name.setdefault(_k, {"total": 0, "emb": 0})
                        _info["total"] += 1
                        if _fr.get("embedding"):
                            _info["emb"] += 1
                    _lines = ["👤 *Saved Known Faces:*"]
                    for _nm, _st in _by_name.items():
                        _mode = f"{_st['emb']}/{_st['total']} local SFace" if _st["emb"] else "Vision ref only"
                        _lines.append(f"- *{_nm}*: {_st['total']} photo(s) ({_mode})")
                    _fmsg = "\n".join(_lines)
                paste_message(bot, _fmsg, reply_to_id=quote_id if should_quote else None)
                return "[ADMIN_FACE_LIST]"
            elif _face_action == "delete" and _face_arg:
                _removed = _db_face.delete_known_face(name=_face_arg)
                _fmsg = (
                    f"🗑️ Removed {_removed} saved face photo(s) for *{_face_arg}*."
                    if _removed > 0
                    else f"⚠️ No saved face found matching *{_face_arg}*."
                )
                paste_message(bot, _fmsg, reply_to_id=quote_id if should_quote else None)
                return "[ADMIN_FACE_DELETE]"
            elif _face_action == "enroll" and _face_arg:
                _enroll_img = _fresh_face_img if _fresh_face_img is not None else _cached_face_img
                if isinstance(_enroll_img, list):
                    _enroll_img = next((x for x in _enroll_img if x is not None), None)
                if _enroll_img is not None:
                    _res_f = face_memory.enroll_face(_db_face, _face_arg, _enroll_img, source="admin")
                    if _res_f.get("ok"):
                        if _res_f.get("embedding_saved"):
                            _mode_txt = "local SFace embedding + Vision reference thumbnail"
                        elif _res_f.get("model_status") == "sface_ready":
                            _mode_txt = "Vision reference thumbnail only (no clear frontal face detected for SFace)"
                        else:
                            _mode_txt = f"Vision reference thumbnail ({_res_f.get('model_status')})"
                        print(f"   👤 [FaceMemory] Admin enrolled '{_res_f['name']}' (emb={_res_f.get('embedding_saved')}, faces={_res_f.get('faces_detected')})")
                        paste_message(
                            bot,
                            f"✅ Saved *{_res_f['name']}* ({_mode_txt}).",
                            reply_to_id=quote_id if should_quote else None,
                        )
                        return "[ADMIN_FACE_ENROLLED]"
        except Exception as _face_err:
            print(f"   ⚠️ [FaceMemory] Admin handler error: {_face_err}")

    if analysis_only:
        if vip_image is not None and hasattr(brain, "analyze_inbound_image_for_memory"):
            brain.analyze_inbound_image_for_memory(
                vip_image,
                caption=message,
                chat_name=contact,
                sender=sender,
                is_group=False,
            )
        print(f"   ⏸️ [Paused Analysis | DM] '{contact}' analyzed/synced (auto-reply muted)")
        return "[PAUSED_ANALYZED]"

    print("   🧠 Udo is thinking (DM Mode)...")
    reply = brain.generate_reply(
        contact, sender, full_msg_context, True,
        quote_text=quote_text,
        image_data=img_to_analyze,
        document_path=document_path,
        audio_path=audio_path,
        is_group=False,
        quoted_msg_id=quoted_msg_id,
        abort_check=getattr(bot, "should_abort_reply", None),
    )

    # --- 5. EXECUTE REPLY (With Manual Takeover Guard, Silent Ignore, Closer Restraint & Financial Safety) ---
    # CRITICAL: If Daniel already replied manually while Udo was thinking/transcribing, abort silently
    # (NEVER mark unread or fire a misleading "Unreplied Message / Bot stayed silent" admin alert!).
    if not is_super_admin and hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
        print("   ✋ [DM] Owner already replied manually while Udo was thinking — stepping back quietly (no alert).")
        return "[OWNER_MANUAL_REPLY]"

    if reply and "[FESTIVE_SILENT]" in reply:
        print(f"   🎄 [DM Festive Skip] AI flagged festive/holiday message from {sender} — staying silent (left unread, no alert).")
        if not is_super_admin:
            record_dm_silent_hold(contact, "festive_wish")
        return "[FESTIVE_SILENT]"

    if not reply or "[IGNORE]" in reply or "[GAME_MANUAL_HOLD]" in reply:
        if reply and "[GAME_MANUAL_HOLD]" in reply:
            try:
                bot.mark_as_unread()
            except Exception:
                pass
            AdminNotifier.queue_notification(
                f"🎮 *eFootball Match Challenge!*\n"
                f"From: *{sender}* ({contact})\n"
                f"Msg: \"{message[:120]}\"\n\n"
                f"👆 *Udo held the chat unread.* Open your phone to drop code and play!",
                meta=_dm_alert_meta(),
            )
            if not is_super_admin:
                record_dm_silent_hold(contact, "manual_hold")
            return "[GAME_MANUAL_HOLD]"

        # If a newer DM from the same contact already arrived while thinking, drop this turn silently so the newer turn handles it cleanly!
        if callable(newer_dm_probe):
            try:
                if int(newer_dm_probe() or 0) > 0:
                    print(f"   ⏭️ [DM Superseded] Newer message arrived from {sender} while thinking — skipping ignore alert.")
                    return "[SUPERSEDED_BY_NEWER_DM]"
            except Exception:
                pass

        # If Gemini intentionally returned [IGNORE] on a short non-question acknowledgment/closer, stay quietly silent (NO fake error alert!)
        is_explicit_ignore = bool(reply and "[IGNORE]" in reply)
        msg_words = len(str(message or "").split())
        if is_explicit_ignore and (not has_attached_media) and ("?" not in str(message or "")) and (
            _is_benign_dm_closer(message) or msg_words <= 5
        ):
            print(f"   🤫 [DM Silent Close] AI chose [IGNORE] on short closing remark ('{message[:40]}') — staying quiet.")
            return "[CLOSER_SILENT]"

        # Genuine AI failure/outage OR ignored substantive question/message -> mark unread & notify Admin (non-admin DMs)
        if not reply:
            suffix = " Notifying Admin & marking unread." if not is_super_admin else ""
            print(f"   ⚠️ [DM Outage] All AI models failed or are on cooldown (returned empty) — staying silent.{suffix}")
        else:
            suffix = " Notifying Admin & marking unread." if not is_super_admin else ""
            print(f"   ⚠️ [DM Ignored] AI returned [IGNORE] on substantive DM.{suffix}")
        if not is_super_admin:
            try:
                bot.mark_as_unread()
            except Exception:
                pass
            alert_reason = (
                "All AI models were unavailable / on cooldown. Chat marked unread so you can reply manually."
                if not reply
                else "Bot stayed silent / ignored. Chat marked unread so you are aware."
            )
            AdminNotifier.queue_notification(
                f"⚠️ *Unreplied Message from {sender}* ({contact}):\n"
                f"\"{message[:160]}\"\n\n"
                f"👆 {alert_reason}",
                meta=_dm_alert_meta(),
            )
            record_dm_silent_hold(contact, "ai_outage")
        return None

    if "[SILENT_ALARM]" in reply or "[PERSONAL_ALARM]" in reply:
        is_personal_alarm = "[PERSONAL_ALARM]" in reply and "[SILENT_ALARM]" not in reply
        print(f"   🚨 {'Personal' if is_personal_alarm else 'Silent'} Alarm triggered. Suppressing WhatsApp reply & holding unread.")
        try:
            bot.mark_as_unread()
        except Exception:
            pass
        transcript_note = ""
        if audio_path and hasattr(brain, "get_last_audio_cached"):
            c_aud = brain.get_last_audio_cached(contact) or {}
            if c_aud.get("transcript"):
                transcript_note = f"\nVN Transcript: \"{str(c_aud['transcript'])[:180]}\""
        if not is_super_admin:
            hdr = "🚨 *Personal Info / Sensitive DM Held Unread!*" if is_personal_alarm else "🚨 *Sensitive / Financial DM Held Unread!*"
            AdminNotifier.queue_notification(
                f"{hdr}\n"
                f"From: *{sender}* ({contact})\n"
                f"Msg: \"{message[:140]}\"{transcript_note}\n\n"
                f"👆 *Udo suppressed reply & kept chat unread* for your manual response.",
                meta=_dm_alert_meta(),
            )
        if not is_super_admin:
            record_dm_silent_hold(contact, "manual_hold")
        return "[PERSONAL_ALARM]" if is_personal_alarm else "[SILENT_ALARM]"

    # --- HARD UNVERIFIED EMAIL FABRICATION BLOCKER (Never send invented/guessed emails!) ---
    if not is_super_admin:
        _dm_emails = re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", reply)
        if _dm_emails:
            _allowed_dm_pool = (
                f"{message or ''} {quote_text or ''} "
                + " ".join(str(x) for x in (getattr(Config, "VERIFIED_EMAILS", []) or []))
            ).lower()
            _unverified_dm = [em for em in _dm_emails if em.lower() not in _allowed_dm_pool]
            if _unverified_dm:
                print(f"   🛑 [Email Fabrication Guard] Blocked guessed email {_unverified_dm} to '{contact}' ({sender})!")
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
                AdminNotifier.queue_notification(
                    f"🚨 *Blocked Guessed Email to {sender}!*\n"
                    f"Chat: *{contact}* (DM)\n"
                    f"Msg: \"{str(message or '')[:140]}\"\n"
                    f"Blocked draft: \"{reply[:160]}\"\n\n"
                    f"👆 *Udo suppressed this reply & marked unread* so it never sends the wrong email. Send the exact one manually!",
                    meta=_dm_alert_meta(),
                )
                record_dm_silent_hold(contact, "manual_hold")
                return "[PERSONAL_ALARM]"

    # --- HARD VOICE-NOTE, VISUAL RECEIPT & OUTGOING CASH-PROMISE FINANCIAL GUARD ---
    if not is_super_admin:
        # 0) If an incoming DM voice note's transcript is about cards/CVV/payments/transfers/accounts -> hold unread & alert Admin!
        if audio_path and hasattr(brain, "get_last_audio_cached"):
            _vn_cache = brain.get_last_audio_cached(contact) or {}
            _vn_tr = str(_vn_cache.get("transcript") or "").strip()
            if _vn_tr and is_financial_or_payment_request(_vn_tr, quote_text=quote_text):
                print(f"   💰 [VN Financial Guard] Payment/card/account voice note from '{contact}' ({sender}). Holding unread & alerting Admin.")
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
                AdminNotifier.queue_notification(
                    f"💰 *Payment / Card Voice Note Held Unread!*\n"
                    f"From: *{sender}* ({contact})\n"
                    f"VN Transcript: \"{_vn_tr[:260]}\"\n\n"
                    f"👆 *Udo suppressed auto-reply so you handle card/payment/transfer details personally!*",
                    meta=_dm_alert_meta(_vn_tr[:160]),
                )
                record_dm_silent_hold(contact, "manual_hold")
                return "[SILENT_ALARM]"

        # A) If incoming DM photo is a bank/OPay/PalmPay/Moniepoint transfer receipt -> hold unread & alert Admin!
        if img_to_analyze and hasattr(brain, "get_image_analysis"):
            _vis_txt = str(brain.get_image_analysis(contact) or "")
            _vis_low = _vis_txt.lower()
            _is_receipt_img = bool(
                any(k in _vis_low for k in ("transaction receipt", "transfer receipt", "payment receipt", "successful transfer", "transaction no", "session id"))
                and any(b in _vis_low for b in ("opay", "palmpay", "moniepoint", "kuda", "gtbank", "zenith", "access", "uba", "first bank", "ngn", "₦", "recipient", "sender"))
            )
            if _is_receipt_img:
                print(f"   💰 [Visual Receipt Guard] Payment receipt detected in DM from '{contact}' ({sender}). Holding unread & alerting Admin.")
                try:
                    bot.mark_as_unread()
                except Exception:
                    pass
                AdminNotifier.queue_notification(
                    f"💰 *Payment Receipt Received — Held Unread!*\n"
                    f"From: *{sender}* ({contact})\n"
                    f"Caption: \"{str(message or '')[:120]}\"\n"
                    f"Receipt: {_vis_txt[:260]}\n\n"
                    f"👆 *Udo held silently so you confirm the bank alert personally before replying!*",
                    meta=_dm_alert_meta(),
                )
                record_dm_silent_hold(contact, "manual_hold")
                return "[SILENT_ALARM]"

        # B) Never allow Udo to autonomously promise sending/paying/transferring money or asking for bank/aza details
        _rep_low = str(reply or "").lower()
        _promises_cash_or_transfer = bool(
            re.search(
                r"\b(?:make\s+i\s+(?:send|transfer|pay|drop|paste)|"
                r"i['’]?ll\s+(?:send|transfer|pay|wire|credit|refund)|"
                r"i\s+(?:will|go)\s+(?:send|transfer|pay|wire|credit|refund)|"
                r"sending\s+(?:the\s+)?(?:money|cash|funds|transfer|it\s+now)|"
                r"(?:send|drop|paste)\s+(?:me\s+)?(?:your|ur)\s+(?:aza|acct|account|opay|palmpay|moniepoint|kuda))\b",
                _rep_low,
            )
            and re.search(
                r"\b(?:money|cash|transfer|pay|funds|aza|acct|account|opay|palmpay|moniepoint|kuda|ngn|naira|\d+\s*k)\b",
                _rep_low,
            )
        )
        if _promises_cash_or_transfer:
            print(f"   🛑 [Outgoing Financial Guard] Blocked autonomous money promise to '{contact}' ({sender}): '{reply[:90]}'")
            try:
                bot.mark_as_unread()
            except Exception:
                pass
            AdminNotifier.queue_notification(
                f"💰 *Blocked Autonomous Cash/Transfer Promise!*\n"
                f"To: *{sender}* ({contact})\n"
                f"Their Msg: \"{str(message or '')[:120]}\"\n"
                f"Blocked Draft: \"{reply[:160]}\"\n\n"
                f"👆 *Udo suppressed this reply & kept chat unread* so it never promises money without your go-ahead!",
                meta=_dm_alert_meta(),
            )
            record_dm_silent_hold(contact, "manual_hold")
            return "[SILENT_ALARM]"

        # C) Real-World / Physical-Presence & Family Action Guard (semantic via Gemini Decision 2 — zero whack-a-mole regexes)
        # Prevents lying to Mum/family/friends about physical presence, handing over phones, or confirming someone saw something.
        if (
            hasattr(brain, "decide_choice")
            and not re.search(r"\[(?:CREATE_PDF|GENERATE_IMAGE|ALERT_REPLY|QUOTE_REPLY|CROSS_CHAT_SEND)", str(reply or ""), re.IGNORECASE)
        ):
            _is_family_contact = bool(re.search(
                r"(?<![a-z])(?:mum|mummy|mumsy|mom|mommy|mother|dad|daddy|father|mama|papa|bro|sis|sister|brother|uncle|aunt|aunty|ife|nelson)(?![a-z])",
                f"{contact or ''} {sender or ''}".lower(),
            ))
            _rw_input = (
                f"Sender: {sender} (likely family: {_is_family_contact})\n"
                f"Incoming message: {str(message or '')[:300]}\n"
                f"Quoted context: {str(quote_text or '')[:200] or '(none)'}\n"
                f"Draft bot reply: {str(reply or '')[:420]}"
            )
            _rw_instr = (
                "Decide whether this WhatsApp DM should be HELD FOR DANIEL (HOLD_FOR_OWNER) or sent (SAFE_TO_SEND). "
                "A phone bot cannot see a room, hand a phone to someone, show something to a person beside Daniel, or know whether a real person read/saw something."
            )
            _rw_criteria = {
                "HOLD_FOR_OWNER": (
                    "Either the sender is asking Daniel to do something in the physical world (show/pass/hand a phone or file "
                    "to someone, go somewhere, call/visit someone, check on someone, or confirm whether a real person has "
                    "seen/read/received/done something) OR the draft reply fabricates a real-world physical presence, handoff, "
                    "or another person's state (e.g. 'he is right here', 'let me give him the phone', 'yes ma, he has seen it', "
                    "'I showed him', 'she is sleeping', 'I told her')."
                ),
                "SAFE_TO_SEND": (
                    "Normal text chat, greetings, jokes, banter, opinions, general knowledge, coding/homework help, or answering "
                    "directly from messages/media actually present in chat — without requesting a real-world physical action or "
                    "inventing claims about real people's physical presence or actions."
                ),
            }
            try:
                _rw_res = brain.decide_choice(
                    text_input=_rw_input,
                    instructions=_rw_instr,
                    criteria=_rw_criteria,
                    task_label="Real-World Guard",
                )
                if _rw_res and str(_rw_res.get("choice") or "").upper() == "HOLD_FOR_OWNER" and float(_rw_res.get("confidence") or 0.0) >= 0.65:
                    _rw_conf = float(_rw_res.get("confidence") or 0.0)
                    print(
                        f"   🏠 [Real-World Guard | {_rw_res.get('model')} K#{_rw_res.get('key_num')} | "
                        f"conf={_rw_conf:.2f}] Held DM from '{sender}' (blocked: '{reply[:80]}')"
                    )
                    try:
                        bot.mark_as_unread()
                    except Exception:
                        pass
                    AdminNotifier.queue_notification(
                        f"🏠 *Real-World / Family Action Held Unread!*\n"
                        f"From: *{sender}* ({contact})\n"
                        f"Msg: \"{str(message or '')[:140]}\"\n"
                        f"Blocked draft: \"{str(reply or '')[:160]}\"\n\n"
                        f"👆 *Udo held this silently* instead of making up a reply. Handle it manually!",
                        meta=_dm_alert_meta(),
                    )
                    record_dm_silent_hold(contact, "manual_hold")
                    return "[PERSONAL_ALARM]"
            except Exception as _rw_err:
                print(f"   ⚠️ [Real-World Guard] Skipped ({_rw_err})")

    # --- 5A. NEWER-MESSAGE SUPERSEDE GUARD (Never reply out-of-order underneath a newer DM!) ---
    if not is_super_admin and callable(newer_dm_probe):
        try:
            newer_cnt = int(newer_dm_probe() or 0)
        except Exception:
            newer_cnt = 0
        if newer_cnt > 0:
            if not has_attached_media:
                print(
                    f"   ⏭️ [DM Superseded] {newer_cnt} newer message(s) arrived from {sender} while thinking — "
                    f"holding stale reply so next turn answers the combined thought cleanly."
                )
                return "[SUPERSEDED_BY_NEWER_DM]"
            # For analyzed voice notes / images / docs, keep the reply but FORCE quoting that exact media bubble!
            should_quote = True

    # --- 5B. ON-DEMAND AI IMAGE GENERATION & PDF CREATION ---
    media_handled, media_result = deliver_generated_media(
        bot=bot,
        brain=brain,
        sender=sender,
        reply=reply,
        quote_id=quote_id if should_quote else None,
        is_admin=is_super_admin,
        admin_user_msg=message if is_super_admin else "",
        admin_quote_text=(quote_text or "") if is_super_admin else "",
        admin_quoted_msg_id=(quoted_msg_id or "") if is_super_admin else "",
    )
    if media_handled:
        return media_result
    reply = media_result
    if not reply or "[IGNORE]" in reply:
        return None

    word_count = len(reply.split())

    # Never send unsolicited auto-converted PDFs to non-admins (PDFs only go out via explicit [CREATE_PDF: ...])
    if is_super_admin and word_count > 900:
        try:
            from pdf_generator import PDFGenerator
            pdf_gen = PDFGenerator()
            pdf_path = pdf_gen.create_pdf(f"Response for {sender}", reply)
            print(f"   📄 Reply is long ({word_count} words). Converted to PDF: {pdf_path}")

            # Send PDF
            sent_pdf = bot.media_handler.send_attachment(
                pdf_path,
                caption="Check the PDF attachment.",
                reply_to_id=quote_id if should_quote else None,
                as_document=True,
            )
            if sent_pdf:
                pdf_fname = os.path.basename(pdf_path)
                try:
                    compact_body = re.sub(r"\s+", " ", str(reply or "")).strip()
                    if compact_body:
                        if hasattr(brain, "set_last_sent_pdf"):
                            brain.set_last_sent_pdf(
                                contact,
                                filename=pdf_fname,
                                title=f"Response for {sender}",
                                content=compact_body[:2400],
                            )
                        if hasattr(brain, "history") and brain.history:
                            brain.history.save_chat(
                                contact,
                                "System",
                                f"[Sent PDF Content: {pdf_fname} | Response for {sender}] {compact_body[:1300]}",
                            )
                except Exception:
                    pass
                return f"[PDF Sent: {pdf_fname}]"
            else:
                print("   ⚠️ PDF delivery failed. Falling back to sending original text response.")
        except Exception as e:
            print(f"   ❌ PDF Generation Failed: {e}")

    if not is_super_admin and hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
        print("   ✋ [DM] Owner already replied manually. Suppressing duplicate bot reply.")
        return "[OWNER_MANUAL_REPLY]"

    target_quote_el = quote_element if should_quote else None
    # --- ORIGINAL (COMMENTED OUT) ---
    # if is_super_admin:
    #     print(f"   🚀 Admin Detected ({sender}): Pasting Immediately.")
    #     success = paste_message(bot, reply, quote_el=target_quote_el)
    #     if not success:
    #         bot.send_msg(reply, quote_el=target_quote_el, reply_to_id=quote_id if should_quote else None, is_group=False)
    # else:
    #     delay = calculate_typing_delay(reply)
    #     print(f"   🤖 Generated: \"{reply[:50]}...\" (Length: {word_count} words)")
    #     bot.send_msg(reply, quote_el=target_quote_el, typing_time=delay, reply_to_id=quote_id if should_quote else None, is_group=False)

    # --- UPDATED: Dynamic Quoting with Verification Guard ---
    if is_super_admin:
        print(f"   🚀 Admin Detected ({sender}): Pasting Immediately (Quoting: {bool(target_quote_el)}).")
        success = paste_message(bot, reply, quote_el=target_quote_el, expected_quote_text=message if should_quote else None)
        if not success:
            bot.send_msg(reply, quote_el=target_quote_el, reply_to_id=quote_id if should_quote else None, is_group=False, expected_quote_text=message if should_quote else None)
    else:
        delay = calculate_typing_delay(reply)
        print(f"   🤖 Generated: \"{reply[:50]}...\" (Length: {word_count} words, Quoting: {bool(target_quote_el)})")
        bot.send_msg(reply, quote_el=target_quote_el, typing_time=delay, reply_to_id=quote_id if should_quote else None, is_group=False, expected_quote_text=message if should_quote else None)
        clear_dm_silent_hold(contact)

        if is_exact_location_request(message):
            header = (
                "⚠️ *Unknown Number Asked For Your Location*"
                if is_unknown_sender(contact)
                else "📍 *Exact Location / Pin Request*"
            )
            AdminNotifier.queue_notification(
                f"{header}\n"
                f"From: *{sender}* ({contact})\n"
                f"Msg: \"{message[:120]}\"\n"
                f"Udo replied: \"{reply[:100]}\"\n\n"
                f"👆 Reply directly on your phone if you actually want to share your exact building/classroom or drop a WhatsApp pin.",
                meta=_dm_alert_meta(),
            )
        elif is_external_link_action_request(message):
            direct_urls = brain.extract_urls(message) if hasattr(brain, "extract_urls") else []
            cached_link = brain.get_last_link_cached(contact) if hasattr(brain, "get_last_link_cached") else None
            link_url = (
                direct_urls[0]
                if direct_urls
                else ((cached_link or {}).get("youtube_url") or (cached_link or {}).get("url") or "")
            )
            if link_url:
                AdminNotifier.queue_notification(
                    f"🔔 *Link Action Requested (Like / Sub / Follow)*\n"
                    f"From: *{sender}* ({contact})\n"
                    f"Msg: \"{message[:120]}\"\n"
                    f"Link: {link_url}\n"
                    f"Udo replied: \"{reply[:100]}\"\n\n"
                    f"👆 Tap the link on your phone to actually like, subscribe, or follow!",
                    meta=_dm_alert_meta(),
                )

    return reply