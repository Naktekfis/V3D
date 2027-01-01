package id.v3d.app

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Bitmap
import android.graphics.SurfaceTexture
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.view.Choreographer
import android.view.GestureDetector
import android.view.HapticFeedbackConstants
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.TextureView
import android.view.accessibility.AccessibilityNodeInfo

/**
 * The stage: a plate with one object that can be turned, zoomed and made to jump. A [hopping] object is a mascot.
 * It owns its thread and EGL context, and drops both on [pause], so sheets and page changes never meet a lost context.
 */
internal class ModelView(
    context: Context, private var stage: Stage, private val hopping: Boolean,
    @Volatile private var load: () -> Glb, private val opening: Boolean = false, private val editing: Boolean = false,
    private var arriving: Boolean = false, private val issue: () -> Unit
) : TextureView(context), TextureView.SurfaceTextureListener {
    val animated = ValueAnimator.areAnimatorsEnabled()
    var onZoom: (Boolean) -> Unit = {}
    /** Replaces the hop of a tap. */
    var onTap: (() -> Unit)? = null
    var onFirstFrame: (() -> Unit)? = null
    var touched = 0L
        private set
    private val motion = if (opening) Motion(animated, false, 0.4f, 40f) else Motion(animated, hopping).apply { if (editing && spinning) toggleSpin() }
    @Volatile private var light = 1f
    private var frames: Frames? = null
    private var resumed = false
    private var failures = 0
    private var enlarged = false
    private var ringVisible = hopping

    init {
        surfaceTextureListener = this
        isOpaque = !opening // its wall is the page behind, so both change colour in the same frame
        if (hopping || opening) importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        else {
            contentDescription = if (editing) "Model 3D. Geser untuk memutar, cubit untuk memperbesar."
                else "Model 3D. Geser untuk memutar, cubit untuk memperbesar, ketuk supaya lompat."
            importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES
            isFocusable = true
        }
        isClickable = true
    }

    fun resume() {
        resumed = true
        surfaceTexture?.let { start(it) }
    }

    fun pause() {
        resumed = false
        stop()
    }

    fun paint(stage: Stage) {
        this.stage = stage
        change { }
    }

    /** Puts another object on the stage. */
    fun show(load: () -> Glb) {
        this.load = load
        frames?.show(load)
    }

    fun brighten(value: Float) {
        light = value
        change { }
    }

    fun fill(part: Float) = change { fill(part) }
    fun showProgress(percent: Int?) = change {
        ringVisible = percent != null
        fill((percent ?: 0) / 100f, immediate = true)
    }

    fun toggleSpin() = change { toggleSpin() }

    fun hop() {
        performHapticFeedback(HapticFeedbackConstants.VIRTUAL_KEY)
        change { jump() }
    }

    /** Hands over a picture of the stage as it is now, on a background thread; does nothing before the stage is ready. */
    fun photo(done: (Bitmap) -> Unit) {
        frames?.photo(done)
    }

    override fun performClick(): Boolean {
        super.performClick()
        onTap?.invoke() ?: if (!editing) hop() else Unit
        return true
    }

    private fun change(move: Motion.() -> Unit) {
        val running = frames
        if (running == null) motion.move() else running.post { motion.move() }
    }

    private val pinch = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(detector: ScaleGestureDetector): Boolean {
            val factor = detector.scaleFactor
            change { zoomBy(factor) }
            return true
        }
    })
    private var flung = false
    private val drag = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onScroll(first: MotionEvent?, last: MotionEvent, dx: Float, dy: Float): Boolean {
            if (last.pointerCount != 1 || pinch.isInProgress) return false
            val step = degreesPerPixel()
            change { drag(-dx * step, -dy * step) }
            return true
        }

        override fun onFling(first: MotionEvent?, last: MotionEvent, speedX: Float, speedY: Float): Boolean {
            flung = true
            val step = degreesPerPixel()
            change { release(speedX * step) }
            return true
        }

        override fun onSingleTapUp(event: MotionEvent) = performClick()
    }).apply { setIsLongpressEnabled(false) }

    private fun degreesPerPixel() = 180f / minOf(width, height).coerceAtLeast(1)

    @Suppress("ClickableViewAccessibility") // onSingleTapUp calls performClick
    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (event.actionMasked == MotionEvent.ACTION_DOWN) {
            flung = false
            touched = SystemClock.uptimeMillis()
            change { grab() }
        }
        pinch.onTouchEvent(event)
        drag.onTouchEvent(event)
        if (event.actionMasked in listOf(MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL) && !flung) change { release() }
        return true
    }

    override fun onInitializeAccessibilityNodeInfo(info: AccessibilityNodeInfo) {
        super.onInitializeAccessibilityNodeInfo(info)
        if (!editing) info.addAction(AccessibilityNodeInfo.AccessibilityAction(AccessibilityNodeInfo.ACTION_CLICK, "Lompat"))
        actions.forEach { (id, text) -> info.addAction(AccessibilityNodeInfo.AccessibilityAction(id, text)) }
    }

    override fun performAccessibilityAction(action: Int, arguments: Bundle?): Boolean {
        when (action) {
            ROTATE_LEFT -> change { drag(-15f, 0f) }
            ROTATE_RIGHT -> change { drag(15f, 0f) }
            ROTATE_UP -> change { drag(0f, 15f) }
            ROTATE_DOWN -> change { drag(0f, -15f) }
            ZOOM_IN -> change { zoomBy(1.2f) }
            ZOOM_OUT -> change { zoomBy(1 / 1.2f) }
            else -> return super.performAccessibilityAction(action, arguments)
        }
        return true
    }

    override fun onSurfaceTextureAvailable(surface: SurfaceTexture, width: Int, height: Int) = start(surface)

    override fun onSurfaceTextureSizeChanged(surface: SurfaceTexture, width: Int, height: Int) {
        frames?.resize(width, height) ?: start(surface)
    }

    override fun onSurfaceTextureDestroyed(surface: SurfaceTexture): Boolean {
        stop()
        return true
    }

    override fun onSurfaceTextureUpdated(surface: SurfaceTexture) {
        onFirstFrame?.invoke()
        onFirstFrame = null
    }

    private fun start(surface: SurfaceTexture) {
        if (resumed && failures < 2 && frames == null && width > 0 && height > 0) frames = Frames(surface, width, height)
    }

    private fun stop() {
        frames?.close()
        frames = null
    }

    // A driver can lose the context at any time, so the first failure only starts over.
    private fun failed(source: Frames) {
        if (frames !== source) return
        failures++
        stop()
        if (failures < 2) surfaceTexture?.let(::start) else issue()
    }

    private inner class Frames(surface: SurfaceTexture, private var width: Int, private var height: Int) {
        private val thread = HandlerThread("Stage GL").apply { start() }
        private val handler = Handler(thread.looper)
        private var egl: Egl? = null
        private var renderer: StageRenderer? = null
        private var previous = 0L
        private var redraws = 0
        private var picture: ((Bitmap) -> Unit)? = null
        @Volatile private var closed = false
        private val tick = Choreographer.FrameCallback { guarded { draw() } }
        private val wake = Runnable { guarded { schedule() } }

        init {
            handler.post {
                guarded {
                    egl = Egl(surface, width, height)
                    val renderer = StageRenderer().also { renderer = it }
                    draw() // the empty stage shows at once, a large model takes a moment
                    renderer.load(load())
                    if (!closed && arriving) {
                        arriving = false
                        motion.arrive()
                    }
                    previous = 0
                    schedule()
                }
            }
        }

        fun post(change: () -> Unit) {
            handler.post {
                guarded {
                    advance()
                    change()
                    schedule()
                }
            }
        }

        // The buffer in flight still has the old size, so one frame is not enough.
        fun resize(width: Int, height: Int) = post {
            this.width = width
            this.height = height
            redraws = 2
        }

        fun photo(done: (Bitmap) -> Unit) = post { picture = done }

        fun show(load: () -> Glb) = post {
            if (this@ModelView.load !== load) return@post
            renderer?.load(load())
            previous = 0 // reading the file took a while; the arrival starts now
            if (!editing) motion.arrive()
        }

        private fun schedule() {
            handler.removeCallbacks(wake)
            Choreographer.getInstance().run {
                removeFrameCallback(tick)
                postFrameCallback(tick)
            }
        }

        private fun advance(): Long? {
            val now = SystemClock.uptimeMillis()
            val seconds = if (previous == 0L) 0f else (now - previous) / 1000f
            previous = now
            return motion.step(seconds)
        }

        private fun draw() {
            val pause = advance()
            checkNotNull(renderer).run {
                this.light = this@ModelView.light
                val ring = motion.ring.takeIf { ringVisible || opening && it > 0 }
                draw(width, height, stage, motion, if (hopping || opening) 0.74f else if (width > height) 0.84f else 1f, ring, steady = opening)
                picture?.let {
                    picture = null
                    it(read(width, height))
                }
            }
            checkNotNull(egl).swap()
            val large = motion.zoom > 1.15f
            if (large != enlarged) {
                enlarged = large
                this@ModelView.post { onZoom(large) }
            }
            if (redraws > 0) redraws--
            if (pause == 0L || redraws > 0) schedule()
            else if (pause != null) {
                handler.removeCallbacks(wake)
                handler.postDelayed(wake, pause)
            }
        }

        private fun guarded(work: () -> Unit) {
            if (closed) return
            try {
                work()
            } catch (error: Exception) { // a damaged file must not crash the app
                closed = true
                android.util.Log.w("V3D", "Stage failed", error)
                this@ModelView.post { failed(this) }
            }
        }

        fun close() {
            closed = true
            handler.removeCallbacksAndMessages(null)
            handler.post {
                Choreographer.getInstance().removeFrameCallback(tick)
                egl?.close()
            }
            thread.quitSafely()
            // TextureView releases the SurfaceTexture next, so wait for EGL, but never long enough to freeze the UI.
            thread.join(500)
        }
    }

    private companion object {
        const val ROTATE_LEFT = 0x01100001
        const val ROTATE_RIGHT = 0x01100002
        const val ROTATE_UP = 0x01100003
        const val ROTATE_DOWN = 0x01100004
        const val ZOOM_IN = 0x01100005
        const val ZOOM_OUT = 0x01100006
        val actions = mapOf(ROTATE_LEFT to "Putar ke kiri", ROTATE_RIGHT to "Putar ke kanan",
            ROTATE_UP to "Lihat dari atas", ROTATE_DOWN to "Lihat dari depan",
            ZOOM_IN to "Perbesar", ZOOM_OUT to "Perkecil")
    }
}
