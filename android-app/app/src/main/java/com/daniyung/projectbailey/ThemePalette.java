package com.daniyung.projectbailey;

import android.app.Activity;
import android.content.Context;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.LayerDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.util.TypedValue;
import android.view.View;
import android.view.Window;
import android.view.WindowInsetsController;

/**
 * 2028 Spatial Glass design system tokens — translucent frosted panes,
 * directional top-lit specular glass rims, volumetric cyan-emerald accents,
 * and adaptive Light Daylight / Dark Obsidian Nocturne parity.
 */
public final class ThemePalette {

    public final boolean dark;
    public final int bg;
    public final int surface;
    public final int surfaceAlt;
    public final int headerBg;
    public final int border;
    public final int borderTop;
    public final int borderBottom;
    public final int specularSheen;
    public final int dockBg;
    public final int text;
    public final int muted;
    public final int hint;
    public final int green;
    public final int greenGradEnd;
    public final int cyan;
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
            int bg, int surface, int surfaceAlt, int headerBg,
            int border, int borderTop, int borderBottom, int specularSheen, int dockBg,
            int text, int muted, int hint,
            int green, int greenGradEnd, int cyan, int greenText, int greenSoft, int greenBorder,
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
        this.borderTop = borderTop;
        this.borderBottom = borderBottom;
        this.specularSheen = specularSheen;
        this.dockBg = dockBg;
        this.text = text;
        this.muted = muted;
        this.hint = hint;
        this.green = green;
        this.greenGradEnd = greenGradEnd;
        this.cyan = cyan;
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
            Color.parseColor("#EAF5F2"),
            Color.parseColor("#CCFFFFFF"),   // frosted floating glass pane
            Color.parseColor("#A6FFFFFF"),   // inner translucent glass pod
            Color.parseColor("#D6F6FCFA"),   // floating glass HUD capsule
            Color.parseColor("#440B3D35"),
            Color.parseColor("#F5FFFFFF"),   // crisp sunlit glass top rim
            Color.parseColor("#330D4A3E"),   // soft refractive bottom edge
            Color.parseColor("#24FFFFFF"),
            Color.parseColor("#E0F8FCFB"),   // floating spatial dock
            Color.parseColor("#07191C"),
            Color.parseColor("#3B595F"),
            Color.parseColor("#6D898F"),
            Color.parseColor("#059669"),
            Color.parseColor("#0891B2"),   // emerald -> cyan optical CTA
            Color.parseColor("#0891B2"),
            Color.parseColor("#047857"),
            Color.parseColor("#B8E3FBF1"),
            Color.parseColor("#7A059669"),
            Color.parseColor("#2563EB"),
            Color.parseColor("#C8EBF2FE"),
            Color.parseColor("#0E7490"),
            Color.parseColor("#B8E0F7FA"),
            Color.parseColor("#7A0891B2"),
            Color.parseColor("#6D28D9"),
            Color.parseColor("#C8EFE8FF"),
            Color.parseColor("#7A7C3AED"),
            Color.parseColor("#D8FEF3C7"),
            Color.parseColor("#9A4A0B"),
            Color.parseColor("#99D97706"),
            Color.parseColor("#D8FEE2E2"),
            Color.parseColor("#B91C1C"),
            Color.parseColor("#99DC2626"),
            Color.parseColor("#B8FFFFFF"),
            Color.parseColor("#D8FFFFFF"),
            Color.parseColor("#B8FFFFFF"),
            Color.parseColor("#07191C"),
            Color.parseColor("#B8F2FAF8"),
            Color.parseColor("#70EEF8F5"),
            Color.parseColor("#24ECF6F2"),
            Color.parseColor("#047857"),
            Color.parseColor("#06171B"),
            Color.parseColor("#2C4E55"),
            Color.parseColor("#1F059669")
    );

    public static final ThemePalette DARK = new ThemePalette(
            true,
            Color.parseColor("#03070B"),
            Color.parseColor("#9E0B151D"),   // smoked translucent obsidian glass
            Color.parseColor("#8A101E29"),   // inner cut-glass pod
            Color.parseColor("#BA0A151E"),   // floating glass HUD capsule
            Color.parseColor("#3367E8F9"),
            Color.parseColor("#54D5FFF7"),   // top-lit luminous specular rim
            Color.parseColor("#1A0891B2"),   // cyan horizon under-edge
            Color.parseColor("#1E34D399"),
            Color.parseColor("#CC07121A"),   // floating spatial dock
            Color.parseColor("#F4FBFF"),
            Color.parseColor("#9BB5C6"),
            Color.parseColor("#607C90"),
            Color.parseColor("#10B981"),
            Color.parseColor("#06B6D4"),   // bioluminescent emerald -> cyan
            Color.parseColor("#22D3EE"),
            Color.parseColor("#5EEAD4"),
            Color.parseColor("#52064E3B"),
            Color.parseColor("#7A34D399"),
            Color.parseColor("#3B82F6"),
            Color.parseColor("#521E3A8A"),
            Color.parseColor("#67E8F9"),
            Color.parseColor("#4D083344"),
            Color.parseColor("#7A22D3EE"),
            Color.parseColor("#C4B5FD"),
            Color.parseColor("#522E1065"),
            Color.parseColor("#7AA78BFA"),
            Color.parseColor("#58451A03"),
            Color.parseColor("#FCD34D"),
            Color.parseColor("#88F59E0B"),
            Color.parseColor("#58450A0A"),
            Color.parseColor("#FCA5A5"),
            Color.parseColor("#88EF4444"),
            Color.parseColor("#780C1B26"),
            Color.parseColor("#AD0E2230"),
            Color.parseColor("#4AFFFFFF"),
            Color.parseColor("#F8FDFF"),
            Color.parseColor("#B8040B10"),
            Color.parseColor("#64040C12"),
            Color.parseColor("#1E040C12"),
            Color.parseColor("#5EEAD4"),
            Color.parseColor("#FFFFFF"),
            Color.parseColor("#C6DFEC"),
            Color.parseColor("#3322D3EE")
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

    /**
     * Directional top-lit 2028 cut-glass panel: a 1dp vertical gradient specular rim
     * wrapping a translucent frosted fill with a soft upper glass sheen.
     */
    public static Drawable spatialGlass(Context ctx, int fill, int rimTop, int rimBottom, int sheenTop, int radiusDp) {
        int rad = dp(ctx, radiusDp);
        int bPx = Math.max(1, dp(ctx, 1));

        GradientDrawable rim = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{rimTop, Color.argb(Math.max(16, Color.alpha(rimTop) / 3),
                        Color.red(rimTop), Color.green(rimTop), Color.blue(rimTop)), rimBottom}
        );
        rim.setCornerRadius(rad);

        GradientDrawable body = new GradientDrawable();
        body.setColor(fill);
        body.setCornerRadius(Math.max(0, rad - bPx));

        GradientDrawable sheen = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{sheenTop, Color.TRANSPARENT}
        );
        sheen.setCornerRadius(Math.max(0, rad - bPx));

        LayerDrawable ld = new LayerDrawable(new Drawable[]{rim, body, sheen});
        ld.setLayerInset(1, bPx, bPx, bPx, bPx);
        ld.setLayerInset(2, bPx, bPx, bPx, dp(ctx, Math.max(14, radiusDp)));
        return ld;
    }

    public static Drawable spatialGlassRipple(
            Context ctx, int fill, int rimTop, int rimBottom, int sheenTop, int radiusDp, int rippleColor
    ) {
        Drawable base = spatialGlass(ctx, fill, rimTop, rimBottom, sheenTop, radiusDp);
        GradientDrawable mask = rounded(ctx, Color.WHITE, 0, radiusDp);
        return new RippleDrawable(ColorStateList.valueOf(rippleColor), base, mask);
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
        w.setStatusBarColor(dark ? Color.parseColor("#03070B") : Color.parseColor("#EAF5F2"));
        w.setNavigationBarColor(dark ? Color.parseColor("#03070B") : Color.parseColor("#EAF5F2"));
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
