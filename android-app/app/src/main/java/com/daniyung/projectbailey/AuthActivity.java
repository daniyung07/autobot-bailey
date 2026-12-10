package com.daniyung.projectbailey;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public class AuthActivity extends Activity {

    private static final int BG = Color.parseColor("#0B1117");
    private static final int SURFACE = Color.parseColor("#161B22");
    private static final int SURFACE_ALT = Color.parseColor("#0F172A");
    private static final int BORDER = Color.parseColor("#30363D");
    private static final int TEXT = Color.parseColor("#F8FAFC");
    private static final int MUTED = Color.parseColor("#94A3B8");
    private static final int GREEN = Color.parseColor("#047857");
    private static final int GREEN_TEXT = Color.parseColor("#10B981");
    private static final int RED_BG = Color.parseColor("#3F1D1D");
    private static final int RED_TEXT = Color.parseColor("#FCA5A5");

    private final ExecutorService executor = Executors.newSingleThreadExecutor();
    private boolean isRegisterMode = false;

    private Button tabLogin;
    private Button tabRegister;
    private TextView titleView;
    private TextView subView;
    private LinearLayout displayNameWrap;
    private EditText displayNameInput;
    private EditText usernameInput;
    private EditText passwordInput;
    private EditText serverUrlInput;
    private TextView errorView;
    private Button submitBtn;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        if (Prefs.isLoggedIn(this)) {
            startActivity(new Intent(this, MainActivity.class));
            finish();
            return;
        }

        buildUi();
        checkServerUsers();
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

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        scroll.setBackgroundColor(BG);
        scroll.setFillViewport(true);
        scroll.setFitsSystemWindows(true);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setGravity(Gravity.CENTER_VERTICAL);
        root.setPadding(dp(20), dp(36), dp(20), dp(36));
        scroll.addView(root);

        // Brand badge
        TextView brand = new TextView(this);
        brand.setText("PROJECT UDO");
        brand.setTextColor(GREEN_TEXT);
        brand.setTextSize(12);
        brand.setTypeface(Typeface.DEFAULT_BOLD);
        brand.setGravity(Gravity.CENTER);
        root.addView(brand);

        // Card
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(rounded(SURFACE, BORDER, 14));
        card.setPadding(dp(20), dp(22), dp(20), dp(22));
        LinearLayout.LayoutParams cardLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        cardLp.topMargin = dp(14);
        root.addView(card, cardLp);

        titleView = new TextView(this);
        titleView.setText("Sign In");
        titleView.setTextColor(TEXT);
        titleView.setTextSize(22);
        titleView.setTypeface(Typeface.DEFAULT_BOLD);
        card.addView(titleView);

        subView = new TextView(this);
        subView.setText("Sign in to sync your 24/7 lock-screen location privately under your unique account.");
        subView.setTextColor(MUTED);
        subView.setTextSize(13);
        LinearLayout.LayoutParams subLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        subLp.topMargin = dp(6);
        card.addView(subView, subLp);

        // Mode Tabs
        LinearLayout tabRow = new LinearLayout(this);
        tabRow.setOrientation(LinearLayout.HORIZONTAL);
        tabRow.setBackground(rounded(SURFACE_ALT, BORDER, 10));
        tabRow.setPadding(dp(4), dp(4), dp(4), dp(4));
        LinearLayout.LayoutParams tabRowLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        tabRowLp.topMargin = dp(16);
        card.addView(tabRow, tabRowLp);

        tabLogin = makeTabButton("Sign In");
        tabRegister = makeTabButton("Create Account");
        tabRow.addView(tabLogin, new LinearLayout.LayoutParams(0, dp(40), 1f));
        tabRow.addView(tabRegister, new LinearLayout.LayoutParams(0, dp(40), 1f));
        tabLogin.setOnClickListener(v -> setMode(false));
        tabRegister.setOnClickListener(v -> setMode(true));

        // Display name (register only)
        displayNameWrap = new LinearLayout(this);
        displayNameWrap.setOrientation(LinearLayout.VERTICAL);
        displayNameWrap.setVisibility(View.GONE);
        displayNameWrap.addView(makeLabel("Your Name (sets app name -> Project <Name>)"));
        displayNameInput = makeInput("e.g. Udo or Daniel", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PERSON_NAME);
        displayNameWrap.addView(displayNameInput);
        card.addView(displayNameWrap);

        // Username
        card.addView(makeLabel("Username"));
        usernameInput = makeInput("e.g. daniyung", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_VISIBLE_PASSWORD);
        card.addView(usernameInput);

        // Password
        card.addView(makeLabel("Password (min 6 chars)"));
        passwordInput = makeInput("Enter your password", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        card.addView(passwordInput);

        // Server URL (advanced, pre-filled)
        card.addView(makeLabel("Server URL"));
        serverUrlInput = makeInput(Prefs.DEFAULT_SERVER_URL, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        serverUrlInput.setText(Prefs.getServerUrl(this));
        card.addView(serverUrlInput);

        // Error box
        errorView = new TextView(this);
        errorView.setTextColor(RED_TEXT);
        errorView.setBackground(rounded(RED_BG, Color.parseColor("#7F1D1D"), 8));
        errorView.setPadding(dp(12), dp(10), dp(12), dp(10));
        errorView.setTextSize(13);
        errorView.setVisibility(View.GONE);
        LinearLayout.LayoutParams errLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        errLp.topMargin = dp(12);
        card.addView(errorView, errLp);

        // Submit button
        submitBtn = new Button(this);
        submitBtn.setText("Sign In");
        submitBtn.setAllCaps(false);
        submitBtn.setTextColor(Color.WHITE);
        submitBtn.setTextSize(15);
        submitBtn.setTypeface(Typeface.DEFAULT_BOLD);
        submitBtn.setBackground(rounded(GREEN, 0, 10));
        LinearLayout.LayoutParams btnLp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(48));
        btnLp.topMargin = dp(16);
        card.addView(submitBtn, btnLp);
        submitBtn.setOnClickListener(v -> submit());

        setContentView(scroll);
        setMode(false);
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
        tv.setTextColor(MUTED);
        tv.setTextSize(12);
        tv.setTypeface(Typeface.DEFAULT_BOLD);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(14);
        lp.bottomMargin = dp(5);
        tv.setLayoutParams(lp);
        return tv;
    }

    private EditText makeInput(String hint, int inputType) {
        EditText et = new EditText(this);
        et.setHint(hint);
        et.setHintTextColor(Color.parseColor("#64748B"));
        et.setTextColor(TEXT);
        et.setTextSize(14);
        et.setInputType(inputType);
        et.setSingleLine(true);
        et.setBackground(rounded(SURFACE_ALT, BORDER, 8));
        et.setPadding(dp(12), dp(11), dp(12), dp(11));
        return et;
    }

    private void setMode(boolean register) {
        isRegisterMode = register;
        displayNameWrap.setVisibility(register ? View.VISIBLE : View.GONE);
        titleView.setText(register ? "Create Account" : "Sign In");
        submitBtn.setText(register ? "Create Account" : "Sign In");
        tabLogin.setBackground(rounded(register ? Color.TRANSPARENT : GREEN, 0, 8));
        tabLogin.setTextColor(register ? MUTED : Color.WHITE);
        tabRegister.setBackground(rounded(register ? GREEN : Color.TRANSPARENT, 0, 8));
        tabRegister.setTextColor(register ? Color.WHITE : MUTED);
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
