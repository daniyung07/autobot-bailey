package com.daniyung.projectbailey;

import android.content.Context;
import android.os.Build;

import org.json.JSONObject;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

public final class ApiClient {

    public static final class ApiResult {
        public final int statusCode;
        public final boolean ok;
        public final JSONObject json;
        public final String error;

        public ApiResult(int statusCode, boolean ok, JSONObject json, String error) {
            this.statusCode = statusCode;
            this.ok = ok;
            this.json = json != null ? json : new JSONObject();
            this.error = error != null ? error : "";
        }
    }

    public static String deviceLabel() {
        String m = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER.trim();
        String model = Build.MODEL == null ? "Android" : Build.MODEL.trim();
        String full = model.toLowerCase().startsWith(m.toLowerCase()) ? model : (m + " " + model).trim();
        return "APK · " + (full.isEmpty() ? "Android" : full);
    }

    public static ApiResult request(Context ctx, String method, String path, JSONObject body, boolean includeAuth) {
        HttpURLConnection conn = null;
        try {
            String base = Prefs.getServerUrl(ctx);
            URL url = new URL(base + path);
            conn = (HttpURLConnection) url.openConnection();
            conn.setRequestMethod(method);
            conn.setConnectTimeout(12000);
            conn.setReadTimeout(15000);
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestProperty("User-Agent", "ProjectUdo-Android/1.3");
            if (includeAuth) {
                String tok = Prefs.getAuthToken(ctx);
                if (tok != null && !tok.isEmpty()) {
                    conn.setRequestProperty("Authorization", "Bearer " + tok);
                }
            }
            if (body != null && ("POST".equals(method) || "DELETE".equals(method) || "PUT".equals(method))) {
                conn.setDoOutput(true);
                conn.setRequestProperty("Content-Type", "application/json; charset=utf-8");
                byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
                try (OutputStream os = conn.getOutputStream()) {
                    os.write(bytes);
                }
            }

            int code = conn.getResponseCode();
            InputStream is = (code >= 200 && code < 400) ? conn.getInputStream() : conn.getErrorStream();
            StringBuilder sb = new StringBuilder();
            if (is != null) {
                try (BufferedReader br = new BufferedReader(new InputStreamReader(is, StandardCharsets.UTF_8))) {
                    String line;
                    while ((line = br.readLine()) != null) {
                        sb.append(line);
                    }
                }
            }

            JSONObject json;
            try {
                json = sb.length() > 0 ? new JSONObject(sb.toString()) : new JSONObject();
            } catch (Exception e) {
                json = new JSONObject();
            }

            boolean ok = code >= 200 && code < 300 && json.optBoolean("ok", true);
            String err = ok ? "" : json.optString("error", "Request failed (HTTP " + code + ")");
            return new ApiResult(code, ok, json, err);
        } catch (Exception e) {
            return new ApiResult(0, false, new JSONObject(), "Network error: " + (e.getMessage() != null ? e.getMessage() : "Unable to reach server"));
        } finally {
            if (conn != null) conn.disconnect();
        }
    }

    public static ApiResult authMe(Context ctx) {
        return request(ctx, "GET", "/api/auth/me", null, true);
    }

    public static ApiResult login(Context ctx, String username, String password) {
        try {
            JSONObject body = new JSONObject();
            body.put("username", username);
            body.put("password", password);
            body.put("device_name", deviceLabel());
            return request(ctx, "POST", "/api/auth/login", body, false);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult register(Context ctx, String username, String password, String displayName) {
        try {
            JSONObject body = new JSONObject();
            body.put("username", username);
            body.put("password", password);
            body.put("display_name", displayName);
            body.put("device_name", deviceLabel());
            return request(ctx, "POST", "/api/auth/register", body, false);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult updateProfile(Context ctx, String displayName) {
        try {
            JSONObject body = new JSONObject();
            body.put("display_name", displayName);
            return request(ctx, "POST", "/api/auth/profile", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult logout(Context ctx) {
        return request(ctx, "POST", "/api/auth/logout", new JSONObject(), true);
    }

    public static ApiResult getLocation(Context ctx) {
        return request(ctx, "GET", "/api/location", null, true);
    }

    public static ApiResult postGpsLocation(Context ctx, double lat, double lon, boolean saveAsLodge) {
        return postGpsLocation(ctx, lat, lon, -1.0, saveAsLodge);
    }

    public static ApiResult postGpsLocation(Context ctx, double lat, double lon, double accuracyM, boolean saveAsLodge) {
        try {
            JSONObject body = new JSONObject();
            body.put("lat", lat);
            body.put("lon", lon);
            body.put("source", "gps");
            if (accuracyM >= 0.0 && Double.isFinite(accuracyM)) {
                body.put("accuracy_m", Math.round(accuracyM * 10.0) / 10.0);
            }
            if (saveAsLodge) body.put("save_as_lodge", true);
            return request(ctx, "POST", "/api/location", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult postManualLocation(Context ctx, String place) {
        try {
            JSONObject body = new JSONObject();
            body.put("location", place);
            body.put("source", "manual");
            return request(ctx, "POST", "/api/location", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult savePinnedPlace(Context ctx, String name, double lat, double lon) {
        try {
            JSONObject body = new JSONObject();
            body.put("name", name);
            body.put("lat", lat);
            body.put("lon", lon);
            body.put("radius_m", 260);
            return request(ctx, "POST", "/api/location/places", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult deletePinnedPlace(Context ctx, int placeId) {
        try {
            JSONObject body = new JSONObject();
            body.put("id", placeId);
            return request(ctx, "POST", "/api/location/places/delete", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult getMobileOverview(Context ctx) {
        return request(ctx, "GET", "/api/mobile/overview", null, true);
    }

    public static ApiResult setBotPaused(Context ctx, boolean pause) {
        return request(ctx, "POST", pause ? "/api/pause" : "/api/resume", new JSONObject(), true);
    }

    public static ApiResult getBotRepliesLatest(Context ctx, int limit) {
        int lim = Math.max(1, Math.min(20, limit));
        return request(ctx, "GET", "/api/bot-replies?limit=" + lim, null, true);
    }

    public static ApiResult getBotRepliesAfter(Context ctx, int afterId, int limit) {
        int lim = Math.max(1, Math.min(30, limit));
        int minId = Math.max(0, afterId);
        return request(ctx, "GET", "/api/bot-replies?after_id=" + minId + "&limit=" + lim, null, true);
    }

    public static ApiResult sendBotReplyFollowUp(Context ctx, int replyId, String text, boolean quote) {
        try {
            JSONObject body = new JSONObject();
            body.put("id", replyId);
            body.put("text", text == null ? "" : text.trim());
            body.put("quote", quote);
            return request(ctx, "POST", "/api/bot-replies/followup", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult unsendBotReply(Context ctx, int replyId) {
        try {
            JSONObject body = new JSONObject();
            body.put("id", replyId);
            return request(ctx, "POST", "/api/bot-replies/unsend", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }

    public static ApiResult editBotReply(Context ctx, int replyId, String newText) {
        try {
            JSONObject body = new JSONObject();
            body.put("id", replyId);
            body.put("text", newText == null ? "" : newText.trim());
            return request(ctx, "POST", "/api/bot-replies/edit", body, true);
        } catch (Exception e) {
            return new ApiResult(0, false, null, e.getMessage());
        }
    }
}
