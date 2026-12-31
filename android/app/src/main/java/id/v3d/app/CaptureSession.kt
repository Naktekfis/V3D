package id.v3d.app

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.hardware.camera2.CameraCharacteristics
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.camera2.CaptureRequest
import android.media.MediaMetadataRetriever
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.util.Range
import android.view.PixelCopy
import android.view.Surface
import android.view.TextureView
import androidx.camera.camera2.interop.Camera2CameraControl
import androidx.camera.camera2.interop.Camera2CameraInfo
import androidx.camera.camera2.interop.CaptureRequestOptions
import androidx.camera.camera2.interop.ExperimentalCamera2Interop
import androidx.camera.core.Camera
import androidx.camera.core.CameraSelector
import androidx.camera.core.DynamicRange
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.core.TorchState
import androidx.camera.core.resolutionselector.AspectRatioStrategy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.video.FallbackStrategy
import androidx.camera.video.FileOutputOptions
import androidx.camera.video.Quality
import androidx.camera.video.QualitySelector
import androidx.camera.video.Recorder
import androidx.camera.video.Recording
import androidx.camera.video.VideoCapture
import androidx.camera.video.VideoRecordEvent
import androidx.camera.view.PreviewView
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import java.io.File
import java.util.Locale

internal data class CaptureUi(
    val caption: String,
    val title: String = "",
    val time: String = "",
    val canStart: Boolean = false,
    val canFinish: Boolean = false,
    val busy: Boolean = false,
    val lap: Int = 0,
    val part: Float? = null,
    val leftward: Boolean = false,
    val segments: Long? = null,
    val headingPart: Float = 0f
)

@ExperimentalCamera2Interop
internal class CaptureSession(
    private val context: Context,
    private val store: Store,
    private val previewView: PreviewView,
    val type: String,
    private val update: (CaptureUi) -> Unit,
    private val torch: (Boolean) -> Unit,
    private val complete: (Draft, String) -> Unit
) : LifecycleOwner {
    private val registry = LifecycleRegistry(this)
    override val lifecycle: Lifecycle get() = registry
    private val main = ContextCompat.getMainExecutor(context)
    private val handler = Handler(Looper.getMainLooper())
    private var provider: ProcessCameraProvider? = null
    private var camera: Camera? = null
    private var preview: Preview? = null
    private var still: ImageCapture? = null
    private var movie: VideoCapture<Recorder>? = null
    private var recording: Recording? = null
    private var draft: Draft? = store.readDraft()
    private var photoCount = 0
    private var photoBytes = 0L
    private var photoRunning = false
    private var photoPending = false
    private var settling = false
    private var finishing = false
    private var interrupted = false
    private var foreground = false
    private var closed = false
    private var note = ""
    private val nextPhoto = Runnable { shootPhoto() }
    private val sensors = context.getSystemService(SensorManager::class.java)
    private var orbit = Orbit()
    private var recordingSeconds = 0L
    private var coverage: Coverage? = null
    private var sampleThread: HandlerThread? = null
    private var samplePending = false
    private val nextSample = Runnable { samplePreview() }
    private val turning = object : SensorEventListener {
        private val matrix = FloatArray(9)
        override fun onSensorChanged(event: SensorEvent) {
            SensorManager.getRotationMatrixFromVector(matrix, event.values)
            orbit.add(matrix, event.timestamp / 1_000_000)
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
    }

    fun shortfall() = orbit.takeIf { recording != null }?.shortfall()

    init {
        registry.currentState = Lifecycle.State.CREATED
        draft?.let {
            val originals = store.files(it.id)
            photoCount = originals.size
            photoBytes = originals.sumOf(File::length)
        }
        previewView.previewStreamState.observe(this) {
            if (!isBusy()) refresh()
        }
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            if (closed) return@addListener
            try {
                provider = future.get()
                bind()
            } catch (_: Exception) {
                note = "Kamera tidak bisa dibuka. Coba keluar lalu buka kembali."
                refresh()
            }
        }, main)
        refresh()
    }

    private fun bind() {
        val provider = checkNotNull(provider)
        val rotation = previewView.display?.rotation ?: android.view.Surface.ROTATION_0
        val builder = Preview.Builder().setTargetRotation(rotation)
        // Video is 16:9; without this the 4:3 preview shows sides the recording does not have.
        if (type == "video") builder.setResolutionSelector(ResolutionSelector.Builder()
            .setAspectRatioStrategy(AspectRatioStrategy.RATIO_16_9_FALLBACK_AUTO_STRATEGY).build())
        val preview = builder.build()
        this.preview = preview
        preview.setSurfaceProvider(previewView.surfaceProvider)
        val selector = CameraSelector.DEFAULT_BACK_CAMERA
        if (type == "video") {
            val recorder = Recorder.Builder()
                .setQualitySelector(QualitySelector.fromOrderedList(listOf(Quality.FHD, Quality.HD, Quality.SD),
                    FallbackStrategy.lowerQualityThan(Quality.FHD)))
                .setTargetVideoEncodingBitRate(20_000_000)
                .build()
            val video = VideoCapture.Builder(recorder)
                .setDynamicRange(DynamicRange.SDR)
                .setTargetFrameRate(Range(30, 30))
                .setTargetRotation(rotation)
                .build()
            movie = video
            camera = provider.bindToLifecycle(this, selector, preview, video)
        } else {
            val image = ImageCapture.Builder()
                .setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY)
                .setResolutionSelector(ResolutionSelector.Builder()
                    .setResolutionStrategy(ResolutionStrategy.HIGHEST_AVAILABLE_STRATEGY).build())
                .setJpegQuality(100)
                .setFlashMode(ImageCapture.FLASH_MODE_OFF)
                .setTargetRotation(rotation)
                .build()
            still = image
            camera = provider.bindToLifecycle(this, selector, preview, image)
        }
        camera?.cameraControl?.setZoomRatio(1f)
        if (camera?.cameraInfo?.hasFlashUnit() == true) {
            camera?.cameraInfo?.torchState?.observe(this) { torch(it == TorchState.ON) }
        }
        camera?.cameraInfo?.cameraState?.observe(this) { state ->
            if (state.error != null && !isBusy()) {
                note = "Kamera sedang dipakai atau tidak tersedia."
                refresh()
            }
        }
    }

    fun activate() {
        if (closed) return
        foreground = true
        registry.currentState = Lifecycle.State.STARTED
        refresh()
    }

    fun pause() {
        if (closed) return
        foreground = false
        if (recording != null) {
            interrupted = true
            stop()
        } else {
            pausePhotos()
            settling = false
            registry.currentState = Lifecycle.State.CREATED
        }
    }

    fun close() {
        if (closed) return
        pause()
        closed = true
        sensors.unregisterListener(turning)
        registry.currentState = Lifecycle.State.DESTROYED
        handler.removeCallbacks(nextPhoto)
        if (!samplePending) sampleThread?.quitSafely()
    }

    fun rotate() {
        val rotation = previewView.display?.rotation ?: return
        preview?.targetRotation = rotation
        still?.targetRotation = rotation
        if (recording == null) movie?.targetRotation = rotation
    }

    /** Refused while capturing: exposure is locked, and a light change would show as seams in the texture. */
    fun toggleTorch() {
        val current = camera ?: return
        if (!isBusy()) current.cameraControl.enableTorch(current.cameraInfo.torchState.value != TorchState.ON)
    }

    fun start() {
        if (!foreground || isBusy() || previewView.previewStreamState.value != PreviewView.StreamState.STREAMING) return
        if (context.filesDir.usableSpace < FREE_RESERVE + 8L * 1024 * 1024) {
            note = "Ruang penyimpanan HP hampir habis."
            refresh()
            return
        }
        val current = camera ?: return
        settling = true
        update(CaptureUi("Menyiapkan fokus dan cahaya…", canFinish = photoCount > 0, busy = true))
        val center = previewView.meteringPointFactory.createPoint(previewView.width * 0.5f, previewView.height * 0.5f)
        val action = FocusMeteringAction.Builder(center, FocusMeteringAction.FLAG_AF).disableAutoCancel().build()
        if (current.cameraInfo.isFocusMeteringSupported(action)) {
            current.cameraControl.startFocusAndMetering(action)
        }
        handler.postDelayed({
            if (!settling || closed || !foreground) return@postDelayed
            val info = Camera2CameraInfo.from(current.cameraInfo)
            val locks = CaptureRequestOptions.Builder()
            if (info.getCameraCharacteristic(CameraCharacteristics.CONTROL_AE_LOCK_AVAILABLE) == true) {
                locks.setCaptureRequestOption(CaptureRequest.CONTROL_AE_LOCK, true)
            }
            if (info.getCameraCharacteristic(CameraCharacteristics.CONTROL_AWB_LOCK_AVAILABLE) == true) {
                locks.setCaptureRequestOption(CaptureRequest.CONTROL_AWB_LOCK, true)
            }
            val locked = Camera2CameraControl.from(current.cameraControl).setCaptureRequestOptions(locks.build())
            val begin = Runnable { begin() }
            locked.addListener(begin, main)
            handler.postDelayed(begin, 600)
        }, 900)
    }

    fun stop() {
        settling = false
        recording?.let {
            if (!finishing) {
                finishing = true
                stopSamples()
                sensors.unregisterListener(turning)
                update(CaptureUi("Menyimpan video…", busy = true))
                it.stop()
            }
            return
        }
        if (type == "photos") {
            pausePhotos()
            if (!photoPending && photoCount > 0) finishPhotos()
            else if (photoPending) finishing = true
            else refresh()
        }
    }

    private fun begin() {
        if (!settling || closed || !foreground) return
        settling = false
        try {
            val session = draft ?: store.startDraft(type).also { draft = it }
            note = ""
            if (type == "video") startVideo(session) else {
                photoRunning = true
                shootPhoto()
            }
        } catch (_: Exception) {
            note = "Perekaman tidak dapat dimulai. Periksa ruang penyimpanan dan kamera."
            refresh()
        }
    }

    @SuppressLint("MissingPermission")
    private fun startVideo(session: Draft) {
        val output = File(store.source(session.id), "video.part.mp4")
        val space = context.filesDir.usableSpace - FREE_RESERVE
        val options = FileOutputOptions.Builder(output)
            .setFileSizeLimit(minOf(JOB_LIMIT - 1024 * 1024, space)).build()
        orbit = Orbit()
        recordingSeconds = 0L
        recording = checkNotNull(movie).output.prepareRecording(context, options)
            .start(main) { event ->
                when (event) {
                    is VideoRecordEvent.Finalize -> finalizeVideo(session, output, event)
                    is VideoRecordEvent.Start, is VideoRecordEvent.Status -> {
                        if (!finishing && !closed) {
                            recordingSeconds = event.recordingStats.recordedDurationNanos / 1_000_000_000
                            if (event is VideoRecordEvent.Start) {
                                startGuide()
                            }
                            renderRecording()
                            if (context.filesDir.usableSpace < FREE_RESERVE) {
                                note = "Video dihentikan karena ruang penyimpanan hampir habis."
                                stop()
                            }
                        }
                    }
                }
            }
        update(CaptureUi("Mulai merekam…", "Merekam", canFinish = true, busy = true))
    }

    private fun startGuide() {
        // The game vector ignores the magnetometer, which metal furniture disturbs indoors.
        (sensors.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
            ?: sensors.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
            ?: sensors.getDefaultSensor(Sensor.TYPE_GEOMAGNETIC_ROTATION_VECTOR))
            ?.let { sensors.registerListener(turning, it, SensorManager.SENSOR_DELAY_UI) }
        coverage = Coverage()
        handler.post(nextSample)
    }

    private fun renderRecording() {
        val seconds = recordingSeconds
        val time = String.format(Locale.ROOT, "%d:%02d", seconds / 60, seconds % 60)
        orbit.tick(SystemClock.elapsedRealtime())
        val walking = orbit.started && !orbit.still
        val part = if (orbit.still) orbit.matPart else orbit.lapPart.takeIf { walking }
        update(CaptureUi(orbit.hint(seconds), orbit.title(), time, canFinish = true, busy = true,
            lap = orbit.lap, part = part, leftward = orbit.leftward && walking,
            segments = orbit.segments.takeIf { walking }, headingPart = orbit.headingPart))
    }

    private fun stopSamples() {
        coverage = null
        handler.removeCallbacks(nextSample)
    }

    private fun samplePreview() {
        val current = coverage ?: return
        handler.postDelayed(nextSample, 333)
        if (samplePending || previewView.previewStreamState.value != PreviewView.StreamState.STREAMING) return
        // COMPATIBLE preview uses a TextureView. Copy its existing camera buffer at the final sample size.
        val texture = (previewView.getChildAt(0) as? TextureView)?.surfaceTexture ?: return
        val thread = sampleThread ?: HandlerThread("V3D preview sample", android.os.Process.THREAD_PRIORITY_BACKGROUND)
            .also {
                it.start()
                sampleThread = it
            }
        val worker = Handler(thread.looper)
        samplePending = true
        worker.post {
            val millis = SystemClock.elapsedRealtime()
            val bitmap = Bitmap.createBitmap(SAMPLE_SIDE, SAMPLE_SIDE, Bitmap.Config.ARGB_8888)
            var surface: Surface? = null
            fun finish(sample: Coverage.Sample?) {
                surface?.release()
                bitmap.recycle()
                handler.post {
                    samplePending = false
                    if (closed) sampleThread?.quitSafely()
                    if (coverage === current && sample != null &&
                        SystemClock.elapsedRealtime() - millis <= SAMPLE_FRESH_MILLIS) {
                        orbit.picture(sample, millis)
                        renderRecording()
                    }
                }
            }
            try {
                val source = Surface(texture)
                surface = source
                PixelCopy.request(source, bitmap, { result ->
                    val sample = if (result == PixelCopy.SUCCESS) {
                        val pixels = IntArray(SAMPLE_SIDE * SAMPLE_SIDE)
                        bitmap.getPixels(pixels, 0, SAMPLE_SIDE, 0, 0, SAMPLE_SIDE, SAMPLE_SIDE)
                        val luma = ByteArray(pixels.size) { i ->
                            val rgb = pixels[i]
                            ((77 * (rgb shr 16 and 255) + 150 * (rgb shr 8 and 255) +
                                29 * (rgb and 255) + 128) shr 8).toByte()
                        }
                        current.add(luma, millis)
                    } else null
                    finish(sample)
                }, worker)
            } catch (_: RuntimeException) {
                finish(null)
            }
        }
    }

    private fun finalizeVideo(session: Draft, partial: File, event: VideoRecordEvent.Finalize) {
        stopSamples()
        recording = null
        finishing = false
        sensors.unregisterListener(turning)
        if (!foreground && !closed) registry.currentState = Lifecycle.State.CREATED
        val finalized = File(partial.parentFile, "video.mp4")
        val valid = videoDuration(partial) > 0 && partial.length() <= JOB_LIMIT
        val saved = valid && partial.renameTo(finalized)
        if (saved) {
            val message = when {
                interrupted -> "Video disimpan ketika kamera terjeda."
                note.isNotBlank() -> note
                event.error == VideoRecordEvent.Finalize.ERROR_FILE_SIZE_LIMIT_REACHED ||
                    event.error == VideoRecordEvent.Finalize.ERROR_INSUFFICIENT_STORAGE ->
                    "Video dihentikan karena batas ruang penyimpanan."
                event.hasError() -> "Video disimpan sampai kamera berhenti merekam."
                else -> ""
            }
            val short = orbit.shortfall()?.let { (title, cost) -> "$title. $cost" }
            if (!closed) complete(session, listOfNotNull(message.ifBlank { null }, short).joinToString(" "))
        } else if (!closed) {
            if (!valid) partial.delete()
            note = if (valid) "Gagal merampungkan berkas. Kembali untuk memulihkan draf."
                else "Video belum tersimpan. Buka kamera dan rekam kembali."
            interrupted = false
            unlock()
            refresh()
        }
    }

    private fun shootPhoto() {
        val capture = still ?: return
        val session = draft ?: return
        if (!foreground || closed || !photoRunning || photoPending) return
        if (photoCount >= PHOTO_LIMIT || photoBytes >= JOB_LIMIT - PHOTO_HEADROOM ||
            context.filesDir.usableSpace < FREE_RESERVE + PHOTO_HEADROOM
        ) {
            note = if (photoCount >= PHOTO_LIMIT) "Batas 120 foto tercapai."
                else "Pengambilan foto dihentikan karena batas ruang penyimpanan."
            stop()
            return
        }
        val started = SystemClock.elapsedRealtime()
        val filename = String.format(Locale.ROOT, "photo_%03d.jpg", photoCount + 1)
        val file = File(store.source(session.id), filename)
        val partial = File(file.parentFile, "$filename.part")
        photoPending = true
        refresh()
        capture.takePicture(ImageCapture.OutputFileOptions.Builder(partial).build(), main,
            object : ImageCapture.OnImageSavedCallback {
                override fun onImageSaved(output: ImageCapture.OutputFileResults) {
                    photoPending = false
                    if (partial.length() > 0 && photoBytes + partial.length() <= JOB_LIMIT && partial.renameTo(file)) {
                        photoCount++
                        photoBytes += file.length()
                    } else {
                        partial.delete()
                        note = "Ruang penyimpanan tidak cukup untuk foto berikutnya."
                        pausePhotos()
                        finishing = photoCount > 0
                    }
                    if (closed) return
                    if (finishing) finishPhotos()
                    else if (photoRunning) {
                        refresh()
                        handler.postDelayed(nextPhoto, maxOf(0L, started + 1000L - SystemClock.elapsedRealtime()))
                    } else refresh()
                }

                override fun onError(exception: ImageCaptureException) {
                    photoPending = false
                    partial.delete()
                    pausePhotos()
                    if (closed) return
                    note = "Kamera berhenti mengambil foto. Foto yang sudah tersimpan tetap tersedia."
                    if (finishing && photoCount > 0) finishPhotos() else refresh()
                }
            })
    }

    private fun pausePhotos() {
        photoRunning = false
        handler.removeCallbacks(nextPhoto)
        if (foreground) unlock()
    }

    private fun unlock() {
        camera?.cameraControl?.let {
            it.cancelFocusAndMetering()
            Camera2CameraControl.from(it).clearCaptureRequestOptions()
        }
    }

    private fun finishPhotos() {
        finishing = false
        draft?.let { complete(it, note) }
    }

    fun isBusy(): Boolean = settling || recording != null || photoRunning || photoPending || finishing

    private fun refresh() {
        if (closed) return
        val streaming = previewView.previewStreamState.value == PreviewView.StreamState.STREAMING
        val text = when {
            finishing -> "Menyimpan rekaman…"
            note.isNotBlank() -> note
            type == "photos" && (photoCount > 0 || streaming) -> "$photoCount dari $PHOTO_LIMIT foto"
            streaming -> "Siap merekam"
            else -> "Membuka kamera…"
        }
        update(CaptureUi(text, canStart = foreground && streaming && !isBusy(),
            canFinish = photoCount > 0 || photoRunning, busy = isBusy()))
    }

    private companion object {
        const val PHOTO_HEADROOM = 32L * 1024 * 1024
    }
}

internal fun videoDuration(file: File): Long {
    if (!file.isFile || file.length() == 0L) return 0
    val media = MediaMetadataRetriever()
    return try {
        media.setDataSource(file.path)
        media.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)?.toLongOrNull() ?: 0
    } catch (_: RuntimeException) {
        0
    } finally {
        media.release()
    }
}
