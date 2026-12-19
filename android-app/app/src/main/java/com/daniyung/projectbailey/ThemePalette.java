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
            Color.parseColor("#040A09"),
            Color.parseColor("#8F081613"),   // smoked obsidian-jade glass (56% alpha)
            Color.parseColor("#750B1C18"),   // inner cut-glass pod (46% alpha)
            Color.parseColor("#AD050E0D"),   // floating glass HUD capsule
            Color.parseColor("#246EE7B7"),   // soft cohesive hairline border
            Color.parseColor("#38D1FAE5"),   // subtle sunlit hairline top rim
            Color.parseColor("#2410B981"),   // quiet jade under-edge
            Color.parseColor("#18FFFFFF"),   // restrained diagonal glass sheen
            Color.parseColor("#B5050F0D"),   // floating spatial dock
            Color.parseColor("#EFFDF9"),
            Color.parseColor("#9BC0B6"),
            Color.parseColor("#668A81"),
            Color.parseColor("#34D399"),
            Color.parseColor("#14B8A6"),   // emerald -> sea-teal
            Color.parseColor("#2DD4BF"),
            Color.parseColor("#6EE7B7"),
            Color.parseColor("#38064E3B"),
            Color.parseColor("#6134D399"),
            Color.parseColor("#2DD4BF"),
            Color.parseColor("#380B3A35"),
            Color.parseColor("#5EEAD4"),
            Color.parseColor("#38083330"),
            Color.parseColor("#592DD4BF"),
            Color.parseColor("#A7F3D0"),
            Color.parseColor("#33064E3B"),
            Color.parseColor("#526EE7B7"),
            Color.parseColor("#3B451A03"),
            Color.parseColor("#FCD34D"),
            Color.parseColor("#66F59E0B"),
            Color.parseColor("#47450A0A"),
            Color.parseColor("#FCA5A5"),
            Color.parseColor("#6BEF4444"),
            Color.parseColor("#6E091A16"),
            Color.parseColor("#8A0B201B"),
            Color.parseColor("#33D1FAE5"),
            Color.parseColor("#EFFDF9"),
            Color.parseColor("#C7040A09"),
            Color.parseColor("#7A040A09"),
            Color.parseColor("#2E040A09"),
            Color.parseColor("#6EE7B7"),
            Color.parseColor("#F4FFFC"),
            Color.parseColor("#B5D8CF"),
            Color.parseColor("#3334D399"),
            Color.parseColor("#031510")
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
                        ? darkPack("#030712", "#94091122", "#750C172D", "#B5040A16", "#BA040B18",
                                "#2493C5FD", "#38DBEAFE", "#2438BDF8",
                                "#F0F7FF", "#9DB5D4", "#637FA3",
                                "#38BDF8", "#2563EB", "#7DD3FC", "#38172554", "#6138BDF8",
                                "#60A5FA", "#38172B57",
                                "#93C5FD", "#33172A4D", "#5460A5FA",
                                "#A5B4FC", "#331E1B4B", "#52818CF8",
                                "#700A1428", "#8C0C1A33", "#B5D0F2",
                                "#3338BDF8", "#031018")
                        : withPackAccent(base, "#EDF4FC", "#78FFFFFF", "#57FFFFFF", "#85F2F8FE", "#94F5F9FE",
                                "#4D1E40AF", "#FAFFFFFF", "#1D4ED8", "#0284C7", "#0284C7", "#1D4ED8",
                                "#8AE0EEFF", "#852563EB", "#242563EB", Color.WHITE);
            case "sunset":
                return dark
                        ? darkPack("#0B0706", "#9E160F0D", "#781C1310", "#B80D0908", "#BD0C0807",
                                "#24FDBA74", "#36FFEDD5", "#29FB923C",
                                "#FFF8F3", "#C9B0A1", "#8C7263",
                                "#FB923C", "#F59E0B", "#FDBA74", "#38431407", "#61FB923C",
                                "#FBBF24", "#38451A03",
                                "#FDBA74", "#333A1908", "#54F59E0B",
                                "#FDA4AF", "#333B101B", "#52FB7185",
                                "#751C1310", "#91221713", "#E3C8B8",
                                "#33FB923C", "#190902")
                        : withPackAccent(base, "#FBF3EE", "#78FFFFFF", "#57FFFFFF", "#85FEF7F2", "#94FEF8F5",
                                "#4D9A3412", "#FAFFFFFF", "#C2410C", "#E11D48", "#EA580C", "#C2410C",
                                "#8AFFEBDE", "#85EA580C", "#24EA580C", Color.WHITE);
            case "violet":
                return dark
                        ? darkPack("#07050F", "#99120D21", "#7817112A", "#B80A0714", "#BD090613",
                                "#24C4B5FD", "#36EDE9FE", "#29A78BFA",
                                "#F6F3FF", "#B6A9D6", "#7E70A0",
                                "#A78BFA", "#7C3AED", "#C4B5FD", "#382E1065", "#61A78BFA",
                                "#C084FC", "#383B0764",
                                "#D8B4FE", "#332E1065", "#54C084FC",
                                "#A5B4FC", "#331E1B4B", "#52818CF8",
                                "#73140E26", "#8F1A1230", "#CFC3EC",
                                "#33A78BFA", "#0C071B")
                        : withPackAccent(base, "#F3F1FB", "#78FFFFFF", "#57FFFFFF", "#85F8F6FE", "#94FAF8FE",
                                "#4D4C1D95", "#FAFFFFFF", "#6D28D9", "#0284C7", "#0284C7", "#6D28D9",
                                "#8AEDE9FE", "#857C3AED", "#247C3AED", Color.WHITE);
            case "titanium":
                return dark
                        ? darkPack("#090A0C", "#9E13151A", "#78191C22", "#B80B0C0F", "#BD0A0B0E",
                                "#21E2E8F0", "#36F1F5F9", "#2194A3B8",
                                "#F5F7FA", "#A8B0BC", "#727B88",
                                "#E2E8F0", "#94A3B8", "#F1F5F9", "#2E334155", "#52CBD5E1",
                                "#CBD5E1", "#2E1E293B",
                                "#CBD5E1", "#2B1E232B", "#4794A3B8",
                                "#E2E8F0", "#2B252A33", "#47CBD5E1",
                                "#7316181E", "#8F1D2027", "#CBD2DC",
                                "#2ECBD5E1", "#090B0F")
                        : withPackAccent(base, "#F1F3F5", "#7AFFFFFF", "#5AFFFFFF", "#85F7F8FA", "#94F9FAFB",
                                "#4D334155", "#FAFFFFFF", "#1E293B", "#475569", "#475569", "#1E293B",
                                "#8AE2E8F0", "#85475569", "#24475569", Color.WHITE);
            default:
                return base;
        }
    }

    private static ThemePalette darkPack(
            String bg, String surface, String surfaceAlt, String headerBg, String dockBg,
            String border, String borderTop, String borderBottom,
            String text, String muted, String hint,
            String accent, String accentEnd, String accentText, String accentSoft, String accentBorder,
            String sec, String secSoft,
            String tertA, String tertASoft, String tertABorder,
            String tertB, String tertBSoft, String tertBBorder,
            String glassBg, String glassBgStrong, String heroSub,
            String ripple, String accentContrast
    ) {
        int bgC = Color.parseColor(bg);
        int r = Color.red(bgC), g = Color.green(bgC), bl = Color.blue(bgC);
        return new ThemePalette(
                true,
                bgC,
                Color.parseColor(surface),
                Color.parseColor(surfaceAlt),
                Color.parseColor(headerBg),
                Color.parseColor(border),
                Color.parseColor(borderTop),
                Color.parseColor(borderBottom),
                Color.parseColor("#18FFFFFF"),
                Color.parseColor(dockBg),
                Color.parseColor(text), Color.parseColor(muted), Color.parseColor(hint),
                Color.parseColor(accent),
                Color.parseColor(accentEnd),
                Color.parseColor(sec),
                Color.parseColor(accentText),
                Color.parseColor(accentSoft),
                Color.parseColor(accentBorder),
                Color.parseColor(sec), Color.parseColor(secSoft),
                Color.parseColor(tertA), Color.parseColor(tertASoft), Color.parseColor(tertABorder),
                Color.parseColor(tertB), Color.parseColor(tertBSoft), Color.parseColor(tertBBorder),
                Color.parseColor("#3B451A03"), Color.parseColor("#FCD34D"), Color.parseColor("#66F59E0B"),
                Color.parseColor("#47450A0A"), Color.parseColor("#FCA5A5"), Color.parseColor("#6BEF4444"),
                Color.parseColor(glassBg), Color.parseColor(glassBgStrong), Color.parseColor(borderTop), Color.parseColor(text),
                Color.argb(199, r, g, bl), Color.argb(122, r, g, bl), Color.argb(46, r, g, bl),
                Color.parseColor(accentText), Color.parseColor(text), Color.parseColor(heroSub),
                Color.parseColor(ripple),
                Color.parseColor(accentContrast)
        );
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
