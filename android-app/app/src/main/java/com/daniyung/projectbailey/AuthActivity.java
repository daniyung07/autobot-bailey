package com.daniyung.projectbailey;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class AuthActivity extends Activity {

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private boolean isRegisterMode = false;
    private boolean isDarkTheme = true;

    private ScrollView scrollView;
    private ParallaxHeroView authHero;
    private TextView heroKickerView;
    private TextView titleView;
    private TextView subView;
    private Button themeToggleBtn;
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
        buildUi();
        applyTheme(isDarkTheme, false);
        checkServerUsers();
    }

    private int dp(int v) {
        return ThemePalette.dp(this, v);
    }

    private void buildUi() {
        scrollView = new ScrollView(this);
        scrollView.setFillViewport(true);
        scrollView.setFitsSystemWindows(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_VERTICAL);
        root.setPadding(dp(18), dp(24), dp(18), dp(32));
        scrollView.addView(root);

        // Top utility row with subtle theme toggle
        LinearLayout topRow = new LinearLayout(this);
        topRow.setOrientation(LinearLayout.HORIZONTAL);
        topRow.setGravity(Gravity.CENTER_VERTICAL);
        LinearLayout.LayoutParams topLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        topLp.bottomMargin = dp(12);
        root.addView(topRow, topLp);

        View spacer = new View(this);
        topRow.addView(spacer, new LinearLayout.LayoutParams(0, 1, 1f));

        themeToggleBtn = new Button(this);
        themeToggleBtn.setAllCaps(false);
        themeToggleBtn.setTextSize(12);
        themeToggleBtn.setTypeface(Typeface.DEFAULT_BOLD);
        themeToggleBtn.setPadding(dp(12), dp(6), dp(12), dp(6));
        themeToggleBtn.setOnClickListener(v -> {
            isDarkTheme = !isDarkTheme;
            Prefs.setTheme(this, isDarkTheme ? "dark" : "light");
            applyTheme(isDarkTheme, true);
        });
        topRow.addView(themeToggleBtn, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(34)));

        // Nano Banana 2.5D Parallax Hero Banner
        authHero = new ParallaxHeroView(this, 18, 18);
        LinearLayout.LayoutParams heroLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        heroLp.bottomMargin = dp(14);
        root.addView(authHero, heroLp);

        LinearLayout heroBody = authHero.getContentContainer();

        heroKickerView = new TextView(this);
        heroKickerView.setText("PROJECT UDO · NANO BANANA 2.5D");
        heroKickerView.setTextSize(10);
        heroKickerView.setTypeface(Typeface.DEFAULT_BOLD);
        heroKickerView.setLetterSpacing(0.08f);
        heroBody.addView(heroKickerView);

        titleView = new TextView(this);
        titleView.setText("Sign In");
        titleView.setTextSize(22);
        titleView.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams tLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        tLp.topMargin = dp(4);
        heroBody.addView(titleView, tLp);

        subView = new TextView(this);
        subView.setText("Sign in to sync your 24/7 lock-screen location and manage Udo privately.");
        subView.setTextSize(13);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = dp(4);
        heroBody.addView(subView, subLp);

        // Card
        cardView = new LinearLayout(this);
        cardView.setOrientation(LinearLayout.VERTICAL);
        cardView.setPadding(dp(18), dp(20), dp(18), dp(20));
        root.addView(cardView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));

        // Mode Tabs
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

        // Display name (register only)
        displayNameWrap = new LinearLayout(this);
        displayNameWrap.setOrientation(LinearLayout.VERTICAL);
        displayNameWrap.setVisibility(View.GONE);
        displayNameWrap.addView(makeLabel("Your Name (sets app name -> Project <Name>)"));
        displayNameInput = makeInput("e.g. Udo or Daniel", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PERSON_NAME);
        displayNameWrap.addView(displayNameInput);
        cardView.addView(displayNameWrap);

        // Username
        cardView.addView(makeLabel("Username"));
        usernameInput = makeInput("e.g. daniyung", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD);
        cardView.addView(usernameInput);

        // Password
        cardView.addView(makeLabel("Password (min 6 chars)"));
        passwordInput = makeInput("Enter your password", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        cardView.addView(passwordInput);

        // Server URL
        cardView.addView(makeLabel("Server URL"));
        serverUrlInput = makeInput(Prefs.DEFAULT_SERVER_URL, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        serverUrlInput.setText(Prefs.getServerUrl(this));
        cardView.addView(serverUrlInput);

        // Error box
        errorView = new TextView(this);
        errorView.setPadding(dp(12), dp(10), dp(12), dp(10));
        errorView.setTextSize(13);
        errorView.setVisibility(View.GONE);
        LinearLayout.LayoutParams errLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        errLp.topMargin = dp(12);
        cardView.addView(errorView, errLp);

        // Submit button
        submitBtn = new Button(this);
        submitBtn.setText("Sign In");
        submitBtn.setAllCaps(false);
        submitBtn.setTextColor(Color.WHITE);
        submitBtn.setTextSize(15);
        submitBtn.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48));
        btnLp.topMargin = dp(16);
        cardView.addView(submitBtn, btnLp);
        submitBtn.setOnClickListener(v -> submit());

        scrollView.setOnScrollChangeListener((v, scrollX, scrollY, oldScrollX, oldScrollY) -> {
            float norm = Math.max(-1f, Math.min(1f, scrollY / (float) dp(240)));
            authHero.updateMotion(norm, 0f, 0f);
        });

        setContentView(scrollView);
        setMode(false);
    }

    private void applyTheme(boolean dark, boolean animate) {
        ThemePalette p = ThemePalette.of(dark);
        ThemePalette.applySystemBars(this, dark);

        scrollView.setBackgroundColor(p.bg);
        authHero.setDarkTheme(dark, animate);
        heroKickerView.setTextColor(p.kicker);
        titleView.setTextColor(p.heroTitle);
        subView.setTextColor(p.heroSub);

        themeToggleBtn.setText(dark ? "☀ Light Mode" : "☾ Dark Mode");
        themeToggleBtn.setTextColor(p.text);
        themeToggleBtn.setBackground(ThemePalette.rounded(this, p.surface, p.border, 10));

        cardView.setBackground(ThemePalette.rounded(this, p.surface, p.border, 16));
        tabRowView.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 10));

        for (TextView lbl : fieldLabels) {
            lbl.setTextColor(p.muted);
        }
        for (EditText et : fieldInputs) {
            et.setTextColor(p.text);
            et.setHintTextColor(p.hint);
            et.setBackground(ThemePalette.rounded(this, p.surfaceAlt, p.border, 10));
        }

        errorView.setTextColor(p.redText);
        errorView.setBackground(ThemePalette.rounded(this, p.redBg, p.redBorder, 10));
        submitBtn.setBackground(ThemePalette.rounded(this, p.green, 0, 10));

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
        tv.setTextSize(12);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(14);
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
        tabLogin.setBackground(ThemePalette.rounded(this, isRegisterMode ? Color.TRANSPARENT : p.green, 0, 8));
        tabLogin.setTextColor(isRegisterMode ? p.muted : Color.WHITE);
        tabRegister.setBackground(ThemePalette.rounded(this, isRegisterMode ? p.green : Color.TRANSPARENT, 0, 8));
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
