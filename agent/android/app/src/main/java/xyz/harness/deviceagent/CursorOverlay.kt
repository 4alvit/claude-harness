package xyz.harness.deviceagent

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.PixelFormat
import android.view.Gravity
import android.view.View
import android.view.WindowManager

/**
 * The agent's own cursor, drawn as a click-through accessibility overlay.
 * It does not move or replace the real system pointer.
 */
class CursorOverlay(private val service: AccessibilityService) {
    private val windowManager = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private var view: CursorView? = null
    private var added = false
    private var lastX = 0
    private var lastY = 0
    var visible = false
        private set

    fun showAt(screenX: Int, screenY: Int): Boolean {
        lastX = screenX
        lastY = screenY
        val density = service.resources.displayMetrics.density
        val size = (32 * density).toInt().coerceAtLeast(16)
        if (view == null) view = CursorView(service)
        val params = WindowManager.LayoutParams(
            size,
            size,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_NOT_TOUCHABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
                WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS,
            PixelFormat.TRANSLUCENT,
        )
        params.gravity = Gravity.TOP or Gravity.START
        params.x = screenX
        params.y = screenY
        return try {
            if (!added) {
                windowManager.addView(view, params)
                added = true
            } else {
                windowManager.updateViewLayout(view, params)
            }
            visible = true
            true
        } catch (error: Exception) {
            added = false
            visible = false
            false
        }
    }

    fun hide() {
        if (added && view != null) {
            try {
                windowManager.removeView(view)
            } catch (error: Exception) {
                // The window may already be gone with the accessibility service.
            }
        }
        added = false
        visible = false
    }

    fun position(): Pair<Int, Int> = Pair(lastX, lastY)

    fun destroy() {
        hide()
        view = null
    }

    private class CursorView(context: Context) : View(context) {
        private val density = context.resources.displayMetrics.density
        private val fill = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.rgb(255, 214, 0)
            style = Paint.Style.FILL
        }
        private val stroke = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.BLACK
            style = Paint.Style.STROKE
            strokeWidth = 1.6f * density
        }
        private val arrow = Path()

        override fun onDraw(canvas: Canvas) {
            val scale = width / 24f
            arrow.reset()
            arrow.moveTo(4f * scale, 2f * scale)
            arrow.lineTo(4f * scale, 20f * scale)
            arrow.lineTo(9f * scale, 15.5f * scale)
            arrow.lineTo(12f * scale, 22f * scale)
            arrow.lineTo(15f * scale, 20.5f * scale)
            arrow.lineTo(11.8f * scale, 14.2f * scale)
            arrow.lineTo(18f * scale, 14.2f * scale)
            arrow.close()
            canvas.drawPath(arrow, fill)
            canvas.drawPath(arrow, stroke)
        }
    }
}
