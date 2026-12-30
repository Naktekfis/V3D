package id.abadi3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class MotionTest {
    private fun Motion.run(seconds: Float, frame: Float = 1f / 60): Long? {
        var next: Long? = 0
        repeat((seconds / frame).toInt()) { next = step(frame) }
        return next
    }

    @Test
    fun springArrivesWithoutOvershootAtAnyFrameRate() {
        for (frame in listOf(1f / 120, 1f / 60, 0.25f)) {
            val damper = Damper(0f, 0.02f).apply { goal = 90f }
            var before = 0f
            repeat((2 / frame).toInt()) {
                damper.step(frame)
                assertTrue(damper.value >= before && damper.value <= 90f)
                before = damper.value
            }
            assertTrue(damper.settled)
        }
    }

    @Test
    fun flingKeepsTurningAndSlowsDown() {
        val motion = Motion(animated = true, hopping = false).apply { toggleSpin() }
        motion.grab()
        val start = motion.yaw
        motion.release(360f)
        motion.run(0.1f)
        val first = motion.yaw - start
        motion.run(1f)
        val before = motion.yaw
        motion.run(0.1f)
        val later = motion.yaw - before
        assertTrue("$first", first in 28f..36f)
        assertTrue("$later", later > 0 && later < first / 3)
        assertNull(motion.run(12f))
        assertEquals(start + 360f / Damper.COAST, motion.yaw, 0.1f)
    }

    @Test
    fun touchStopsAFling() {
        val motion = Motion(animated = true, hopping = false)
        motion.release(500f)
        motion.run(0.2f)
        motion.grab()
        val held = motion.yaw
        motion.run(5f)
        assertEquals(held, motion.yaw, 0f)
    }

    @Test
    fun turnsByItselfAfterThreeSecondsAtModelViewerSpeed() {
        val motion = Motion(animated = true, hopping = false)
        val start = motion.yaw
        assertTrue(motion.run(2.8f)!! in 1..400)
        assertEquals(start, motion.yaw, 0f)
        motion.run(0.4f)
        val turning = motion.yaw
        assertEquals(0L, motion.run(2f))
        assertEquals(2 * 180f / 32, motion.yaw - turning, 0.2f)
    }

    @Test
    fun sleepsWhenStillAndTurningIsOff() {
        val motion = Motion(animated = true, hopping = false).apply { toggleSpin() }
        assertFalse(motion.spinning)
        assertNull(motion.run(5f))
        motion.jump()
        assertEquals(0L, motion.step(0.1f))
        assertTrue(motion.run(0.2f) == 0L && motion.hop.height > 0.5f)
        assertNull(motion.run(1f))
    }

    @Test
    fun withoutAnimationsNothingMovesByItselfButTheFingerStillWorks() {
        for (hopping in listOf(true, false)) {
            val motion = Motion(animated = false, hopping = hopping)
            val start = motion.yaw
            assertNull(motion.step(10f))
            motion.jump()
            motion.release(500f)
            assertNull(motion.step(1f))
            assertEquals(start, motion.yaw, 0f)
            motion.drag(30f, 0f)
            motion.zoomBy(2f)
            motion.fill(0.5f)
            assertEquals(start + 30f, motion.yaw, 0.001f)
            assertEquals(2f, motion.zoom, 0f)
            assertEquals(0.5f, motion.ring, 0f)
            motion.toggleSpin()
            assertEquals(start + 75f, motion.yaw, 0.001f)
            assertNull(motion.step(1f))
        }
    }

    @Test
    fun mascotHopsAndRests() {
        val motion = Motion(animated = true, hopping = true)
        assertTrue(motion.step(0.1f)!! > 1000)
        motion.run(1.6f)
        assertEquals(0L, motion.run(0.25f))
        assertTrue(motion.hop.height > 0.2f)
    }

    @Test
    fun viewNeverGoesBelowTheFloor() {
        val motion = Motion(animated = false, hopping = false)
        motion.drag(0f, -500f)
        assertEquals(Motion.LOWEST, motion.pitch, 0f)
        motion.drag(0f, 500f)
        assertEquals(Motion.HIGHEST, motion.pitch, 0f)
    }

    @Test
    fun arrivingObjectsGrowAndTheRingDoesNotStopTheTurning() {
        val motion = Motion(animated = true, hopping = false, delay = 0.4f, speed = 40f)
        motion.arrive()
        assertTrue(motion.grown < 0.5f)
        motion.run(1f)
        assertEquals(1f, motion.grown, 0.01f)
        motion.fill(1f)
        val before = motion.yaw
        motion.run(0.5f)
        assertEquals(20f, motion.yaw - before, 1f)
        val still = Motion(animated = false, hopping = false)
        still.arrive()
        assertEquals(1f, still.grown, 0f)
        assertNull(still.step(1f))
    }
}
