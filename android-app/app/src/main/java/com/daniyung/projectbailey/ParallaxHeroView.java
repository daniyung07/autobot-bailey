package com.daniyung.projectbailey;

import android.content.Context;
import android.graphics.Color;
import android.graphics.Outline;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.view.ViewOutlineProvider;
import android.view.animation.DecelerateInterpolator;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;

/**
 * Native Android 2.5D Multi-Plane Nano Banana Parallax Hero with seamless Light/Dark crossfade,
 * atmospheric diagonal glass scrim, and top specular rim highlight.
 */
public class ParallaxHeroView extends FrameLayout {

    private final FrameLayout lightStack;
    private final FrameLayout darkStack;
    private final ImageView lightBg, lightMid, lightFg;
    private final ImageView darkBg, darkMid, darkFg;
    private final View scrimView;
    private final View specularLine;
    private final LinearLayout contentContainer;
    private final int cornerRadiusPx;
    private final int minHeightPx;

    public ParallaxHeroView(Context context, int paddingDp, int cornerRadiusDp) {
        super(context);
        this.cornerRadiusPx = ThemePalette.dp(context, cornerRadiusDp);
        this.minHeightPx = ThemePalette.dp(context, 122);

        setClipToOutline(true);
        setElevation(ThemePalette.dp(context, 4));
        setOutlineProvider(new ViewOutlineProvider() {
            @Override
            public void getOutline(View view, Outline outline) {
                outline.setRoundRect(0, 0, view.getWidth(), view.getHeight(), cornerRadiusPx);
            }
        });

        lightStack = new FrameLayout(context);
        lightBg = makeLayer(context, R.drawable.parallax_light_bg, 0.99f);
        lightMid = makeLayer(context, R.drawable.parallax_light_mid, 0.94f);
        lightFg = makeLayer(context, R.drawable.parallax_light_fg, 0.84f);
        lightStack.addView(lightBg);
        lightStack.addView(lightMid);
        lightStack.addView(lightFg);
        addView(lightStack, matchParent());

        darkStack = new FrameLayout(context);
        darkBg = makeLayer(context, R.drawable.parallax_dark_bg, 0.99f);
        darkMid = makeLayer(context, R.drawable.parallax_dark_mid, 0.94f);
        darkFg = makeLayer(context, R.drawable.parallax_dark_fg, 0.84f);
        darkStack.addView(darkBg);
        darkStack.addView(darkMid);
        darkStack.addView(darkFg);
        addView(darkStack, matchParent());

        scrimView = new View(context);
        addView(scrimView, matchParent());

        specularLine = new View(context);
        FrameLayout.LayoutParams specLp = new FrameLayout.LayoutParams(
                LayoutParams.MATCH_PARENT, ThemePalette.dp(context, 1), Gravity.TOP);
        addView(specularLine, specLp);

        contentContainer = new LinearLayout(context);
        contentContainer.setOrientation(LinearLayout.VERTICAL);
        int pad = ThemePalette.dp(context, paddingDp);
        contentContainer.setPadding(pad, pad, pad, pad);
        addView(contentContainer, new FrameLayout.LayoutParams(
                LayoutParams.MATCH_PARENT, LayoutParams.WRAP_CONTENT));
    }

    @Override
    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {
        int widthSize = MeasureSpec.getSize(widthMeasureSpec);
        int widthMode = MeasureSpec.getMode(widthMeasureSpec);
        int contentWidthSpec = MeasureSpec.makeMeasureSpec(
                Math.max(0, widthSize - getPaddingLeft() - getPaddingRight()),
                widthMode == MeasureSpec.UNSPECIFIED ? MeasureSpec.UNSPECIFIED : MeasureSpec.EXACTLY
        );
        int contentHeightSpec = MeasureSpec.makeMeasureSpec(0, MeasureSpec.UNSPECIFIED);
        contentContainer.measure(contentWidthSpec, contentHeightSpec);

        int desiredW = widthMode == MeasureSpec.EXACTLY
                ? widthSize
                : Math.max(widthSize, contentContainer.getMeasuredWidth() + getPaddingLeft() + getPaddingRight());
        int desiredH = Math.max(
                minHeightPx,
                contentContainer.getMeasuredHeight() + getPaddingTop() + getPaddingBottom()
        );
        if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.EXACTLY) {
            desiredH = MeasureSpec.getSize(heightMeasureSpec);
        }

        int exactW = MeasureSpec.makeMeasureSpec(desiredW, MeasureSpec.EXACTLY);
        int exactH = MeasureSpec.makeMeasureSpec(desiredH, MeasureSpec.EXACTLY);
        lightStack.measure(exactW, exactH);
        darkStack.measure(exactW, exactH);
        scrimView.measure(exactW, exactH);
        specularLine.measure(exactW, MeasureSpec.makeMeasureSpec(ThemePalette.dp(getContext(), 1), MeasureSpec.EXACTLY));
        contentContainer.measure(exactW, MeasureSpec.makeMeasureSpec(desiredH, MeasureSpec.AT_MOST));
        setMeasuredDimension(desiredW, desiredH);
    }

    private LayoutParams matchParent() {
        return new LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT);
    }

    private ImageView makeLayer(Context ctx, int resId, float alpha) {
        ImageView iv = new ImageView(ctx);
        iv.setImageResource(resId);
        iv.setScaleType(ImageView.ScaleType.CENTER_CROP);
        iv.setAlpha(alpha);
        iv.setScaleX(1.18f);
        iv.setScaleY(1.24f);
        iv.setLayoutParams(matchParent());
        return iv;
    }

    public LinearLayout getContentContainer() {
        return contentContainer;
    }

    public void setDarkTheme(boolean dark, boolean animate) {
        ThemePalette p = ThemePalette.of(dark);
        setBackground(ThemePalette.rounded(getContext(), dark ? 0xFF060D11 : 0xFFE6EFEA, p.border, 20));

        // Diagonal atmospheric veil lets the Nano Banana 2.5D art breathe while keeping sharp text contrast
        GradientDrawable scrim = new GradientDrawable(
                GradientDrawable.Orientation.TL_BR,
                new int[]{p.scrimStart, p.scrimMid, p.scrimEnd}
        );
        scrim.setCornerRadius(cornerRadiusPx);
        scrimView.setBackground(scrim);

        GradientDrawable spec = new GradientDrawable(
                GradientDrawable.Orientation.LEFT_RIGHT,
                new int[]{
                        Color.TRANSPARENT,
                        dark ? Color.parseColor("#5534D399") : Color.parseColor("#99FFFFFF"),
                        Color.TRANSPARENT
                }
        );
        specularLine.setBackground(spec);

        float targetDark = dark ? 1f : 0f;
        float targetLight = dark ? 0f : 1f;
        if (animate) {
            DecelerateInterpolator interp = new DecelerateInterpolator();
            darkStack.animate().alpha(targetDark).scaleX(dark ? 1f : 1.04f).scaleY(dark ? 1f : 1.04f)
                    .setDuration(420).setInterpolator(interp).start();
            lightStack.animate().alpha(targetLight).scaleX(dark ? 1.04f : 1f).scaleY(dark ? 1.04f : 1f)
                    .setDuration(420).setInterpolator(interp).start();
        } else {
            darkStack.setAlpha(targetDark);
            darkStack.setScaleX(1f);
            darkStack.setScaleY(1f);
            lightStack.setAlpha(targetLight);
            lightStack.setScaleX(1f);
            lightStack.setScaleY(1f);
        }
    }

    /**
     * Drives 2.5D multi-plane motion from scroll offset (-1..1) and device tilt (-1..1).
     */
    public void updateMotion(float scrollNorm, float tiltX, float tiltY) {
        float density = getResources().getDisplayMetrics().density;
        float maxX = 16f * density;
        float maxY = 18f * density;

        applyDepth(lightBg, darkBg, 0.16f, scrollNorm, tiltX, tiltY, maxX, maxY);
        applyDepth(lightMid, darkMid, 0.36f, scrollNorm, tiltX, tiltY, maxX, maxY);
        applyDepth(lightFg, darkFg, 0.58f, scrollNorm, tiltX, tiltY, maxX, maxY);
    }

    private void applyDepth(
            ImageView lightIv, ImageView darkIv, float depth,
            float scrollNorm, float tiltX, float tiltY, float maxX, float maxY
    ) {
        float tx = clamp(tiltX * depth * maxX * 1.45f, -maxX, maxX);
        float ty = clamp((scrollNorm * depth * maxY * 1.35f) + (tiltY * depth * maxY * 0.9f), -maxY, maxY);
        darkIv.setTranslationX(tx);
        darkIv.setTranslationY(ty);
        lightIv.setTranslationX(tx);
        lightIv.setTranslationY(ty);
    }

    private float clamp(float v, float min, float max) {
        return Math.max(min, Math.min(max, v));
    }
}
