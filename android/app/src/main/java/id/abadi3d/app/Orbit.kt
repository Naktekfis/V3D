package id.abadi3d.app

import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.view.View
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

internal const val ENOUGH_TURN = 300f

/** Compass direction of the back camera from a device-to-world rotation matrix, or null when it looks almost straight down. */
internal fun cameraHeading(matrix: FloatArray): Float? {
    val x = -matrix[2]
    val y = -matrix[5]
    return if (hypot(x, y) < 0.3f) null else Math.toDegrees(atan2(x, y).toDouble()).toFloat()
}

// shortcut: counts how far the phone has turned, not where it is, so spinning on the spot also counts;
// real position tracking (ARCore) only if users fill the ring without walking around the object.
internal class Orbit {
    private var last = Float.NaN
    private var total = 0f
    private var low = 0f
    private var high = 0f
    private var markTime = 0L
    private var markTotal = 0f
    var fast = false
        private set
    val started get() = !last.isNaN()
    val degrees get() = (high - low).coerceAtMost(360f)
    val percent get() = (degrees / 3.6f).toInt()

    fun add(heading: Float, millis: Long) {
        if (!started) {
            last = heading
            markTime = millis
            return
        }
        var step = heading - last
        if (step > 180) step -= 360
        if (step < -180) step += 360
        last = heading
        total += step
        low = min(low, total)
        high = max(high, total)
        val elapsed = millis - markTime
        if (elapsed >= 500) {
            // A full circle in 40 to 60 s is 6 to 9 degrees per second. Hysteresis keeps the warning steady.
            fast = abs(total - markTotal) * 1000 / elapsed > if (fast) 11 else 15
            markTime = millis
            markTotal = total
        }
    }
}

internal class RingView(context: Context) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { textAlign = Paint.Align.CENTER }
    private val oval = RectF()
    private var percent = 0
    private var fast = false

    fun show(percent: Int?, fast: Boolean) {
        visibility = if (percent == null) GONE else VISIBLE
        if (percent == null || percent == this.percent && fast == this.fast) return
        this.percent = percent
        this.fast = fast
        contentDescription = "Putaran $percent persen"
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val centre = width / 2f
        val stroke = width * 0.09f
        paint.style = Paint.Style.FILL
        paint.color = Color.argb(150, 0, 0, 0)
        canvas.drawCircle(centre, centre, centre, paint)
        oval.set(stroke, stroke, width - stroke, height - stroke)
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = stroke
        paint.color = Color.argb(70, 255, 255, 255)
        canvas.drawOval(oval, paint)
        paint.color = Color.parseColor(if (fast) "#FFC46B" else "#8AE7C7")
        canvas.drawArc(oval, -90f, percent * 3.6f, false, paint)
        paint.style = Paint.Style.FILL
        paint.color = Color.WHITE
        paint.textSize = width * 0.24f
        canvas.drawText("$percent%", centre, centre - (paint.ascent() + paint.descent()) / 2, paint)
    }
}
