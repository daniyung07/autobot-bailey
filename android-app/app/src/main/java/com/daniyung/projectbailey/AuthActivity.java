package com.daniyung.projectbailey;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/**
 * 2028 Spatial Glass authentication screen floating over the live 3-plane Nano Banana backdrop
 * with the sculpted 3D 'U' monogram orb centerpiece.
 */
public class AuthActivity extends Activity implements SensorEventListener {

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private boolean isRegisterMode = false;
    private boolean isDarkTheme = true;

    private SensorManager sensorManager;
    private Sensor tiltSensor;
    private float tiltX = 0f;
    private float tiltY = 0f;
    private float scrollNorm = 0f;

    private FrameLayout rootFrame;
    private SpatialBackdropView backdropView;
    private ScrollView scrollView;
    private LinearLayout themeTogglePill;
    private ImageView themeToggleIcon;
    private TextView themeToggleLabel;
    private ImageView brandOrbView;
    private TextView heroKickerView;
    private TextView titleView;
    private TextView subView;
    private LinearLayout cardView;
    private LinearLayout tabRowView;
    private Button tabLogin;
    private Button tabRegister;
    private LinearLayout displayNameWrap;
    private EditText displayNameInput;
    private EditText usernameInput;
    private EditText passwordInput;
    private EditText serverUrlInput;
    private TextView errorView;
    private Button submitBtn;

    private final List<TextView> fieldLabels = new ArrayList<>();
    private final List<EditText> fieldInputs = new ArrayList<>();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        if (Prefs.isLoggedIn(this)) {
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }

        isDarkTheme = Prefs.isDarkTheme(this);
        sensorManager = (SensorManager) getSystemService(SENSOR_SERVICE);
        if (sensorManager != null) {
            tiltSensor = sensorManager.getDefaultSensor(Sensor.TYPE_GRAVITY);
            if (tiltSensor == null) {
                tiltSensor = sensorManager.getDefaultSensor(Sensor.TYPE_ACCELEROMETER);
            }
        }
        buildUi();
        applyTheme(isDarkTheme, false);
        checkServerUsers();
    }

    @Override
    protected void onResume() {
        super.onResume();
        if (backdropView != null) backdropView.startAmbientDrift();
        if (sensorManager != null && tiltSensor != null) {
            try { sensorManager.registerListener(this, tiltSensor, SensorManager.SENSOR_DELAY_UI); } catch (Exception ignored) {}
        }
    }

    @Override
    protected void onPause() {
        super.onPause();
        if (backdropView != null) backdropView.stopAmbientDrift();
        if (sensorManager != null) {
            try { sensorManager.unregisterListener(this); } catch (Exception ignored) {}
        }
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        if (event == null || event.values == null || event.values.length < 2) return;
        float gx = Math.max(-1f, Math.min(1f, -event.values[0] / 6.0f));
        float gy = Math.max(-1f, Math.min(1f, (event.values[1] - 5.2f) / 6.0f));
        tiltX = tiltX * 0.85f + gx * 0.15f;
        tiltY = tiltY * 0.85f + gy * 0.15f;
        if (backdropView != null) backdropView.updateMotion(scrollNorm, tiltX, tiltY);
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {}

    private int dp(int v) {
        return ThemePalette.dp(this, v);
    }

    private void buildUi() {
        rootFrame = new FrameLayout(this);

        backdropView = new SpatialBackdropView(this);
        rootFrame.addView(backdropView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        scrollView = new ScrollView(this);
        scrollView.setFillViewport(true);
        scrollView.setFitsSystemWindows(true);
        scrollView.setVerticalScrollBarEnabled(false);
        rootFrame.addView(scrollView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_VERTICAL);
        root.setPadding(dp(18), dp(20), dp(18), dp(30));
        scrollView.addView(root);

        // Top floating theme pill
        LinearLayout topRow = new LinearLayout(this);
        topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams topLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        topLp.bottomMargin = dp(18);
        root.addView(topRow, topLp);

        View spacer = new View(this);
        topRow.addView(spacer, new LinearLayout.LayoutParams(0, 1, 1f));

        themeTogglePill = new LinearLayout(this);
        themeTogglePill.setOrientation(LinearLayout.HORIZONTAL);
        themeTogglePill.setGravity(Gravity.CENTER_VERTICAL);
        themeTogglePill.setPadding(dp(12), dp(7), dp(13), dp(7));
        themeToggleIcon = new ImageView(this);
        LinearLayout.LayoutParams tiLp = new LinearLayout.LayoutParams(dp(14), dp(14));
        tiLp.rightMargin = dp(6);
        themeTogglePill.addView(themeToggleIcon, tiLp);
        themeToggleLabel = new TextView(this);
        themeToggleLabel.setTextSize(12);
        themeToggleLabel.setTypeface(Typeface.DEFAULT_BOLD);
        themeTogglePill.addView(themeToggleLabel);
        themeTogglePill.setOnClickListener(v -> {
            isDarkTheme = !isDarkTheme;
            Prefs.setTheme(this, isDarkTheme ? "dark" : "light");
            applyTheme(isDarkTheme, true);
        });
        topRow.addView(themeTogglePill);

        // Open-air Sculpted 3D 'U' Orb Centerpiece
        LinearLayout heroCol = new LinearLayout(this);
        heroCol.setOrientation(LinearLayout.VERTICAL);
        heroCol.setGravity(Gravity.CENTER_HORIZONTAL);
        LinearLayout.LayoutParams hLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        hLp.bottomMargin = dp(18);
        root.addView(heroCol, hLp);

        brandOrbView = new ImageView(this);
        brandOrbView.setImageResource(R.drawable.ic_udo_orb);
        brandOrbView.setScaleType(ImageView.ScaleType.FIT_CENTER);
        ThemePalette.elevate(brandOrbView, 10);
        LinearLayout.LayoutParams orbLp = new LinearLayout.LayoutParams(dp(84), dp(84));
        orbLp.bottomMargin = dp(12);
        heroCol.addView(brandOrbView, orbLp);

        heroKickerView = new TextView(this);
        heroKickerView.setText("✦ PROJECT UDO · SPATIAL OS");
        heroKickerView.setTextSize(10);
        heroKickerView.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        heroKickerView.setLetterSpacing(0.10f);
        heroCol.addView(heroKickerView);

        titleView = new TextView(this);
        titleView.setText("Sign In");
        titleView.setTextSize(26);
        titleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        tLp.topMargin = dp(4);
        heroCol.addView(titleView, tLp);

        subView = new TextView(this);
        subView.setText("Private 24/7 lock-screen location & AI command deck.");
        subView.setTextSize(12);
        subView.setGravity(Gravity.CENTER);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = dp(4);
        heroCol.addView(subView, subLp);

        // Floating Translucent Spatial Glass Auth Card
        cardView = new LinearLayout(this);
        cardView.setOrientation(LinearLayout.VERTICAL);
        cardView.setPadding(dp(18), dp(20), dp(18), dp(20));
        ThemePalette.elevate(cardView, 6);
        root.addView(cardView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        tabRowView = new LinearLayout(this);
        tabRowView.setOrientation(LinearLayout.HORIZONTAL);
        tabRowView.setPadding(dp(4), dp(4), dp(4), dp(4));
        cardView.addView(tabRowView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        tabLogin = makeTabButton("Sign In");
        tabRegister = makeTabButton("Create Account");
        tabRowView.addView(tabLogin, new LinearLayout.LayoutParams(0, dp(40), 1f));
        tabRowView.addView(tabRegister, new LinearLayout.LayoutParams(0, dp(40), 1f));
        tabLogin.setOnClickListener(v -> setMode(false));
        tabRegister.setOnClickListener(v -> setMode(true));

        displayNameWrap = new LinearLayout(this);
        displayNameWrap.setOrientation(LinearLayout.VERTICAL);
        displayNameWrap.setVisibility(View.GONE);
        displayNameWrap.addView(makeLabel("Your Name (sets app name → Project <Name>)"));
        displayNameInput = makeInput("e.g. Udo or Daniel", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PERSON_NAME);
        displayNameWrap.addView(displayNameInput);
        cardView.addView(displayNameWrap);

        cardView.addView(makeLabel("Username"));
        usernameInput = makeInput("e.g. daniyung", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD);
        cardView.addView(usernameInput);

        cardView.addView(makeLabel("Password (min 6 chars)"));
        passwordInput = makeInput("Enter your password", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        cardView.addView(passwordInput);

        cardView.addView(makeLabel("Server URL"));
        serverUrlInput = makeInput(Prefs.DEFAULT_SERVER_URL, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        serverUrlInput.setText(Prefs.getServerUrl(this));
        cardView.addView(serverUrlInput);

        errorView = new TextView(this);
        errorView.setPadding(dp(12), dp(10), dp(12), dp(10));
        errorView.setTextSize(12);
        errorView.setVisibility(View.GONE);
        LinearLayout.LayoutParams errLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        errLp.topMargin = dp(12);
        cardView.addView(errorView, errLp);

        submitBtn = new Button(this);
        submitBtn.setText("Sign In");
        submitBtn.setAllCaps(false);
        submitBtn.setTextColor(Color.WHITE);
        submitBtn.setTextSize(14);
        submitBtn.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48));
        btnLp.topMargin = dp(16);
        cardView.addView(submitBtn, btnLp);
        submitBtn.setOnClickListener(v -> submit());

        scrollView.setOnScrollChangeListener((v, scrollX, scrollY, oldScrollX, oldScrollY) -> {
            scrollNorm = Math.max(-1f, Math.min(1f, scrollY / (float) dp(260)));
            backdropView.updateMotion(scrollNorm, tiltX, tiltY);
        });

        setContentView(rootFrame);
        setMode(false);
    }

    private void applyTheme(boolean dark, boolean animate) {
        ThemePalette p = ThemePalette.of(dark);
        ThemePalette.applySystemBars(this, dark);

        backdropView.setDarkTheme(dark, animate);
        heroKickerView.setTextColor(p.kicker);
        titleView.setTextColor(p.heroTitle);
        subView.setTextColor(p.heroSub);

        themeTogglePill.setBackground(ThemePalette.spatialGlassRipple(
                this, p.headerBg, p.borderTop, p.borderBottom, p.specularSheen, 999, p.ripple));
        themeToggleIcon.setImageDrawable(UdoIcons.of(this, dark ? UdoIcons.Icon.SUN : UdoIcons.Icon.MOON, 14,
                dark ? p.amberText : p.violetText));
        themeToggleLabel.setText(dark ? "Light" : "Dark");
        themeToggleLabel.setTextColor(p.text);

        cardView.setBackground(ThemePalette.spatialGlass(
                this, p.surface, p.borderTop, p.borderBottom, p.specularSheen, 24));
        tabRowView.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 14));

        for (TextView lbl : fieldLabels) {
            lbl.setTextColor(p.muted);
        }
        for (EditText et : fieldInputs) {
            et.setTextColor(p.text);
            et.setHintTextColor(p.hint);
            et.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 12));
        }

        errorView.setTextColor(p.redText);
        errorView.setBackground(ThemePalette.rounded(this, p.redBg, p.redBorder, 12));
        submitBtn.setBackground(ThemePalette.rippleGradient(
                this, p.green, p.greenGradEnd, 0, 14, true, 0x33FFFFFF));

        updateModeTabColors();
    }

    private Button makeTabButton(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setAllCaps(false);
        b.setTextSize(13);
        b.setTypeface(Typeface.DEFAULT_BOLD);
        b.setPadding(0, 0, 0, 0);
        return b;
    }

    private TextView makeLabel(String text) {
        TextView tv = new TextView(this);
        tv.setText(text);
        tv.setTextSize(11);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(13);
        lp.bottomMargin = dp(5);
        tv.setLayoutParams(lp);
        fieldLabels.add(tv);
        return tv;
    }

    private EditText makeInput(String hint, int inputType) {
        EditText et = new EditText(this);
        et.setHint(hint);
        et.setTextSize(14);
        et.setInputType(inputType);
        et.setSingleLine(true);
        et.setPadding(dp(12), dp(11), dp(12), dp(11));
        fieldInputs.add(et);
        return et;
    }

    private void updateModeTabColors() {
        ThemePalette p = ThemePalette.of(isDarkTheme);
        tabLogin.setBackground(isRegisterMode
                ? ThemePalette.rounded(this, Color.TRANSPARENT, 0, 10)
                : ThemePalette.rippleGradient(this, p.green, p.greenGradEnd, 0, 10, true, 0x33FFFFFF));
        tabLogin.setTextColor(isRegisterMode ? p.muted : Color.WHITE);
        tabRegister.setBackground(isRegisterMode
                ? ThemePalette.rippleGradient(this, p.green, p.greenGradEnd, 0, 10, true, 0x33FFFFFF)
                : ThemePalette.rounded(this, Color.TRANSPARENT, 0, 10));
        tabRegister.setTextColor(isRegisterMode ? Color.WHITE : p.muted);
    }

    private void setMode(boolean register) {
        isRegisterMode = register;
        displayNameWrap.setVisibility(register ? View.VISIBLE : View.GONE);
        titleView.setText(register ? "Create Account" : "Sign In");
        submitBtn.setText(register ? "Create Account" : "Sign In");
        updateModeTabColors();
        errorView.setVisibility(View.GONE);
    }

    private void checkServerUsers() {
        executor.execute(() -> {
            ApiClient.ApiResult res = ApiClient.authMe(this);
            if (res.ok && !res.json.optBoolean("has_users", true)) {
                runOnUiThread(() -> {
                    setMode(true);
                    subView.setText("Create your owner account. Your location, saved spots, API keys, and WhatsApp login stay saved under this account.");
                });
            }
        });
    }

    private void submit() {
        String url = serverUrlInput.getText().toString().trim();
        if (!url.startsWith("https://") && !url.startsWith("http://")) {
            showError("Server URL must start with https://");
            return;
        }
        Prefs.setServerUrl(this, url);

        String username = usernameInput.getText().toString().trim();
        String password = passwordInput.getText().toString();
        String display = displayNameInput.getText().toString().trim();

        if (username.length() < 3) {
            showError("Username must be at least 3 characters.");
            return;
        }
        if (password.length() < 6) {
            showError("Password must be at least 6 characters.");
            return;
        }

        errorView.setVisibility(View.GONE);
        submitBtn.setEnabled(false);
        submitBtn.setText(isRegisterMode ? "Creating..." : "Signing in...");

        executor.execute(() -> {
            ApiClient.ApiResult res = isRegisterMode
                    ? ApiClient.register(this, username, password, display)
                    : ApiClient.login(this, username, password);
            runOnUiThread(() -> {
                submitBtn.setEnabled(true);
                submitBtn.setText(isRegisterMode ? "Create Account" : "Sign In");
                if (!res.ok) {
                    showError(res.error.isEmpty() ? "Authentication failed." : res.error);
                    return;
                }
                String tok = res.json.optString("token", "");
                JSONObject user = res.json.optJSONObject("user");
                if (tok.isEmpty() || user == null) {
                    showError("Unexpected server response. Please retry.");
                    return;
                }
                Prefs.setAuthSession(
                        this,
                        tok,
                        user.optString("username", username),
                        user.optString("display_name", username),
                        user.optString("role", "user")
                );
                Toast.makeText(this, res.json.optString("message", "Signed in!"), Toast.LENGTH_SHORT).show();
                startActivity(new Intent(this, MainActivity.class));
                finish();
            });
        });
    }

    private void showError(String msg) {
        errorView.setText(msg);
        errorView.setVisibility(View.VISIBLE);
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        executor.shutdownNow();
    }
}
