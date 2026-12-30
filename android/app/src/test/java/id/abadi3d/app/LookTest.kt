package id.abadi3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

class LookTest {
    private fun part(color: Int, shift: Int) = color shr shift and 0xFF

    private fun light(color: Int): Double {
        fun linear(shift: Int) = (part(color, shift) / 255.0).let {
            if (it <= 0.04045) it / 12.92 else ((it + 0.055) / 1.055).pow(2.4)
        }
        return 0.2126 * linear(16) + 0.7152 * linear(8) + 0.0722 * linear(0)
    }

    private fun contrast(a: Int, b: Int) = (max(light(a), light(b)) + 0.05) / (min(light(a), light(b)) + 0.05)

    private fun over(top: Int, below: Int): Int {
        val alpha = (top ushr 24) / 255.0
        return listOf(16, 8, 0).fold(0xFF) { sum, shift ->
            (sum shl 8) or (part(top, shift) * alpha + part(below, shift) * (1 - alpha)).toInt()
        }
    }

    private fun readable(name: String, text: Int, background: Int, least: Double = 4.5) {
        val ratio = contrast(text, background)
        println("%-28s %.2f".format(name, ratio))
        assertTrue("$name is only $ratio", ratio >= least)
    }

    @Test
    fun everyTextIsReadableOnWhatIsBehindIt() {
        // No text is ever placed on a plate: the cards and pages keep it on the wall.
        stages.forEach { readable("${it.name} wall", it.text, it.wall) }
        for ((name, theme) in listOf("light" to lightTheme, "dark" to darkTheme)) {
            for (ground in listOf(theme.background, theme.surface)) {
                readable("$name text", theme.text, ground)
                readable("$name muted", theme.muted, ground)
                readable("$name danger", theme.danger, ground)
            }
            readable("$name button", theme.onMain, theme.main)
        }
        readable("danger button", WHITE, RED)
        readable("waiting button", WHITE, INK)
        val whitest = over(CAMERA_SCRIM, WHITE)
        readable("camera over white", WHITE, whitest)
        readable("camera mode off", WHITE, over(0x33FFFFFF, whitest))
        readable("camera mode on", INK, WHITE)
    }

    @Test
    fun newObjectsTakeTheLeastUsedColour() {
        assertEquals(0, nextLook(emptyList()))
        assertEquals(1, nextLook(listOf(0)))
        assertEquals(0, nextLook(listOf(0, 1, 2, 3, 4)))
        assertEquals(3, nextLook(listOf(0, 1, 2, 4, 0)))
        assertEquals(0, nextLook(listOf(-1, 99)))
    }

    @Test
    fun openingChangesColoursWithEveryObjectAndItsRingNeverFinishesByItself() {
        repeat(40) { assertTrue(castStage(it) != castStage(it + 1)) }
        var before = 0f
        repeat(12) {
            assertTrue(enteringPart(it) > before && enteringPart(it) < 1f)
            before = enteringPart(it)
        }
    }
}
