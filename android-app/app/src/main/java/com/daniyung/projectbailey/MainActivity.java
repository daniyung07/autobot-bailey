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
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.Icon;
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
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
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
import android.widget.HorizontalScrollView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Switch;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;

import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class MainActivity extends Activity {

    private static final int BG = Color.parseColor("#0B1117");
    private static final int SURFACE = Color.parseColor("#161B22");
    private static final int SURFACE_ALT = Color.parseColor("#0F172A");
    private static final int BORDER = Color.parseColor("#30363D");
    private static final int TEXT = Color.parseColor("#F8FAFC");
    private static final int MUTED = Color.parseColor("#94A3B8");
    private static final int GREEN = Color.parseColor("#047857");
    private static final int GREEN_TEXT = Color.parseColor("#10B981");
    private static final int GREEN_SOFT = Color.parseColor("#0F2E24");
    private static final int BLUE = Color.parseColor("#1D4ED8");
    private static final int AMBER_BG = Color.parseColor("#3B2A0A");
    private static final int AMBER_TEXT = Color.parseColor("#FCD34D");

    private static final int REQ_LOC = 1001;
    private static final int REQ_BG_LOC = 1002;
    private static final int REQ_NOTIF = 1003;

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private boolean pendingStartTrackingAfterPerm = false;
    private boolean receiverRegistered = false;
    private boolean dashboardLoaded = false;
    private String pendingDashboardTab = "";

    private Button navLocationBtn;
    private Button navDashboardBtn;
    private ScrollView locationTabView;
    private LinearLayout dashboardTabView;
    private WebView webView;

    private TextView appTitleView;
    private TextView userLabelView;
    private TextView hubStatusBadgeView;
    private TextView hubStatsSummaryView;
    private TextView replyPreviewView;
    private TextView placeMetaView;
    private TextView statusNoteView;
    private Switch trackingSwitch;
    private EditText manualPlaceInput;
    private LinearLayout savedPlacesContainer;
    private LinearLayout permChecklistContainer;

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
        public void onProfileUpdated(String displayName) {
            if (displayName == null || displayName.trim().isEmpty()) return;
            Prefs.setDisplayName(MainActivity.this, displayName.trim());
            runOnUiThread(() -> applyDynamicBranding());
        }
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (!Prefs.isLoggedIn(this)) {
            goToLogin();
            return;
        }
        buildUi();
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
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        executor.shutdownNow();
    }

    private int dp(int v) {
        return Math.round(TypedValue.applyDimension(TypedValue.COMPLEX_UNIT_DIP, v, getResources().getDisplayMetrics()));
    }

    private GradientDrawable rounded(int fill, int stroke, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(fill);
        gd.setCornerRadius(dp(radiusDp));
        if (stroke != 0) gd.setStroke(dp(1), stroke);
        return gd;
    }

    @SuppressLint("SetJavaScriptEnabled")
    private void buildUi() {
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG);
        root.setFitsSystemWindows(true);

        // --- TOP HEADER ---
        LinearLayout header = new LinearLayout(this);
        header.setOrientation(LinearLayout.HORIZONTAL);
        header.setGravity(Gravity.CENTER_VERTICAL);
        header.setBackgroundColor(SURFACE);
        header.setPadding(dp(16), dp(12), dp(16), dp(12));
        root.addView(header, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        LinearLayout titleCol = new LinearLayout(this);
        titleCol.setOrientation(LinearLayout.VERTICAL);
        titleCol.setOnClickListener(v -> promptRenameApp());
        appTitleView = new TextView(this);
        appTitleView.setText(Prefs.getAppName(this));
        appTitleView.setTextColor(TEXT);
        appTitleView.setTextSize(17);
        appTitleView.setTypeface(Typeface.DEFAULT_BOLD);
        titleCol.addView(appTitleView);

        userLabelView = new TextView(this);
        userLabelView.setText("@" + Prefs.getUsername(this) + " · Tap to rename");
        userLabelView.setTextColor(GREEN_TEXT);
        userLabelView.setTextSize(11);
        userLabelView.setTypeface(Typeface.DEFAULT_BOLD);
        titleCol.addView(userLabelView);
        header.addView(titleCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        Button renameBtn = makeSmallButton("Rename", SURFACE_ALT, GREEN_TEXT);
        renameBtn.setOnClickListener(v -> promptRenameApp());
        LinearLayout.LayoutParams renLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        renLp.rightMargin = dp(6);
        header.addView(renameBtn, renLp);

        Button logoutBtn = makeSmallButton("Sign Out", SURFACE_ALT, TEXT);
        logoutBtn.setOnClickListener(v -> doLogout());
        header.addView(logoutBtn);

        // --- TAB BAR ---
        LinearLayout tabBar = new LinearLayout(this);
        tabBar.setOrientation(LinearLayout.HORIZONTAL);
        tabBar.setBackgroundColor(SURFACE);
        tabBar.setPadding(dp(12), dp(0), dp(12), dp(10));
        root.addView(tabBar, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        navLocationBtn = makeSmallButton("Location (24/7)", GREEN, Color.WHITE);
        navDashboardBtn = makeSmallButton("Bot Dashboard", SURFACE_ALT, MUTED);
        LinearLayout.LayoutParams t1 = new LinearLayout.LayoutParams(0, dp(38), 1f);
        t1.rightMargin = dp(6);
        LinearLayout.LayoutParams t2 = new LinearLayout.LayoutParams(0, dp(38), 1f);
        t2.leftMargin = dp(6);
        tabBar.addView(navLocationBtn, t1);
        tabBar.addView(navDashboardBtn, t2);
        navLocationBtn.setOnClickListener(v -> showTab(0));
        navDashboardBtn.setOnClickListener(v -> showTab(1));

        // --- CONTENT STACK ---
        FrameLayout content = new FrameLayout(this);
        root.addView(content, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        // TAB 1: LOCATION
        locationTabView = new ScrollView(this);
        locationTabView.setFillViewport(true);
        LinearLayout locCol = new LinearLayout(this);
        locCol.setOrientation(LinearLayout.VERTICAL);
        locCol.setPadding(dp(14), dp(14), dp(14), dp(28));
        locationTabView.addView(locCol);
        content.addView(locationTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        // Card 0: Live Udo Command Hub (Bot Health + Counts + 1-Tap Dashboard Shortcuts)
        LinearLayout hubCard = makeCard();
        locCol.addView(hubCard);

        LinearLayout hubTop = new LinearLayout(this);
        hubTop.setOrientation(LinearLayout.HORIZONTAL);
        hubTop.setGravity(Gravity.CENTER_VERTICAL);
        hubCard.addView(hubTop);

        TextView hubTitle = new TextView(this);
        hubTitle.setText("Udo Command Hub");
        hubTitle.setTextColor(TEXT);
        hubTitle.setTextSize(15);
        hubTitle.setTypeface(Typeface.DEFAULT_BOLD);
        hubTop.addView(hubTitle, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        hubStatusBadgeView = new TextView(this);
        hubStatusBadgeView.setText("CHECKING...");
        hubStatusBadgeView.setTextColor(MUTED);
        hubStatusBadgeView.setTextSize(11);
        hubStatusBadgeView.setTypeface(Typeface.DEFAULT_BOLD);
        hubStatusBadgeView.setBackground(rounded(SURFACE_ALT, BORDER, 12));
        hubStatusBadgeView.setPadding(dp(10), dp(4), dp(10), dp(4));
        hubTop.addView(hubStatusBadgeView);

        hubStatsSummaryView = new TextView(this);
        hubStatsSummaryView.setText("Tap any section below to jump straight in.");
        hubStatsSummaryView.setTextColor(MUTED);
        hubStatsSummaryView.setTextSize(12);
        LinearLayout.LayoutParams hsLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        hsLp.topMargin = dp(6);
        hubCard.addView(hubStatsSummaryView, hsLp);

        String[][] hubShortcutRows = {
                {"Monitor", "monitor", "Statuses", "statuses", "Inbox", "inbox"},
                {"Alerts", "alerts", "Contacts", "contacts", "Settings", "settings"}
        };
        for (String[] rowDef : hubShortcutRows) {
            LinearLayout r = new LinearLayout(this);
            r.setOrientation(LinearLayout.HORIZONTAL);
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.topMargin = dp(8);
            hubCard.addView(r, rLp);
            for (int i = 0; i < rowDef.length; i += 2) {
                final String lbl = rowDef[i];
                final String targetTab = rowDef[i + 1];
                Button hb = makeSmallButton(lbl, SURFACE_ALT, TEXT);
                LinearLayout.LayoutParams hLp = new LinearLayout.LayoutParams(0, dp(36), 1f);
                if (i + 2 < rowDef.length) hLp.rightMargin = dp(6);
                hb.setOnClickListener(v -> openDashboardSection(targetTab));
                r.addView(hb, hLp);
            }
        }

        // Card 1: Current Reply + 24/7 Lock-Screen Switch
        LinearLayout statusCard = makeCard();
        locCol.addView(statusCard);

        TextView kpiLbl = new TextView(this);
        kpiLbl.setText("UDO WILL REPLY");
        kpiLbl.setTextColor(MUTED);
        kpiLbl.setTextSize(11);
        kpiLbl.setTypeface(Typeface.DEFAULT_BOLD);
        statusCard.addView(kpiLbl);

        replyPreviewView = new TextView(this);
        replyPreviewView.setText("\"im out\"");
        replyPreviewView.setTextColor(GREEN_TEXT);
        replyPreviewView.setTextSize(22);
        replyPreviewView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams rpLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        rpLp.topMargin = dp(4);
        statusCard.addView(replyPreviewView, rpLp);

        placeMetaView = new TextView(this);
        placeMetaView.setText("Not synced yet");
        placeMetaView.setTextColor(MUTED);
        placeMetaView.setTextSize(12);
        LinearLayout.LayoutParams pmLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pmLp.topMargin = dp(4);
        statusCard.addView(placeMetaView, pmLp);

        // Lock-screen tracking toggle row
        LinearLayout switchRow = new LinearLayout(this);
        switchRow.setOrientation(LinearLayout.HORIZONTAL);
        switchRow.setGravity(Gravity.CENTER_VERTICAL);
        switchRow.setBackground(rounded(SURFACE_ALT, BORDER, 10));
        switchRow.setPadding(dp(12), dp(12), dp(12), dp(12));
        LinearLayout.LayoutParams srLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        srLp.topMargin = dp(14);
        statusCard.addView(switchRow, srLp);

        LinearLayout swTextCol = new LinearLayout(this);
        swTextCol.setOrientation(LinearLayout.VERTICAL);
        TextView swTitle = new TextView(this);
        swTitle.setText("24/7 Screen-Lock Location");
        swTitle.setTextColor(TEXT);
        swTitle.setTextSize(14);
        swTitle.setTypeface(Typeface.DEFAULT_BOLD);
        swTextCol.addView(swTitle);
        TextView swSub = new TextView(this);
        swSub.setText("Updates your simple place name even when phone is locked.");
        swSub.setTextColor(MUTED);
        swSub.setTextSize(12);
        swTextCol.addView(swSub);
        switchRow.addView(swTextCol, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        trackingSwitch = new Switch(this);
        trackingSwitch.setChecked(Prefs.isTrackingEnabled(this));
        trackingSwitch.setOnCheckedChangeListener((btn, checked) -> onTrackingToggled(checked));
        switchRow.addView(trackingSwitch);

        // GPS Action Buttons Row
        LinearLayout gpsActions = new LinearLayout(this);
        gpsActions.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams gaLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        gaLp.topMargin = dp(12);
        statusCard.addView(gpsActions, gaLp);

        Button syncNowBtn = makeSmallButton("Sync GPS Now", GREEN, Color.WHITE);
        Button saveLodgeBtn = makeSmallButton("Save My Lodge", BLUE, Color.WHITE);
        Button pinSpotBtn = makeSmallButton("Pin Spot...", SURFACE_ALT, TEXT);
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
        statusNoteView.setTextColor(GREEN_TEXT);
        statusNoteView.setTextSize(12);
        statusNoteView.setVisibility(View.GONE);
        LinearLayout.LayoutParams snLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        snLp.topMargin = dp(10);
        statusCard.addView(statusNoteView, snLp);

        // Card 2: Quick Places + Manual Input
        LinearLayout quickCard = makeCard();
        locCol.addView(quickCard);

        TextView qTitle = new TextView(this);
        qTitle.setText("Quick Places (1-Tap)");
        qTitle.setTextColor(TEXT);
        qTitle.setTextSize(15);
        qTitle.setTypeface(Typeface.DEFAULT_BOLD);
        quickCard.addView(qTitle);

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
                Button qb = makeSmallButton(label, SURFACE_ALT, TEXT);
                LinearLayout.LayoutParams qLp = new LinearLayout.LayoutParams(0, dp(38), 1f);
                if (i + 2 < rowDef.length) qLp.rightMargin = dp(6);
                qb.setOnClickListener(v -> sendManualPlace(val));
                r.addView(qb, qLp);
            }
        }

        // Manual input row
        LinearLayout manualRow = new LinearLayout(this);
        manualRow.setOrientation(LinearLayout.HORIZONTAL);
        LinearLayout.LayoutParams mLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        mLp.topMargin = dp(12);
        quickCard.addView(manualRow, mLp);

        manualPlaceInput = new EditText(this);
        manualPlaceInput.setHint("Type any place (e.g. home, my lodge, hilltop)");
        manualPlaceInput.setHintTextColor(Color.parseColor("#64748B"));
        manualPlaceInput.setTextColor(TEXT);
        manualPlaceInput.setTextSize(13);
        manualPlaceInput.setSingleLine(true);
        manualPlaceInput.setBackground(rounded(SURFACE_ALT, BORDER, 8));
        manualPlaceInput.setPadding(dp(10), dp(10), dp(10), dp(10));
        LinearLayout.LayoutParams miLp = new LinearLayout.LayoutParams(0, dp(42), 1f);
        miLp.rightMargin = dp(8);
        manualRow.addView(manualPlaceInput, miLp);

        Button setPlaceBtn = makeSmallButton("Set", BLUE, Color.WHITE);
        setPlaceBtn.setOnClickListener(v -> {
            String txt = manualPlaceInput.getText().toString().trim();
            if (txt.isEmpty()) {
                Toast.makeText(this, "Type a place first", Toast.LENGTH_SHORT).show();
                return;
            }
            manualPlaceInput.setText("");
            sendManualPlace(txt);
        });
        manualRow.addView(setPlaceBtn, new LinearLayout.LayoutParams(dp(76), dp(42)));

        // Card 3: Your Saved GPS Spots
        LinearLayout placesCard = makeCard();
        locCol.addView(placesCard);

        TextView spTitle = new TextView(this);
        spTitle.setText("Your Saved GPS Spots");
        spTitle.setTextColor(TEXT);
        spTitle.setTextSize(15);
        spTitle.setTypeface(Typeface.DEFAULT_BOLD);
        placesCard.addView(spTitle);

        TextView spSub = new TextView(this);
        spSub.setText("Pin places like My Lodge, School, Hilltop, or Orba so GPS matches your exact wording automatically.");
        spSub.setTextColor(MUTED);
        spSub.setTextSize(12);
        placesCard.addView(spSub);

        savedPlacesContainer = new LinearLayout(this);
        savedPlacesContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams spcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        spcLp.topMargin = dp(10);
        placesCard.addView(savedPlacesContainer, spcLp);

        // Card 4: Lock-Screen Permissions & Battery Checklist
        LinearLayout permCard = makeCard();
        locCol.addView(permCard);

        TextView pTitle = new TextView(this);
        pTitle.setText("Screen-Lock Reliability Checklist");
        pTitle.setTextColor(TEXT);
        pTitle.setTextSize(15);
        pTitle.setTypeface(Typeface.DEFAULT_BOLD);
        permCard.addView(pTitle);

        TextView pSub = new TextView(this);
        pSub.setText("Make sure all items below are green so Android never stops syncing while locked.");
        pSub.setTextColor(MUTED);
        pSub.setTextSize(12);
        permCard.addView(pSub);

        permChecklistContainer = new LinearLayout(this);
        permChecklistContainer.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams pcLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        pcLp.topMargin = dp(10);
        permCard.addView(permChecklistContainer, pcLp);

        // TAB 2: LIVE BOT DASHBOARD WEBVIEW
        dashboardTabView = new LinearLayout(this);
        dashboardTabView.setOrientation(LinearLayout.VERTICAL);
        dashboardTabView.setVisibility(View.GONE);
        content.addView(dashboardTabView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        HorizontalScrollView quickTabsScroll = new HorizontalScrollView(this);
        quickTabsScroll.setHorizontalScrollBarEnabled(false);
        quickTabsScroll.setBackgroundColor(SURFACE_ALT);
        LinearLayout quickTabsRow = new LinearLayout(this);
        quickTabsRow.setOrientation(LinearLayout.HORIZONTAL);
        quickTabsRow.setGravity(Gravity.CENTER_VERTICAL);
        quickTabsRow.setPadding(dp(10), dp(6), dp(10), dp(6));
        String[][] dashTabs = {
                {"Monitor", "monitor"},
                {"Statuses", "statuses"},
                {"Inbox", "inbox"},
                {"Alerts", "alerts"},
                {"Contacts", "contacts"},
                {"Settings", "settings"},
                {"Keys", "keys"}
        };
        for (String[] dt : dashTabs) {
            final String tKey = dt[1];
            Button tb = makeSmallButton(dt[0], SURFACE, TEXT);
            LinearLayout.LayoutParams tbLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, dp(32));
            tbLp.rightMargin = dp(6);
            tb.setOnClickListener(v -> openDashboardSection(tKey));
            quickTabsRow.addView(tb, tbLp);
        }
        Button reloadBtn = makeSmallButton("Reload", BLUE, Color.WHITE);
        reloadBtn.setOnClickListener(v -> { if (webView != null) webView.reload(); });
        quickTabsRow.addView(reloadBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(32)));
        quickTabsScroll.addView(quickTabsRow);
        dashboardTabView.addView(quickTabsScroll, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        webView = new WebView(this);
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setGeolocationEnabled(true);
        ws.setAllowFileAccess(true);
        ws.setMediaPlaybackRequiresUserGesture(false);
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
        dashboardTabView.addView(webView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f));

        setContentView(root);
    }

    private LinearLayout makeCard() {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(SURFACE, BORDER, 12));
        card.setPadding(dp(16), dp(16), dp(16), dp(16));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(12);
        card.setLayoutParams(lp);
        return card;
    }

    private Button makeSmallButton(String text, int bg, int fg) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextColor(fg);
        b.setTextSize(12);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setBackground(rounded(bg, BORDER, 8));
        b.setPadding(dp(10), dp(4), dp(10), dp(4));
        return b;
    }

    private void showTab(int index) {
        boolean isLoc = (index == 0);
        locationTabView.setVisibility(isLoc ? View.VISIBLE : View.GONE);
        dashboardTabView.setVisibility(isLoc ? View.GONE : View.VISIBLE);
        navLocationBtn.setBackground(rounded(isLoc ? GREEN : SURFACE_ALT, BORDER, 8));
        navLocationBtn.setTextColor(isLoc ? Color.WHITE : MUTED);
        navDashboardBtn.setBackground(rounded(isLoc ? SURFACE_ALT : GREEN, BORDER, 8));
        navDashboardBtn.setTextColor(isLoc ? MUTED : Color.WHITE);
        if (!isLoc && !dashboardLoaded) {
            dashboardLoaded = true;
            String base = Prefs.getServerUrl(this);
            String target = (pendingDashboardTab != null && !pendingDashboardTab.isEmpty())
                    ? (base + "/#" + pendingDashboardTab)
                    : base;
            webView.loadUrl(target);
        }
    }

    private void openDashboardSection(String tabName) {
        String cleanTab = (tabName == null || tabName.trim().isEmpty()) ? "monitor" : tabName.trim();
        if (!dashboardLoaded) {
            pendingDashboardTab = cleanTab;
            showTab(1);
            return;
        }
        showTab(1);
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
                if (hubStatusBadgeView == null || hubStatsSummaryView == null) return;
                if (res.statusCode == 401) {
                    goToLogin();
                    return;
                }
                if (!res.ok) {
                    hubStatusBadgeView.setText("OFFLINE");
                    hubStatusBadgeView.setTextColor(AMBER_TEXT);
                    hubStatusBadgeView.setBackground(rounded(AMBER_BG, BORDER, 12));
                    return;
                }
                boolean connected = res.json.optBoolean("connected", false);
                boolean paused = res.json.optBoolean("paused", false);
                int statuses = res.json.optInt("saved_statuses", 0);
                int promises = res.json.optInt("open_commitments", 0);
                int repliesToday = res.json.optInt("bot_replies_today", 0);
                int alerts = res.json.optInt("alerts_total", 0);

                if (!connected) {
                    hubStatusBadgeView.setText("CONNECTING");
                    hubStatusBadgeView.setTextColor(AMBER_TEXT);
                    hubStatusBadgeView.setBackground(rounded(AMBER_BG, BORDER, 12));
                } else if (paused) {
                    hubStatusBadgeView.setText("PAUSED");
                    hubStatusBadgeView.setTextColor(AMBER_TEXT);
                    hubStatusBadgeView.setBackground(rounded(AMBER_BG, BORDER, 12));
                } else {
                    hubStatusBadgeView.setText("ONLINE");
                    hubStatusBadgeView.setTextColor(GREEN_TEXT);
                    hubStatusBadgeView.setBackground(rounded(GREEN_SOFT, BORDER, 12));
                }
                hubStatsSummaryView.setText(
                        statuses + " statuses · " + promises + " promises · " + repliesToday + " replies today · " + alerts + " alerts"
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
            placeMetaView.setText("Tap Sync GPS Now or choose a quick place below.");
        }
    }

    private void applyDynamicBranding() {
        String appName = Prefs.getAppName(this);
        String disp = Prefs.getDisplayName(this);
        String uname = Prefs.getUsername(this);
        if (appTitleView != null) {
            appTitleView.setText(appName);
        }
        if (userLabelView != null) {
            String who = (disp != null && !disp.isEmpty() && !disp.equalsIgnoreCase(uname))
                    ? (disp + " (@" + uname + ")")
                    : ("@" + uname);
            userLabelView.setText(who + " · Tap to rename");
        }
        setTitle(appName);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                setTaskDescription(new ActivityManager.TaskDescription(appName));
            } else {
                setTaskDescription(new ActivityManager.TaskDescription(appName));
            }
        } catch (Exception ignored) {
        }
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
        savedPlacesContainer.removeAllViews();
        if (places == null || places.length() == 0) {
            TextView empty = new TextView(this);
            empty.setText("No pinned spots yet. Tap \"Save My Lodge\" or \"Pin Spot...\" when you're there.");
            empty.setTextColor(MUTED);
            empty.setTextSize(12);
            savedPlacesContainer.addView(empty);
            return;
        }
        for (int i = 0; i < places.length(); i++) {
            JSONObject p = places.optJSONObject(i);
            if (p == null) continue;
            final int id = p.optInt("id", -1);
            final String name = p.optString("name", "");
            LinearLayout row = new LinearLayout(this);
            row.setOrientation(LinearLayout.HORIZONTAL);
            row.setGravity(Gravity.CENTER_VERTICAL);
            row.setBackground(rounded(SURFACE_ALT, BORDER, 8));
            row.setPadding(dp(12), dp(8), dp(8), dp(8));
            LinearLayout.LayoutParams rLp = new LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
            rLp.bottomMargin = dp(6);
            savedPlacesContainer.addView(row, rLp);

            TextView nameTv = new TextView(this);
            nameTv.setText(name);
            nameTv.setTextColor(TEXT);
            nameTv.setTextSize(13);
            nameTv.setTypeface(Typeface.DEFAULT_BOLD);
            row.addView(nameTv, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

            Button del = makeSmallButton("Remove", Color.parseColor("#3F1D1D"), Color.parseColor("#FCA5A5"));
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
            Toast.makeText(this, "Tap Background Location below and choose 'Allow all the time' for locked-screen tracking.", Toast.LENGTH_LONG).show();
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
        permChecklistContainer.removeAllViews();
        addChecklistRow("1. Location Permission", hasFineOrCoarseLocation(),
                hasFineOrCoarseLocation() ? "Granted" : "Tap to allow",
                this::requestLocationPermissions);
        addChecklistRow("2. Background Location (Locked Screen)", hasBackgroundLocation(),
                hasBackgroundLocation() ? "Allow all the time" : "Tap to enable",
                this::requestBackgroundLocationPermission);
        addChecklistRow("3. Service Notification", hasNotificationsPermission(),
                hasNotificationsPermission() ? "Allowed" : "Tap to allow",
                this::requestNotificationsPermission);
        addChecklistRow("4. Battery Unrestricted", isBatteryUnrestricted(),
                isBatteryUnrestricted() ? "Unrestricted" : "Tap to allow",
                this::requestBatteryUnrestricted);
    }

    private void addChecklistRow(String title, boolean ok, String badgeText, Runnable onClick) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        row.setBackground(rounded(ok ? GREEN_SOFT : AMBER_BG, ok ? GREEN : Color.parseColor("#92400E"), 8));
        row.setPadding(dp(12), dp(10), dp(12), dp(10));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.bottomMargin = dp(6);
        permChecklistContainer.addView(row, lp);

        TextView tv = new TextView(this);
        tv.setText((ok ? "✓ " : "! ") + title);
        tv.setTextColor(ok ? GREEN_TEXT : AMBER_TEXT);
        tv.setTextSize(13);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        row.addView(tv, new LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f));

        TextView badge = new TextView(this);
        badge.setText(badgeText);
        badge.setTextColor(ok ? GREEN_TEXT : AMBER_TEXT);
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

    @Override
    public void onBackPressed() {
        if (dashboardTabView != null && dashboardTabView.getVisibility() == View.VISIBLE) {
            if (webView != null && webView.canGoBack()) {
                webView.goBack();
                return;
            }
            showTab(0);
            fetchMobileOverview();
            return;
        }
        super.onBackPressed();
    }
}
