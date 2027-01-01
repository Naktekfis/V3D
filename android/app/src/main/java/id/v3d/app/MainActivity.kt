package id.v3d.app

import android.Manifest
import android.animation.Animator
import android.animation.AnimatorListenerAdapter
import android.animation.ValueAnimator
import android.app.Activity
import android.app.Dialog
import android.app.NotificationManager
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.pm.ActivityInfo
import android.content.pm.PackageManager
import android.content.res.ColorStateList
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Paint
import android.graphics.drawable.ClipDrawable
import android.graphics.drawable.ColorDrawable
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.StateListDrawable
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.text.InputType
import android.text.TextUtils
import android.text.format.Formatter
import android.view.Gravity
import android.view.HapticFeedbackConstants
import android.view.View
import android.view.ViewGroup
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowManager
import android.view.accessibility.AccessibilityNodeInfo
import android.view.animation.DecelerateInterpolator
import android.view.animation.OvershootInterpolator
import android.view.animation.Interpolator
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.SeekBar
import android.widget.Switch
import android.widget.TextView
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.view.PreviewView
import androidx.core.content.FileProvider
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.util.concurrent.Executors
import java.util.concurrent.Future
import kotlin.math.abs
import kotlin.math.roundToInt
import org.json.JSONObject
import javax.net.ssl.SSLHandshakeException

@ExperimentalCamera2Interop
class MainActivity : Activity() {
    private lateinit var store: Store
    private lateinit var look: Look
    private lateinit var sprites: Sprites
    private lateinit var config: Configuration
    private val main = Handler(Looper.getMainLooper())
    private val cues = Handler(Looper.getMainLooper()) // the opening; emptied when its page goes
    private val io = Executors.newSingleThreadExecutor()
    private var active = false
    private var page = "home"
    private var pageContent: View? = null
    private var backwards = false
    private val pageAnimations = mutableSetOf<ValueAnimator>()
    private val shownProgress = mutableMapOf<String, Int>()
    private var waitingVisible = false
    private var readyAction: Runnable? = null
    private var selected: String? = null
    private var sheet: Sheet? = null
    private var arrange: (wide: Boolean) -> Unit = {}
    private var update: () -> Unit = {}
    private var capture: CaptureSession? = null
    private var captureUi = CaptureUi("")
    private var preview: PreviewView? = null
    private var model: ModelView? = null
    private var polled = 0L
    private var nameInput: EditText? = null
    private var cameraMode = "video"
    private var modelWork: Future<*>? = null
    private var busyProgress: ProgressBar? = null
    private var roomOpened = 0L
    private var busyLabel: TextView? = null
    private var workToken = 0L
    private var tidyPreview: Future<*>? = null
    private var tidyValue: (() -> Tidy)? = null
    private var tidySource: String? = null
    private var leaveTidy: ((() -> Unit) -> Unit)? = null
    private var printSheet: Dialog? = null
    private var stickerFallback: (() -> Unit)? = null
    private val refresh = object : Runnable {
        override fun run() {
            if (!active) return
            update()
            poll()
            main.postDelayed(this, 1200)
        }
    }
    private val wide get() = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
    private val theme get() = look.theme

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = Store(this)
        look = Look(this)
        sprites = Sprites(applicationContext, store)
        config = Configuration(resources.configuration)
        store.prune()
        store.assignLooks()
        WindowCompat.setDecorFitsSystemWindows(window, false)
        if (Build.VERSION.SDK_INT < 35) {
            @Suppress("DEPRECATION")
            window.statusBarColor = Color.TRANSPARENT
            @Suppress("DEPRECATION")
            window.navigationBarColor = Color.TRANSPARENT
        }
        if (Build.VERSION.SDK_INT >= 28) window.attributes = window.attributes.apply {
            layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
        if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = false
        store.all().filter(Item::needsSync).sortedBy(Item::created).forEach { SyncWorker.schedule(this, it.id) }

        val target = intent.getStringExtra("openModel") ?: savedInstanceState?.getString("selected")
        val draft = usableDraft()
        if (target != null && target.matches(Regex("[a-f0-9-]{36}")) && store.item(target) != null) {
            val item = store.item(target)
            val edits = savedInstanceState?.getString("tidy")?.let { readTidy(JSONObject(it)) }
            if (item != null && edits != null && savedInstanceState.getString("tidySource") == item.modelFile) {
                showTidy(item, edits)
            } else openItem(target)
        } else if (draft != null) {
            showName(draft, "", savedInstanceState?.getString("name").orEmpty())
        } else if (savedInstanceState?.getString("page") == "settings") {
            showSettings()
        } else if (savedInstanceState?.getString("page") == "capture") {
            openCamera(savedInstanceState.getString("cameraMode") ?: "video")
        } else if (savedInstanceState == null) showOpening(Access.ready(this))
        else if (savedInstanceState.getString("page") == "opening" && !Access.ready(this)) showOpening(false)
        else showHome()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val id = intent.getStringExtra("openModel") ?: return
        if (id.matches(Regex("[a-f0-9-]{36}")) && !captureBusy()) {
            val open = { openItem(id) }
            leaveTidy?.invoke(open) ?: open()
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("page", page)
        outState.putString("selected", selected)
        outState.putString("cameraMode", cameraMode)
        outState.putString("name", nameInput?.text?.toString())
        outState.putString("tidy", tidyValue?.invoke()?.json()?.toString())
        outState.putString("tidySource", tidySource)
        super.onSaveInstanceState(outState)
    }

    override fun onResume() {
        super.onResume()
        active = true
        polled = 0
        capture?.activate()
        model?.resume()
        main.removeCallbacks(refresh)
        main.post(refresh)
        // Google's viewer closes without a word when it cannot start.
        val stayed = SystemClock.elapsedRealtime() - roomOpened
        roomOpened = 0L
        if (stayed < 8_000) ask("Ruangan tertutup sendiri",
            "Perbarui aplikasi Google dan Google Play Services for AR di Play Store, lalu coba lagi.",
            Choice("Buka Play Store", Choice.Kind.MAIN) { openStore("com.google.ar.core") }, Choice("Nanti saja"))
    }

    private fun openStore(app: String) {
        try {
            startActivity(Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$app")))
        } catch (_: ActivityNotFoundException) {
            tell("Play Store belum tersedia", "Perbarui aplikasinya dari pengaturan HP.")
        }
    }

    override fun onPause() {
        active = false
        stopPageMotion()
        capture?.pause()
        model?.pause()
        main.removeCallbacks(refresh)
        super.onPause()
    }

    override fun onDestroy() {
        stopPageMotion()
        printSheet?.dismiss()
        cancelModelWork()
        tidyPreview?.cancel(true)
        sheet?.dismiss()
        model?.pause()
        capture?.close()
        io.shutdown()
        sprites.close()
        super.onDestroy()
    }

    // Turning the phone only rearranges. A new theme or text size builds everything again, except while
    // recording: that would cut the recording short.
    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        if (!captureBusy() && outdated()) return recreate()
        arrange(wide)
        preview?.post { capture?.rotate() }
    }

    private fun outdated(): Boolean {
        val turning = ActivityInfo.CONFIG_ORIENTATION or ActivityInfo.CONFIG_SCREEN_SIZE or
            ActivityInfo.CONFIG_SMALLEST_SCREEN_SIZE or ActivityInfo.CONFIG_SCREEN_LAYOUT or
            ActivityInfo.CONFIG_KEYBOARD_HIDDEN or ActivityInfo.CONFIG_KEYBOARD or WINDOW_CONFIGURATION
        return config.diff(resources.configuration) and turning.inv() != 0
    }

    // The worker's linear backoff grows to minutes. While the app is open, ask again every 15 s.
    private fun poll() {
        val now = SystemClock.elapsedRealtime()
        if (now - polled < 15_000) return
        polled = now
        store.all().filter { it.deleting || it.state in pending }
            .forEach { SyncWorker.schedule(this, it.id, replace = true) }
    }

    @Deprecated("Activity back callback")
    override fun onBackPressed() {
        when (page) {
            "capture" -> leaveCapture()
            "tidy" -> leaveTidy?.invoke { goBack { selected?.let(::openItem) } }
            "home", "opening" -> super.onBackPressed()
            else -> goBack(::showHome)
        }
    }

    private fun goBack(show: () -> Unit) {
        backwards = true
        try { show() } finally { backwards = false }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == CAMERA_PERMISSION) {
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) showCapture(cameraMode)
            else if (grantResults.isNotEmpty() && !shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)) {
                // Android no longer shows its own prompt, so the only way forward is the app settings page.
                ask("Izin kamera mati", "Buka Izin di pengaturan aplikasi, lalu izinkan Kamera.",
                    Choice("Buka pengaturan aplikasi", Choice.Kind.MAIN) {
                        startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                            Uri.fromParts("package", packageName, null)))
                    }, Choice("Nanti saja"))
            } else ask("Kamera belum diizinkan", "Tanpa izin kamera, benda tidak bisa direkam.",
                Choice("Izinkan kamera", Choice.Kind.MAIN) { openCamera(cameraMode) }, Choice("Nanti saja"))
        }
    }

    private fun ask(title: String, body: String, vararg choices: Choice) {
        if (isFinishing || isDestroyed) return
        sheet?.dismiss()
        sheet = Sheet(this, look, title, body, choices.toList()).also { it.show() }
    }

    private fun tell(title: String, body: String) = ask(title, body, Choice("Mengerti", Choice.Kind.MAIN))

    /** Clears the previous page. [inset] places the new one between the system bars; by default everything moves in. */
    private fun open(
        screen: String, fill: Int, darkIcons: Boolean, content: View, transition: Boolean = true,
        inset: (Insets) -> Unit = { bars ->
            content.setPadding(bars.left, bars.top, bars.right, bars.bottom)
        }
    ) {
        sheet?.dismiss()
        val slide = transition && active && pageContent != null &&
            screen != "capture" && page != "capture" && screen != "opening" && page != "opening" &&
            ValueAnimator.areAnimatorsEnabled()
        page = screen
        pageContent = content
        if (page == "capture") window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = darkIcons
            isAppearanceLightNavigationBars = darkIcons
        }
        val root = FrameLayout(this).apply {
            setBackgroundColor(fill)
            addView(content, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        }
        ViewCompat.setOnApplyWindowInsetsListener(root) { _, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val keyboard = insets.getInsets(WindowInsetsCompat.Type.ime())
            inset(Insets.max(bars, keyboard))
            insets
        }
        if (slide) {
            content.alpha = 0f
            content.translationX = (if (backwards) -dp(12) else dp(12)).toFloat()
        }
        setContentView(root)
        if (slide) content.animate().alpha(1f).translationX(0f).setDuration(180)
            .setInterpolator(DecelerateInterpolator()).start()
        ViewCompat.requestApplyInsets(root)
        arrange(wide)
        update()
        if (active) model?.resume()
    }

    /** Forgets the page on screen; every page calls this before it builds its views. */
    private fun leave() {
        stopPageMotion()
        printSheet?.dismiss()
        printSheet = null
        cancelModelWork()
        tidyPreview?.cancel(true)
        tidyPreview = null
        tidyValue = null
        tidySource = null
        leaveTidy = null
        stickerFallback = null
        cues.removeCallbacksAndMessages(null)
        capture?.close()
        capture = null
        preview = null
        model?.pause()
        model = null
        nameInput = null
        selected = null
        arrange = {}
        update = {}
    }

    private fun stopPageMotion() {
        pageContent?.let { view ->
            readyAction?.let(view::removeCallbacks)
            view.animate().cancel()
            view.alpha = 1f
            view.translationX = 0f
        }
        readyAction = null
        waitingVisible = false
        pageAnimations.toList().forEach { it.cancel() }
    }

    private fun animateOnPage(
        duration: Long, easing: Interpolator = DecelerateInterpolator(), draw: (Float) -> Unit
    ): ValueAnimator = ValueAnimator.ofFloat(0f, 1f).apply {
        this.duration = duration
        interpolator = easing
        addUpdateListener { draw(it.animatedValue as Float) }
        addListener(object : AnimatorListenerAdapter() {
            override fun onAnimationCancel(animation: Animator) { draw(1f) }
            override fun onAnimationEnd(animation: Animator) { pageAnimations.remove(animation) }
        })
        pageAnimations.add(this)
        start()
    }

    private fun visiblePercent(item: Item): Int? = item.progressAt(System.currentTimeMillis())?.let {
        maxOf(it, shownProgress[item.id] ?: 0).also { percent -> shownProgress[item.id] = percent }
    }

    private fun header(title: String, tint: Int, vararg end: View): LinearLayout = look.row().apply {
        setPadding(dp(6), dp(4), dp(6), dp(4))
        addView(look.iconButton(Icon.BACK, "Kembali", tint) { onBackPressed() })
        addView(look.text(title, 18, tint, 700).apply {
            gravity = Gravity.CENTER
            maxLines = 1
            ellipsize = TextUtils.TruncateAt.END
            ViewCompat.setAccessibilityHeading(this, true)
        }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        if (end.isEmpty()) addView(View(context), LinearLayout.LayoutParams(dp(48), dp(48)))
        end.forEach(::addView)
    }

    private fun showHome() {
        leave()
        val items = store.all()
        val body = column()
        body.addView(look.row().apply {
            setPadding(dp(18), dp(8), dp(8), dp(4))
            addView(logo())
            addView(look.text("V3D", 27, theme.text, 800).apply { ViewCompat.setAccessibilityHeading(this, true) },
                LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            addView(look.iconButton(Icon.SETTINGS, "Pengaturan", theme.text) { showSettings() })
        })
        val content = FrameLayout(this)
        content.addView(body)
        if (items.isEmpty()) showEmpty(body) else showCollection(body)
        content.addView(recordButton(items.isEmpty()), FrameLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT,
            Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL).apply { setMargins(dp(16), 0, dp(16), dp(20)) })
        open("home", theme.background, !look.dark, content)
    }

    // Its colours were picked for this blue, so it brings it along into the dark theme.
    private fun logo() = ImageView(this).apply {
        setImageResource(R.drawable.ic_logo)
        background = look.shape(SKY, 12)
        layoutParams = LinearLayout.LayoutParams(dp(42), dp(42)).apply { marginEnd = dp(10) }
    }

    /** The title screen. A phone that is already [known] sees it for a moment; a new one has to press the button. */
    private fun showOpening(known: Boolean) {
        leave()
        // The system's logo would fade over the stage and hide most of its short moment.
        if (Build.VERSION.SDK_INT >= 31) splashScreen.setOnExitAnimationListener { it.remove() }
        var turn = 0
        var stage = castStage(0)
        val view = ModelView(this, stage, hopping = false, { mascotFile(cast[0]) }, opening = true) { model?.visibility = View.INVISIBLE }
        model = view
        val name = look.text("V3D", 52, stage.text, 900).apply {
            gravity = Gravity.CENTER
            ViewCompat.setAccessibilityHeading(this, true)
        }
        val line = look.text("Rekam benda, jadikan 3D.", 19, stage.text, 600).apply {
            gravity = Gravity.CENTER
            minLines = if (known) 1 else 2
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val body = column()
        val words = column().apply {
            gravity = Gravity.CENTER
            setPadding(dp(28), dp(4), dp(28), dp(28))
            addView(name, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(line, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
        val enter = look.button("Masuk", INK, WHITE) {}.apply {
            minHeight = dp(64)
            textSize = 21f
        }
        if (!known) words.addView(enter)
        split(body, view, words)
        open("opening", stage.wall, true, body)
        val root = body.parent as View

        fun paint(next: Stage) {
            root.setBackgroundColor(next.wall)
            name.setTextColor(next.text)
            line.setTextColor(next.text)
            view.paint(next)
        }
        fun finish(after: () -> Unit = {}) {
            cues.removeCallbacksAndMessages(null)
            view.onTap = {}
            val home = {
                if (page == "opening" && !isDestroyed) {
                    showHome()
                    after()
                }
            }
            if (view.animated) Curtain(this, stage.plate, view).play(window.decorView as ViewGroup, home) else home()
        }
        if (known) {
            // 650 ms, then 350 to cover the screen and 200 to clear it.
            androidx.core.view.OneShotPreDrawListener.add(view) {
                cues.postDelayed({ finish() }, if (view.animated) 650 else 1000)
            }
            view.onTap = { finish() }
            return
        }

        val swap = object : Runnable {
            override fun run() {
                val quiet = SystemClock.uptimeMillis() - view.touched
                if (quiet < SWAP) cues.postDelayed(this, SWAP - quiet) else next()
            }

            fun next() {
                cues.removeCallbacks(this)
                turn++
                val from = stage
                val to = castStage(turn)
                stage = to
                view.show { mascotFile(cast[turn % cast.size]) }
                val mix = android.animation.ArgbEvaluator()
                fun between(part: Float, color: (Stage) -> Int) = mix.evaluate(part, color(from), color(to)) as Int
                android.animation.ValueAnimator.ofFloat(0f, 1f).setDuration(260).apply {
                    addUpdateListener {
                        val part = it.animatedFraction
                        if (page == "opening" && stage === to) paint(Stage(to.name, between(part, Stage::wall),
                            between(part, Stage::plate), between(part, Stage::text)))
                    }
                }.start()
                cues.postDelayed(this, SWAP)
            }
        }
        if (view.animated) {
            cues.postDelayed(swap, SWAP)
            view.onTap = {
                view.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                swap.next()
            }
        }

        var entering = false
        enter.setOnClickListener {
            if (entering) return@setOnClickListener
            entering = true
            enter.isEnabled = false
            enter.alpha = 0.5f
            var step = 0
            val talk = object : Runnable {
                override fun run() {
                    line.text = enteringLine(step)
                    view.fill(enteringPart(step++))
                    cues.postDelayed(this, 1600)
                }
            }
            talk.run()
            val app = applicationContext
            io.execute {
                val offline = try {
                    if (Access.enter(app) == null) null else false
                } catch (_: ServerError) {
                    null
                } catch (_: SSLHandshakeException) {
                    null
                } catch (_: Exception) {
                    true
                }
                main.post {
                    if (page != "opening" || isDestroyed) return@post
                    cues.removeCallbacks(talk)
                    if (offline == null) {
                        entering = false
                        line.text = "${notAllowed.first} ${notAllowed.second}"
                        view.fill(0f)
                        enter.text = "Coba lagi"
                        enter.isEnabled = true
                        enter.alpha = 1f
                    } else {
                        cues.removeCallbacksAndMessages(null)
                        view.fill(1f)
                        view.hop()
                        cues.postDelayed({
                            finish { if (offline) tell(notConnected.first, notConnected.second) }
                        }, if (view.animated) 550 else 0)
                    }
                }
            }
        }
    }

    private fun mascotFile(name: String) = assets.open("loading/$name.glb").use { Glb(it.readBytes()) }

    private fun recordButton(first: Boolean): View {
        val draft = usableDraft()
        val label = if (draft != null) "Lanjutkan rekaman" else if (first) "Rekam benda pertama" else "Rekam benda"
        return look.button(label) {
            val current = usableDraft()
            when {
                current == null -> openCamera("video")
                current.type == "video" -> showName(current, "Ini rekaman terakhirmu yang belum disimpan.")
                else -> openCamera(current.type)
            }
        }.apply {
            minHeight = dp(58)
            setPadding(dp(18), dp(12), dp(24), dp(12))
            compoundDrawablePadding = dp(11)
            val dot = GradientDrawable().apply {
                shape = GradientDrawable.OVAL
                setColor(ORANGE)
                setStroke(dp(3), WHITE)
                setSize(dp(26), dp(26))
            }
            setCompoundDrawablesWithIntrinsicBounds(dot, null, null, null)
        }
    }

    private fun showEmpty(body: LinearLayout) {
        val stage = Stage("", theme.background, theme.plate, theme.text)
        val view = mascot("penguin", stage)
        model = view
        val words = column().apply {
            gravity = Gravity.CENTER
            setPadding(dp(28), dp(8), dp(28), dp(104))
            addView(look.text("Panggungnya masih kosong", 24, theme.text, 800).apply { gravity = Gravity.CENTER })
            addView(look.text("Pilih satu benda di dekatmu, taruh di tempat terang, lalu kelilingi sambil merekam.", 16)
                .apply {
                    gravity = Gravity.CENTER
                    setLineSpacing(0f, 1.15f)
                    setPadding(0, dp(8), 0, 0)
                })
        }
        split(body, view, words)
    }

    /** Stage above, words below; side by side when the screen is wide. */
    private fun split(body: LinearLayout, stage: View, words: LinearLayout) {
        val box = LinearLayout(this)
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            addView(words, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
        box.addView(stage)
        box.addView(scroll)
        body.addView(box, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        arrange = { wide ->
            box.orientation = if (wide) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            stage.layoutParams = LinearLayout.LayoutParams(if (wide) 0 else MATCH_PARENT, if (wide) MATCH_PARENT else 0, 1f)
            scroll.layoutParams = LinearLayout.LayoutParams(if (wide) 0 else MATCH_PARENT,
                if (wide) MATCH_PARENT else WRAP_CONTENT, if (wide) 1f else 0f)
        }
    }

    private fun showCollection(body: LinearLayout) {
        val columns = look.row().apply { gravity = Gravity.TOP }
        body.addView(ScrollView(this).apply {
            clipToPadding = false
            setPadding(dp(9), dp(4), dp(9), dp(96))
            addView(columns)
        }, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        var shown = ""
        val cards = mutableMapOf<String, (Item, Boolean) -> Unit>()
        update = {
            val items = store.all()
            val count = maxOf(2, resources.configuration.screenWidthDp / 220)
            val structure = "$count" + items.joinToString { it.id + it.look }
            if (items.isEmpty()) showHome()
            else {
                if (structure != shown) {
                    shown = structure
                    cards.clear()
                    columns.removeAllViews()
                    repeat(count) { columns.addView(column(), LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f)) }
                    items.forEachIndexed { index, item ->
                        val tall = (index / count + index % count) % 2 == 0
                        val (card, change) = card(item, tall)
                        cards[item.id] = change
                        (columns.getChildAt(index % count) as LinearLayout).addView(card,
                            LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply {
                                setMargins(dp(5), dp(5), dp(5), dp(5))
                            })
                    }
                }
                val connected = items.none { it.state in sendingStates } ||
                    permittedNetwork(this, Settings.read(this).mobile) != null
                items.forEach { cards[it.id]?.invoke(it, connected) }
            }
        }
        arrange = { update() }
    }

    private fun card(item: Item, tall: Boolean): Pair<View, (Item, Boolean) -> Unit> {
        val stage = stageOf(item)
        val line = look.text("", 13, stage.text).apply { fontFeatureSettings = "tnum" }
        val art = StageArt(this, stage.plate)
        val fill = ClipDrawable(ColorDrawable(stage.text), Gravity.START, ClipDrawable.HORIZONTAL)
        var pictureMotion: ValueAnimator? = null
        val card = FrameLayout(this).apply {
            background = look.shape(stage.wall, 22)
            foreground = look.ripple(stage.text, null, 22)
            clipToOutline = true
            addView(column().apply {
                addView(column().apply {
                    setPadding(dp(14), dp(11), dp(14), 0)
                    addView(look.text(item.name, 16, stage.text, 700).apply {
                        maxLines = 2
                        ellipsize = TextUtils.TruncateAt.END
                    })
                    addView(line)
                })
                addView(art, LinearLayout.LayoutParams(MATCH_PARENT, dp(if (tall) 244 else 152)))
            }, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(View(context).apply {
                background = fill
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
            }, FrameLayout.LayoutParams(MATCH_PARENT, dp(2), Gravity.BOTTOM))
            look.asButton(this)
            setOnClickListener { openItem(item.id) }
        }
        card.addOnAttachStateChangeListener(object : View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(view: View) = Unit
            override fun onViewDetachedFromWindow(view: View) { pictureMotion?.cancel() }
        })
        var picture = ""
        var showingMascot = false
        return card to { now, connected ->
            val ready = now.state == "ready" && !now.deleting && validModel(now)
            val percent = if (now.state == "ready") null else visiblePercent(now)
            val words = when {
                !now.deleting && now.state == "waiting_turn" && !connected -> notConnected.first
                else -> cardLine(now, ready, percent.takeIf { connected || now.state !in sendingStates })
            }
            if (line.text.toString() != words) {
                line.text = words
                card.contentDescription = "${now.name}, $words"
            }
            fill.level = (percent ?: 0) * 100
            val wanted = if (ready) "${now.id}:${now.displayedFile}" else mascotFor(now.state, now.stage)
            if (picture != wanted) {
                picture = wanted
                val finished = ready
                val show = show@{ image: Bitmap ->
                    if (picture != wanted) return@show
                    val pop = finished && showingMascot && active && art.isAttachedToWindow &&
                        ValueAnimator.areAnimatorsEnabled()
                    showingMascot = !finished
                    art.picture = image
                    pictureMotion?.cancel()
                    art.pictureScale = 1f
                    if (pop) {
                        pictureMotion = animateOnPage(260, OvershootInterpolator(1.4f)) { part ->
                            art.pictureScale = 0.85f + 0.15f * part
                        }
                    }
                }
                if (ready) {
                    if (!store.requestSprite(now) { sprites.item(now.id, show) }) picture = ""
                } else sprites.mascot(wanted, show)
            }
        }
    }

    private fun mascot(name: String, stage: Stage) = ModelView(this, stage, hopping = true, { mascotFile(name) }) { model?.visibility = View.INVISIBLE }

    private fun openCamera(mode: String) {
        cameraMode = mode
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) showCapture(mode)
        else requestPermissions(arrayOf(Manifest.permission.CAMERA), CAMERA_PERMISSION)
    }

    private fun showCapture(mode: String) {
        leave()
        cameraMode = mode
        val draft = usableDraft()
        // A recording cut off by a crash cannot be played; the next one would overwrite it anyway.
        if (draft == null) store.readDraft()?.let { store.discardDraft(it.id) }
        val live = PreviewView(this).apply {
            // Video fills the screen; the sides it hides are still recorded. A 4:3 photo would hide too much.
            scaleType = if (mode == "video") PreviewView.ScaleType.FILL_CENTER else PreviewView.ScaleType.FIT_CENTER
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
            contentDescription = "Pratinjau kamera belakang"
        }
        preview = live
        var lit = false
        val flash = look.iconButton(Icon.FLASH, "Flash mati", WHITE) { capture?.toggleTorch() }
            .apply { visibility = View.INVISIBLE }
        val bar = header("Rekam benda", WHITE, flash).apply { setBackgroundColor(CAMERA_SCRIM) }
        val title = bar.getChildAt(1) as TextView
        val ring = CaptureRing(this).apply { visibility = if (mode == "video") View.VISIBLE else View.INVISIBLE }
        val hint = look.text("Membuka kamera…", 21, WHITE, 700).apply {
            gravity = Gravity.CENTER
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val time = look.text("", 16, WHITE).apply { gravity = Gravity.CENTER }
        val modes = segments(listOf("Video" to VIDEO_MODE, "Foto detail" to PHOTO_MODE),
            if (mode == "video") VIDEO_MODE else PHOTO_MODE, 0x33FFFFFF, WHITE, WHITE, INK) { chosen ->
            // After the tap has finished: the page, with this very control, is about to be replaced.
            main.post { if (page == "capture") openCamera(if (chosen == VIDEO_MODE) "video" else "photos") }
        }
        val shutter = ShutterView(this).apply {
            setOnClickListener {
                performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
                if (captureUi.canStart) capture?.start() else stopCapture()
            }
        }
        val help = look.iconButton(Icon.HELP, "Cara merekam", WHITE) { showGuide() }
        val done = look.button("Selesai", null, WHITE) { capture?.stop() }.apply {
            setPadding(dp(4), 0, dp(4), 0)
            minHeight = dp(48)
        }
        val panel = column().apply {
            gravity = Gravity.CENTER
            setBackgroundColor(CAMERA_SCRIM)
            addView(hint, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(time, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(modes, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply { setMargins(0, dp(6), 0, dp(12)) })
            addView(look.row().apply {
                addView(FrameLayout(context).apply {
                    addView(help, FrameLayout.LayoutParams(dp(48), dp(48), Gravity.CENTER))
                }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
                addView(shutter, LinearLayout.LayoutParams(dp(80), dp(80)))
                addView(done, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
        val scroll = ScrollView(this).apply {
            isFillViewport = true
            addView(panel)
        }
        val box = LinearLayout(this).apply {
            addView(ring)
            addView(scroll)
        }
        val content = FrameLayout(this).apply {
            addView(live)
            addView(column().apply {
                addView(bar)
                addView(box, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
            })
        }
        arrange = { wide ->
            box.orientation = if (wide) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            ring.layoutParams = LinearLayout.LayoutParams(if (wide) 0 else MATCH_PARENT, if (wide) MATCH_PARENT else 0, 1f)
            scroll.layoutParams = LinearLayout.LayoutParams(if (wide) dp(320) else MATCH_PARENT,
                if (wide) MATCH_PARENT else WRAP_CONTENT)
        }
        open("capture", CAMERA, false, content) { bars ->
            bar.setPadding(bars.left + dp(6), bars.top + dp(4), bars.right + dp(6), dp(4))
            panel.setPadding(dp(16), dp(12), dp(16) + bars.right, dp(16) + bars.bottom)
        }
        var lap = 0
        capture = CaptureSession(this, store, live, mode, { state ->
            captureUi = state
            if (hint.text.toString() != state.caption) hint.text = state.caption
            title.text = state.title.ifEmpty { if (mode == "video") "Rekam benda" else "Foto detail" }
            time.text = state.time
            time.visibility = if (state.time.isEmpty()) View.GONE else View.VISIBLE
            ring.show(state.part, state.leftward, state.segments, state.headingPart)
            if (state.lap > lap && lap > 0) shutter.performHapticFeedback(HapticFeedbackConstants.LONG_PRESS)
            lap = state.lap
            shutter.isEnabled = state.canStart || state.busy && state.canFinish
            if (shutter.recording != state.busy) shutter.recording = state.busy
            // Not while capturing: exposure is locked, so the light must stay the same.
            flash.isEnabled = !state.busy
            flash.alpha = if (state.busy) 0.4f else 1f
            modes.visibility = if (state.busy || store.readDraft() != null) View.INVISIBLE else View.VISIBLE
            done.visibility = if (state.canFinish && !state.busy) View.VISIBLE else View.INVISIBLE
        }, { on ->
            lit = on
            flash.visibility = View.VISIBLE
            flash.contentDescription = if (lit) "Flash nyala" else "Flash mati"
            flash.setImageDrawable(look.icon(Icon.FLASH, if (lit) INK else WHITE))
            flash.background = look.ripple(WHITE, if (lit) look.shape(WHITE, 24) else null, 24)
        }) { completed, note ->
            if (page == "capture") {
                showName(completed, note)
                if (outdated()) recreate()
            }
        }
        if (active) capture?.activate()
        val seen = getSharedPreferences("app", MODE_PRIVATE)
        if (draft == null && !seen.getBoolean("seenGuide", false)) {
            seen.edit().putBoolean("seenGuide", true).apply()
            showGuide()
        }
    }

    private fun showGuide() = ask("Cara merekam", """
        Taruh benda di tempat terang. Sisakan ruang di sekelilingnya.

        Tahan HP agak rendah. Arahkan kamera ke bawah sekitar 15 sampai 25 derajat, sampai sisi atas benda terlihat tipis.

        Kelilingi pelan satu putaran dengan seluruh benda terlihat. Kalau perlu, ulangi pada ketinggian yang sama.

        Kalau memakai alas cetak V3D, tahan HP tetap di tempat dan putar alas bersama bendanya pelan dua atau tiga putaran.

        Alas bermotif seperti koran membantu. Benda bening atau mengilap lebih sulit dibaca.
        """.trimIndent(), Choice("Mengerti", Choice.Kind.MAIN))

    private fun captureBusy() = capture?.isBusy() == true

    private fun stopCapture() {
        val (title, cost) = capture?.shortfall() ?: return capture?.stop() ?: Unit
        ask(title, cost, Choice("Lanjut merekam", Choice.Kind.MAIN), Choice("Berhenti di sini") { capture?.stop() })
    }

    private fun leaveCapture() {
        val draft = store.readDraft()
        when {
            captureBusy() -> if (captureUi.canFinish) ask("Berhenti merekam?",
                capture?.shortfall()?.second ?: "Rekaman ini akan disimpan dan bisa kamu beri nama.",
                Choice("Lanjut merekam", Choice.Kind.MAIN), Choice("Berhenti dan simpan") { capture?.stop() })
            draft != null && store.files(draft.id).isNotEmpty() -> ask("Foto belum disimpan",
                "Ada ${store.files(draft.id).size} foto. Kamu bisa melanjutkannya nanti dari koleksi.",
                Choice("Lanjutkan nanti", Choice.Kind.MAIN) { showHome() },
                Choice("Hapus foto ini", Choice.Kind.DANGER) {
                    capture?.close()
                    store.discardDraft(draft.id)
                    showHome()
                })
            else -> showHome()
        }
    }

    /** The unsaved recording, only when there is something in it to continue with. */
    private fun usableDraft() = store.readDraft()?.takeIf {
        if (it.type == "video") recoveredVideo(it) != null else store.files(it.id).isNotEmpty()
    }

    private fun recoveredVideo(draft: Draft): File? {
        if (draft.type != "video") return null
        val folder = store.source(draft.id)
        val final = File(folder, "video.mp4")
        if (final.isFile && videoDuration(final) > 0) return final
        val partial = File(folder, "video.part.mp4")
        return final.takeIf { partial.length() <= JOB_LIMIT && videoDuration(partial) > 0 && partial.renameTo(final) }
    }

    private fun showName(draft: Draft, note: String, previous: String = "") {
        leave()
        val body = column().apply { addView(header("Simpan", theme.text)) }
        val content = scroll(body)
        val files = store.files(draft.id)
        val duration = if (draft.type == "video") files.firstOrNull()?.let(::videoDuration) ?: 0L else 0L
        val summary = if (draft.type == "video") "Video ${duration / 1000} detik" else "${files.size} foto"
        val stage = stages[nextLook(store.all().map(Item::look))]
        val art = StageArt(this, stage.plate, photo = true)
        content.addView(column().apply {
            background = look.shape(stage.wall, 22)
            clipToOutline = true
            addView(look.text("$summary · ${size(files.sumOf(File::length))}", 14, stage.text, 600).apply {
                setPadding(dp(16), dp(12), dp(16), 0)
            })
            addView(art, LinearLayout.LayoutParams(MATCH_PARENT, dp(220)))
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        files.firstOrNull()?.let { snapshot(draft, it) { image -> art.picture = image } }
        if (note.isNotBlank()) content.addView(look.text(note, 15).apply { setPadding(0, dp(12), 0, 0) })
        val name = field(content, "Nama benda", previous, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES)
        nameInput = name
        name.filters = arrayOf(android.text.InputFilter.LengthFilter(100))
        val missing = look.text("Beri nama dulu, misalnya Botol parfum.", 15, theme.danger).apply {
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            setPadding(0, dp(6), 0, 0)
        }
        content.addView(missing)
        content.addView(look.button("Simpan dan kirim") {
            val title = name.text.toString().trim()
            if (title.isEmpty()) {
                missing.visibility = View.VISIBLE
                name.requestFocus()
                return@button
            }
            try {
                val item = store.saveDraft(draft, title)
                SyncWorker.schedule(this, item.id)
                showHome()
                askNotifications()
            } catch (_: Exception) {
                tell("Rekaman belum tersimpan", "Ruang penyimpanan HP mungkin habis. Kosongkan sedikit, lalu coba lagi.")
            }
        })
        content.addView(look.quiet("Rekam ulang") {
            ask("Rekam ulang?", "$summary ini akan dihapus dan kamera dibuka lagi.",
                Choice("Hapus dan rekam ulang", Choice.Kind.DANGER) {
                    store.discardDraft(draft.id)
                    openCamera(draft.type)
                }, Choice("Simpan rekaman ini"))
        })
        open("name", theme.background, !look.dark, body)
    }

    private fun askNotifications() {
        val preferences = getSharedPreferences("app", MODE_PRIVATE)
        if (Build.VERSION.SDK_INT >= 33 && !preferences.getBoolean("askedNotification", false) &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            preferences.edit().putBoolean("askedNotification", true).apply()
            requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), NOTIFICATION_PERMISSION)
        }
    }

    /** One frame of the recording; without it the stage simply stays empty. */
    private fun snapshot(draft: Draft, source: File, show: (Bitmap) -> Unit) = io.execute {
        try {
            val bitmap = if (draft.type == "video") {
                val media = MediaMetadataRetriever()
                try {
                    media.setDataSource(source.path)
                    if (Build.VERSION.SDK_INT >= 27) media.getScaledFrameAtTime(-1, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, 640, 640)
                    else media.frameAtTime
                } finally {
                    media.release()
                }
            } else if (Build.VERSION.SDK_INT >= 28) {
                ImageDecoder.decodeBitmap(ImageDecoder.createSource(source)) { decoder, info, _ ->
                    val rate = 640f / maxOf(info.size.width, info.size.height)
                    decoder.setTargetSize((rate * info.size.width).toInt().coerceAtLeast(1),
                        (rate * info.size.height).toInt().coerceAtLeast(1))
                    decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                }
            } else android.graphics.BitmapFactory.decodeFile(source.path,
                android.graphics.BitmapFactory.Options().apply { inSampleSize = 8 })
            if (bitmap != null) main.post { show(bitmap) }
        } catch (_: Exception) {
        }
    }

    private fun openItem(id: String) {
        val item = store.item(id) ?: return showHome()
        if (item.state == "ready" && !item.deleting && validModel(item)) showModel(item) else showWaiting(item)
    }

    private fun showWaiting(first: Item) {
        leave()
        selected = first.id
        val stage = stageOf(first)
        val body = column()
        body.addView(header(first.name, stage.text,
            look.iconButton(Icon.MORE, "Pilihan lain", stage.text) { store.item(first.id)?.let(::showMenu) }))
        val place = FrameLayout(this)
        var percent: Int? = null
        val number = look.text("", 58, stage.text, 800).apply {
            gravity = Gravity.CENTER
            setLines(1)
            fontFeatureSettings = "tnum"
            accessibilityDelegate = object : View.AccessibilityDelegate() {
                override fun onInitializeAccessibilityNodeInfo(host: View, info: AccessibilityNodeInfo) {
                    super.onInitializeAccessibilityNodeInfo(host, info)
                    info.className = ProgressBar::class.java.name
                    percent?.let {
                        @Suppress("DEPRECATION")
                        info.rangeInfo = AccessibilityNodeInfo.RangeInfo.obtain(
                            AccessibilityNodeInfo.RangeInfo.RANGE_TYPE_PERCENT, 0f, 1f, it / 100f)
                    }
                }
            }
        }
        val line = look.text("", 23, stage.text, 800).apply {
            gravity = Gravity.CENTER
            minLines = 2
        }
        val previousLine = look.text("", 23, stage.text, 800).apply {
            gravity = Gravity.CENTER
            visibility = View.INVISIBLE
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }
        val caption = FrameLayout(this).apply {
            addView(line, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(previousLine, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        }
        val status = look.text("", 16, stage.text).apply { gravity = Gravity.CENTER }
        val controls = column()
        split(body, place, column().apply {
            gravity = Gravity.CENTER
            setPadding(dp(24), dp(4), dp(24), dp(24))
            addView(number, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(caption, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            addView(status, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(6) })
            addView(controls, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        })
        fun render(value: Int?) {
            percent = value
            number.visibility = if (value == null) View.GONE else View.VISIBLE
            val text = value?.let { "$it%" }.orEmpty()
            if (number.text.toString() != text) number.text = text
        }
        var lineMotion: ValueAnimator? = null
        var shown = ""
        var figure = ""
        var since = SystemClock.elapsedRealtime()
        update = update@{
            val item = store.item(first.id) ?: return@update showHome()
            if (item.state == "ready" && !item.deleting && validModel(item)) {
                if (readyAction != null) return@update
                if (!waitingVisible) return@update showModel(item, transition = false)
                render(100)
                model?.showProgress(100)
                if (!ValueAnimator.areAnimatorsEnabled()) return@update showModel(item, arriving = true)
                val next = Runnable {
                    readyAction = null
                    if (active && pageContent === body) showModel(item, arriving = true)
                }
                readyAction = next
                body.postOnAnimationDelayed(next, 24)
                return@update
            }
            waitingVisible = active
            val signature = "${item.state}:${item.stage}:${item.deleting}"
            if (signature != shown) {
                shown = signature
                since = SystemClock.elapsedRealtime()
                controls.removeAllViews()
                nextStep(item)?.let { (label, run) -> controls.addView(look.button(label, INK, WHITE, run).apply {
                    (layoutParams as LinearLayout.LayoutParams).topMargin = dp(18)
                }) }
            }
            val value = if (item.state == "ready") null else visiblePercent(item)
            val wanted = mascotFor(if (item.deleting) "failed" else item.state, item.stage)
            val changed = wanted != figure
            if (changed) {
                figure = wanted
                model?.pause()
                place.removeAllViews()
                model = mascot(wanted, stage).also { place.addView(it) }
            }
            if (changed || percent != value) model?.showProgress(value)
            if (changed && active) model?.resume()
            render(value)
            val (title, detail) = story(item, SystemClock.elapsedRealtime() - since)
            caption.visibility = if (title.isEmpty()) View.GONE else View.VISIBLE
            if (line.text.toString() != title) {
                val outgoing = line.text
                lineMotion?.cancel()
                line.text = title
                if (!item.deleting && (item.state == "queued" || item.state == "running") && outgoing.isNotEmpty() &&
                    active && ValueAnimator.areAnimatorsEnabled()
                ) {
                    previousLine.text = outgoing
                    previousLine.visibility = View.VISIBLE
                    line.alpha = 0f
                    lineMotion = animateOnPage(180) { part ->
                        line.alpha = part
                        previousLine.alpha = 1f - part
                        if (part == 1f) previousLine.visibility = View.INVISIBLE
                    }
                }
            }
            if (status.text.toString() != detail) status.text = detail
        }
        open("detail", stage.wall, true, body)
    }

    private fun nextStep(item: Item): Pair<String, () -> Unit>? = when {
        item.deleting -> null
        item.state in listOf("blocked", "unconfigured") -> "Coba lagi" to {
            store.change(item.id) { it.copy(state = "waiting", message = "") }
            SyncWorker.schedule(this, item.id, replace = true)
            update()
        }
        item.state in listOf("failed", "server_error", "server_full") -> "Rekam ulang" to { openCamera(item.type) }
        item.state == "ready" -> "Unduh lagi" to {
            store.change(item.id) { it.copy(state = "waiting", modelBytes = 0, tidy = null, tidyFile = "", tidiedSize = emptyList(), better = null) }
            SyncWorker.schedule(this, item.id, replace = true)
            update()
        }
        else -> null
    }

    /** Title and detail for an object without a playable model. */
    private fun story(item: Item, waited: Long): Pair<String, String> {
        if (item.deleting) return "Sedang dihapus" to plain(item.message, "Benda ini hilang sendiri begitu HP tersambung.")
        loadingMessage(item.state, item.stage, waited)?.let { joke ->
            val detail = if (item.state == "queued") when {
                item.ahead > 0 -> "${item.ahead} benda lagi sebelum giliranmu"
                item.ahead == 0 -> "Giliranmu berikutnya."
                else -> "Menunggu giliran."
            } else if (readyNotificationsAllowed(this)) "Boleh ditinggal. Nanti dikabari kalau sudah jadi."
            else "Boleh ditinggal. Nanti lihat lagi di sini."
            return joke.line to detail
        }
        if (item.state in sendingStates) {
            val mobile = Settings.read(this).mobile
            return when {
                permittedNetwork(this, mobile) == null -> withoutNetwork(mobile)
                item.state == "uploading" || item.offset in 1 until item.total ->
                    "" to "Mengirim rekaman. Jangan matikan internet dulu."
                item.state == "waiting_turn" -> "Menunggu giliran dikirim" to
                    "Video sebelumnya masih dikirim. Yang ini menyusul sendiri."
                else -> "Menunggu dikirim" to "Rekaman tersimpan di HP."
            }
        }
        return when {
            item.state == "blocked" || item.state == "unconfigured" -> notAllowed
            item.state == "downloading" -> "Modelnya sudah jadi" to "Sedang diunduh ke HP."
            item.state == "ready" -> "Modelnya perlu diunduh lagi" to "Berkas di HP tidak lengkap."
            item.state == "failed" -> "Belum berhasil jadi model" to plain(item.message, "Coba rekam ulang, pelan dan di tempat terang.")
            item.state == "device_full" -> "Ruang HP penuh" to plain(item.message, "Kosongkan sedikit ruang, lalu aplikasi mencoba lagi sendiri.")
            item.state == "server_full" -> "Tempat pembuatan model sedang penuh" to "Rekaman aman di HP. Aplikasi mencoba lagi sendiri."
            else -> "Sedang ada gangguan" to plain(item.message, "Rekaman aman di HP. Aplikasi mencoba lagi sendiri.")
        }
    }

    private fun withoutNetwork(mobile: Boolean) = if (mobile) notConnected else
        notConnected.first to "${notConnected.second} Sambungkan WiFi atau izinkan data seluler di Pengaturan."

    private fun showModel(first: Item, arriving: Boolean = false, transition: Boolean = !arriving) {
        // The old stage stays in view while the new one starts, otherwise the plate blinks.
        val last = model?.takeIf { arriving }?.let { old ->
            val top = IntArray(2).also(old::getLocationInWindow)[1]
            old.bitmap?.let { picture ->
                ImageView(this).apply {
                    setImageBitmap(picture)
                    scaleType = ImageView.ScaleType.FIT_START
                    translationY = top.toFloat()
                }
            }
        }
        leave()
        selected = first.id
        getSystemService(NotificationManager::class.java).cancel(first.id.hashCode())
        val item = first
        val body = LinearLayout(this)
        val display = ModelView(this, stageOf(item), hopping = false, { Glb(store.model(item)) }, arriving = arriving) {
            ask("Model tidak bisa dibuka", "Berkasnya mungkin rusak. Coba unduh lagi.",
                Choice("Unduh lagi", Choice.Kind.MAIN) {
                    store.change(item.id) { it.copy(state = "waiting", modelBytes = 0, tidy = null, tidyFile = "", tidiedSize = emptyList(), better = null) }
                    SyncWorker.schedule(this, item.id, replace = true)
                    openItem(item.id)
                }, Choice("Kembali ke koleksi") { showHome() })
        }
        model = display
        val bar = FrameLayout(this)
        val place = FrameLayout(this).apply {
            last?.let { addView(it, FrameLayout.LayoutParams(it.drawable.intrinsicWidth, it.drawable.intrinsicHeight)) }
            display.onFirstFrame = { last?.visibility = View.GONE }
            addView(display)
            addView(bar, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
        fun paint(stage: Stage) {
            body.setBackgroundColor(stage.wall)
            display.paint(stage)
            bar.removeAllViews()
            bar.addView(header(item.name, stage.text,
                look.iconButton(Icon.SHARE, "Bagikan", stage.text) { showShare(item, display) },
                look.iconButton(Icon.MORE, "Lainnya", stage.text) { if (modelWork == null) showMenu(item) }))
        }
        paint(stageOf(item))
        // A large object reaches behind the title, which would then be hard to read.
        display.onZoom = { large -> (bar.getChildAt(0) as LinearLayout).getChildAt(1).animate().alpha(if (large) 0f else 1f) }

        val version = look.text("", 14, theme.muted).apply {
            gravity = Gravity.CENTER
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        val use = look.quiet("Pakai") { useBetter(item) }
        val panel = column().apply {
            gravity = Gravity.CENTER_HORIZONTAL
            addView(version)
            addView(use)
            addBusy(this)
            measureOf(item)?.let { measure ->
                addView(look.text(listOfNotNull(measure.size, measure.volume?.let { "sekitar $it".replace(' ', '\u00a0') }).joinToString(" · "), 17, theme.text, 600).apply {
                    gravity = Gravity.CENTER
                    minHeight = dp(48)
                    setPadding(dp(12), dp(4), dp(12), dp(4))
                    contentDescription = measure.details
                    background = look.ripple(theme.text, null, 14)
                    look.asButton(this)
                    setOnClickListener {
                        ask("Ukuran benda", measure.details + (if (measure.volume == null) "" else
                            "\n\nVolume dihitung dari bentuk luar, jadi rongga seperti bagian dalam gelas ikut terhitung."), Choice("Tutup"))
                    }
                })
            }
            val notes = notes(item)
            if (notes.isNotEmpty()) addView(look.text("Catatan: ${notes.first()}", 14).apply {
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
                gravity = Gravity.CENTER_VERTICAL
                minHeight = dp(48)
                setPadding(dp(12), dp(4), dp(12), dp(4))
                background = look.ripple(theme.text, null, 14)
                look.asButton(this)
                setOnClickListener { showNotes(item) }
            })
            addView(swatches(item.look) { chosen ->
                store.change(item.id) { it.copy(look = chosen) }
                paint(stages[chosen])
            })
            val tools = mutableListOf<View>()
            tools += tool(Icon.TURN, "Putar") {
                display.toggleSpin()
                if (display.animated) it.isSelected = !it.isSelected
            }.apply { isSelected = display.animated }
            if (display.animated) tools += tool(Icon.HOP, "Lompat") { display.hop() }
            tools += tool(Icon.TIDY, "Rapikan") {
                if (modelWork == null) showTidy(item.copy(look = store.item(item.id)?.look ?: item.look))
            }
            tools += tool(Icon.ROOM, "Ruangan") { showRoom(item) }
            // Large text does not fit four in a row.
            tools.chunked(if (resources.configuration.fontScale > 1.4f) 2 else 4).forEach { part ->
                addView(look.row().apply {
                    part.forEach { addView(it, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f)) }
                }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            }
        }
        val scroll = object : ScrollView(this) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val height = if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.AT_MOST) {
                    MeasureSpec.makeMeasureSpec((MeasureSpec.getSize(heightMeasureSpec) * 0.58f).toInt(), MeasureSpec.AT_MOST)
                } else heightMeasureSpec
                super.onMeasure(widthMeasureSpec, height)
            }
        }.apply {
            isFillViewport = true
            setBackgroundColor(theme.background)
            addView(panel)
        }
        body.addView(place)
        body.addView(scroll)
        var bars = Insets.NONE
        fun pad() {
            bar.setPadding(bars.left, bars.top, if (wide) 0 else bars.right, 0)
            panel.setPadding(dp(8) + if (wide) 0 else bars.left, dp(8) + if (wide) bars.top else 0,
                dp(8) + bars.right, dp(8) + bars.bottom)
        }
        arrange = { wide ->
            body.orientation = if (wide) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            place.layoutParams = LinearLayout.LayoutParams(if (wide) 0 else MATCH_PARENT, if (wide) MATCH_PARENT else 0, 1f)
            scroll.layoutParams = LinearLayout.LayoutParams(if (wide) dp(320) + bars.right else MATCH_PARENT,
                if (wide) MATCH_PARENT else WRAP_CONTENT)
            pad()
        }
        update = {
            val current = store.item(item.id)
            val better = current != null && (current.better != null || current.revision > item.revision)
            val line = when {
                better -> "Versi lebih bagus sudah ada"
                current?.refining == true -> "Versi lebih bagus sedang dibuat"
                else -> ""
            }
            if (version.text != line) version.text = line
            version.visibility = if (line.isEmpty()) View.GONE else View.VISIBLE
            use.visibility = if (better) View.VISIBLE else View.GONE
        }
        open("model", stageOf(item).wall, true, body, transition) {
            bars = it
            arrange(wide)
        }
        WindowCompat.getInsetsController(window, window.decorView).isAppearanceLightNavigationBars = !look.dark
        if (arriving) display.performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
    }

    private fun measureOf(item: Item): Measure? = Measure.of(item.metrics)?.let { measure ->
        if (item.tidiedSize.size == 3) measure.tidied(item.tidiedSize, item.tidy?.hasCut == true) else measure
    }

    private fun useBetter(shown: Item) {
        if (modelWork != null) return
        val current = store.item(shown.id) ?: return
        fun apply() {
            try {
                store.useBetter(shown.id)?.let { showModel(it, arriving = true) }
            } catch (_: IOException) {
                tell("Versi baru belum bisa dipakai", "Coba lagi sebentar lagi.")
            }
        }
        if (current.better != null && shown.tidy != null) {
            ask("Pakai versi lebih bagus?", "Kalau memakai versi ini, kamu perlu merapikan benda lagi.",
                Choice("Pakai", Choice.Kind.MAIN, ::apply), Choice("Nanti saja"))
        } else apply()
    }

    private fun showTidy(item: Item, restored: Tidy? = null) {
        leave()
        selected = item.id
        tidySource = item.modelFile
        val saved = item.tidy ?: originalTidy
        var tidy = restored ?: saved
        tidyValue = { tidy }
        val stage = stageOf(item)
        val original = store.original(item)
        val display = ModelView(this, stage, hopping = false, { Glb(original) }, editing = true) {
            tell("Model belum bisa dibuka", "Kembali ke benda ini, lalu coba lagi.")
        }
        model = display
        val body = column()
        val place = FrameLayout(this).apply {
            setBackgroundColor(stage.wall)
            addView(display, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            addView(header("Rapikan", stage.text), FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        }
        val controls = column().apply { setPadding(dp(16), dp(8), dp(16), dp(12)) }
        val options = column()
        val actions = column()
        val issue = look.text("", 14, theme.danger).apply {
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }
        controls.addView(issue)
        addBusy(controls)
        val scroller = ScrollView(this).apply { addView(controls) }
        body.addView(place, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        body.addView(scroller, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        arrange = { landscape ->
            body.orientation = if (landscape) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
            for (part in listOf(place, scroller)) {
                part.layoutParams = if (landscape) LinearLayout.LayoutParams(0, MATCH_PARENT, 1f)
                    else LinearLayout.LayoutParams(MATCH_PARENT, 0, if (part === place) 1f else 1.2f)
            }
        }

        var applied = originalTidy
        var geometrySource: Mesh? = null // accessed on the I/O executor only
        fun geometry(tidy: Tidy): Mesh {
            val mesh = geometrySource ?: readMesh(original.readBytes()).also { geometrySource = it }
            return mesh.tidied(tidy)
        }
        fun refreshPreview() {
            display.brighten(tidy.light)
            val next = tidy.copy(light = 1f)
            if (tidyPreview != null || modelWork != null || next == applied) return
            tidyPreview = io.submit {
                val result = runCatching { if (next == originalTidy) Glb(original) else Glb(geometry(next).glb()) }
                main.post {
                    if (model !== display) return@post
                    tidyPreview = null
                    if (next == tidy.copy(light = 1f)) {
                        applied = next
                        showPreviewResult(result, display, issue)
                    } else refreshPreview()
                }
            }
        }

        var mode = 0
        var side = CutSide.BOTTOM
        fun slider(label: String, end: Int, start: Int, text: (Int) -> String, change: (SeekBar, Int) -> Unit) {
            val title = look.text("$label  ${text(start)}", 15, theme.text, 600)
            options.addView(title)
            options.addView(SeekBar(this).apply {
                max = end
                progress = start
                minimumHeight = dp(48)
                contentDescription = label
                progressTintList = ColorStateList.valueOf(theme.main)
                thumbTintList = ColorStateList.valueOf(theme.main)
                setOnSeekBarChangeListener(object : SeekBar.OnSeekBarChangeListener {
                    override fun onStartTrackingTouch(bar: SeekBar) = Unit
                    override fun onStopTrackingTouch(bar: SeekBar) = Unit
                    override fun onProgressChanged(bar: SeekBar, value: Int, fromUser: Boolean) {
                        if (fromUser && modelWork == null) {
                            change(bar, value)
                            title.text = "$label  ${text(bar.progress)}"
                            refreshPreview()
                        }
                    }
                })
            }, LinearLayout.LayoutParams(MATCH_PARENT, dp(48)))
        }
        fun drawControls() {
            options.removeAllViews()
            when (mode) {
                0 -> {
                    options.addView(look.quiet("Sisi ${side.label}") {
                        if (modelWork != null) return@quiet
                        ask("Pilih sisi yang dipotong", "", *CutSide.entries.map { choice ->
                            Choice(choice.label) { side = choice; drawControls() }
                        }.toTypedArray())
                    })
                    slider("Bagian dipotong", (side.maximum(tidy) * 100).roundToInt().coerceAtLeast(0),
                        (side.amount(tidy) * 100).roundToInt(), { "$it%" }) { _, value -> tidy = side.apply(tidy, value / 100f) }
                }
                1 -> {
                    fun tilt(label: String, degrees: Float, change: (Float) -> Unit) {
                        slider(label, 90, degrees.roundToInt() + 45, { "${it - 45}°" }) { bar, value ->
                            val snapped = (value - 45).takeUnless { abs(it) <= 2 } ?: 0
                            if (snapped == 0) bar.progress = 45
                            change(snapped.toFloat())
                        }
                    }
                    tilt("Miring depan dan belakang", tidy.tiltX) { tidy = tidy.copy(tiltX = it) }
                    tilt("Miring kiri dan kanan", tidy.tiltZ) { tidy = tidy.copy(tiltZ = it) }
                }
                else -> slider("Kecerahan", 130, (tidy.light * 100).roundToInt() - 50, { "${it + 50}%" }) { _, value ->
                    tidy = tidy.copy(light = (value + 50) / 100f)
                }
            }
        }
        controls.addView(segments(listOf("Potong" to 1001, "Tegakkan" to 1002, "Terang" to 1003), 1001,
            theme.surface, theme.text, theme.main, theme.onMain) {
            mode = it - 1001
            drawControls()
        }.apply {
            (0 until childCount).forEach { getChildAt(it).setPadding(dp(4), dp(6), dp(4), dp(6)) }
        }, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        controls.addView(options)
        controls.addView(actions)
        drawControls()
        actions.addView(look.button("Simpan") {
            val chosen = tidy
            modelTask("Menyimpan hasil rapikan", work = {
                val details = chosen.takeUnless { it == originalTidy }
                val partial = details?.let { File.createTempFile("${item.id}-", ".part", original.parentFile) }
                try {
                    val mm = if (details != null && partial != null) {
                        val clean = geometry(details)
                        val rawHeight = geometry(originalTidy).dimensions()[1]
                        val scale = Measure.of(item.metrics)?.heightMm?.div(rawHeight)?.toFloat()
                        val bytes = clean.glb(jpeg = litJpeg(clean.jpeg, details.light))
                        if (bytes.size > MODEL_LIMIT) throw ModelTooLarge()
                        FileOutputStream(partial).use { output -> output.write(bytes); output.fd.sync() }
                        if (scale != null && scale.isFinite() && scale > 0f) caliper(clean.positions).map { it * scale } else emptyList()
                    } else emptyList()
                    if (Thread.currentThread().isInterrupted) throw InterruptedException()
                    store.saveTidy(item, details, mm, partial) ?: throw IOException()
                } finally {
                    partial?.delete()
                }
            }, done = ::showModel)
        })
        actions.addView(look.quiet("Ulang dari awal") {
            if (modelWork != null) return@quiet
            tidy = originalTidy
            drawControls()
            refreshPreview()
        })
        leaveTidy = { next ->
            if (modelWork == null) {
                if (tidy == saved) next()
                else ask("Keluar dari Rapikan?", "Perubahan belum disimpan.",
                    Choice("Keluar tanpa simpan", Choice.Kind.DANGER, next), Choice("Lanjut rapikan"))
            }
        }
        open("tidy", theme.background, !look.dark, body)
        refreshPreview()
    }

    private fun showPreviewResult(result: Result<Glb>, display: ModelView, issue: TextView) {
        result.onSuccess { glb ->
            issue.visibility = View.GONE
            display.show { glb }
        }.onFailure {
            issue.text = "Bentuk belum bisa diperbarui. Coba kurangi potongannya."
            issue.visibility = View.VISIBLE
        }
    }

    private fun swatches(current: Int, choose: (Int) -> Unit) = look.row().apply {
        gravity = Gravity.CENTER
        setPadding(0, dp(4), 0, dp(4))
        stages.forEachIndexed { index, stage ->
            addView(Swatch(stage).apply {
                isSelected = index == current
                setOnClickListener {
                    val group = parent as ViewGroup
                    for (i in 0 until group.childCount) group.getChildAt(i).isSelected = group.getChildAt(i) === it
                    choose(index)
                }
            }, LinearLayout.LayoutParams(dp(52), dp(52)))
        }
    }

    private inner class Swatch(private val stage: Stage) : View(this) {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)

        init {
            contentDescription = "Panggung ${stage.name}"
            look.asButton(this)
        }

        override fun setSelected(selected: Boolean) {
            super.setSelected(selected)
            invalidate()
        }

        override fun onDraw(canvas: Canvas) {
            val centre = width / 2f
            val inner = dp(19).toFloat()
            paint.style = Paint.Style.FILL
            paint.color = stage.wall
            canvas.drawArc(centre - inner, centre - inner, centre + inner, centre + inner, 180f, 180f, true, paint)
            paint.color = stage.plate
            canvas.drawArc(centre - inner, centre - inner, centre + inner, centre + inner, 0f, 180f, true, paint)
            if (!isSelected) return
            paint.style = Paint.Style.STROKE
            paint.strokeWidth = dp(3).toFloat()
            paint.color = theme.text
            canvas.drawCircle(centre, centre, dp(24).toFloat(), paint)
        }
    }

    private fun tool(icon: Icon, label: String, run: (View) -> Unit) = look.text(label, 14, theme.text, 600).apply {
        gravity = Gravity.CENTER
        minHeight = dp(56)
        maxLines = 1
        setPadding(0, dp(6), 0, dp(6))
        compoundDrawablePadding = dp(3)
        setCompoundDrawablesWithIntrinsicBounds(null, look.icon(icon, theme.text), null, null)
        background = look.ripple(theme.text, StateListDrawable().apply {
            addState(intArrayOf(android.R.attr.state_selected), look.shape(theme.surface, 18))
        }, 18)
        look.asButton(this)
        setOnClickListener { run(it) }
    }

    /** Everything the server had to say about the result, most useful first. */
    private fun notes(item: Item): List<String> = listOf(
        item.metrics.optJSONObject("capture")?.optJSONArray("tips"),
        item.metrics.optJSONArray("warnings"), item.metrics.optJSONArray("compromises")
    ).flatMap { list -> List(list?.length() ?: 0) { list!!.optString(it) } }.filter { plain(it, "").isNotEmpty() }.distinct()

    private fun showNotes(item: Item) = ask("Catatan hasil", notes(item).joinToString("\n\n"),
        Choice("Rekam ulang benda ini", Choice.Kind.MAIN) { openCamera(item.type) }, Choice("Tutup"))

    private fun showMenu(item: Item) {
        val choices = mutableListOf<Choice>()
        val original = store.files(item.id).sumOf(File::length)
        val playable = item.state == "ready" && validModel(item)
        if (playable && notes(item).isNotEmpty()) choices += Choice("Baca catatan hasil") { showNotes(item) }
        if (playable && original > 0) choices += Choice("Hapus rekaman asli (${size(original)})") {
            ask("Hapus rekaman asli?", "${size(original)} di HP jadi lega. Modelnya tetap bisa dimainkan dan dibagikan.",
                Choice("Hapus rekaman asli", Choice.Kind.DANGER) {
                    if (!store.deleteOriginal(item.id)) tell("Rekaman asli belum terhapus", "Coba lagi sebentar lagi.")
                }, Choice("Simpan rekaman"))
        }
        if (!item.deleting) choices += Choice("Hapus benda ini") { askDelete(item) }
        choices += Choice("Tutup")
        ask(item.name, size(if (playable) store.model(item).length() else item.total), *choices.toTypedArray())
    }

    private fun showShare(item: Item, display: ModelView) {
        if (modelWork != null) return
        ask("Bagikan", "",
            Choice("Link", Choice.Kind.MAIN) { showLink(item) },
            Choice("Stiker WhatsApp") { stickers(item) },
            Choice("Video putar") { video(item) },
            Choice("Potret") { photograph(item, display) },
            Choice("Cetak 3D") { showPrint(item) },
            Choice("File model") { share(item) })
    }

    private fun addBusy(panel: LinearLayout) {
        busyLabel = look.text("", 15).apply {
            visibility = View.GONE
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        }.also(panel::addView)
        busyProgress = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            visibility = View.GONE
        }.also { panel.addView(it, LinearLayout.LayoutParams(MATCH_PARENT, dp(12))) }
    }

    private fun cancelModelWork() {
        workToken++
        modelWork?.cancel(true)
        modelWork = null
        busyLabel = null
        busyProgress = null
    }

    private fun <T> modelTask(
        label: String,
        determinate: Boolean = false,
        work: ((Float) -> Unit) -> T,
        discard: (T) -> Unit = {},
        done: (T) -> Unit
    ) {
        if (modelWork != null) return
        val token = ++workToken
        busyLabel?.apply {
            text = label
            visibility = View.VISIBLE
        }
        busyProgress?.apply {
            isIndeterminate = !determinate
            progress = 0
            visibility = View.VISIBLE
            // Keep the progress in sight when a tool was activated from the bottom of the panel.
            post { requestRectangleOnScreen(android.graphics.Rect(0, -dp(32), width, height)) }
        }
        modelWork = io.submit {
            var reported = -1
            val result = runCatching {
                work { fraction ->
                    val percent = (fraction.coerceIn(0f, 1f) * 100f).toInt()
                    if (percent != reported) {
                        reported = percent
                        main.post { if (token == workToken) busyProgress?.progress = percent }
                    }
                }
            }
            main.post {
                if (token != workToken || isDestroyed || isFinishing) {
                    result.onSuccess(discard)
                    return@post
                }
                modelWork = null
                busyLabel?.visibility = View.GONE
                busyProgress?.visibility = View.GONE
                result.onSuccess(done).onFailure(::showToolError)
            }
        }
    }

    private fun showToolError(error: Throwable) {
        if (error is InterruptedException) return
        val line = when {
            error is WaitingForNetwork -> if (Settings.read(this).mobile) "Periksa sambungan internet, lalu coba lagi."
                else "Sambungkan ke Wi-Fi atau izinkan data seluler di Pengaturan."
            error is ModelTooLarge || error is ServerError && error.status == 413 -> "Model ini melebihi batas ukuran 10 MB."
            error is ServerError && error.status == 404 -> "Benda ini sudah tidak tersedia untuk Link atau Ruangan. Kamu masih bisa membagikan file modelnya."
            else -> "Coba lagi sebentar lagi."
        }
        tell("Belum berhasil", line)
    }

    private fun canSendLink(item: Item): Boolean {
        if (modelWork != null) return false
        if (item.remoteId.isNotEmpty()) return true
        tell("Benda ini hanya ada di HP", "Kamu masih bisa membagikan file modelnya.")
        return false
    }

    private fun linkServer(): Server {
        val settings = Access.enter(applicationContext) ?: throw IOException()
        if (permittedNetwork(applicationContext, settings.mobile) == null) throw WaitingForNetwork()
        if (settings.vpn.isEmpty()) throw IOException()
        return Server(applicationContext, settings)
    }

    private fun showLink(item: Item) {
        if (!canSendLink(item)) return
        val preferences = getPreferences(Context.MODE_PRIVATE)
        fun upload() {
            modelTask("Menyiapkan link", work = {
                val file = store.model(item)
                if (file.length() > MODEL_LIMIT) throw ModelTooLarge()
                val address = linkServer().putLink(item.remoteId, room = false, file.readBytes())
                store.change(item.id) { it.copy(hasLink = true) }
                address
            }, done = { address -> linkActions(item, address) })
        }
        if (preferences.getBoolean("linkIntro", false) || store.item(item.id)?.hasLink == true) upload()
        else ask("Bagikan lewat link", "Siapa pun yang punya link bisa melihat benda ini sampai kamu mematikannya.",
            Choice("Lanjut", Choice.Kind.MAIN) {
                preferences.edit().putBoolean("linkIntro", true).apply()
                upload()
            }, Choice("Batal"))
    }

    private fun linkActions(item: Item, address: String) {
        ask("Link", "",
            Choice("Bagikan link", Choice.Kind.MAIN) {
                startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_TEXT, address)
                }, "Bagikan link"))
            },
            Choice("Salin link") {
                getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText(item.name, address))
                if (Build.VERSION.SDK_INT < 33) tell("Link disalin", "Tempel link di tempat yang kamu inginkan.")
            },
            Choice("Matikan link", Choice.Kind.DANGER) {
                modelTask("Mematikan link", work = {
                    linkServer().endShare(item.remoteId)
                    store.change(item.id) { it.copy(hasLink = false) }
                }, done = { tell("Link sudah mati", "Benda ini tidak bisa dibuka dari link tadi.") })
            })
    }

    private fun showRoom(item: Item) {
        if (!canSendLink(item)) return
        val google = "com.google.android.googlequicksearchbox"
        fun missingGoogle() = tell("Aplikasi Google belum tersedia", "Pasang atau aktifkan aplikasi Google untuk membuka Ruangan.")
        if (!appEnabled(google)) return missingGoogle()
        val preferences = getPreferences(Context.MODE_PRIVATE)
        fun upload() {
            modelTask("Menyiapkan benda untuk ruangan", work = {
                val server = linkServer()
                val file = store.model(item)
                if (file.length() > MODEL_LIMIT) throw ModelTooLarge()
                val mesh = readMesh(file.readBytes())
                val bounds = mesh.dimensions()
                val measure = measureOf(item)
                val scale = if (measure != null) measure.heightMm.toFloat() / 1000f / bounds[1]
                    else 0.3f / bounds.max()
                val address = server.putLink(item.remoteId, room = true, mesh.glb(scale))
                Uri.Builder().scheme("https").authority("arvr.google.com").path("/scene-viewer/1.0")
                    .appendQueryParameter("file", "$address/model.glb")
                    .appendQueryParameter("mode", "ar_preferred")
                    .appendQueryParameter("title", item.name)
                    .apply { if (measure != null) appendQueryParameter("resizable", "false") }
                    .build()
            }, done = { uri ->
                try {
                    startActivity(Intent(Intent.ACTION_VIEW, uri).setPackage(google))
                    roomOpened = SystemClock.elapsedRealtime()
                } catch (_: ActivityNotFoundException) {
                    missingGoogle()
                }
            })
        }
        if (preferences.getBoolean("roomIntro", false)) upload()
        else ask("Lihat benda di ruangan", "Model dikirim ke alamat sementara selama satu jam supaya Google bisa menampilkannya.",
            Choice("Lanjut", Choice.Kind.MAIN) {
                preferences.edit().putBoolean("roomIntro", true).apply()
                upload()
            }, Choice("Batal"))
    }

    private fun appEnabled(name: String) =
        runCatching { packageManager.getApplicationInfo(name, 0).enabled }.getOrDefault(false)

    private fun stickers(item: Item) {
        val whatsapp = listOf("com.whatsapp", "com.whatsapp.w4b").any(::appEnabled)
        if (!whatsapp) return offerVideo(item)
        modelTask("Membuat stiker", determinate = true,
            work = { progress -> makeStickerPack(applicationContext, item.id, item.name, store.model(item), progress) },
            done = {
                val intent = stickerPackIntent(this, item.id)
                if (intent == null) offerVideo(item)
                else try {
                    stickerFallback = { video(item) }
                    startActivityForResult(intent, STICKER_REQUEST)
                } catch (_: ActivityNotFoundException) {
                    stickerFallback = null
                    offerVideo(item)
                }
            })
    }

    @Deprecated("Activity result callback")
    override fun onActivityResult(requestCode: Int, resultCode: Int, data: Intent?) {
        super.onActivityResult(requestCode, resultCode, data)
        if (requestCode != STICKER_REQUEST) return
        val fallback = stickerFallback
        stickerFallback = null
        if (data?.hasExtra("validation_error") == true && fallback != null) {
            ask("Stiker belum ditambahkan", "Kamu bisa membagikan videonya.",
                Choice("Video putar", Choice.Kind.MAIN, fallback), Choice("Tutup"))
        }
    }

    private fun offerVideo(item: Item) =
        ask("WhatsApp belum tersedia", "Kamu bisa membagikan videonya.",
            Choice("Video putar", Choice.Kind.MAIN) { video(item) }, Choice("Tutup"))

    private fun exportFile(item: Item, extension: String, write: (File) -> Unit): File {
        val file = store.newExport(item.id, extension)
        try {
            write(file)
            if (Thread.currentThread().isInterrupted) throw InterruptedException()
            return file
        } catch (error: Exception) {
            file.delete()
            throw error
        }
    }

    private fun video(item: Item) {
        val stage = stageOf(store.item(item.id) ?: item)
        modelTask("Membuat video putar", determinate = true, work = { progress ->
            exportFile(item, "mp4") { makeClip(store.model(item), stage, it, progress) }
        }, discard = { it.delete() }, done = { send(it, fileName(item) + ".mp4", "video/mp4", "Bagikan video") })
    }

    private fun showPrint(item: Item) {
        if (modelWork != null) return
        val dialog = Dialog(this, R.style.SheetTheme)
        printSheet = dialog
        val content = column().apply {
            background = look.shape(theme.background, 24)
            setPadding(dp(20), dp(16), dp(20), dp(16))
            isFocusableInTouchMode = true
            addView(look.text("Cetak 3D", 22, theme.text, 800))
            addView(look.text("Benda berongga akan tercetak padat.", 16))
        }
        val initial = measureOf(item)?.heightCmText ?: "10"
        val height = field(content, "Tinggi cetakan (cm)", initial,
            InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL).apply {
            keyListener = android.text.method.DigitsKeyListener.getInstance("0123456789,.")
        }
        content.addView(look.button("Bagikan STL") {
            val mm = printHeightMm(height.text.toString())
            if (mm == null) {
                height.error = "Masukkan tinggi 1 sampai 50 cm."
                return@button
            }
            dialog.dismiss()
            modelTask("Menyiapkan file cetak", work = {
                exportFile(item, "stl") { it.writeBytes(readMesh(store.model(item).readBytes()).stl(mm)) }
            }, discard = { it.delete() }, done = { send(it, fileName(item) + ".stl", "model/stl", "Bagikan STL") })
        })
        content.addView(look.quiet("Batal") { dialog.dismiss() })
        dialog.setContentView(ScrollView(this).apply { addView(content) })
        dialog.window?.apply {
            setGravity(Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL)
            setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE or WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_HIDDEN)
        }
        content.requestFocus()
        dialog.show()
        dialog.window?.setLayout(minOf(resources.displayMetrics.widthPixels, dp(560)), WRAP_CONTENT)
    }

    private fun share(item: Item) {
        if (!validModel(item)) return tell("Model tidak ada di HP", "Kembali ke koleksi, lalu buka benda ini untuk mengunduhnya lagi.")
        send(store.model(item), fileName(item) + ".glb", "model/gltf-binary", "Bagikan model")
    }

    private fun photograph(item: Item, display: ModelView) = display.photo { picture ->
        main.post {
            if (model !== display || modelWork != null || isDestroyed) {
                picture.recycle()
                return@post
            }
            modelTask("Menyiapkan potret", work = {
                try {
                    exportFile(item, "png") { file ->
                        FileOutputStream(file).use {
                            if (!picture.compress(Bitmap.CompressFormat.PNG, 100, it)) throw IOException()
                        }
                    }
                } finally {
                    picture.recycle()
                }
            }, discard = { it.delete() }, done = { send(it, fileName(item) + ".png", "image/png", "Bagikan potret") })
        }
    }

    private fun fileName(item: Item) = item.name.replace(Regex("[\\\\/:*?\"<>|]"), "_")

    private fun send(file: File, filename: String, kind: String, title: String) {
        val uri = FileProvider.getUriForFile(this, "$packageName.models", file, filename)
        startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).apply {
            type = kind
            putExtra(Intent.EXTRA_STREAM, uri)
            clipData = ClipData.newRawUri(filename, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }, title))
    }

    private fun askDelete(item: Item) {
        ask("Hapus ${item.name}?", "Model dan rekamannya hilang untuk selamanya. Ini tidak bisa dibatalkan.",
            Choice("Hapus benda ini", Choice.Kind.DANGER) {
                val changed = store.change(item.id) { it.copy(deleting = true, message = "") } ?: return@Choice
                if (changed.remoteStarted || !store.delete(item.id)) {
                    SyncWorker.schedule(this, item.id, replace = true)
                }
                getSystemService(NotificationManager::class.java).cancel(item.id.hashCode())
                showHome()
            }, Choice("Jangan dihapus"))
    }

    private fun showSettings() {
        leave()
        val body = column().apply { addView(header("Pengaturan", theme.text)) }
        val content = scroll(body)
        val mobile = Switch(this).apply {
            text = "Boleh pakai data seluler"
            setTextColor(theme.text)
            look.type(this, 17, 600)
            isChecked = Settings.read(context).mobile
            minHeight = dp(56)
            val states = arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf())
            thumbTintList = ColorStateList(states, intArrayOf(theme.main, theme.muted))
            trackTintList = ColorStateList(states, intArrayOf(theme.main, theme.muted))
            setOnCheckedChangeListener { _, on ->
                if (Settings.saveMobile(context, on)) store.all().filter(Item::needsSync).forEach {
                    SyncWorker.schedule(context, it.id, replace = true)
                } else tell("Pengaturan belum tersimpan", "Ruang penyimpanan HP mungkin habis. Kosongkan sedikit, lalu coba lagi.")
            }
        }
        content.addView(mobile, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(4) })
        val items = store.all()
        val remaining = items.filter { !it.deleting && it.state !in listOf("failed", "ready") }
            .sumOf { (it.total - it.offset).coerceAtLeast(0) }
        content.addView(look.text(if (remaining > 0) "Masih ada ${size(remaining)} yang belum terkirim. Satu rekaman bisa ratusan MB."
            else "Satu rekaman bisa ratusan MB.", 15, theme.muted))

        val used = items.sumOf { item -> store.files(item.id).sumOf(File::length) + store.storageBytes(item.id) }
        content.addView(look.text("Penyimpanan", 17, theme.text, 600).apply { setPadding(0, dp(28), 0, dp(2)) })
        content.addView(look.text("Rekaman dan model memakai ${size(used)} di HP ini. Untuk melegakan, buka bendanya lalu pilih Lainnya.",
            15, theme.muted))

        content.addView(look.text("Tentang", 17, theme.text, 600).apply { setPadding(0, dp(28), 0, dp(6)) })
        content.addView(look.row().apply {
            minimumHeight = dp(48)
            addView(logo())
            addView(look.text("V3D ${BuildConfig.VERSION_NAME}", 15, theme.muted))
        })
        content.addView(look.text("Lisensi huruf Gabarito", 15, theme.text, 600).apply {
            minHeight = dp(48)
            gravity = Gravity.CENTER_VERTICAL
            background = look.ripple(theme.text, null, 14)
            look.asButton(this)
            setOnClickListener {
                ask("Lisensi huruf Gabarito", assets.open("OFL.txt").use { it.readBytes().decodeToString() }, Choice("Tutup"))
            }
        })
        open("settings", theme.background, !look.dark, body)
    }

    private fun segments(
        options: List<Pair<String, Int>>, start: Int, fill: Int, tint: Int, chosenFill: Int, chosenTint: Int, choose: (Int) -> Unit
    ) = RadioGroup(this).apply {
        orientation = LinearLayout.HORIZONTAL
        background = look.shape(fill, 26)
        setPadding(dp(2), dp(2), dp(2), dp(2))
        val states = arrayOf(intArrayOf(android.R.attr.state_checked), intArrayOf())
        options.forEach { (label, identifier) ->
            addView(RadioButton(context).apply {
                id = identifier
                text = label
                look.type(this, 16, 700)
                gravity = Gravity.CENTER
                buttonDrawable = null
                minHeight = dp(48)
                minimumHeight = dp(48)
                setPadding(dp(18), dp(6), dp(18), dp(6))
                setTextColor(ColorStateList(states, intArrayOf(chosenTint, tint)))
                background = StateListDrawable().apply {
                    addState(intArrayOf(android.R.attr.state_checked), look.shape(chosenFill, 24))
                }
            }, RadioGroup.LayoutParams(WRAP_CONTENT, WRAP_CONTENT, 1f))
        }
        check(start)
        setOnCheckedChangeListener { _, chosen -> choose(chosen) }
    }

    private fun field(parent: LinearLayout, label: String, value: String, type: Int): EditText {
        val input = EditText(this).apply {
            id = View.generateViewId()
            inputType = type // already single line; setSingleLine() would unmask the password field
            setText(value)
            setTextColor(theme.text)
            look.type(this, 17, 500)
            background = look.shape(theme.surface, 16)
            setPadding(dp(16), dp(12), dp(16), dp(12))
            minHeight = dp(54)
            isSaveEnabled = false
        }
        parent.addView(look.text(label, 15, theme.muted, 600).apply {
            labelFor = input.id
            setPadding(0, dp(16), 0, dp(6))
        })
        parent.addView(input, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        return input
    }

    private fun scroll(parent: LinearLayout): LinearLayout {
        val view = ScrollView(this).apply { clipToPadding = false }
        parent.addView(view, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        return column().apply {
            setPadding(dp(18), dp(6), dp(18), dp(18))
            isFocusableInTouchMode = true
            view.addView(this, FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            requestFocus()
        }
    }

    private fun stageOf(item: Item) = stages[item.look.coerceIn(stages.indices)]
    private fun validModel(item: Item) = item.modelBytes > 0 && if (item.tidy != null) store.model(item).length() > 0
        else store.original(item).length() == item.modelBytes
    private fun size(bytes: Long) = Formatter.formatFileSize(this, bytes)
    private fun column() = look.column()
    private fun dp(value: Int) = look.dp(value)

    private companion object {
        const val CAMERA_PERMISSION = 10
        const val NOTIFICATION_PERMISSION = 11
        const val STICKER_REQUEST = 12
        const val VIDEO_MODE = 102
        const val PHOTO_MODE = 103
        const val SWAP = 2500L
        const val WINDOW_CONFIGURATION = 0x20000000 // hidden CONFIG_WINDOW_CONFIGURATION, set on every rotation
        // Not "waiting_turn": the finished upload wakes it, and replacing it here could cancel its start.
        val pending = setOf("waiting", "waiting_network", "waiting_server", "server_error", "queued", "running")
    }
}
