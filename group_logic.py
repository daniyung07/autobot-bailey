import os
import random
import re
from config import Config
from dm_logic import calculate_typing_delay
from alarm_system import trigger_custom_alarm


def clean_name(text):
    return ''.join(char.lower() for char in text if char.isalnum())


def get_ai_intent(brain, group_name, message, sender, quote_text=None):
    """
    Uses the Brain (LLM) to classify the message context purely by meaning.
    Now includes the last 5 messages of history so it understands the ongoing conversation!
    """
    if len(message.strip()) < 2: return "NOISE"

    # Fetch the last 5 messages to understand the room's current topic
    recent_history = brain.history.get_full_context(group_name, limit=5)

    extra_context = ""
    if recent_history:
        extra_context += f"\n[Recent Chat History for context:\n{recent_history.strip()}]\n"
    if quote_text:
        extra_context += f"\n[Context: User is replying to a message that said: \"{quote_text}\"]"

    prompt = (
        f"You are the group bot named {Config.MY_NAME} (aka {', '.join(Config.MY_NICKNAMES)}).\n"
        f"Analyze this short message from {sender} in a Student/Gamer group chat.{extra_context}\n"
        f"Current Message: \"{message}\"\n\n"
        "Classify the CURRENT message into ONE category (consider the recent history to avoid misinterpreting banter):\n"
        "1. ACADEMIC (Homework, Code, Science logic, Math, Assignments - ANY subject or intellectual question)\n"
        "2. CHALLENGE (User wants to play a game NOW, asking for code, or matchmaking)\n"
        "3. REQUEST (User needs help, urgent attention, or a favor)\n"
        "4. QUESTION (User is asking a general question to the group)\n"
        "5. ROAST_BOT (User is teasing, insulting, or attacking YOU/The Bot specifically)\n"
        "6. ROAST_OTHER (User is teasing or roasting someone else in the group)\n"
        "7. STORY (User is sharing a past event, discussing a real-life football match, or making a general statement. e.g. 'Man U is losing', 'I played yesterday')\n"
        "8. NOISE (Short slang, laughter, greetings without substance, or irrelevant)\n\n"
        "Output ONLY the category name."
    )

    try:
        if hasattr(brain, '_safe_generate'):
            response = brain._safe_generate(prompt)
            if response:
                cleaned_response = response.strip().upper().replace(".", "")

                # Fallback mapping if AI gets verbose
                intents = ["ACADEMIC", "CHALLENGE", "REQUEST", "ROAST_BOT", "ROAST_OTHER", "QUESTION", "STORY", "NOISE"]
                for intent in intents:
                    if intent in cleaned_response: return intent
                if "ROAST" in cleaned_response: return "ROAST_BOT"

                return "NOISE"
    except:
        pass

    return "NOISE"


def _is_bot_mentioned(message, is_quote_reply_to_me):
    """Checks if the bot was explicitly tagged, mentioned, or replied to."""
    if is_quote_reply_to_me:
        return True, "Quote Reply"

    msg_lower = message.lower()

    # Check Explicit @Tag
    for nick in Config.MY_NICKNAMES:
        if re.search(rf"@\s*{re.escape(nick.lower())}\b", msg_lower):
            return True, f"@Tag ({nick})"

    # Check Plain Name
    for nick in Config.MY_NICKNAMES:
        if re.search(rf"\b{re.escape(nick.lower())}\b", msg_lower):
            return True, f"Nickname ({nick})"

    return False, None


def _passes_security_and_bans(bot, group_name, sender, message, is_mentioned):
    """Checks for malicious links or banned conversational topics."""
    msg_lower = message.lower()

    # 1. LINK SECURITY
    if "https://" in msg_lower or "http://" in msg_lower or "chat.whatsapp.com" in msg_lower:
        sender_clean = clean_name(sender)
        is_vip_sender = any(clean_name(vip) in sender_clean for vip in Config.VIP_PEOPLE)

        if is_mentioned or is_vip_sender:
            reason = "TAGGED" if is_mentioned else "VIP SENDER"
            print(f"   🚨 Link detected ({reason}) from {sender}. Triggering Alarm.")
            trigger_custom_alarm(bot, f"🚨 LINK DETECTED ({reason})!\nGroup: {group_name}\nFrom: {sender}")
        return False

    # 2. BANNED TOPICS CHECK
    if any(b in msg_lower for b in Config.BANNED_INPUTS):
        return False

    return True


def _decide_reply_from_intent(intent):
    """Determines if the bot should reply based on the calculated AI intent probability."""
    probabilities = {
        "ACADEMIC": 0.5,
        "CHALLENGE": 0.9,
        "ROAST_BOT": 0.9,
        "REQUEST": 0.6,
        "QUESTION": 0.4,
        "ROAST_OTHER": 0.2,
        "STORY": 0.1,
        "NOISE": 0.0
    }
    chance = probabilities.get(intent, 0.0)
    return random.random() < chance


def handle_group(bot, brain, group_name, sender, message, vip_image, quote_element=None, quote_text=None,
                 is_quote_reply_to_me=False, is_target_group=False, document_path=None, audio_path=None, quote_id=None):
    msg_lower = message.lower()

    # --- 0. IGNORE BOTS & MEDIA ARTIFACTS & @ALL PINGS ---
    if "meta ai" in sender.lower() or "media-cancel" in msg_lower:
        return None

    if "@all" in msg_lower or "@ everyone" in msg_lower:
        if not any(nick.lower() in msg_lower for nick in Config.MY_NICKNAMES):
            print("   📢 General @all ping detected. Ignoring.")
            return None

    # --- 1. MENTION CHECK ---
    is_mentioned, trigger_reason = _is_bot_mentioned(message, is_quote_reply_to_me)

    # --- 2. TARGET GROUP FILTER ---
    if not is_mentioned and not is_target_group:
        return None

    # --- 3. SECURITY & BANS ---
    if not _passes_security_and_bans(bot, group_name, sender, message, is_mentioned):
        return None

    # --- 4. INTENT ANALYSIS & DECISION ---
    should_reply = False
    intent = None

    if is_mentioned:
        should_reply = True
        print(f"   🎯 Triggered: Direct Mention ({trigger_reason})")
    else:
        print(f"   🧠 Analyzing Intent for: '{message[:30]}...'")
        # Now passing group_name so the AI can fetch the recent context!
        intent = get_ai_intent(brain, group_name, message, sender, quote_text)
        print(f"   📊 AI Verdict: {intent}")
        should_reply = _decide_reply_from_intent(intent)

    # --- 5. EXECUTE REPLY ---
    if should_reply:
        if "[sticker]" in msg_lower and not is_mentioned:
            return None

        # Build Context
        full_context = message
        if not is_mentioned and intent:
            full_context += f" [System Note: You decided to reply because you detected this as a {intent}.]"

        # --- ORIGINAL (COMMENTED OUT) ---
        # img_to_analyze = vip_image if vip_image else (bot.get_last_image() if "Image" in message else None)

        # --- UPDATED: Single-Run Visual Scan (Zero-Cost Memory Retention) ---
        img_to_analyze = vip_image if vip_image else (bot.get_last_image() if ("[Image Attached]" in message and not brain.get_image_analysis(group_name)) else None)
        if vip_image:
            full_context += " [Image Attached]"

        print("   🧠 Udo is thinking (Group Mode)...")

        reply = brain.generate_reply(group_name, sender, full_context, True, quote_text=quote_text,
                                     image_data=img_to_analyze, document_path=document_path, audio_path=audio_path,
                                     is_group=True)

        if reply and "[IGNORE]" not in reply:
            if "[PERSONAL_ALARM]" in reply or "[SILENT_ALARM]" in reply:
                print(f"   🚨 Alarm tag found in group. Suppressing WhatsApp reply.")
                if "[SILENT_ALARM]" in reply:
                    bot.mark_as_unread()
                return reply
                
            from dm_logic import deliver_generated_media
            media_handled, media_result = deliver_generated_media(
                bot=bot,
                brain=brain,
                sender=sender,
                reply=reply,
                quote_id=quote_id,
                is_admin=False,
            )
            if media_handled:
                return media_result
            reply = media_result
            if not reply or "[IGNORE]" in reply:
                return None

            word_count = len(reply.split())
            if word_count > 150:
                try:
                    from pdf_generator import PDFGenerator
                    pdf_gen = PDFGenerator()
                    pdf_path = pdf_gen.create_pdf(f"Response for {sender}", reply)
                    print(f"   📄 Reply is long ({word_count} words). Converted to PDF: {pdf_path}")

                    # Send PDF
                    sent_pdf = bot.media_handler.send_attachment(
                        pdf_path,
                        caption="Check the PDF attachment.",
                        reply_to_id=quote_id,
                        as_document=True,
                    )
                    if sent_pdf:
                        return f"[PDF Sent: {os.path.basename(pdf_path)}]"
                    else:
                        print("   ⚠️ PDF delivery failed. Falling back to sending original text response.")
                except Exception as e:
                    print(f"   ❌ PDF Generation Failed: {e}")

            if hasattr(bot, "should_abort_reply") and bot.should_abort_reply():
                print("   ✋ [Group] Owner already replied manually. Suppressing duplicate bot reply.")
                return "[OWNER_MANUAL_REPLY]"

            print(f"   💬 Generated: \"{reply}\"")
            delay = calculate_typing_delay(reply)
            bot.send_msg(reply, quote_el=quote_element, typing_time=delay, reply_to_id=quote_id, is_group=True)
            return reply

    return None