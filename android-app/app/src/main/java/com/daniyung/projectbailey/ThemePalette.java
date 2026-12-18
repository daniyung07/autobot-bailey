package com.daniyung.projectbailey;

import android.app.Activity;
import android.content.Context;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.os.Build;
import android.util.TypedValue;
import android.view.View;
import android.view.Window;
import android.view.WindowInsetsController;

public final class ThemePalette {

    public final boolean dark;
    public final int bg;
    public final int surface;
    public final int surfaceAlt;
    public final int headerBg;
    public final int border;
    public final int text;
    public final int muted;
    public final int hint;
    public final int green;
    public final int greenText;
    public final int greenSoft;
    public final int greenBorder;
    public final int blue;
    public final int blueSoft;
    public final int amberBg;
    public final int amberText;
    public final int amberBorder;
    public final int redBg;
    public final int redText;
    public final int redBorder;
    public final int glassBg;
    public final int glassBorder;
    public final int glassText;
    public final int scrimStart;
    public final int scrimMid;
    public final int scrimEnd;
    public final int kicker;
    public final int heroTitle;
    public final int heroSub;

    private ThemePalette(
            boolean dark,
            int bg, int surface, int surfaceAlt, int headerBg, int border,
            int text, int muted, int hint,
            int green, int greenText, int greenSoft, int greenBorder,
            int blue, int blueSoft,
            int amberBg, int amberText, int amberBorder,
            int redBg, int redText, int redBorder,
            int glassBg, int glassBorder, int glassText,
            int scrimStart, int scrimMid, int scrimEnd,
            int kicker, int heroTitle, int heroSub
    ) {
        this.dark = dark;
        this.bg = bg;
        this.surface = surface;
        this.surfaceAlt = surfaceAlt;
        this.headerBg = headerBg;
        this.border = border;
        this.text = text;
        this.muted = muted;
        this.hint = hint;
        this.green = green;
        this.greenText = greenText;
        this.greenSoft = greenSoft;
        this.greenBorder = greenBorder;
        this.blue = blue;
        this.blueSoft = blueSoft;
        this.amberBg = amberBg;
        this.amberText = amberText;
        this.amberBorder = amberBorder;
        this.redBg = redBg;
        this.redText = redText;
        this.redBorder = redBorder;
        this.glassBg = glassBg;
        this.glassBorder = glassBorder;
        this.glassText = glassText;
        this.scrimStart = scrimStart;
        this.scrimMid = scrimMid;
        this.scrimEnd = scrimEnd;
        this.kicker = kicker;
        this.heroTitle = heroTitle;
        this.heroSub = heroSub;
    }

    public static final ThemePalette LIGHT = new ThemePalette(
            false,
            Color.parseColor("#F3F6F5"),
            Color.parseColor("#FFFFFF"),
            Color.parseColor("#EBF1EF"),
            Color.parseColor("#FAFDFC"),
            Color.parseColor("#D5E1DD"),
            Color.parseColor("#0D1B1E"),
            Color.parseColor("#4B6166"),
            Color.parseColor("#7A8F94"),
            Color.parseColor("#047857"),
            Color.parseColor("#047857"),
            Color.parseColor("#E5F5EF"),
            Color.parseColor("#9FD9C5"),
            Color.parseColor("#1D4ED8"),
            Color.parseColor("#EBF2FE"),
            Color.parseColor("#FEF3C7"),
            Color.parseColor("#92400E"),
            Color.parseColor("#F59E0B"),
            Color.parseColor("#FEE2E2"),
            Color.parseColor("#B91C1C"),
            Color.parseColor("#FCA5A5"),
            Color.parseColor("#CCFFFFFF"),
            Color.parseColor("#2A0D2623"),
            Color.parseColor("#0D1B1E"),
            Color.parseColor("#EBF7FAF9"),
            Color.parseColor("#B0F7FAF9"),
            Color.parseColor("#20F7FAF9"),
            Color.parseColor("#047857"),
            Color.parseColor("#091519"),
            Color.parseColor("#334E53")
    );

    public static final ThemePalette DARK = new ThemePalette(
            true,
            Color.parseColor("#070D11"),
            Color.parseColor("#101820"),
            Color.parseColor("#0B1219"),
            Color.parseColor("#0C141B"),
            Color.parseColor("#23303B"),
            Color.parseColor("#F1F5F9"),
            Color.parseColor("#94A3B8"),
            Color.parseColor("#64748B"),
            Color.parseColor("#047857"),
            Color.parseColor("#34D399"),
            Color.parseColor("#0D2921"),
            Color.parseColor("#10B981"),
            Color.parseColor("#2563EB"),
            Color.parseColor("#132440"),
            Color.parseColor("#3B2A0A"),
            Color.parseColor("#FCD34D"),
            Color.parseColor("#92400E"),
            Color.parseColor("#3B1517"),
            Color.parseColor("#FCA5A5"),
            Color.parseColor("#7F1D1D"),
            Color.parseColor("#960F172A"),
            Color.parseColor("#38FFFFFF"),
            Color.parseColor("#F8FAFC"),
            Color.parseColor("#E8050B0F"),
            Color.parseColor("#B2050B0F"),
            Color.parseColor("#38050B0F"),
            Color.parseColor("#34D399"),
            Color.parseColor("#FFFFFF"),
            Color.parseColor("#DCE4EE")
    );

    public static ThemePalette of(boolean dark) {
        return dark ? DARK : LIGHT;
    }

    public static int dp(Context ctx, int v) {
        return Math.round(TypedValue.applyDimension(
                TypedValue.COMPLEX_UNIT_DIP, v, ctx.getResources().getDisplayMetrics()));
    }

    public static GradientDrawable rounded(Context ctx, int fill, int stroke, int radiusDp) {
        GradientDrawable gd = new GradientDrawable();
        gd.setColor(fill);
        gd.setCornerRadius(dp(ctx, radiusDp));
        if (stroke != 0) gd.setStroke(dp(ctx, 1), stroke);
        return gd;
    }

    @SuppressWarnings("deprecation")
    public static void applySystemBars(Activity activity, boolean dark) {
        if (activity == null) return;
        ThemePalette p = of(dark);
        Window w = activity.getWindow();
        if (w == null) return;
        w.setStatusBarColor(p.headerBg);
        w.setNavigationBarColor(p.headerBg);
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            WindowInsetsController ctrl = w.getInsetsController();
            if (ctrl != null) {
                int lightFlags = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                ctrl.setSystemBarsAppearance(dark ? 0 : lightFlags, lightFlags);
            }
        } else {
            View decor = w.getDecorView();
            if (decor != null) {
                int flags = decor.getSystemUiVisibility();
                if (dark) {
                    flags &= ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        flags &= ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    }
                } else {
                    flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                        flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                    }
                }
                decor.setSystemUiVisibility(flags);
            }
        }
    }
}
