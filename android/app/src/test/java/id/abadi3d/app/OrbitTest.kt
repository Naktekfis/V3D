package id.abadi3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class OrbitTest {
    private fun heading(degrees: Int) = ((degrees + 180) % 360 - 180).toFloat()

    @Test
    fun slowFullCircleCountsAcrossTheWrap() {
        val orbit = Orbit()
        for (second in 0..45) orbit.add(heading(second * 8), second * 1000L)
        assertEquals(360f, orbit.degrees, 0.1f)
        assertFalse(orbit.fast)
    }

    @Test
    fun goingBackAndForthDoesNotAddUp() {
        val orbit = Orbit()
        for (step in 0..100) orbit.add(if (step % 2 == 0) 0f else 20f, step * 1000L)
        assertEquals(20f, orbit.degrees, 0.1f)
    }

    @Test
    fun fastTurningWarnsUntilItSlowsDown() {
        val orbit = Orbit()
        for (second in 0..3) orbit.add(second * 30f, second * 1000L)
        assertTrue(orbit.fast)
        orbit.add(98f, 4000)
        assertFalse(orbit.fast)
    }

    @Test
    fun headingIsUnknownLookingStraightDown() {
        assertNull(cameraHeading(floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f)))
        assertEquals(90f, cameraHeading(floatArrayOf(0f, 0f, -1f, -1f, 0f, 0f, 0f, 1f, 0f))!!, 0.1f)
    }
}
