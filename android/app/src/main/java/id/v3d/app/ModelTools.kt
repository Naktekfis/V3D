package id.v3d.app

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.ColorMatrix
import android.graphics.ColorMatrixColorFilter
import android.graphics.Paint
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream

internal val originalTidy = Tidy(List(3) { 0f }, List(3) { 1f }, 0f, 0f, 1f)

internal val Tidy.hasCut get() = low != originalTidy.low || high != originalTidy.high

internal fun Tidy.json() = JSONObject()
    .put("low", JSONArray(low)).put("high", JSONArray(high))
    .put("tiltX", tiltX.toDouble()).put("tiltZ", tiltZ.toDouble()).put("light", light.toDouble())

internal fun readTidy(json: JSONObject): Tidy {
    fun bounds(key: String) = json.getJSONArray(key).let { array -> List(3) { array.getDouble(it).toFloat() } }
    return Tidy(bounds("low"), bounds("high"), json.getDouble("tiltX").toFloat(),
        json.getDouble("tiltZ").toFloat(), json.getDouble("light").toFloat())
}

// From the front the camera sees +Z; +X points right and +Y points up.
internal enum class CutSide(val label: String, private val axis: Int, private val fromHigh: Boolean) {
    BOTTOM("Bawah", 1, false), TOP("Atas", 1, true),
    LEFT("Kiri", 0, false), RIGHT("Kanan", 0, true),
    FRONT("Depan", 2, true), BACK("Belakang", 2, false);

    fun amount(tidy: Tidy) = if (fromHigh) 1f - tidy.high[axis] else tidy.low[axis]
    fun maximum(tidy: Tidy) = (if (fromHigh) 1f - tidy.low[axis] else tidy.high[axis]) - 0.05f
    fun apply(tidy: Tidy, amount: Float): Tidy {
        val value = amount.coerceIn(0f, maximum(tidy).coerceAtLeast(0f))
        return if (fromHigh) tidy.copy(high = tidy.high.mapIndexed { i, old -> if (i == axis) 1f - value else old })
        else tidy.copy(low = tidy.low.mapIndexed { i, old -> if (i == axis) value else old })
    }
}

internal fun Mesh.dimensions(): List<Float> {
    val low = FloatArray(3) { Float.POSITIVE_INFINITY }
    val high = FloatArray(3) { Float.NEGATIVE_INFINITY }
    positions.forEachIndexed { index, value ->
        val axis = index % 3
        low[axis] = minOf(low[axis], value)
        high[axis] = maxOf(high[axis], value)
    }
    return List(3) { high[it] - low[it] }
}

internal fun litJpeg(jpeg: ByteArray, light: Float): ByteArray {
    if (light == 1f) return jpeg
    val input = checkNotNull(BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size))
    try {
        val output = Bitmap.createBitmap(input.width, input.height, Bitmap.Config.ARGB_8888)
        try {
            val paint = Paint().apply {
                colorFilter = ColorMatrixColorFilter(ColorMatrix().apply { setScale(light, light, light, 1f) })
            }
            Canvas(output).drawBitmap(input, 0f, 0f, paint)
            return ByteArrayOutputStream().use {
                check(output.compress(Bitmap.CompressFormat.JPEG, 92, it))
                it.toByteArray()
            }
        } finally {
            output.recycle()
        }
    } finally {
        input.recycle()
    }
}

internal fun printHeightMm(input: String): Float? {
    val number = input.trim()
    if (!Regex("[0-9]+([,.][0-9]+)?").matches(number)) return null
    return number.replace(',', '.').toFloatOrNull()?.takeIf { it in 1f..50f }?.times(10f)
}
