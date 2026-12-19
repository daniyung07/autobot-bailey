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
    public final int accentContrast;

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
        this(dark, bg, surface, surfaceAlt, headerBg, border, borderTop, borderBottom, specularSheen, dockBg,
                text, muted, hint, green, greenGradEnd, cyan, greenText, greenSoft, greenBorder,
                blue, blueSoft, tealText, tealSoft, tealBorder, violetText, violetSoft, violetBorder,
                amberBg, amberText, amberBorder, redBg, redText, redBorder,
                glassBg, glassBgStrong, glassBorder, glassText, scrimStart, scrimMid, scrimEnd,
                kicker, heroTitle, heroSub, ripple, Color.WHITE);
    }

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
            int ripple, int accentContrast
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
        this.accentContrast = accentContrast;
    }

    public static final ThemePalette LIGHT = new ThemePalette(
            false,
            Color.parseColor("#E7F4F1"),
            Color.parseColor("#78FFFFFF"),   // crisp frosted crystal glass pane (47% alpha)
            Color.parseColor("#57FFFFFF"),   // inner translucent glass pod (34% alpha)
            Color.parseColor("#85F4FCFA"),   // floating glass HUD capsule
            Color.parseColor("#440B3D35"),
            Color.parseColor("#FAFFFFFF"),   // bright sunlit glass top-left rim
            Color.parseColor("#4D0D4A3E"),   // soft refractive bottom-right edge
            Color.parseColor("#66FFFFFF"),   // diagonal crystal reflection sheen
            Color.parseColor("#94F7FCFB"),   // floating spatial dock
            Color.parseColor("#06171B"),
            Color.parseColor("#2A4950"),
            Color.parseColor("#55757C"),
            Color.parseColor("#059669"),
            Color.parseColor("#0891B2"),   // emerald -> cyan optical CTA
            Color.parseColor("#0891B2"),
            Color.parseColor("#047857"),
            Color.parseColor("#8AE3FBF1"),
            Color.parseColor("#85059669"),
            Color.parseColor("#2563EB"),
            Color.parseColor("#99EBF2FE"),
            Color.parseColor("#0E7490"),
            Color.parseColor("#8AE0F7FA"),
            Color.parseColor("#850891B2"),
            Color.parseColor("#6D28D9"),
            Color.parseColor("#99EFE8FF"),
            Color.parseColor("#857C3AED"),
            Color.parseColor("#A8FEF3C7"),
            Color.parseColor("#9A4A0B"),
            Color.parseColor("#99D97706"),
            Color.parseColor("#A8FEE2E2"),
            Color.parseColor("#B91C1C"),
            Color.parseColor("#99DC2626"),
            Color.parseColor("#66FFFFFF"),
            Color.parseColor("#80FFFFFF"),
            Color.parseColor("#E6FFFFFF"),
            Color.parseColor("#06171B"),
            Color.parseColor("#B8F2FAF8"),
            Color.parseColor("#70EEF8F5"),
            Color.parseColor("#24ECF6F2"),
            Color.parseColor("#047857"),
            Color.parseColor("#06171B"),
            Color.parseColor("#23444B"),
            Color.parseColor("#24059669"),
            Color.WHITE
    );

    public static final ThemePalette DARK = new ThemePalette(
            true,
            Color.parseColor("#03070B"),
            Color.parseColor("#61091822"),   // smoked translucent liquid glass (38% alpha)
            Color.parseColor("#4708161F"),   // inner cut-glass pod (28% alpha)
            Color.parseColor("#6B08151F"),   // floating glass HUD capsule
            Color.parseColor("#3D67E8F9"),
            Color.parseColor("#8AE8FFF9"),   // luminous top-left specular glass rim
            Color.parseColor("#3822D3EE"),   // cyan optical under-edge
            Color.parseColor("#38FFFFFF"),   // crisp diagonal glass sheen
            Color.parseColor("#7A07131C"),   // floating spatial dock
            Color.parseColor("#F5FCFF"),
            Color.parseColor("#A9C4D6"),
            Color.parseColor("#6A8A9E"),
            Color.parseColor("#10B981"),
            Color.parseColor("#06B6D4"),   // bioluminescent emerald -> cyan
            Color.parseColor("#22D3EE"),
            Color.parseColor("#5EEAD4"),
            Color.parseColor("#4D064E3B"),
            Color.parseColor("#8C34D399"),
            Color.parseColor("#3B82F6"),
            Color.parseColor("#4D1E3A8A"),
            Color.parseColor("#67E8F9"),
            Color.parseColor("#4D083344"),
            Color.parseColor("#8C22D3EE"),
            Color.parseColor("#C4B5FD"),
            Color.parseColor("#4D2E1065"),
            Color.parseColor("#8CA78BFA"),
            Color.parseColor("#58451A03"),
            Color.parseColor("#FCD34D"),
            Color.parseColor("#88F59E0B"),
            Color.parseColor("#58450A0A"),
            Color.parseColor("#FCA5A5"),
            Color.parseColor("#88EF4444"),
            Color.parseColor("#420B1D29"),
            Color.parseColor("#5C0D2230"),
            Color.parseColor("#6BFFFFFF"),
            Color.parseColor("#F8FDFF"),
            Color.parseColor("#B8040B10"),
            Color.parseColor("#64040C12"),
            Color.parseColor("#1E040C12"),
            Color.parseColor("#5EEAD4"),
            Color.parseColor("#FFFFFF"),
            Color.parseColor("#CBE4F0"),
            Color.parseColor("#3B22D3EE"),
            Color.WHITE
    );

    public static ThemePalette of(boolean dark) {
        return dark ? DARK : LIGHT;
    }

    public static ThemePalette of(boolean dark, String packId) {
        String p = packId == null ? "emerald" : packId.trim().toLowerCase(java.util.Locale.US);
        ThemePalette base = dark ? DARK : LIGHT;
        switch (p) {
            case "sapphire":
                return dark
                        ? withPackAccent(base, "#02050B", "#61061326", "#47061122", "#6B061428", "#7A061322",
                                "#3822D3EE", "#8ADBEAFE", "#38BDF8", "#2563EB", "#22D3EE", "#7DD3FC",
                                "#4D172554", "#8C38BDF8", "#3B38BDF8", Color.parseColor("#031018"))
                        : withPackAccent(base, "#EDF4FC", "#78FFFFFF", "#57FFFFFF", "#85F2F8FE", "#94F5F9FE",
                                "#4D1E40AF", "#FAFFFFFF", "#1D4ED8", "#0284C7", "#0284C7", "#1D4ED8",
                                "#8AE0EEFF", "#852563EB", "#242563EB", Color.WHITE);
            case "sunset":
                return dark
                        ? withPackAccent(base, "#080405", "#611F0D10", "#471A0B0E", "#6B1D0D11", "#7A180A0C",
                                "#38FB7185", "#8AFFEDD5", "#FB923C", "#F43F5E", "#FDBA74", "#FDBA74",
                                "#4D431407", "#8CFB923C", "#3BFB923C", Color.parseColor("#190902"))
                        : withPackAccent(base, "#FBF3EE", "#78FFFFFF", "#57FFFFFF", "#85FEF7F2", "#94FEF8F5",
                                "#4D9A3412", "#FAFFFFFF", "#C2410C", "#E11D48", "#EA580C", "#C2410C",
                                "#8AFFEBDE", "#85EA580C", "#24EA580C", Color.WHITE);
            case "violet":
                return dark
                        ? withPackAccent(base, "#06040D", "#61150E2A", "#47120C24", "#6B140C28", "#7A120A22",
                                "#38A78BFA", "#8AEDE9FE", "#A78BFA", "#38BDF8", "#38BDF8", "#C4B5FD",
                                "#4D2E1065", "#8CA78BFA", "#3BA78BFA", Color.parseColor("#0C071B"))
                        : withPackAccent(base, "#F3F1FB", "#78FFFFFF", "#57FFFFFF", "#85F8F6FE", "#94FAF8FE",
                                "#4D4C1D95", "#FAFFFFFF", "#6D28D9", "#0284C7", "#0284C7", "#6D28D9",
                                "#8AEDE9FE", "#857C3AED", "#247C3AED", Color.WHITE);
            case "titanium":
                return dark
                        ? withPackAccent(base, "#07080A", "#6114171D", "#47101318", "#6B12151B", "#7A0F1217",
                                "#3894A3B8", "#8AF1F5F9", "#E2E8F0", "#94A3B8", "#CBD5E1", "#F1F5F9",
                                "#4D334155", "#8CCBD5E1", "#3B94A3B8", Color.parseColor("#070A0F"))
                        : withPackAccent(base, "#F1F3F5", "#7AFFFFFF", "#5AFFFFFF", "#85F7F8FA", "#94F9FAFB",
                                "#4D334155", "#FAFFFFFF", "#1E293B", "#475569", "#475569", "#1E293B",
                                "#8AE2E8F0", "#85475569", "#24475569", Color.WHITE);
            default:
                return base;
        }
    }

    private static ThemePalette withPackAccent(
            ThemePalette b,
            String bg, String surface, String surfaceAlt, String headerBg, String dockBg,
            String borderBottom, String borderTop,
            String accent, String accentEnd, String cyan, String accentText,
            String accentSoft, String accentBorder, String ripple, int accentContrast
    ) {
        return new ThemePalette(
                b.dark,
                Color.parseColor(bg),
                Color.parseColor(surface),
                Color.parseColor(surfaceAlt),
                Color.parseColor(headerBg),
                b.border,
                Color.parseColor(borderTop),
                Color.parseColor(borderBottom),
                b.specularSheen,
                Color.parseColor(dockBg),
                b.text, b.muted, b.hint,
                Color.parseColor(accent),
                Color.parseColor(accentEnd),
                Color.parseColor(cyan),
                Color.parseColor(accentText),
                Color.parseColor(accentSoft),
                Color.parseColor(accentBorder),
                b.blue, b.blueSoft,
                b.tealText, b.tealSoft, b.tealBorder,
                b.violetText, b.violetSoft, b.violetBorder,
                b.amberBg, b.amberText, b.amberBorder,
                b.redBg, b.redText, b.redBorder,
                b.glassBg, b.glassBgStrong, b.glassBorder, b.glassText,
                b.scrimStart, b.scrimMid, b.scrimEnd,
                Color.parseColor(accentText), b.heroTitle, b.heroSub,
                Color.parseColor(ripple),
                accentContrast
        );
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
     * Directional 2028 liquid cut-glass panel: a 1dp TL_BR specular bevel rim
     * wrapping a high-translucency frosted fill with a diagonal upper-left glass reflection sheen
     * and crisp inner top highlight.
     */
    public static Drawable spatialGlass(Context ctx, int fill, int rimTop, int rimBottom, int sheenTop, int radiusDp) {
        int rad = dp(ctx, radiusDp);
        int bPx = Math.max(1, dp(ctx, 1));

        GradientDrawable rim = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                new int[]{
                        rimTop,
                        Color.argb(Math.max(24, Color.alpha(rimTop) / 3),
                                Color.red(rimTop), Color.green(rimTop), Color.blue(rimTop)),
                        Color.argb(Math.max(14, Color.alpha(rimBottom) / 2),
                                Color.red(rimBottom), Color.green(rimBottom), Color.blue(rimBottom)),
                        rimBottom
                }
        );
        rim.setCornerRadius(rad);

        GradientDrawable body = new GradientDrawable();
        body.setColor(fill);
        body.setCornerRadius(Math.max(0, rad - bPx));

        // Diagonal upper-left light refraction gleam across the glass pane
        GradientDrawable diagSheen = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                new int[]{
                        sheenTop,
                        Color.argb(Math.max(0, Color.alpha(sheenTop) / 4),
                                Color.red(sheenTop), Color.green(sheenTop), Color.blue(sheenTop)),
                        Color.TRANSPARENT,
                        Color.argb(Math.max(8, Color.alpha(rimBottom) / 5),
                                Color.red(rimBottom), Color.green(rimBottom), Color.blue(rimBottom))
                }
        );
        diagSheen.setCornerRadius(Math.max(0, rad - bPx));

        // Subtle crisp inner upper-edge highlight simulating curved glass lip
        GradientDrawable topLip = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{Color.argb(Math.min(180, Color.alpha(sheenTop) + 28), 255, 255, 255), Color.TRANSPARENT}
        );
        topLip.setCornerRadius(Math.max(0, rad - bPx));

        LayerDrawable ld = new LayerDrawable(new Drawable[]{rim, body, diagSheen, topLip});
        ld.setLayerInset(1, bPx, bPx, bPx, bPx);
        ld.setLayerInset(2, bPx, bPx, bPx, bPx);
        ld.setLayerInset(3, bPx * 2, bPx, bPx * 2, Math.max(dp(ctx, 18), dp(ctx, radiusDp)));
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
        applySystemBars(activity, dark, "emerald");
    }

    @SuppressWarnings("deprecation")
    public static void applySystemBars(Activity activity, boolean dark, String packId) {
        if (activity == null) return;
        ThemePalette p = of(dark, packId);
        Window w = activity.getWindow();
        if (w == null) return;
        w.setStatusBarColor(p.bg);
        w.setNavigationBarColor(p.bg);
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
