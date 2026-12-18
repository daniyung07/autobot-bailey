package com.daniyung.projectbailey;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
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
    public final int greenGradEnd;
    public final int greenText;
    public final int greenSoft;
    public final int greenBorder;
    public final int blue;
    public final int blueSoft;
    public final int tealText;
    public final int tealSoft;
    public final int tealBorder;
    public final int violetText;
    public final int violetSoft;
    public final int violetBorder;
    public final int amberBg;
    public final int amberText;
    public final int amberBorder;
    public final int redBg;
    public final int redText;
    public final int redBorder;
    public final int glassBg;
    public final int glassBgStrong;
    public final int glassBorder;
    public final int glassText;
    public final int scrimStart;
    public final int scrimMid;
    public final int scrimEnd;
    public final int kicker;
    public final int heroTitle;
    public final int heroSub;
    public final int ripple;

    private ThemePalette(
            boolean dark,
            int bg, int surface, int surfaceAlt, int headerBg, int border,
            int text, int muted, int hint,
            int green, int greenGradEnd, int greenText, int greenSoft, int greenBorder,
            int blue, int blueSoft,
            int tealText, int tealSoft, int tealBorder,
            int violetText, int violetSoft, int violetBorder,
            int amberBg, int amberText, int amberBorder,
            int redBg, int redText, int redBorder,
            int glassBg, int glassBgStrong, int glassBorder, int glassText,
            int scrimStart, int scrimMid, int scrimEnd,
            int kicker, int heroTitle, int heroSub,
            int ripple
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
        this.greenGradEnd = greenGradEnd;
        this.greenText = greenText;
        this.greenSoft = greenSoft;
        this.greenBorder = greenBorder;
        this.blue = blue;
        this.blueSoft = blueSoft;
        this.tealText = tealText;
        this.tealSoft = tealSoft;
        this.tealBorder = tealBorder;
        this.violetText = violetText;
        this.violetSoft = violetSoft;
        this.violetBorder = violetBorder;
        this.amberBg = amberBg;
        this.amberText = amberText;
        this.amberBorder = amberBorder;
        this.redBg = redBg;
        this.redText = redText;
        this.redBorder = redBorder;
        this.glassBg = glassBg;
        this.glassBgStrong = glassBgStrong;
        this.glassBorder = glassBorder;
        this.glassText = glassText;
        this.scrimStart = scrimStart;
        this.scrimMid = scrimMid;
        this.scrimEnd = scrimEnd;
        this.kicker = kicker;
        this.heroTitle = heroTitle;
        this.heroSub = heroSub;
        this.ripple = ripple;
    }

    public static final ThemePalette LIGHT = new ThemePalette(
            false,
            Color.parseColor("#EEF4F2"),
            Color.parseColor("#FFFFFF"),
            Color.parseColor("#F1F6F4"),
            Color.parseColor("#FBFDFC"),
            Color.parseColor("#D6E3DF"),
            Color.parseColor("#0B1B1E"),
            Color.parseColor("#4B6368"),
            Color.parseColor("#7E9499"),
            Color.parseColor("#059669"),
            Color.parseColor("#047857"),
            Color.parseColor("#047857"),
            Color.parseColor("#E6F7F1"),
            Color.parseColor("#99D9C3"),
            Color.parseColor("#2563EB"),
            Color.parseColor("#EBF2FE"),
            Color.parseColor("#0F766E"),
            Color.parseColor("#E6F6F5"),
            Color.parseColor("#99D5D0"),
            Color.parseColor("#6D28D9"),
            Color.parseColor("#F3EEFE"),
            Color.parseColor("#CBB8FA"),
            Color.parseColor("#FEF5DC"),
            Color.parseColor("#9A4A0B"),
            Color.parseColor("#F3C46C"),
            Color.parseColor("#FEE8E8"),
            Color.parseColor("#B91C1C"),
            Color.parseColor("#F5B0B0"),
            Color.parseColor("#CCFFFFFF"),
            Color.parseColor("#E6FFFFFF"),
            Color.parseColor("#380C2B25"),
            Color.parseColor("#0A1A1D"),
            Color.parseColor("#D8F5FBF9"),
            Color.parseColor("#B8ECF6F2"),
            Color.parseColor("#4CECF6F2"),
            Color.parseColor("#047857"),
            Color.parseColor("#08161A"),
            Color.parseColor("#2D4A50"),
            Color.parseColor("#1F047857")
    );

    public static final ThemePalette DARK = new ThemePalette(
            true,
            Color.parseColor("#060B10"),
            Color.parseColor("#0F1821"),
            Color.parseColor("#0A1118"),
            Color.parseColor("#0A1219"),
            Color.parseColor("#1E2D3A"),
            Color.parseColor("#F1F6FA"),
            Color.parseColor("#93A7B8"),
            Color.parseColor("#5C7182"),
            Color.parseColor("#10B981"),
            Color.parseColor("#059669"),
            Color.parseColor("#34D399"),
            Color.parseColor("#0C2A21"),
            Color.parseColor("#16654E"),
            Color.parseColor("#3B82F6"),
            Color.parseColor("#122340"),
            Color.parseColor("#2DD4BF"),
            Color.parseColor("#0B2A2B"),
            Color.parseColor("#165B5E"),
            Color.parseColor("#C4B5FD"),
            Color.parseColor("#1E1736"),
            Color.parseColor("#4C3585"),
            Color.parseColor("#36260A"),
            Color.parseColor("#FCD34D"),
            Color.parseColor("#8C5A12"),
            Color.parseColor("#351417"),
            Color.parseColor("#FCA5A5"),
            Color.parseColor("#7F1D1D"),
            Color.parseColor("#A60B161F"),
            Color.parseColor("#CC0D1B25"),
            Color.parseColor("#3DFFFFFF"),
            Color.parseColor("#F8FAFC"),
            Color.parseColor("#DE050C11"),
            Color.parseColor("#B0061118"),
            Color.parseColor("#48061118"),
            Color.parseColor("#34D399"),
            Color.parseColor("#FFFFFF"),
            Color.parseColor("#D5E1EC"),
            Color.parseColor("#3034D399")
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

    public static GradientDrawable pill(Context ctx, int fill, int stroke) {
        return rounded(ctx, fill, stroke, 999);
    }

    public static Drawable rippleRounded(Context ctx, int fill, int stroke, int radiusDp, int rippleColor) {
        GradientDrawable content = rounded(ctx, fill, stroke, radiusDp);
        GradientDrawable mask = rounded(ctx, Color.WHITE, 0, radiusDp);
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), content, mask);
    }

    public static Drawable rippleGradient(
            Context ctx, int startColor, int endColor, int stroke, int radiusDp, boolean horizontal, int rippleColor
    ) {
        GradientDrawable content = new GradientDrawable(
                horizontal ? GradientDrawable.Orientation.LEFT_RIGHT : GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{startColor, endColor}
        );
        content.setCornerRadius(dp(ctx, radiusDp));
        if (stroke != 0) content.setStroke(dp(ctx, 1), stroke);
        GradientDrawable mask = rounded(ctx, Color.WHITE, 0, radiusDp);
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), content, mask);
    }

    public static void elevate(View v, int elevationDp) {
        if (v == null) return;
        v.setElevation(dp(v.getContext(), elevationDp));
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
