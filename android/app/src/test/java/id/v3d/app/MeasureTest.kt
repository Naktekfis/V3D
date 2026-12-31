package id.v3d.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class MeasureTest {
    private fun of(json: String) = Measure.of(JSONObject(json))

    @Test
    fun showsOnlyMeasuredObjects() {
        assertNull(of("{}"))
        assertNull(of("""{"size_mm": null, "volume_ml": null}"""))
        assertNull(of("""{"size_mm": [70, 30]}"""))
        assertNull(of("""{"size_mm": [70, 30, 0]}"""))
        assertNull(of("""{"size_mm": [70, "x", 110]}"""))
    }

    @Test
    fun writesSizesInCentimetres() {
        val measure = of("""{"size_mm": [110.04, 70.0, 30.46], "volume_ml": 231.4}""")!!
        assertEquals("11 × 7 × 3 cm", measure.size)
        assertEquals("230 ml", measure.volume)
        assertEquals("Panjang 11 cm\nLebar 7 cm\nTinggi 3 cm\nVolume sekitar 230 ml", measure.details)
    }

    @Test
    fun roundsVolumes() {
        fun volume(value: String) = of("""{"size_mm": [1, 1, 1], "volume_ml": $value}""")!!.volume
        assertEquals("4,3 ml", volume("4.26"))
        assertEquals("10 ml", volume("10.2"))
        assertEquals("1 liter", volume("996"))
        assertEquals("1,2 liter", volume("1234.5"))
        assertEquals("13 liter", volume("12600"))
        assertNull(volume("0.4"))
        assertNull(volume("null"))
    }

    @Test
    fun keepsSizesOfOlderResults() {
        val measure = of("""{"size_mm": [300.2, 85.5, 110]}""")!!
        assertEquals("30 × 8,6 × 11 cm", measure.size)
        assertEquals("Panjang 30 cm\nLebar 8,6 cm\nTinggi 11 cm", measure.details)
    }

    @Test
    fun aTurnedBoxKeepsItsLengthAndWidth() {
        for (degrees in listOf(0.0, 30.0, 45.0, 100.0)) {
            val cos = Math.cos(Math.toRadians(degrees)).toFloat()
            val sin = Math.sin(Math.toRadians(degrees)).toFloat()
            val corners = listOf(-2f, 2f).flatMap { x -> listOf(-1f, 1f).flatMap { z -> listOf(0f, 3f).flatMap { y ->
                listOf(x * cos - z * sin, y, x * sin + z * cos)
            } } }
            val (length, width, height) = caliper(corners.toFloatArray())
            assertEquals(4f, length, 0.05f)
            assertEquals(2f, width, 0.05f)
            assertEquals(3f, height, 0f)
        }
    }
}
