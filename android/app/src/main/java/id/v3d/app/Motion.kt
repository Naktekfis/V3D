package id.v3d.app

import kotlin.math.abs
import kotlin.math.exp

/** Exact step of a critically damped spring, the model behind Damper.ts in google/model-viewer. */
internal class Damper(start: Float, private val rest: Float) {
    var value = start
        private set
    var goal = start
    var rate = FOLLOW
    private var velocity = 0f
    val settled get() = value == goal && velocity == 0f

    fun step(seconds: Float) {
        if (settled) return
        val away = value - goal
        val push = velocity + rate * away
        val decay = exp(-rate * seconds)
        val next = away + seconds * push
        value = goal + next * decay
        velocity = (push - rate * next) * decay
        if (abs(value - goal) < rest && abs(velocity) < rest * rate) jump(goal)
    }

    /** Leaves the finger at [speed] and slows down: this goal makes the spring a pure exponential decay. */
    fun fling(speed: Float) {
        rate = COAST
        velocity = speed
        goal = value + speed / COAST
    }

    fun jump(to: Float) {
        value = to
        goal = to
        velocity = 0f
    }

    companion object {
        const val FOLLOW = 25f
        const val COAST = 1.8f
    }
}

internal data class Hop(val height: Float, val wide: Float, val tall: Float)

private val hopKeys = listOf( // squash, rise, land, settle: time, height, width, tallness
    floatArrayOf(0f, 0f, 1f, 1f), floatArrayOf(0.15f, 0f, 1.08f, 0.9f), floatArrayOf(0.5f, 1f, 0.95f, 1.06f),
    floatArrayOf(0.85f, 0f, 1.07f, 0.92f), floatArrayOf(1f, 0f, 1f, 1f)
)

internal fun hopAt(part: Float): Hop {
    val at = part.coerceIn(0f, 1f)
    val next = hopKeys.indexOfFirst { it[0] >= at }.coerceAtLeast(1)
    val (from, to) = hopKeys[next - 1] to hopKeys[next]
    val linear = (at - from[0]) / (to[0] - from[0])
    val eased = linear * linear * (3 - 2 * linear)
    fun mix(index: Int) = from[index] + (to[index] - from[index]) * eased
    return Hop(mix(1), mix(2), mix(3))
}

/** How the object on the stage moves. [hopping] objects jump by themselves; the others start to turn when left alone. */
internal class Motion(
    private val animated: Boolean, private val hopping: Boolean,
    private val delay: Float = SPIN_DELAY, private val speed: Float = SPIN_SPEED
) {
    private val yawing = Damper(if (hopping) 0f else -20f, 0.02f)
    private val pitching = Damper(22f, 0.02f)
    private val zooming = Damper(1f, 0.0005f)
    private val filling = Damper(0f, 0.0005f).apply { rate = 4f }
    private val growing = Damper(1f, 0.0005f).apply { rate = 14f }
    private var held = false
    private var idle = 0f
    private var hopTime = -1f
    private var rest = 0f
    var spinning = animated && !hopping
        private set
    val yaw get() = yawing.value
    val pitch get() = pitching.value
    val zoom get() = zooming.value
    val ring get() = filling.value
    /** Size of an object that has just arrived, 1 when it is there. */
    val grown get() = growing.value
    val hop get() = if (hopTime < 0) hopAt(0f) else hopAt(hopTime / HOP_SECONDS)

    fun grab() {
        held = true
        idle = 0f
        yawing.jump(yaw)
        pitching.jump(pitch)
        yawing.rate = Damper.FOLLOW
        pitching.rate = Damper.FOLLOW
    }

    fun drag(sideways: Float, down: Float) {
        yawing.goal += sideways
        pitching.goal = (pitching.goal + down).coerceIn(LOWEST, HIGHEST)
        settleIfStill()
    }

    fun release(speed: Float = 0f) {
        held = false
        idle = 0f
        if (animated && abs(speed) > 20f) yawing.fling(speed.coerceIn(-900f, 900f))
    }

    fun zoomBy(factor: Float) {
        idle = 0f
        zooming.goal = (zooming.goal * factor).coerceIn(0.6f, 4f)
        settleIfStill()
    }

    fun fill(part: Float, immediate: Boolean = false) {
        filling.goal = part.coerceIn(0f, 1f)
        if (immediate || !animated) filling.jump(filling.goal)
    }

    fun jump() {
        idle = 0f
        if (animated && hopTime < 0) hopTime = 0f
    }

    /** Another object takes the stage. */
    fun arrive() {
        yawing.jump(-20f)
        if (!animated) return
        growing.jump(0.3f)
        growing.goal = 1f
        jump()
    }

    /** Turns automatic turning on or off. Without animations one press turns the object an eighth instead. */
    fun toggleSpin() {
        if (!animated) return yawing.jump(yaw + 45f)
        spinning = !spinning
        yawing.jump(yaw)
        idle = if (spinning) delay else 0f
    }

    /** Advances and returns the milliseconds until the next frame is needed, or null when nothing will move again. */
    fun step(seconds: Float): Long? {
        listOf(yawing, pitching, zooming, filling, growing).forEach { it.step(seconds) }
        if (hopTime >= 0) {
            hopTime += seconds
            if (hopTime >= HOP_SECONDS) hopTime = -1f
        } else if (hopping && animated) {
            rest += seconds
            if (rest >= HOP_REST) {
                rest = 0f
                hopTime = 0f
            }
        }
        if (!held) idle += seconds
        val still = yawing.settled && pitching.settled && zooming.settled && filling.settled && growing.settled
        val turning = spinning && !held && idle >= delay && yawing.settled && hopTime < 0
        if (turning) yawing.jump((yaw + speed * seconds.coerceAtMost(0.1f)) % 360f)
        return when {
            !still || turning || hopTime >= 0 -> 0
            hopping && animated -> millis(HOP_REST - rest)
            spinning && !held -> millis(delay - idle)
            else -> null
        }
    }

    private fun millis(seconds: Float) = (seconds * 1000).toLong().coerceAtLeast(0) + 1

    private fun settleIfStill() {
        if (animated) return
        yawing.jump(yawing.goal)
        pitching.jump(pitching.goal)
        zooming.jump(zooming.goal)
    }

    companion object {
        const val HOP_SECONDS = 0.62f
        const val HOP_REST = 1.6f
        const val SPIN_DELAY = 3f
        const val SPIN_SPEED = 180f / 32 // pi / 32 radians per second
        const val LOWEST = 6f // below the floor the plate would hide the object
        const val HIGHEST = 85f
    }
}
