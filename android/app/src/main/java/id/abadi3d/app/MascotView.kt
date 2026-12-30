package id.abadi3d.app

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.SurfaceTexture
import android.opengl.EGL14.*
import android.opengl.EGLConfig
import android.opengl.EGLExt.EGL_OPENGL_ES3_BIT_KHR
import android.opengl.GLES30.GL_NO_ERROR
import android.opengl.GLES30.glGetError
import android.os.Handler
import android.os.HandlerThread
import android.os.SystemClock
import android.view.MotionEvent
import android.view.TextureView
import kotlin.math.sin

internal class MascotView(context: Context, asset: String, background: Int) :
    TextureView(context), TextureView.SurfaceTextureListener {
    private val renderer = ModelRenderer({
        context.assets.open("loading/$asset.glb").use { Glb(it.readBytes()) }
    }, dark = false, background = background) { error(it) }
    private val gestures = ModelGestures(this) { change ->
        frames?.let { it.post { renderer.change() } }
    }
    private var frames: Frames? = null
    private var resumed = false
    private var failed = false
    private var animated = ValueAnimator.areAnimatorsEnabled()
    private val hide = Runnable {
        failed = true
        pause()
        visibility = GONE
    }

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS
        surfaceTextureListener = this
    }

    fun resume() {
        resumed = true
        updateAnimation()
        surfaceTexture?.let { start(it, width, height) }
    }

    fun pause() {
        resumed = false
        stop()
    }

    fun updateAnimation() {
        val enabled = ValueAnimator.areAnimatorsEnabled()
        if (animated == enabled) return
        animated = enabled
        frames?.let { it.post { it.animating = enabled } }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean = gestures.onTouchEvent(event)

    override fun onSurfaceTextureAvailable(surface: SurfaceTexture, width: Int, height: Int) =
        start(surface, width, height)

    override fun onSurfaceTextureSizeChanged(surface: SurfaceTexture, width: Int, height: Int) {
        val current = frames
        if (current == null) start(surface, width, height)
        else current.post { renderer.onSurfaceChanged(null, width, height) }
    }

    override fun onSurfaceTextureDestroyed(surface: SurfaceTexture): Boolean {
        stop()
        return true
    }

    override fun onSurfaceTextureUpdated(surface: SurfaceTexture) = Unit

    private fun start(surface: SurfaceTexture, width: Int, height: Int) {
        if (resumed && !failed && frames == null && width > 0 && height > 0) {
            frames = Frames(surface, width, height)
        }
    }

    private fun stop() {
        frames?.close()
        frames = null
        removeCallbacks(hide)
    }

    // Own the EGL session so a driver or asset error can hide the mascot without crashing the UI.
    private inner class Frames(surface: SurfaceTexture, width: Int, height: Int) {
        private val thread = HandlerThread("Mascot GL").apply { start() }
        private val handler = Handler(thread.looper)
        private var display = EGL_NO_DISPLAY
        private var context = EGL_NO_CONTEXT
        private var window = EGL_NO_SURFACE
        private var previousFrame = 0L
        private var time = 0L
        var animating = animated
        @Volatile private var closed = false
        private val draw = Runnable { guarded { drawFrame() } }

        init {
            post {
                display = eglGetDisplay(EGL_DEFAULT_DISPLAY)
                val version = IntArray(2)
                check(display != EGL_NO_DISPLAY && eglInitialize(display, version, 0, version, 1))
                val attributes = intArrayOf(EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR,
                    EGL_SURFACE_TYPE, EGL_WINDOW_BIT, EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8,
                    EGL_BLUE_SIZE, 8, EGL_DEPTH_SIZE, 16, EGL_NONE)
                val configs = arrayOfNulls<EGLConfig>(1)
                val count = IntArray(1)
                check(eglChooseConfig(display, attributes, 0, configs, 0, 1, count, 0) && count[0] > 0)
                val config = checkNotNull(configs[0])
                context = eglCreateContext(display, config, EGL_NO_CONTEXT,
                    intArrayOf(EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE), 0)
                check(context != EGL_NO_CONTEXT)
                window = eglCreateWindowSurface(display, config, surface, intArrayOf(EGL_NONE), 0)
                check(window != EGL_NO_SURFACE && eglMakeCurrent(display, window, window, context))
                renderer.spin = 0f
                renderer.hop = 0f
                renderer.onSurfaceCreated(null, null)
                renderer.onSurfaceChanged(null, width, height)
            }
        }

        fun post(change: () -> Unit) {
            handler.post {
                guarded {
                    change()
                    handler.removeCallbacks(draw)
                    drawFrame()
                }
            }
        }

        private fun drawFrame() {
            val now = SystemClock.uptimeMillis()
            if (animating && previousFrame != 0L) time += now - previousFrame
            previousFrame = if (animating) now else 0L
            renderer.spin = (time % 30_000) * (360f / 30_000)
            val beat = time % 5_000
            renderer.hop = if (animating && beat >= 4_400) {
                0.16f * sin(Math.PI * (beat - 4_400) / 600).toFloat()
            } else 0f
            renderer.onDrawFrame(null)
            check(glGetError() == GL_NO_ERROR && eglSwapBuffers(display, window))
            if (animating && !closed) handler.postAtTime(draw, now + 42)
        }

        private fun guarded(render: () -> Unit) {
            if (closed) return
            try {
                render()
            } catch (_: RuntimeException) {
                closed = true
                this@MascotView.post(hide)
            }
        }

        fun close() {
            closed = true
            handler.removeCallbacksAndMessages(null)
            handler.post {
                if (display != EGL_NO_DISPLAY) {
                    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT)
                    if (window != EGL_NO_SURFACE) eglDestroySurface(display, window)
                    if (context != EGL_NO_CONTEXT) eglDestroyContext(display, context)
                    eglTerminate(display)
                }
                eglReleaseThread()
            }
            thread.quitSafely()
            // TextureView releases the SurfaceTexture next, so wait for EGL, but never long enough to freeze the UI.
            thread.join(500)
        }
    }
}
