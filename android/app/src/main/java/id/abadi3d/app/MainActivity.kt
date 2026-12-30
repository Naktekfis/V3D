package id.abadi3d.app

import android.Manifest
import android.app.Activity
import android.app.AlertDialog
import android.app.NotificationManager
import android.content.ClipData
import android.content.Intent
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.ImageDecoder
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.media.MediaMetadataRetriever
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.net.Uri
import android.text.InputType
import android.text.format.Formatter
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.RadioButton
import android.widget.RadioGroup
import android.widget.ScrollView
import android.widget.Switch
import android.widget.TextView
import android.widget.Toast
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.view.PreviewView
import androidx.core.content.FileProvider
import androidx.core.view.ViewCompat
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors
import javax.net.ssl.SSLHandshakeException

@ExperimentalCamera2Interop
class MainActivity : Activity() {
    private lateinit var store: Store
    private lateinit var root: LinearLayout
    private val main = Handler(Looper.getMainLooper())
    private val io = Executors.newSingleThreadExecutor()
    private var active = false
    private var page = "home"
    private var selected: String? = null
    private var capture: CaptureSession? = null
    private var preview: PreviewView? = null
    private var model: ModelView? = null
    private var modelContainer: LinearLayout? = null
    private var homeList: LinearLayout? = null
    private var captureBox: LinearLayout? = null
    private var polled = 0L
    private var detailStatus: TextView? = null
    private var loadingPanel: LinearLayout? = null
    private var loadingLine: TextView? = null
    private var mascot: MascotView? = null
    private var loadingStage: LoadingMessage? = null
    private var loadingSince = 0L
    private var detailControls: LinearLayout? = null
    private var nameInput: EditText? = null
    private var presetInput: RadioGroup? = null
    private var cameraMode = "video"
    private var listSignature = ""
    private var detailSignature = ""
    private val thumbnails = android.util.LruCache<String, Bitmap>(16)
    private val refresh = object : Runnable {
        override fun run() {
            if (!active) return
            if (page == "home") refreshHome()
            if (page == "detail") refreshDetail()
            poll()
            main.postDelayed(this, 1200)
        }
    }

    private val dark get() = resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK ==
        Configuration.UI_MODE_NIGHT_YES
    private val background get() = color("#F3F5F0", "#101713")
    private val foreground get() = color("#17251F", "#E4EEE7")
    private val muted get() = color("#43564C", "#ACBDB3")
    private val surface get() = color("#E4EBE4", "#222D25")
    private val accent get() = color("#125E4A", "#8AE7C7")
    private val onAccent get() = color("#FFFFFF", "#102A21")
    private val danger get() = color("#922D30", "#FFB3B3")

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        store = Store(this)
        WindowCompat.setDecorFitsSystemWindows(window, false)
        if (Build.VERSION.SDK_INT < 35) {
            @Suppress("DEPRECATION")
            window.statusBarColor = Color.TRANSPARENT
            @Suppress("DEPRECATION")
            window.navigationBarColor = Color.TRANSPARENT
        }
        WindowCompat.getInsetsController(window, window.decorView).apply {
            isAppearanceLightStatusBars = !dark
            isAppearanceLightNavigationBars = !dark
        }
        store.all().filter {
            it.deleting || it.state !in listOf("ready", "failed", "blocked", "unconfigured")
        }.forEach { SyncWorker.schedule(this, it.id) }

        val target = intent.getStringExtra("openModel") ?: savedInstanceState?.getString("selected")
        val draft = store.readDraft()
        if (target != null && target.matches(Regex("[a-f0-9-]{36}")) && store.item(target) != null) {
            openItem(target)
        } else if (draft != null && (savedInstanceState?.getString("page") == "name" ||
                recoveredVideo(draft) != null || draft.type == "photos" && store.files(draft.id).isNotEmpty())
        ) {
            showName(draft, "", savedInstanceState?.getString("name").orEmpty(),
                savedInstanceState?.getBoolean("detail") ?: false)
        } else if (savedInstanceState?.getString("page") == "settings") {
            showSettings()
        } else if (savedInstanceState?.getString("page") == "capture") {
            openCamera(savedInstanceState.getString("cameraMode") ?: "video")
        } else showHome()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        val id = intent.getStringExtra("openModel") ?: return
        if (id.matches(Regex("[a-f0-9-]{36}")) && !captureBusy()) openItem(id)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putString("page", page)
        outState.putString("selected", selected)
        outState.putString("cameraMode", cameraMode)
        outState.putString("name", nameInput?.text?.toString())
        outState.putBoolean("detail", presetInput?.checkedRadioButtonId == DETAIL_PRESET)
        super.onSaveInstanceState(outState)
    }

    override fun onResume() {
        super.onResume()
        active = true
        polled = 0
        capture?.activate()
        model?.onResume()
        main.removeCallbacks(refresh)
        main.post(refresh)
    }

    override fun onPause() {
        active = false
        capture?.pause()
        model?.onPause()
        mascot?.pause()
        main.removeCallbacks(refresh)
        super.onPause()
    }

    override fun onDestroy() {
        mascot?.pause()
        capture?.close()
        io.shutdown()
        super.onDestroy()
    }

    override fun onConfigurationChanged(newConfig: Configuration) {
        super.onConfigurationChanged(newConfig)
        preview?.post { capture?.rotate() }
        root.post {
            updateModelHeight()
            arrangeCapture()
        }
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
            "capture" -> if (!captureBusy()) showHome() else toast("Selesaikan rekaman untuk kembali.")
            "home" -> super.onBackPressed()
            else -> showHome()
        }
    }

    override fun onRequestPermissionsResult(requestCode: Int, permissions: Array<out String>, grantResults: IntArray) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults)
        if (requestCode == CAMERA_PERMISSION) {
            if (grantResults.firstOrNull() == PackageManager.PERMISSION_GRANTED) showCapture(cameraMode)
            else if (grantResults.isNotEmpty() && !shouldShowRequestPermissionRationale(Manifest.permission.CAMERA)) {
                // Android no longer shows its own prompt, so the only way forward is the app settings page.
                confirm("Izin kamera mati", "Buka Izin di pengaturan aplikasi, lalu izinkan Kamera.", "Buka pengaturan") {
                    startActivity(Intent(android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.fromParts("package", packageName, null)))
                }
            } else toast("Izin kamera diperlukan untuk merekam benda.")
        }
    }

    private fun reset(screen: String, title: String, back: Boolean = true) {
        capture?.close()
        capture = null
        preview = null
        if (active) model?.onPause()
        model = null
        modelContainer = null
        clearMascot()
        loadingPanel = null
        loadingLine = null
        loadingStage = null
        detailStatus = null
        detailControls = null
        nameInput = null
        presetInput = null
        homeList = null
        captureBox = null
        detailSignature = ""
        listSignature = ""
        page = screen
        selected = null
        if (page == "capture") window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        root = column()
        root.setBackgroundColor(background)
        ViewCompat.setOnApplyWindowInsetsListener(root) { view, insets ->
            val bars = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
            val ime = insets.getInsets(WindowInsetsCompat.Type.ime())
            view.setPadding(bars.left, bars.top, bars.right, maxOf(bars.bottom, ime.bottom))
            insets
        }
        val heading = row().apply {
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(16), dp(4), dp(16), dp(4))
        }
        if (back) heading.addView(action("‹") { onBackPressed() }.apply {
            contentDescription = "Kembali"
            textSize = 27f
            setPadding(0, 0, 0, 0)
        }, LinearLayout.LayoutParams(dp(48), WRAP_CONTENT).apply { marginEnd = dp(8) })
        heading.addView(text(title, if (back) 22 else 27, bold = true).apply {
            ViewCompat.setAccessibilityHeading(this, true)
            setPadding(dp(4), dp(8), dp(4), dp(8))
        }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        if (screen == "home") heading.addView(action("Pengaturan") { showSettings() }, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT))
        root.addView(heading)
        setContentView(root)
        ViewCompat.requestApplyInsets(root)
    }

    private fun showHome() {
        reset("home", "Vt3D", back = false)
        val content = scroll()
        content.addView(text("Koleksi benda", 22, bold = true).apply { ViewCompat.setAccessibilityHeading(this, true) })
        homeList = column().also { content.addView(it) }
        val footer = column()
        footer.setPadding(dp(20), dp(8), dp(20), dp(12))
        val draft = store.readDraft()
        footer.addView(action(if (draft != null) "Lanjutkan draf" else "Rekam benda", primary = true) {
            val current = store.readDraft()
            when {
                current == null -> openCamera("video")
                recoveredVideo(current) != null -> showName(current, "Video sebelumnya ditemukan.")
                else -> openCamera(current.type)
            }
        })
        root.addView(footer)
        refreshHome()
    }

    private fun refreshHome() {
        val content = homeList ?: return
        val items = store.all()
        val fingerprint = items.joinToString("\n") { "${it.id}${it.name}${label(it)}" }
        if (listSignature == "x$fingerprint") return
        listSignature = "x$fingerprint"
        content.removeAllViews()
        if (items.isEmpty()) {
            content.addView(text("Rekam benda pertama untuk mulai mengisi koleksi.", 16, muted))
            return
        }
        items.forEach { item ->
            val target = row().apply {
                isClickable = true
                isFocusable = true
                minimumHeight = dp(76)
                gravity = Gravity.CENTER_VERTICAL
                setPadding(0, dp(8), 0, dp(8))
                setOnClickListener { openItem(item.id) }
            }
            val thumbnail = ImageView(this).apply {
                scaleType = ImageView.ScaleType.CENTER_CROP
                background = rounded(surface, 12)
                clipToOutline = true
                importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                val image = thumbnails[item.id] ?: BitmapFactory.decodeFile(store.thumb(item.id).path)?.also {
                    thumbnails.put(item.id, it)
                }
                if (image == null) {
                    scaleType = ImageView.ScaleType.CENTER_INSIDE
                    setImageResource(R.drawable.ic_app)
                } else setImageBitmap(image)
            }
            target.addView(thumbnail, LinearLayout.LayoutParams(dp(56), dp(56)).apply { marginEnd = dp(14) })
            val summary = column()
            summary.addView(text(item.name, 19, bold = true))
            summary.addView(text(label(item), 15, if (item.state in failures) danger else muted))
            target.addView(summary, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
            content.addView(target)
            content.addView(View(this).apply { setBackgroundColor(surface) }, LinearLayout.LayoutParams(MATCH_PARENT, dp(1)))
        }
    }

    private fun openCamera(mode: String) {
        cameraMode = mode
        if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) showCapture(mode)
        else requestPermissions(arrayOf(Manifest.permission.CAMERA), CAMERA_PERMISSION)
    }

    private fun showCapture(mode: String) {
        cameraMode = mode
        reset("capture", "Rekam benda")
        val box = LinearLayout(this)
        root.addView(box, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        val content = column().apply { setPadding(dp(20), dp(4), dp(20), dp(12)) }
        val modes = row()
        val draft = store.readDraft()
        listOf("video" to "Video", "photos" to "Foto detail").forEach { (key, label) ->
            val button = action(label, primary = mode == key) { showCapture(key) }
            button.isEnabled = draft == null
            button.isSelected = key == mode
            modes.addView(button, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f)
                .apply { if (key == "video") marginEnd = dp(4) })
        }
        content.addView(modes)
        val flash = action("Flash: mati") { capture?.toggleTorch() }.apply { visibility = View.GONE }
        content.addView(flash, LinearLayout.LayoutParams(WRAP_CONTENT, WRAP_CONTENT).apply {
            gravity = Gravity.END
            topMargin = dp(6)
        })
        val live = PreviewView(this).apply {
            scaleType = PreviewView.ScaleType.FIT_CENTER
            implementationMode = PreviewView.ImplementationMode.COMPATIBLE
            contentDescription = "Pratinjau kamera belakang"
            setBackgroundColor(Color.BLACK)
        }
        preview = live
        val ring = RingView(this).apply { visibility = View.GONE }
        box.addView(FrameLayout(this).apply {
            addView(live, FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            addView(GuideView(context, if (mode == "video") 16f / 9 else 4f / 3),
                FrameLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
            addView(ring, FrameLayout.LayoutParams(dp(76), dp(76), Gravity.TOP or Gravity.CENTER_HORIZONTAL).apply {
                setMargins(dp(10), dp(10), dp(10), dp(10))
            })
        })
        box.addView(ScrollView(this).apply { addView(content) })
        captureBox = box
        arrangeCapture()
        val caption = text("Membuka kamera…", 17, accent, bold = true)
        // Long hints take two lines; the preview must not jump when they change.
        caption.minLines = 2
        content.addView(caption)
        val buttons = row()
        val start = action(if (draft != null && mode == "photos") "Lanjutkan" else "Mulai", primary = true) {
            capture?.start()
        }
        val stop = action("Selesai") {
            val turn = capture?.shortTurn()
            if (turn == null) capture?.stop()
            else confirm("Putaran baru $turn%", "Bagian yang belum terekam bisa hilang dari model.",
                "Selesai saja", cancel = "Lanjut merekam") { capture?.stop() }
        }
        buttons.addView(start, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginEnd = dp(4) })
        buttons.addView(stop, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        content.addView(buttons)
        content.addView(text("Kelilingi benda satu putaran penuh, pelan, sekitar 40 sampai 60 detik. Benda diam dan terlihat utuh, dengan sedikit ruang di sekelilingnya.", 15))
        content.addView(text("Alas bermotif seperti koran membantu. Hindari alas polos dan mengilap. Benda bening juga sulit terbaca.", 15, muted))
        val discard = action("Buang draf") {
            store.readDraft()?.let { pending ->
                confirm("Buang draf?", "Rekaman ini akan dihapus dari HP.", "Buang") {
                    capture?.close()
                    store.discardDraft(pending.id)
                    showHome()
                }
            }
        }
        content.addView(discard)
        capture = CaptureSession(this, store, live, mode, { state ->
            caption.text = state.caption
            ring.show(state.turn, state.fast)
            start.isEnabled = state.canStart
            stop.isEnabled = state.canFinish
            flash.isEnabled = !state.busy
            val finishing = state.canFinish && !state.canStart
            if (stop.tag != finishing) {
                stop.tag = finishing
                paint(stop, finishing)
            }
            discard.visibility = if (store.readDraft() == null || state.busy) View.GONE else View.VISIBLE
            for (index in 0 until modes.childCount) {
                modes.getChildAt(index).isEnabled = !state.busy && store.readDraft() == null
            }
        }, { on ->
            flash.visibility = View.VISIBLE
            flash.text = if (on) "Flash: nyala" else "Flash: mati"
            paint(flash, on)
        }) { completed, note ->
            if (page == "capture") showName(completed, note)
        }
        if (active) capture?.activate()
    }

    private fun arrangeCapture() {
        val box = captureBox ?: return
        val wide = resources.configuration.orientation == Configuration.ORIENTATION_LANDSCAPE
        box.orientation = if (wide) LinearLayout.HORIZONTAL else LinearLayout.VERTICAL
        box.getChildAt(0).layoutParams =
            LinearLayout.LayoutParams(if (wide) 0 else MATCH_PARENT, if (wide) MATCH_PARENT else 0, 1f)
        box.getChildAt(1).layoutParams =
            LinearLayout.LayoutParams(if (wide) dp(320) else MATCH_PARENT, if (wide) MATCH_PARENT else WRAP_CONTENT)
    }

    private fun captureBusy() = capture?.isBusy() == true

    private fun recoveredVideo(draft: Draft): File? {
        if (draft.type != "video") return null
        val folder = store.source(draft.id)
        val final = File(folder, "video.mp4")
        if (final.isFile && videoDuration(final) > 0) return final
        val partial = File(folder, "video.part.mp4")
        return final.takeIf { partial.length() <= JOB_LIMIT && videoDuration(partial) > 0 && partial.renameTo(final) }
    }

    private fun showName(draft: Draft, note: String, previous: String = "", detail: Boolean = false) {
        reset("name", "Simpan rekaman")
        val content = scroll()
        val files = store.files(draft.id)
        val duration = if (draft.type == "video") files.firstOrNull()?.let(::videoDuration) ?: 0L else 0L
        val captureSummary = if (draft.type == "video") "Video · ${duration / 1000} detik"
            else "Foto detail · ${files.size} foto"
        content.addView(text("$captureSummary · ${size(files.sumOf(File::length))}", 16, muted))
        if (note.isNotBlank()) content.addView(text(note, 16, muted))
        if (draft.type == "video" && duration < 40_000) {
            content.addView(text("Video kurang dari 40 detik. Rekam lebih lama agar lebih banyak sisi terlihat.", 16, danger))
        }
        val name = field(content, "Nama benda", previous, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES)
        nameInput = name
        name.filters = arrayOf(android.text.InputFilter.LengthFilter(100))
        content.addView(text("Kualitas model", 18, bold = true))
        val presets = RadioGroup(this).apply {
            addView(choice("Cepat · hasil lebih cepat selesai", PREVIEW_PRESET))
            addView(choice("Detail · lebih halus, lebih lama", DETAIL_PRESET))
            check(if (detail) DETAIL_PRESET else PREVIEW_PRESET)
        }
        presetInput = presets
        content.addView(presets)
        content.addView(action("Simpan dan unggah", primary = true) {
            val title = name.text.toString().trim()
            if (title.isEmpty()) {
                name.error = "Isi nama benda."
                name.requestFocus()
                return@action
            }
            try {
                val item = store.saveDraft(draft, title, if (presets.checkedRadioButtonId == DETAIL_PRESET)
                    "detail" else "preview")
                createThumbnail(item)
                SyncWorker.schedule(this, item.id)
                showHome()
                askNotifications()
            } catch (_: Exception) {
                toast("Rekaman belum tersimpan. Periksa ruang penyimpanan.")
            }
        })
        content.addView(action("Rekam ulang") {
            confirm("Rekam ulang?", "Draf ini akan dihapus.", "Rekam ulang") {
                store.discardDraft(draft.id)
                openCamera(draft.type)
            }
        })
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

    private fun createThumbnail(item: Item) {
        io.execute {
            val source = store.files(item.id).firstOrNull() ?: return@execute
            try {
                val bitmap = if (item.type == "video") {
                    val media = MediaMetadataRetriever()
                    try {
                        media.setDataSource(source.path)
                        if (Build.VERSION.SDK_INT >= 27) media.getScaledFrameAtTime(-1, MediaMetadataRetriever.OPTION_CLOSEST_SYNC, 160, 160)
                        else media.frameAtTime
                    } finally {
                        media.release()
                    }
                } else if (Build.VERSION.SDK_INT >= 28) {
                    ImageDecoder.decodeBitmap(ImageDecoder.createSource(source)) { decoder, info, _ ->
                        val rate = 160f / maxOf(info.size.width, info.size.height)
                        decoder.setTargetSize((rate * info.size.width).toInt().coerceAtLeast(1),
                            (rate * info.size.height).toInt().coerceAtLeast(1))
                        decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                    }
                } else BitmapFactory.decodeFile(source.path, BitmapFactory.Options().apply { inSampleSize = 8 })
                if (bitmap != null && store.item(item.id) != null) {
                    val thumbnail = Bitmap.createScaledBitmap(bitmap, 160, 160, true)
                    FileOutputStream(store.thumb(item.id)).use { thumbnail.compress(Bitmap.CompressFormat.JPEG, 88, it) }
                    if (thumbnail !== bitmap) thumbnail.recycle()
                    bitmap.recycle()
                    main.post {
                        listSignature = ""
                        if (page == "home") refreshHome()
                    }
                }
            } catch (_: Exception) {
                // A missing thumbnail uses the collection placeholder.
            }
        }
    }

    private fun openItem(id: String) {
        val item = store.item(id) ?: return showHome()
        if (item.state == "ready" && !item.deleting && validModel(item)) showModel(item)
        else {
            reset("detail", item.name)
            selected = item.id
            val content = scroll()
            loadingPanel = column().apply {
                gravity = Gravity.CENTER_HORIZONTAL
                visibility = View.GONE
                loadingLine = text("", 20, bold = true).apply {
                    gravity = Gravity.CENTER
                    importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
                }.also { addView(it) }
            }.also { content.addView(it) }
            detailStatus = text("", 20, bold = true).also { content.addView(it) }
            content.addView(text("${preset(item)} · ${size(item.total)}", 16, muted))
            detailControls = column().also { content.addView(it) }
            refreshDetail()
        }
    }

    private fun refreshDetail() {
        val id = selected ?: return
        val item = store.item(id) ?: return showHome()
        refreshLoading(item)
        val state = label(item)
        val signature = "$state:${item.state}:${item.deleting}:${item.modelBytes}"
        if (signature == detailSignature) return
        detailSignature = signature
        detailStatus?.text = state
        val controls = detailControls ?: return
        controls.removeAllViews()
        if (item.deleting) {
            if (item.state in listOf("blocked", "unconfigured")) controls.addView(action("Pengaturan") { showSettings() })
            return
        }
        if (item.state == "ready" && validModel(item)) controls.addView(action("Buka model", primary = true) { showModel(item) })
        if (item.state in listOf("failed", "server_error", "server_full")) {
            controls.addView(action("Rekam ulang", primary = item.state == "failed") { openCamera(item.type) })
        }
        if (item.state in listOf("blocked", "unconfigured")) {
            controls.addView(action("Pengaturan", primary = true) { showSettings() })
        }
        if (item.state == "ready" && !validModel(item)) controls.addView(action("Unduh kembali", primary = true) {
            store.change(item.id) { it.copy(state = "waiting", modelBytes = 0) }
            SyncWorker.schedule(this, item.id, replace = true)
            refreshDetail()
        })
        controls.addView(action("Hapus objek") { askDelete(item) })
    }

    private fun refreshLoading(item: Item) {
        val panel = loadingPanel ?: return
        val stage = if (item.deleting) null else loadingMessage(item.state, item.stage, 0)
        if (stage != loadingStage) {
            if (stage?.model != loadingStage?.model) {
                clearMascot()
                if (stage != null) {
                    mascot = MascotView(this, stage.model, background).also {
                        panel.addView(it, 0, LinearLayout.LayoutParams(dp(160), dp(160)))
                    }
                }
            }
            loadingStage = stage
            loadingSince = SystemClock.elapsedRealtime()
        }
        val visibility = if (stage == null) View.GONE else View.VISIBLE
        if (panel.visibility != visibility) {
            panel.visibility = visibility
            detailStatus?.apply {
                textSize = if (stage == null) 20f else 15f
                gravity = if (stage == null) Gravity.TOP or Gravity.START else Gravity.CENTER
                setTextColor(if (stage == null) this@MainActivity.foreground else muted)
            }
        }
        if (stage != null) {
            val message = loadingMessage(item.state, item.stage, SystemClock.elapsedRealtime() - loadingSince)
            loadingLine?.let { if (it.text != message?.line) it.text = message?.line }
            if (active) mascot?.resume()
        }
    }

    private fun clearMascot() {
        mascot?.let {
            it.pause()
            loadingPanel?.removeView(it)
        }
        mascot = null
    }

    private fun showModel(item: Item) {
        reset("model", item.name)
        selected = item.id
        val content = scroll()
        val frame = column()
        modelContainer = frame
        val status = text("", 15, danger).apply { visibility = View.GONE }
        val display = ModelView(this, store.model(item.id), dark) {
            status.text = it
            status.visibility = View.VISIBLE
        }
        model = display
        frame.addView(display, LinearLayout.LayoutParams(MATCH_PARENT, MATCH_PARENT))
        content.addView(frame, LinearLayout.LayoutParams(MATCH_PARENT, dp(300)))
        updateModelHeight()
        if (!active) display.onPause()
        content.addView(status)
        content.addView(text("Geser untuk memutar, cubit untuk memperbesar.", 15, muted))
        val controls = row()
        controls.addView(action("Atur ulang") { display.reset() },
            LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginEnd = dp(4) })
        controls.addView(action("Bagikan GLB", primary = true) { share(item) },
            LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        content.addView(controls)
        content.addView(text("${preset(item)} · ${size(item.modelBytes)} · Tersedia luring", 15, muted))
        item.metrics.optJSONObject("capture")?.optJSONArray("tips")?.let { tips ->
            for (i in 0 until minOf(tips.length(), 2)) content.addView(text(tips.optString(i), 15))
        }
        listOf("compromises" to "Penyesuaian model", "warnings" to "Catatan").forEach { (key, title) ->
            val notes = item.metrics.optJSONArray(key)
            if (notes != null && notes.length() > 0) {
                content.addView(text(title, 17, bold = true))
                for (i in 0 until notes.length()) content.addView(text(notes.optString(i), 15, muted))
            }
        }
        if (store.files(item.id).isNotEmpty()) {
            val remove = action("Hapus rekaman asli") {
                confirm("Hapus rekaman asli?", "Model tetap bisa dilihat dan dibagikan.", "Hapus") {
                    if (store.deleteOriginal(item.id)) {
                        viewOriginalDeleted(content, item)
                    } else toast("Rekaman asli belum berhasil dihapus.")
                }
            }
            content.addView(remove)
            remove.tag = "original"
        }
        content.addView(action("Hapus objek") { askDelete(item) })
    }

    private fun updateModelHeight() {
        val view = modelContainer ?: return
        val config = resources.configuration
        val height = if (config.orientation == Configuration.ORIENTATION_LANDSCAPE) 220
            else (config.screenHeightDp * 0.48).toInt().coerceIn(240, 500)
        view.layoutParams.height = dp(height)
        view.requestLayout()
    }

    private fun viewOriginalDeleted(content: LinearLayout, item: Item) {
        content.findViewWithTag<View>("original")?.visibility = View.GONE
        toast("Rekaman asli ${item.name} dihapus.")
    }

    private fun share(item: Item) {
        if (!validModel(item)) return toast("Berkas model tidak tersedia.")
        val filename = item.name.replace(Regex("[\\\\/:*?\"<>|]"), "_") + ".glb"
        val uri = FileProvider.getUriForFile(this, "$packageName.models", store.model(item.id), filename)
        val send = Intent(Intent.ACTION_SEND).apply {
            type = "model/gltf-binary"
            putExtra(Intent.EXTRA_STREAM, uri)
            clipData = ClipData.newRawUri(item.name, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        startActivity(Intent.createChooser(send, "Bagikan model"))
    }

    private fun askDelete(item: Item) {
        confirm("Hapus objek?", "Model dan rekaman akan dihapus dari HP dan server.", "Hapus") {
            val changed = store.change(item.id) { it.copy(deleting = true, message = "") } ?: return@confirm
            if (changed.remoteStarted || !store.delete(item.id)) {
                SyncWorker.schedule(this, item.id, replace = true)
            }
            getSystemService(NotificationManager::class.java).cancel(item.id.hashCode())
            showHome()
        }
    }

    private fun showSettings() {
        reset("settings", "Pengaturan")
        val saved = Settings.read(this)
        val content = scroll()
        val lan = field(content, "Alamat server LAN", saved.lan, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        val vpn = field(content, "Alamat server VPN (opsional)", saved.vpn, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI)
        val token = field(content, "Token server", saved.token, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD)
        val pin = field(content, "Sidik jari sertifikat SHA-256", saved.fingerprint, InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS)
        val mobile = Switch(this).apply {
            text = "Izinkan data seluler"
            textSize = 18f
            setTextColor(this@MainActivity.foreground)
            isChecked = saved.mobile
            minHeight = dp(48)
        }
        content.addView(mobile, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(12) })
        val remaining = store.all().filter { !it.deleting && it.state !in listOf("failed", "ready") }
            .sumOf { (it.total - it.offset).coerceAtLeast(0) }
        content.addView(text("Sisa unggahan sekarang ${size(remaining)}. Rekaman baru dapat berukuran ratusan MB.", 15, muted))
        val feedback = text("", 16, muted)
        feedback.accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        fun entered() = Settings(lan.text.toString().trim(), vpn.text.toString().trim(), token.text.toString().trim(),
            pin.text.toString().trim(), mobile.isChecked)
        val buttons = row()
        val test = action("Tes koneksi") {}
        test.setOnClickListener {
            val value = entered()
            val invalid = value.validate()
            if (invalid != null) {
                feedback.text = invalid
                return@setOnClickListener
            }
            feedback.text = "Menguji koneksi…"
            test.isEnabled = false
            io.execute {
                val result = try {
                    Server(this, value).check()
                    "Koneksi berhasil. Token dan sertifikat diterima."
                } catch (_: WaitingForNetwork) {
                    if (value.mobile) "Jaringan belum tersedia." else "Menunggu WiFi."
                } catch (_: SSLHandshakeException) {
                    "Sertifikat tidak cocok atau tidak dapat diverifikasi."
                } catch (error: ServerError) {
                    error.display()
                } catch (_: Exception) {
                    "Server belum dapat dihubungi."
                }
                main.post {
                    if (page == "settings" && !isDestroyed) {
                        feedback.text = result
                        test.isEnabled = true
                    }
                }
            }
        }
        buttons.addView(test, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f).apply { marginEnd = dp(4) })
        buttons.addView(action("Simpan", primary = true) {
            val value = entered()
            val invalid = value.validate()
            if (invalid != null && listOf(value.lan, value.vpn, value.token, value.fingerprint)
                    .any(String::isNotBlank)
            ) {
                feedback.text = invalid
                return@action
            }
            if (!value.save(this)) {
                feedback.text = "Pengaturan belum tersimpan. Periksa ruang penyimpanan."
                return@action
            }
            store.all().filter { it.deleting || it.state !in listOf("ready", "failed") }.forEach { item ->
                store.change(item.id) { it.copy(state = "waiting", message = "") }
                SyncWorker.schedule(this, item.id, replace = true)
            }
            showHome()
        }, LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f))
        content.addView(buttons)
        content.addView(feedback)
    }

    private fun label(item: Item): String {
        if (item.deleting) return item.message.ifBlank { "Menunggu penghapusan" }
        val settings = Settings.read(this)
        return when (item.state) {
            "unconfigured" -> item.message.ifBlank { "Atur koneksi server" }
            "blocked" -> item.message
            "waiting", "waiting_network", "uploading", "waiting_server" -> {
                when {
                    settings.validate() != null -> "Atur koneksi server"
                    permittedNetwork(this, settings.mobile) == null ->
                        if (settings.mobile) "Menunggu jaringan" else "Menunggu WiFi"
                    item.state == "uploading" && item.total > 0 -> "Mengunggah ${item.offset * 100 / item.total}%"
                    else -> "Menunggu server"
                }
            }
            "queued" -> "Menunggu giliran"
            "running" -> "Sedang diproses: ${stages[item.stage] ?: "menyiapkan model"}"
            "downloading" -> "Mengunduh model"
            "ready" -> if (validModel(item)) "Siap" else "Model perlu diunduh kembali"
            in failures -> "Gagal: ${item.message}"
            else -> "Menunggu server"
        }
    }

    private fun choice(label: String, identifier: Int) = RadioButton(this).apply {
        id = identifier
        text = label
        textSize = 17f
        minHeight = dp(48)
        setTextColor(this@MainActivity.foreground)
    }

    private fun field(parent: LinearLayout, label: String, value: String, type: Int): EditText {
        val input = EditText(this).apply {
            id = View.generateViewId()
            inputType = type // already single line; setSingleLine() would unmask the password field
            setText(value)
            setTextColor(this@MainActivity.foreground)
            textSize = 17f
            minHeight = dp(48)
            isSaveEnabled = false
        }
        parent.addView(text(label, 15, muted, bold = true).apply {
            labelFor = input.id
            setPadding(0, dp(16), 0, 0)
        })
        parent.addView(input, LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
        return input
    }

    private fun scroll(): LinearLayout {
        val view = ScrollView(this).apply {
            isFillViewport = true
            clipToPadding = false
        }
        root.addView(view, LinearLayout.LayoutParams(MATCH_PARENT, 0, 1f))
        return column().apply {
            setPadding(dp(20), dp(6), dp(20), dp(18))
            isFocusableInTouchMode = true
            view.addView(this, android.widget.FrameLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT))
            requestFocus()
        }
    }

    private fun action(label: String, primary: Boolean = false, run: () -> Unit) = Button(this).apply {
        text = label
        textSize = 16f
        setAllCaps(false)
        minHeight = dp(48)
        minimumHeight = dp(48)
        minWidth = dp(48)
        minimumWidth = dp(48)
        setPadding(dp(12), dp(9), dp(12), dp(9))
        stateListAnimator = null // the elevation shadow was clipped by the rows
        paint(this, primary)
        layoutParams = LinearLayout.LayoutParams(MATCH_PARENT, WRAP_CONTENT).apply { topMargin = dp(6) }
        setOnClickListener { run() }
    }

    private fun paint(button: Button, primary: Boolean) = button.run {
        val base = rounded(if (primary) accent else surface, 14)
        val disabled = rounded(surface, 14)
        val states = android.graphics.drawable.StateListDrawable().apply {
            addState(intArrayOf(-android.R.attr.state_enabled), disabled)
            addState(intArrayOf(), base)
        }
        setTextColor(android.content.res.ColorStateList(
            arrayOf(intArrayOf(-android.R.attr.state_enabled), intArrayOf()),
            intArrayOf(muted, if (primary) onAccent else accent)
        ))
        background = android.graphics.drawable.RippleDrawable(
            android.content.res.ColorStateList.valueOf(color("#280D4233", "#309CCEBB")), states, null
        )
    }

    private fun text(value: String, size: Int, tint: Int = foreground, bold: Boolean = false) = TextView(this).apply {
        text = value
        textSize = size.toFloat()
        setTextColor(tint)
        if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
        setPadding(0, dp(5), 0, dp(5))
    }

    private fun confirm(title: String, message: String, button: String, cancel: String = "Batal", run: () -> Unit) {
        AlertDialog.Builder(this).setTitle(title).setMessage(message)
            .setNegativeButton(cancel, null).setPositiveButton(button) { _, _ -> run() }.show()
    }

    private fun validModel(item: Item) = item.modelBytes > 0 && store.model(item.id).length() == item.modelBytes
    private fun preset(item: Item) = if (item.preset == "preview") "Cepat" else "Detail"
    private fun size(bytes: Long) = Formatter.formatFileSize(this, bytes)
    private fun toast(message: String) = Toast.makeText(this, message, Toast.LENGTH_LONG).show()
    private fun column() = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
    private fun row() = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
    private fun dp(value: Int) = (value * resources.displayMetrics.density + 0.5f).toInt()
    private fun color(light: String, dark: String) = Color.parseColor(if (this.dark) dark else light)
    private fun rounded(fill: Int, radius: Int) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(radius).toFloat()
    }

    private companion object {
        const val CAMERA_PERMISSION = 10
        const val NOTIFICATION_PERMISSION = 11
        const val PREVIEW_PRESET = 100
        const val DETAIL_PRESET = 101
        val pending = setOf("waiting", "waiting_network", "waiting_server", "server_error", "queued", "running")
        val failures = setOf("failed", "blocked", "server_full", "device_full", "server_error")
        val stages = mapOf("frames" to "memilih gambar", "poses" to "mencari posisi kamera",
            "masks" to "memisahkan objek", "mesh" to "membentuk permukaan",
            "texture" to "membuat tekstur", "export" to "menyiapkan berkas GLB")
    }
}
