package id.v3d.app

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.graphics.RectF
import android.os.Handler
import android.os.Looper
import android.view.View
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors
import kotlin.math.cos
import kotlin.math.sin

/** A still stage: the plate and a cut-out picture standing on it. [photo] pictures get rounded corners instead. */
internal class StageArt(context: Context, private val plate: Int, private val photo: Boolean = false) : View(context) {
    var picture: Bitmap? = null
        set(value) {
            field = value
            invalidate()
        }
    var pictureScale = 1f
        set(value) {
            field = value
            invalidate()
        }
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG)
    private val area = RectF()
    private val clip = android.graphics.Path()

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    override fun onDraw(canvas: Canvas) {
        val wide = minOf(1.32f * width, 1.6f * height) / 2
        val deep = wide / 2.6f
        val x = width / 2f
        val y = maxOf(0.66f * height, height - 1.55f * deep)
        paint.color = plate
        area.set(x - wide, y - deep, x + wide, y + deep)
        canvas.drawOval(area, paint)
        val image = picture ?: return
        // The nearest part of the object stands in front of the centre of the plate.
        val room = 0.94f * y
        val scale = minOf((if (photo) 0.6f else 0.72f) * minOf(width.toFloat(), 1.3f * height) / image.width,
            room / image.height)
        val halfWidth = image.width * scale / 2
        val scaledWidth = halfWidth * pictureScale
        val bottom = y + minOf(0.3f * halfWidth, 0.6f * deep)
        paint.color = Color.argb(70, 0, 0, 0)
        area.set(x - 1.12f * halfWidth, bottom - 0.62f * halfWidth, x + 1.12f * halfWidth, bottom + 0.12f * halfWidth)
        canvas.drawOval(area, paint)
        paint.color = Color.BLACK
        area.set(x - scaledWidth, bottom - image.height * scale * pictureScale, x + scaledWidth, bottom)
        if (!photo) return canvas.drawBitmap(image, null, area, paint)
        val corner = 14 * resources.displayMetrics.density
        clip.rewind()
        clip.addRoundRect(area, corner, corner, android.graphics.Path.Direction.CW)
        canvas.save()
        canvas.clipPath(clip)
        canvas.drawBitmap(image, null, area, paint)
        canvas.restore()
    }
}

/** Cut-out pictures of models, rendered one at a time off the UI thread and kept as files. */
internal class Sprites(private val context: Context, private val store: Store) {
    private val worker = Executors.newSingleThreadExecutor()
    private val main = Handler(Looper.getMainLooper())
    private val ready = android.util.LruCache<String, Bitmap>(24)
    private val asked = mutableSetOf<String>()

    fun mascot(name: String, show: (Bitmap) -> Unit) =
        find("mascot-$name", File(context.cacheDir, "mascot-${BuildConfig.VERSION_CODE}-$name.png"), 0, true, show) {
            context.assets.open("loading/$name.glb").use { Glb(it.readBytes()) }
        }

    fun item(id: String, show: (Bitmap) -> Unit) {
        val model = store.model(id)
        val made = model.lastModified()
        find("$id-$made", store.sprite(id), made, false, show) { Glb(model) }
    }

    /** Calls [show] now, later on the main thread, or never when the picture cannot be made. */
    private fun find(key: String, file: File, newerThan: Long, mascot: Boolean, show: (Bitmap) -> Unit, load: () -> Glb) {
        ready.get(key)?.let { return show(it) }
        worker.execute {
            val picture = ready.get(key) ?: try {
                file.takeIf { it.lastModified() >= newerThan }?.let { BitmapFactory.decodeFile(it.path) }
                    ?: if (asked.add(key)) render(load(), mascot).also { save(it, file) } else null
            } catch (error: Exception) {
                android.util.Log.w("V3D", "No picture for $key", error)
                null
            } ?: return@execute
            ready.put(key, picture)
            main.post { show(picture) }
        }
    }

    // The item may be deleted meanwhile; then its folder is gone and the rename fails, as it should.
    private fun save(picture: Bitmap, file: File) {
        val partial = File(context.cacheDir, "sprite.part")
        FileOutputStream(partial).use { picture.compress(Bitmap.CompressFormat.PNG, 100, it) }
        partial.renameTo(file)
    }

    private fun render(glb: Glb, mascot: Boolean): Bitmap {
        val egl = Egl(null, WIDTH, HEIGHT)
        val whole = try {
            StageRenderer().run {
                load(glb)
                draw(WIDTH, HEIGHT, null, Motion(animated = false, hopping = mascot))
                read(WIDTH, HEIGHT)
            }
        } finally {
            egl.close()
        }
        val pixels = IntArray(WIDTH * HEIGHT)
        whole.getPixels(pixels, 0, WIDTH, 0, 0, WIDTH, HEIGHT)
        val box = Rect(WIDTH, HEIGHT, 0, 0)
        for (index in pixels.indices) if (pixels[index] ushr 24 != 0) {
            val x = index % WIDTH
            val y = index / WIDTH
            box.set(minOf(box.left, x), minOf(box.top, y), maxOf(box.right, x + 1), maxOf(box.bottom, y + 1))
        }
        check(!box.isEmpty)
        return Bitmap.createBitmap(whole, box.left, box.top, box.width(), box.height())
    }

    fun close() = worker.shutdown()

    private companion object {
        const val WIDTH = 512
        const val HEIGHT = 640
    }
}

/** The ring on the floor of the camera page. It fills while the phone goes around the object. */
internal class RingView(context: Context) : View(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeCap = Paint.Cap.ROUND }
    private val oval = RectF()
    private var part: Float? = null
    private var leftward = false

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
    }

    fun show(part: Float?, leftward: Boolean) {
        if (part == this.part && leftward == this.leftward) return
        this.part = part
        this.leftward = leftward
        invalidate()
    }

    override fun onDraw(canvas: Canvas) {
        val wide = minOf(0.39f * width, 0.75f * height)
        val deep = 0.37f * wide
        val x = width / 2f
        val y = height - deep - 24 * density
        oval.set(x - wide, y - deep, x + wide, y + deep)
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 10 * density
        paint.color = Color.argb(110, 255, 255, 255)
        canvas.drawOval(oval, paint)
        val sweep = 360f * (part ?: return) * if (leftward) -1 else 1
        paint.color = ORANGE
        canvas.drawArc(oval, 90f, sweep, false, paint)
        val angle = Math.toRadians(90.0 + sweep)
        val dotX = x + wide * cos(angle).toFloat()
        val dotY = y + deep * sin(angle).toFloat()
        paint.style = Paint.Style.FILL
        canvas.drawCircle(dotX, dotY, 13 * density, paint)
        paint.color = WHITE
        canvas.drawCircle(dotX, dotY, 8 * density, paint)
    }
}

/** The one shutter button: a dot to start, a square to stop. */
internal class ShutterView(context: Context) : View(context) {
    private val density = resources.displayMetrics.density
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    var recording = false
        set(value) {
            field = value
            contentDescription = if (value) "Berhenti merekam" else "Mulai merekam"
            invalidate()
        }

    init {
        recording = false
        isFocusable = true
    }

    override fun setEnabled(enabled: Boolean) {
        super.setEnabled(enabled)
        alpha = if (enabled) 1f else 0.45f
    }

    override fun getAccessibilityClassName(): CharSequence = android.widget.Button::class.java.name

    override fun onDraw(canvas: Canvas) {
        val centre = width / 2f
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = 5 * density
        paint.color = WHITE
        canvas.drawCircle(centre, centre, centre - 3 * density, paint)
        paint.style = Paint.Style.FILL
        paint.color = ORANGE
        if (recording) {
            val half = 16 * density
            canvas.drawRoundRect(centre - half, centre - half, centre + half, centre + half, 8 * density, 8 * density, paint)
        } else canvas.drawCircle(centre, centre, centre - 11 * density, paint)
    }
}
