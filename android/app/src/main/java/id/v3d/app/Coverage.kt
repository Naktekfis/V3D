package id.v3d.app

import kotlin.math.abs
import kotlin.math.max

internal const val COVERAGE_SEGMENTS = 36
internal const val SAMPLE_SIDE = 96
internal const val SAMPLE_FRESH_MILLIS = 750L

internal enum class PictureQuality { GOOD, DARK, BLURRED }

internal class Coverage {
    private data class Levels(val millis: Long, val light: Double, val sharp: Double)

    private val recent = ArrayDeque<Levels>()
    private var previousView: IntArray? = null
    private var previousAt = -1L

    data class Sample(val quality: PictureQuality, val matMotion: Boolean = true)

    /** Takes a square of unsigned eight-bit luma. */
    fun add(luma: ByteArray, millis: Long): Sample {
        require(luma.size == SAMPLE_SIDE * SAMPLE_SIDE)
        var light = 0
        var edges = 0
        var detail = 0
        val margin = SAMPLE_SIDE / 8
        for (y in margin until SAMPLE_SIDE - margin) {
            for (x in margin until SAMPLE_SIDE - margin) {
                val i = y * SAMPLE_SIDE + x
                val p = luma[i].toInt() and 255
                val a = luma[i - 1].toInt() and 255
                val b = luma[i + 1].toInt() and 255
                val c = luma[i - SAMPLE_SIDE].toInt() and 255
                val d = luma[i + SAMPLE_SIDE].toInt() and 255
                light += p
                edges += abs(p - a) + abs(p - c)
                detail += abs(4 * p - a - b - c - d)
            }
        }
        val area = (SAMPLE_SIDE - 2 * margin) * (SAMPLE_SIDE - 2 * margin)
        val now = Levels(millis, light.toDouble() / area, detail.toDouble() / max(edges, 3 * area))
        while (recent.isNotEmpty() && millis - recent.first().millis > 8_000) recent.removeFirst()
        recent.addLast(now)
        // A brief exposure spike or a single busy background should not set the bar.
        fun recentBest(values: List<Double>) = values.sorted()[((values.size - 1) * 0.85).toInt()]
        val quality = when {
            now.light < max(28.0, recentBest(recent.map { it.light }) * 0.58) -> PictureQuality.DARK
            now.sharp < max(0.12, recentBest(recent.map { it.sharp }) * 0.52) -> PictureQuality.BLURRED
            else -> PictureQuality.GOOD
        }
        val view = signature(luma)
        val old = previousView?.takeIf { millis - previousAt <= SAMPLE_FRESH_MILLIS }
        val moving = old == null || viewChanged(old, view)
        previousView = view
        previousAt = millis
        return Sample(quality, moving)
    }

    private fun viewChanged(old: IntArray, now: IntArray): Boolean {
        val offset = (now.sum() - old.sum()) / now.size
        val border = 2
        val inner = SIGNATURE_SIDE - 2 * border
        var change = 0
        for (y in border until SIGNATURE_SIDE - border) {
            for (x in border until SIGNATURE_SIDE - border) {
                val i = y * SIGNATURE_SIDE + x
                change += abs(now[i] - old[i] - offset)
            }
        }
        return change > 2 * inner * inner
    }
}

private const val SIGNATURE_SIDE = 24

private fun signature(luma: ByteArray): IntArray {
    val block = SAMPLE_SIDE / SIGNATURE_SIDE
    return IntArray(SIGNATURE_SIDE * SIGNATURE_SIDE) { i ->
        val top = i / SIGNATURE_SIDE * block
        val left = i % SIGNATURE_SIDE * block
        var sum = 0
        for (y in top until top + block) {
            for (x in left until left + block) sum += luma[y * SAMPLE_SIDE + x].toInt() and 255
        }
        sum / (block * block)
    }
}
