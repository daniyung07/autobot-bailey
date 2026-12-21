package com.daniyung.projectbailey;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class LocationSyncService extends Service implements LocationListener {

    public static final String ACTION_START = "com.daniyung.projectbailey.ACTION_START";
    public static final String ACTION_STOP = "com.daniyung.projectbailey.ACTION_STOP";
    public static final String ACTION_SYNC_NOW = "com.daniyung.projectbailey.ACTION_SYNC_NOW";
    public static final String ACTION_CHECK_REPLIES = "com.daniyung.projectbailey.ACTION_CHECK_REPLIES";
    public static final String BROADCAST_LOCATION_UPDATED = "com.daniyung.projectbailey.LOCATION_UPDATED";
    public static final String BROADCAST_AUTH_EXPIRED = "com.daniyung.projectbailey.AUTH_EXPIRED";

    private static final String CHANNEL_ID = "project_bailey_location_channel";
    private static final int NOTIF_ID = 4401;
    private static final long MIN_TIME_MS = 120_000L;       // 2 minutes
    private static final float MIN_DISTANCE_M = 120.0f;     // 120 meters
    private static final long HEARTBEAT_MS = 15 * 60_000L;  // 15 minute lock-screen catch-up
    private static final long REPLY_POLL_MS = 12_000L;      // 12s lightweight WhatsApp-style reply check

    private LocationManager locationManager;
    private ExecutorService ioExecutor;
    private Handler mainHandler;
    private boolean listenersRegistered = false;

    private final Runnable heartbeatTask = new Runnable() {
        @Override
        public void run() {
            if (Prefs.isLoggedIn(LocationSyncService.this) && Prefs.isTrackingEnabled(LocationSyncService.this)) {
                requestFreshLocation(false);
                mainHandler.postDelayed(this, HEARTBEAT_MS);
            }
        }
    };

    private final Runnable replyPollTask = new Runnable() {
        @Override
        public void run() {
            if (Prefs.isLoggedIn(LocationSyncService.this) && Prefs.isTrackingEnabled(LocationSyncService.this)) {
                if (Prefs.isReplyAlertsEnabled(LocationSyncService.this)) {
                    ioExecutor.execute(() -> ReplyNotificationHelper.pollAndNotify(LocationSyncService.this));
                }
                mainHandler.postDelayed(this, REPLY_POLL_MS);
            }
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        locationManager = (LocationManager) getSystemService(Context.LOCATION_SERVICE);
        ioExecutor = Executors.newSingleThreadExecutor();
        mainHandler = new Handler(Looper.getMainLooper());
        ensureChannel();
        ReplyNotificationHelper.ensureChannel(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent != null ? intent.getAction() : ACTION_START;

        if (ACTION_STOP.equals(action)) {
            Prefs.setTrackingEnabled(this, false);
            stopSelf();
            return START_NOT_STICKY;
        }

        if (!Prefs.isLoggedIn(this) || !hasLocationPermission()) {
            stopSelf();
            return START_NOT_STICKY;
        }

        try {
            startForegroundCompat(buildNotification(buildNotificationSubtext()));
        } catch (SecurityException e) {
            stopSelf();
            return START_NOT_STICKY;
        }
        registerLocationListeners();

        if (!ACTION_CHECK_REPLIES.equals(action)) {
            boolean forceNow = ACTION_SYNC_NOW.equals(action);
            requestFreshLocation(forceNow);
        }

        mainHandler.removeCallbacks(heartbeatTask);
        mainHandler.postDelayed(heartbeatTask, HEARTBEAT_MS);

        mainHandler.removeCallbacks(replyPollTask);
        mainHandler.post(replyPollTask);

        return START_STICKY;
    }

    private void startForegroundCompat(Notification notif) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_LOCATION);
        } else {
            startForeground(NOTIF_ID, notif);
        }
    }

    private boolean hasLocationPermission() {
        return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    @SuppressWarnings("MissingPermission")
    private void registerLocationListeners() {
        if (listenersRegistered || locationManager == null || !hasLocationPermission()) return;
        boolean attached = false;
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
                    && locationManager.getAllProviders().contains(LocationManager.FUSED_PROVIDER)) {
                locationManager.requestLocationUpdates(LocationManager.FUSED_PROVIDER, MIN_TIME_MS, MIN_DISTANCE_M, this, Looper.getMainLooper());
                attached = true;
            }
        } catch (Exception ignored) {
        }
        if (!attached) {
            try {
                if (locationManager.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
                    locationManager.requestLocationUpdates(LocationManager.GPS_PROVIDER, MIN_TIME_MS, MIN_DISTANCE_M, this, Looper.getMainLooper());
                    attached = true;
                }
            } catch (Exception ignored) {
            }
            try {
                if (locationManager.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
                    locationManager.requestLocationUpdates(LocationManager.NETWORK_PROVIDER, MIN_TIME_MS, MIN_DISTANCE_M, this, Looper.getMainLooper());
                    attached = true;
                }
            } catch (Exception ignored) {
            }
        }
        listenersRegistered = attached;
    }

    @SuppressWarnings("MissingPermission")
    private void requestFreshLocation(boolean forcePush) {
        if (locationManager == null || !hasLocationPermission()) return;

        // First push best recent cached fix immediately if fresh enough (< 5 min) or forced
        Location bestLast = getBestLastKnownLocation();
        if (bestLast != null && (forcePush || (System.currentTimeMillis() - bestLast.getTime() < 5 * 60_000L))) {
            handleLocationFix(bestLast, forcePush);
        }

        // Also request one fresh fix so screen-locked devices stay up-to-date
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            String provider = pickBestProvider();
            if (provider != null) {
                try {
                    locationManager.getCurrentLocation(provider, null, ioExecutor, loc -> {
                        if (loc != null) handleLocationFix(loc, forcePush);
                    });
                } catch (Exception ignored) {
                }
            }
        } else {
            String provider = pickBestProvider();
            if (provider != null) {
                try {
                    locationManager.requestSingleUpdate(provider, new LocationListener() {
                        @Override
                        public void onLocationChanged(Location loc) {
                            if (loc != null) handleLocationFix(loc, forcePush);
                        }
                        @Override public void onStatusChanged(String p, int s, Bundle e) {}
                        @Override public void onProviderEnabled(String p) {}
                        @Override public void onProviderDisabled(String p) {}
                    }, Looper.getMainLooper());
                } catch (Exception ignored) {
                }
            }
        }
    }

    @SuppressWarnings("MissingPermission")
    private Location getBestLastKnownLocation() {
        if (locationManager == null || !hasLocationPermission()) return null;
        Location best = null;
        long now = System.currentTimeMillis();
        for (String provider : locationManager.getProviders(true)) {
            try {
                Location l = locationManager.getLastKnownLocation(provider);
                if (l == null) continue;
                if (best == null) {
                    best = l;
                    continue;
                }
                boolean lFresh = (now - l.getTime()) <= 5 * 60_000L;
                boolean bestFresh = (now - best.getTime()) <= 5 * 60_000L;
                if (lFresh && !bestFresh) {
                    best = l;
                } else if (lFresh == bestFresh) {
                    long ageDiffMs = l.getTime() - best.getTime();
                    if (ageDiffMs > 120_000L) {
                        best = l;
                    } else if (Math.abs(ageDiffMs) <= 120_000L && l.getAccuracy() < best.getAccuracy()) {
                        best = l;
                    }
                }
            } catch (Exception ignored) {
            }
        }
        return best;
    }

    private String pickBestProvider() {
        if (locationManager == null) return null;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
                && locationManager.getAllProviders().contains(LocationManager.FUSED_PROVIDER)) {
            return LocationManager.FUSED_PROVIDER;
        }
        if (locationManager.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
            return LocationManager.GPS_PROVIDER;
        }
        if (locationManager.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
            return LocationManager.NETWORK_PROVIDER;
        }
        return null;
    }

    @Override
    public void onLocationChanged(Location location) {
        if (location != null) {
            handleLocationFix(location, false);
        }
    }

    @Override public void onStatusChanged(String provider, int status, Bundle extras) {}
    @Override public void onProviderEnabled(String provider) { registerLocationListeners(); }
    @Override public void onProviderDisabled(String provider) {}

    private volatile long lastUploadMs = 0L;
    private static final long MIN_UPLOAD_GAP_MS = 30_000L;

    private void handleLocationFix(Location loc, boolean force) {
        if (!Prefs.isLoggedIn(this)) return;

        double lat = loc.getLatitude();
        double lon = loc.getLongitude();
        double accM = loc.hasAccuracy() ? loc.getAccuracy() : -1.0;
        long now = System.currentTimeMillis();

        if (!force) {
            if (lastUploadMs > 0L && (now - lastUploadMs) < MIN_UPLOAD_GAP_MS) {
                return;
            }
            Double prevLat = Prefs.getLastLat(this);
            Double prevLon = Prefs.getLastLon(this);
            long prevSync = Prefs.getLastSyncMs(this);
            if (prevLat != null && prevLon != null) {
                float[] results = new float[1];
                Location.distanceBetween(prevLat, prevLon, lat, lon, results);
                if (results[0] < 150.0f && (now - prevSync) < HEARTBEAT_MS) {
                    return;
                }
            }
        }
        lastUploadMs = now;

        ioExecutor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.postGpsLocation(LocationSyncService.this, lat, lon, accM, false);
            if (res.statusCode == 401) {
                Prefs.clearAuthSession(LocationSyncService.this);
                Intent exp = new Intent(BROADCAST_AUTH_EXPIRED);
                exp.setPackage(getPackageName());
                sendBroadcast(exp);
                stopSelf();
                return;
            }
            if (res.ok) {
                String place = res.json.optString("location", "");
                String preview = res.json.optString("reply_preview", "");
                boolean ignoredCoarse = res.json.optBoolean("ignored_coarse", false);
                Prefs.saveLocationState(
                        LocationSyncService.this,
                        place,
                        preview,
                        System.currentTimeMillis(),
                        ignoredCoarse ? (Prefs.getLastLat(LocationSyncService.this) != null ? Prefs.getLastLat(LocationSyncService.this) : lat) : lat,
                        ignoredCoarse ? (Prefs.getLastLon(LocationSyncService.this) != null ? Prefs.getLastLon(LocationSyncService.this) : lon) : lon,
                        true
                );
                updateNotification(buildNotificationSubtext());
                Intent upd = new Intent(BROADCAST_LOCATION_UPDATED);
                upd.setPackage(getPackageName());
                sendBroadcast(upd);
            }
        });
    }

    private String buildNotificationSubtext() {
        String preview = Prefs.getLastReplyPreview(this);
        long syncMs = Prefs.getLastSyncMs(this);
        String user = Prefs.getUsername(this);
        String who = (user != null && !user.isEmpty()) ? ("@" + user + " · ") : "";
        if (preview != null && !preview.isEmpty()) {
            String tm = syncMs > 0 ? (" · " + new SimpleDateFormat("HH:mm", Locale.getDefault()).format(new Date(syncMs))) : "";
            return who + "Replying: \"" + preview + "\"" + tm;
        }
        return who + "Active while screen is locked";
    }

    private void ensureChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationChannel ch = new NotificationChannel(
                    CHANNEL_ID,
                    "Project Udo Background Location",
                    NotificationManager.IMPORTANCE_LOW
            );
            ch.setDescription("Keeps your simple area name updated when your screen is locked.");
            ch.setShowBadge(false);
            NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) nm.createNotificationChannel(ch);
        }
    }

    private Notification buildNotification(String text) {
        Intent openIntent = new Intent(this, MainActivity.class);
        openIntent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        int piFlags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M ? PendingIntent.FLAG_IMMUTABLE : 0);
        PendingIntent pi = PendingIntent.getActivity(this, 0, openIntent, piFlags);

        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);

        return builder
                .setContentTitle(Prefs.getAppName(this) + " · Location Sync")
                .setContentText(text)
                .setSmallIcon(R.drawable.ic_notif_location)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .setContentIntent(pi)
                .build();
    }

    private void updateNotification(String text) {
        NotificationManager nm = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm != null) {
            nm.notify(NOTIF_ID, buildNotification(text));
        }
    }

    @Override
    public void onDestroy() {
        super.onDestroy();
        if (mainHandler != null) {
            mainHandler.removeCallbacks(heartbeatTask);
            mainHandler.removeCallbacks(replyPollTask);
        }
        if (locationManager != null && listenersRegistered) {
            try { locationManager.removeUpdates(this); } catch (Exception ignored) {}
        }
        if (ioExecutor != null) ioExecutor.shutdownNow();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }
}
