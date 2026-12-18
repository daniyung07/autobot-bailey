package com.daniyung.projectbailey;

import android.Manifest;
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
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.text.InputType;
import android.text.TextUtils;
import android.view.Gravity;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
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
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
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
    private static final String APP_VERSION_LABEL = "v1.3.2";

    private static final int REQ_LOC = 1001;
    private static final int REQ_BG_LOC = 1002;
    private static final int REQ_NOTIF = 1003;

    private static final int TAB_HUB = 0;
    private static final int TAB_DASHBOARD = 1;
    private static final int TAB_SETTINGS = 2;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private final ArrayDeque<Integer> nativeTabHistory = new ArrayDeque<>();
    private Object backInvokedCallback = null;
    private float swipeStartX = 0f;
    private float swipeStartY = 0f;
    private long swipeStartTime = 0L;
    private boolean swipeTracking = false;
    private boolean pendingStartTrackingAfterPerm = false;
    private boolean receiverRegistered = false;
    private boolean dashboardLoaded = false;
    private String pendingDashboardTab = "";
    private int currentTab = TAB_HUB;
    private boolean isDarkTheme = true;

    private SensorManager sensorManager;
    private Sensor tiltSensor;
    private float tiltX = 0f;
    private float tiltY = 0f;
    private float hubScrollNorm = 0f;
    private float settingsScrollNorm = 0f;

    // Theme-managed layout references
    private LinearLayout rootLayout;
    private LinearLayout topBar;
    private View topBarDivider;
    private View brandDotView;
    private TextView appTitleView;
    private TextView topStatusBadgeView;
    private Button reloadWebBtn;
    private Button topThemeBtn;

    private View bottomNavDivider;
    private LinearLayout bottomNavBar;
    private Button navHubBtn;
    private Button navDashBtn;
    private Button navSettingsBtn;

    private ScrollView hubTabView;
    private FrameLayout dashboardTabView;
    private ScrollView settingsTabView;
    private WebView webView;

    // Parallax hero stages
    private ParallaxHeroView hubHeroView;
    private TextView hubKickerView;
    private TextView hubHeroTitleView;
    private TextView hubStatsSummaryView;

    private ParallaxHeroView settingsHeroView;
    private TextView settingsKickerView;
    private TextView settingsHeroTitleView;
    private TextView settingsHeroSubView;

    // Hub & Location views
    private LinearLayout permBannerView;
    private TextView permBannerTextView;
    private TextView replyPreviewView;
    private TextView placeMetaView;
    private LinearLayout switchRowView;
    private Switch trackingSwitch;
    private EditText manualPlaceInput;
    private TextView statusNoteView;
    private LinearLayout savedPlacesContainer;

    // Settings views
    private Button themeLightSegBtn;
    private Button themeDarkSegBtn;
    private LinearLayout themeSegWrap;
    private TextView settingsAccountMetaView;
    private TextView settingsServerMetaView;
    private Button settingsSignOutBtn;
    private LinearLayout permChecklistContainer;

    // Reusable themed lists
    private final List<LinearLayout> cardViews = new ArrayList<>();
    private final List<TextView> primaryTextViews = new ArrayList<>();
    private final List<TextView> mutedTextViews = new ArrayList<>();
    private final List<Button> secondaryButtons = new ArrayList<>();
    private final List<Button> glassButtons = new ArrayList<>();
    private final List<Button> primaryGreenButtons = new ArrayList<>();
    private final List<Button> primaryBlueButtons = new ArrayList<>();

    // Cached server state for live re-theming
    private JSONArray lastSavedPlaces = null;
    private int lastStatusMode = 0; // 0=checking/connecting, 1=online, 2=paused, 3=offline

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
        refreshPermissionsChecklist();
        fetchServerLocation();
        fetchMobileOverview();

        if (Prefs.isTrackingEnabled(this) && hasFineOrCoarseLocation()) {
            startLocationService(LocationSyncService.ACTION_START);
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
        boolean prefDark = Prefs.isDarkTheme(this);
        if (prefDark != isDarkTheme) {
            applyTheme(prefDark, false, true);
        }
        applyDynamicBranding();
        renderLocalState();
        refreshPermissionsChecklist();
        fetchServerLocation();
        fetchMobileOverview();
    }

    @Override
    protected void onPause() {
        super.onPause();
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
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU && backInvokedCallback != null) {
            BackCompatHelper.unregister(this, backInvokedCallback);
            backInvokedCallback = null;
        }
        super.onDestroy();
        executor.shutdownNow();
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        if (event == null || event.values == null || event.values.length < 2) return;
        float gx = Math.max(-1f, Math.min(1f, -event.values[0] / 6.0f));
        float gy = Math.max(-1f, Math.min(1f, (event.values[1] - 5.2f) / 6.0f));
        tiltX = tiltX * 0.85f + gx * 0.15f;
        tiltY = tiltY * 0.85f + gy * 0.15f;
        if (currentTab == TAB_HUB && hubHeroView != null) {
            hubHeroView.updateMotion(hubScrollNorm, tiltX, tiltY);
        } else if (currentTab == TAB_SETTINGS && settingsHeroView != null) {
            settingsHeroView.updateMotion(settingsScrollNorm, tiltX, tiltY);
        }
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {}

    private int dp(int v) {
        return ThemePalette.dp(this, v);
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildUi() {
        rootLayout = new LinearLayout(this);
        rootLayout.setOrientation(LinearLayout.VERTICAL);
        rootLayout.setFitsSystemWindows(true);

        // --- MINIMAL 1-ROW TOP HEADER ---
        topBar = new LinearLayout(this);
        topBar.setOrientation(LinearLayout.HORIZONTAL);
        topBar.setGravity(Gravity.CENTER_VERTICAL);
        topBar.setPadding(dp(14), dp(10), dp(14), dp(10));
        rootLayout.addView(topBar, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        brandDotView = new View(this);
        LinearLayout.LayoutParams dotLp = new LinearLayout.LayoutParams(dp(9), dp(9));
        dotLp.rightMargin = dp(8);
        topBar.addView(brandDotView, dotLp);

        appTitleView = new TextView(this);
        appTitleView.setText(Prefs.getAppName(this));
        appTitleView.setTextSize(16);
        appTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        appTitleView.setSingleLine(true);
        appTitleView.setEllipsize(TextUtils.TruncateAt.END);
        LinearLayout.LayoutParams titleLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        titleLp.rightMargin = dp(8);
        topBar.addView(appTitleView, titleLp);

        topStatusBadgeView = new TextView(this);
        topStatusBadgeView.setText("CHECKING");
        topStatusBadgeView.setTextSize(10);
        topStatusBadgeView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        topStatusBadgeView.setPadding(dp(8), dp(3), dp(8), dp(3));
        topBar.addView(topStatusBadgeView);

        View topSpacer = new View(this);
        topBar.addView(topSpacer, new LinearLayout.LayoutParams(0, 1, 1f));

        reloadWebBtn = makeSecondaryButton("↻");
        reloadWebBtn.setVisibility(View.GONE);
        reloadWebBtn.setOnClickListener(v -> {
            if (webView != null) {
                webView.reload();
                Toast.makeText(this, "Refreshing dashboard...", Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams relLp = new LinearLayout.LayoutParams(dp(36), dp(34));
        relLp.rightMargin = dp(6);
        topBar.addView(reloadWebBtn, relLp);

        topThemeBtn = makeSecondaryButton("☀ Light");
        topThemeBtn.setOnClickListener(v -> applyTheme(!isDarkTheme, true, true));
        topBar.addView(topThemeBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(34)));

        topBarDivider = new View(this);
        rootLayout.addView(topBarDivider, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(1)));

        // --- MAIN CONTENT STACK ---
        FrameLayout content = new FrameLayout(this);
        rootLayout.addView(content, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        buildHubTab(content);
        buildDashboardTab(content);
        buildSettingsTab(content);

        // --- SLEEK 3-TAB BOTTOM NAVIGATION BAR ---
        bottomNavDivider = new View(this);
        rootLayout.addView(bottomNavDivider, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(1)));

        bottomNavBar = new LinearLayout(this);
        bottomNavBar.setOrientation(LinearLayout.HORIZONTAL);
        bottomNavBar.setGravity(Gravity.CENTER_VERTICAL);
        bottomNavBar.setPadding(dp(10), dp(8), dp(10), dp(10));
        rootLayout.addView(bottomNavBar, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        navHubBtn = makeNavButton("Hub & GPS");
        navDashBtn = makeNavButton("Dashboard");
        navSettingsBtn = makeNavButton("Settings");

        LinearLayout.LayoutParams bn1 = new LinearLayout.LayoutParams(0, dp(40), 1f);
        bn1.rightMargin = dp(6);
        LinearLayout.LayoutParams bn2 = new LinearLayout.LayoutParams(0, dp(40), 1f);
        bn2.rightMargin = dp(6);
        LinearLayout.LayoutParams bn3 = new LinearLayout.LayoutParams(0, dp(40), 1f);

        bottomNavBar.addView(navHubBtn, bn1);
        bottomNavBar.addView(navDashBtn, bn2);
        bottomNavBar.addView(navSettingsBtn, bn3);

        navHubBtn.setOnClickListener(v -> showTab(TAB_HUB));
        navDashBtn.setOnClickListener(v -> showTab(TAB_DASHBOARD));
        navSettingsBtn.setOnClickListener(v -> showTab(TAB_SETTINGS));

        setContentView(rootLayout);
        showTab(TAB_HUB, false, 0);
    }

    private void buildHubTab(FrameLayout content) {
        hubTabView = new ScrollView(this);
        hubTabView.setFillViewport(true);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(14), dp(14), dp(14), dp(24));
        hubTabView.addView(col);
        content.addView(hubTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // 1. NANO BANANA 2.5D PARALLAX COMMAND HUB HERO
        hubHeroView = new ParallaxHeroView(this, 16, 18);
        LinearLayout.LayoutParams heroLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        heroLp.bottomMargin = dp(12);
        col.addView(hubHeroView, heroLp);

        LinearLayout heroBody = hubHeroView.getContentContainer();

        hubKickerView = new TextView(this);
        hubKickerView.setText("NANO BANANA STUDIO · 2.5D PARALLAX");
        hubKickerView.setTextSize(10);
        hubKickerView.setTypeface(Typeface.DEFAULT_BOLD);
        hubKickerView.setLetterSpacing(0.08f);
        heroBody.addView(hubKickerView);

        hubHeroTitleView = new TextView(this);
        hubHeroTitleView.setText("Project Udo Command Hub");
        hubHeroTitleView.setTextSize(20);
        hubHeroTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams htLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        htLp.topMargin = dp(4);
        heroBody.addView(hubHeroTitleView, htLp);

        hubStatsSummaryView = new TextView(this);
        hubStatsSummaryView.setText("Tap any section below to open it live.");
        hubStatsSummaryView.setTextSize(12);
        LinearLayout.LayoutParams hsLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        hsLp.topMargin = dp(4);
        heroBody.addView(hubStatsSummaryView, hsLp);

        String[][] hubShortcutRows = {
                {"Monitor", "monitor", "Inbox", "inbox", "Statuses", "statuses"},
                {"Alerts", "alerts", "Contacts", "contacts", "Settings", "settings"}
        };
        for (String[] rowDef : hubShortcutRows) {
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = dp(8);
            heroBody.addView(r, rLp);
            for (int i = 0; i < rowDef.length; i += 2) {
                final String lbl = rowDef[i];
                final String targetTab = rowDef[i + 1];
                Button hb = makeGlassButton(lbl);
                LinearLayout.LayoutParams hLp = new LinearLayout.LayoutParams(0, dp(36), 1f);
                if (i + 2 < rowDef.length) hLp.rightMargin = dp(6);
                hb.setOnClickListener(v -> {
                    if ("settings".equals(targetTab)) {
                        showTab(TAB_SETTINGS);
                    } else {
                        openDashboardSection(targetTab);
                    }
                });
                r.addView(hb, hLp);
            }
        }

        // Conditional Lock-Screen Permissions Reminder Banner (only visible if incomplete)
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

        permBannerTextView = new TextView(this);
        permBannerTextView.setTextSize(12);
        permBannerTextView.setTypeface(Typeface.DEFAULT_BOLD);
        permBannerView.addView(permBannerTextView, new LinearLayout.LayoutParams(
                0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        // 2. CURRENT LOCATION + 24/7 LOCK-SCREEN SWITCH CARD
        LinearLayout statusCard = makeCard();
        col.addView(statusCard);

        TextView kpiLbl = makeMutedText("UDO WILL REPLY", 11, true);
        statusCard.addView(kpiLbl);

        replyPreviewView = new TextView(this);
        replyPreviewView.setText("\"im out\"");
        replyPreviewView.setTextSize(22);
        replyPreviewView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams rpLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rpLp.topMargin = dp(4);
        statusCard.addView(replyPreviewView, rpLp);

        placeMetaView = makeMutedText("Not synced yet", 12, false);
        LinearLayout.LayoutParams pmLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pmLp.topMargin = dp(4);
        statusCard.addView(placeMetaView, pmLp);

        switchRowView = new LinearLayout(this);
        switchRowView.setOrientation(LinearLayout.HORIZONTAL);
        switchRowView.setGravity(Gravity.CENTER_VERTICAL);
        switchRowView.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams srLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        srLp.topMargin = dp(14);
        statusCard.addView(switchRowView, srLp);

        LinearLayout swTextCol = new LinearLayout(this);
        swTextCol.setOrientation(LinearLayout.VERTICAL);
        swTextCol.addView(makePrimaryText("24/7 Screen-Lock Location", 14, true));
        swTextCol.addView(makeMutedText("Updates your simple place name even while locked.", 12, false));
        switchRowView.addView(swTextCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        trackingSwitch = new Switch(this);
        trackingSwitch.setChecked(Prefs.isTrackingEnabled(this));
        trackingSwitch.setOnCheckedChangeListener((btn, checked) -> onTrackingToggled(checked));
        switchRowView.addView(trackingSwitch);

        LinearLayout gpsActions = new LinearLayout(this);
        gpsActions.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams gaLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        gaLp.topMargin = dp(12);
        statusCard.addView(gpsActions, gaLp);

        Button syncNowBtn = makePrimaryGreenButton("Sync GPS");
        Button saveLodgeBtn = makePrimaryBlueButton("Save Lodge");
        Button pinSpotBtn = makeSecondaryButton("Pin Spot");
        LinearLayout.LayoutParams aLp1 = new LinearLayout.LayoutParams(0, dp(40), 1f);
        aLp1.rightMargin = dp(6);
        LinearLayout.LayoutParams aLp2 = new LinearLayout.LayoutParams(0, dp(40), 1f);
        aLp2.rightMargin = dp(6);
        LinearLayout.LayoutParams aLp3 = new LinearLayout.LayoutParams(0, dp(40), 0.9f);
        gpsActions.addView(syncNowBtn, aLp1);
        gpsActions.addView(saveLodgeBtn, aLp2);
        gpsActions.addView(pinSpotBtn, aLp3);

        syncNowBtn.setOnClickListener(v -> triggerInstantGpsAction(false, null));
        saveLodgeBtn.setOnClickListener(v -> triggerInstantGpsAction(true, null));
        pinSpotBtn.setOnClickListener(v -> showPinSpotDialog());

        statusNoteView = new TextView(this);
        statusNoteView.setTextSize(12);
        statusNoteView.setVisibility(View.GONE);
        LinearLayout.LayoutParams snLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        snLp.topMargin = dp(10);
        statusCard.addView(statusNoteView, snLp);

        // 3. QUICK PLACES (1-TAP)
        LinearLayout quickCard = makeCard();
        col.addView(quickCard);
        quickCard.addView(makePrimaryText("Quick Places (1-Tap)", 15, true));

        String[][] quickRows = {
                {"Home", "home", "My Lodge", "my lodge", "School", "school"},
                {"Hilltop", "Hilltop", "Nsukka Mkt", "Nsukka market", "Orba", "Orba"}
        };
        for (String[] rowDef : quickRows) {
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = dp(8);
            quickCard.addView(r, rLp);
            for (int i = 0; i < rowDef.length; i += 2) {
                final String label = rowDef[i];
                final String val = rowDef[i + 1];
                Button qb = makeSecondaryButton(label);
                LinearLayout.LayoutParams qLp = new LinearLayout.LayoutParams(0, dp(38), 1f);
                if (i + 2 < rowDef.length) qLp.rightMargin = dp(6);
                qb.setOnClickListener(v -> sendManualPlace(val));
                r.addView(qb, qLp);
            }
        }

        LinearLayout manualRow = new LinearLayout(this);
        manualRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams mLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        mLp.topMargin = dp(12);
        quickCard.addView(manualRow, mLp);

        manualPlaceInput = new EditText(this);
        manualPlaceInput.setHint("Type any place (e.g. home, my lodge, hilltop)");
        manualPlaceInput.setTextSize(13);
        manualPlaceInput.setSingleLine(true);
        manualPlaceInput.setPadding(dp(11), dp(10), dp(11), dp(10));
        LinearLayout.LayoutParams miLp = new LinearLayout.LayoutParams(0, dp(42), 1f);
        miLp.rightMargin = dp(8);
        manualRow.addView(manualPlaceInput, miLp);

        Button setPlaceBtn = makePrimaryBlueButton("Set");
        setPlaceBtn.setOnClickListener(v -> {
            String txt = manualPlaceInput.getText().toString().trim();
            if (txt.isEmpty()) {
                Toast.makeText(this, "Type a place first", Toast.LENGTH_SHORT).show();
                return;
            }
            manualPlaceInput.setText("");
            sendManualPlace(txt);
        });
        manualRow.addView(setPlaceBtn, new LinearLayout.LayoutParams(dp(74), dp(42)));

        // 4. SAVED GPS SPOTS
        LinearLayout placesCard = makeCard();
        col.addView(placesCard);
        placesCard.addView(makePrimaryText("Your Saved GPS Spots", 15, true));
        placesCard.addView(makeMutedText("Pin spots like My Lodge, School, Hilltop, or Orba so GPS matches your exact wording.", 12, false));

        savedPlacesContainer = new LinearLayout(this);
        savedPlacesContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams spcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        spcLp.topMargin = dp(10);
        placesCard.addView(savedPlacesContainer, spcLp);

        hubTabView.setOnScrollChangeListener((v, scrollX, scrollY, oldScrollX, oldScrollY) -> {
            hubScrollNorm = Math.max(-1f, Math.min(1f, scrollY / (float) dp(240)));
            hubHeroView.updateMotion(hubScrollNorm, tiltX, tiltY);
        });
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildDashboardTab(FrameLayout content) {
        dashboardTabView = new FrameLayout(this);
        dashboardTabView.setVisibility(View.GONE);
        content.addView(dashboardTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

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
                String serverUrl = Prefs.getServerUrl(MainActivity.this);
                boolean allowed = origin != null && serverUrl.startsWith(origin);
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
                                + "if (typeof window.setThemeFromNative === 'function') { window.setThemeFromNative('" + mode + "'); }",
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
        settingsTabView.setVisibility(View.GONE);
        LinearLayout col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(14), dp(14), dp(14), dp(28));
        settingsTabView.addView(col);
        content.addView(settingsTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // 1. COMPACT NANO BANANA 2.5D PARALLAX SETTINGS HEADER
        settingsHeroView = new ParallaxHeroView(this, 16, 18);
        LinearLayout.LayoutParams shLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        shLp.bottomMargin = dp(12);
        col.addView(settingsHeroView, shLp);

        LinearLayout sHeroBody = settingsHeroView.getContentContainer();

        settingsKickerView = new TextView(this);
        settingsKickerView.setText("PROJECT UDO CONFIGURATION");
        settingsKickerView.setTextSize(10);
        settingsKickerView.setTypeface(Typeface.DEFAULT_BOLD);
        settingsKickerView.setLetterSpacing(0.08f);
        sHeroBody.addView(settingsKickerView);

        settingsHeroTitleView = new TextView(this);
        settingsHeroTitleView.setText("Settings & Setup");
        settingsHeroTitleView.setTextSize(19);
        settingsHeroTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams stLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        stLp.topMargin = dp(3);
        sHeroBody.addView(settingsHeroTitleView, stLp);

        settingsHeroSubView = new TextView(this);
        settingsHeroSubView.setText("@" + Prefs.getUsername(this) + " · Android " + APP_VERSION_LABEL);
        settingsHeroSubView.setTextSize(12);
        LinearLayout.LayoutParams ssLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ssLp.topMargin = dp(3);
        sHeroBody.addView(settingsHeroSubView, ssLp);

        // 2. THEME FLOW CARD (LIGHT vs DARK NANO BANANA PARALLAX)
        LinearLayout themeCard = makeCard();
        col.addView(themeCard);
        themeCard.addView(makePrimaryText("Appearance & Nano Banana Flow", 15, true));
        themeCard.addView(makeMutedText("Syncs Light Daylight & Dark Nocturne themes seamlessly across both the Android app and Bot Dashboard.", 12, false));

        themeSegWrap = new LinearLayout(this);
        themeSegWrap.setOrientation(LinearLayout.HORIZONTAL);
        themeSegWrap.setPadding(dp(4), dp(4), dp(4), dp(4));
        LinearLayout.LayoutParams tsLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        tsLp.topMargin = dp(10);
        themeCard.addView(themeSegWrap, tsLp);

        themeLightSegBtn = makeNavButton("☀ Light Daylight");
        themeDarkSegBtn = makeNavButton("☾ Dark Nocturne");
        themeLightSegBtn.setOnClickListener(v -> applyTheme(false, true, true));
        themeDarkSegBtn.setOnClickListener(v -> applyTheme(true, true, true));
        themeSegWrap.addView(themeLightSegBtn, new LinearLayout.LayoutParams(0, dp(38), 1f));
        themeSegWrap.addView(themeDarkSegBtn, new LinearLayout.LayoutParams(0, dp(38), 1f));

        // 3. BOT DASHBOARD SETTINGS DEEP-LINKS
        LinearLayout botSetCard = makeCard();
        col.addView(botSetCard);
        botSetCard.addView(makePrimaryText("Bot & Dashboard Settings", 15, true));
        botSetCard.addView(makeMutedText("Jump straight into any configuration section inside Project Udo.", 12, false));

        String[][] botLinks = {
                {"App & Device (QR / Pairing)", "settings:device", "Bot & Prompt (Vibe / Groups)", "settings:bot"},
                {"API Keys (Gemini Pool)", "settings:keys", "Automations (AI News / Digest)", "settings:automations"}
        };
        for (String[] rowDef : botLinks) {
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = dp(8);
            botSetCard.addView(r, rLp);
            for (int i = 0; i < rowDef.length; i += 2) {
                final String lbl = rowDef[i];
                final String target = rowDef[i + 1];
                Button b = makeSecondaryButton(lbl);
                LinearLayout.LayoutParams bLp = new LinearLayout.LayoutParams(0, dp(42), 1f);
                if (i + 2 < rowDef.length) bLp.rightMargin = dp(8);
                b.setOnClickListener(v -> openDashboardSection(target));
                r.addView(b, bLp);
            }
        }

        // 4. APP & ACCOUNT CARD
        LinearLayout acctCard = makeCard();
        col.addView(acctCard);
        acctCard.addView(makePrimaryText("App & Account", 15, true));
        settingsAccountMetaView = makeMutedText("Signed in as @" + Prefs.getUsername(this), 12, false);
        LinearLayout.LayoutParams amLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        amLp.topMargin = dp(4);
        acctCard.addView(settingsAccountMetaView, amLp);

        settingsServerMetaView = makeMutedText("Server: " + Prefs.getServerUrl(this), 11, false);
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

        Button renameBtn = makeSecondaryButton("Rename App");
        renameBtn.setOnClickListener(v -> promptRenameApp());
        Button pinIconBtn = makeSecondaryButton("Pin Home Icon");
        pinIconBtn.setOnClickListener(v -> pinDynamicHomeShortcut(Prefs.getAppName(this)));
        LinearLayout.LayoutParams ab1 = new LinearLayout.LayoutParams(0, dp(38), 1f);
        ab1.rightMargin = dp(8);
        acctRow1.addView(renameBtn, ab1);
        acctRow1.addView(pinIconBtn, new LinearLayout.LayoutParams(0, dp(38), 1f));

        LinearLayout acctRow2 = new LinearLayout(this);
        acctRow2.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams ar2Lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        ar2Lp.topMargin = dp(8);
        acctCard.addView(acctRow2, ar2Lp);

        Button serverBtn = makeSecondaryButton("Server URL");
        serverBtn.setOnClickListener(v -> promptEditServerUrl());
        Button apkBtn = makePrimaryBlueButton("Update APK");
        apkBtn.setOnClickListener(v -> {
            try {
                startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(APK_DOWNLOAD_URL + "?t=" + System.currentTimeMillis())));
            } catch (Exception e) {
                Toast.makeText(this, "Could not open download link.", Toast.LENGTH_SHORT).show();
            }
        });
        LinearLayout.LayoutParams ab2 = new LinearLayout.LayoutParams(0, dp(38), 1f);
        ab2.rightMargin = dp(8);
        acctRow2.addView(serverBtn, ab2);
        acctRow2.addView(apkBtn, new LinearLayout.LayoutParams(0, dp(38), 1f));

        settingsSignOutBtn = new Button(this);
        settingsSignOutBtn.setText("Sign Out");
        settingsSignOutBtn.setAllCaps(false);
        settingsSignOutBtn.setTextSize(13);
        settingsSignOutBtn.setTypeface(Typeface.DEFAULT_BOLD);
        settingsSignOutBtn.setOnClickListener(v -> doLogout());
        LinearLayout.LayoutParams soLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(40));
        soLp.topMargin = dp(10);
        acctCard.addView(settingsSignOutBtn, soLp);

        // 5. SCREEN-LOCK RELIABILITY CHECKLIST CARD
        LinearLayout permCard = makeCard();
        col.addView(permCard);
        permCard.addView(makePrimaryText("Screen-Lock Reliability Checklist", 15, true));
        permCard.addView(makeMutedText("Keep all 4 items green so Android never pauses GPS sync while locked.", 12, false));

        permChecklistContainer = new LinearLayout(this);
        permChecklistContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams pcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pcLp.topMargin = dp(10);
        permCard.addView(permChecklistContainer, pcLp);

        settingsTabView.setOnScrollChangeListener((v, scrollX, scrollY, oldScrollX, oldScrollY) -> {
            settingsScrollNorm = Math.max(-1f, Math.min(1f, scrollY / (float) dp(240)));
            settingsHeroView.updateMotion(settingsScrollNorm, tiltX, tiltY);
        });
    }

    private LinearLayout makeCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(16), dp(16), dp(16), dp(16));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(12);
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

    private Button makeSecondaryButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(12);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setPadding(dp(10), dp(4), dp(10), dp(4));
        secondaryButtons.add(b);
        return b;
    }

    private Button makeGlassButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(12);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setPadding(dp(8), dp(4), dp(8), dp(4));
        glassButtons.add(b);
        return b;
    }

    private Button makePrimaryGreenButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(12);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setPadding(dp(10), dp(4), dp(10), dp(4));
        primaryGreenButtons.add(b);
        return b;
    }

    private Button makePrimaryBlueButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(Color.WHITE);
        b.setTextSize(12);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setPadding(dp(10), dp(4), dp(10), dp(4));
        primaryBlueButtons.add(b);
        return b;
    }

    private Button makeNavButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(12);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setPadding(dp(6), dp(4), dp(6), dp(4));
        return b;
    }

    private void applyTheme(boolean dark, boolean animate, boolean syncWebView) {
        isDarkTheme = dark;
        Prefs.setTheme(this, dark ? "dark" : "light");
        ThemePalette p = ThemePalette.of(dark);
        ThemePalette.applySystemBars(this, dark);

        rootLayout.setBackgroundColor(p.bg);
        topBar.setBackgroundColor(p.headerBg);
        topBarDivider.setBackgroundColor(p.border);
        brandDotView.setBackground(ThemePalette.rounded(this, p.greenText, 0, 10));
        appTitleView.setTextColor(p.text);
        topThemeBtn.setText(dark ? "☀ Light" : "☾ Dark");

        bottomNavDivider.setBackgroundColor(p.border);
        bottomNavBar.setBackgroundColor(p.headerBg);

        hubHeroView.setDarkTheme(dark, animate);
        hubKickerView.setTextColor(p.kicker);
        hubHeroTitleView.setTextColor(p.heroTitle);
        hubStatsSummaryView.setTextColor(p.heroSub);

        settingsHeroView.setDarkTheme(dark, animate);
        settingsKickerView.setTextColor(p.kicker);
        settingsHeroTitleView.setTextColor(p.heroTitle);
        settingsHeroSubView.setTextColor(p.heroSub);

        for (LinearLayout card : cardViews) {
            card.setBackground(ThemePalette.rounded(this, p.surface, p.border, 16));
        }
        for (TextView tv : primaryTextViews) {
            tv.setTextColor(p.text);
        }
        for (TextView tv : mutedTextViews) {
            tv.setTextColor(p.muted);
        }
        for (Button b : secondaryButtons) {
            b.setTextColor(p.text);
            b.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 10));
        }
        for (Button b : glassButtons) {
            b.setTextColor(p.glassText);
            b.setBackground(ThemePalette.rounded(this, p.glassBg, p.glassBorder, 10));
        }
        for (Button b : primaryGreenButtons) {
            b.setTextColor(Color.WHITE);
            b.setBackground(ThemePalette.rounded(this, p.green, 0, 10));
        }
        for (Button b : primaryBlueButtons) {
            b.setTextColor(Color.WHITE);
            b.setBackground(ThemePalette.rounded(this, p.blue, 0, 10));
        }

        replyPreviewView.setTextColor(p.greenText);
        statusNoteView.setTextColor(p.greenText);
        switchRowView.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
        manualPlaceInput.setTextColor(p.text);
        manualPlaceInput.setHintTextColor(p.hint);
        manualPlaceInput.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 10));

        permBannerView.setBackground(ThemePalette.rounded(this, p.amberBg, p.amberBorder, 12));
        permBannerTextView.setTextColor(p.amberText);

        themeSegWrap.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
        themeLightSegBtn.setBackground(ThemePalette.rounded(this, dark ? Color.TRANSPARENT : p.green, 0, 9));
        themeLightSegBtn.setTextColor(dark ? p.muted : Color.WHITE);
        themeDarkSegBtn.setBackground(ThemePalette.rounded(this, dark ? p.green : Color.TRANSPARENT, 0, 9));
        themeDarkSegBtn.setTextColor(dark ? Color.WHITE : p.muted);

        settingsSignOutBtn.setTextColor(p.redText);
        settingsSignOutBtn.setBackground(ThemePalette.rounded(this, p.redBg, p.redBorder, 10));

        if (webView != null) {
            webView.setBackgroundColor(p.bg);
            if (syncWebView && dashboardLoaded) {
                String mode = dark ? "dark" : "light";
                webView.evaluateJavascript(
                        "if (typeof window.setThemeFromNative === 'function') { window.setThemeFromNative('" + mode + "'); }",
                        null
                );
            }
        }

        applyStatusBadgeColors();
        updateBottomNavStyles();
        refreshPermissionsChecklist();
        if (lastSavedPlaces != null) {
            renderSavedPlaces(lastSavedPlaces);
        }
    }

    private void applyStatusBadgeColors() {
        ThemePalette p = ThemePalette.of(isDarkTheme);
        if (lastStatusMode == 1) {
            topStatusBadgeView.setText("ONLINE");
            topStatusBadgeView.setTextColor(p.greenText);
            topStatusBadgeView.setBackground(ThemePalette.rounded(this, p.greenSoft, p.greenBorder, 12));
        } else if (lastStatusMode == 2) {
            topStatusBadgeView.setText("PAUSED");
            topStatusBadgeView.setTextColor(p.amberText);
            topStatusBadgeView.setBackground(ThemePalette.rounded(this, p.amberBg, p.amberBorder, 12));
        } else if (lastStatusMode == 3) {
            topStatusBadgeView.setText("OFFLINE");
            topStatusBadgeView.setTextColor(p.redText);
            topStatusBadgeView.setBackground(ThemePalette.rounded(this, p.redBg, p.redBorder, 12));
        } else {
            topStatusBadgeView.setText("SYNCING");
            topStatusBadgeView.setTextColor(p.muted);
            topStatusBadgeView.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
        }
    }

    private void updateBottomNavStyles() {
        ThemePalette p = ThemePalette.of(isDarkTheme);
        styleNavBtn(navHubBtn, currentTab == TAB_HUB, p);
        styleNavBtn(navDashBtn, currentTab == TAB_DASHBOARD, p);
        styleNavBtn(navSettingsBtn, currentTab == TAB_SETTINGS, p);
    }

    private void styleNavBtn(Button btn, boolean active, ThemePalette p) {
        if (active) {
            btn.setBackground(ThemePalette.rounded(this, p.greenSoft, p.greenBorder, 10));
            btn.setTextColor(p.greenText);
        } else {
            btn.setBackground(ThemePalette.rounded(this, Color.TRANSPARENT, 0, 10));
            btn.setTextColor(p.muted);
        }
    }

    private void showTab(int index) {
        showTab(index, true, 0);
    }

    private void showTab(int index, boolean recordHistory, int slideDir) {
        if (recordHistory && index != currentTab) {
            Integer top = nativeTabHistory.peekLast();
            if (top == null || top != currentTab) {
                nativeTabHistory.addLast(currentTab);
                while (nativeTabHistory.size() > 30) {
                    nativeTabHistory.removeFirst();
                }
            }
        }
        currentTab = index;
        hubTabView.setVisibility(index == TAB_HUB ? View.VISIBLE : View.GONE);
        dashboardTabView.setVisibility(index == TAB_DASHBOARD ? View.VISIBLE : View.GONE);
        settingsTabView.setVisibility(index == TAB_SETTINGS ? View.VISIBLE : View.GONE);
        reloadWebBtn.setVisibility(index == TAB_DASHBOARD ? View.VISIBLE : View.GONE);
        updateBottomNavStyles();

        View activeTabView = index == TAB_HUB ? hubTabView
                : (index == TAB_DASHBOARD ? dashboardTabView : settingsTabView);
        if (activeTabView != null) {
            activeTabView.animate().cancel();
            if (slideDir != 0) {
                activeTabView.setTranslationX(slideDir > 0 ? dp(24) : -dp(24));
                activeTabView.setAlpha(0.65f);
                activeTabView.animate()
                        .translationX(0f)
                        .alpha(1f)
                        .setDuration(180)
                        .start();
            } else {
                activeTabView.setTranslationX(0f);
                activeTabView.setAlpha(1f);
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

                if (!connected) {
                    lastStatusMode = 0;
                } else if (paused) {
                    lastStatusMode = 2;
                } else {
                    lastStatusMode = 1;
                }
                applyStatusBadgeColors();
                hubStatsSummaryView.setText(
                        repliesToday + " replies today · " + statuses + " statuses · " + promises + " promises · " + alerts + " alerts"
                );
            });
        });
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
        if (place != null && !place.isEmpty() && !"Unknown".equalsIgnoreCase(place)) {
            String tm = syncMs > 0 ? new SimpleDateFormat("HH:mm", Locale.getDefault()).format(new Date(syncMs)) : "recently";
            placeMetaView.setText("Place: " + place + " · Last updated " + tm);
        } else {
            placeMetaView.setText("Tap Sync GPS or choose a quick place below.");
        }
    }

    private void applyDynamicBranding() {
        String appName = Prefs.getAppName(this);
        String disp = Prefs.getDisplayName(this);
        String uname = Prefs.getUsername(this);
        String who = (disp != null && !disp.isEmpty() && !disp.equalsIgnoreCase(uname))
                ? (disp + " (@" + uname + ")")
                : ("@" + uname);
        if (appTitleView != null) appTitleView.setText(appName);
        if (hubHeroTitleView != null) hubHeroTitleView.setText(appName + " Hub");
        if (settingsHeroSubView != null) settingsHeroSubView.setText(who + " · Android " + APP_VERSION_LABEL);
        if (settingsAccountMetaView != null) settingsAccountMetaView.setText(appName + " · " + who);
        if (settingsServerMetaView != null) settingsServerMetaView.setText("Server: " + Prefs.getServerUrl(this));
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
        ThemePalette p = ThemePalette.of(isDarkTheme);
        savedPlacesContainer.removeAllViews();
        if (places == null || places.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("No pinned spots yet. Tap \"Save Lodge\" or \"Pin Spot\" when you're there.");
            empty.setTextColor(p.muted);
            empty.setTextSize(12);
            savedPlacesContainer.addView(empty);
            return;
        }
        for (int i = 0; i < places.length(); i++) {
            JSONObject item = places.optJSONObject(i);
            if (item == null) continue;
            final int id = item.optInt("id", -1);
            final String name = item.optString("name", "");
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 10));
            row.setPadding(dp(12), dp(8), dp(8), dp(8));
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.bottomMargin = dp(6);
            savedPlacesContainer.addView(row, rLp);

            TextView nameTv = new TextView(this);
            nameTv.setText(name);
            nameTv.setTextColor(p.text);
            nameTv.setTextSize(13);
            nameTv.setTypeface(Typeface.DEFAULT_BOLD);
            row.addView(nameTv, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            Button del = new Button(this);
            del.setText("Remove");
            del.setAllCaps(false);
            del.setTextSize(11);
            del.setTypeface(Typeface.DEFAULT_BOLD);
            del.setTextColor(p.redText);
            del.setBackground(ThemePalette.rounded(this, p.redBg, p.redBorder, 8));
            del.setPadding(dp(10), dp(2), dp(10), dp(2));
            del.setOnClickListener(v -> deleteSavedSpot(id));
            row.addView(del, new LinearLayout.LayoutParams(LinearLayout.LayoutParams.WRAP_CONTENT, dp(32)));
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
        ApiClient.ApiResult res;
        if (customPinName != null && !customPinName.isEmpty()) {
            res = ApiClient.savePinnedPlace(this, customPinName, lat, lon);
        } else {
            res = ApiClient.postGpsLocation(this, lat, lon, saveAsLodge);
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
                startLocationService(LocationSyncService.ACTION_START);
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
        startLocationService(LocationSyncService.ACTION_SYNC_NOW);
        showStatusNote("24/7 screen-lock location sync is now ON!");
        if (!hasBackgroundLocation()) {
            Toast.makeText(this, "Open Settings → Checklist to allow Background Location all the time.", Toast.LENGTH_LONG).show();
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

        addChecklistRow("1. Location Permission", p1,
                p1 ? "Granted" : "Tap to allow",
                this::requestLocationPermissions);
        addChecklistRow("2. Background Location (Locked Screen)", p2,
                p2 ? "Allow all the time" : "Tap to enable",
                this::requestBackgroundLocationPermission);
        addChecklistRow("3. Service Notification", p3,
                p3 ? "Allowed" : "Tap to allow",
                this::requestNotificationsPermission);
        addChecklistRow("4. Battery Unrestricted", p4,
                p4 ? "Unrestricted" : "Tap to allow",
                this::requestBatteryUnrestricted);

        int missing = (p1 ? 0 : 1) + (p2 ? 0 : 1) + (p3 ? 0 : 1) + (p4 ? 0 : 1);
        if (permBannerView != null && permBannerTextView != null) {
            if (missing > 0) {
                permBannerTextView.setText("! " + missing + " screen-lock permission(s) need attention — Tap to fix in Settings →");
                permBannerView.setVisibility(View.VISIBLE);
            } else {
                permBannerView.setVisibility(View.GONE);
            }
        }
    }

    private void addChecklistRow(String title, boolean ok, String badgeText, Runnable onClick) {
        ThemePalette p = ThemePalette.of(isDarkTheme);
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackground(ThemePalette.rounded(
                this,
                ok ? p.greenSoft : p.amberBg,
                ok ? p.greenBorder : p.amberBorder,
                10
        ));
        row.setPadding(dp(12), dp(10), dp(12), dp(10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(6);
        permChecklistContainer.addView(row, lp);

        TextView tv = new TextView(this);
        tv.setText((ok ? "✓ " : "! ") + title);
        tv.setTextColor(ok ? p.greenText : p.amberText);
        tv.setTextSize(13);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        row.addView(tv, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        TextView badge = new TextView(this);
        badge.setText(badgeText);
        badge.setTextColor(ok ? p.greenText : p.amberText);
        badge.setTextSize(11);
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

    @Override
    public boolean dispatchTouchEvent(MotionEvent ev) {
        if (ev != null && (currentTab == TAB_HUB || currentTab == TAB_SETTINGS)) {
            int action = ev.getActionMasked();
            if (action == MotionEvent.ACTION_DOWN) {
                swipeTracking = false;
                float x = ev.getX();
                float y = ev.getY();
                int width = (rootLayout != null && rootLayout.getWidth() > 0)
                        ? rootLayout.getWidth()
                        : getResources().getDisplayMetrics().widthPixels;
                int edgeMargin = dp(28);
                View activeView = (currentTab == TAB_HUB) ? hubTabView : settingsTabView;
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
            } else if (action == MotionEvent.ACTION_POINTER_DOWN || action == MotionEvent.ACTION_CANCEL) {
                swipeTracking = false;
            } else if (action == MotionEvent.ACTION_UP && swipeTracking) {
                swipeTracking = false;
                float dx = ev.getX() - swipeStartX;
                float dy = ev.getY() - swipeStartY;
                long dt = System.currentTimeMillis() - swipeStartTime;
                float absX = Math.abs(dx);
                float absY = Math.abs(dy);
                if (dt <= 750 && absX >= dp(56) && absX >= absY * 1.45f && absY <= dp(80)) {
                    if (currentTab == TAB_HUB && dx < 0) {
                        showTab(TAB_DASHBOARD, true, 1);
                    } else if (currentTab == TAB_SETTINGS && dx > 0) {
                        showTab(TAB_DASHBOARD, true, -1);
                    }
                }
            }
        } else {
            swipeTracking = false;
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
