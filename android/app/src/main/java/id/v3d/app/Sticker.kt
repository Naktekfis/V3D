package id.v3d.app

import android.graphics.Bitmap
import android.media.MediaCodec
import android.media.MediaCodecInfo
import android.media.MediaFormat
import android.media.MediaMuxer
import android.os.Build
import android.os.Looper
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption.ATOMIC_MOVE
import kotlin.math.PI
import kotlin.math.sin

internal class StickerPack(val folder: File)

internal val stickerFiles = listOf("turn.webp", "hop.webp", "swing.webp")
internal const val STICKER_TRAY = "tray.png"
internal const val STICKER_INFO = "pack.json"
internal val stickerLock = Any()

private const val STICKER_SIZE = 512
private const val STICKER_LIMIT = 500_000
private const val TRAY_SIZE = 96
private const val STICKER_FRAMES = 24
private const val STICKER_MS = 2_000

internal data class WebpFrame(val bytes: ByteArray, val millis: Int)

// Bitmap encodes standalone WebP files. Only their image chunks belong inside ANMF.
internal fun animatedWebp(width: Int, height: Int, frames: List<WebpFrame>): ByteArray {
    require(width in 1..0x1000000 && height in 1..0x1000000 && frames.isNotEmpty())
    require(frames.all { it.millis in 8..10_000 } && frames.sumOf { it.millis.toLong() } <= 10_000)
    val webp = ByteArrayOutputStream().apply {
        tag("WEBP")
        chunk("VP8X", ByteArrayOutputStream().apply {
            little(0x12, 4) // alpha, animation, then three reserved zero bytes
            little(width - 1, 3)
            little(height - 1, 3)
        }.toByteArray())
        chunk("ANIM", ByteArray(6)) // transparent background and indefinite loop
        for (frame in frames) {
            val image = webpImage(frame.bytes)
            chunk("ANMF", ByteArrayOutputStream().apply {
                little(0, 3) // x / 2
                little(0, 3) // y / 2
                little(width - 1, 3)
                little(height - 1, 3)
                little(frame.millis, 3)
                write(2) // replace the canvas, including transparent pixels
                write(image)
            }.toByteArray())
        }
    }
    return ByteArrayOutputStream().apply { chunk("RIFF", webp.toByteArray()) }.toByteArray()
}

private fun webpImage(bytes: ByteArray): ByteArray {
    require(bytes.size >= 20 && bytes.tagAt(0) == "RIFF" && bytes.tagAt(8) == "WEBP")
    require(bytes.sizeAt(4) == bytes.size - 8)
    val image = ByteArrayOutputStream()
    var offset = 12
    var alpha = false
    var pixels = false
    while (offset < bytes.size) {
        require(bytes.size - offset >= 8)
        val type = bytes.tagAt(offset)
        val length = bytes.sizeAt(offset + 4)
        require(length in 0..(bytes.size - offset - 8))
        val start = offset + 8
        val end = start + length
        require(end + (length and 1) <= bytes.size)
        when (type) {
            "ALPH" -> {
                require(!alpha && !pixels && length > 0)
                alpha = true
                image.chunk(type, bytes.copyOfRange(start, end))
            }
            "VP8 ", "VP8L" -> {
                require(!pixels && !(alpha && type == "VP8L") && length > 0)
                pixels = true
                image.chunk(type, bytes.copyOfRange(start, end))
            }
        }
        offset = end + (length and 1)
    }
    require(pixels)
    return image.toByteArray()
}

private fun ByteArray.tagAt(at: Int) = String(this, at, 4, Charsets.US_ASCII)
private fun ByteArray.sizeAt(at: Int): Int = (0..3).fold(0) { size, byte ->
    size or ((this[at + byte].toInt() and 255) shl (byte * 8))
}

private fun ByteArrayOutputStream.tag(value: String) = write(value.toByteArray(Charsets.US_ASCII))

private fun ByteArrayOutputStream.little(value: Int, bytes: Int) {
    repeat(bytes) { write(value ushr (8 * it) and 255) }
}

private fun ByteArrayOutputStream.chunk(type: String, bytes: ByteArray) {
    tag(type)
    little(bytes.size, 4)
    write(bytes)
    if (bytes.size % 2 != 0) write(0)
}

internal fun makeStickers(glb: File, folder: File, progress: (Float) -> Unit) =
    writeStickers(glb, folder, null, progress)

internal fun writeStickers(glb: File, folder: File, name: String?, progress: (Float) -> Unit) {
    exportThread()
    val destination = folder.absoluteFile
    val parent = checkNotNull(destination.parentFile)
    check(parent.isDirectory || parent.mkdirs() || parent.isDirectory)
    val staged = Files.createTempDirectory(parent.toPath(), ".stickers-").toFile()
    try {
        val egl = Egl(null, STICKER_SIZE, STICKER_SIZE)
        try {
            val renderer = StageRenderer().apply { load(Glb(glb)) }
            fun draw(size: Int, pose: StagePose): Bitmap {
                checkInterrupted()
                // Allow for perspective, the tilt at the ends of the swing and the highest hop.
                renderer.draw(size, size, null, pose.copy(zoom = 0.72f), size = 0.85f)
                return renderer.read(size, size)
            }
            val tray = draw(TRAY_SIZE, StagePose(-20f))
            try {
                val file = File(staged, STICKER_TRAY)
                file.outputStream().use { check(tray.compress(Bitmap.CompressFormat.PNG, 100, it)) }
                check(file.length() < 50_000)
            } finally {
                tray.recycle()
            }
            for ((index, file) in stickerFiles.withIndex()) {
                val frames = ArrayList<Bitmap>(STICKER_FRAMES)
                try {
                    repeat(STICKER_FRAMES) { frame ->
                        val phase = frame.toFloat() / STICKER_FRAMES
                        val swing = sin(2 * PI * phase).toFloat()
                        val pose = when (index) {
                            0 -> StagePose(-20f + 360f * phase)
                            1 -> StagePose(-20f, hop = hopAt((phase - 0.10f) / 0.8f))
                            else -> StagePose(-20f + 24f * swing, roll = 12f * swing)
                        }
                        frames += draw(STICKER_SIZE, pose)
                        progress((index + 0.7f * (frame + 1) / STICKER_FRAMES) / stickerFiles.size)
                    }
                    File(staged, file).writeBytes(encodeSticker(frames))
                    progress((index + 0.95f) / stickerFiles.size)
                } finally {
                    frames.forEach(Bitmap::recycle)
                }
            }
        } finally {
            egl.close()
        }

        synchronized(stickerLock) {
            checkInterrupted()
            val title = name ?: packName(File(destination, STICKER_INFO)) ?: "Benda"
            File(staged, STICKER_INFO).writeText(JSONObject().put("name", title).toString())
            checkInterrupted()
            // A provider read sees the whole old or new pack. Keep the old one available for rollback.
            val backup = if (destination.exists()) Files.createTempDirectory(parent.toPath(), ".previous-").toFile()
                else null
            try {
                if (backup != null) move(destination, backup)
                try {
                    move(staged, destination)
                } catch (error: Exception) {
                    if (backup != null) {
                        try {
                            move(backup, destination)
                        } catch (restore: Exception) {
                            error.addSuppressed(restore)
                        }
                    }
                    throw error
                }
            } finally {
                if (destination.exists()) backup?.deleteRecursively()
            }
        }
        progress(1f)
    } finally {
        staged.deleteRecursively()
    }
}

@Suppress("DEPRECATION")
private fun encodeSticker(frames: List<Bitmap>): ByteArray {
    val format = if (Build.VERSION.SDK_INT >= 30) Bitmap.CompressFormat.WEBP_LOSSY else Bitmap.CompressFormat.WEBP
    fun encode(count: Int, quality: Int): ByteArray {
        val encoded = List(count) { index ->
            checkInterrupted()
            val bitmap = frames[index * frames.size / count]
            val output = ByteArrayOutputStream()
            check(bitmap.compress(format, quality, output))
            val millis = (index + 1) * STICKER_MS / count - index * STICKER_MS / count
            WebpFrame(output.toByteArray(), millis)
        }
        return animatedWebp(STICKER_SIZE, STICKER_SIZE, encoded)
    }
    for (quality in listOf(78, 60, 42, 24, 0)) {
        val bytes = encode(frames.size, quality)
        if (bytes.size <= STICKER_LIMIT) return bytes
    }
    for (count in listOf(18, 12, 8, 6, 4, 3)) {
        val bytes = encode(count, 0)
        if (bytes.size <= STICKER_LIMIT) return bytes
    }
    error("Sticker exceeds the size limit")
}

internal fun makeClip(glb: File, stage: Stage, target: File, progress: (Float) -> Unit) {
    exportThread()
    val destination = target.absoluteFile
    val parent = checkNotNull(destination.parentFile)
    check(parent.isDirectory || parent.mkdirs() || parent.isDirectory)
    val staged = File.createTempFile(".clip-", ".mp4", parent)
    try {
        encodeClip(glb, stage, staged, progress)
        checkInterrupted()
        move(staged, destination)
        progress(1f)
    } finally {
        staged.delete()
    }
}

private fun encodeClip(glb: File, stage: Stage, target: File, progress: (Float) -> Unit) {
    val size = 720
    val fps = 30
    val frames = fps * 4
    val mime = MediaFormat.MIMETYPE_VIDEO_AVC
    val encoder = MediaCodec.createEncoderByType(mime)
    try {
        val format = MediaFormat.createVideoFormat(mime, size, size).apply {
            setInteger(MediaFormat.KEY_COLOR_FORMAT, MediaCodecInfo.CodecCapabilities.COLOR_FormatSurface)
            setInteger(MediaFormat.KEY_BIT_RATE, 5_000_000)
            setInteger(MediaFormat.KEY_FRAME_RATE, fps)
            setInteger(MediaFormat.KEY_I_FRAME_INTERVAL, 1)
        }
        encoder.configure(format, null, null, MediaCodec.CONFIGURE_FLAG_ENCODE)
        val surface = encoder.createInputSurface()
        try {
            val muxer = MediaMuxer(target.path, MediaMuxer.OutputFormat.MUXER_OUTPUT_MPEG_4)
            try {
                encoder.start()
                val info = MediaCodec.BufferInfo()
                var track = -1
                var samples = 0
                fun drain(timeoutUs: Long): Boolean {
                    while (true) {
                        checkInterrupted()
                        when (val output = encoder.dequeueOutputBuffer(info, timeoutUs)) {
                            MediaCodec.INFO_TRY_AGAIN_LATER -> return false
                            MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                                check(track == -1)
                                track = muxer.addTrack(encoder.outputFormat)
                                muxer.start()
                            }
                            else -> if (output >= 0) {
                                try {
                                    if (info.size > 0 && info.flags and MediaCodec.BUFFER_FLAG_CODEC_CONFIG == 0) {
                                        check(track >= 0)
                                        val data = checkNotNull(encoder.getOutputBuffer(output))
                                        data.position(info.offset)
                                        data.limit(info.offset + info.size)
                                        muxer.writeSampleData(track, data, info)
                                        samples++
                                    }
                                } finally {
                                    encoder.releaseOutputBuffer(output, false)
                                }
                                if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) return true
                            }
                        }
                    }
                }

                val egl = Egl(surface)
                try {
                    val renderer = StageRenderer().apply { load(Glb(glb)) }
                    repeat(frames) { frame ->
                        checkInterrupted()
                        drain(0)
                        val pose = StagePose(-20f + 360f * frame / frames, zoom = 0.88f)
                        renderer.draw(size, size, stage, pose)
                        egl.present(frame * 1_000_000_000L / fps)
                        progress(0.96f * (frame + 1) / frames)
                    }
                    encoder.signalEndOfInputStream()
                    val deadline = System.nanoTime() + 15_000_000_000L
                    while (!drain(10_000)) check(System.nanoTime() < deadline) { "Video encoder did not finish" }
                } finally {
                    egl.close()
                }
                check(samples == frames) { "Video encoder wrote $samples of $frames frames" }
                muxer.stop()
            } finally {
                muxer.release()
            }
        } finally {
            surface.release()
        }
    } finally {
        encoder.release()
    }
}

private fun exportThread() {
    check(Looper.myLooper() != Looper.getMainLooper()) { "Run exports off the main thread" }
    checkInterrupted()
}

private fun checkInterrupted() {
    if (Thread.currentThread().isInterrupted) throw InterruptedException("Export interrupted")
}

private fun move(from: File, to: File) {
    Files.move(from.toPath(), to.toPath(), ATOMIC_MOVE)
}
