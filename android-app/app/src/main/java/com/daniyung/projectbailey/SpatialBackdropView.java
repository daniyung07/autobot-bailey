package com.daniyung.projectbailey;

import android.animation.ValueAnimator;
import android.content.Context;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.view.View;
import android.view.animation.DecelerateInterpolator;
import android.view.animation.LinearInterpolator;
import android.widget.FrameLayout;
import android.widget.ImageView;

/**
 * Full-screen 2028 Nano Banana 2.5D Spatial Parallax Backdrop.
 * Renders 3 true alpha-separated depth planes (bg, mid glass ribbons, fg optics)
 * for BOTH Dark Obsidian Nocturne and Light Spatial Daylight, driven continuously
 * by scroll offset, device tilt sensor, and a gentle ambient breathing drift.
 */
public class SpatialBackdropView extends FrameLayout {

    private final FrameLayout lightStack;
    private final FrameLayout darkStack;
    private final ImageView lightBg, lightMid, lightFg;
    private final ImageView darkBg, darkMid, darkFg;
    private final View atmosphereTint;

    private float lastScrollNorm = 0f;
    private float lastTiltX = 0f;
    private float lastTiltY = 0f;
    private float ambientPhase = 0f;
    private ValueAnimator driftAnimator;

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

    public void setDarkTheme(boolean dark, boolean animate) {
        setBackgroundColor(dark ? Color.parseColor("#03070B") : Color.parseColor("#ECF6F3"));

        // Subtle vertical vignette anchors the floating top HUD and bottom dock while keeping glass ribbons electric
        GradientDrawable veil = new GradientDrawable(
                GradientDrawable.Orientation.TOP_BOTTOM,
                dark
                        ? new int[]{Color.parseColor("#3803070B"), Color.parseColor("#1803070B"), Color.parseColor("#4403070B")}
                        : new int[]{Color.parseColor("#30F4FBF8"), Color.parseColor("#0CF4FBF8"), Color.parseColor("#3CEEF7F4")}
        );
        atmosphereTint.setBackground(veil);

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
    }

    public void startAmbientDrift() {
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
        float density = getResources().getDisplayMetrics().density;
        float maxX = 24f * density;
        float maxY = 30f * density;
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
