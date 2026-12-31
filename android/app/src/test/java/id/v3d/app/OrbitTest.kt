package id.v3d.app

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
    fun matrixHelperMatchesThePhone() {
        assertEquals(90f, cameraHeading(pose(90.0, 30.0))!!, 0.1f)
        assertEquals(30f, cameraPitch(pose(90.0, 30.0)), 0.1f)
        assertNull(cameraHeading(pose(0.0, 90.0)))
    }

    @Test
    fun slowFullCircleCountsAcrossTheWrap() {
        val orbit = Orbit()
        orbit.run(46.0, 8.0)
        assertEquals(368f, orbit.degrees, 0.5f)
        assertEquals(36, java.lang.Long.bitCount(orbit.segments))
        assertFalse(orbit.fast)
        assertTrue(orbit.leftward)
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
        assertEquals("Jaga benda utuh di layar", orbit.hint(0))
        assertEquals("Kelilingi benda atau putar alasnya", orbit.hint(6))
        orbit.run(2.0, down = 5.0)
        assertEquals("Angkat HP sedikit", orbit.hint(2))
        orbit.run(2.0, 50.0, down = 5.0)
        assertEquals("Pelan sedikit", orbit.hint(6))
        orbit.run(3.0, down = 80.0)
        assertEquals("Turunkan HP sedikit", orbit.hint(9))
        // Two seconds, so the jump back down has left the speed window.
        orbit.run(2.0)
        assertEquals("Pelan, terus ke kiri", orbit.hint(11))
    }

    @Test
    fun oneLapAtTwentyDegreesIsEnough() {
        val orbit = Orbit()
        assertEquals("Merekam", orbit.title())
        orbit.run(10.1, -18.0, down = 20.0)
        assertEquals("Kelilingi benda", orbit.title())
        assertEquals(0.5f, orbit.lapPart, 0.04f)
        assertFalse(orbit.leftward)
        assertEquals("Pelan, terus ke kanan", orbit.hint(10))
        assertTrue(orbit.shortfall()!!.first.endsWith("sisi terekam"))

        orbit.run(12.0, -18.0, down = 20.0)
        assertEquals("Putaran lengkap", orbit.title())
        assertEquals("Sudah cukup, lanjut kalau mau", orbit.hint(22))
        assertEquals(Height.GOOD, orbit.height)
        assertNull(orbit.shortfall())

        orbit.run(20.0, -18.0, down = 20.0)
        assertEquals(2, orbit.lap)
        assertEquals(1f, orbit.lapPart, 0f)
        assertNull(orbit.shortfall())
    }

    @Test
    fun passingABadSideDoesNotFillItAndASecondPassRepairsIt() {
        val orbit = Orbit()
        fun turn(seconds: Int, quality: PictureQuality) {
            repeat(seconds * 3) {
                orbit.run(0.35, 12.0, down = 20.0)
                orbit.picture(Coverage.Sample(quality), millis)
            }
        }
        turn(10, PictureQuality.GOOD)
        turn(5, PictureQuality.BLURRED)
        assertEquals("Ada sisi yang buram, lewati sekali lagi", orbit.hint(15))
        turn(16, PictureQuality.GOOD)
        assertTrue(orbit.degrees >= 360)
        assertTrue(orbit.lapPart < 1)
        assertEquals("Ada sisi yang buram, lewati sekali lagi", orbit.hint(31))
        assertTrue(orbit.shortfall() != null)

        turn(30, PictureQuality.GOOD)
        assertEquals(1f, orbit.lapPart, 0f)
        assertNull(orbit.shortfall())
    }

    @Test
    fun fastHeadingChangesLeaveGapsEvenBeforeTheSpeedWarning() {
        val orbit = Orbit()
        orbit.run(0.7, 65.0)
        assertFalse(orbit.fast)
        assertEquals(0L, orbit.segments)
        orbit.run(2.0, 12.0)
        assertTrue(orbit.segments != 0L)
    }

    @Test
    fun missingPicturesResumeHeadingOnlyAfterTheBadSampleExpires() {
        val orbit = Orbit()
        orbit.run(1.0, 12.0)
        orbit.picture(Coverage.Sample(PictureQuality.DARK), millis)
        val previouslyCovered = orbit.segments
        assertEquals("Cahayanya kurang, cari tempat lebih terang", orbit.hint(1))
        orbit.run(0.5, 12.0)
        assertEquals(previouslyCovered, orbit.segments)
        orbit.run(3.0, 12.0)
        assertTrue(orbit.segments != previouslyCovered)
    }

    @Test
    fun aPhoneThatStaysPutUsesTheTimeFallback() {
        val orbit = Orbit()
        orbit.run(8.0, 1.0)
        assertEquals("Kelilingi benda atau putar alasnya", orbit.hint(8))
        orbit.run(7.0, -1.0)
        assertTrue(orbit.still)
        assertEquals("Alas diputar", orbit.title())
        assertEquals("Putar alas pelan. Dua atau tiga putaran membantu", orbit.hint(15))
        assertTrue(orbit.shortfall() != null)
        orbit.run(30.0)
        assertEquals("Boleh berhenti kalau alas sudah satu putaran", orbit.hint(45))
        assertNull(orbit.shortfall())
        orbit.run(10.0, 8.0)
        assertFalse(orbit.still)
        assertEquals("Kelilingi benda", orbit.title())
    }

    @Test
    fun matTimerPausesOnStaticOrBadPictures() {
        val orbit = Orbit()
        orbit.run(14.0)
        val part = orbit.matPart
        repeat(30) {
            orbit.picture(Coverage.Sample(PictureQuality.GOOD, matMotion = false), millis)
            orbit.run(0.3)
        }
        assertEquals(part, orbit.matPart, 0.001f)
        repeat(30) {
            orbit.picture(Coverage.Sample(PictureQuality.BLURRED), millis)
            orbit.run(0.3)
        }
        assertEquals(part, orbit.matPart, 0.001f)
        orbit.picture(Coverage.Sample(PictureQuality.GOOD, matMotion = true), millis)
        orbit.run(0.3)
        assertTrue(orbit.matPart > part)
    }

    @Test
    fun stoppingBeforeAnythingIsKnownDoesNotWarn() = assertNull(Orbit().shortfall())
}
