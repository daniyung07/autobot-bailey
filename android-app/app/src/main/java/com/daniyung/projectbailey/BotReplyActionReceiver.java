package com.daniyung.projectbailey;

import android.app.RemoteInput;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.Bundle;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * Handles inline Quick Reply (RemoteInput) and 1-tap Unsend actions directly from the
 * Android notification shade — zero need to open the app.
 */
public class BotReplyActionReceiver extends BroadcastReceiver {

    private static final ExecutorService ACTION_EXEC = Executors.newSingleThreadExecutor();

    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || intent.getAction() == null) return;
        final Context appCtx = context.getApplicationContext();
        final String action = intent.getAction();
        final ReplyNotificationHelper.ReplyPayload payload = ReplyNotificationHelper.ReplyPayload.fromIntent(intent);
        if (payload == null) return;

        if (ReplyNotificationHelper.ACTION_QUICK_REPLY.equals(action)) {
            Bundle remoteInput = RemoteInput.getResultsFromIntent(intent);
            CharSequence rawReply = remoteInput != null
                    ? remoteInput.getCharSequence(ReplyNotificationHelper.KEY_QUICK_REPLY)
                    : null;
            final String replyText = rawReply == null ? "" : rawReply.toString().trim();
            if (replyText.isEmpty()) {
                ReplyNotificationHelper.showReplyNotification(appCtx, payload, null, true);
                return;
            }

            if (payload.id <= 0) {
                ReplyNotificationHelper.showReplyNotification(
                        appCtx,
                        payload,
                        "✓ Preview reply captured: \"" + replyText + "\"",
                        true
                );
                return;
            }

            final PendingResult pending = goAsync();
            ACTION_EXEC.execute(() -> {
                try {
                    ApiClient.ApiResult res = ApiClient.sendBotReplyFollowUp(
                            appCtx,
                            payload.id,
                            replyText,
                            payload.isGroup
                    );
                    if (res.ok) {
                        ReplyNotificationHelper.showReplyNotification(
                                appCtx,
                                payload,
                                "✓ Sent: " + replyText,
                                true
                        );
                    } else {
                        String err = res.error.isEmpty() ? ("HTTP " + res.statusCode) : res.error;
                        ReplyNotificationHelper.showReplyNotification(
                                appCtx,
                                payload,
                                "⚠️ Send failed: " + err,
                                true
                        );
                    }
                } catch (Exception e) {
                    ReplyNotificationHelper.showReplyNotification(
                            appCtx,
                            payload,
                            "⚠️ Send failed: " + e.getMessage(),
                            true
                    );
                } finally {
                    pending.finish();
                }
            });
            return;
        }

        if (ReplyNotificationHelper.ACTION_EDIT.equals(action)) {
            Bundle editInput = RemoteInput.getResultsFromIntent(intent);
            CharSequence rawEdit = editInput != null
                    ? editInput.getCharSequence(ReplyNotificationHelper.KEY_EDIT_TEXT)
                    : null;
            final String newText = rawEdit == null ? "" : rawEdit.toString().trim();
            if (newText.isEmpty() || payload.id <= 0) {
                ReplyNotificationHelper.showReplyNotification(appCtx, payload, null, true);
                return;
            }
            final PendingResult pending = goAsync();
            ACTION_EXEC.execute(() -> {
                try {
                    ApiClient.ApiResult res = ApiClient.editBotReply(appCtx, payload.id, newText);
                    if (res.ok) {
                        ReplyNotificationHelper.showReplyNotification(
                                appCtx,
                                payload.withReplyText(newText, "edited"),
                                "✏️ Edited on WhatsApp",
                                true
                        );
                    } else {
                        String err = res.error.isEmpty() ? ("HTTP " + res.statusCode) : res.error;
                        ReplyNotificationHelper.showReplyNotification(
                                appCtx,
                                payload,
                                "⚠️ Edit failed: " + err,
                                true
                        );
                    }
                } catch (Exception e) {
                    ReplyNotificationHelper.showReplyNotification(
                            appCtx,
                            payload,
                            "⚠️ Edit failed: " + e.getMessage(),
                            true
                    );
                } finally {
                    pending.finish();
                }
            });
            return;
        }

        if (ReplyNotificationHelper.ACTION_UNSEND.equals(action)) {
            if (payload.id <= 0) return;
            final PendingResult pending = goAsync();
            ACTION_EXEC.execute(() -> {
                try {
                    ApiClient.ApiResult res = ApiClient.unsendBotReply(appCtx, payload.id);
                    if (res.ok) {
                        ReplyNotificationHelper.showReplyNotification(
                                appCtx,
                                payload.withStatus("deleted"),
                                "🗑️ Unsent from WhatsApp",
                                true
                        );
                    } else {
                        String err = res.error.isEmpty() ? ("HTTP " + res.statusCode) : res.error;
                        ReplyNotificationHelper.showReplyNotification(
                                appCtx,
                                payload,
                                "⚠️ Unsend failed: " + err,
                                true
                        );
                    }
                } catch (Exception e) {
                    ReplyNotificationHelper.showReplyNotification(
                            appCtx,
                            payload,
                            "⚠️ Unsend failed: " + e.getMessage(),
                            true
                    );
                } finally {
                    pending.finish();
                }
            });
        }
    }
}
