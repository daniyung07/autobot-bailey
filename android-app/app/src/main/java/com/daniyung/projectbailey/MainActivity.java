package com.daniyung.projectbailey;

import android.Manifest;
import android.animation.AnimatorSet;
import android.animation.ObjectAnimator;
import android.animation.ValueAnimator;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.ActivityManager;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.pm.ShortcutInfo;
import android.content.pm.ShortcutManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.Icon;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.location.Location;
import android.location.LocationListener;
import android.location.LocationManager;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.animation.AccelerateDecelerateInterpolator;
import android.view.animation.OvershootInterpolator;
import android.view.animation.PathInterpolator;
import android.window.OnBackInvokedCallback;
import android.window.OnBackInvokedDispatcher;
import android.webkit.CookieManager;
import android.webkit.GeolocationPermissions;
import android.webkit.JavascriptInterface;
import android.webkit.URLUtil;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Date;
import java.util.List;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity implements SensorEventListener {

    private static final String APK_DOWNLOAD_URL =
            "https://github.com/daniyung07/autobot-bailey/releases/latest/download/ProjectUdo.apk";
    private static final String APP_VERSION_LABEL = "v1.7.1";

    private static final int REQ_LOC = 1001;
    private static final int REQ_BG_LOC = 1002;
    private static final int REQ_NOTIF = 1003;

    private static final int TAB_HUB = 0;
    private static final int TAB_DASHBOARD = 1;
    private static final int TAB_SETTINGS = 2;

    private static final int ACCENT_GREEN = 0;
    private static final int ACCENT_TEAL = 1;
    private static final int ACCENT_AMBER = 2;
    private static final int ACCENT_VIOLET = 3;
    private static final int ACCENT_MUTED = 4;

    private static final int STYLE_PRIMARY_GRAD = 0;
    private static final int STYLE_SOFT_GREEN = 1;
    private static final int STYLE_SECONDARY = 2;
    private static final int STYLE_DANGER = 3;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final ArrayDeque<Integer> nativeTabHistory = new ArrayDeque<>();
    private final PathInterpolator smoothInterpolator = new PathInterpolator(0.22f, 1f, 0.36f, 1f);
    private Object backInvokedCallback = null;
    private float swipeStartX = 0f;
    private float swipeStartY = 0f;
    private float swipeLastDx = 0f;
    private long swipeStartTime = 0L;
    private boolean swipeTracking = false;
    private boolean swipeLockedHorizontal = false;
    private int tabAnimToken = 0;
    private boolean pendingStartTrackingAfterPerm = false;
    private boolean receiverRegistered = false;
    private boolean dashboardLoaded = false;
    private String pendingDashboardTab = "";
    private int currentTab = TAB_HUB;
    private boolean isDarkTheme = true;
    private String currentBgThemeMode = "emerald";
    private String currentBgPack = "emerald";
    private String currentBgMotion = "subtle";
    private String currentBotAura = "active";

    private SensorManager sensorManager;
    private Sensor tiltSensor;
    private float tiltX = 0f;
    private float tiltY = 0f;
    private float hubScrollNorm = 0f;
    private float settingsScrollNorm = 0f;

    // 2028 Spatial Canvas + Floating Top HUD & Bottom Dock
    private FrameLayout spatialRoot;
    private SpatialBackdropView spatialBackdrop;
    private LinearLayout rootLayout;
    private LinearLayout topBar;
    private ImageView brandOrbView;
    private View brandDotHalo;
    private View brandDotView;
    private AnimatorSet pulseAnimator;
    private TextView appTitleView;
    private TextView topStatusBadgeView;
    private FrameLayout reloadWebBtn;
    private ImageView reloadWebIcon;
    private LinearLayout topThemePill;
    private ImageView topThemeIcon;
    private TextView topThemeLabel;

    private LinearLayout bottomNavBar;
    private NavTabItem navHubItem;
    private NavTabItem navDashItem;
    private NavTabItem navSettingsItem;

    private ScrollView hubTabView;
    private FrameLayout dashboardTabView;
    private ScrollView settingsTabView;
    private WebView webView;

    // Hub Spatial Hero & Live HUD
    private TextView hubKickerView;
    private TextView hubHeroTitleView;
    private TextView hubStatsSummaryView;
    private LinearLayout botPowerPill;
    private ImageView botPowerIcon;
    private TextView botPowerLabel;
    private boolean botPowerBusy = false;

    private final List<KpiTile> hubKpiTiles = new ArrayList<>();
    private TextView kpiRepliesVal;
    private TextView kpiStatusesVal;
    private TextView kpiAlertsVal;
    private TextView kpiPromisesVal;
    private final List<LauncherTile> hubLauncherTiles = new ArrayList<>();

    // Settings Spatial Header
    private TextView settingsKickerView;
    private TextView settingsHeroTitleView;
    private TextView settingsHeroSubView;
    private TextView settingsVersionPill;

    // Hub & Presence views
    private LinearLayout permBannerView;
    private ImageView permBannerIcon;
    private TextView permBannerTextView;
    private TextView presenceSourceBadge;
    private LinearLayout replyBubbleCard;
    private View replyAccentRail;
    private TextView replyPreviewView;
    private TextView placeChipView;
    private TextView lockChipView;
    private LinearLayout switchRowView;
    private FrameLayout switchIconBox;
    private ImageView switchIconView;
    private Switch trackingSwitch;
    private LinearLayout replyAlertsRowView;
    private FrameLayout replyAlertsIconBox;
    private ImageView replyAlertsIconView;
    private Switch replyAlertsSwitch;
    private TextView replyAlertsTestPill;
    private TextView statusNoteView;
    private final Handler fgHandler = new Handler(Looper.getMainLooper());
    private final Runnable fgReplyPollTask = new Runnable() {
        @Override
        public void run() {
            if (Prefs.isLoggedIn(MainActivity.this) && Prefs.isReplyAlertsEnabled(MainActivity.this)) {
                executor.execute(() -> ReplyNotificationHelper.pollAndNotify(MainActivity.this));
                fgHandler.postDelayed(this, 15_000L);
            }
        }
    };

    // AI Engine & Live Activity Pulse Card
    private TextView monitorJumpPill;
    private TelemetryChip chipModel;
    private TelemetryChip chipKeys;
    private TelemetryChip chipStealth;
    private LinearLayout recentRepliesContainer;

    // Quick Places & Saved Spots
    private TextView quickOverridePill;
    private final List<QuickPlacePill> quickPlacePills = new ArrayList<>();
    private EditText manualPlaceInput;
    private TextView savedCountBadge;
    private LinearLayout savedPlacesContainer;

    // Settings views
    private LinearLayout themeSegWrap;
    private LinearLayout themeLightSeg;
    private ImageView themeLightIcon;
    private TextView themeLightLabel;
    private LinearLayout themeDarkSeg;
    private ImageView themeDarkIcon;
    private TextView themeDarkLabel;
    private final List<DeepLinkTile> settingsDeepLinks = new ArrayList<>();
    private TextView settingsAccountMetaView;
    private TextView settingsServerMetaView;
    private ActionPill settingsSignOutPill;
    private LinearLayout permChecklistContainer;

    // Reusable themed lists
    private final List<LinearLayout> cardViews = new ArrayList<>();
    private final List<TextView> primaryTextViews = new ArrayList<>();
    private final List<TextView> mutedTextViews = new ArrayList<>();
    private final List<SectionBadge> sectionBadges = new ArrayList<>();
    private final List<ActionPill> actionPills = new ArrayList<>();

    // Cached server telemetry for live re-theming
    private JSONArray lastSavedPlaces = null;
    private JSONArray lastRecentReplies = null;
    private int lastStatusMode = 0; // 0=syncing, 1=online, 2=paused, 3=offline
    private boolean lastPaused = false;
    private String lastActiveModel = "";
    private int lastApiKeysCount = 0;
    private long lastTokensToday = 0L;
    private boolean lastStatusSaverEnabled = false;
    private boolean lastStatusStealthMode = false;

    private static final class SectionBadge {
        final FrameLayout box;
        final ImageView iconView;
        final UdoIcons.Icon icon;
        final int accent;

        SectionBadge(FrameLayout box, ImageView iconView, UdoIcons.Icon icon, int accent) {
            this.box = box;
            this.iconView = iconView;
            this.icon = icon;
            this.accent = accent;
        }
    }

    private static final class KpiTile {
        final LinearLayout root;
        final View dot;
        final TextView value;
        final TextView label;
        final int accent;

        KpiTile(LinearLayout root, View dot, TextView value, TextView label, int accent) {
            this.root = root;
            this.dot = dot;
            this.value = value;
            this.label = label;
            this.accent = accent;
        }
    }

    private static final class LauncherTile {
        final LinearLayout root;
        final FrameLayout iconBox;
        final ImageView iconView;
        final TextView labelView;
        final ImageView chevronView;
        final UdoIcons.Icon icon;
        final int accent;

        LauncherTile(LinearLayout root, FrameLayout iconBox, ImageView iconView,
                     TextView labelView, ImageView chevronView, UdoIcons.Icon icon, int accent) {
            this.root = root;
            this.iconBox = iconBox;
            this.iconView = iconView;
            this.labelView = labelView;
            this.chevronView = chevronView;
            this.icon = icon;
            this.accent = accent;
        }
    }

    private static final class ActionPill {
        final LinearLayout root;
        final ImageView iconView;
        final TextView labelView;
        final UdoIcons.Icon icon;
        final int style;

        ActionPill(LinearLayout root, ImageView iconView, TextView labelView, UdoIcons.Icon icon, int style) {
            this.root = root;
            this.iconView = iconView;
            this.labelView = labelView;
            this.icon = icon;
            this.style = style;
        }
    }

    private static final class TelemetryChip {
        final LinearLayout root;
        final ImageView iconView;
        final TextView textView;
        final UdoIcons.Icon icon;
        int accent;

        TelemetryChip(LinearLayout root, ImageView iconView, TextView textView, UdoIcons.Icon icon, int accent) {
            this.root = root;
            this.iconView = iconView;
            this.textView = textView;
            this.icon = icon;
            this.accent = accent;
        }
    }

    private static final class QuickPlacePill {
        final LinearLayout root;
        final View dot;
        final TextView label;
        final String value;

        QuickPlacePill(LinearLayout root, View dot, TextView label, String value) {
            this.root = root;
            this.dot = dot;
            this.label = label;
            this.value = value;
        }
    }

    private static final class DeepLinkTile {
        final LinearLayout root;
        final FrameLayout iconBox;
        final ImageView iconView;
        final TextView titleView;
        final TextView subView;
        final ImageView chevronView;
        final UdoIcons.Icon icon;
        final int accent;

        DeepLinkTile(LinearLayout root, FrameLayout iconBox, ImageView iconView,
                     TextView titleView, TextView subView, ImageView chevronView,
                     UdoIcons.Icon icon, int accent) {
            this.root = root;
            this.iconBox = iconBox;
            this.iconView = iconView;
            this.titleView = titleView;
            this.subView = subView;
            this.chevronView = chevronView;
            this.icon = icon;
            this.accent = accent;
        }
    }

    private static final class NavTabItem {
        final LinearLayout root;
        final ImageView iconView;
        final TextView labelView;
        final UdoIcons.Icon icon;

        NavTabItem(LinearLayout root, ImageView iconView, TextView labelView, UdoIcons.Icon icon) {
            this.root = root;
            this.iconView = iconView;
            this.labelView = labelView;
            this.icon = icon;
        }
    }

    private final BroadcastReceiver serviceReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (intent == null || intent.getAction() == null) return;
            if (LocationSyncService.BROADCAST_AUTH_EXPIRED.equals(intent.getAction())) {
                goToLogin();
            } else if (LocationSyncService.BROADCAST_LOCATION_UPDATED.equals(intent.getAction())) {
                renderLocalState();
            }
        }
    };

    private class NativeBridge {
        @JavascriptInterface
        public String getAuthToken() {
            return Prefs.getAuthToken(MainActivity.this);
        }

        @JavascriptInterface
        public String getTheme() {
            return Prefs.getTheme(MainActivity.this);
        }

        @JavascriptInterface
        public void onThemeChanged(String mode) {
            final boolean nextDark = !"light".equalsIgnoreCase(mode);
            Prefs.setTheme(MainActivity.this, nextDark ? "dark" : "light");
            runOnUiThread(() -> applyTheme(nextDark, true, false));
        }

        @JavascriptInterface
        public String getBgTheme() {
            return Prefs.getBgTheme(MainActivity.this);
        }

        @JavascriptInterface
        public void onBgThemeChanged(String mode, String resolvedPack) {
            final String cleanMode = Prefs.normalizeBgPackMode(mode);
            final String candidatePack = (resolvedPack == null || resolvedPack.trim().isEmpty())
                    ? ""
                    : Prefs.normalizeBgPackMode(resolvedPack);
            final String nextPack = "auto".equals(cleanMode)
                    ? (("auto".equals(candidatePack) || candidatePack.isEmpty())
                            ? Prefs.resolveAutoBgPack()
                            : candidatePack)
                    : cleanMode;
            Prefs.setBgTheme(MainActivity.this, cleanMode);
            runOnUiThread(() -> {
                currentBgThemeMode = cleanMode;
                currentBgPack = nextPack;
                applyTheme(isDarkTheme, true, false);
            });
        }

        @JavascriptInterface
        public String getBgMotion() {
            return Prefs.getBgMotion(MainActivity.this);
        }

        @JavascriptInterface
        public void onBgMotionChanged(String mode) {
            final String clean = ("off".equalsIgnoreCase(mode) || "vivid".equalsIgnoreCase(mode))
                    ? mode.toLowerCase(Locale.US)
                    : "subtle";
            Prefs.setBgMotion(MainActivity.this, clean);
            runOnUiThread(() -> {
                currentBgMotion = clean;
                if (spatialBackdrop != null) {
                    spatialBackdrop.setMotionMode(clean);
                }
            });
        }

        @JavascriptInterface
        public void onBotAuraChanged(String state) {
            final String clean = ("paused".equalsIgnoreCase(state) || "offline".equalsIgnoreCase(state))
                    ? state.toLowerCase(Locale.US)
                    : "active";
            runOnUiThread(() -> {
                currentBotAura = clean;
                if (spatialBackdrop != null) {
                    spatialBackdrop.setBotAura(clean);
                }
            });
        }

        @JavascriptInterface
        public void onAlertPulse() {
            runOnUiThread(() -> {
                if (spatialBackdrop != null) {
                    spatialBackdrop.pulseAlertAura();
                }
            });
        }

        @JavascriptInterface
        public void onProfileUpdated(String displayName) {
            if (displayName == null || displayName.trim().isEmpty()) return;
            Prefs.setDisplayName(MainActivity.this, displayName.trim());
            runOnUiThread(() -> applyDynamicBranding());
        }

        @JavascriptInterface
        public void onEdgeSwipe(String direction) {
            final String dir = direction == null ? "" : direction.trim().toLowerCase(Locale.US);
            runOnUiThread(() -> {
                if ("prev".equals(dir)) {
                    showTab(TAB_HUB, true, -1);
                    fetchMobileOverview();
                } else if ("next".equals(dir)) {
                    showTab(TAB_SETTINGS, true, 1);
                }
            });
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (!Prefs.isLoggedIn(this)) {
            goToLogin();
            return;
        }
        isDarkTheme = Prefs.isDarkTheme(this);
        currentBgThemeMode = Prefs.getBgTheme(this);
        currentBgPack = Prefs.getEffectiveBgPack(this);
        currentBgMotion = Prefs.getBgMotion(this);
        sensorManager = (SensorManager) getSystemService(Context.SENSOR_SERVICE);
        if (sensorManager != null) {
            tiltSensor = sensorManager.getDefaultSensor(Sensor.TYPE_GRAVITY);
            if (tiltSensor == null) {
                tiltSensor = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
            }
        }

        buildUi();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            backInvokedCallback = BackCompatHelper.register(this, this::handleBackOneStep);
        }
        applyTheme(isDarkTheme, false, false);
        applyDynamicBranding();
        renderLocalState();
        renderRecentReplies(null);
        refreshPermissionsChecklist();
        fetchServerLocation();
        fetchMobileOverview();

        if (Prefs.isTrackingEnabled(this) && hasFineOrCoarseLocation()) {
            startLocationService(LocationSyncService.ACTION_START);
        }
        ReplyNotificationHelper.ensureChannel(this);
        handleNotificationDeepLink(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleNotificationDeepLink(intent);
    }

    private void handleNotificationDeepLink(Intent intent) {
        if (intent == null) return;
        String tab = intent.getStringExtra(ReplyNotificationHelper.EXTRA_OPEN_TAB);
        if (tab != null && !tab.trim().isEmpty()) {
            intent.removeExtra(ReplyNotificationHelper.EXTRA_OPEN_TAB);
            openDashboardSection(tab.trim());
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (!Prefs.isLoggedIn(this)) {
            goToLogin();
            return;
        }
        if (!receiverRegistered) {
            IntentFilter filter = new IntentFilter();
            filter.addAction(LocationSyncService.BROADCAST_LOCATION_UPDATED);
            filter.addAction(LocationSyncService.BROADCAST_AUTH_EXPIRED);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                registerReceiver(serviceReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
            } else {
                registerReceiver(serviceReceiver, filter);
            }
            receiverRegistered = true;
        }
        if (sensorManager != null && tiltSensor != null) {
            try {
                sensorManager.registerListener(this, tiltSensor, SensorManager.SENSOR_DELAY_UI);
            } catch (Exception ignored) {}
        }
        if (spatialBackdrop != null) {
            spatialBackdrop.startAmbientDrift();
        }
        startPulseAnimation();
        boolean prefDark = Prefs.isDarkTheme(this);
        String prefBgMode = Prefs.getBgTheme(this);
        String prefBgPack = Prefs.getEffectiveBgPack(this);
        String prefBgMotion = Prefs.getBgMotion(this);
        boolean bgChanged = !prefBgMode.equals(currentBgThemeMode)
                || !prefBgPack.equals(currentBgPack)
                || !prefBgMotion.equals(currentBgMotion);
        if (prefDark != isDarkTheme || bgChanged) {
            currentBgThemeMode = prefBgMode;
            currentBgPack = prefBgPack;
            currentBgMotion = prefBgMotion;
            applyTheme(prefDark, false, true);
        }
        applyDynamicBranding();
        renderLocalState();
        refreshPermissionsChecklist();
        fetchServerLocation();
        fetchMobileOverview();
        if (replyAlertsSwitch != null) {
            replyAlertsSwitch.setChecked(Prefs.isReplyAlertsEnabled(this));
        }
        fgHandler.removeCallbacks(fgReplyPollTask);
        if (Prefs.isReplyAlertsEnabled(this)) {
            fgHandler.post(fgReplyPollTask);
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        fgHandler.removeCallbacks(fgReplyPollTask);
        if (spatialBackdrop != null) {
            spatialBackdrop.stopAmbientDrift();
        }
        stopPulseAnimation();
        if (receiverRegistered) {
            try { unregisterReceiver(serviceReceiver); } catch (Exception ignored) {}
            receiverRegistered = false;
        }
        if (sensorManager != null) {
            try { sensorManager.unregisterListener(this); } catch (Exception ignored) {}
        }
    }

    @Override
    protected void onDestroy() {
        fgHandler.removeCallbacks(fgReplyPollTask);
        if (spatialBackdrop != null) {
            spatialBackdrop.stopAmbientDrift();
        }
        stopPulseAnimation();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && backInvokedCallback != null) {
            BackCompatHelper.unregister(this, backInvokedCallback);
            backInvokedCallback = null;
        }
        super.onDestroy();
        executor.shutdownNow();
    }

    private void startPulseAnimation() {
        if (brandDotHalo == null) return;
        stopPulseAnimation();
        ObjectAnimator sx = ObjectAnimator.ofFloat(brandDotHalo, "scaleX", 0.85f, 1.75f);
        ObjectAnimator sy = ObjectAnimator.ofFloat(brandDotHalo, "scaleY", 0.85f, 1.75f);
        ObjectAnimator al = ObjectAnimator.ofFloat(brandDotHalo, "alpha", 0.72f, 0.04f);
        sx.setRepeatCount(ValueAnimator.INFINITE);
        sy.setRepeatCount(ValueAnimator.INFINITE);
        al.setRepeatCount(ValueAnimator.INFINITE);
        pulseAnimator = new AnimatorSet();
        pulseAnimator.playTogether(sx, sy, al);
        pulseAnimator.setDuration(1550);
        pulseAnimator.setInterpolator(new AccelerateDecelerateInterpolator());
        pulseAnimator.start();
    }

    private void stopPulseAnimation() {
        if (pulseAnimator != null) {
            pulseAnimator.cancel();
            pulseAnimator = null;
        }
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        if (event == null || event.values == null || event.values.length < 2) return;
        float gx = Math.max(-1f, Math.min(1f, -event.values[0] / 6.0f));
        float gy = Math.max(-1f, Math.min(1f, (event.values[1] - 5.2f) / 6.0f));
        tiltX = tiltX * 0.85f + gx * 0.15f;
        tiltY = tiltY * 0.85f + gy * 0.15f;
        if (spatialBackdrop != null) {
            float activeScroll = (currentTab == TAB_SETTINGS) ? settingsScrollNorm : hubScrollNorm;
            spatialBackdrop.updateMotion(activeScroll, tiltX, tiltY);
        }
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {}

    private int dp(int v) {
        return ThemePalette.dp(this, v);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildUi() {
        // FULL-BLEED 2028 SPATIAL CANVAS
        spatialRoot = new FrameLayout(this);

        spatialBackdrop = new SpatialBackdropView(this);
        spatialRoot.addView(spatialBackdrop, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        rootLayout = new LinearLayout(this);
        rootLayout.setOrientation(LinearLayout.VERTICAL);
        rootLayout.setFitsSystemWindows(true);
        rootLayout.setBackgroundColor(Color.TRANSPARENT);
        spatialRoot.addView(rootLayout, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // --- FLOATING GLASS CAPSULE TOP HUD ---
        topBar = new LinearLayout(this);
        topBar.setOrientation(LinearLayout.HORIZONTAL);
        topBar.setGravity(Gravity.CENTER_VERTICAL);
        topBar.setPadding(dp(10), dp(7), dp(10), dp(7));
        ThemePalette.elevate(topBar, 6);
        LinearLayout.LayoutParams tbLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        tbLp.setMargins(dp(12), dp(8), dp(12), dp(4));
        rootLayout.addView(topBar, tbLp);

        // Sculpted 3D Glass 'U' Orb Brand Mark + Pulsing Status Halo
        FrameLayout orbWrap = new FrameLayout(this);
        brandDotHalo = new View(this);
        orbWrap.addView(brandDotHalo, new FrameLayout.LayoutParams(dp(26), dp(26), Gravity.CENTER));
        brandOrbView = new ImageView(this);
        brandOrbView.setImageResource(R.drawable.ic_udo_orb);
        brandOrbView.setScaleType(ImageView.ScaleType.FIT_CENTER);
        orbWrap.addView(brandOrbView, new FrameLayout.LayoutParams(dp(28), dp(28), Gravity.CENTER));
        brandDotView = new View(this);
        FrameLayout.LayoutParams dotCornerLp = new FrameLayout.LayoutParams(dp(8), dp(8), Gravity.BOTTOM | Gravity.END);
        dotCornerLp.rightMargin = dp(1);
        dotCornerLp.bottomMargin = dp(1);
        orbWrap.addView(brandDotView, dotCornerLp);
        LinearLayout.LayoutParams orbLp = new LinearLayout.LayoutParams(dp(32), dp(32));
        orbLp.rightMargin = dp(8);
        topBar.addView(orbWrap, orbLp);

        appTitleView = new TextView(this);
        appTitleView.setText(Prefs.getAppName(this));
        appTitleView.setTextSize(15);
        appTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        appTitleView.setSingleLine(true);
        appTitleView.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        titleLp.rightMargin = dp(7);
        topBar.addView(appTitleView, titleLp);

        topStatusBadgeView = new TextView(this);
        topStatusBadgeView.setText("SYNCING");
        topStatusBadgeView.setTextSize(9.5f);
        topStatusBadgeView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        topStatusBadgeView.setPadding(dp(8), dp(3), dp(8), dp(3));
        topStatusBadgeView.setOnClickListener(v -> {
            fetchMobileOverview();
            Toast.makeText(this, "Refreshing bot status...", Toast.LENGTH_SHORT).show();
        });
        topBar.addView(topStatusBadgeView);

        View topSpacer = new View(this);
        topBar.addView(topSpacer, new LinearLayout.LayoutParams(0, 1, 1f));

        reloadWebBtn = new FrameLayout(this);
        reloadWebBtn.setVisibility(View.GONE);
        reloadWebIcon = new ImageView(this);
        reloadWebBtn.addView(reloadWebIcon, new FrameLayout.LayoutParams(dp(15), dp(15), Gravity.CENTER));
        reloadWebBtn.setOnClickListener(v -> {
            if (webView != null) {
                webView.reload();
                Toast.makeText(this, "Refreshing dashboard...", Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams relLp = new LinearLayout.LayoutParams(dp(32), dp(32));
        relLp.rightMargin = dp(6);
        topBar.addView(reloadWebBtn, relLp);

        topThemePill = new LinearLayout(this);
        topThemePill.setOrientation(LinearLayout.HORIZONTAL);
        topThemePill.setGravity(Gravity.CENTER_VERTICAL);
        topThemePill.setPadding(dp(10), dp(6), dp(11), dp(6));
        topThemeIcon = new ImageView(this);
        LinearLayout.LayoutParams ttiLp = new LinearLayout.LayoutParams(dp(13), dp(13));
        ttiLp.rightMargin = dp(5);
        topThemePill.addView(topThemeIcon, ttiLp);
        topThemeLabel = new TextView(this);
        topThemeLabel.setTextSize(11.5f);
        topThemeLabel.setTypeface(Typeface.DEFAULT_BOLD);
        topThemePill.addView(topThemeLabel);
        topThemePill.setOnClickListener(v -> applyTheme(!isDarkTheme, true, true));
        topBar.addView(topThemePill, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(32)));

        // --- MAIN CONTENT + FLOATING DETACHED BOTTOM DOCK OVERLAY ---
        FrameLayout content = new FrameLayout(this);
        rootLayout.addView(content, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        buildHubTab(content);
        buildDashboardTab(content);
        buildSettingsTab(content);

        bottomNavBar = new LinearLayout(this);
        bottomNavBar.setOrientation(LinearLayout.HORIZONTAL);
        bottomNavBar.setGravity(Gravity.CENTER_VERTICAL);
        bottomNavBar.setPadding(dp(6), dp(6), dp(6), dp(6));
        ThemePalette.elevate(bottomNavBar, 12);
        FrameLayout.LayoutParams dockLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT, Gravity.BOTTOM);
        dockLp.setMargins(dp(16), 0, dp(16), dp(12));
        content.addView(bottomNavBar, dockLp);

        navHubItem = makeNavTabItem("Hub & GPS", UdoIcons.Icon.HUB, () -> showTab(TAB_HUB));
        navDashItem = makeNavTabItem("Dashboard", UdoIcons.Icon.DASHBOARD, () -> showTab(TAB_DASHBOARD));
        navSettingsItem = makeNavTabItem("Settings", UdoIcons.Icon.SETTINGS, () -> showTab(TAB_SETTINGS));

        LinearLayout.LayoutParams bn1 = new LinearLayout.LayoutParams(0, dp(48), 1f);
        bn1.rightMargin = dp(4);
        LinearLayout.LayoutParams bn2 = new LinearLayout.LayoutParams(0, dp(48), 1f);
        bn2.rightMargin = dp(4);
        LinearLayout.LayoutParams bn3 = new LinearLayout.LayoutParams(0, dp(48), 1f);

        bottomNavBar.addView(navHubItem.root, bn1);
        bottomNavBar.addView(navDashItem.root, bn2);
        bottomNavBar.addView(navSettingsItem.root, bn3);

        setContentView(spatialRoot);
        showTab(TAB_HUB, false, 0);
    }

    private NavTabItem makeNavTabItem(String label, UdoIcons.Icon icon, Runnable onClick) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(dp(6), dp(5), dp(6), dp(5));
        root.setOnClickListener(v -> onClick.run());

        ImageView iv = new ImageView(this);
        LinearLayout.LayoutParams iLp = new LinearLayout.LayoutParams(dp(18), dp(18));
        iLp.bottomMargin = dp(2);
        root.addView(iv, iLp);

        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(11);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setSingleLine(true);
        root.addView(tv);

        return new NavTabItem(root, iv, tv, icon);
    }

    private void buildHubTab(FrameLayout content) {
        hubTabView = new ScrollView(this);
        hubTabView.setFillViewport(true);
        hubTabView.setClipToPadding(false);
        hubTabView.setVerticalScrollBarEnabled(false);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(14), dp(14), dp(14), dp(96));
        hubTabView.addView(col);
        content.addView(hubTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // 1. OPEN-AIR FLOATING 2028 SPATIAL COMMAND HERO
        LinearLayout heroBody = new LinearLayout(this);
        heroBody.setOrientation(LinearLayout.VERTICAL);
        heroBody.setPadding(dp(2), dp(2), dp(2), dp(4));
        LinearLayout.LayoutParams heroLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        heroLp.bottomMargin = dp(14);
        col.addView(heroBody, heroLp);

        // Top row: Kicker + Title/Telemetry on left, 1-tap Bot Power Pill on right
        LinearLayout heroTopRow = new LinearLayout(this);
        heroTopRow.setOrientation(LinearLayout.HORIZONTAL);
        heroTopRow.setGravity(Gravity.CENTER_VERTICAL);
        heroBody.addView(heroTopRow, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        LinearLayout heroTitleCol = new LinearLayout(this);
        heroTitleCol.setOrientation(LinearLayout.VERTICAL);
        heroTopRow.addView(heroTitleCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        hubKickerView = new TextView(this);
        hubKickerView.setText("✦ SPATIAL OS · LIVE TELEMETRY");
        hubKickerView.setTextSize(9.5f);
        hubKickerView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        hubKickerView.setLetterSpacing(0.10f);
        heroTitleCol.addView(hubKickerView);

        hubHeroTitleView = new TextView(this);
        hubHeroTitleView.setText("Project Udo");
        hubHeroTitleView.setTextSize(26);
        hubHeroTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams htLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        htLp.topMargin = dp(2);
        heroTitleCol.addView(hubHeroTitleView, htLp);

        hubStatsSummaryView = new TextView(this);
        hubStatsSummaryView.setText("Syncing live AI telemetry...");
        hubStatsSummaryView.setTextSize(11);
        hubStatsSummaryView.setTypeface(Typeface.MONOSPACE);
        hubStatsSummaryView.setSingleLine(true);
        hubStatsSummaryView.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams hsLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        hsLp.topMargin = dp(2);
        heroTitleCol.addView(hubStatsSummaryView, hsLp);

        botPowerPill = new LinearLayout(this);
        botPowerPill.setOrientation(LinearLayout.HORIZONTAL);
        botPowerPill.setGravity(Gravity.CENTER_VERTICAL);
        botPowerPill.setPadding(dp(10), dp(7), dp(12), dp(7));
        botPowerIcon = new ImageView(this);
        LinearLayout.LayoutParams bpiLp = new LinearLayout.LayoutParams(dp(13), dp(13));
        bpiLp.rightMargin = dp(5);
        botPowerPill.addView(botPowerIcon, bpiLp);
        botPowerLabel = new TextView(this);
        botPowerLabel.setText("Active");
        botPowerLabel.setTextSize(11);
        botPowerLabel.setTypeface(Typeface.DEFAULT_BOLD);
        botPowerPill.addView(botPowerLabel);
        botPowerPill.setOnClickListener(v -> toggleBotPower());
        LinearLayout.LayoutParams bpLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(32));
        bpLp.leftMargin = dp(8);
        heroTopRow.addView(botPowerPill, bpLp);

        // 4-Column Frosted Glass Live HUD KPI Strip
        LinearLayout kpiStrip = new LinearLayout(this);
        kpiStrip.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams ksLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ksLp.topMargin = dp(12);
        heroBody.addView(kpiStrip, ksLp);

        kpiRepliesVal = addHeroKpiTile(kpiStrip, "Replies", ACCENT_GREEN, "monitor", true);
        kpiStatusesVal = addHeroKpiTile(kpiStrip, "Statuses", ACCENT_TEAL, "statuses", true);
        kpiAlertsVal = addHeroKpiTile(kpiStrip, "Alerts", ACCENT_AMBER, "alerts", true);
        kpiPromisesVal = addHeroKpiTile(kpiStrip, "Promises", ACCENT_VIOLET, "monitor", false);

        // 2x3 Icon-Led Glass Command Launcher Grid
        Object[][] launcherRows = {
                {
                        new Object[]{"Monitor", "monitor", UdoIcons.Icon.MONITOR, ACCENT_GREEN},
                        new Object[]{"Inbox", "inbox", UdoIcons.Icon.INBOX, ACCENT_TEAL},
                        new Object[]{"Statuses", "statuses", UdoIcons.Icon.STATUSES, ACCENT_GREEN}
                },
                {
                        new Object[]{"Alerts", "alerts", UdoIcons.Icon.ALERTS, ACCENT_AMBER},
                        new Object[]{"Contacts", "contacts", UdoIcons.Icon.CONTACTS, ACCENT_VIOLET},
                        new Object[]{"Settings", "settings", UdoIcons.Icon.SETTINGS, ACCENT_MUTED}
                }
        };
        for (Object[] rowDefs : launcherRows) {
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = dp(7);
            heroBody.addView(r, rLp);
            for (int i = 0; i < rowDefs.length; i++) {
                Object[] def = (Object[]) rowDefs[i];
                final String lbl = (String) def[0];
                final String targetTab = (String) def[1];
                final UdoIcons.Icon icon = (UdoIcons.Icon) def[2];
                final int accent = (Integer) def[3];
                LauncherTile tile = makeLauncherTile(lbl, icon, accent, () -> {
                    if ("settings".equals(targetTab)) {
                        showTab(TAB_SETTINGS);
                    } else {
                        openDashboardSection(targetTab);
                    }
                });
                LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(0, dp(58), 1f);
                if (i + 1 < rowDefs.length) tLp.rightMargin = dp(7);
                r.addView(tile.root, tLp);
            }
        }

        // Conditional Lock-Screen Permissions Reminder Banner
        permBannerView = new LinearLayout(this);
        permBannerView.setOrientation(LinearLayout.HORIZONTAL);
        permBannerView.setGravity(Gravity.CENTER_VERTICAL);
        permBannerView.setPadding(dp(12), dp(10), dp(12), dp(10));
        permBannerView.setVisibility(View.GONE);
        permBannerView.setOnClickListener(v -> showTab(TAB_SETTINGS));
        LinearLayout.LayoutParams pbLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pbLp.bottomMargin = dp(12);
        col.addView(permBannerView, pbLp);

        permBannerIcon = new ImageView(this);
        LinearLayout.LayoutParams pbiLp = new LinearLayout.LayoutParams(dp(16), dp(16));
        pbiLp.rightMargin = dp(8);
        permBannerView.addView(permBannerIcon, pbiLp);

        permBannerTextView = new TextView(this);
        permBannerTextView.setTextSize(12);
        permBannerTextView.setTypeface(Typeface.DEFAULT_BOLD);
        permBannerView.addView(permBannerTextView, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        // 2. LIVE PRESENCE & GPS TELEMETRY CARD
        LinearLayout statusCard = makeCard();
        col.addView(statusCard);

        presenceSourceBadge = new TextView(this);
        presenceSourceBadge.setText("GPS READY");
        presenceSourceBadge.setTextSize(10);
        presenceSourceBadge.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        presenceSourceBadge.setPadding(dp(9), dp(4), dp(9), dp(4));
        statusCard.addView(makeSectionHeader(
                UdoIcons.Icon.GPS, ACCENT_GREEN,
                "Live Presence", "Auto-reply location telemetry",
                presenceSourceBadge
        ));

        // WhatsApp-style Live Reply Preview Bubble with left emerald accent rail
        replyBubbleCard = new LinearLayout(this);
        replyBubbleCard.setOrientation(LinearLayout.HORIZONTAL);
        replyBubbleCard.setPadding(dp(12), dp(11), dp(12), dp(11));
        LinearLayout.LayoutParams rbLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rbLp.topMargin = dp(12);
        statusCard.addView(replyBubbleCard, rbLp);

        replyAccentRail = new View(this);
        LinearLayout.LayoutParams railLp = new LinearLayout.LayoutParams(dp(4), LinearLayout.LayoutParams.MATCH_PARENT);
        railLp.rightMargin = dp(11);
        replyBubbleCard.addView(replyAccentRail, railLp);

        LinearLayout replyTextCol = new LinearLayout(this);
        replyTextCol.setOrientation(LinearLayout.VERTICAL);
        replyBubbleCard.addView(replyTextCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        TextView kpiLbl = makeMutedText("WHEN ASKED \"WHERE YOU DEY?\" · UDO REPLIES", 9, true);
        kpiLbl.setLetterSpacing(0.06f);
        replyTextCol.addView(kpiLbl);

        replyPreviewView = new TextView(this);
        replyPreviewView.setText("\"im out\"");
        replyPreviewView.setTextSize(20);
        replyPreviewView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams rpLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rpLp.topMargin = dp(3);
        replyTextCol.addView(replyPreviewView, rpLp);

        LinearLayout metaChipRow = new LinearLayout(this);
        metaChipRow.setOrientation(LinearLayout.HORIZONTAL);
        metaChipRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams mcrLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        mcrLp.topMargin = dp(7);
        replyTextCol.addView(metaChipRow, mcrLp);

        placeChipView = new TextView(this);
        placeChipView.setText("Place: Unknown");
        placeChipView.setTextSize(10);
        placeChipView.setTypeface(Typeface.DEFAULT_BOLD);
        placeChipView.setPadding(dp(8), dp(3), dp(8), dp(3));
        placeChipView.setSingleLine(true);
        placeChipView.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams pcChipLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pcChipLp.rightMargin = dp(6);
        metaChipRow.addView(placeChipView, pcChipLp);

        lockChipView = new TextView(this);
        lockChipView.setText("24/7 Lock ON");
        lockChipView.setTextSize(10);
        lockChipView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        lockChipView.setPadding(dp(8), dp(3), dp(8), dp(3));
        metaChipRow.addView(lockChipView);

        // 24/7 Screen-Lock Location Row
        switchRowView = new LinearLayout(this);
        switchRowView.setOrientation(LinearLayout.HORIZONTAL);
        switchRowView.setGravity(Gravity.CENTER_VERTICAL);
        switchRowView.setPadding(dp(11), dp(10), dp(11), dp(10));
        LinearLayout.LayoutParams srLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        srLp.topMargin = dp(10);
        statusCard.addView(switchRowView, srLp);

        switchIconBox = new FrameLayout(this);
        switchIconView = new ImageView(this);
        switchIconBox.addView(switchIconView, new FrameLayout.LayoutParams(dp(15), dp(15), Gravity.CENTER));
        LinearLayout.LayoutParams sibLp = new LinearLayout.LayoutParams(dp(30), dp(30));
        sibLp.rightMargin = dp(10);
        switchRowView.addView(switchIconBox, sibLp);

        LinearLayout swTextCol = new LinearLayout(this);
        swTextCol.setOrientation(LinearLayout.VERTICAL);
        swTextCol.addView(makePrimaryText("24/7 Screen-Lock Sync", 13, true));
        swTextCol.addView(makeMutedText("Tracks simple place name even while locked", 11, false));
        switchRowView.addView(swTextCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        trackingSwitch = new Switch(this);
        trackingSwitch.setChecked(Prefs.isTrackingEnabled(this));
        trackingSwitch.setOnCheckedChangeListener((btn, checked) -> onTrackingToggled(checked));
        switchRowView.addView(trackingSwitch);

        // WhatsApp-style Bot Reply Alerts row (with instant Test preview pill)
        replyAlertsRowView = new LinearLayout(this);
        replyAlertsRowView.setOrientation(LinearLayout.HORIZONTAL);
        replyAlertsRowView.setGravity(Gravity.CENTER_VERTICAL);
        replyAlertsRowView.setPadding(dp(11), dp(10), dp(11), dp(10));
        LinearLayout.LayoutParams raLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        raLp.topMargin = dp(8);
        statusCard.addView(replyAlertsRowView, raLp);

        replyAlertsIconBox = new FrameLayout(this);
        replyAlertsIconView = new ImageView(this);
        replyAlertsIconBox.addView(replyAlertsIconView, new FrameLayout.LayoutParams(dp(15), dp(15), Gravity.CENTER));
        LinearLayout.LayoutParams raibLp = new LinearLayout.LayoutParams(dp(30), dp(30));
        raibLp.rightMargin = dp(10);
        replyAlertsRowView.addView(replyAlertsIconBox, raibLp);

        LinearLayout raTextCol = new LinearLayout(this);
        raTextCol.setOrientation(LinearLayout.VERTICAL);
        raTextCol.addView(makePrimaryText("Bot Reply Alerts", 13, true));
        raTextCol.addView(makeMutedText("WhatsApp-style popup: who, quote, why & Quick Reply", 11, false));
        replyAlertsRowView.addView(raTextCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        replyAlertsTestPill = new TextView(this);
        replyAlertsTestPill.setText("Test");
        replyAlertsTestPill.setTextSize(11);
        replyAlertsTestPill.setTypeface(Typeface.DEFAULT_BOLD);
        replyAlertsTestPill.setPadding(dp(9), dp(4), dp(9), dp(4));
        replyAlertsTestPill.setOnClickListener(v -> {
            if (!hasNotificationsPermission()) {
                requestNotificationsPermission();
                Toast.makeText(this, "Allow notifications first, then tap Test again.", Toast.LENGTH_SHORT).show();
                return;
            }
            ReplyNotificationHelper.showTestNotification(this);
            Toast.makeText(this, "Sent preview alert — pull down shade to try Quick Reply!", Toast.LENGTH_SHORT).show();
        });
        LinearLayout.LayoutParams ratpLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ratpLp.rightMargin = dp(6);
        replyAlertsRowView.addView(replyAlertsTestPill, ratpLp);

        replyAlertsSwitch = new Switch(this);
        replyAlertsSwitch.setChecked(Prefs.isReplyAlertsEnabled(this));
        replyAlertsSwitch.setOnCheckedChangeListener((btn, checked) -> onReplyAlertsToggled(checked));
        replyAlertsRowView.addView(replyAlertsSwitch);

        // Sculpted Unified Action Bar
        LinearLayout gpsActions = new LinearLayout(this);
        gpsActions.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams gaLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        gaLp.topMargin = dp(11);
        statusCard.addView(gpsActions, gaLp);

        ActionPill syncNowPill = makeActionPill("Sync GPS", UdoIcons.Icon.GPS, STYLE_PRIMARY_GRAD,
                () -> triggerInstantGpsAction(false, null));
        ActionPill saveLodgePill = makeActionPill("Save Lodge", UdoIcons.Icon.HOME, STYLE_SOFT_GREEN,
                () -> triggerInstantGpsAction(true, null));
        ActionPill pinSpotPill = makeActionPill("Pin Spot", UdoIcons.Icon.PIN, STYLE_SECONDARY,
                this::showPinSpotDialog);

        LinearLayout.LayoutParams aLp1 = new LinearLayout.LayoutParams(0, dp(40), 1.05f);
        aLp1.rightMargin = dp(6);
        LinearLayout.LayoutParams aLp2 = new LinearLayout.LayoutParams(0, dp(40), 1.05f);
        aLp2.rightMargin = dp(6);
        LinearLayout.LayoutParams aLp3 = new LinearLayout.LayoutParams(0, dp(40), 0.9f);
        gpsActions.addView(syncNowPill.root, aLp1);
        gpsActions.addView(saveLodgePill.root, aLp2);
        gpsActions.addView(pinSpotPill.root, aLp3);

        statusNoteView = new TextView(this);
        statusNoteView.setTextSize(12);
        statusNoteView.setVisibility(View.GONE);
        LinearLayout.LayoutParams snLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        snLp.topMargin = dp(9);
        statusCard.addView(statusNoteView, snLp);

        // 3. AI ENGINE & LIVE ACTIVITY PULSE CARD
        LinearLayout aiCard = makeCard();
        col.addView(aiCard);

        monitorJumpPill = new TextView(this);
        monitorJumpPill.setText("Monitor ›");
        monitorJumpPill.setTextSize(11);
        monitorJumpPill.setTypeface(Typeface.DEFAULT_BOLD);
        monitorJumpPill.setPadding(dp(10), dp(4), dp(10), dp(4));
        monitorJumpPill.setOnClickListener(v -> openDashboardSection("monitor"));
        aiCard.addView(makeSectionHeader(
                UdoIcons.Icon.BRAIN, ACCENT_VIOLET,
                "AI Engine & Live Pulse", "Active model, pool & latest replies",
                monitorJumpPill
        ));

        LinearLayout chipRow = new LinearLayout(this);
        chipRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams crLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        crLp.topMargin = dp(11);
        aiCard.addView(chipRow, crLp);

        chipModel = makeTelemetryChip("Gemini 4", UdoIcons.Icon.BRAIN, ACCENT_VIOLET);
        chipKeys = makeTelemetryChip("Keys --", UdoIcons.Icon.KEY, ACCENT_TEAL);
        chipStealth = makeTelemetryChip("Stealth --", UdoIcons.Icon.EYE, ACCENT_GREEN);

        LinearLayout.LayoutParams tc1 = new LinearLayout.LayoutParams(0, dp(32), 1.15f);
        tc1.rightMargin = dp(6);
        LinearLayout.LayoutParams tc2 = new LinearLayout.LayoutParams(0, dp(32), 0.9f);
        tc2.rightMargin = dp(6);
        LinearLayout.LayoutParams tc3 = new LinearLayout.LayoutParams(0, dp(32), 1.0f);
        chipRow.addView(chipModel.root, tc1);
        chipRow.addView(chipKeys.root, tc2);
        chipRow.addView(chipStealth.root, tc3);

        recentRepliesContainer = new LinearLayout(this);
        recentRepliesContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams rrcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rrcLp.topMargin = dp(10);
        aiCard.addView(recentRepliesContainer, rrcLp);

        // 4. QUICK PLACES (1-TAP) CARD
        LinearLayout quickCard = makeCard();
        col.addView(quickCard);

        quickOverridePill = new TextView(this);
        quickOverridePill.setText("1-Tap Override");
        quickOverridePill.setTextSize(10);
        quickOverridePill.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        quickOverridePill.setPadding(dp(8), dp(4), dp(8), dp(4));
        quickCard.addView(makeSectionHeader(
                UdoIcons.Icon.PIN, ACCENT_TEAL,
                "Quick Places", "Instant manual location switch",
                quickOverridePill
        ));

        String[][] quickRows = {
                {"Home", "home", "My Lodge", "my lodge", "School", "school"},
                {"Hilltop", "Hilltop", "Nsukka Mkt", "Nsukka market", "Orba", "Orba"}
        };
        for (int rowIdx = 0; rowIdx < quickRows.length; rowIdx++) {
            String[] rowDef = quickRows[rowIdx];
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = (rowIdx == 0) ? dp(11) : dp(7);
            quickCard.addView(r, rLp);
            for (int i = 0; i < rowDef.length; i += 2) {
                final String label = rowDef[i];
                final String val = rowDef[i + 1];
                QuickPlacePill qp = makeQuickPlacePill(label, val);
                LinearLayout.LayoutParams qLp = new LinearLayout.LayoutParams(0, dp(38), 1f);
                if (i + 2 < rowDef.length) qLp.rightMargin = dp(7);
                r.addView(qp.root, qLp);
            }
        }

        LinearLayout manualRow = new LinearLayout(this);
        manualRow.setOrientation(LinearLayout.HORIZONTAL);
        manualRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams mLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        mLp.topMargin = dp(11);
        quickCard.addView(manualRow, mLp);

        manualPlaceInput = new EditText(this);
        manualPlaceInput.setHint("Type any place (e.g. home, lodge, hilltop)");
        manualPlaceInput.setTextSize(13);
        manualPlaceInput.setSingleLine(true);
        manualPlaceInput.setPadding(dp(12), dp(10), dp(12), dp(10));
        LinearLayout.LayoutParams miLp = new LinearLayout.LayoutParams(0, dp(42), 1f);
        miLp.rightMargin = dp(8);
        manualRow.addView(manualPlaceInput, miLp);

        ActionPill setPlacePill = makeActionPill("Set", UdoIcons.Icon.SEND, STYLE_PRIMARY_GRAD, () -> {
            String txt = manualPlaceInput.getText().toString().trim();
            if (txt.isEmpty()) {
                Toast.makeText(this, "Type a place first", Toast.LENGTH_SHORT).show();
                return;
            }
            manualPlaceInput.setText("");
            sendManualPlace(txt);
        });
        manualRow.addView(setPlacePill.root, new LinearLayout.LayoutParams(dp(82), dp(42)));

        // 5. SAVED GPS SPOTS CARD
        LinearLayout placesCard = makeCard();
        col.addView(placesCard);

        savedCountBadge = new TextView(this);
        savedCountBadge.setText("0 pinned");
        savedCountBadge.setTextSize(10);
        savedCountBadge.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        savedCountBadge.setPadding(dp(8), dp(4), dp(8), dp(4));
        placesCard.addView(makeSectionHeader(
                UdoIcons.Icon.HOME, ACCENT_GREEN,
                "Saved GPS Spots", "Auto-matches your exact wording within 220m",
                savedCountBadge
        ));

        savedPlacesContainer = new LinearLayout(this);
        savedPlacesContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams spcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        spcLp.topMargin = dp(11);
        placesCard.addView(savedPlacesContainer, spcLp);

        hubTabView.setOnScrollChangeListener((v, scrollX, scrollY, oldScrollX, oldScrollY) -> {
            hubScrollNorm = Math.max(-1f, Math.min(1f, scrollY / (float) dp(340)));
            if (spatialBackdrop != null) {
                spatialBackdrop.updateMotion(hubScrollNorm, tiltX, tiltY);
            }
        });
    }

    private TextView addHeroKpiTile(LinearLayout parent, String label, int accent, String targetTab, boolean addRightMargin) {
        LinearLayout tile = new LinearLayout(this);
        tile.setOrientation(LinearLayout.VERTICAL);
        tile.setPadding(dp(7), dp(8), dp(7), dp(8));
        tile.setOnClickListener(v -> openDashboardSection(targetTab));

        LinearLayout topLine = new LinearLayout(this);
        topLine.setOrientation(LinearLayout.HORIZONTAL);
        topLine.setGravity(Gravity.CENTER_VERTICAL);
        tile.addView(topLine);

        View dot = new View(this);
        LinearLayout.LayoutParams dLp = new LinearLayout.LayoutParams(dp(5), dp(5));
        dLp.rightMargin = dp(4);
        topLine.addView(dot, dLp);

        TextView lbl = new TextView(this);
        lbl.setText(label);
        lbl.setTextSize(9.5f);
        lbl.setTypeface(Typeface.DEFAULT_BOLD);
        lbl.setSingleLine(true);
        topLine.addView(lbl);

        TextView val = new TextView(this);
        val.setText("—");
        val.setTextSize(17);
        val.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        LinearLayout.LayoutParams vLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        vLp.topMargin = dp(2);
        tile.addView(val, vLp);

        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
        if (addRightMargin) lp.rightMargin = dp(6);
        parent.addView(tile, lp);

        hubKpiTiles.add(new KpiTile(tile, dot, val, lbl, accent));
        return val;
    }

    private LauncherTile makeLauncherTile(String label, UdoIcons.Icon icon, int accent, Runnable onClick) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(dp(6), dp(7), dp(6), dp(7));
        root.setOnClickListener(v -> onClick.run());

        FrameLayout iconBox = new FrameLayout(this);
        ImageView iv = new ImageView(this);
        iconBox.addView(iv, new FrameLayout.LayoutParams(dp(15), dp(15), Gravity.CENTER));
        LinearLayout.LayoutParams ibLp = new LinearLayout.LayoutParams(dp(26), dp(26));
        ibLp.bottomMargin = dp(4);
        root.addView(iconBox, ibLp);

        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(11);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setSingleLine(true);
        tv.setGravity(Gravity.CENTER);
        tv.setEllipsize(TextUtils.TruncateAt.END);
        root.addView(tv, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        LauncherTile tile = new LauncherTile(root, iconBox, iv, tv, null, icon, accent);
        hubLauncherTiles.add(tile);
        return tile;
    }

    private LinearLayout makeSectionHeader(
            UdoIcons.Icon icon, int accent, String title, String subtitle, View rightBadge
    ) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);

        FrameLayout iconBox = new FrameLayout(this);
        ImageView iv = new ImageView(this);
        iconBox.addView(iv, new FrameLayout.LayoutParams(dp(16), dp(16), Gravity.CENTER));
        LinearLayout.LayoutParams ibLp = new LinearLayout.LayoutParams(dp(34), dp(34));
        ibLp.rightMargin = dp(10);
        row.addView(iconBox, ibLp);
        sectionBadges.add(new SectionBadge(iconBox, iv, icon, accent));

        LinearLayout textCol = new LinearLayout(this);
        textCol.setOrientation(LinearLayout.VERTICAL);
        textCol.addView(makePrimaryText(title, 15, true));
        if (subtitle != null && !subtitle.isEmpty()) {
            TextView sub = makeMutedText(subtitle, 11, false);
            sub.setSingleLine(true);
            sub.setEllipsize(TextUtils.TruncateAt.END);
            textCol.addView(sub);
        }
        row.addView(textCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        if (rightBadge != null) {
            LinearLayout.LayoutParams rbLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rbLp.leftMargin = dp(8);
            row.addView(rightBadge, rbLp);
        }
        return row;
    }

    private ActionPill makeActionPill(String label, UdoIcons.Icon icon, int style, Runnable onClick) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.HORIZONTAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(dp(7), dp(6), dp(7), dp(6));
        root.setOnClickListener(v -> onClick.run());

        ImageView iv = null;
        if (icon != null) {
            iv = new ImageView(this);
            LinearLayout.LayoutParams iLp = new LinearLayout.LayoutParams(dp(13), dp(13));
            iLp.rightMargin = dp(5);
            root.addView(iv, iLp);
        }

        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(11.5f);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setSingleLine(true);
        root.addView(tv);

        ActionPill pill = new ActionPill(root, iv, tv, icon, style);
        actionPills.add(pill);
        return pill;
    }

    private TelemetryChip makeTelemetryChip(String text, UdoIcons.Icon icon, int accent) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.HORIZONTAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(dp(6), dp(4), dp(6), dp(4));

        ImageView iv = new ImageView(this);
        LinearLayout.LayoutParams iLp = new LinearLayout.LayoutParams(dp(12), dp(12));
        iLp.rightMargin = dp(4);
        root.addView(iv, iLp);

        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(10.5f);
        tv.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        tv.setSingleLine(true);
        tv.setEllipsize(TextUtils.TruncateAt.END);
        root.addView(tv);

        return new TelemetryChip(root, iv, tv, icon, accent);
    }

    private QuickPlacePill makeQuickPlacePill(String label, String value) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.HORIZONTAL);
        root.setGravity(Gravity.CENTER);
        root.setPadding(dp(8), dp(6), dp(8), dp(6));
        root.setOnClickListener(v -> sendManualPlace(value));

        View dot = new View(this);
        LinearLayout.LayoutParams dLp = new LinearLayout.LayoutParams(dp(6), dp(6));
        dLp.rightMargin = dp(6);
        root.addView(dot, dLp);

        TextView tv = new TextView(this);
        tv.setText(label);
        tv.setTextSize(12);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        tv.setSingleLine(true);
        tv.setEllipsize(TextUtils.TruncateAt.END);
        root.addView(tv);

        QuickPlacePill qp = new QuickPlacePill(root, dot, tv, value);
        quickPlacePills.add(qp);
        return qp;
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildDashboardTab(FrameLayout content) {
        dashboardTabView = new FrameLayout(this);
        dashboardTabView.setVisibility(View.GONE);
        FrameLayout.LayoutParams dashLp = new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT);
        dashLp.bottomMargin = 0;
        content.addView(dashboardTabView, dashLp);

        webView = new WebView(this);
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setGeolocationEnabled(true);
        ws.setAllowFileAccess(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
        ws.setCacheMode(WebSettings.LOAD_DEFAULT);
        CookieManager.getInstance().setAcceptCookie(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(webView, true);
        webView.addJavascriptInterface(new NativeBridge(), "BaileyNative");
        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onGeolocationPermissionsShowPrompt(String origin, GeolocationPermissions.Callback callback) {
                boolean allowed = false;
                try {
                    String serverUrl = Prefs.getServerUrl(MainActivity.this);
                    Uri srv = Uri.parse(serverUrl);
                    Uri orig = origin != null ? Uri.parse(origin.trim().replaceAll("/+$", "")) : null;
                    if (orig != null && srv.getScheme() != null && srv.getHost() != null) {
                        int srvPort = srv.getPort() > 0 ? srv.getPort() : ("https".equalsIgnoreCase(srv.getScheme()) ? 443 : 80);
                        int origPort = orig.getPort() > 0 ? orig.getPort() : ("https".equalsIgnoreCase(orig.getScheme()) ? 443 : 80);
                        allowed = srv.getScheme().equalsIgnoreCase(orig.getScheme())
                                && srv.getHost().equalsIgnoreCase(orig.getHost())
                                && srvPort == origPort;
                    }
                } catch (Exception ignored) {
                    allowed = false;
                }
                callback.invoke(origin, allowed, false);
            }
        });
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request != null ? request.getUrl() : null;
                if (uri != null) {
                    String urlStr = uri.toString();
                    String serverUrl = Prefs.getServerUrl(MainActivity.this);
                    if (!urlStr.startsWith(serverUrl)) {
                        try {
                            startActivity(new Intent(Intent.ACTION_VIEW, uri));
                            return true;
                        } catch (Exception ignored) {}
                    }
                }
                return false;
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                String mode = isDarkTheme ? "dark" : "light";
                view.evaluateJavascript(
                        "document.body.classList.add('in-native-app');"
                                + "if (typeof window.setThemeFromNative === 'function') { window.setThemeFromNative('" + mode + "'); }"
                                + "if (typeof window.setBgThemeFromNative === 'function') { window.setBgThemeFromNative('" + currentBgThemeMode + "'); }"
                                + "if (typeof window.setBgMotionFromNative === 'function') { window.setBgMotionFromNative('" + currentBgMotion + "'); }",
                        null
                );
                if (pendingDashboardTab != null && !pendingDashboardTab.isEmpty()) {
                    final String target = pendingDashboardTab;
                    pendingDashboardTab = "";
                    view.evaluateJavascript(
                            "if (typeof switchTab === 'function') { switchTab('" + target + "'); }",
                            null
                    );
                }
            }
        });
        webView.setDownloadListener((url, userAgent, contentDisposition, mimeType, contentLength) -> {
            try {
                if (url == null || url.trim().isEmpty()) return;
                DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
                String fileName = URLUtil.guessFileName(url, contentDisposition, mimeType);
                if (fileName == null || fileName.trim().isEmpty()) {
                    fileName = "udo_download_" + System.currentTimeMillis();
                }
                req.setTitle(fileName);
                req.setDescription("Downloading from Project Udo...");
                if (mimeType != null && !mimeType.trim().isEmpty()) {
                    req.setMimeType(mimeType);
                }
                String cookie = CookieManager.getInstance().getCookie(url);
                if (cookie != null && !cookie.isEmpty()) {
                    req.addRequestHeader("Cookie", cookie);
                }
                String tok = Prefs.getAuthToken(MainActivity.this);
                if (tok != null && !tok.isEmpty()) {
                    req.addRequestHeader("Authorization", "Bearer " + tok);
                }
                if (userAgent != null && !userAgent.isEmpty()) {
                    req.addRequestHeader("User-Agent", userAgent);
                }
                req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                req.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, fileName);
                DownloadManager dm = (DownloadManager) getSystemService(DOWNLOAD_SERVICE);
                if (dm != null) {
                    dm.enqueue(req);
                    Toast.makeText(MainActivity.this, "Saving " + fileName + " to Downloads...", Toast.LENGTH_SHORT).show();
                }
            } catch (Exception e) {
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
                } catch (Exception ignored) {
                    Toast.makeText(MainActivity.this, "Download failed: " + e.getMessage(), Toast.LENGTH_SHORT).show();
                }
            }
        });
        dashboardTabView.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
    }

    private void buildSettingsTab(FrameLayout content) {
        settingsTabView = new ScrollView(this);
        settingsTabView.setFillViewport(true);
        settingsTabView.setClipToPadding(false);
        settingsTabView.setVerticalScrollBarEnabled(false);
        settingsTabView.setVisibility(View.GONE);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(14), dp(14), dp(14), dp(96));
        settingsTabView.addView(col);
        content.addView(settingsTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // 1. OPEN-AIR FLOATING 2028 SPATIAL SETTINGS HEADER
        LinearLayout sHeroBody = new LinearLayout(this);
        sHeroBody.setOrientation(LinearLayout.VERTICAL);
        sHeroBody.setPadding(dp(4), dp(4), dp(4), dp(6));
        LinearLayout.LayoutParams shLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        shLp.bottomMargin = dp(12);
        col.addView(sHeroBody, shLp);

        LinearLayout sTopRow = new LinearLayout(this);
        sTopRow.setOrientation(LinearLayout.HORIZONTAL);
        sTopRow.setGravity(Gravity.CENTER_VERTICAL);
        sHeroBody.addView(sTopRow, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        LinearLayout sLeftCol = new LinearLayout(this);
        sLeftCol.setOrientation(LinearLayout.VERTICAL);
        sTopRow.addView(sLeftCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        settingsKickerView = new TextView(this);
        settingsKickerView.setText("✦ SYSTEM CONFIGURATION");
        settingsKickerView.setTextSize(9.5f);
        settingsKickerView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        settingsKickerView.setLetterSpacing(0.10f);
        sLeftCol.addView(settingsKickerView);

        settingsHeroTitleView = new TextView(this);
        settingsHeroTitleView.setText("Settings & Setup");
        settingsHeroTitleView.setTextSize(24);
        settingsHeroTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams stLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        stLp.topMargin = dp(2);
        sLeftCol.addView(settingsHeroTitleView, stLp);

        settingsHeroSubView = new TextView(this);
        settingsHeroSubView.setText("@" + Prefs.getUsername(this) + " · Android " + APP_VERSION_LABEL);
        settingsHeroSubView.setTextSize(12);
        LinearLayout.LayoutParams ssLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ssLp.topMargin = dp(2);
        sLeftCol.addView(settingsHeroSubView, ssLp);

        settingsVersionPill = new TextView(this);
        settingsVersionPill.setText(APP_VERSION_LABEL);
        settingsVersionPill.setTextSize(11);
        settingsVersionPill.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        settingsVersionPill.setPadding(dp(11), dp(5), dp(11), dp(5));
        sTopRow.addView(settingsVersionPill);

        // 2. APPEARANCE & NANO BANANA FLOW CARD
        LinearLayout themeCard = makeCard();
        col.addView(themeCard);
        themeCard.addView(makeSectionHeader(
                UdoIcons.Icon.SUN, ACCENT_AMBER,
                "Appearance & Parallax Flow", "Syncs Light Daylight & Dark Nocturne live",
                null
        ));

        themeSegWrap = new LinearLayout(this);
        themeSegWrap.setOrientation(LinearLayout.HORIZONTAL);
        themeSegWrap.setPadding(dp(4), dp(4), dp(4), dp(4));
        LinearLayout.LayoutParams tsLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        tsLp.topMargin = dp(12);
        themeCard.addView(themeSegWrap, tsLp);

        themeLightSeg = new LinearLayout(this);
        themeLightSeg.setOrientation(LinearLayout.HORIZONTAL);
        themeLightSeg.setGravity(Gravity.CENTER);
        themeLightSeg.setPadding(dp(8), dp(8), dp(8), dp(8));
        themeLightIcon = new ImageView(this);
        LinearLayout.LayoutParams tliLp = new LinearLayout.LayoutParams(dp(15), dp(15));
        tliLp.rightMargin = dp(6);
        themeLightSeg.addView(themeLightIcon, tliLp);
        themeLightLabel = new TextView(this);
        themeLightLabel.setText("Light Daylight");
        themeLightLabel.setTextSize(12);
        themeLightLabel.setTypeface(Typeface.DEFAULT_BOLD);
        themeLightSeg.addView(themeLightLabel);
        themeLightSeg.setOnClickListener(v -> applyTheme(false, true, true));

        themeDarkSeg = new LinearLayout(this);
        themeDarkSeg.setOrientation(LinearLayout.HORIZONTAL);
        themeDarkSeg.setGravity(Gravity.CENTER);
        themeDarkSeg.setPadding(dp(8), dp(8), dp(8), dp(8));
        themeDarkIcon = new ImageView(this);
        LinearLayout.LayoutParams tdiLp = new LinearLayout.LayoutParams(dp(15), dp(15));
        tdiLp.rightMargin = dp(6);
        themeDarkSeg.addView(themeDarkIcon, tdiLp);
        themeDarkLabel = new TextView(this);
        themeDarkLabel.setText("Dark Nocturne");
        themeDarkLabel.setTextSize(12);
        themeDarkLabel.setTypeface(Typeface.DEFAULT_BOLD);
        themeDarkSeg.addView(themeDarkLabel);
        themeDarkSeg.setOnClickListener(v -> applyTheme(true, true, true));

        themeSegWrap.addView(themeLightSeg, new LinearLayout.LayoutParams(0, dp(40), 1f));
        themeSegWrap.addView(themeDarkSeg, new LinearLayout.LayoutParams(0, dp(40), 1f));

        // 3. BOT & DASHBOARD SETTINGS DEEP-LINKS
        LinearLayout botSetCard = makeCard();
        col.addView(botSetCard);
        botSetCard.addView(makeSectionHeader(
                UdoIcons.Icon.SETTINGS, ACCENT_TEAL,
                "Bot & Dashboard Settings", "Jump directly into any control panel",
                null
        ));

        Object[][] botLinkRows = {
                {
                        new Object[]{"App & Device", "QR & Pairing", "settings:device", UdoIcons.Icon.LINK, ACCENT_GREEN},
                        new Object[]{"Bot & Prompt", "Vibe & Groups", "settings:bot", UdoIcons.Icon.BRAIN, ACCENT_VIOLET}
                },
                {
                        new Object[]{"API Keys", "Gemini Pool", "settings:keys", UdoIcons.Icon.KEY, ACCENT_TEAL},
                        new Object[]{"Automations", "News & Digest", "settings:automations", UdoIcons.Icon.MONITOR, ACCENT_AMBER}
                }
        };
        for (int rIdx = 0; rIdx < botLinkRows.length; rIdx++) {
            Object[] rowDef = botLinkRows[rIdx];
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = (rIdx == 0) ? dp(11) : dp(8);
            botSetCard.addView(r, rLp);
            for (int i = 0; i < rowDef.length; i++) {
                Object[] def = (Object[]) rowDef[i];
                DeepLinkTile dl = makeDeepLinkTile(
                        (String) def[0], (String) def[1],
                        (UdoIcons.Icon) def[3], (Integer) def[4],
                        () -> openDashboardSection((String) def[2])
                );
                LinearLayout.LayoutParams bLp = new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f);
                if (i + 1 < rowDef.length) bLp.rightMargin = dp(8);
                r.addView(dl.root, bLp);
            }
        }

        // 4. APP & ACCOUNT CARD
        LinearLayout acctCard = makeCard();
        col.addView(acctCard);
        acctCard.addView(makeSectionHeader(
                UdoIcons.Icon.CONTACTS, ACCENT_VIOLET,
                "App & Account", "Identity, server & APK updates",
                null
        ));

        settingsAccountMetaView = makePrimaryText("Signed in as @" + Prefs.getUsername(this), 13, true);
        LinearLayout.LayoutParams amLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        amLp.topMargin = dp(10);
        acctCard.addView(settingsAccountMetaView, amLp);

        settingsServerMetaView = makeMutedText("Server: " + Prefs.getServerUrl(this), 11, false);
        settingsServerMetaView.setTypeface(Typeface.MONOSPACE);
        LinearLayout.LayoutParams smLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        smLp.topMargin = dp(2);
        acctCard.addView(settingsServerMetaView, smLp);

        LinearLayout acctRow1 = new LinearLayout(this);
        acctRow1.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams ar1Lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ar1Lp.topMargin = dp(12);
        acctCard.addView(acctRow1, ar1Lp);

        ActionPill renamePill = makeActionPill("Rename App", UdoIcons.Icon.BRAIN, STYLE_SECONDARY, this::promptRenameApp);
        ActionPill pinIconPill = makeActionPill("Pin Home Icon", UdoIcons.Icon.PIN, STYLE_SECONDARY,
                () -> pinDynamicHomeShortcut(Prefs.getAppName(this)));
        LinearLayout.LayoutParams ab1 = new LinearLayout.LayoutParams(0, dp(40), 1f);
        ab1.rightMargin = dp(8);
        acctRow1.addView(renamePill.root, ab1);
        acctRow1.addView(pinIconPill.root, new LinearLayout.LayoutParams(0, dp(40), 1f));

        LinearLayout acctRow2 = new LinearLayout(this);
        acctRow2.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams ar2Lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ar2Lp.topMargin = dp(8);
        acctCard.addView(acctRow2, ar2Lp);

        ActionPill serverPill = makeActionPill("Server URL", UdoIcons.Icon.LINK, STYLE_SECONDARY, this::promptEditServerUrl);
        ActionPill apkPill = makeActionPill("Update APK", UdoIcons.Icon.REFRESH, STYLE_PRIMARY_GRAD, () -> {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(APK_DOWNLOAD_URL + "?t=" + System.currentTimeMillis())));
            } catch (Exception e) {
                Toast.makeText(this, "Could not open download link.", Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams ab2 = new LinearLayout.LayoutParams(0, dp(40), 1f);
        ab2.rightMargin = dp(8);
        acctRow2.addView(serverPill.root, ab2);
        acctRow2.addView(apkPill.root, new LinearLayout.LayoutParams(0, dp(40), 1f));

        settingsSignOutPill = makeActionPill("Sign Out", null, STYLE_DANGER, this::doLogout);
        LinearLayout.LayoutParams soLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(40));
        soLp.topMargin = dp(10);
        acctCard.addView(settingsSignOutPill.root, soLp);

        // 5. SCREEN-LOCK RELIABILITY CHECKLIST CARD
        LinearLayout permCard = makeCard();
        col.addView(permCard);
        permCard.addView(makeSectionHeader(
                UdoIcons.Icon.SHIELD, ACCENT_GREEN,
                "Screen-Lock Reliability", "Keep all 4 green so Android never pauses GPS",
                null
        ));

        permChecklistContainer = new LinearLayout(this);
        permChecklistContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams pcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pcLp.topMargin = dp(11);
        permCard.addView(permChecklistContainer, pcLp);

        settingsTabView.setOnScrollChangeListener((v, scrollX, scrollY, oldScrollX, oldScrollY) -> {
            settingsScrollNorm = Math.max(-1f, Math.min(1f, scrollY / (float) dp(340)));
            if (spatialBackdrop != null) {
                spatialBackdrop.updateMotion(settingsScrollNorm, tiltX, tiltY);
            }
        });
    }

    private DeepLinkTile makeDeepLinkTile(
            String title, String sub, UdoIcons.Icon icon, int accent, Runnable onClick
    ) {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.HORIZONTAL);
        root.setGravity(Gravity.CENTER_VERTICAL);
        root.setPadding(dp(10), dp(10), dp(9), dp(10));
        root.setOnClickListener(v -> onClick.run());

        FrameLayout iconBox = new FrameLayout(this);
        ImageView iv = new ImageView(this);
        iconBox.addView(iv, new FrameLayout.LayoutParams(dp(15), dp(15), Gravity.CENTER));
        LinearLayout.LayoutParams ibLp = new LinearLayout.LayoutParams(dp(30), dp(30));
        ibLp.rightMargin = dp(8);
        root.addView(iconBox, ibLp);

        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        TextView t = new TextView(this);
        t.setText(title);
        t.setTextSize(12);
        t.setTypeface(Typeface.DEFAULT_BOLD);
        t.setSingleLine(true);
        t.setEllipsize(TextUtils.TruncateAt.END);
        col.addView(t);

        TextView s = new TextView(this);
        s.setText(sub);
        s.setTextSize(10);
        s.setSingleLine(true);
        s.setEllipsize(TextUtils.TruncateAt.END);
        col.addView(s);
        root.addView(col, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        ImageView chev = new ImageView(this);
        root.addView(chev, new LinearLayout.LayoutParams(dp(12), dp(12)));

        DeepLinkTile dl = new DeepLinkTile(root, iconBox, iv, t, s, chev, icon, accent);
        settingsDeepLinks.add(dl);
        return dl;
    }

    private LinearLayout makeCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(16), dp(15), dp(16), dp(16));
        ThemePalette.elevate(card, 4);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(13);
        card.setLayoutParams(lp);
        cardViews.add(card);
        return card;
    }

    private TextView makePrimaryText(String text, int sp, boolean bold) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(sp);
        if (bold) tv.setTypeface(Typeface.DEFAULT_BOLD);
        primaryTextViews.add(tv);
        return tv;
    }

    private TextView makeMutedText(String text, int sp, boolean bold) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(sp);
        if (bold) tv.setTypeface(Typeface.DEFAULT_BOLD);
        mutedTextViews.add(tv);
        return tv;
    }

    private int accentFg(ThemePalette p, int accent) {
        switch (accent) {
            case ACCENT_GREEN: return p.greenText;
            case ACCENT_TEAL: return p.tealText;
            case ACCENT_AMBER: return p.amberText;
            case ACCENT_VIOLET: return p.violetText;
            default: return p.muted;
        }
    }

    private int accentBg(ThemePalette p, int accent) {
        switch (accent) {
            case ACCENT_GREEN: return p.greenSoft;
            case ACCENT_TEAL: return p.tealSoft;
            case ACCENT_AMBER: return p.amberBg;
            case ACCENT_VIOLET: return p.violetSoft;
            default: return p.surfaceAlt;
        }
    }

    private int accentBorder(ThemePalette p, int accent) {
        switch (accent) {
            case ACCENT_GREEN: return p.greenBorder;
            case ACCENT_TEAL: return p.tealBorder;
            case ACCENT_AMBER: return p.amberBorder;
            case ACCENT_VIOLET: return p.violetBorder;
            default: return p.border;
        }
    }

    private void applyTheme(boolean dark, boolean animate, boolean syncWebView) {
        isDarkTheme = dark;
        Prefs.setTheme(this, dark ? "dark" : "light");
        ThemePalette p = ThemePalette.of(dark, currentBgPack);
        ThemePalette.applySystemBars(this, dark, currentBgPack);

        if (spatialBackdrop != null) {
            spatialBackdrop.setPack(currentBgPack, dark, animate);
            spatialBackdrop.setMotionMode(currentBgMotion);
            spatialBackdrop.setBotAura(currentBotAura);
        }
        rootLayout.setBackgroundColor(Color.TRANSPARENT);
        topBar.setBackground(ThemePalette.spatialGlass(
                this, p.headerBg, p.borderTop, p.borderBottom, p.specularSheen, 24));
        appTitleView.setTextColor(p.text);

        reloadWebBtn.setBackground(ThemePalette.spatialGlassRipple(
                this, p.surfaceAlt, p.borderTop, p.borderBottom, p.specularSheen, 999, p.ripple));
        reloadWebIcon.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.REFRESH, 16, p.text));

        topThemePill.setBackground(ThemePalette.spatialGlassRipple(
                this, p.surfaceAlt, p.borderTop, p.borderBottom, p.specularSheen, 999, p.ripple));
        topThemeIcon.setImageDrawable(UdoIcons.of(this, dark ? UdoIcons.Icon.SUN : UdoIcons.Icon.MOON, 14,
                dark ? p.amberText : p.violetText));
        topThemeLabel.setText(dark ? "Light" : "Dark");
        topThemeLabel.setTextColor(p.text);

        bottomNavBar.setBackground(ThemePalette.spatialGlass(
                this, p.dockBg, p.borderTop, p.borderBottom, p.specularSheen, 28));

        hubKickerView.setTextColor(p.kicker);
        hubHeroTitleView.setTextColor(p.heroTitle);
        hubStatsSummaryView.setTextColor(p.heroSub);

        settingsKickerView.setTextColor(p.kicker);
        settingsHeroTitleView.setTextColor(p.heroTitle);
        settingsHeroSubView.setTextColor(p.heroSub);
        settingsVersionPill.setTextColor(p.glassText);
        settingsVersionPill.setBackground(ThemePalette.spatialGlass(
                this, p.glassBgStrong, p.borderTop, p.borderBottom, p.specularSheen, 999));

        for (KpiTile k : hubKpiTiles) {
            int fg = accentFg(p, k.accent);
            k.root.setBackground(ThemePalette.spatialGlassRipple(
                    this, p.glassBgStrong, p.borderTop, p.borderBottom, p.specularSheen, 16, p.ripple));
            k.dot.setBackground(ThemePalette.pill(this, fg, 0));
            k.label.setTextColor(p.muted);
            k.value.setTextColor(p.glassText);
        }

        for (LauncherTile t : hubLauncherTiles) {
            int fg = accentFg(p, t.accent);
            t.root.setBackground(ThemePalette.spatialGlassRipple(
                    this, p.glassBg, p.borderTop, p.borderBottom, p.specularSheen, 16, p.ripple));
            t.iconBox.setBackground(ThemePalette.rounded(this, accentBg(p, t.accent), accentBorder(p, t.accent), 10));
            t.iconView.setImageDrawable(UdoIcons.of(this, t.icon, 15, fg));
            t.labelView.setTextColor(p.glassText);
            if (t.chevronView != null) {
                t.chevronView.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.CHEVRON, 11, p.hint));
            }
        }

        for (LinearLayout card : cardViews) {
            card.setBackground(ThemePalette.spatialGlass(
                    this, p.surface, p.borderTop, p.borderBottom, p.specularSheen, 22));
        }
        for (TextView tv : primaryTextViews) {
            tv.setTextColor(p.text);
        }
        for (TextView tv : mutedTextViews) {
            tv.setTextColor(p.muted);
        }
        for (SectionBadge sb : sectionBadges) {
            sb.box.setBackground(ThemePalette.rounded(this, accentBg(p, sb.accent), accentBorder(p, sb.accent), 10));
            sb.iconView.setImageDrawable(UdoIcons.of(this, sb.icon, 16, accentFg(p, sb.accent)));
        }
        for (ActionPill ap : actionPills) {
            if (ap.style == STYLE_PRIMARY_GRAD) {
                ap.root.setBackground(ThemePalette.rippleGradient(this, p.green, p.greenGradEnd, 0, 12, true, 0x33FFFFFF));
                ap.labelView.setTextColor(p.accentContrast);
                if (ap.iconView != null && ap.icon != null) {
                    ap.iconView.setImageDrawable(UdoIcons.of(this, ap.icon, 14, p.accentContrast));
                }
            } else if (ap.style == STYLE_SOFT_GREEN) {
                ap.root.setBackground(ThemePalette.rippleRounded(this, p.greenSoft, p.greenBorder, 12, p.ripple));
                ap.labelView.setTextColor(p.greenText);
                if (ap.iconView != null && ap.icon != null) {
                    ap.iconView.setImageDrawable(UdoIcons.of(this, ap.icon, 14, p.greenText));
                }
            } else if (ap.style == STYLE_DANGER) {
                ap.root.setBackground(ThemePalette.rippleRounded(this, p.redBg, p.redBorder, 12, 0x26B91C1C));
                ap.labelView.setTextColor(p.redText);
                if (ap.iconView != null && ap.icon != null) {
                    ap.iconView.setImageDrawable(UdoIcons.of(this, ap.icon, 14, p.redText));
                }
            } else {
                ap.root.setBackground(ThemePalette.rippleRounded(this, p.surfaceAlt, p.border, 12, p.ripple));
                ap.labelView.setTextColor(p.text);
                if (ap.iconView != null && ap.icon != null) {
                    ap.iconView.setImageDrawable(UdoIcons.of(this, ap.icon, 14, p.text));
                }
            }
        }

        // Presence Bubble & Chips
        presenceSourceBadge.setTextColor(p.greenText);
        presenceSourceBadge.setBackground(ThemePalette.pill(this, p.greenSoft, p.greenBorder));
        replyBubbleCard.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 14));
        replyAccentRail.setBackground(ThemePalette.pill(this, p.green, 0));
        replyPreviewView.setTextColor(p.greenText);
        statusNoteView.setTextColor(p.greenText);
        placeChipView.setTextColor(p.text);
        placeChipView.setBackground(ThemePalette.pill(this, p.surface, p.border));

        switchRowView.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 13));
        switchIconBox.setBackground(ThemePalette.rounded(this, p.greenSoft, p.greenBorder, 9));
        switchIconView.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.SHIELD, 15, p.greenText));
        if (trackingSwitch != null) {
            int[][] swStates = new int[][]{new int[]{android.R.attr.state_checked}, new int[]{}};
            trackingSwitch.setThumbTintList(new ColorStateList(swStates, new int[]{p.green, p.muted}));
            trackingSwitch.setTrackTintList(new ColorStateList(swStates, new int[]{p.greenBorder, p.border}));
        }
        if (replyAlertsRowView != null) {
            replyAlertsRowView.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 13));
            replyAlertsIconBox.setBackground(ThemePalette.rounded(this, p.tealSoft, p.tealBorder, 9));
            replyAlertsIconView.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.ALERTS, 15, p.tealText));
            replyAlertsTestPill.setTextColor(p.tealText);
            replyAlertsTestPill.setBackground(ThemePalette.rippleRounded(this, p.tealSoft, p.tealBorder, 999, p.ripple));
            if (replyAlertsSwitch != null) {
                int[][] swStates = new int[][]{new int[]{android.R.attr.state_checked}, new int[]{}};
                replyAlertsSwitch.setThumbTintList(new ColorStateList(swStates, new int[]{p.tealText, p.muted}));
                replyAlertsSwitch.setTrackTintList(new ColorStateList(swStates, new int[]{p.tealBorder, p.border}));
            }
        }

        monitorJumpPill.setTextColor(p.violetText);
        monitorJumpPill.setBackground(ThemePalette.rippleRounded(this, p.violetSoft, p.violetBorder, 999, p.ripple));
        quickOverridePill.setTextColor(p.tealText);
        quickOverridePill.setBackground(ThemePalette.pill(this, p.tealSoft, p.tealBorder));
        savedCountBadge.setTextColor(p.greenText);
        savedCountBadge.setBackground(ThemePalette.pill(this, p.greenSoft, p.greenBorder));

        manualPlaceInput.setTextColor(p.text);
        manualPlaceInput.setHintTextColor(p.hint);
        manualPlaceInput.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));

        permBannerView.setBackground(ThemePalette.rippleRounded(this, p.amberBg, p.amberBorder, 14, p.ripple));
        permBannerIcon.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.WARN, 16, p.amberText));
        permBannerTextView.setTextColor(p.amberText);

        // Theme switcher in Settings
        themeSegWrap.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 13));
        themeLightSeg.setBackground(dark
                ? ThemePalette.rippleRounded(this, Color.TRANSPARENT, 0, 10, p.ripple)
                : ThemePalette.rippleGradient(this, p.green, p.greenGradEnd, 0, 10, true, 0x33FFFFFF));
        themeLightLabel.setTextColor(dark ? p.muted : p.accentContrast);
        themeLightIcon.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.SUN, 15, dark ? p.muted : p.accentContrast));

        themeDarkSeg.setBackground(dark
                ? ThemePalette.rippleGradient(this, p.green, p.greenGradEnd, 0, 10, true, 0x33FFFFFF)
                : ThemePalette.rippleRounded(this, Color.TRANSPARENT, 0, 10, p.ripple));
        themeDarkLabel.setTextColor(dark ? p.accentContrast : p.muted);
        themeDarkIcon.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.MOON, 15, dark ? p.accentContrast : p.muted));

        for (DeepLinkTile dl : settingsDeepLinks) {
            int fg = accentFg(p, dl.accent);
            dl.root.setBackground(ThemePalette.rippleRounded(this, p.surfaceAlt, p.border, 13, p.ripple));
            dl.iconBox.setBackground(ThemePalette.rounded(this, accentBg(p, dl.accent), 0, 9));
            dl.iconView.setImageDrawable(UdoIcons.of(this, dl.icon, 15, fg));
            dl.titleView.setTextColor(p.text);
            dl.subView.setTextColor(p.muted);
            dl.chevronView.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.CHEVRON, 12, p.hint));
        }

        if (webView != null) {
            webView.setBackgroundColor(Color.TRANSPARENT);
            if (syncWebView && dashboardLoaded) {
                String mode = dark ? "dark" : "light";
                webView.evaluateJavascript(
                        "if (typeof window.setThemeFromNative === 'function') { window.setThemeFromNative('" + mode + "'); }",
                        null
                );
            }
        }

        applyStatusBadgeColors();
        styleTelemetryChips();
        updateQuickPlaceHighlights();
        updateLockChip();
        updateBottomNavStyles();
        refreshPermissionsChecklist();
        renderRecentReplies(lastRecentReplies);
        if (lastSavedPlaces != null) {
            renderSavedPlaces(lastSavedPlaces);
        }
    }

    private void styleTelemetryChips() {
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        TelemetryChip[] chips = {chipModel, chipKeys, chipStealth};
        for (TelemetryChip c : chips) {
            if (c == null) continue;
            int fg = accentFg(p, c.accent);
            c.root.setBackground(ThemePalette.pill(this, accentBg(p, c.accent), accentBorder(p, c.accent)));
            c.iconView.setImageDrawable(UdoIcons.of(this, c.icon, 13, fg));
            c.textView.setTextColor(fg);
        }
    }

    private void updateLockChip() {
        if (lockChipView == null) return;
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        boolean on = Prefs.isTrackingEnabled(this);
        lockChipView.setText(on ? "24/7 LOCK ON" : "LOCK SYNC OFF");
        lockChipView.setTextColor(on ? p.greenText : p.amberText);
        lockChipView.setBackground(ThemePalette.pill(this, on ? p.greenSoft : p.amberBg, on ? p.greenBorder : p.amberBorder));
    }

    private void updateQuickPlaceHighlights() {
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        String cur = Prefs.getLastLocation(this);
        String curNorm = cur == null ? "" : cur.trim().toLowerCase(Locale.US);
        for (QuickPlacePill qp : quickPlacePills) {
            String valNorm = qp.value.trim().toLowerCase(Locale.US);
            boolean active = !curNorm.isEmpty() && (curNorm.equals(valNorm) || curNorm.contains(valNorm));
            if (active) {
                qp.root.setBackground(ThemePalette.rippleRounded(this, p.greenSoft, p.greenBorder, 12, p.ripple));
                qp.dot.setBackground(ThemePalette.pill(this, p.greenText, 0));
                qp.label.setTextColor(p.greenText);
            } else {
                qp.root.setBackground(ThemePalette.rippleRounded(this, p.surfaceAlt, p.border, 12, p.ripple));
                qp.dot.setBackground(ThemePalette.pill(this, p.hint, 0));
                qp.label.setTextColor(p.text);
            }
        }
    }

    private void applyStatusBadgeColors() {
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        int dotColor;
        if (lastStatusMode == 1) {
            topStatusBadgeView.setText("ONLINE");
            topStatusBadgeView.setTextColor(p.greenText);
            topStatusBadgeView.setBackground(ThemePalette.pill(this, p.greenSoft, p.greenBorder));
            dotColor = p.greenText;
        } else if (lastStatusMode == 2) {
            topStatusBadgeView.setText("PAUSED");
            topStatusBadgeView.setTextColor(p.amberText);
            topStatusBadgeView.setBackground(ThemePalette.pill(this, p.amberBg, p.amberBorder));
            dotColor = p.amberText;
        } else if (lastStatusMode == 3) {
            topStatusBadgeView.setText("OFFLINE");
            topStatusBadgeView.setTextColor(p.redText);
            topStatusBadgeView.setBackground(ThemePalette.pill(this, p.redBg, p.redBorder));
            dotColor = p.redText;
        } else {
            topStatusBadgeView.setText("SYNCING");
            topStatusBadgeView.setTextColor(p.muted);
            topStatusBadgeView.setBackground(ThemePalette.pill(this, p.surfaceAlt, p.border));
            dotColor = p.muted;
        }
        brandDotView.setBackground(ThemePalette.pill(this, dotColor, 0));
        brandDotHalo.setBackground(ThemePalette.pill(this, dotColor, 0));
        String aura = (lastStatusMode == 3) ? "offline" : (lastPaused ? "paused" : "active");
        if (!aura.equals(currentBotAura)) {
            currentBotAura = aura;
            if (spatialBackdrop != null) {
                spatialBackdrop.setBotAura(aura);
            }
        }

        // Hero Bot Power Toggle Pill
        if (botPowerPill != null) {
            if (lastPaused) {
                botPowerPill.setBackground(ThemePalette.rippleRounded(this, p.amberBg, p.amberBorder, 999, p.ripple));
                botPowerIcon.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.PLAY, 13, p.amberText));
                botPowerLabel.setText("Paused");
                botPowerLabel.setTextColor(p.amberText);
            } else {
                botPowerPill.setBackground(ThemePalette.rippleRounded(this, p.glassBgStrong, p.greenBorder, 999, p.ripple));
                botPowerIcon.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.PAUSE, 13, p.greenText));
                botPowerLabel.setText("Active");
                botPowerLabel.setTextColor(p.greenText);
            }
        }
    }

    private void toggleBotPower() {
        if (botPowerBusy) return;
        botPowerBusy = true;
        final boolean targetPause = !lastPaused;
        Toast.makeText(this, targetPause ? "Pausing Udo..." : "Resuming Udo...", Toast.LENGTH_SHORT).show();
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.setBotPaused(this, targetPause);
            runOnUiThread(() -> {
                botPowerBusy = false;
                if (res.statusCode == 401) {
                    goToLogin();
                    return;
                }
                if (!res.ok) {
                    Toast.makeText(this, res.error.isEmpty() ? "Could not toggle bot state." : res.error, Toast.LENGTH_SHORT).show();
                    return;
                }
                lastPaused = targetPause;
                lastStatusMode = targetPause ? 2 : 1;
                applyStatusBadgeColors();
                Toast.makeText(this, targetPause ? "Udo paused." : "Udo is back active!", Toast.LENGTH_SHORT).show();
                fetchMobileOverview();
            });
        });
    }

    private void updateBottomNavStyles() {
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        styleNavTabItem(navHubItem, currentTab == TAB_HUB, p);
        styleNavTabItem(navDashItem, currentTab == TAB_DASHBOARD, p);
        styleNavTabItem(navSettingsItem, currentTab == TAB_SETTINGS, p);
    }

    private void styleNavTabItem(NavTabItem item, boolean active, ThemePalette p) {
        if (item == null) return;
        if (active) {
            item.root.setBackground(ThemePalette.spatialGlassRipple(
                    this, p.greenSoft, p.greenBorder, p.greenBorder, p.specularSheen, 22, p.ripple));
            item.iconView.setImageDrawable(UdoIcons.of(this, item.icon, 18, p.greenText));
            item.labelView.setTextColor(p.greenText);
        } else {
            item.root.setBackground(ThemePalette.rippleRounded(this, Color.TRANSPARENT, 0, 22, p.ripple));
            item.iconView.setImageDrawable(UdoIcons.of(this, item.icon, 18, p.muted));
            item.labelView.setTextColor(p.muted);
        }
    }

    private View tabViewFor(int index) {
        return index == TAB_HUB ? hubTabView : (index == TAB_DASHBOARD ? dashboardTabView : settingsTabView);
    }

    private void showTab(int index) {
        showTab(index, true, 0);
    }

    private void showTab(int index, boolean recordHistory, int slideDir) {
        int prevTab = currentTab;
        if (recordHistory && index != currentTab) {
            Integer top = nativeTabHistory.peekLast();
            if (top == null || top != currentTab) {
                nativeTabHistory.addLast(currentTab);
                while (nativeTabHistory.size() > 30) {
                    nativeTabHistory.removeFirst();
                }
            }
        }
        boolean changed = index != prevTab;
        int effectiveDir = slideDir != 0 ? slideDir : (changed ? (index > prevTab ? 1 : -1) : 0);
        currentTab = index;
        reloadWebBtn.setVisibility(index == TAB_DASHBOARD ? View.VISIBLE : View.GONE);
        updateBottomNavStyles();

        View outgoing = changed ? tabViewFor(prevTab) : null;
        View incoming = tabViewFor(index);
        View[] all = {hubTabView, dashboardTabView, settingsTabView};

        // Cancel stale animations cleanly
        final int token = ++tabAnimToken;
        for (View v : all) {
            if (v != null) v.animate().cancel();
        }
        // Subtle pop on the active bottom-dock tab pill
        NavTabItem activeNav = index == TAB_HUB ? navHubItem : (index == TAB_DASHBOARD ? navDashItem : navSettingsItem);
        if (changed && activeNav != null && activeNav.iconView != null) {
            activeNav.iconView.animate().cancel();
            activeNav.iconView.setScaleX(0.84f);
            activeNav.iconView.setScaleY(0.84f);
            activeNav.iconView.animate()
                    .scaleX(1f).scaleY(1f)
                    .setDuration(260)
                    .setInterpolator(new OvershootInterpolator(1.6f))
                    .start();
        }

        float w = (rootLayout != null && rootLayout.getWidth() > 0)
                ? rootLayout.getWidth()
                : getResources().getDisplayMetrics().widthPixels;
        float slidePx = Math.max(dp(72), w * 0.24f);

        if (changed && effectiveDir != 0 && outgoing != null && incoming != null) {
            for (View v : all) {
                if (v != null && v != outgoing && v != incoming) {
                    v.setVisibility(View.GONE);
                    v.setTranslationX(0f);
                    v.setAlpha(1f);
                    v.setScaleX(1f);
                    v.setScaleY(1f);
                }
            }
            float outTargetX = effectiveDir > 0 ? -slidePx : slidePx;
            float inStartX = effectiveDir > 0 ? slidePx : -slidePx;

            outgoing.setVisibility(View.VISIBLE);
            outgoing.animate()
                    .translationX(outTargetX)
                    .alpha(0f)
                    .scaleX(0.965f)
                    .scaleY(0.965f)
                    .setDuration(260)
                    .setInterpolator(smoothInterpolator)
                    .withEndAction(() -> {
                        if (tabAnimToken == token && currentTab != prevTab) {
                            outgoing.setVisibility(View.GONE);
                            outgoing.setTranslationX(0f);
                            outgoing.setAlpha(1f);
                            outgoing.setScaleX(1f);
                            outgoing.setScaleY(1f);
                        }
                    })
                    .start();

            incoming.setVisibility(View.VISIBLE);
            incoming.setTranslationX(inStartX);
            incoming.setAlpha(0.18f);
            incoming.setScaleX(0.97f);
            incoming.setScaleY(0.97f);
            incoming.animate()
                    .translationX(0f)
                    .alpha(1f)
                    .scaleX(1f)
                    .scaleY(1f)
                    .setDuration(310)
                    .setInterpolator(smoothInterpolator)
                    .start();
        } else {
            for (View v : all) {
                if (v == null) continue;
                boolean on = v == incoming;
                v.setVisibility(on ? View.VISIBLE : View.GONE);
                v.setTranslationX(0f);
                v.setAlpha(1f);
                v.setScaleX(1f);
                v.setScaleY(1f);
            }
        }

        if (index == TAB_DASHBOARD && !dashboardLoaded) {
            dashboardLoaded = true;
            String base = Prefs.getServerUrl(this);
            String target = base;
            if (pendingDashboardTab != null && !pendingDashboardTab.isEmpty()) {
                if (pendingDashboardTab.startsWith("settings:")) {
                    String sub = pendingDashboardTab.substring("settings:".length());
                    target = base + "/settings#" + ("keys".equals(sub) ? "keys" : ("device".equals(sub) ? "settings" : "settings-" + sub));
                } else {
                    target = base + "/#" + pendingDashboardTab;
                }
            }
            webView.loadUrl(target);
        }
    }

    private void openDashboardSection(String tabName) {
        String cleanTab = (tabName == null || tabName.trim().isEmpty()) ? "monitor" : tabName.trim();
        if (!dashboardLoaded) {
            pendingDashboardTab = cleanTab;
            showTab(TAB_DASHBOARD);
            return;
        }
        showTab(TAB_DASHBOARD);
        if (webView != null) {
            webView.evaluateJavascript(
                    "if (typeof switchTab === 'function') { switchTab('" + cleanTab + "'); } else { location.hash = '#" + cleanTab + "'; }",
                    null
            );
        }
    }

    private String shortModelLabel(String raw) {
        if (raw == null || raw.trim().isEmpty()) return "Gemini 4";
        String m = raw.trim().toLowerCase(Locale.US);
        if (m.contains("hydrogen")) return "4-Hydrogen";
        if (m.contains("neon")) return "4-Neon";
        if (m.contains("carbon")) return "4-Carbon";
        if (m.contains("3.8")) return "3.8 Flash";
        if (m.contains("3.6")) return "3.6 Flash";
        if (m.contains("3.5")) return "3.5 Lite";
        if (m.contains("gemma")) return "Gemma 4";
        return raw.length() > 14 ? raw.substring(0, 14) : raw;
    }

    private String formatCompactNumber(long n) {
        if (n >= 1_000_000L) return String.format(Locale.US, "%.1fM", n / 1_000_000.0);
        if (n >= 1_000L) return String.format(Locale.US, "%.1fk", n / 1_000.0);
        return String.valueOf(n);
    }

    private void fetchMobileOverview() {
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.getMobileOverview(this);
            runOnUiThread(() -> {
                if (topStatusBadgeView == null || hubStatsSummaryView == null) return;
                if (res.statusCode == 401) {
                    goToLogin();
                    return;
                }
                if (!res.ok) {
                    lastStatusMode = 3;
                    applyStatusBadgeColors();
                    return;
                }
                boolean connected = res.json.optBoolean("connected", false);
                boolean paused = res.json.optBoolean("paused", false);
                int statuses = res.json.optInt("saved_statuses", 0);
                int promises = res.json.optInt("open_commitments", 0);
                int repliesToday = res.json.optInt("bot_replies_today", 0);
                int alerts = res.json.optInt("alerts_total", 0);
                String activeModel = res.json.optString("active_model", "");
                int keysCount = res.json.optInt("api_keys_count", 0);
                long tokensToday = res.json.optLong("tokens_today", 0L);
                boolean saverOn = res.json.optBoolean("status_saver_enabled", false);
                boolean stealthOn = res.json.optBoolean("status_stealth_mode", false);
                JSONArray recentReplies = res.json.optJSONArray("recent_replies");

                lastPaused = paused;
                lastActiveModel = activeModel;
                lastApiKeysCount = keysCount;
                lastTokensToday = tokensToday;
                lastStatusSaverEnabled = saverOn;
                lastStatusStealthMode = stealthOn;

                if (!connected) {
                    lastStatusMode = 0;
                } else if (paused) {
                    lastStatusMode = 2;
                } else {
                    lastStatusMode = 1;
                }
                applyStatusBadgeColors();

                if (kpiRepliesVal != null) kpiRepliesVal.setText(String.valueOf(repliesToday));
                if (kpiStatusesVal != null) kpiStatusesVal.setText(String.valueOf(statuses));
                if (kpiAlertsVal != null) kpiAlertsVal.setText(String.valueOf(alerts));
                if (kpiPromisesVal != null) kpiPromisesVal.setText(String.valueOf(promises));

                String modelShort = shortModelLabel(lastActiveModel);
                StringBuilder summary = new StringBuilder();
                summary.append(modelShort);
                if (lastApiKeysCount > 0) summary.append(" · ").append(lastApiKeysCount).append(" keys");
                if (lastTokensToday > 0) summary.append(" · ").append(formatCompactNumber(lastTokensToday)).append(" tok");
                hubStatsSummaryView.setText(summary.toString());

                if (chipModel != null) chipModel.textView.setText(modelShort);
                if (chipKeys != null) {
                    chipKeys.textView.setText(lastApiKeysCount > 0 ? (lastApiKeysCount + " Keys") : "No Keys");
                    chipKeys.accent = lastApiKeysCount > 0 ? ACCENT_TEAL : ACCENT_AMBER;
                }
                if (chipStealth != null) {
                    if (lastStatusSaverEnabled && lastStatusStealthMode) {
                        chipStealth.textView.setText("Stealth ON");
                        chipStealth.accent = ACCENT_GREEN;
                    } else if (lastStatusSaverEnabled) {
                        chipStealth.textView.setText("Saver ON");
                        chipStealth.accent = ACCENT_TEAL;
                    } else {
                        chipStealth.textView.setText("Saver OFF");
                        chipStealth.accent = ACCENT_MUTED;
                    }
                }
                styleTelemetryChips();
                renderRecentReplies(recentReplies);
            });
        });
    }

    private void renderRecentReplies(JSONArray replies) {
        lastRecentReplies = replies;
        if (recentRepliesContainer == null) return;
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        recentRepliesContainer.removeAllViews();

        if (replies == null || replies.length() == 0) {
            LinearLayout emptyRow = new LinearLayout(this);
            emptyRow.setOrientation(LinearLayout.HORIZONTAL);
            emptyRow.setGravity(Gravity.CENTER_VERTICAL);
            emptyRow.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
            emptyRow.setPadding(dp(12), dp(10), dp(12), dp(10));
            TextView tv = new TextView(this);
            tv.setText("Live feed ready — recent AI replies appear here automatically.");
            tv.setTextColor(p.muted);
            tv.setTextSize(12);
            emptyRow.addView(tv);
            recentRepliesContainer.addView(emptyRow);
            return;
        }

        int count = Math.min(3, replies.length());
        for (int i = 0; i < count; i++) {
            JSONObject item = replies.optJSONObject(i);
            if (item == null) continue;
            String chatName = item.optString("chat_name", "Chat").trim();
            if (chatName.isEmpty()) chatName = "WhatsApp Chat";
            boolean isGroup = item.optBoolean("is_group", false);
            String replyText = item.optString("reply_text", "").replace("\n", " ").trim();
            String replyReason = item.optString("reply_reason", "").trim();
            String quoteText = item.optString("quote_text", "").replace("\n", " ").trim();
            String replyStatus = item.optString("status", "").trim();
            String watTime = item.optString("wat_time", "").replace(" WAT", "").trim();

            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackground(ThemePalette.rippleRounded(this, p.surfaceAlt, p.border, 12, p.ripple));
            row.setPadding(dp(10), dp(9), dp(10), dp(9));
            row.setOnClickListener(v -> openDashboardSection("monitor"));
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            if (i + 1 < count) rLp.bottomMargin = dp(6);
            recentRepliesContainer.addView(row, rLp);

            // Avatar initial circle
            TextView avatar = new TextView(this);
            avatar.setText(chatName.substring(0, 1).toUpperCase(Locale.US));
            avatar.setTextSize(12);
            avatar.setTypeface(Typeface.DEFAULT_BOLD);
            avatar.setGravity(Gravity.CENTER);
            int avAcc = isGroup ? ACCENT_VIOLET : ACCENT_GREEN;
            avatar.setTextColor(accentFg(p, avAcc));
            avatar.setBackground(ThemePalette.pill(this, accentBg(p, avAcc), accentBorder(p, avAcc)));
            LinearLayout.LayoutParams avLp = new LinearLayout.LayoutParams(dp(30), dp(30));
            avLp.rightMargin = dp(10);
            row.addView(avatar, avLp);

            LinearLayout textCol = new LinearLayout(this);
            textCol.setOrientation(LinearLayout.VERTICAL);
            row.addView(textCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            LinearLayout headLine = new LinearLayout(this);
            headLine.setOrientation(LinearLayout.HORIZONTAL);
            headLine.setGravity(Gravity.CENTER_VERTICAL);
            textCol.addView(headLine);

            TextView nameTv = new TextView(this);
            nameTv.setText(chatName);
            nameTv.setTextColor(p.text);
            nameTv.setTextSize(12);
            nameTv.setTypeface(Typeface.DEFAULT_BOLD);
            nameTv.setSingleLine(true);
            nameTv.setEllipsize(TextUtils.TruncateAt.END);
            headLine.addView(nameTv, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            if (!watTime.isEmpty()) {
                TextView timeTv = new TextView(this);
                timeTv.setText(watTime);
                timeTv.setTextColor(p.hint);
                timeTv.setTextSize(10);
                timeTv.setTypeface(Typeface.MONOSPACE);
                LinearLayout.LayoutParams tmLp = new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
                tmLp.leftMargin = dp(6);
                headLine.addView(timeTv, tmLp);
            }

            String prefix = "auto_deleted".equals(replyStatus) ? "🛡️ Auto-Unsent: " : (!quoteText.isEmpty() ? "↩ " : "");
            String subSummary = replyText.isEmpty() ? "Replied" : (prefix + replyText);
            if (!replyReason.isEmpty()) {
                subSummary = subSummary + " · " + replyReason;
            }
            TextView bodyTv = new TextView(this);
            bodyTv.setText(subSummary);
            bodyTv.setTextColor(p.muted);
            bodyTv.setTextSize(11);
            bodyTv.setSingleLine(true);
            bodyTv.setEllipsize(TextUtils.TruncateAt.END);
            LinearLayout.LayoutParams bLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            bLp.topMargin = dp(1);
            textCol.addView(bodyTv, bLp);

            ImageView chev = new ImageView(this);
            chev.setImageDrawable(UdoIcons.of(this, UdoIcons.Icon.CHEVRON, 12, p.hint));
            LinearLayout.LayoutParams chLp = new LinearLayout.LayoutParams(dp(12), dp(12));
            chLp.leftMargin = dp(6);
            row.addView(chev, chLp);
        }
    }

    private void renderLocalState() {
        String place = Prefs.getLastLocation(this);
        String preview = Prefs.getLastReplyPreview(this);
        long syncMs = Prefs.getLastSyncMs(this);
        if (preview != null && !preview.isEmpty()) {
            replyPreviewView.setText("\"" + preview + "\"");
        } else {
            replyPreviewView.setText("Not set yet");
        }
        String tm = syncMs > 0 ? new SimpleDateFormat("HH:mm", Locale.getDefault()).format(new Date(syncMs)) : "";
        if (place != null && !place.isEmpty() && !"Unknown".equalsIgnoreCase(place)) {
            placeChipView.setText("Place: " + place);
            presenceSourceBadge.setText(tm.isEmpty() ? "SYNCED" : ("LIVE · " + tm));
        } else {
            placeChipView.setText("Not synced yet");
            presenceSourceBadge.setText("READY");
        }
        updateLockChip();
        updateQuickPlaceHighlights();
    }

    private void applyDynamicBranding() {
        String appName = Prefs.getAppName(this);
        String disp = Prefs.getDisplayName(this);
        String uname = Prefs.getUsername(this);
        String who = (disp != null && !disp.isEmpty() && !disp.equalsIgnoreCase(uname))
                ? (disp + " (@" + uname + ")")
                : ("@" + uname);
        if (appTitleView != null) appTitleView.setText(appName);
        if (hubHeroTitleView != null) hubHeroTitleView.setText(appName);
        if (settingsHeroSubView != null) settingsHeroSubView.setText(who + " · Android " + APP_VERSION_LABEL);
        if (settingsAccountMetaView != null) settingsAccountMetaView.setText(appName + " · " + who);
        if (settingsServerMetaView != null) settingsServerMetaView.setText(Prefs.getServerUrl(this));
        setTitle(appName);
        try {
            setTaskDescription(new ActivityManager.TaskDescription(appName));
        } catch (Exception ignored) {}
    }

    private void promptRenameApp() {
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(dp(20), dp(12), dp(20), dp(4));

        TextView hint = new TextView(this);
        hint.setText("Changing your name dynamically renames this app to \"Project <Your Name>\" (e.g. Udo → Project Udo, Daniel → Project Daniel).");
        hint.setTextSize(13);
        box.addView(hint);

        EditText input = new EditText(this);
        input.setHint("e.g. Udo or Daniel");
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_CAP_WORDS);
        input.setText(Prefs.getDisplayName(this));
        input.setSelection(input.getText().length());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(10);
        box.addView(input, lp);

        new AlertDialog.Builder(this)
                .setTitle("Rename App (" + Prefs.getAppName(this) + ")")
                .setView(box)
                .setPositiveButton("Save", (d, w) -> {
                    String newName = input.getText().toString().trim();
                    if (newName.isEmpty()) {
                        Toast.makeText(this, "Enter a name first.", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    saveNewDisplayName(newName, false);
                })
                .setNeutralButton("Save & Pin Home Icon", (d, w) -> {
                    String newName = input.getText().toString().trim();
                    if (newName.isEmpty()) {
                        Toast.makeText(this, "Enter a name first.", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    saveNewDisplayName(newName, true);
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void promptEditServerUrl() {
        EditText input = new EditText(this);
        input.setHint(Prefs.DEFAULT_SERVER_URL);
        input.setSingleLine(true);
        input.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        input.setText(Prefs.getServerUrl(this));
        input.setPadding(dp(18), dp(12), dp(18), dp(12));

        new AlertDialog.Builder(this)
                .setTitle("Server URL")
                .setMessage("Point Project Udo to your Railway backend URL:")
                .setView(input)
                .setPositiveButton("Save", (d, w) -> {
                    String url = input.getText().toString().trim();
                    if (!url.startsWith("https://") && !url.startsWith("http://")) {
                        Toast.makeText(this, "URL must start with https://", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    Prefs.setServerUrl(this, url);
                    applyDynamicBranding();
                    if (dashboardLoaded && webView != null) {
                        webView.loadUrl(Prefs.getServerUrl(this));
                    }
                    fetchMobileOverview();
                    Toast.makeText(this, "Server URL updated!", Toast.LENGTH_SHORT).show();
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    private void saveNewDisplayName(String newName, boolean pinHomeShortcut) {
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.updateProfile(this, newName);
            runOnUiThread(() -> {
                if (res.statusCode == 401) {
                    goToLogin();
                    return;
                }
                if (!res.ok) {
                    Toast.makeText(this, res.error.isEmpty() ? "Could not rename." : res.error, Toast.LENGTH_LONG).show();
                    return;
                }
                JSONObject uObj = res.json.optJSONObject("user");
                String savedName = uObj != null ? uObj.optString("display_name", newName) : newName;
                Prefs.setDisplayName(this, savedName);
                applyDynamicBranding();
                if (dashboardLoaded && webView != null) {
                    webView.reload();
                }
                String newAppName = Prefs.getAppName(this);
                Toast.makeText(this, "Renamed to " + newAppName + "!", Toast.LENGTH_SHORT).show();
                if (pinHomeShortcut) {
                    pinDynamicHomeShortcut(newAppName);
                }
            });
        });
    }

    private void pinDynamicHomeShortcut(String appName) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
            Toast.makeText(this, "Pinned shortcuts require Android 8+.", Toast.LENGTH_SHORT).show();
            return;
        }
        try {
            ShortcutManager sm = getSystemService(ShortcutManager.class);
            if (sm == null || !sm.isRequestPinShortcutSupported()) {
                Toast.makeText(this, "Your launcher does not support pinned shortcuts.", Toast.LENGTH_SHORT).show();
                return;
            }
            Intent launchIntent = new Intent(this, AuthActivity.class);
            launchIntent.setAction(Intent.ACTION_MAIN);
            String slug = appName.toLowerCase(Locale.US).replaceAll("[^a-z0-9]+", "_");
            ShortcutInfo pinInfo = new ShortcutInfo.Builder(this, "dynamic_brand_" + slug + "_" + System.currentTimeMillis())
                    .setShortLabel(appName)
                    .setLongLabel(appName)
                    .setIcon(Icon.createWithResource(this, R.mipmap.ic_launcher))
                    .setIntent(launchIntent)
                    .build();
            sm.requestPinShortcut(pinInfo, null);
        } catch (Exception e) {
            Toast.makeText(this, "Could not pin shortcut: " + e.getMessage(), Toast.LENGTH_SHORT).show();
        }
    }

    private void fetchServerLocation() {
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.getLocation(this);
            if (res.statusCode == 401) {
                runOnUiThread(this::goToLogin);
                return;
            }
            if (res.ok) {
                JSONObject userObj = res.json.optJSONObject("user");
                if (userObj != null) {
                    String serverDisp = userObj.optString("display_name", "").trim();
                    if (!serverDisp.isEmpty() && !serverDisp.equals(Prefs.getDisplayName(this))) {
                        Prefs.setDisplayName(this, serverDisp);
                    }
                }
                String loc = res.json.optString("location", "Unknown");
                String preview = res.json.optString("reply_preview", "im out");
                long updatedSec = res.json.optLong("updated_at", 0L);
                Prefs.saveLocationState(this, loc, preview, updatedSec > 0 ? updatedSec * 1000L : Prefs.getLastSyncMs(this), 0, 0, false);
                JSONArray places = res.json.optJSONArray("places");
                runOnUiThread(() -> {
                    applyDynamicBranding();
                    renderLocalState();
                    renderSavedPlaces(places);
                });
            }
        });
    }

    private void renderSavedPlaces(JSONArray places) {
        lastSavedPlaces = places;
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        savedPlacesContainer.removeAllViews();
        int total = (places == null) ? 0 : places.length();
        if (savedCountBadge != null) {
            savedCountBadge.setText(total + (total == 1 ? " pinned" : " pinned"));
        }
        if (places == null || places.length() == 0) {
            LinearLayout emptyWrap = new LinearLayout(this);
            emptyWrap.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
            emptyWrap.setPadding(dp(12), dp(10), dp(12), dp(10));
            TextView empty = new TextView(this);
            empty.setText("No pinned spots yet. Tap \"Save Lodge\" or \"Pin Spot\" when you're there.");
            empty.setTextColor(p.muted);
            empty.setTextSize(12);
            emptyWrap.addView(empty);
            savedPlacesContainer.addView(emptyWrap);
            return;
        }
        for (int i = 0; i < places.length(); i++) {
            JSONObject item = places.optJSONObject(i);
            if (item == null) continue;
            final int id = item.optInt("id", -1);
            final String name = item.optString("name", "");
            int radiusM = item.optInt("radius_m", 220);

            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
            row.setPadding(dp(10), dp(9), dp(10), dp(9));
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            if (i + 1 < places.length()) rLp.bottomMargin = dp(7);
            savedPlacesContainer.addView(row, rLp);

            FrameLayout pinBox = new FrameLayout(this);
            pinBox.setBackground(ThemePalette.rounded(this, p.greenSoft, p.greenBorder, 9));
            ImageView pinIv = UdoIcons.makeIconView(this, UdoIcons.Icon.PIN, 14, p.greenText);
            pinBox.addView(pinIv, new FrameLayout.LayoutParams(dp(14), dp(14), Gravity.CENTER));
            LinearLayout.LayoutParams pbLp = new LinearLayout.LayoutParams(dp(30), dp(30));
            pbLp.rightMargin = dp(10);
            row.addView(pinBox, pbLp);

            LinearLayout txtCol = new LinearLayout(this);
            txtCol.setOrientation(LinearLayout.VERTICAL);
            TextView nameTv = new TextView(this);
            nameTv.setText(name);
            nameTv.setTextColor(p.text);
            nameTv.setTextSize(13);
            nameTv.setTypeface(Typeface.DEFAULT_BOLD);
            txtCol.addView(nameTv);

            TextView subTv = new TextView(this);
            subTv.setText("Geofence radius · " + radiusM + "m");
            subTv.setTextColor(p.muted);
            subTv.setTextSize(10);
            subTv.setTypeface(Typeface.MONOSPACE);
            txtCol.addView(subTv);
            row.addView(txtCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            FrameLayout delBtn = new FrameLayout(this);
            delBtn.setBackground(ThemePalette.rippleRounded(this, p.redBg, p.redBorder, 10, 0x26B91C1C));
            ImageView trashIv = UdoIcons.makeIconView(this, UdoIcons.Icon.TRASH, 15, p.redText);
            delBtn.addView(trashIv, new FrameLayout.LayoutParams(dp(15), dp(15), Gravity.CENTER));
            delBtn.setOnClickListener(v -> deleteSavedSpot(id));
            row.addView(delBtn, new LinearLayout.LayoutParams(dp(34), dp(34)));
        }
    }

    private void deleteSavedSpot(int id) {
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.deletePinnedPlace(this, id);
            runOnUiThread(() -> {
                if (res.ok) {
                    renderSavedPlaces(res.json.optJSONArray("places"));
                    Toast.makeText(this, "Spot removed", Toast.LENGTH_SHORT).show();
                } else {
                    Toast.makeText(this, res.error, Toast.LENGTH_SHORT).show();
                }
            });
        });
    }

    private void sendManualPlace(String place) {
        showStatusNote("Updating to " + place + "...");
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.postManualLocation(this, place);
            runOnUiThread(() -> {
                if (res.statusCode == 401) { goToLogin(); return; }
                if (!res.ok) {
                    showStatusNote("Error: " + res.error);
                    return;
                }
                String loc = res.json.optString("location", place);
                String prev = res.json.optString("reply_preview", "im in " + loc.toLowerCase(Locale.US));
                Prefs.saveLocationState(this, loc, prev, System.currentTimeMillis(), 0, 0, false);
                renderLocalState();
                showStatusNote("Updated! Udo will reply: \"" + prev + "\"");
                if (Prefs.isTrackingEnabled(this)) {
                    startLocationService(LocationSyncService.ACTION_START);
                }
            });
        });
    }

    private void showPinSpotDialog() {
        if (!hasFineOrCoarseLocation()) {
            requestLocationPermissions();
            return;
        }
        final EditText input = new EditText(this);
        input.setHint("e.g. home, my house, my lodge, school, Hilltop");
        input.setInputType(InputType.TYPE_CLASS_TEXT);
        input.setPadding(dp(16), dp(12), dp(16), dp(12));

        new AlertDialog.Builder(this)
                .setTitle("Pin Current GPS Spot")
                .setMessage("Give this exact location a simple name. Whenever your phone is here, Udo will reply with it automatically:")
                .setView(input)
                .setPositiveButton("Pin Spot", (d, w) -> {
                    String name = input.getText().toString().trim();
                    if (name.isEmpty()) {
                        Toast.makeText(this, "Enter a spot name first", Toast.LENGTH_SHORT).show();
                        return;
                    }
                    triggerInstantGpsAction(false, name);
                })
                .setNegativeButton("Cancel", null)
                .show();
    }

    @SuppressWarnings("MissingPermission")
    private void triggerInstantGpsAction(boolean saveAsLodge, String customPinName) {
        if (!hasFineOrCoarseLocation()) {
            requestLocationPermissions();
            return;
        }
        LocationManager lm = (LocationManager) getSystemService(Context.LOCATION_SERVICE);
        if (lm == null) {
            showStatusNote("Location service unavailable on this device.");
            return;
        }

        showStatusNote("Reading GPS fix...");
        String provider = null;
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && lm.getAllProviders().contains(LocationManager.FUSED_PROVIDER)) {
            provider = LocationManager.FUSED_PROVIDER;
        } else if (lm.isProviderEnabled(LocationManager.GPS_PROVIDER)) {
            provider = LocationManager.GPS_PROVIDER;
        } else if (lm.isProviderEnabled(LocationManager.NETWORK_PROVIDER)) {
            provider = LocationManager.NETWORK_PROVIDER;
        }

        if (provider == null) {
            showStatusNote("Please turn ON Location/GPS in your phone settings.");
            return;
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            lm.getCurrentLocation(provider, null, executor, loc -> {
                Location chosen = loc != null ? loc : fallbackLastKnown(lm);
                pushFixFromUi(chosen, saveAsLodge, customPinName);
            });
        } else {
            Location cached = fallbackLastKnown(lm);
            if (cached != null && (System.currentTimeMillis() - cached.getTime() < 120_000L)) {
                executor.execute(() -> pushFixFromUi(cached, saveAsLodge, customPinName));
            } else {
                try {
                    lm.requestSingleUpdate(provider, new LocationListener() {
                        @Override public void onLocationChanged(Location l) {
                            executor.execute(() -> pushFixFromUi(l, saveAsLodge, customPinName));
                        }
                        @Override public void onStatusChanged(String p, int s, Bundle e) {}
                        @Override public void onProviderEnabled(String p) {}
                        @Override public void onProviderDisabled(String p) {}
                    }, Looper.getMainLooper());
                } catch (Exception e) {
                    executor.execute(() -> pushFixFromUi(cached, saveAsLodge, customPinName));
                }
            }
        }
    }

    @SuppressWarnings("MissingPermission")
    private Location fallbackLastKnown(LocationManager lm) {
        Location best = null;
        for (String p : lm.getProviders(true)) {
            try {
                Location l = lm.getLastKnownLocation(p);
                if (l != null && (best == null || l.getTime() > best.getTime())) best = l;
            } catch (Exception ignored) {}
        }
        return best;
    }

    private void pushFixFromUi(Location loc, boolean saveAsLodge, String customPinName) {
        if (loc == null) {
            runOnUiThread(() -> showStatusNote("Could not get GPS fix yet. Step near a window or turn on High Accuracy GPS."));
            return;
        }
        double lat = loc.getLatitude();
        double lon = loc.getLongitude();
        double accM = loc.hasAccuracy() ? loc.getAccuracy() : -1.0;
        boolean isPinAction = (customPinName != null && !customPinName.isEmpty()) || saveAsLodge;
        ApiClient.ApiResult res;
        if (customPinName != null && !customPinName.isEmpty()) {
            res = ApiClient.savePinnedPlace(this, customPinName, lat, lon);
        } else {
            res = ApiClient.postGpsLocation(this, lat, lon, accM, saveAsLodge);
        }
        runOnUiThread(() -> {
            if (res.statusCode == 401) { goToLogin(); return; }
            if (!res.ok) {
                showStatusNote(res.error.isEmpty() ? "Location sync failed." : res.error);
                return;
            }
            String place = res.json.optString("location", "");
            String prev = res.json.optString("reply_preview", "");
            Prefs.saveLocationState(this, place, prev, System.currentTimeMillis(), lat, lon, true);
            renderLocalState();
            if (res.json.has("places")) {
                renderSavedPlaces(res.json.optJSONArray("places"));
            }
            showStatusNote(res.json.optString("message", "Updated! Replying: \"" + prev + "\""));
            if (Prefs.isTrackingEnabled(this)) {
                startLocationService(isPinAction ? LocationSyncService.ACTION_CHECK_REPLIES : LocationSyncService.ACTION_START);
            }
        });
    }

    private void showStatusNote(String msg) {
        statusNoteView.setText(msg);
        statusNoteView.setVisibility(View.VISIBLE);
    }

    private void onTrackingToggled(boolean enabled) {
        if (!enabled) {
            Prefs.setTrackingEnabled(this, false);
            Intent stop = new Intent(this, LocationSyncService.class);
            stop.setAction(LocationSyncService.ACTION_STOP);
            startService(stop);
            updateLockChip();
            showStatusNote("24/7 lock-screen tracking paused.");
            return;
        }
        if (!hasFineOrCoarseLocation()) {
            pendingStartTrackingAfterPerm = true;
            trackingSwitch.setChecked(false);
            requestLocationPermissions();
            return;
        }
        Prefs.setTrackingEnabled(this, true);
        updateLockChip();
        startLocationService(LocationSyncService.ACTION_SYNC_NOW);
        showStatusNote("24/7 screen-lock location sync is now ON!");
        if (!hasBackgroundLocation()) {
            Toast.makeText(this, "Open Settings → Reliability Checklist to allow Background Location.", Toast.LENGTH_LONG).show();
        }
    }

    private void onReplyAlertsToggled(boolean enabled) {
        if (!enabled) {
            Prefs.setReplyAlertsEnabled(this, false);
            fgHandler.removeCallbacks(fgReplyPollTask);
            showStatusNote("Bot reply popup alerts paused.");
            return;
        }
        if (!hasNotificationsPermission()) {
            replyAlertsSwitch.setChecked(false);
            requestNotificationsPermission();
            Toast.makeText(this, "Allow notifications to receive Quick Reply alerts.", Toast.LENGTH_LONG).show();
            return;
        }
        Prefs.setReplyAlertsEnabled(this, true);
        ReplyNotificationHelper.ensureChannel(this);
        fgHandler.removeCallbacks(fgReplyPollTask);
        fgHandler.post(fgReplyPollTask);
        if (Prefs.isTrackingEnabled(this) && hasFineOrCoarseLocation()) {
            startLocationService(LocationSyncService.ACTION_CHECK_REPLIES);
            showStatusNote("Bot Reply Alerts ON (live even while locked)!");
        } else {
            showStatusNote("Bot Reply Alerts ON while app is open — turn on 24/7 Sync for lock-screen delivery.");
        }
    }

    private void startLocationService(String action) {
        Intent svc = new Intent(this, LocationSyncService.class);
        svc.setAction(action);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(svc);
            } else {
                startService(svc);
            }
        } catch (Exception e) {
            Toast.makeText(this, "Could not start background service: " + e.getMessage(), Toast.LENGTH_SHORT).show();
        }
    }

    private boolean hasFineOrCoarseLocation() {
        return checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED
                || checkSelfPermission(Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private boolean hasBackgroundLocation() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) return true;
        return checkSelfPermission(Manifest.permission.ACCESS_BACKGROUND_LOCATION) == PackageManager.PERMISSION_GRANTED;
    }

    private boolean hasNotificationsPermission() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true;
        return checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED;
    }

    private boolean isBatteryUnrestricted() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        return pm != null && pm.isIgnoringBatteryOptimizations(getPackageName());
    }

    private void requestLocationPermissions() {
        requestPermissions(new String[]{
                Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.ACCESS_COARSE_LOCATION
        }, REQ_LOC);
    }

    private void requestBackgroundLocationPermission() {
        if (!hasFineOrCoarseLocation()) {
            requestLocationPermissions();
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            new AlertDialog.Builder(this)
                    .setTitle("Allow Location All The Time")
                    .setMessage("On the next screen, tap Permissions → Location → select \"Allow all the time\" so Udo still knows when you move while your screen is locked.")
                    .setPositiveButton("Open Settings", (d, w) -> {
                        Intent intent = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS);
                        intent.setData(Uri.fromParts("package", getPackageName(), null));
                        startActivity(intent);
                    })
                    .setNegativeButton("Cancel", null)
                    .show();
        } else if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            requestPermissions(new String[]{Manifest.permission.ACCESS_BACKGROUND_LOCATION}, REQ_BG_LOC);
        }
    }

    private void requestNotificationsPermission() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIF);
        }
    }

    @SuppressLint("BatteryLife")
    private void requestBatteryUnrestricted() {
        try {
            Intent intent = new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS);
            intent.setData(Uri.parse("package:" + getPackageName()));
            startActivity(intent);
        } catch (Exception e) {
            Intent fallback = new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS);
            startActivity(fallback);
        }
    }

    private void refreshPermissionsChecklist() {
        if (permChecklistContainer == null) return;
        permChecklistContainer.removeAllViews();
        boolean p1 = hasFineOrCoarseLocation();
        boolean p2 = hasBackgroundLocation();
        boolean p3 = hasNotificationsPermission();
        boolean p4 = isBatteryUnrestricted();

        addChecklistRow("Location Permission", p1,
                p1 ? "Granted" : "Allow",
                this::requestLocationPermissions);
        addChecklistRow("Background Location (Locked)", p2,
                p2 ? "All the time" : "Enable",
                this::requestBackgroundLocationPermission);
        addChecklistRow("Service Notification", p3,
                p3 ? "Allowed" : "Allow",
                this::requestNotificationsPermission);
        addChecklistRow("Battery Unrestricted", p4,
                p4 ? "Unrestricted" : "Fix",
                this::requestBatteryUnrestricted);

        int missing = (p1 ? 0 : 1) + (p2 ? 0 : 1) + (p3 ? 0 : 1) + (p4 ? 0 : 1);
        if (permBannerView != null && permBannerTextView != null) {
            if (missing > 0) {
                permBannerTextView.setText(missing + " screen-lock permission(s) need attention — Tap to fix →");
                permBannerView.setVisibility(View.VISIBLE);
            } else {
                permBannerView.setVisibility(View.GONE);
            }
        }
    }

    private void addChecklistRow(String title, boolean ok, String badgeText, Runnable onClick) {
        ThemePalette p = ThemePalette.of(isDarkTheme, currentBgPack);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackground(ThemePalette.rippleRounded(
                this,
                ok ? p.greenSoft : p.amberBg,
                ok ? p.greenBorder : p.amberBorder,
                12, p.ripple
        ));
        row.setPadding(dp(10), dp(9), dp(10), dp(9));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(7);
        permChecklistContainer.addView(row, lp);

        FrameLayout icoBox = new FrameLayout(this);
        icoBox.setBackground(ThemePalette.pill(this, p.surface, ok ? p.greenBorder : p.amberBorder));
        ImageView iv = UdoIcons.makeIconView(this, ok ? UdoIcons.Icon.CHECK : UdoIcons.Icon.WARN, 12,
                ok ? p.greenText : p.amberText);
        icoBox.addView(iv, new FrameLayout.LayoutParams(dp(12), dp(12), Gravity.CENTER));
        LinearLayout.LayoutParams ibLp = new LinearLayout.LayoutParams(dp(24), dp(24));
        ibLp.rightMargin = dp(9);
        row.addView(icoBox, ibLp);

        TextView tv = new TextView(this);
        tv.setText(title);
        tv.setTextColor(ok ? p.greenText : p.amberText);
        tv.setTextSize(12);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        row.addView(tv, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        TextView badge = new TextView(this);
        badge.setText(badgeText);
        badge.setTextColor(ok ? p.greenText : p.amberText);
        badge.setTextSize(10);
        badge.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        badge.setPadding(dp(8), dp(3), dp(8), dp(3));
        badge.setBackground(ThemePalette.pill(this, p.surface, ok ? p.greenBorder : p.amberBorder));
        row.addView(badge);

        if (!ok) {
            row.setOnClickListener(v -> onClick.run());
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        refreshPermissionsChecklist();
        if (requestCode == REQ_LOC && hasFineOrCoarseLocation() && pendingStartTrackingAfterPerm) {
            pendingStartTrackingAfterPerm = false;
            trackingSwitch.setChecked(true);
        }
    }

    private void doLogout() {
        Intent stop = new Intent(this, LocationSyncService.class);
        stop.setAction(LocationSyncService.ACTION_STOP);
        try { startService(stop); } catch (Exception ignored) {}
        executor.execute(() -> {
            ApiClient.logout(this);
            runOnUiThread(() -> {
                Prefs.clearAuthSession(this);
                goToLogin();
            });
        });
    }

    private void goToLogin() {
        Intent i = new Intent(this, AuthActivity.class);
        i.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK);
        startActivity(i);
        finish();
    }

    private boolean isPointInsideInteractiveControl(View view, float winX, float winY) {
        if (view == null || view.getVisibility() != View.VISIBLE) return false;
        int[] loc = new int[2];
        view.getLocationInWindow(loc);
        float left = loc[0];
        float top = loc[1];
        float right = left + view.getWidth();
        float bottom = top + view.getHeight();
        if (winX < left || winX > right || winY < top || winY > bottom) {
            return false;
        }
        if (view instanceof EditText || view instanceof Switch) {
            return true;
        }
        if (view instanceof ViewGroup) {
            ViewGroup vg = (ViewGroup) view;
            for (int i = vg.getChildCount() - 1; i >= 0; i--) {
                if (isPointInsideInteractiveControl(vg.getChildAt(i), winX, winY)) {
                    return true;
                }
            }
        }
        return false;
    }

    private void resetTabDrag(View view, boolean spring) {
        if (view == null) return;
        view.animate().cancel();
        if (spring) {
            view.animate()
                    .translationX(0f)
                    .scaleX(1f)
                    .scaleY(1f)
                    .alpha(1f)
                    .setDuration(240)
                    .setInterpolator(new OvershootInterpolator(0.75f))
                    .start();
        } else {
            view.setTranslationX(0f);
            view.setScaleX(1f);
            view.setScaleY(1f);
            view.setAlpha(1f);
        }
        if (spatialBackdrop != null) {
            float activeScroll = (currentTab == TAB_SETTINGS) ? settingsScrollNorm : hubScrollNorm;
            spatialBackdrop.updateMotion(activeScroll, tiltX, tiltY);
        }
    }

    @Override
    public boolean dispatchTouchEvent(MotionEvent ev) {
        if (ev != null && (currentTab == TAB_HUB || currentTab == TAB_SETTINGS)) {
            int action = ev.getActionMasked();
            View activeView = (currentTab == TAB_HUB) ? hubTabView : settingsTabView;
            int width = (rootLayout != null && rootLayout.getWidth() > 0)
                    ? rootLayout.getWidth()
                    : getResources().getDisplayMetrics().widthPixels;
            if (action == MotionEvent.ACTION_DOWN) {
                swipeTracking = false;
                swipeLockedHorizontal = false;
                swipeLastDx = 0f;
                float x = ev.getX();
                float y = ev.getY();
                int edgeMargin = dp(28);
                if (x >= edgeMargin && x <= (width - edgeMargin) && activeView != null) {
                    int[] vLoc = new int[2];
                    activeView.getLocationInWindow(vLoc);
                    boolean insideContent = y >= vLoc[1] && y <= (vLoc[1] + activeView.getHeight());
                    if (insideContent && !isPointInsideInteractiveControl(activeView, x, y)) {
                        swipeStartX = x;
                        swipeStartY = y;
                        swipeStartTime = System.currentTimeMillis();
                        swipeTracking = true;
                    }
                }
            } else if (action == MotionEvent.ACTION_MOVE && swipeTracking && activeView != null) {
                float dx = ev.getX() - swipeStartX;
                float dy = ev.getY() - swipeStartY;
                float absX = Math.abs(dx);
                float absY = Math.abs(dy);
                if (!swipeLockedHorizontal) {
                    if (absY > dp(16) && absY > absX) {
                        swipeTracking = false;
                    } else if (absX >= dp(12) && absX > absY * 1.25f) {
                        swipeLockedHorizontal = true;
                        activeView.animate().cancel();
                    }
                }
                if (swipeLockedHorizontal) {
                    // Only let valid direction drag freely; apply subtle rubberband resistance on outer edge
                    boolean validDir = (currentTab == TAB_HUB && dx < 0) || (currentTab == TAB_SETTINGS && dx > 0);
                    float factor = validDir ? 0.44f : 0.14f;
                    float maxDrag = validDir ? dp(110) : dp(34);
                    float tx = Math.max(-maxDrag, Math.min(maxDrag, dx * factor));
                    float sc = Math.max(0.968f, 1f - (Math.abs(tx) / Math.max(1f, width)) * 0.11f);
                    activeView.setTranslationX(tx);
                    activeView.setScaleX(sc);
                    activeView.setScaleY(sc);
                    activeView.setAlpha(Math.max(0.76f, 1f - (Math.abs(tx) / Math.max(1f, width)) * 0.45f));
                    swipeLastDx = dx;
                    if (spatialBackdrop != null) {
                        float activeScroll = (currentTab == TAB_SETTINGS) ? settingsScrollNorm : hubScrollNorm;
                        float dragTilt = Math.max(-1f, Math.min(1f, tiltX - (tx / Math.max(1f, width)) * 1.4f));
                        spatialBackdrop.updateMotion(activeScroll, dragTilt, tiltY);
                    }
                }
            } else if (action == MotionEvent.ACTION_POINTER_DOWN || action == MotionEvent.ACTION_CANCEL) {
                boolean wasLocked = swipeLockedHorizontal;
                swipeTracking = false;
                swipeLockedHorizontal = false;
                if (wasLocked) {
                    resetTabDrag(activeView, true);
                }
            } else if (action == MotionEvent.ACTION_UP && swipeTracking) {
                boolean wasLocked = swipeLockedHorizontal;
                swipeTracking = false;
                swipeLockedHorizontal = false;
                float dx = ev.getX() - swipeStartX;
                float dy = ev.getY() - swipeStartY;
                long dt = System.currentTimeMillis() - swipeStartTime;
                float absX = Math.abs(dx);
                float absY = Math.abs(dy);
                boolean isCommit = (dt <= 800 && absX >= dp(52) && absX >= absY * 1.35f && absY <= dp(95))
                        || (dt <= 280 && absX >= dp(32) && absX >= absY * 1.5f);
                if (isCommit && currentTab == TAB_HUB && dx < 0) {
                    showTab(TAB_DASHBOARD, true, 1);
                } else if (isCommit && currentTab == TAB_SETTINGS && dx > 0) {
                    showTab(TAB_DASHBOARD, true, -1);
                } else if (wasLocked || Math.abs(swipeLastDx) > dp(6)) {
                    resetTabDrag(activeView, true);
                }
            }
        } else {
            swipeTracking = false;
            swipeLockedHorizontal = false;
        }
        return super.dispatchTouchEvent(ev);
    }

    private void popNativeTabOrExit() {
        while (!nativeTabHistory.isEmpty()) {
            int prevTab = nativeTabHistory.removeLast();
            if (prevTab != currentTab) {
                showTab(prevTab, false, -1);
                if (prevTab == TAB_HUB) {
                    fetchMobileOverview();
                }
                return;
            }
        }
        if (currentTab != TAB_HUB) {
            showTab(TAB_HUB, false, -1);
            fetchMobileOverview();
            return;
        }
        finish();
    }

    private void handleBackOneStep() {
        if (currentTab == TAB_DASHBOARD && webView != null && dashboardLoaded) {
            webView.evaluateJavascript(
                    "(function(){ try { return (typeof window.udoGoBackOneStep === 'function') ? window.udoGoBackOneStep() : 'missing'; } catch(e) { return 'missing'; } })()",
                    value -> {
                        if ("\"handled\"".equals(value)) {
                            return;
                        }
                        if ("\"missing\"".equals(value) && webView != null && webView.canGoBack()) {
                            webView.goBack();
                            return;
                        }
                        popNativeTabOrExit();
                    }
            );
            return;
        }
        popNativeTabOrExit();
    }

    @Override
    @SuppressWarnings("deprecation")
    public void onBackPressed() {
        handleBackOneStep();
    }

    private static final class BackCompatHelper {
        @android.annotation.TargetApi(Build.VERSION_CODES.TIRAMISU)
        static Object register(Activity activity, Runnable onBack) {
            OnBackInvokedCallback cb = onBack::run;
            activity.getOnBackInvokedDispatcher().registerOnBackInvokedCallback(
                    OnBackInvokedDispatcher.PRIORITY_DEFAULT, cb
            );
            return cb;
        }

        @android.annotation.TargetApi(Build.VERSION_CODES.TIRAMISU)
        static void unregister(Activity activity, Object cbObj) {
            if (cbObj instanceof OnBackInvokedCallback) {
                try {
                    activity.getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(
                            (OnBackInvokedCallback) cbObj
                    );
                } catch (Exception ignored) {}
            }
        }
    }
}
