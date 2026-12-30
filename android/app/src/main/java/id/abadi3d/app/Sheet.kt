package id.abadi3d.app

import android.app.Dialog
import android.content.Context
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat

internal class Choice(val label: String, val kind: Kind = Kind.QUIET, val run: () -> Unit = {}) {
    enum class Kind { MAIN, DANGER, QUIET }
}

/** Bottom sheet: a title, what will happen, and buttons that name their action. Back and the scrim only close it. */
internal class Sheet(
    context: Context, private val look: Look, private val title: String, private val body: String,
    private val choices: List<Choice>
) : Dialog(context, R.style.SheetTheme) {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setTitle(title)
        val window = checkNotNull(window)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        if (android.os.Build.VERSION.SDK_INT >= 28) window.attributes = window.attributes.apply {
            layoutInDisplayCutoutMode = android.view.WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        WindowCompat.getInsetsController(window, window.decorView).isAppearanceLightNavigationBars = !look.dark
        val theme = look.theme
        val content = look.column().apply {
            setPadding(look.dp(20), look.dp(22), look.dp(20), look.dp(16))
            addView(look.text(title, 22, theme.text, 800).apply { ViewCompat.setAccessibilityHeading(this, true) })
            if (body.isNotBlank()) addView(look.text(body, 16, theme.text).apply {
                setLineSpacing(0f, 1.15f)
                setPadding(0, look.dp(6), 0, 0)
            })
            addView(View(context), LinearLayout.LayoutParams(MATCH_PARENT, look.dp(10)))
            choices.forEach { choice ->
                val run = {
                    dismiss()
                    choice.run()
                }
                addView(when (choice.kind) {
                    Choice.Kind.MAIN -> look.button(choice.label, run = run)
                    Choice.Kind.DANGER -> look.button(choice.label, RED, WHITE, run)
                    Choice.Kind.QUIET -> look.quiet(choice.label, run)
                })
            }
        }
        val panel = ScrollView(context).apply {
            val round = look.dp(28).toFloat()
            background = look.shape(theme.surface, 0).apply {
                cornerRadii = floatArrayOf(round, round, round, round, 0f, 0f, 0f, 0f)
            }
            isClickable = true
            addView(content)
        }
        val scrim = FrameLayout(context).apply {
            setBackgroundColor(0xAA3E3660.toInt())
            setOnClickListener { cancel() }
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            val wide = minOf(resources.displayMetrics.widthPixels, look.dp(560))
            addView(panel, FrameLayout.LayoutParams(wide, WRAP_CONTENT, Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL))
        }
        ViewCompat.setOnApplyWindowInsetsListener(scrim) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            view.setPadding(0, bars.top + look.dp(24), 0, 0)
            content.setPadding(look.dp(20), look.dp(22), look.dp(20), look.dp(16) + bars.bottom)
            insets
        }
        setContentView(scrim)
        window.setLayout(MATCH_PARENT, MATCH_PARENT)
        panel.translationY = look.dp(320).toFloat()
        panel.animate().translationY(0f).setDuration(220)
            .setInterpolator(android.view.animation.DecelerateInterpolator(2f)).start()
    }
}
