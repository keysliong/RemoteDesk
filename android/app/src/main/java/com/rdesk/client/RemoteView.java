package com.rdesk.client;

import android.content.Context;
import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Paint;
import android.graphics.RectF;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.util.AttributeSet;
import android.view.MotionEvent;
import android.view.View;

/**
 * Draws the remote screen and turns touch gestures into mouse/keyboard input.
 *
 * one finger drag  -> move pointer
 * tap              -> left click
 * long press       -> right click
 * two finger pinch -> zoom
 * two finger drag  -> scroll (or pan when zoomed in)
 */
public class RemoteView extends View {

    public interface Listener {
        void onPointer(float nx, float ny, String action, String button);

        void onWheel(int delta);
    }

    private static final int MODE_NONE = 0;
    private static final int MODE_ZOOM = 1;
    private static final int MODE_PAN = 2;
    private static final int MODE_SCROLL = 3;

    private final Paint paint = new Paint(Paint.FILTER_BITMAP_FLAG | Paint.DITHER_FLAG);
    private final RectF dst = new RectF();
    private final Handler handler = new Handler(Looper.getMainLooper());

    private Bitmap frame;
    private Listener listener;
    private float zoom = 1f;
    private float panX, panY;
    private float density = 2f;
    private boolean fillMode = false;

    private boolean dragging;
    private boolean longPressed;
    private boolean ignoreMoves;
    private long downTime;
    private float downX, downY;
    private long lastMoveAt;
    private float wheelAcc;

    private int mode = MODE_NONE;
    private float startSpan, lastSpan, startMidX, startMidY, lastMidX, lastMidY;

    private final Runnable longPressAction = new Runnable() {
        @Override
        public void run() {
            if (!dragging && listener != null) {
                longPressed = true;
                float[] n = toNormalized(downX, downY);
                if (n != null) listener.onPointer(n[0], n[1], "click", "right");
            }
        }
    };

    public RemoteView(Context context) {
        super(context);
        init();
    }

    public RemoteView(Context context, AttributeSet attrs) {
        super(context, attrs);
        init();
    }

    private void init() {
        density = getResources().getDisplayMetrics().density;
        setFocusable(true);
        setKeepScreenOn(true);
        paint.setFilterBitmap(true);
        paint.setAntiAlias(false);
    }

    public void setListener(Listener listener) {
        this.listener = listener;
    }

    public void setFrame(Bitmap bitmap) {
        Bitmap old = frame;
        frame = bitmap;
        invalidate();
        if (old != null && old != bitmap && !old.isRecycled()) {
            old.recycle();
        }
    }

    public Bitmap frame() {
        return frame;
    }

    public void invalidateFrame() {
        invalidate();
    }

    public void resetZoom() {
        zoom = 1f;
        panX = 0f;
        panY = 0f;
        invalidate();
    }

    /** Switch between "whole screen visible" and "screen fills the display". */
    public void toggleFit() {
        fillMode = !fillMode;
        zoom = 1f;
        panX = 0f;
        panY = 0f;
        clampPan();
        invalidate();
    }

    public boolean isFillMode() {
        return fillMode;
    }

    public float zoomLevel() {
        return zoom;
    }

    // ------------------------------------------------------------- drawing
    private float baseScale() {
        if (frame == null || frame.getWidth() == 0) return 1f;
        float sx = getWidth() / (float) frame.getWidth();
        float sy = getHeight() / (float) frame.getHeight();
        return fillMode ? Math.max(sx, sy) : Math.min(sx, sy);
    }

    @Override
    protected void onDraw(Canvas canvas) {
        Bitmap bmp = frame;
        if (bmp == null || bmp.isRecycled()) {
            return;
        }
        float scale = baseScale() * zoom;
        float w = bmp.getWidth() * scale;
        float h = bmp.getHeight() * scale;
        float left = (getWidth() - w) / 2f + panX;
        float top = (getHeight() - h) / 2f + panY;
        dst.set(left, top, left + w, top + h);
        canvas.drawBitmap(bmp, null, dst, paint);
    }

    @Override
    protected void onSizeChanged(int w, int h, int oldw, int oldh) {
        super.onSizeChanged(w, h, oldw, oldh);
        clampPan();
    }

    private void clampPan() {
        if (frame == null) return;
        float scale = baseScale() * zoom;
        float w = frame.getWidth() * scale;
        float h = frame.getHeight() * scale;
        float maxX = Math.max(0f, (w - getWidth()) / 2f);
        float maxY = Math.max(0f, (h - getHeight()) / 2f);
        panX = Math.max(-maxX, Math.min(maxX, panX));
        panY = Math.max(-maxY, Math.min(maxY, panY));
    }

    private float[] toNormalized(float px, float py) {
        Bitmap bmp = frame;
        if (bmp == null) return null;
        float scale = baseScale() * zoom;
        float w = bmp.getWidth() * scale;
        float h = bmp.getHeight() * scale;
        if (w <= 0 || h <= 0) return null;
        float left = (getWidth() - w) / 2f + panX;
        float top = (getHeight() - h) / 2f + panY;
        float nx = (px - left) / w;
        float ny = (py - top) / h;
        return new float[]{clamp01(nx), clamp01(ny)};
    }

    private static float clamp01(float v) {
        return v < 0f ? 0f : (v > 1f ? 1f : v);
    }

    // -------------------------------------------------------------- touches
    private static float span(MotionEvent e) {
        float dx = e.getX(0) - e.getX(1);
        float dy = e.getY(0) - e.getY(1);
        return (float) Math.hypot(dx, dy);
    }

    private static float midX(MotionEvent e) {
        return (e.getX(0) + e.getX(1)) / 2f;
    }

    private static float midY(MotionEvent e) {
        return (e.getY(0) + e.getY(1)) / 2f;
    }

    @Override
    public boolean onTouchEvent(MotionEvent e) {
        if (frame == null || listener == null) return true;
        switch (e.getActionMasked()) {
            case MotionEvent.ACTION_DOWN:
                dragging = false;
                longPressed = false;
                ignoreMoves = false;
                mode = MODE_NONE;
                downTime = SystemClock.uptimeMillis();
                downX = e.getX();
                downY = e.getY();
                wheelAcc = 0f;
                handler.postDelayed(longPressAction, 400);
                break;

            case MotionEvent.ACTION_POINTER_DOWN:
                handler.removeCallbacks(longPressAction);
                mode = MODE_NONE;
                startSpan = lastSpan = span(e);
                startMidX = lastMidX = midX(e);
                startMidY = lastMidY = midY(e);
                dragging = true;
                break;

            case MotionEvent.ACTION_MOVE:
                if (e.getPointerCount() >= 2) {
                    float s = span(e);
                    float mx = midX(e);
                    float my = midY(e);
                    if (mode == MODE_NONE) {
                        if (Math.abs(s - startSpan) > density * 12) {
                            mode = MODE_ZOOM;
                        } else if (Math.hypot(mx - startMidX, my - startMidY) > density * 12) {
                            mode = (zoom > 1.02f || fillMode) ? MODE_PAN : MODE_SCROLL;
                        }
                    }
                    if (mode == MODE_ZOOM) {
                        applyZoom(lastSpan > 0 ? s / lastSpan : 1f, mx, my);
                    } else if (mode == MODE_PAN) {
                        panX += mx - lastMidX;
                        panY += my - lastMidY;
                        clampPan();
                        invalidate();
                    } else if (mode == MODE_SCROLL) {
                        wheelAcc += (lastMidY - my) * 3.0f;
                        flushWheel();
                    }
                    lastSpan = s;
                    lastMidX = mx;
                    lastMidY = my;
                } else {
                    if (ignoreMoves) break;
                    float dx = e.getX() - downX;
                    float dy = e.getY() - downY;
                    if (!dragging && Math.hypot(dx, dy) > density * 8) {
                        dragging = true;
                        handler.removeCallbacks(longPressAction);
                    }
                    if (dragging) {
                        long now = SystemClock.uptimeMillis();
                        if (now - lastMoveAt >= 12) {
                            lastMoveAt = now;
                            float[] n = toNormalized(e.getX(), e.getY());
                            if (n != null) listener.onPointer(n[0], n[1], "move", "left");
                        }
                    }
                }
                break;

            case MotionEvent.ACTION_POINTER_UP:
                handler.removeCallbacks(longPressAction);
                dragging = true;
                ignoreMoves = true;
                break;

            case MotionEvent.ACTION_UP:
                handler.removeCallbacks(longPressAction);
                if (!dragging && !longPressed && SystemClock.uptimeMillis() - downTime < 400) {
                    float[] n = toNormalized(e.getX(), e.getY());
                    if (n != null) listener.onPointer(n[0], n[1], "click", "left");
                }
                dragging = false;
                longPressed = false;
                ignoreMoves = false;
                mode = MODE_NONE;
                break;

            case MotionEvent.ACTION_CANCEL:
                handler.removeCallbacks(longPressAction);
                dragging = false;
                ignoreMoves = false;
                mode = MODE_NONE;
                break;
            default:
                break;
        }
        return true;
    }

    private void flushWheel() {
        if (Math.abs(wheelAcc) >= 60f) {
            int delta = (int) wheelAcc;
            wheelAcc = 0f;
            listener.onWheel(delta);
        }
    }

    private void applyZoom(float factor, float pivotX, float pivotY) {
        float newZoom = Math.max(1f, Math.min(6f, zoom * factor));
        if (newZoom == zoom) return;
        float applied = newZoom / zoom;
        float cx = getWidth() / 2f;
        float cy = getHeight() / 2f;
        panX = pivotX - cx - applied * (pivotX - cx - panX);
        panY = pivotY - cy - applied * (pivotY - cy - panY);
        zoom = newZoom;
        if (zoom <= 1.001f) {
            panX = 0f;
            panY = 0f;
        }
        clampPan();
        invalidate();
    }
}
