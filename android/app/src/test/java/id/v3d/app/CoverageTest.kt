package id.v3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class CoverageTest {
    private fun luma(value: (Int, Int) -> Int) = ByteArray(SAMPLE_SIDE * SAMPLE_SIDE) {
        value(it % SAMPLE_SIDE, it / SAMPLE_SIDE).toByte()
    }

    @Test
    fun comparesLightAndDetailWithRecentFrames() {
        val coverage = Coverage()
        val sharp = luma { x, y -> if ((x / 4 + y / 4) % 2 == 0) 200 else 100 }
        repeat(10) {
            assertEquals(PictureQuality.GOOD, coverage.add(sharp, it * 333L).quality)
        }
        val dim = luma { x, y -> if ((x / 4 + y / 4) % 2 == 0) 90 else 45 }
        assertEquals(PictureQuality.DARK, coverage.add(dim, 3330).quality)
        val blurred = luma { x, _ -> 100 + x }
        assertEquals(PictureQuality.BLURRED, coverage.add(blurred, 3663).quality)
    }

    @Test
    fun exposureShiftAloneIsNotMatMovement() {
        val coverage = Coverage()
        val start = luma { x, _ -> if (x % 24 < 12) 170 else 80 }
        val brighter = luma { x, _ -> if (x % 24 < 12) 190 else 100 }
        val rotated = luma { _, y -> if (y % 24 < 12) 190 else 100 }
        coverage.add(start, 0)
        assertFalse(coverage.add(brighter, 333).matMotion)
        assertTrue(coverage.add(rotated, 666).matMotion)
    }
}
