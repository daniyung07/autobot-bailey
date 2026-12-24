package com.daniyung.projectbailey;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Person;
import android.app.RemoteInput;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Renders WhatsApp-style rich notifications for autonomous Udo bot replies:
 * - Shows WHO / which chat, WHICH quote/message triggered Udo, WHY Udo replied, and WHAT Udo sent
 * - Supports inline Quick Reply (RemoteInput) directly from the notification shade
 * - Supports 1-tap Unsend for everyone when a WhatsApp message ID is available
 * - Collapses multiple replies cleanly under a single grouped summary
 */
public final class ReplyNotificationHelper {

    public static final String CHANNEL_ID = "project_udo_bot_replies";
    public static final String GROUP_KEY = "com.daniyung.projectudo.BOT_REPLIES";
    public static final String ACTION_QUICK_REPLY = "com.daniyung.projectbailey.ACTION_QUICK_REPLY";
    public static final String ACTION_UNSEND = "com.daniyung.projectbailey.ACTION_UNSEND";
    public static final String ACTION_EDIT = "com.daniyung.projectbailey.ACTION_EDIT";
    public static final String KEY_QUICK_REPLY = "udo_quick_reply_text";
    public static final String KEY_EDIT_TEXT = "udo_edit_reply_text";

    public static final String EXTRA_REPLY_ID = "reply_id";
    public static final String EXTRA_CHAT_NAME = "chat_name";
    public static final String EXTRA_SENDER = "sender";
    public static final String EXTRA_IS_GROUP = "is_group";
    public static final String EXTRA_INCOMING_TEXT = "incoming_text";
    public static final String EXTRA_QUOTE_TEXT = "quote_text";
    public static final String EXTRA_REPLY_TEXT = "reply_text";
    public static final String EXTRA_REPLY_REASON = "reply_reason";
    public static final String EXTRA_REPLY_KIND = "reply_kind";
    public static final String EXTRA_SENT_MSG_ID = "sent_msg_id";
    public static final String EXTRA_STATUS = "status";
    public static final String EXTRA_WAT_TIME = "wat_time";
    public static final String EXTRA_CREATED_MS = "created_ms";
    public static final String EXTRA_OPEN_TAB = "open_dashboard_tab";

    private static final int SUMMARY_NOTIF_ID = 6099;
    private static final int NOTIF_BASE_ID = 6100;
    private static final int MAX_BURST_NOTIFS = 5;
    private static final AtomicBoolean POLL_RUNNING = new AtomicBoolean(false);

    public static final class ReplyPayload {
        public final int id;
        public final String chatName;
        public final String sender;
        public final boolean isGroup;
        public final String incomingText;
        public final String quoteText;
        public final String replyText;
        public final String replyReason;
        public final String replyKind;
        public final String sentMsgId;
        public final String status;
        public final String watTime;
        public final long createdMs;

        public ReplyPayload(
                int id,
                String chatName,
                String sender,
                boolean isGroup,
                String incomingText,
                String quoteText,
                String replyText,
                String replyReason,
                String replyKind,
                String sentMsgId,
                String status,
                String watTime,
                long createdMs
        ) {
            this.id = id;
            this.chatName = safe(chatName, "WhatsApp Chat");
            this.sender = safe(sender, this.chatName);
            this.isGroup = isGroup;
            this.incomingText = clean(incomingText);
            this.quoteText = clean(quoteText);
            this.replyText = safe(replyText, "(Reply sent)");
            this.replyReason = clean(replyReason);
            this.replyKind = safe(replyKind, "text");
            this.sentMsgId = clean(sentMsgId);
            this.status = clean(status);
            this.watTime = clean(watTime);
            this.createdMs = createdMs > 0 ? createdMs : System.currentTimeMillis();
        }

        public static ReplyPayload fromJson(JSONObject obj) {
            if (obj == null) return null;
            int id = obj.optInt("id", 0);
            if (id <= 0) return null;
            long createdSec = (long) obj.optDouble("created_at", 0.0);
            long createdMs = createdSec > 0 ? (createdSec * 1000L) : System.currentTimeMillis();
            return new ReplyPayload(
                    id,
                    obj.optString("chat_name", "WhatsApp Chat"),
                    obj.optString("sender", obj.optString("chat_name", "Contact")),
                    obj.optBoolean("is_group", false),
                    obj.optString("incoming_text", ""),
                    obj.optString("quote_text", ""),
                    obj.optString("reply_text", ""),
                    obj.optString("reply_reason", ""),
                    obj.optString("reply_kind", "text"),
                    obj.optString("sent_msg_id", ""),
                    obj.optString("status", ""),
                    obj.optString("wat_time", ""),
                    createdMs
            );
        }

        public static ReplyPayload fromIntent(Intent intent) {
            if (intent == null) return null;
            return new ReplyPayload(
                    intent.getIntExtra(EXTRA_REPLY_ID, 0),
                    intent.getStringExtra(EXTRA_CHAT_NAME),
                    intent.getStringExtra(EXTRA_SENDER),
                    intent.getBooleanExtra(EXTRA_IS_GROUP, false),
                    intent.getStringExtra(EXTRA_INCOMING_TEXT),
                    intent.getStringExtra(EXTRA_QUOTE_TEXT),
                    intent.getStringExtra(EXTRA_REPLY_TEXT),
                    intent.getStringExtra(EXTRA_REPLY_REASON),
                    intent.getStringExtra(EXTRA_REPLY_KIND),
                    intent.getStringExtra(EXTRA_SENT_MSG_ID),
                    intent.getStringExtra(EXTRA_STATUS),
                    intent.getStringExtra(EXTRA_WAT_TIME),
                    intent.getLongExtra(EXTRA_CREATED_MS, System.currentTimeMillis())
            );
        }

        public void writeToIntent(Intent intent) {
            intent.putExtra(EXTRA_REPLY_ID, id);
            intent.putExtra(EXTRA_CHAT_NAME, chatName);
            intent.putExtra(EXTRA_SENDER, sender);
            intent.putExtra(EXTRA_IS_GROUP, isGroup);
            intent.putExtra(EXTRA_INCOMING_TEXT, incomingText);
            intent.putExtra(EXTRA_QUOTE_TEXT, quoteText);
            intent.putExtra(EXTRA_REPLY_TEXT, replyText);
            intent.putExtra(EXTRA_REPLY_REASON, replyReason);
            intent.putExtra(EXTRA_REPLY_KIND, replyKind);
            intent.putExtra(EXTRA_SENT_MSG_ID, sentMsgId);
            intent.putExtra(EXTRA_STATUS, status);
            intent.putExtra(EXTRA_WAT_TIME, watTime);
            intent.putExtra(EXTRA_CREATED_MS, createdMs);
        }

        public ReplyPayload withStatus(String newStatus) {
            return new ReplyPayload(
                    id, chatName, sender, isGroup, incomingText, quoteText,
                    replyText, replyReason, replyKind, sentMsgId, newStatus, watTime, createdMs
            );
        }

        public ReplyPayload withReplyText(String newReplyText, String newStatus) {
            return new ReplyPayload(
                    id, chatName, sender, isGroup, incomingText, quoteText,
                    newReplyText, replyReason, replyKind, sentMsgId, newStatus, watTime, createdMs
            );
        }
    }

    private static String clean(String s) {
        return s == null ? "" : s.trim();
    }

    private static String safe(String s, String fallback) {
        String c = clean(s);
        return c.isEmpty() ? fallback : c;
    }

    private static String clip(String s, int maxLen) {
        String c = clean(s);
        if (c.length() <= maxLen) return c;
        return c.substring(0, Math.max(1, maxLen - 1)).trim() + "…";
    }

    public static int notifIdForReply(int replyId) {
        int abs = Math.abs(replyId);
        return NOTIF_BASE_ID + (abs % 850);
    }

    public static boolean canPostNotifications(Context ctx) {
        if (ctx == null) return false;
        if (Build.VERSION.SDK_INT >= 33) {
            return ctx.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
        }
        return true;
    }

    public static void ensureChannel(Context ctx) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            NotificationChannel existing = nm.getNotificationChannel(CHANNEL_ID);
            if (existing != null) return;
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID,
                    "Udo Bot Replies",
                    NotificationManager.IMPORTANCE_HIGH
            );
            ch.setDescription("WhatsApp-style alerts showing what Udo replied, why, and which quote/sender — with Quick Reply and Unsend.");
            ch.enableVibration(true);
            ch.setVibrationPattern(new long[]{0L, 110L, 60L, 110L});
            ch.setShowBadge(true);
            ch.setLockscreenVisibility(Notification.VISIBILITY_PRIVATE);
            nm.createNotificationChannel(ch);
        }
    }

    /**
     * Background poll called by LocationSyncService (24/7) and MainActivity (foreground).
     * Never spams historical replies on first run — seeds cursor first, then notifies new rows only.
     */
    public static void pollAndNotify(Context ctx) {
        if (ctx == null) return;
        Context app = ctx.getApplicationContext();
        if (!Prefs.isLoggedIn(app) || !Prefs.isReplyAlertsEnabled(app)) return;
        if (!"owner".equalsIgnoreCase(Prefs.getRole(app))) return;
        if (!canPostNotifications(app)) return;
        if (!POLL_RUNNING.compareAndSet(false, true)) return;

        try {
            if (!Prefs.isReplyCursorSeeded(app)) {
                ApiClient.ApiResult seedRes = ApiClient.getBotRepliesLatest(app, 1);
                if (seedRes.ok) {
                    JSONObject counts = seedRes.json.optJSONObject("counts");
                    int latestId = counts != null ? counts.optInt("latest_id", 0) : 0;
                    if (latestId <= 0) {
                        JSONArray arr = seedRes.json.optJSONArray("replies");
                        if (arr != null && arr.length() > 0 && arr.optJSONObject(0) != null) {
                            latestId = arr.optJSONObject(0).optInt("id", 0);
                        }
                    }
                    Prefs.setLastNotifiedReplyId(app, Math.max(0, latestId));
                    Prefs.setReplyCursorSeeded(app, true);
                }
                return;
            }

            int lastId = Prefs.getLastNotifiedReplyId(app);
            ApiClient.ApiResult res = ApiClient.getBotRepliesAfter(app, Math.max(0, lastId), 15);
            if (!res.ok) return;

            JSONArray arr = res.json.optJSONArray("replies");
            if (arr == null || arr.length() == 0) return;

            List<ReplyPayload> incoming = new ArrayList<>();
            int maxSeen = lastId;
            for (int i = 0; i < arr.length(); i++) {
                ReplyPayload item = ReplyPayload.fromJson(arr.optJSONObject(i));
                if (item == null) continue;
                if (item.id > maxSeen) maxSeen = item.id;
                if (item.id > lastId) {
                    incoming.add(item);
                }
            }

            if (incoming.isEmpty()) {
                if (maxSeen > lastId) Prefs.setLastNotifiedReplyId(app, maxSeen);
                return;
            }

            Collections.sort(incoming, Comparator.comparingInt(a -> a.id));
            int startIdx = Math.max(0, incoming.size() - MAX_BURST_NOTIFS);
            for (int i = startIdx; i < incoming.size(); i++) {
                showReplyNotification(app, incoming.get(i), null, false);
            }
            Prefs.setLastNotifiedReplyId(app, maxSeen);
            updateSummaryNotification(app, incoming.get(incoming.size() - 1));
        } catch (Exception ignored) {
        } finally {
            POLL_RUNNING.set(false);
        }
    }

    public static void showTestNotification(Context ctx) {
        if (ctx == null || !canPostNotifications(ctx)) return;
        String nowWat = new SimpleDateFormat("hh:mm a 'WAT'", Locale.US).format(new Date());
        ReplyPayload sample = new ReplyPayload(
                -9001,
                "Young Dave",
                "Young Dave",
                false,
                "Bro where you dey right now?",
                "I'm heading to class by 2",
                "im in my lodge chilling, you?",
                "Quoted message reply · TEST",
                "text",
                "",
                "",
                nowWat,
                System.currentTimeMillis()
        );
        showReplyNotification(ctx, sample, null, false);
    }

    private static String inferWhyLabel(ReplyPayload r) {
        if (!r.replyReason.isEmpty()) return r.replyReason;
        switch (r.replyKind.toLowerCase(Locale.US)) {
            case "voice_note": return "Voice note reply";
            case "image": return "Image / screenshot reply";
            case "video": return "Video reply";
            case "sticker": return "Sticker reply";
            case "pdf": return "Generated PDF";
            case "document": return "Document reply";
            case "reaction": return "Emoji reaction";
            case "missed_call": return "Missed call follow-up";
            default: return r.isGroup ? "Group auto-reply" : "DM auto-reply";
        }
    }

    private static String buildIncomingPreview(ReplyPayload r) {
        StringBuilder sb = new StringBuilder();
        if (!r.quoteText.isEmpty()) {
            sb.append("↩ \"").append(clip(r.quoteText, 100)).append("\"");
            if (!r.incomingText.isEmpty()) sb.append("\n");
        }
        if (!r.incomingText.isEmpty()) {
            sb.append(clip(r.incomingText, 220));
        } else if (r.quoteText.isEmpty()) {
            switch (r.replyKind.toLowerCase(Locale.US)) {
                case "voice_note": sb.append("🎙️ Voice note"); break;
                case "image": sb.append("🖼️ Photo / screenshot"); break;
                case "video": sb.append("🎬 Video"); break;
                case "sticker": sb.append("🎭 Sticker"); break;
                case "document": sb.append("📄 Document"); break;
                default: sb.append("(New message)"); break;
            }
        }
        return sb.toString();
    }

    private static String buildBotHeaderLabel(ReplyPayload r) {
        if ("auto_deleted".equals(r.status)) return "🛡️ Udo · Auto-Unsent";
        if ("deleted".equals(r.status)) return "🗑️ Udo · Unsent";
        if ("edited".equals(r.status)) return "✏️ Udo · Edited";
        return "🤖 Udo";
    }

    public static void showReplyNotification(
            Context ctx,
            ReplyPayload r,
            String ownerFeedbackLine,
            boolean silentUpdate
    ) {
        if (ctx == null || r == null || !canPostNotifications(ctx)) return;
        ensureChannel(ctx);
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        ThemePalette palette = ThemePalette.of(Prefs.isDarkTheme(ctx), Prefs.getEffectiveBgPack(ctx));
        int accentColor = palette.green;
        int notifId = notifIdForReply(r.id);
        String why = inferWhyLabel(r);
        String incomingLine = buildIncomingPreview(r);
        String botHeader = buildBotHeaderLabel(r);
        String timeBit = !r.watTime.isEmpty() ? r.watTime.replace(" WAT", "") : "";
        String subText = timeBit.isEmpty() ? why : (timeBit + " · " + why);

        int immutFlags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M ? PendingIntent.FLAG_IMMUTABLE : 0);
        int mutFlags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S ? PendingIntent.FLAG_MUTABLE : 0);

        Intent openIntent = new Intent(ctx, MainActivity.class);
        openIntent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        openIntent.putExtra(EXTRA_OPEN_TAB, "monitor");
        PendingIntent contentPi = PendingIntent.getActivity(ctx, 30000 + Math.abs(r.id % 5000), openIntent, immutFlags);

        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(ctx, CHANNEL_ID)
                : new Notification.Builder(ctx);

        builder.setSmallIcon(R.drawable.ic_notif_udo)
                .setColor(accentColor)
                .setContentTitle(r.isGroup ? r.chatName : r.sender)
                .setContentText(clip(botHeader + ": " + r.replyText, 120))
                .setSubText(clip(subText, 64))
                .setWhen(r.createdMs)
                .setShowWhen(true)
                .setAutoCancel(true)
                .setOnlyAlertOnce(silentUpdate)
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setVisibility(Notification.VISIBILITY_PRIVATE)
                .setGroup(GROUP_KEY)
                .setContentIntent(contentPi);

        Notification.Builder publicVer = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(ctx, CHANNEL_ID)
                : new Notification.Builder(ctx);
        builder.setPublicVersion(
                publicVer.setSmallIcon(R.drawable.ic_notif_udo)
                        .setColor(accentColor)
                        .setContentTitle("Project Udo")
                        .setContentText("New bot reply activity")
                        .build()
        );

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            Person mePerson = new Person.Builder().setName("You").build();
            Person senderPerson = new Person.Builder()
                    .setName(r.sender + (why.isEmpty() ? "" : " · " + clip(why, 30)))
                    .build();
            Person udoPerson = new Person.Builder()
                    .setName(botHeader)
                    .setBot(true)
                    .build();

            Notification.MessagingStyle style = new Notification.MessagingStyle(mePerson)
                    .setConversationTitle(r.isGroup ? r.chatName : null)
                    .setGroupConversation(r.isGroup);

            style.addMessage(incomingLine, Math.max(0L, r.createdMs - 1500L), senderPerson);
            style.addMessage(clip(r.replyText, 400), r.createdMs, udoPerson);
            if (ownerFeedbackLine != null && !ownerFeedbackLine.trim().isEmpty()) {
                style.addMessage(ownerFeedbackLine.trim(), System.currentTimeMillis(), mePerson);
            }
            builder.setStyle(style);
        } else {
            StringBuilder big = new StringBuilder();
            big.append(r.sender).append(" (").append(why).append("):\n")
                    .append(incomingLine)
                    .append("\n\n").append(botHeader).append(":\n")
                    .append(clip(r.replyText, 380));
            if (ownerFeedbackLine != null && !ownerFeedbackLine.trim().isEmpty()) {
                big.append("\n\n").append(ownerFeedbackLine.trim());
            }
            builder.setStyle(new Notification.BigTextStyle().bigText(big.toString()).setSummaryText(why));
        }

        // Real replies (id > 0) get inline Quick Reply + Unsend buttons
        if (r.id > 0) {
            String replyHint = r.isGroup
                    ? ("Quote " + clip(r.sender, 18) + " in " + clip(r.chatName, 18) + "…")
                    : ("Reply to " + clip(r.chatName, 24) + "…");

            RemoteInput remoteInput = new RemoteInput.Builder(KEY_QUICK_REPLY)
                    .setLabel(replyHint)
                    .build();
            Intent replyIntent = new Intent(ctx, BotReplyActionReceiver.class);
            replyIntent.setAction(ACTION_QUICK_REPLY);
            r.writeToIntent(replyIntent);
            PendingIntent replyPi = PendingIntent.getBroadcast(
                    ctx,
                    10000 + Math.abs(r.id % 5000),
                    replyIntent,
                    mutFlags
            );
            Notification.Action replyAction = new Notification.Action.Builder(
                    R.drawable.ic_notif_udo,
                    "Reply",
                    replyPi
            )
                    .addRemoteInput(remoteInput)
                    .setAllowGeneratedReplies(false)
                    .build();
            builder.addAction(replyAction);

            boolean isDeleted = "deleted".equals(r.status) || "auto_deleted".equals(r.status);
            if (!r.sentMsgId.isEmpty() && !isDeleted) {
                // Inline Edit (text replies only; WhatsApp allows edits for ~15 mins after sending)
                if ("text".equalsIgnoreCase(r.replyKind) || "scheduled".equalsIgnoreCase(r.replyKind)) {
                    RemoteInput editInput = new RemoteInput.Builder(KEY_EDIT_TEXT)
                            .setLabel("Edit: " + clip(r.replyText, 40))
                            .build();
                    Intent editIntent = new Intent(ctx, BotReplyActionReceiver.class);
                    editIntent.setAction(ACTION_EDIT);
                    r.writeToIntent(editIntent);
                    PendingIntent editPi = PendingIntent.getBroadcast(
                            ctx,
                            40000 + Math.abs(r.id % 5000),
                            editIntent,
                            mutFlags
                    );
                    builder.addAction(new Notification.Action.Builder(0, "Edit", editPi)
                            .addRemoteInput(editInput)
                            .setAllowGeneratedReplies(false)
                            .build());
                }

                Intent unsendIntent = new Intent(ctx, BotReplyActionReceiver.class);
                unsendIntent.setAction(ACTION_UNSEND);
                r.writeToIntent(unsendIntent);
                PendingIntent unsendPi = PendingIntent.getBroadcast(
                        ctx,
                        20000 + Math.abs(r.id % 5000),
                        unsendIntent,
                        immutFlags
                );
                builder.addAction(new Notification.Action.Builder(0, "Unsend", unsendPi).build());
            }
        } else {
            // Test notification also shows working-looking Quick Reply demo input
            RemoteInput remoteInput = new RemoteInput.Builder(KEY_QUICK_REPLY)
                    .setLabel("Preview quick reply…")
                    .build();
            Intent replyIntent = new Intent(ctx, BotReplyActionReceiver.class);
            replyIntent.setAction(ACTION_QUICK_REPLY);
            r.writeToIntent(replyIntent);
            PendingIntent replyPi = PendingIntent.getBroadcast(ctx, 19999, replyIntent, mutFlags);
            builder.addAction(new Notification.Action.Builder(R.drawable.ic_notif_udo, "Reply", replyPi)
                    .addRemoteInput(remoteInput)
                    .setAllowGeneratedReplies(false)
                    .build());
        }

        nm.notify(notifId, builder.build());
    }

    private static void updateSummaryNotification(Context ctx, ReplyPayload latest) {
        if (ctx == null || latest == null || !canPostNotifications(ctx)) return;
        NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;

        ThemePalette palette = ThemePalette.of(Prefs.isDarkTheme(ctx), Prefs.getEffectiveBgPack(ctx));
        int immutFlags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M ? PendingIntent.FLAG_IMMUTABLE : 0);
        Intent openIntent = new Intent(ctx, MainActivity.class);
        openIntent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        openIntent.putExtra(EXTRA_OPEN_TAB, "monitor");
        PendingIntent contentPi = PendingIntent.getActivity(ctx, 30999, openIntent, immutFlags);

        Notification.Builder sum = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(ctx, CHANNEL_ID)
                : new Notification.Builder(ctx);
        sum.setSmallIcon(R.drawable.ic_notif_udo)
                .setColor(palette.green)
                .setContentTitle("Udo Bot Replies")
                .setContentText(clip(latest.chatName + ": " + latest.replyText, 100))
                .setStyle(new Notification.InboxStyle()
                        .setSummaryText("Project Udo replies"))
                .setGroup(GROUP_KEY)
                .setGroupSummary(true)
                .setOnlyAlertOnce(true)
                .setAutoCancel(true)
                .setContentIntent(contentPi);

        nm.notify(SUMMARY_NOTIF_ID, sum.build());
    }
}
