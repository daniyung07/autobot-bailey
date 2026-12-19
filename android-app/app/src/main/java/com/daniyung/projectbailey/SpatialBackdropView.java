package com.daniyung.projectbailey;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Color;
import android.graphics.ColorMatrix;
import android.graphics.ColorMatrixColorFilter;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.LinearInterpolator;
import android.widget.FrameLayout;
import android.widget.ImageView;

/**
 * Full-screen 2028 Nano Banana 2.5D Spatial Parallax Backdrop.
 * Renders 3 true alpha-separated depth planes (bg, mid glass ribbons, fg optics)
 * for BOTH Dark Obsidian Nocturne and Light Spatial Daylight across all 5 bundled packs,
 * plus motion intensity, living bot-state aura, and top-rim alert pulse glow.
 */
public class SpatialBackdropView extends FrameLayout {

    private final FrameLayout lightStack;
    private final FrameLayout darkStack;
    private final ImageView lightBg, lightMid, lightFg;
    private final ImageView darkBg, darkMid, darkFg;
    private final View atmosphereTint;
    private final View alertPulseView;

    private String currentPack = "emerald";
    private String motionMode = "subtle";
    private String botAura = "active";
    private boolean currentDark = true;
    private float lastScrollNorm = 0f;
    private float lastTiltX = 0f;
    private float lastTiltY = 0f;
    private float ambientPhase = 0f;
    private ValueAnimator driftAnimator;
    private ValueAnimator pulseAnimator;

    public SpatialBackdropView(Context context) {
        super(context);

        lightStack = new FrameLayout(context);
        lightBg = makeLayer(context, R.drawable.parallax_light_bg, 1.0f, 1.12f, 1.14f);
        lightMid = makeLayer(context, R.drawable.parallax_light_mid, 0.94f, 1.18f, 1.22f);
        lightFg = makeLayer(context, R.drawable.parallax_light_fg, 0.88f, 1.24f, 1.28f);
        lightStack.addView(lightBg);
        lightStack.addView(lightMid);
        lightStack.addView(lightFg);
        addView(lightStack, matchParent());

        darkStack = new FrameLayout(context);
        darkBg = makeLayer(context, R.drawable.parallax_dark_bg, 1.0f, 1.12f, 1.14f);
        darkMid = makeLayer(context, R.drawable.parallax_dark_mid, 0.95f, 1.18f, 1.22f);
        darkFg = makeLayer(context, R.drawable.parallax_dark_fg, 0.90f, 1.24f, 1.28f);
        darkStack.addView(darkBg);
        darkStack.addView(darkMid);
        darkStack.addView(darkFg);
        addView(darkStack, matchParent());

        atmosphereTint = new View(context);
        addView(atmosphereTint, matchParent());

        alertPulseView = new View(context);
        alertPulseView.setAlpha(0f);
        FrameLayout.LayoutParams pulseLp = new FrameLayout.LayoutParams(
                LayoutParams.MATCH_PARENT, ThemePalette.dp(context, 180), Gravity.TOP);
        addView(alertPulseView, pulseLp);
    }

    private LayoutParams matchParent() {
        return new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT);
    }

    private ImageView makeLayer(Context ctx, int resId, float alpha, float sx, float sy) {
        ImageView iv = new ImageView(ctx);
        iv.setImageResource(resId);
        iv.setScaleType(ImageView.ScaleType.CENTER_CROP);
        iv.setAlpha(alpha);
        iv.setScaleX(sx);
        iv.setScaleY(sy);
        iv.setLayoutParams(matchParent());
        return iv;
    }

    private int[] drawablesForPack(String packId) {
        String p = packId == null ? "emerald" : packId.trim().toLowerCase(java.util.Locale.US);
        switch (p) {
            case "sapphire":
                return new int[]{
                        R.drawable.parallax_sapphire_light_bg, R.drawable.parallax_sapphire_light_mid, R.drawable.parallax_sapphire_light_fg,
                        R.drawable.parallax_sapphire_dark_bg, R.drawable.parallax_sapphire_dark_mid, R.drawable.parallax_sapphire_dark_fg
                };
            case "sunset":
                return new int[]{
                        R.drawable.parallax_sunset_light_bg, R.drawable.parallax_sunset_light_mid, R.drawable.parallax_sunset_light_fg,
                        R.drawable.parallax_sunset_dark_bg, R.drawable.parallax_sunset_dark_mid, R.drawable.parallax_sunset_dark_fg
                };
            case "violet":
                return new int[]{
                        R.drawable.parallax_violet_light_bg, R.drawable.parallax_violet_light_mid, R.drawable.parallax_violet_light_fg,
                        R.drawable.parallax_violet_dark_bg, R.drawable.parallax_violet_dark_mid, R.drawable.parallax_violet_dark_fg
                };
            case "titanium":
                return new int[]{
                        R.drawable.parallax_titanium_light_bg, R.drawable.parallax_titanium_light_mid, R.drawable.parallax_titanium_light_fg,
                        R.drawable.parallax_titanium_dark_bg, R.drawable.parallax_titanium_dark_mid, R.drawable.parallax_titanium_dark_fg
                };
            default:
                return new int[]{
                        R.drawable.parallax_light_bg, R.drawable.parallax_light_mid, R.drawable.parallax_light_fg,
                        R.drawable.parallax_dark_bg, R.drawable.parallax_dark_mid, R.drawable.parallax_dark_fg
                };
        }
    }

    public void setPack(String packId, boolean dark, boolean animate) {
        String next = (packId == null || packId.trim().isEmpty()) ? "emerald" : packId.trim().toLowerCase(java.util.Locale.US);
        boolean changed = !next.equals(currentPack);
        currentPack = next;
        currentDark = dark;
        if (changed) {
            int[] res = drawablesForPack(next);
            lightBg.setImageResource(res[0]);
            lightMid.setImageResource(res[1]);
            lightFg.setImageResource(res[2]);
            darkBg.setImageResource(res[3]);
            darkMid.setImageResource(res[4]);
            darkFg.setImageResource(res[5]);
        }
        setDarkTheme(dark, animate);
    }

    public void setDarkTheme(boolean dark, boolean animate) {
        currentDark = dark;
        ThemePalette p = ThemePalette.of(dark, currentPack);
        setBackgroundColor(p.bg);

        int bgColor = p.bg;
        int r = Color.red(bgColor), g = Color.green(bgColor), b = Color.blue(bgColor);
        GradientDrawable veil = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                dark
                        ? new int[]{Color.argb(56, r, g, b), Color.argb(24, r, g, b), Color.argb(68, r, g, b)}
                        : new int[]{Color.argb(48, r, g, b), Color.argb(14, r, g, b), Color.argb(60, r, g, b)}
        );
        atmosphereTint.setBackground(veil);

        GradientDrawable pulseGrad = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                new int[]{Color.argb(120, Color.red(p.green), Color.green(p.green), Color.blue(p.green)), Color.TRANSPARENT}
        );
        alertPulseView.setBackground(pulseGrad);

        float targetDark = dark ? 1f : 0f;
        float targetLight = dark ? 0f : 1f;
        if (animate) {
            DecelerateInterpolator interp = new DecelerateInterpolator();
            darkStack.animate().alpha(targetDark).scaleX(dark ? 1f : 1.05f).scaleY(dark ? 1f : 1.05f)
                    .setDuration(460).setInterpolator(interp).start();
            lightStack.animate().alpha(targetLight).scaleX(dark ? 1.05f : 1f).scaleY(dark ? 1.05f : 1f)
                    .setDuration(460).setInterpolator(interp).start();
        } else {
            darkStack.setAlpha(targetDark);
            darkStack.setScaleX(1f);
            darkStack.setScaleY(1f);
            lightStack.setAlpha(targetLight);
            lightStack.setScaleX(1f);
            lightStack.setScaleY(1f);
        }
        applyAuraFilter();
    }

    public void setMotionMode(String mode) {
        String clean = ("off".equalsIgnoreCase(mode) || "vivid".equalsIgnoreCase(mode))
                ? mode.toLowerCase(java.util.Locale.US)
                : "subtle";
        this.motionMode = clean;
        if ("off".equals(clean)) {
            stopAmbientDrift();
            ambientPhase = 0f;
        } else {
            startAmbientDrift();
        }
        applyTransforms();
    }

    public void setBotAura(String state) {
        String clean = ("paused".equalsIgnoreCase(state) || "offline".equalsIgnoreCase(state))
                ? state.toLowerCase(java.util.Locale.US)
                : "active";
        this.botAura = clean;
        applyAuraFilter();
    }

    private void applyAuraFilter() {
        ColorMatrixColorFilter filter = null;
        if ("paused".equals(botAura)) {
            ColorMatrix cm = new ColorMatrix();
            cm.setSaturation(0.55f);
            filter = new ColorMatrixColorFilter(cm);
        } else if ("offline".equals(botAura)) {
            ColorMatrix cm = new ColorMatrix();
            cm.setSaturation(0.35f);
            filter = new ColorMatrixColorFilter(cm);
        }
        lightBg.setColorFilter(filter);
        lightMid.setColorFilter(filter);
        darkBg.setColorFilter(filter);
        darkMid.setColorFilter(filter);
    }

    public void pulseAlertAura() {
        if (pulseAnimator != null) {
            pulseAnimator.cancel();
        }
        pulseAnimator = ValueAnimator.ofFloat(0f, 0.85f, 0.25f, 0.7f, 0f);
        pulseAnimator.setDuration(2400L);
        pulseAnimator.setInterpolator(new DecelerateInterpolator());
        pulseAnimator.addUpdateListener(a -> alertPulseView.setAlpha((Float) a.getAnimatedValue()));
        pulseAnimator.start();
    }

    public void startAmbientDrift() {
        if ("off".equals(motionMode)) return;
        if (driftAnimator != null && driftAnimator.isRunning()) return;
        driftAnimator = ValueAnimator.ofFloat(0f, (float) (Math.PI * 2.0));
        driftAnimator.setDuration(14000L);
        driftAnimator.setRepeatCount(ValueAnimator.INFINITE);
        driftAnimator.setInterpolator(new LinearInterpolator());
        driftAnimator.addUpdateListener(anim -> {
            ambientPhase = (Float) anim.getAnimatedValue();
            applyTransforms();
        });
        driftAnimator.start();
    }

    public void stopAmbientDrift() {
        if (driftAnimator != null) {
            driftAnimator.cancel();
            driftAnimator = null;
        }
    }

    public void updateMotion(float scrollNorm, float tiltX, float tiltY) {
        this.lastScrollNorm = clamp(scrollNorm, -1.2f, 1.2f);
        this.lastTiltX = clamp(tiltX, -1.0f, 1.0f);
        this.lastTiltY = clamp(tiltY, -1.0f, 1.0f);
        applyTransforms();
    }

    private void applyTransforms() {
        float gain = "off".equals(motionMode) ? 0f : ("vivid".equals(motionMode) ? 1.45f : 0.85f);
        if (gain == 0f) {
            darkBg.setTranslationX(0f); darkBg.setTranslationY(0f);
            darkMid.setTranslationX(0f); darkMid.setTranslationY(0f);
            darkFg.setTranslationX(0f); darkFg.setTranslationY(0f);
            lightBg.setTranslationX(0f); lightBg.setTranslationY(0f);
            lightMid.setTranslationX(0f); lightMid.setTranslationY(0f);
            lightFg.setTranslationX(0f); lightFg.setTranslationY(0f);
            return;
        }
        float density = getResources().getDisplayMetrics().density;
        float maxX = 24f * density * gain;
        float maxY = 30f * density * gain;
        float driftX = (float) Math.sin(ambientPhase) * 0.22f;
        float driftY = (float) Math.cos(ambientPhase * 0.7f) * 0.16f;

        applyDepth(lightBg, darkBg, 0.20f, lastScrollNorm, lastTiltX + driftX * 0.5f, lastTiltY + driftY * 0.5f, maxX, maxY);
        applyDepth(lightMid, darkMid, 0.52f, lastScrollNorm, lastTiltX + driftX, lastTiltY + driftY, maxX, maxY);
        applyDepth(lightFg, darkFg, 0.90f, lastScrollNorm, lastTiltX + driftX * 1.4f, lastTiltY + driftY * 1.4f, maxX, maxY);
    }

    private void applyDepth(
            ImageView lightIv, ImageView darkIv, float depth,
            float scrollNorm, float tiltX, float tiltY, float maxX, float maxY
    ) {
        float tx = clamp(tiltX * depth * maxX * 1.15f, -maxX, maxX);
        float ty = clamp((-scrollNorm * depth * maxY * 1.15f) + (tiltY * depth * maxY * 0.75f), -maxY, maxY);
        darkIv.setTranslationX(tx);
        darkIv.setTranslationY(ty);
        lightIv.setTranslationX(tx);
        lightIv.setTranslationY(ty);
    }

    private float clamp(float v, float min, float max) {
        return Math.max(min, Math.min(max, v));
    }
}
