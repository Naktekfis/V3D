package id.abadi3d.app

import android.animation.Animator
import android.animation.AnimatorListenerAdapter
import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.view.View
import android.view.ViewGroup
import kotlin.math.hypot

/** Who stands on the opening stage, in order. The first one is the logo. */
internal val cast = listOf("gem", "cat", "monkey", "penguin", "blobfish", "yeti", "cactus")

/** Neighbours in [cast] never share colours; the theme's window background is the wall of the first. */
internal fun castStage(index: Int) = stages[(1 + 2 * index) % stages.size]

private val enteringLines = listOf(
    "Nyalain lampu panggung.", "Kenalan dulu sama HP-mu.", "Ngelap piringan biar kinclong.",
    "Kucingnya lagi dandan.", "Penguinnya telat, macet."
)

internal fun enteringLine(turn: Int) = enteringLines[turn % enteringLines.size]

/** The ring while nobody knows how long it takes: always moving on, never full. */
internal fun enteringPart(turn: Int): Float {
    var left = 1f
    repeat(turn + 1) { left *= 0.7f }
    return 1 - left
}

/** The plate that grows over everything; [covered] swaps the page underneath, then it fades away. */
internal class Curtain(context: Context, private val color: Int, private val from: View) : View(context) {
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = this@Curtain.color }
    private var part = 0f

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        isClickable = true // nothing below may be pressed meanwhile
    }

    fun play(over: ViewGroup, covered: () -> Unit) {
        over.addView(this, ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT)
        val spot = IntArray(2).also(from::getLocationInWindow)
        x0 = spot[0] + from.width / 2f
        y0 = spot[1] + 0.62f * from.height
        start = 0.43f * minOf(from.height.toFloat(), 1.36f * from.width)
        ValueAnimator.ofFloat(0f, 1f).apply {
            duration = 350
            interpolator = android.view.animation.AccelerateInterpolator()
            addUpdateListener {
                part = it.animatedValue as Float
                invalidate()
            }
            addListener(object : AnimatorListenerAdapter() {
                override fun onAnimationEnd(animation: Animator) {
                    if (!isAttachedToWindow) return
                    covered()
                    animate().alpha(0f).setDuration(200).withEndAction { over.removeView(this@Curtain) }.start()
                }
            })
        }.start()
    }

    private var x0 = 0f
    private var y0 = 0f
    private var start = 0f

    override fun onDraw(canvas: Canvas) {
        val whole = 1.1f * hypot(width.toFloat(), height.toFloat())
        val wide = start + (whole - start) * part
        val deep = 0.37f * start + (whole - 0.37f * start) * part
        canvas.drawOval(x0 - wide, y0 - deep, x0 + wide, y0 + deep, paint)
    }
}
