package id.v3d.app

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.SystemClock
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequest
import androidx.work.WorkManager
import androidx.work.Worker
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.io.RandomAccessFile
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Semaphore
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLHandshakeException

class SyncWorker(context: Context, parameters: WorkerParameters) : Worker(context, parameters) {
    private val store = Store(applicationContext)

    override fun doWork(): Result {
        val id = inputData.getString("id") ?: return Result.failure()
        return synchronized(locks.computeIfAbsent(id) { Any() }) {
            if (isStopped) Result.retry() else sync(id)
        }
    }

    private fun sync(id: String): Result {
        var item = store.item(id) ?: return Result.success()
        if (item.deleting && !item.remoteStarted) {
            return if (store.delete(id)) Result.success() else Result.retry()
        }
        if (!item.needsSync) return Result.success()
        val deadline = SystemClock.elapsedRealtime() + TimeUnit.MINUTES.toMillis(8)
        try {
            val settings = Access.enter(applicationContext)
            if (settings == null) {
                mark(item, "unconfigured", "${notAllowed.first} ${notAllowed.second}")
                return if (item.state == "ready" && !item.deleting) Result.retry() else Result.success()
            }
            val server = Server(applicationContext, settings)
            if (!item.remoteStarted) {
                if (permittedNetwork(applicationContext, settings.mobile) == null) throw WaitingForNetwork()
                item = store.beginRemote(id) ?: return Result.retry()
            }
            if (item.remoteId.isEmpty()) {
                val reply = server.json("/jobs", "POST", JSONObject()
                    .put("key", item.id).put("name", item.name).put("type", item.type)
                    .put("sizes", JSONArray(item.sizes)).put("preset", item.preset).apply {
                        if (item.progressive) put("progressive", true)
                    })
                val remote = reply.getString("id")
                if (!remote.matches(Regex("[A-Za-z0-9_-]{1,128}")) ||
                    reply.getInt("chunk_bytes") != CHUNK_BYTES) throw InvalidResponse()
                val offset = checkedOffset(reply.getLong("offset"), item.total)
                item = store.change(id) {
                    it.copy(remoteId = remote, offset = offset)
                } ?: return Result.success()
            }
            val path = "/jobs/${item.remoteId}"
            if (item.deleting) return deleteRemote(server, path, item)
            var remote = server.json(path)
            if (item.state == "ready" && remote.getString("state") != "ready") throw InvalidResponse()
            if (remote.getString("state") == "uploading") {
                val source = store.files(id)
                if (source.map(File::length) != item.sizes) {
                    mark(item, "failed", "Berkas asli tidak lengkap. Silakan rekam ulang.")
                    return Result.success()
                }
                var offset = checkedOffset(remote.getLong("offset"), item.total)
                if (offset < item.total) {
                    // WorkManager can finish a newer object's preflight before an older one's.
                    val earlier = store.all().any {
                        !it.deleting && it.created < item.created && (it.state == "waiting" || it.state == "waiting_turn")
                    }
                    if (earlier || !uplink.tryRun({ wakeNextUpload(id, offset == item.total) }) {
                        var corrections = 0
                        while (offset < item.total) {
                            if (!canContinue(deadline, settings)) {
                                if (!isStopped && permittedNetwork(applicationContext, settings.mobile) == null) {
                                    throw WaitingForNetwork()
                                }
                                return Result.retry()
                            }
                            if (store.item(id)?.deleting != false) return Result.retry()
                            mark(item, "uploading", offset = offset)
                            val length = minOf(CHUNK_BYTES.toLong(), item.total - offset).toInt()
                            val next = checkedOffset(server.upload(item.remoteId, offset, item.total,
                                readChunk(source, item.sizes, offset, length)), item.total)
                            if (next != offset + length && ++corrections > 4) throw InvalidResponse()
                            offset = next
                        }
                    }) {
                        mark(item, "waiting_turn", offset = offset)
                        return Result.retry()
                    }
                }
                mark(item, "queued", offset = item.total)
                remote = server.json(path)
            }
            return when (remote.getString("state")) {
                "queued" -> {
                    mark(item, "queued", offset = item.total, ahead = remote.optInt("ahead", -1))
                    Result.retry()
                }
                "running" -> {
                    mark(item, "running", stage = remote.optString("stage"), offset = item.total)
                    Result.retry()
                }
                "failed" -> {
                    mark(item, "failed", remote.optString("message").ifBlank {
                        "Pemrosesan gagal. Silakan rekam ulang."
                    }.take(600))
                    if (store.item(id)?.deleting == true) Result.retry() else Result.success()
                }
                "ready" -> {
                    if (store.item(id)?.deleting == true) return Result.retry()
                    finish(server, item, remote, settings)
                }
                else -> throw InvalidResponse()
            }
        } catch (_: WaitingForNetwork) {
            mark(item, "waiting_network")
        } catch (_: SSLHandshakeException) {
            mark(item, "blocked", "${notAllowed.first} ${notAllowed.second}")
            return if (item.state == "ready") Result.retry() else Result.success()
        } catch (error: ServerError) {
            if (error.status == 404 && item.state == "ready" && !item.deleting) {
                store.change(id) { it.copy(refining = false) }
                return if (store.item(id)?.deleting == true) Result.retry() else Result.success()
            }
            val terminal = error.status in listOf(400, 401, 403, 404, 409, 413, 416)
            val state = when (error.status) {
                401, 403 -> "blocked"
                507 -> "server_full"
                else -> if (terminal) "failed" else "server_error"
            }
            mark(item, state, error.display())
            return if (terminal && item.state != "ready") Result.success() else Result.retry()
        } catch (_: InvalidResponse) {
            mark(item, "server_error", "Sedang ada gangguan. Aplikasi akan mencoba lagi.")
        } catch (_: JSONException) {
            mark(item, "server_error", "Sedang ada gangguan. Aplikasi akan mencoba lagi.")
        } catch (_: IOException) {
            if (!isStopped) mark(item, "waiting_server")
        }
        return Result.retry()
    }

    private fun canContinue(deadline: Long, settings: Settings): Boolean =
        !isStopped && SystemClock.elapsedRealtime() < deadline &&
            Settings.read(applicationContext) == settings &&
            permittedNetwork(applicationContext, settings.mobile) != null

    private fun wakeNextUpload(id: String, completed: Boolean) {
        val next = nextUpload(store.all(), id) ?: return
        // Replacing work resets its backoff, so keep a delay after an interrupted upload.
        schedule(applicationContext, next.id, replace = true,
            initialDelaySeconds = if (completed) 0 else RETRY_SECONDS)
    }

    private fun deleteRemote(server: Server, path: String, item: Item): Result {
        try {
            server.json(path, "DELETE")
        } catch (error: ServerError) {
            if (error.status == 409) {
                mark(item, "deleting", "Menunggu pemrosesan selesai untuk menghapus.")
                return Result.retry()
            }
            if (error.status != 404) throw error
        }
        return if (store.delete(item.id)) Result.success() else Result.retry()
    }

    private fun finish(server: Server, item: Item, remote: JSONObject, settings: Settings): Result {
        val revision = remote.optInt("revision").takeIf { it > 0 }
        val refining = revision != null && remote.optBoolean("refining")
        val decision = revisionDecision(item, revision, refining)
        if (decision == RevisionDecision.STOP || decision == RevisionDecision.WAIT) {
            store.change(item.id) { it.copy(refining = refining) }
            return if (decision == RevisionDecision.WAIT || store.item(item.id)?.deleting == true) Result.retry() else Result.success()
        }
        val metrics = remote.optJSONObject("metrics") ?: JSONObject()
        mark(item, "downloading", offset = item.total)
        val partial = store.partial(item.id)
        var expected = 0L
        try {
            server.model(item.remoteId, if (item.preset == "detail") MODEL_LIMIT else 4L * 1024 * 1024, revision) { length, input ->
                expected = length
                if (applicationContext.filesDir.usableSpace < length + FREE_RESERVE) throw StorageFull()
                FileOutputStream(partial).use { output ->
                    val buffer = ByteArray(64 * 1024)
                    var written = 0L
                    while (true) {
                        if (isStopped || Settings.read(applicationContext) != settings ||
                            store.item(item.id)?.deleting != false
                        ) throw WaitingForNetwork()
                        val count = input.read(buffer)
                        if (count < 0) break
                        written += count
                        if (written > length) throw InvalidResponse()
                        output.write(buffer, 0, count)
                    }
                    output.fd.sync()
                }
                if (partial.length() != length) throw InvalidResponse()
            }
            if (!hasGlbHeader(partial) || metrics.optLong("glb_bytes", expected) != expected) throw InvalidResponse()
            if (isStopped || Settings.read(applicationContext) != settings) return Result.retry()
            val (saved, first) = store.publish(item.id, partial, ModelResult(revision ?: 0, expected, metrics, ""), refining)
                ?: return Result.retry()
            if (first && !saved.deleting) notifyReady(saved)
            return if (saved.refining || saved.deleting) Result.retry() else Result.success()
        } catch (_: StorageFull) {
            mark(item, "device_full", "Ruang penyimpanan HP tidak cukup. Kosongkan ruang.")
            return Result.retry()
        } finally {
            partial.delete()
        }
    }

    private fun mark(item: Item, state: String, message: String = "", stage: String = "", offset: Long? = null,
                     ahead: Int = -1) {
        store.change(item.id) {
            if (it.state == "ready" && !it.deleting) it
            else it.withSyncState(state, System.currentTimeMillis())
                .copy(message = message, stage = stage, offset = offset ?: it.offset, ahead = ahead)
        }
    }

    private fun notifyReady(item: Item) {
        val context = applicationContext
        if (!readyNotificationsAllowed(context)) return
        val notifications = context.getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannel(NotificationChannel(READY_CHANNEL, "Model siap", NotificationManager.IMPORTANCE_DEFAULT))
        val intent = Intent(context, MainActivity::class.java).putExtra("openModel", item.id)
            .addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP)
        val target = PendingIntent.getActivity(context, item.id.hashCode(), intent, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        notifications.notify(item.id.hashCode(), Notification.Builder(context, READY_CHANNEL)
            .setSmallIcon(R.drawable.ic_ready)
            .setContentTitle("Model siap")
            .setContentText(item.name)
            .setContentIntent(target)
            .setAutoCancel(true)
            .build())
    }

    companion object {
        private val locks = ConcurrentHashMap<String, Any>()
        private val uplink = UploadSlot()

        internal fun schedule(context: Context, id: String, replace: Boolean = false, initialDelaySeconds: Long = 0) {
            val settings = Settings.read(context)
            val constraint = if (settings.mobile) NetworkType.CONNECTED else NetworkType.UNMETERED
            val work = OneTimeWorkRequest.Builder(SyncWorker::class.java)
                .setInputData(workDataOf("id" to id))
                .setConstraints(Constraints.Builder().setRequiredNetworkType(constraint).build())
                .setBackoffCriteria(BackoffPolicy.LINEAR, RETRY_SECONDS, TimeUnit.SECONDS)
                .setInitialDelay(initialDelaySeconds, TimeUnit.SECONDS)
                .build()
            val policy = if (replace) ExistingWorkPolicy.REPLACE else ExistingWorkPolicy.KEEP
            WorkManager.getInstance(context).enqueueUniqueWork("object-$id", policy, work)
        }
    }
}

private const val CHUNK_BYTES = 4 * 1024 * 1024
private const val RETRY_SECONDS = 15L
private class StorageFull : IOException()

private const val READY_CHANNEL = "models"

internal fun readyNotificationsAllowed(context: Context): Boolean {
    if (Build.VERSION.SDK_INT >= 33 &&
        context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
    ) return false
    val manager = context.getSystemService(NotificationManager::class.java)
    return manager.areNotificationsEnabled() &&
        manager.getNotificationChannel(READY_CHANNEL)?.importance != NotificationManager.IMPORTANCE_NONE
}

internal fun nextUpload(items: List<Item>, releasedId: String): Item? =
    items.asSequence()
        .filter { it.state == "waiting_turn" && !it.deleting && it.id != releasedId }
        .minByOrNull(Item::created)

internal class UploadSlot {
    private val permit = Semaphore(1)

    inline fun tryRun(onRelease: () -> Unit, upload: () -> Unit): Boolean {
        if (!permit.tryAcquire()) return false
        try {
            upload()
        } finally {
            permit.release()
            onRelease()
        }
        return true
    }
}

internal fun checkedOffset(offset: Long, total: Long): Long {
    if (offset !in 0..total || (offset != total && offset % CHUNK_BYTES != 0L)) throw InvalidResponse()
    return offset
}

internal fun readChunk(files: List<File>, sizes: List<Long>, offset: Long, length: Int): ByteArray {
    val output = ByteArray(length)
    var skip = offset
    var written = 0
    for ((index, size) in sizes.withIndex()) {
        if (skip >= size) {
            skip -= size
            continue
        }
        val count = minOf(size - skip, (length - written).toLong()).toInt()
        RandomAccessFile(files[index], "r").use { source ->
            source.seek(skip)
            source.readFully(output, written, count)
        }
        written += count
        if (written == length) return output
        skip = 0
    }
    throw IOException("Source files are incomplete")
}

internal fun hasGlbHeader(file: File): Boolean = RandomAccessFile(file, "r").use {
    it.length() >= 20 && it.readInt() == 0x676c5446 && it.readInt() == 0x02000000 &&
        Integer.reverseBytes(it.readInt()).toLong() == it.length()
}

internal enum class RevisionDecision { FIRST, REPLACE, KEEP_TIDIED, WAIT, STOP }

internal fun revisionDecision(item: Item, revision: Int?, refining: Boolean): RevisionDecision = when {
    item.state != "ready" || item.modelBytes <= 0 -> RevisionDecision.FIRST
    revision != null && revision > item.latestRevision ->
        if (item.tidy != null) RevisionDecision.KEEP_TIDIED else RevisionDecision.REPLACE
    refining -> RevisionDecision.WAIT
    else -> RevisionDecision.STOP
}
