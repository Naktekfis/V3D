package id.vt3d.app

import kotlin.math.acos
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

internal const val LAPS = 2
private const val MOST_LAPS = 3
private const val ENOUGH_TURN = 300f
private const val WALKING_TURN = 45f
private const val MAT_LAP_MILLIS = 40_000L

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
    private var begun = -1L
    private var elapsed = 0L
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
    val degrees get() = high - low
    val lap get() = (degrees / 360).toInt().coerceAtMost(MOST_LAPS - 1) + 1
    val lapPart get() = (degrees / 360 - (lap - 1)).coerceAtMost(1f)
    /**
     * Even a slow walk has turned further by now, so it must be the mat that turns.
     * shortcut: the turns of the mat itself are not counted, only time; read the mat in the preview if people stop too early.
     */
    val still get() = elapsed >= 12_000 && degrees < WALKING_TURN
    /** Facing the object while the heading grows means walking to the left around it. */
    val leftward get() = high > -low

    /** Takes a device-to-world rotation matrix. */
    fun add(matrix: FloatArray, millis: Long) {
        if (begun < 0) begun = millis
        elapsed = millis - begun
        recent.addLast(millis to matrix.copyOf())
        while (recent.size > 1 && millis - recent[1].first >= 1000) recent.removeFirst()
        val (then, old) = recent.first()
        // Net rotation over about a second, so that hand tremor does not count.
        if (millis - then >= 1000) fast = rotationBetween(old, matrix) * 1000 / (millis - then) > if (fast) 25 else 35

        val pitch = cameraPitch(matrix)
        val now = when {
            // The second lap is there to see the top of the object.
            pitch < (if (lap == 2) 30 else 10) + (if (height == Height.LOW) 5 else 0) -> Height.LOW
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

    fun title() = when {
        !started -> "Merekam"
        still -> "Alas diputar"
        lap <= LAPS -> "Putaran $lap dari $LAPS"
        else -> "Putaran $lap, boleh berhenti"
    }

    /** The one thing worth saying now: speed first, then height, then the way around. */
    fun hint(seconds: Long): String {
        val side = if (leftward) "kiri" else "kanan"
        return when {
            fast -> "Pelan sedikit"
            height == Height.LOW && lap == 2 -> "Angkat HP, lihat bagian atasnya"
            height == Height.LOW -> "Angkat HP sedikit"
            height == Height.HIGH -> "Turunkan HP sedikit"
            seconds < 5 -> "Jaga benda utuh di layar"
            still -> when {
                elapsed < MAT_LAP_MILLIS -> "Putar alasnya pelan, HP tetap diam"
                elapsed < 2 * MAT_LAP_MILLIS -> "Angkat HP, lalu putar alas sekali lagi"
                else -> "Cukup kalau alas sudah dua putaran"
            }
            !started || degrees < WALKING_TURN -> "Kelilingi benda atau putar alasnya"
            lap > LAPS && lapPart == 1f -> "Lengkap, tekan untuk berhenti"
            lap > LAPS -> "Sudah cukup, lanjut kalau mau"
            lap == 2 -> "Bagian atas terlihat, terus ke $side"
            else -> "Pelan, terus ke $side"
        }
    }

    /** What stopping now costs: a title and the consequence, or null when enough was recorded or nothing is known. */
    fun shortfall(): Pair<String, String>? = when {
        !started || degrees >= 360 + ENOUGH_TURN || still && elapsed >= MAT_LAP_MILLIS -> null
        still -> "Baru sebentar" to
            "Kalau alasnya belum diputar penuh, sisi yang belum terekam bisa bolong atau hilang dari model."
        degrees < ENOUGH_TURN -> "Baru ${(degrees / 3.6f).toInt()}% dari satu putaran" to
            "Sisi yang belum terekam bisa bolong atau hilang dari model."
        else -> "Bagian atasnya belum lengkap" to
            "Sekeliling benda sudah terekam. Tanpa putaran kedua, bagian atas model bisa kurang rapi."
    }
}
