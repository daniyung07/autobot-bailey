package com.daniyung.projectbailey;

import android.content.Context;
import android.graphics.Canvas;
import android.graphics.ColorFilter;
import android.graphics.Paint;
import android.graphics.Path;
import android.graphics.PixelFormat;
import android.graphics.Rect;
import android.graphics.RectF;
import android.graphics.drawable.Drawable;
import android.widget.ImageView;

/**
 * Crisp pure-Android Canvas vector icon engine (24x24 Lucide-style stroke grid)
 * with zero external dependencies and instant Light/Dark theme recoloring.
 */
public final class UdoIcons {

    public enum Icon {
        HUB,
        DASHBOARD,
        SETTINGS,
        MONITOR,
        INBOX,
        STATUSES,
        ALERTS,
        CONTACTS,
        GPS,
        HOME,
        PIN,
        BRAIN,
        PAUSE,
        PLAY,
        SUN,
        MOON,
        SHIELD,
        REFRESH,
        TRASH,
        CHEVRON,
        SEND,
        CHECK,
        WARN,
        KEY,
        EYE,
        LINK
    }

    private UdoIcons() {}

    public static Drawable of(Context ctx, Icon icon, int sizeDp, int color) {
        return new VectorIconDrawable(ctx, icon, sizeDp, color);
    }

    public static ImageView makeIconView(Context ctx, Icon icon, int sizeDp, int color) {
        ImageView iv = new ImageView(ctx);
        iv.setScaleType(ImageView.ScaleType.CENTER_INSIDE);
        iv.setImageDrawable(of(ctx, icon, sizeDp, color));
        return iv;
    }

    private static final class VectorIconDrawable extends Drawable {
        private final Icon icon;
        private final int sizePx;
        private final Paint strokePaint;
        private final Paint fillPaint;
        private final Path path = new Path();
        private final RectF oval = new RectF();

        VectorIconDrawable(Context ctx, Icon icon, int sizeDp, int color) {
            this.icon = icon;
            this.sizePx = ThemePalette.dp(ctx, sizeDp);

            strokePaint = new Paint(Paint.ANTI_ALIAS_FLAG);
            strokePaint.setStyle(Paint.Style.STROKE);
            strokePaint.setStrokeCap(Paint.Cap.ROUND);
            strokePaint.setStrokeJoin(Paint.Join.ROUND);
            strokePaint.setColor(color);

            fillPaint = new Paint(Paint.ANTI_ALIAS_FLAG);
            fillPaint.setStyle(Paint.Style.FILL);
            fillPaint.setColor(color);
        }

        @Override
        public int getIntrinsicWidth() {
            return sizePx;
        }

        @Override
        public int getIntrinsicHeight() {
            return sizePx;
        }

        @Override
        public void draw(Canvas canvas) {
            Rect b = getBounds();
            float w = b.width() > 0 ? b.width() : sizePx;
            float h = b.height() > 0 ? b.height() : sizePx;
            float s = Math.min(w, h) / 24f;
            float ox = b.left + (w - 24f * s) * 0.5f;
            float oy = b.top + (h - 24f * s) * 0.5f;

            strokePaint.setStrokeWidth(Math.max(1.5f, 1.95f * s));
            path.reset();

            canvas.save();
            canvas.translate(ox, oy);

            switch (icon) {
                case HUB: {
                    // 4-tile command grid
                    drawRoundBox(canvas, 3.5f, 3.5f, 10.5f, 10.5f, 2.2f, s);
                    drawRoundBox(canvas, 13.5f, 3.5f, 20.5f, 10.5f, 2.2f, s);
                    drawRoundBox(canvas, 3.5f, 13.5f, 10.5f, 20.5f, 2.2f, s);
                    drawRoundBox(canvas, 13.5f, 13.5f, 20.5f, 20.5f, 2.2f, s);
                    break;
                }
                case DASHBOARD:
                case MONITOR: {
                    // Live telemetry heartbeat pulse
                    path.moveTo(2.5f * s, 12.5f * s);
                    path.lineTo(6.5f * s, 12.5f * s);
                    path.lineTo(9.2f * s, 5.2f * s);
                    path.lineTo(14.5f * s, 18.8f * s);
                    path.lineTo(17.4f * s, 12.5f * s);
                    path.lineTo(21.5f * s, 12.5f * s);
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case SETTINGS: {
                    // Sliders control icon
                    canvas.drawLine(3.5f * s, 7f * s, 20.5f * s, 7f * s, strokePaint);
                    canvas.drawLine(3.5f * s, 12f * s, 20.5f * s, 12f * s, strokePaint);
                    canvas.drawLine(3.5f * s, 17f * s, 20.5f * s, 17f * s, strokePaint);
                    canvas.drawCircle(9f * s, 7f * s, 2.1f * s, fillPaint);
                    canvas.drawCircle(15.5f * s, 12f * s, 2.1f * s, fillPaint);
                    canvas.drawCircle(10.5f * s, 17f * s, 2.1f * s, fillPaint);
                    break;
                }
                case INBOX: {
                    // Sleek chat bubble
                    path.moveTo(5.5f * s, 17.2f * s);
                    path.lineTo(3.5f * s, 20.5f * s);
                    path.lineTo(8.5f * s, 18.8f * s);
                    path.lineTo(18f * s, 18.8f * s);
                    path.quadTo(20.5f * s, 18.8f * s, 20.5f * s, 16.3f * s);
                    path.lineTo(20.5f * s, 6.5f * s);
                    path.quadTo(20.5f * s, 4f * s, 18f * s, 4f * s);
                    path.lineTo(6f * s, 4f * s);
                    path.quadTo(3.5f * s, 4f * s, 3.5f * s, 6.5f * s);
                    path.lineTo(3.5f * s, 15.2f * s);
                    path.quadTo(3.5f * s, 17f * s, 5.5f * s, 17.2f * s);
                    canvas.drawPath(path, strokePaint);
                    canvas.drawLine(8f * s, 9.5f * s, 16f * s, 9.5f * s, strokePaint);
                    canvas.drawLine(8f * s, 13.5f * s, 13.2f * s, 13.5f * s, strokePaint);
                    break;
                }
                case STATUSES: {
                    // Segmented WhatsApp status ring
                    oval.set(3.5f * s, 3.5f * s, 20.5f * s, 20.5f * s);
                    canvas.drawArc(oval, -80f, 100f, false, strokePaint);
                    canvas.drawArc(oval, 40f, 100f, false, strokePaint);
                    canvas.drawArc(oval, 160f, 100f, false, strokePaint);
                    canvas.drawCircle(12f * s, 12f * s, 2.4f * s, fillPaint);
                    break;
                }
                case ALERTS: {
                    // Bell icon
                    path.moveTo(6f * s, 16.5f * s);
                    path.lineTo(18f * s, 16.5f * s);
                    path.lineTo(17f * s, 14.5f * s);
                    path.lineTo(17f * s, 10f * s);
                    path.cubicTo(17f * s, 6.4f * s, 14.8f * s, 4.2f * s, 12f * s, 4.2f * s);
                    path.cubicTo(9.2f * s, 4.2f * s, 7f * s, 6.4f * s, 7f * s, 10f * s);
                    path.lineTo(7f * s, 14.5f * s);
                    path.close();
                    canvas.drawPath(path, strokePaint);
                    oval.set(9.8f * s, 17.5f * s, 14.2f * s, 20.5f * s);
                    canvas.drawArc(oval, 0f, 180f, false, strokePaint);
                    break;
                }
                case CONTACTS: {
                    // Two people silhouettes
                    canvas.drawCircle(9.5f * s, 8f * s, 3.1f * s, strokePaint);
                    path.moveTo(3.5f * s, 19.5f * s);
                    path.cubicTo(3.5f * s, 15.8f * s, 6.2f * s, 14.2f * s, 9.5f * s, 14.2f * s);
                    path.cubicTo(12.8f * s, 14.2f * s, 15.5f * s, 15.8f * s, 15.5f * s, 19.5f * s);
                    canvas.drawPath(path, strokePaint);
                    canvas.drawCircle(16.5f * s, 9.2f * s, 2.2f * s, strokePaint);
                    path.reset();
                    path.moveTo(16.8f * s, 14.5f * s);
                    path.cubicTo(19f * s, 14.8f * s, 20.6f * s, 16.3f * s, 20.6f * s, 19.2f * s);
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case GPS: {
                    // Crosshair radar target
                    canvas.drawCircle(12f * s, 12f * s, 6.5f * s, strokePaint);
                    canvas.drawCircle(12f * s, 12f * s, 2.1f * s, fillPaint);
                    canvas.drawLine(12f * s, 2.5f * s, 12f * s, 5.5f * s, strokePaint);
                    canvas.drawLine(12f * s, 18.5f * s, 12f * s, 21.5f * s, strokePaint);
                    canvas.drawLine(2.5f * s, 12f * s, 5.5f * s, 12f * s, strokePaint);
                    canvas.drawLine(18.5f * s, 12f * s, 21.5f * s, 12f * s, strokePaint);
                    break;
                }
                case HOME: {
                    // Modern house / lodge
                    path.moveTo(3.5f * s, 11f * s);
                    path.lineTo(12f * s, 4f * s);
                    path.lineTo(20.5f * s, 11f * s);
                    canvas.drawPath(path, strokePaint);
                    path.reset();
                    path.moveTo(5.8f * s, 10f * s);
                    path.lineTo(5.8f * s, 19.5f * s);
                    path.lineTo(18.2f * s, 19.5f * s);
                    path.lineTo(18.2f * s, 10f * s);
                    canvas.drawPath(path, strokePaint);
                    drawRoundBox(canvas, 10f, 13.5f, 14f, 19.5f, 0.8f, s);
                    break;
                }
                case PIN: {
                    // Map pin drop
                    path.moveTo(12f * s, 21f * s);
                    path.cubicTo(12f * s, 21f * s, 18.5f * s, 15.2f * s, 18.5f * s, 9.8f * s);
                    path.cubicTo(18.5f * s, 6.1f * s, 15.6f * s, 3.3f * s, 12f * s, 3.3f * s);
                    path.cubicTo(8.4f * s, 3.3f * s, 5.5f * s, 6.1f * s, 5.5f * s, 9.8f * s);
                    path.cubicTo(5.5f * s, 15.2f * s, 12f * s, 21f * s, 12f * s, 21f * s);
                    canvas.drawPath(path, strokePaint);
                    canvas.drawCircle(12f * s, 9.8f * s, 2.3f * s, strokePaint);
                    break;
                }
                case BRAIN: {
                    // 4-point AI sparkle + secondary star
                    path.moveTo(11f * s, 3f * s);
                    path.quadTo(11.6f * s, 10.4f * s, 19f * s, 11f * s);
                    path.quadTo(11.6f * s, 11.6f * s, 11f * s, 19f * s);
                    path.quadTo(10.4f * s, 11.6f * s, 3f * s, 11f * s);
                    path.quadTo(10.4f * s, 10.4f * s, 11f * s, 3f * s);
                    path.close();
                    canvas.drawPath(path, strokePaint);
                    canvas.drawCircle(18.5f * s, 18.2f * s, 1.4f * s, fillPaint);
                    canvas.drawCircle(18.5f * s, 5.2f * s, 1.1f * s, fillPaint);
                    break;
                }
                case PAUSE: {
                    drawRoundBox(canvas, 6.5f, 5f, 10f, 19f, 1.2f, s);
                    drawRoundBox(canvas, 14f, 5f, 17.5f, 19f, 1.2f, s);
                    break;
                }
                case PLAY: {
                    path.moveTo(7.5f * s, 5f * s);
                    path.lineTo(19f * s, 12f * s);
                    path.lineTo(7.5f * s, 19f * s);
                    path.close();
                    canvas.drawPath(path, fillPaint);
                    break;
                }
                case SUN: {
                    canvas.drawCircle(12f * s, 12f * s, 4.2f * s, strokePaint);
                    float[][] rays = {
                            {12, 2.8f, 12, 5.2f}, {12, 18.8f, 12, 21.2f},
                            {2.8f, 12, 5.2f, 12}, {18.8f, 12, 21.2f, 12},
                            {5.5f, 5.5f, 7.2f, 7.2f}, {16.8f, 16.8f, 18.5f, 18.5f},
                            {18.5f, 5.5f, 16.8f, 7.2f}, {7.2f, 16.8f, 5.5f, 18.5f}
                    };
                    for (float[] r : rays) {
                        canvas.drawLine(r[0] * s, r[1] * s, r[2] * s, r[3] * s, strokePaint);
                    }
                    break;
                }
                case MOON: {
                    path.moveTo(19.5f * s, 14.8f * s);
                    path.cubicTo(17.8f * s, 15.6f * s, 15.8f * s, 15.8f * s, 13.8f * s, 15f * s);
                    path.cubicTo(10.1f * s, 13.5f * s, 8.6f * s, 9.2f * s, 10.6f * s, 5.7f * s);
                    path.cubicTo(11f * s, 5f * s, 11.4f * s, 4.4f * s, 12f * s, 4f * s);
                    path.cubicTo(7.4f * s, 4.2f * s, 3.8f * s, 8f * s, 4f * s, 12.6f * s);
                    path.cubicTo(4.2f * s, 17.1f * s, 8f * s, 20.5f * s, 12.6f * s, 20.3f * s);
                    path.cubicTo(15.7f * s, 20.1f * s, 18.3f * s, 18f * s, 19.5f * s, 14.8f * s);
                    path.close();
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case SHIELD: {
                    path.moveTo(12f * s, 3.2f * s);
                    path.lineTo(19.2f * s, 6f * s);
                    path.lineTo(19.2f * s, 11.8f * s);
                    path.cubicTo(19.2f * s, 16.4f * s, 16.1f * s, 19.5f * s, 12f * s, 21f * s);
                    path.cubicTo(7.9f * s, 19.5f * s, 4.8f * s, 16.4f * s, 4.8f * s, 11.8f * s);
                    path.lineTo(4.8f * s, 6f * s);
                    path.close();
                    canvas.drawPath(path, strokePaint);
                    path.reset();
                    path.moveTo(9f * s, 12.2f * s);
                    path.lineTo(11.1f * s, 14.3f * s);
                    path.lineTo(15.4f * s, 9.8f * s);
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case REFRESH: {
                    oval.set(4.5f * s, 4.5f * s, 19.5f * s, 19.5f * s);
                    canvas.drawArc(oval, -55f, 295f, false, strokePaint);
                    path.moveTo(16f * s, 4.2f * s);
                    path.lineTo(19.5f * s, 5.2f * s);
                    path.lineTo(18.4f * s, 8.8f * s);
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case TRASH: {
                    canvas.drawLine(4.5f * s, 6.5f * s, 19.5f * s, 6.5f * s, strokePaint);
                    path.moveTo(9.2f * s, 6.5f * s);
                    path.lineTo(9.8f * s, 4.2f * s);
                    path.lineTo(14.2f * s, 4.2f * s);
                    path.lineTo(14.8f * s, 6.5f * s);
                    canvas.drawPath(path, strokePaint);
                    path.reset();
                    path.moveTo(6.5f * s, 6.5f * s);
                    path.lineTo(7.5f * s, 19.5f * s);
                    path.lineTo(16.5f * s, 19.5f * s);
                    path.lineTo(17.5f * s, 6.5f * s);
                    canvas.drawPath(path, strokePaint);
                    canvas.drawLine(10.2f * s, 10.5f * s, 10.2f * s, 16f * s, strokePaint);
                    canvas.drawLine(13.8f * s, 10.5f * s, 13.8f * s, 16f * s, strokePaint);
                    break;
                }
                case CHEVRON: {
                    path.moveTo(9.2f * s, 6f * s);
                    path.lineTo(15.2f * s, 12f * s);
                    path.lineTo(9.2f * s, 18f * s);
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case SEND: {
                    path.moveTo(3.8f * s, 11.4f * s);
                    path.lineTo(20.2f * s, 4.2f * s);
                    path.lineTo(14.8f * s, 20.2f * s);
                    path.lineTo(11.6f * s, 13.6f * s);
                    path.close();
                    canvas.drawPath(path, strokePaint);
                    canvas.drawLine(11.6f * s, 13.6f * s, 20.2f * s, 4.2f * s, strokePaint);
                    break;
                }
                case CHECK: {
                    path.moveTo(5f * s, 12.5f * s);
                    path.lineTo(9.8f * s, 17.2f * s);
                    path.lineTo(19f * s, 7.2f * s);
                    canvas.drawPath(path, strokePaint);
                    break;
                }
                case WARN: {
                    path.moveTo(12f * s, 3.8f * s);
                    path.lineTo(20.8f * s, 19.2f * s);
                    path.lineTo(3.2f * s, 19.2f * s);
                    path.close();
                    canvas.drawPath(path, strokePaint);
                    canvas.drawLine(12f * s, 9.6f * s, 12f * s, 13.8f * s, strokePaint);
                    canvas.drawCircle(12f * s, 16.5f * s, 1.0f * s, fillPaint);
                    break;
                }
                case KEY: {
                    canvas.drawCircle(8.5f * s, 12f * s, 3.8f * s, strokePaint);
                    canvas.drawLine(12.3f * s, 12f * s, 20.5f * s, 12f * s, strokePaint);
                    canvas.drawLine(17.5f * s, 12f * s, 17.5f * s, 15.2f * s, strokePaint);
                    canvas.drawLine(20.5f * s, 12f * s, 20.5f * s, 14.5f * s, strokePaint);
                    break;
                }
                case EYE: {
                    path.moveTo(2.8f * s, 12f * s);
                    path.cubicTo(5.8f * s, 6.5f * s, 18.2f * s, 6.5f * s, 21.2f * s, 12f * s);
                    path.cubicTo(18.2f * s, 17.5f * s, 5.8f * s, 17.5f * s, 2.8f * s, 12f * s);
                    canvas.drawPath(path, strokePaint);
                    canvas.drawCircle(12f * s, 12f * s, 2.6f * s, strokePaint);
                    break;
                }
                case LINK: {
                    path.moveTo(10f * s, 14f * s);
                    path.lineTo(14f * s, 10f * s);
                    canvas.drawPath(path, strokePaint);
                    drawRoundBox(canvas, 3.8f, 11.5f, 11.2f, 18.8f, 3.2f, s);
                    drawRoundBox(canvas, 12.8f, 5.2f, 20.2f, 12.5f, 3.2f, s);
                    break;
                }
            }

            canvas.restore();
        }

        private void drawRoundBox(Canvas c, float l, float t, float r, float b, float rad, float s) {
            oval.set(l * s, t * s, r * s, b * s);
            c.drawRoundRect(oval, rad * s, rad * s, strokePaint);
        }

        @Override
        public void setAlpha(int alpha) {
            strokePaint.setAlpha(alpha);
            fillPaint.setAlpha(alpha);
        }

        @Override
        public void setColorFilter(ColorFilter colorFilter) {
            strokePaint.setColorFilter(colorFilter);
            fillPaint.setColorFilter(colorFilter);
        }

        @Override
        @SuppressWarnings("deprecation")
        public int getOpacity() {
            return PixelFormat.TRANSLUCENT;
        }
    }
}
