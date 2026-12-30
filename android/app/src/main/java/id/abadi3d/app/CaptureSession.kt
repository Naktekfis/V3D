package id.abadi3d.app

import android.annotation.SuppressLint
import android.content.Context
import android.hardware.camera2.CameraCharacteristics
import android.hardware.Sensor
import android.hardware.SensorEvent
import android.hardware.SensorEventListener
import android.hardware.SensorManager
import android.hardware.camera2.CaptureRequest
import android.media.MediaMetadataRetriever
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Range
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
    val canStart: Boolean = false,
    val canFinish: Boolean = false,
    val busy: Boolean = false,
    val turn: Int? = null,
    val fast: Boolean = false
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
    private val turning = object : SensorEventListener {
        private val matrix = FloatArray(9)
        override fun onSensorChanged(event: SensorEvent) {
            SensorManager.getRotationMatrixFromVector(matrix, event.values)
            orbit.add(matrix, event.timestamp / 1_000_000)
        }

        override fun onAccuracyChanged(sensor: Sensor?, accuracy: Int) = Unit
    }

    /** Percent of the circle covered, only when it is known and clearly short of a full one. */
    fun shortTurn() = orbit.takeIf { it.started && it.degrees < ENOUGH_TURN }?.percent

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
        // The game vector ignores the magnetometer, which metal furniture disturbs indoors.
        // shortcut: without a gyroscope only the noisier geomagnetic vector exists, and indoor metal
        // bends its heading; position tracking would be needed if the ring proves unreliable there.
        (sensors.getDefaultSensor(Sensor.TYPE_GAME_ROTATION_VECTOR)
            ?: sensors.getDefaultSensor(Sensor.TYPE_ROTATION_VECTOR)
            ?: sensors.getDefaultSensor(Sensor.TYPE_GEOMAGNETIC_ROTATION_VECTOR))
            ?.let { sensors.registerListener(turning, it, SensorManager.SENSOR_DELAY_UI) }
        recording = checkNotNull(movie).output.prepareRecording(context, options)
            .start(main) { event ->
                when (event) {
                    is VideoRecordEvent.Finalize -> finalizeVideo(session, output, event)
                    is VideoRecordEvent.Start, is VideoRecordEvent.Status -> {
                        if (!finishing && !closed) {
                            val seconds = event.recordingStats.recordedDurationNanos / 1_000_000_000
                            val time = String.format(Locale.ROOT, "%02d:%02d", seconds / 60, seconds % 60)
                            val turn = orbit.takeIf { it.started }?.percent
                            update(CaptureUi("$time · ${orbit.hint(seconds)}", canFinish = true, busy = true,
                                turn = turn, fast = orbit.fast))
                            if (context.filesDir.usableSpace < FREE_RESERVE) {
                                note = "Video dihentikan karena ruang penyimpanan hampir habis."
                                stop()
                            }
                        }
                    }
                }
            }
        update(CaptureUi("Mulai merekam…", canFinish = true, busy = true))
    }

    private fun finalizeVideo(session: Draft, partial: File, event: VideoRecordEvent.Finalize) {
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
            val short = shortTurn()?.let { "Putaran baru $it%. Bagian yang belum terekam bisa hilang dari model." }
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
            type == "photos" && (photoCount > 0 || streaming) -> "$photoCount / $PHOTO_LIMIT foto"
            streaming -> "Siap merekam"
            else -> "Membuka kamera…"
        }
        update(CaptureUi(text, foreground && streaming && !isBusy(), photoCount > 0 || photoRunning, isBusy()))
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
