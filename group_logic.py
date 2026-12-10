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


def _decide_reply_from_intent(intent, engagement_score=0.5, level="balanced", warm_recent=False):
    """Determines if the bot should reply based on intent, learned group engagement, and live settings."""
    probabilities = {
        "ACADEMIC": 0.55,
        "CHALLENGE": 0.90,
        "ROAST_BOT": 0.95,
        "REQUEST": 0.65,
        "QUESTION": 0.50,
        "ROAST_OTHER": 0.35,
        "STORY": 0.30,
        "NOISE": 0.0,
    }
    base = probabilities.get(intent, 0.0)
    if base <= 0.0:
        return False

    level_mult = {"chill": 0.65, "balanced": 1.0, "active": 1.45}.get(str(level or "balanced").lower(), 1.0)
    # Scale gently with learned engagement (0.30 -> ~0.75x, 1.0 -> 1.15x)
    score_mult = 0.65 + (0.50 * min(1.0, max(0.0, float(engagement_score or 0.0))))
    warm_bonus = 0.28 if warm_recent else 0.0

    chance = min(0.95, max(0.05, (base * level_mult * score_mult) + warm_bonus))
    return random.random() < chance


def handle_group(bot, brain, group_name, sender, message, vip_image, quote_element=None, quote_text=None,
                 is_quote_reply_to_me=False, is_target_group=False, document_path=None, audio_path=None,
                 quote_id=None, engagement_profile=None, bot_settings=None):
    msg_lower = message.lower()

    # --- 0. IGNORE BOTS & MEDIA ARTIFACTS & @ALL PINGS ---
    if "meta ai" in sender.lower() or "media-cancel" in msg_lower:
        return None

    if "@all" in msg_lower or "@ everyone" in msg_lower:
        if not any(nick.lower() in msg_lower for nick in Config.MY_NICKNAMES):
            print("   📢 General @all ping detected. Ignoring.")
            return None

    profile = engagement_profile if isinstance(engagement_profile, dict) else {}
    settings = bot_settings if isinstance(bot_settings, dict) else (
        Config.get_bot_settings() if hasattr(Config, "get_bot_settings") else {}
    )
    manual_mode = str(profile.get("manual_mode") or "auto").lower()
    learned_score = float(profile.get("learned_score") or 0.0)
    warm_recent = bool(profile.get("warm_recent", False))
    auto_learn_on = bool(settings.get("auto_learn_groups", True))
    engagement_level = str(settings.get("group_engagement") or "balanced").lower()

    # Respect explicit Mute override completely
    if manual_mode == "muted":
        return None

    # --- 1. MENTION CHECK ---
    is_mentioned, trigger_reason = _is_bot_mentioned(message, is_quote_reply_to_me)

    # --- 2. LEARNED / CONFIGURED GROUP ENGAGEMENT FILTER ---
    if manual_mode == "active":
        is_engaged_group = True
        effective_score = max(0.85, learned_score)
    elif manual_mode == "mentions_only":
        is_engaged_group = False
        effective_score = 0.0
    else:
        # Auto mode: engage if Udo learned you casually chat here (score >= 0.30) OR it's a seeded target group
        learned_active = auto_learn_on and (learned_score >= 0.30 or warm_recent)
        is_engaged_group = bool(learned_active or is_target_group)
        effective_score = max(learned_score, 0.55 if is_target_group else 0.0)

    if not is_mentioned and not is_engaged_group:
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
        if "[sticker]" in msg_lower:
            return None
        print(f"   🧠 Analyzing Intent for '{group_name}' (score={effective_score:.2f}, warm={warm_recent}, level={engagement_level}): '{message[:30]}...'")
        intent = get_ai_intent(brain, group_name, message, sender, quote_text)
        print(f"   📊 AI Verdict: {intent}")
        should_reply = _decide_reply_from_intent(
            intent,
            engagement_score=effective_score,
            level=engagement_level,
            warm_recent=warm_recent,
        )

    # --- 5. EXECUTE REPLY ---
    if should_reply:
        if "[sticker]" in msg_lower and not is_mentioned:
            return None

        # Build Context
        full_context = message
        if not is_mentioned and intent:
            full_context += f" [System Note: You decided to reply in this casual group because you detected this as a {intent}.]"

        img_to_analyze = vip_image if vip_image else (bot.get_last_image() if ("[Image Attached]" in message and not brain.get_image_analysis(group_name)) else None)
        if vip_image:
            full_context += " [Image Attached]"

        print("   🧠 Udo is thinking (Group Mode)...")

        reply = brain.generate_reply(
            group_name,
            sender,
            full_context,
            True,
            quote_text=quote_text,
            image_data=img_to_analyze,
            document_path=document_path,
            audio_path=audio_path,
            is_group=True,
            group_engaged=(is_engaged_group or is_mentioned),
        )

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