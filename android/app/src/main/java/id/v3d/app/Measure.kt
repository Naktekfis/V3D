package id.v3d.app

import java.util.Locale
import kotlin.math.log10
import kotlin.math.pow
import kotlin.math.roundToLong
import org.json.JSONObject

/** Real size of an object that was filmed on a printed mat. */
class Measure private constructor(private val sides: List<Double>, private val millilitres: Double?) {
    val heightMm get() = sides[2]
    val heightCmText get() = centimetres(heightMm)
    val size get() = sides.joinToString(" × ", postfix = " cm", transform = ::centimetres)

    /** Silhouettes give an estimate, so no more than two digits that mean something. */
    val volume get() = millilitres?.let {
        val step = 10.0.pow(log10(it).toInt() - 1)
        val rounded = if (it < 10) it else (it / step).roundToLong() * step
        if (rounded < 1000) "${number(rounded)} ml" else "${number(rounded / 1000)} liter"
    }

    val details get() = listOf("Panjang", "Lebar", "Tinggi").zip(sides) { name, side -> "$name ${centimetres(side)} cm" }
        .plus(listOfNotNull(volume?.let { "Volume sekitar $it" })).joinToString("\n")

    internal fun tidied(sizeMm: List<Float>, cut: Boolean): Measure =
        Measure(listOf(sizeMm[0].toDouble(), sizeMm[2].toDouble(), sizeMm[1].toDouble()),
            millilitres.takeUnless { cut })

    companion object {
        /** Null without a mat: features alone do not tell how large an object is. */
        fun of(metrics: JSONObject): Measure? {
            val sizes = metrics.optJSONArray("size_mm") ?: return null
            val sides = List(sizes.length()) { sizes.optDouble(it) }
            if (sides.size != 3 || !sides.all { it.isFinite() && it > 0 }) return null
            return Measure(sides, metrics.optDouble("volume_ml").takeIf { it.isFinite() && it >= 1 })
        }

        private fun centimetres(millimetres: Double) = number(millimetres / 10)

        private fun number(value: Double) =
            String.format(Locale.ROOT, "%.1f", value).removeSuffix(".0").replace('.', ',')
    }
}
