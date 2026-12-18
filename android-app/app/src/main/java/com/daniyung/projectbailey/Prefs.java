package com.daniyung.projectbailey;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.res.Configuration;

public final class Prefs {
    public static final String DEFAULT_SERVER_URL = "https://autobot-web-production-215cee2a.up.railway.app";
    private static final String FILE = "project_bailey_prefs";

    private static SharedPreferences sp(Context ctx) {
        return ctx.getApplicationContext().getSharedPreferences(FILE, Context.MODE_PRIVATE);
    }

    public static String getServerUrl(Context ctx) {
        String url = sp(ctx).getString("server_url", DEFAULT_SERVER_URL);
        if (url == null || url.trim().isEmpty()) return DEFAULT_SERVER_URL;
        return url.trim().replaceAll("/+$", "");
    }

    public static void setServerUrl(Context ctx, String url) {
        String clean = (url == null || url.trim().isEmpty()) ? DEFAULT_SERVER_URL : url.trim().replaceAll("/+$", "");
        sp(ctx).edit().putString("server_url", clean).apply();
    }

    public static String getAuthToken(Context ctx) {
        return sp(ctx).getString("auth_token", "");
    }

    public static void setAuthSession(Context ctx, String token, String username, String displayName, String role) {
        sp(ctx).edit()
                .putString("auth_token", token == null ? "" : token)
                .putString("username", username == null ? "" : username)
                .putString("display_name", displayName == null ? "" : displayName)
                .putString("role", role == null ? "user" : role)
                .apply();
    }

    public static void clearAuthSession(Context ctx) {
        sp(ctx).edit()
                .remove("auth_token")
                .remove("username")
                .remove("display_name")
                .remove("role")
                .remove("last_location")
                .remove("last_reply_preview")
                .remove("last_sync_ms")
                .remove("last_lat")
                .remove("last_lon")
                .putBoolean("tracking_enabled", false)
                .apply();
    }

    public static boolean isLoggedIn(Context ctx) {
        String tok = getAuthToken(ctx);
        return tok != null && !tok.trim().isEmpty();
    }

    public static String getUsername(Context ctx) {
        return sp(ctx).getString("username", "");
    }

    public static String getDisplayName(Context ctx) {
        String d = sp(ctx).getString("display_name", "");
        return (d == null || d.trim().isEmpty()) ? getUsername(ctx) : d.trim();
    }

    public static void setDisplayName(Context ctx, String displayName) {
        String clean = displayName == null ? "" : displayName.trim();
        sp(ctx).edit().putString("display_name", clean).apply();
    }

    public static String getAppName(Context ctx) {
        String raw = getDisplayName(ctx);
        if (raw == null || raw.trim().isEmpty()) {
            return "Project Udo";
        }
        String clean = raw.trim();
        if (clean.toLowerCase(java.util.Locale.US).startsWith("project ")) {
            String tail = clean.substring(8).trim();
            return tail.isEmpty() ? "Project Udo" : ("Project " + tail);
        }
        return "Project " + clean;
    }

    public static String getRole(Context ctx) {
        return sp(ctx).getString("role", "user");
    }

    public static boolean isTrackingEnabled(Context ctx) {
        return sp(ctx).getBoolean("tracking_enabled", false);
    }

    public static void setTrackingEnabled(Context ctx, boolean enabled) {
        sp(ctx).edit().putBoolean("tracking_enabled", enabled).apply();
    }

    public static void saveLocationState(Context ctx, String location, String replyPreview, long syncMs, double lat, double lon, boolean hasCoords) {
        SharedPreferences.Editor ed = sp(ctx).edit()
                .putString("last_location", location == null ? "" : location)
                .putString("last_reply_preview", replyPreview == null ? "" : replyPreview)
                .putLong("last_sync_ms", syncMs);
        if (hasCoords) {
            ed.putString("last_lat", String.valueOf(lat));
            ed.putString("last_lon", String.valueOf(lon));
        }
        ed.apply();
    }

    public static String getLastLocation(Context ctx) {
        return sp(ctx).getString("last_location", "");
    }

    public static String getLastReplyPreview(Context ctx) {
        return sp(ctx).getString("last_reply_preview", "");
    }

    public static long getLastSyncMs(Context ctx) {
        return sp(ctx).getLong("last_sync_ms", 0L);
    }

    public static Double getLastLat(Context ctx) {
        String s = sp(ctx).getString("last_lat", null);
        if (s == null) return null;
        try { return Double.parseDouble(s); } catch (Exception e) { return null; }
    }

    public static Double getLastLon(Context ctx) {
        String s = sp(ctx).getString("last_lon", null);
        if (s == null) return null;
        try { return Double.parseDouble(s); } catch (Exception e) { return null; }
    }

    public static String getTheme(Context ctx) {
        String saved = sp(ctx).getString("theme_mode", "");
        if ("dark".equalsIgnoreCase(saved) || "light".equalsIgnoreCase(saved)) {
            return saved.toLowerCase(java.util.Locale.US);
        }
        try {
            int uiMode = ctx.getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
            return uiMode == Configuration.UI_MODE_NIGHT_YES ? "dark" : "light";
        } catch (Exception e) {
            return "dark";
        }
    }

    public static void setTheme(Context ctx, String mode) {
        String clean = "light".equalsIgnoreCase(mode) ? "light" : "dark";
        sp(ctx).edit().putString("theme_mode", clean).apply();
    }

    public static boolean isDarkTheme(Context ctx) {
        return "dark".equalsIgnoreCase(getTheme(ctx));
    }
}
