package id.v3d.app

import android.animation.ValueAnimator
import android.content.Context
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Canvas
import android.graphics.ColorFilter
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.drawable.Drawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.animation.OvershootInterpolator
import android.widget.ImageButton
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.core.graphics.PathParser

// Colours come from A Dictionary of Color Combinations (Sanzo Wada). The app frame is combination 339.
internal const val INK = 0xFF3E3660.toInt()
internal const val ORANGE = 0xFFE45B1E.toInt()
internal const val SKY = 0xFFC4DAE5.toInt()
internal const val WHITE = 0xFFFFFFFF.toInt()
internal const val RED = 0xFFB7381A.toInt()
internal const val CAMERA = 0xFF22262B.toInt()
internal const val CAMERA_SCRIM = 0xD022262B.toInt()

internal data class Stage(val name: String, val wall: Int, val plate: Int, val text: Int)

/** Combinations 263, 271, 307, 126 and 345. Item.look is an index in this list, so only ever append. */
internal val stages = listOf(
    Stage("Aprikot", 0xFFFBBF8A.toInt(), 0xFFB74219.toInt(), 0xFF3C393B.toInt()),
    Stage("Hijau", 0xFF9ED3B8.toInt(), 0xFF319199.toInt(), 0xFF2E3131.toInt()),
    Stage("Ungu", 0xFFCBBFE7.toInt(), 0xFFAB69B5.toInt(), 0xFF491A36.toInt()),
    Stage("Kuning", 0xFFF4B527.toInt(), 0xFF1C2E82.toInt(), 0xFF1C2E82.toInt()),
    Stage("Toska", 0xFF65CBCA.toInt(), 0xFF5B319E.toInt(), 0xFF272D29.toInt())
)

/** The least used colours, so neighbours in the collection differ. Unassigned and unknown values are ignored. */
internal fun nextLook(used: List<Int>) = stages.indices.minBy { look -> used.count { it == look } }

internal data class Theme(
    val background: Int, val surface: Int, val text: Int, val muted: Int,
    val main: Int, val onMain: Int, val danger: Int, val plate: Int
)

internal val lightTheme = Theme(0xFFE9F1F6.toInt(), WHITE, INK, 0xFF5D5680.toInt(), INK, WHITE, RED, SKY)
internal val darkTheme = Theme(0xFF1C1930.toInt(), 0xFF2B2645.toInt(), SKY, 0xFFA5B8C8.toInt(),
    SKY, INK, 0xFFFFB199.toInt(), INK)

/** Stroked 24dp icon with round ends. */
internal enum class Icon(val path: String) {
    BACK("M15 5l-7 7 7 7"),
    SETTINGS("M4 7h9.4M18.6 7H20M4 17h1.4M10.600 17H20M18.600 7a2.600 2.600 0 1 1 -5.200 0a2.600 2.600 0 1 1 5.200 0M10.600 17a2.600 2.600 0 1 1 -5.200 0a2.600 2.600 0 1 1 5.200 0"),
    SHARE("M12 15V4M8 8l4-4 4 4M5 13v6h14v-6"),
    FLASH("M13 3L6 13h5l-1 8 7-10h-5z"),
    HELP("M21 12a9 9 0 1 1 -18 0a9 9 0 1 1 18 0M9.500 9.500a2.500 2.500 0 1 1 3.700 2.200c-0.800 0.500-1.200 1-1.200 1.800M12 16.800v0.010"),
    TURN("M20 12a8 8 0 1 1-2.500-5.800M20 3v4h-4"),
    HOP("M5 20h14M12 15V4M8 8l4-4 4 4"),
    TIDY("M4 7h16M4 12h16M4 17h16M9 5v4M15 10v4M10 15v4"),
    ROOM("M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3zM4 7.5l8 4.5 8-4.5M12 12v9"),
    PHOTO("M6 7h2l1.500-3h5L16 7h2a3 3 0 0 1 3 3v7a3 3 0 0 1-3 3H6a3 3 0 0 1-3-3v-7a3 3 0 0 1 3-3zM15.500 13.500a3.500 3.500 0 1 1 -7 0a3.500 3.500 0 1 1 7 0"),
    MORE("M5 12v0.010M12 12v0.010M19 12v0.010")
}

private class IconDrawable(icon: Icon, private val size: Int, color: Int) : Drawable() {
    private val path = PathParser.createPathFromPathData(icon.path)
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeWidth = if (icon == Icon.MORE) 3f else 2f
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        this.color = color
    }

    override fun draw(canvas: Canvas) {
        canvas.save()
        canvas.translate(bounds.left.toFloat(), bounds.top.toFloat())
        canvas.scale(bounds.width() / 24f, bounds.height() / 24f)
        canvas.drawPath(path, paint)
        canvas.restore()
    }

    override fun getIntrinsicWidth() = size
    override fun getIntrinsicHeight() = size
    override fun setAlpha(alpha: Int) { paint.alpha = alpha }
    override fun setColorFilter(filter: ColorFilter?) { paint.colorFilter = filter }
    @Deprecated("Drawable requires it")
    override fun getOpacity() = PixelFormat.TRANSLUCENT
}

/** View helpers that share one theme, one typeface and one set of shapes. */
internal class Look(private val context: Context) {
    val dark = context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK ==
        Configuration.UI_MODE_NIGHT_YES
    val theme = if (dark) darkTheme else lightTheme
    private val density get() = context.resources.displayMetrics.density

    fun dp(value: Int) = (value * density + 0.5f).toInt()

    fun column() = LinearLayout(context).apply { orientation = LinearLayout.VERTICAL }
    fun row() = LinearLayout(context).apply { gravity = Gravity.CENTER_VERTICAL }

    fun text(value: String, size: Int, tint: Int = theme.text, weight: Int = 500) = TextView(context).apply {
        text = value
        setTextColor(tint)
        type(this, size, weight)
    }

    fun type(view: TextView, size: Int, weight: Int) {
        view.textSize = size.toFloat()
        view.typeface = context.resources.getFont(R.font.gabarito)
        view.setFontVariationSettings("'wght' $weight")
    }

    fun shape(fill: Int, radius: Int) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(radius).toFloat()
    }

    fun ripple(tint: Int, content: Drawable?, radius: Int) =
        RippleDrawable(ColorStateList.valueOf(tint and 0xFFFFFF or 0x33000000), content, shape(WHITE, radius))

    fun icon(icon: Icon, tint: Int, size: Int = 24): Drawable = IconDrawable(icon, dp(size), tint)

    fun iconButton(icon: Icon, label: String, tint: Int, run: () -> Unit) = ImageButton(context).apply {
        contentDescription = label
        scaleType = ImageView.ScaleType.CENTER
        setImageDrawable(icon(icon, tint))
        background = ripple(tint, null, 24)
        layoutParams = LinearLayout.LayoutParams(dp(48), dp(48))
        pressMotion(this)
        setOnClickListener { run() }
    }

    /** One filled button per screen or sheet; [fill] null gives the quiet text variant. */
    fun button(label: String, fill: Int? = theme.main, tint: Int = theme.onMain, run: () -> Unit) =
        text(label, 17, tint, 700).apply {
            gravity = Gravity.CENTER
            minHeight = dp(54)
            setPadding(dp(20), dp(12), dp(20), dp(12))
            background = ripple(tint, fill?.let { shape(it, 27) }, 27)
            layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(8) }
            asButton(this)
            setOnClickListener { run() }
        }

    fun quiet(label: String, run: () -> Unit) = button(label, null, theme.text, run)

    fun asButton(view: View) {
        pressMotion(view)
        view.isFocusable = true
        view.accessibilityDelegate = object : View.AccessibilityDelegate() {
            override fun onInitializeAccessibilityNodeInfo(host: View, info: android.view.accessibility.AccessibilityNodeInfo) {
                super.onInitializeAccessibilityNodeInfo(host, info)
                info.className = android.widget.Button::class.java.name
            }
        }
    }

    private fun pressMotion(view: View) {
        view.setOnTouchListener { target, event ->
            if (ValueAnimator.areAnimatorsEnabled()) {
                when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> target.animate().scaleX(0.97f).scaleY(0.97f)
                        .setDuration(70).setInterpolator(null)
                    MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> target.animate().scaleX(1f).scaleY(1f)
                        .setDuration(220).setInterpolator(OvershootInterpolator(1.2f))
                }
            } else {
                target.animate().cancel()
                target.scaleX = 1f
                target.scaleY = 1f
            }
            false
        }
        view.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(view: View) = Unit

            override fun onViewDetachedFromWindow(view: View) {
                view.animate().cancel()
                view.scaleX = 1f
                view.scaleY = 1f
            }
        })
    }
}
