package id.abadi3d.app

import android.content.Context
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.view.View
import kotlin.math.acos
import kotlin.math.asin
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

internal enum class Height { GOOD, LOW, HIGH }

/** How far below the horizon the back camera looks, in degrees. */
internal fun cameraPitch(matrix: FloatArray) = Math.toDegrees(asin(matrix[8].coerceIn(-1f, 1f)).toDouble()).toFloat()

private fun rotationBetween(a: FloatArray, b: FloatArray): Float {
    var trace = 0f
    for (i in 0 until 9) trace += a[i] * b[i]
    return Math.toDegrees(acos(((trace - 1) / 2).coerceIn(-1f, 1f)).toDouble()).toFloat()
}

// Lenient on purpose: thresholds come from hand-held recordings that did and did not reconstruct.
// shortcut: counts how far the phone has turned, not where it is, so spinning on the spot also counts;
// real position tracking (ARCore) only if users fill the ring without walking around the object.
internal class Orbit {
    private val recent = ArrayDeque<Pair<Long, FloatArray>>()
    private var last = Float.NaN
    private var total = 0f
    private var low = 0f
    private var high = 0f
    private var pending = Height.GOOD
    private var pendingSince = 0L
    var fast = false
        private set
    var height = Height.GOOD
        private set
    val started get() = !last.isNaN()
    val degrees get() = (high - low).coerceAtMost(360f)
    val percent get() = (degrees / 3.6f).toInt()

    /** Takes a device-to-world rotation matrix. */
    fun add(matrix: FloatArray, millis: Long) {
        recent.addLast(millis to matrix.copyOf())
        while (recent.size > 1 && millis - recent[1].first >= 1000) recent.removeFirst()
        val (then, old) = recent.first()
        // Net rotation over about a second, so that hand tremor does not count.
        if (millis - then >= 1000) fast = rotationBetween(old, matrix) * 1000 / (millis - then) > if (fast) 25 else 35

        val pitch = cameraPitch(matrix)
        val now = when {
            pitch < if (height == Height.LOW) 15 else 10 -> Height.LOW
            pitch > if (height == Height.HIGH) 70 else 75 -> Height.HIGH
            else -> Height.GOOD
        }
        if (now != pending) {
            pending = now
            pendingSince = millis
        }
        if (now == Height.GOOD || millis - pendingSince >= 1500) height = now

        cameraHeading(matrix)?.let(::turn)
    }

    private fun turn(heading: Float) {
        if (started) {
            var step = heading - last
            if (step > 180) step -= 360
            if (step < -180) step += 360
            total += step
            low = min(low, total)
            high = max(high, total)
        }
        last = heading
    }

    /** The one thing worth saying now: speed first, then height, then progress. */
    fun hint(seconds: Long) = when {
        fast -> "Pelan sedikit"
        height == Height.LOW -> "Angkat HP, lihat sedikit dari atas"
        height == Height.HIGH -> "Turunkan HP sedikit"
        seconds < 5 -> "Jaga benda utuh di dalam bingkai"
        percent == 100 -> "Satu putaran penuh. Boleh selesai atau putar sekali lagi"
        started -> "Kelilingi benda"
        else -> "Rekam 40 sampai 60 detik"
    }
}

internal data class GuideCorners(val left: Float, val top: Float, val arm: Float)

internal fun guideCorners(width: Int, height: Int, longSide: Float, landscape: Boolean): GuideCorners {
    val ratio = if (landscape) longSide else 1 / longSide
    val wide = min(width.toFloat(), height * ratio)
    val tall = wide / ratio
    val shortSide = min(wide, tall)
    val inset = 0.07f * shortSide
    return GuideCorners((width - wide) / 2 + inset, (height - tall) / 2 + inset, 0.09f * shortSide)
}

/** Thin corner marks inside the camera image, to keep the whole object in frame. */
internal class GuideView(context: Context, private val longSide: Float) : View(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = 1.5f * density
        color = Color.argb(190, 255, 255, 255)
        setShadowLayer(2 * density, 0f, 0f, Color.argb(160, 0, 0, 0))
    }

    override fun onDraw(canvas: Canvas) {
        // The preview is fitted, not cropped, so the marks follow the image and not the black bars.
        val landscape = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        val (left, top, arm) = guideCorners(width, height, longSide, landscape)
        val right = width - left
        val bottom = height - top
        for ((x, dx) in listOf(left to arm, right to -arm)) {
            for ((y, dy) in listOf(top to arm, bottom to -arm)) {
                canvas.drawLine(x, y, x + dx, y, paint)
                canvas.drawLine(x, y, x, y + dy, paint)
            }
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
