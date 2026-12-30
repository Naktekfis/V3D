package id.abadi3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.cos
import kotlin.math.sin

class OrbitTest {
    /** Device-to-world matrix of an upright phone whose back camera has this heading and downward pitch. */
    private fun pose(heading: Double, down: Double = 45.0): FloatArray {
        val h = Math.toRadians(heading)
        val d = Math.toRadians(down)
        return doubleArrayOf(
            cos(h), sin(d) * sin(h), -sin(h) * cos(d),
            -sin(h), sin(d) * cos(h), -cos(h) * cos(d),
            0.0, cos(d), sin(d)
        ).map { it.toFloat() }.toFloatArray()
    }

    private var heading = 0.0
    private var millis = 0L

    private fun Orbit.run(seconds: Double, degreesPerSecond: Double = 0.0, down: Double = 45.0) {
        repeat((seconds * 20).toInt()) {
            millis += 50
            heading += degreesPerSecond / 20
            add(pose(heading, down), millis)
        }
    }

    @Test
    fun guideFitsPortraitPreviewWhenLargeTextMakesThePaneWide() {
        val corners = guideCorners(1080, 720, 4f / 3, landscape = false)
        assertEquals(307.8f, corners.left, 0.1f)
        assertEquals(37.8f, corners.top, 0.1f)
        assertEquals(48.6f, corners.arm, 0.1f)
    }

    @Test
    fun guideFitsLandscapePreviewEvenInATallPane() {
        val corners = guideCorners(700, 1000, 16f / 9, landscape = true)
        assertEquals(27.56f, corners.left, 0.1f)
        assertEquals(330.69f, corners.top, 0.1f)
    }

    @Test
    fun matrixHelperMatchesThePhone() {
        assertEquals(90f, cameraHeading(pose(90.0, 30.0))!!, 0.1f)
        assertEquals(30f, cameraPitch(pose(90.0, 30.0)), 0.1f)
        assertNull(cameraHeading(pose(0.0, 90.0)))
    }

    @Test
    fun slowFullCircleCountsAcrossTheWrap() {
        val orbit = Orbit()
        orbit.run(46.0, 8.0)
        assertEquals(360f, orbit.degrees, 0.1f)
        assertFalse(orbit.fast)
        assertEquals("Satu putaran penuh. Boleh selesai atau putar sekali lagi", orbit.hint(46))
    }

    @Test
    fun goingBackAndForthDoesNotAddUp() {
        val orbit = Orbit()
        repeat(10) {
            orbit.run(1.0, 20.0)
            orbit.run(1.0, -20.0)
        }
        assertEquals(20f, orbit.degrees, 1.1f)
    }

    @Test
    fun speedWarnsAbove35AndClearsBelow25() {
        val orbit = Orbit()
        orbit.run(3.0, 34.0)
        assertFalse(orbit.fast)
        // A camera looking 45 degrees down still turns by the full heading rate.
        orbit.run(2.0, 40.0)
        assertTrue(orbit.fast)
        orbit.run(2.0, 30.0)
        assertTrue(orbit.fast)
        orbit.run(2.0, 20.0)
        assertFalse(orbit.fast)
    }

    @Test
    fun aShortJerkIsNotSpeed() {
        val orbit = Orbit()
        orbit.run(2.0)
        orbit.run(0.2, 60.0)
        orbit.run(0.2, -60.0)
        assertFalse(orbit.fast)
    }

    @Test
    fun heightNeedsToLastAndHasHysteresis() {
        val orbit = Orbit()
        orbit.run(1.0, down = 5.0)
        assertEquals(Height.GOOD, orbit.height)
        orbit.run(1.0, down = 5.0)
        assertEquals(Height.LOW, orbit.height)
        orbit.run(2.0, down = 13.0)
        assertEquals(Height.LOW, orbit.height)
        orbit.run(0.1, down = 20.0)
        assertEquals(Height.GOOD, orbit.height)
        orbit.run(2.0, down = 13.0)
        assertEquals(Height.GOOD, orbit.height)
        orbit.run(2.0, down = 80.0)
        assertEquals(Height.HIGH, orbit.height)
        orbit.run(1.0, down = 72.0)
        assertEquals(Height.HIGH, orbit.height)
        orbit.run(0.1, down = 60.0)
        assertEquals(Height.GOOD, orbit.height)
    }

    @Test
    fun oneHintAtATimeBySeverity() {
        val orbit = Orbit()
        assertEquals("Jaga benda utuh di dalam bingkai", orbit.hint(0))
        assertEquals("Rekam 40 sampai 60 detik", orbit.hint(6))
        orbit.run(2.0, down = 5.0)
        assertEquals("Angkat HP, lihat sedikit dari atas", orbit.hint(2))
        orbit.run(2.0, 50.0, down = 5.0)
        assertEquals("Pelan sedikit", orbit.hint(6))
        orbit.run(3.0, down = 80.0)
        assertEquals("Turunkan HP sedikit", orbit.hint(9))
        // Two seconds, so the jump back down has left the speed window.
        orbit.run(2.0)
        assertEquals("Kelilingi benda", orbit.hint(11))
    }
}
