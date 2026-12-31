package id.v3d.app

import kotlin.math.abs
import kotlin.math.acos
import kotlin.math.asin
import kotlin.math.atan2
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

private const val WALKING_TURN = 45f
private const val MAT_LAP_MILLIS = 40_000L
private const val SEGMENT_DEGREES = 360f / COVERAGE_SEGMENTS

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

internal class Orbit {
    private val recent = ArrayDeque<Pair<Long, FloatArray>>()
    private var begun = -1L
    private var elapsed = 0L
    private var last = Float.NaN
    private var lastHeadingAt = -1L
    private var total = 0f
    private var low = 0f
    private var high = 0f
    private var pending = Height.GOOD
    private var pendingSince = 0L
    private var visited = 0L
    private var awaitingPicture = 0L
    private var lastPictureAt = -1L
    private var lastTick = -1L
    private var matGoodMillis = 0L
    private var matMotion = true
    private var quality = PictureQuality.GOOD
    var segments = 0L
        private set
    var fast = false
        private set
    var height = Height.GOOD
        private set
    val started get() = !last.isNaN()
    val degrees get() = high - low
    val still get() = elapsed >= 12_000 && degrees < WALKING_TURN
    private val count get() = java.lang.Long.bitCount(segments)
    private val enoughWalking get() = count == COVERAGE_SEGMENTS
    private val enoughMat get() = matGoodMillis >= MAT_LAP_MILLIS
    val lap get() = if (if (still) enoughMat else enoughWalking) 2 else 1
    val lapPart get() = count.toFloat() / COVERAGE_SEGMENTS
    val matPart get() = (matGoodMillis.toFloat() / MAT_LAP_MILLIS).coerceAtMost(1f)
    /** Clockwise heading as a fraction of a circle, relative to the first view. */
    val headingPart get() = ((total % 360f + 360f) % 360f) / 360f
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
            // 15 to 25 degrees is ideal, with more room before warning.
            pitch < if (height == Height.LOW) 15 else 10 -> Height.LOW
            pitch > if (height == Height.HIGH) 70 else 75 -> Height.HIGH
            else -> Height.GOOD
        }
        if (now != pending) {
            pending = now
            pendingSince = millis
        }
        if (now == Height.GOOD || millis - pendingSince >= 1500) height = now

        tick(millis)
        val heading = cameraHeading(matrix)
        if (heading == null) lastHeadingAt = -1L else turn(heading, millis)
    }

    private fun turn(heading: Float, millis: Long) {
        val hadHeading = started
        var step = 0f
        if (hadHeading) {
            step = heading - last
            if (step > 180) step -= 360
            if (step < -180) step += 360
            total += step
            low = min(low, total)
            high = max(high, total)
        }
        val index = ((headingPart * COVERAGE_SEGMENTS + 0.5f).toInt()) % COVERAGE_SEGMENTS
        val bit = 1L shl index
        visited = visited or bit
        val previous = lastHeadingAt
        last = heading
        lastHeadingAt = millis
        // Wait for one heading interval and reject abrupt turns before the one-second warning catches up.
        if (fast || previous < 0 || millis - previous !in 1..250 ||
            abs(step) > 35f * (millis - previous) / 1000f) return
        val hasFreshPicture = lastPictureAt >= 0 && millis - lastPictureAt <= SAMPLE_FRESH_MILLIS
        if (hasFreshPicture || lastPictureAt < 0 && elapsed <= SAMPLE_FRESH_MILLIS) {
            awaitingPicture = awaitingPicture or bit
        } else {
            segments = segments or bit
        }
    }

    fun tick(millis: Long) {
        if (begun < 0 || millis <= lastTick) return
        val from = if (lastTick < 0) begun else lastTick
        lastTick = millis
        val freshUntil = lastPictureAt + SAMPLE_FRESH_MILLIS
        if (!fast) {
            if (lastPictureAt < 0 || quality == PictureQuality.GOOD && matMotion) {
                matGoodMillis += millis - from
            } else {
                matGoodMillis += (millis - maxOf(from, freshUntil)).coerceAtLeast(0)
            }
        }
        val reference = if (lastPictureAt >= 0) lastPictureAt else begun
        if (reference >= 0 && millis - reference > SAMPLE_FRESH_MILLIS) {
            if (quality == PictureQuality.GOOD) segments = segments or awaitingPicture
            awaitingPicture = 0
            quality = PictureQuality.GOOD
            matMotion = true
        }
    }

    fun picture(sample: Coverage.Sample, millis: Long) {
        tick(millis)
        if (quality == PictureQuality.GOOD && sample.quality == PictureQuality.GOOD) {
            segments = segments or awaitingPicture
        }
        awaitingPicture = 0
        quality = sample.quality
        matMotion = sample.matMotion
        lastPictureAt = millis
    }

    fun title() = when {
        still -> "Alas diputar"
        !started -> "Merekam"
        enoughWalking -> "Putaran lengkap"
        else -> "Kelilingi benda"
    }

    /** The one thing worth saying now: speed first, then picture, height and the way around. */
    fun hint(seconds: Long): String {
        val side = if (leftward) "kiri" else "kanan"
        return when {
            fast -> "Pelan sedikit"
            quality == PictureQuality.DARK -> "Cahayanya kurang, cari tempat lebih terang"
            quality == PictureQuality.BLURRED && still -> "Gambarnya buram, putar alas lebih pelan"
            quality == PictureQuality.BLURRED -> "Ada sisi yang buram, lewati sekali lagi"
            height == Height.LOW -> "Angkat HP sedikit"
            height == Height.HIGH -> "Turunkan HP sedikit"
            seconds < 5 -> "Jaga benda utuh di layar"
            still && enoughMat -> "Boleh berhenti kalau alas sudah satu putaran"
            still && lastPictureAt >= 0 && !matMotion -> "Putar alasnya pelan, HP tetap diam"
            still -> "Putar alas pelan. Dua atau tiga putaran membantu"
            !started || degrees < WALKING_TURN -> "Kelilingi benda atau putar alasnya"
            enoughWalking -> "Sudah cukup, lanjut kalau mau"
            degrees >= 360f - SEGMENT_DEGREES / 2 && visited and segments.inv() != 0L ->
                "Ada sisi yang buram, lewati sekali lagi"
            else -> "Pelan, terus ke $side"
        }
    }

    /** What stopping now costs, or null when enough was recorded or nothing is known. */
    fun shortfall(): Pair<String, String>? = when {
        still && !enoughMat -> "Periksa putaran alas" to
            "Kalau alas belum diputar penuh, sisi yang belum terekam bisa bolong atau hilang dari model."
        !started || still || enoughWalking -> null
        else -> "Baru ${count * 100 / COVERAGE_SEGMENTS}% sisi terekam" to
            "Sisi yang masih terbuka di lingkaran bisa bolong atau hilang dari model."
    }
}
