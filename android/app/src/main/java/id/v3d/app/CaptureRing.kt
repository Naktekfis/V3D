package id.v3d.app

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.view.View
import android.widget.FrameLayout
import kotlin.math.cos
import kotlin.math.sin

internal class CaptureRing(context: Context) : FrameLayout(context) {
    private val continuous = RingView(context)
    private val walking = WalkingRing(context)

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        addView(continuous, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        addView(walking, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        walking.visibility = GONE
    }

    fun show(part: Float?, leftward: Boolean, segments: Long?, headingPart: Float) {
        continuous.visibility = if (segments == null) VISIBLE else GONE
        walking.visibility = if (segments == null) GONE else VISIBLE
        if (segments == null) continuous.show(part, leftward) else walking.show(segments, headingPart)
    }
}

private class WalkingRing(context: Context) : View(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeCap = Paint.Cap.BUTT }
    private val oval = RectF()
    private var segments = 0L
    private var headingPart = 0f

    fun show(segments: Long, headingPart: Float) {
        if (segments == this.segments && headingPart == this.headingPart) return
        this.segments = segments
        this.headingPart = headingPart
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val wide = minOf(0.39f * width, 0.75f * height)
        val deep = 0.37f * wide
        val x = width / 2f
        val y = height - deep - 24 * density
        oval.set(x - wide, y - deep, x + wide, y + deep)
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 10 * density
        for (i in 0 until 36) {
            paint.color = if ((segments and (1L shl i)) != 0L) ORANGE else Color.argb(110, 255, 255, 255)
            canvas.drawArc(oval, 90f - 10f * i - 4f, 8f, false, paint)
        }
        val angle = Math.toRadians(90.0 - 360.0 * headingPart)
        val dotX = x + wide * cos(angle).toFloat()
        val dotY = y + deep * sin(angle).toFloat()
        paint.style = Paint.Style.FILL
        paint.color = ORANGE
        canvas.drawCircle(dotX, dotY, 13 * density, paint)
        paint.color = WHITE
        canvas.drawCircle(dotX, dotY, 8 * density, paint)
    }
}
