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
                .remove("last_notified_reply_id")
                .remove("reply_cursor_seeded")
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

    public static String normalizeBgPackMode(String raw) {
        if (raw == null) return "emerald";
        String s = raw.trim().toLowerCase(java.util.Locale.US);
        switch (s) {
            case "auto":
            case "emerald":
            case "sapphire":
            case "sunset":
            case "violet":
            case "titanium":
                return s;
            default:
                return "emerald";
        }
    }

    public static String getBgTheme(Context ctx) {
        return normalizeBgPackMode(sp(ctx).getString("bg_theme", "emerald"));
    }

    public static void setBgTheme(Context ctx, String mode) {
        sp(ctx).edit().putString("bg_theme", normalizeBgPackMode(mode)).apply();
    }

    public static String resolveAutoBgPack() {
        java.util.Calendar cal = java.util.Calendar.getInstance(java.util.TimeZone.getTimeZone("GMT+01:00"));
        int watMinutes = cal.get(java.util.Calendar.HOUR_OF_DAY) * 60 + cal.get(java.util.Calendar.MINUTE);
        if (watMinutes >= 360 && watMinutes < 540) return "sunset";
        if (watMinutes >= 540 && watMinutes < 1020) return "sapphire";
        if (watMinutes >= 1020 && watMinutes < 1170) return "sunset";
        if (watMinutes >= 1170 && watMinutes < 1380) return "emerald";
        return "violet";
    }

    public static String getEffectiveBgPack(Context ctx) {
        String mode = getBgTheme(ctx);
        return "auto".equals(mode) ? resolveAutoBgPack() : mode;
    }

    public static String getBgMotion(Context ctx) {
        String s = sp(ctx).getString("bg_motion", "subtle");
        if ("off".equalsIgnoreCase(s) || "vivid".equalsIgnoreCase(s)) {
            return s.toLowerCase(java.util.Locale.US);
        }
        return "subtle";
    }

    public static void setBgMotion(Context ctx, String mode) {
        String clean = ("off".equalsIgnoreCase(mode) || "vivid".equalsIgnoreCase(mode))
                ? mode.toLowerCase(java.util.Locale.US)
                : "subtle";
        sp(ctx).edit().putString("bg_motion", clean).apply();
    }

    public static boolean isReplyAlertsEnabled(Context ctx) {
        return sp(ctx).getBoolean("reply_alerts_enabled", true);
    }

    public static void setReplyAlertsEnabled(Context ctx, boolean enabled) {
        sp(ctx).edit().putBoolean("reply_alerts_enabled", enabled).apply();
    }

    public static int getLastNotifiedReplyId(Context ctx) {
        return sp(ctx).getInt("last_notified_reply_id", 0);
    }

    public static void setLastNotifiedReplyId(Context ctx, int id) {
        sp(ctx).edit().putInt("last_notified_reply_id", Math.max(0, id)).apply();
    }

    public static boolean isReplyCursorSeeded(Context ctx) {
        return sp(ctx).getBoolean("reply_cursor_seeded", false);
    }

    public static void setReplyCursorSeeded(Context ctx, boolean seeded) {
        sp(ctx).edit().putBoolean("reply_cursor_seeded", seeded).apply();
    }
}
