package id.v3d.app

import android.content.Context
import android.util.AtomicFile
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.util.UUID

internal const val JOB_LIMIT = 2L * 1024 * 1024 * 1024
internal const val MODEL_LIMIT = 10L * 1024 * 1024
internal const val PHOTO_LIMIT = 120
internal const val FREE_RESERVE = 64L * 1024 * 1024

internal data class Draft(val id: String, val type: String)

internal data class ModelResult(val revision: Int, val bytes: Long, val metrics: JSONObject, val file: String) {
    fun json() = JSONObject().put("revision", revision).put("bytes", bytes).put("metrics", metrics).put("file", file)

    companion object {
        fun from(json: JSONObject) = ModelResult(json.getInt("revision"), json.getLong("bytes"),
            json.getJSONObject("metrics"), json.getString("file"))
    }
}

internal data class Item(
    val id: String,
    val name: String,
    val type: String,
    val preset: String,
    val sizes: List<Long>,
    val created: Long = System.currentTimeMillis(),
    val remoteId: String = "",
    val remoteStarted: Boolean = false,
    val state: String = "waiting",
    val stage: String = "",
    val offset: Long = 0,
    val message: String = "",
    val modelBytes: Long = 0,
    val deleting: Boolean = false,
    val metrics: JSONObject = JSONObject(),
    val ahead: Int = -1, // jobs before this one in the queue, -1 when the server did not say
    val look: Int = -1, // stage colours, -1 in files written before they existed
    val progressive: Boolean = false,
    val revision: Int = 0,
    val refining: Boolean = false,
    val modelFile: String = "",
    val better: ModelResult? = null,
    val tidy: Tidy? = null,
    val tidyFile: String = "",
    val tidiedSize: List<Float> = emptyList(),
    val hasLink: Boolean = false,
    val processingSince: Long = 0
) {
    val total get() = sizes.sum()
    val needsSync get() = deleting || refining || state !in listOf("ready", "failed")
    val latestRevision get() = better?.revision ?: revision
    val result get() = ModelResult(revision, modelBytes, metrics, modelFile)
    val displayedFile get() = tidyFile.ifEmpty { modelFile }

    fun withSyncState(next: String, now: Long) = copy(state = next, processingSince = when {
        next == "uploading" -> 0
        next == "running" && state != "running" && processingSince == 0L -> now
        else -> processingSince
    })

    fun withResult(result: ModelResult) = copy(revision = result.revision, modelBytes = result.bytes,
        metrics = result.metrics, modelFile = result.file)

    fun json() = JSONObject()
        .put("id", id).put("name", name).put("type", type).put("preset", preset)
        .put("sizes", JSONArray(sizes)).put("created", created).put("remoteId", remoteId)
        .put("remoteStarted", remoteStarted).put("state", state).put("stage", stage)
        .put("offset", offset).put("message", message).put("modelBytes", modelBytes)
        .put("deleting", deleting).put("metrics", metrics).put("ahead", ahead).put("look", look)
        .put("progressive", progressive).put("revision", revision).put("refining", refining)
        .put("modelFile", modelFile).put("better", better?.json()).put("tidy", tidy?.json())
        .put("tidyFile", tidyFile).put("tidiedSize", JSONArray(tidiedSize)).put("hasLink", hasLink)
        .put("processingSince", processingSince)

    companion object {
        fun from(json: JSONObject): Item {
            val sizes = json.getJSONArray("sizes")
            return Item(
                json.getString("id"), json.getString("name"), json.getString("type"),
                json.getString("preset"), List(sizes.length(), sizes::getLong),
                json.getLong("created"), json.optString("remoteId"),
                json.optBoolean("remoteStarted"), json.optString("state", "waiting"),
                json.optString("stage"), json.optLong("offset"), json.optString("message"),
                json.optLong("modelBytes"), json.optBoolean("deleting"),
                json.optJSONObject("metrics") ?: JSONObject(),
                json.optInt("ahead", -1), json.optInt("look", -1),
                json.optBoolean("progressive"), json.optInt("revision"), json.optBoolean("refining"),
                json.optString("modelFile"), json.optJSONObject("better")?.let(ModelResult::from),
                json.optJSONObject("tidy")?.let(::readTidy), json.optString("tidyFile"),
                json.optJSONArray("tidiedSize")?.let { List(it.length()) { axis -> it.getDouble(axis).toFloat() } }.orEmpty(),
                json.optBoolean("hasLink"), json.optLong("processingSince")
            )
        }
    }
}

internal fun staleModels(items: List<Item>, names: List<String>): List<String> = items.flatMap { item ->
    val used = listOf(item.modelFile.ifEmpty { "${item.id}.glb" }, item.tidyFile, item.better?.file)
    names.filter { it.startsWith(item.id) && it.endsWith(".glb") && it !in used }
}

internal class Store(context: Context) {
    private val root = context.filesDir
    private val objects = File(root, "objects").apply { mkdirs() }
    private val models = File(root, "models").apply { mkdirs() }
    private val exports = File(context.cacheDir, "photos") // Covered by FileProvider.
    private val draftFile = AtomicFile(File(root, "draft.json"))

    fun folder(id: String) = File(objects, id)
    fun source(id: String) = File(folder(id), "source")
    fun model(id: String): File = item(id)?.let(::model) ?: legacyModel(id)
    fun model(item: Item) = modelPath(item.id, item.displayedFile)
    fun original(item: Item) = modelPath(item.id, item.modelFile)
    private fun legacyModel(id: String) = File(models, "$id.glb")
    private fun modelPath(id: String, filename: String) = if (filename.isEmpty()) legacyModel(id) else File(models, filename)
    fun partial(id: String) = File(models, "$id.part")
    fun newExport(id: String, extension: String): File = synchronized(lock) {
        if (item(id)?.deleting != false) throw IOException("Object is unavailable")
        exports.mkdirs()
        File.createTempFile("$id-", ".$extension", exports)
    }
    fun storageBytes(id: String) = modelFiles(id).sumOf(File::length)
    private fun modelFiles(id: String) = models.listFiles { _, name ->
        name == "$id.glb" || name == "$id.part" || name.startsWith("$id-")
    }.orEmpty()

    fun thumb(id: String) = File(folder(id), "thumb.jpg")
    fun sprite(id: String) = File(folder(id), item(id)?.displayedFile?.takeIf(String::isNotEmpty)
        ?.let { "$it.png" } ?: "sprite.png")
    // Sprites reads the model and cache path separately before handing off to its renderer.
    fun requestSprite(item: Item, read: () -> Unit): Boolean = synchronized(lock) {
        val current = item(item.id) ?: return@synchronized false
        if (current.deleting || current.displayedFile != item.displayedFile) return@synchronized false
        read()
        true
    }

    fun files(id: String) = source(id).listFiles { file ->
        file.isFile && (file.name == "video.mp4" || file.name.matches(photoFilename))
    }?.sortedBy { it.name }.orEmpty()

    fun readDraft(): Draft? = synchronized(lock) {
        val json = readJson(draftFile) ?: return@synchronized null
        val id = json.getString("id")
        if (item(id) != null) {
            draftFile.delete()
            return@synchronized null
        }
        Draft(id, json.getString("type"))
    }

    fun startDraft(type: String): Draft = synchronized(lock) {
        readDraft()?.let { return@synchronized it }
        val draft = Draft(UUID.randomUUID().toString(), type)
        if (!source(draft.id).mkdirs()) throw IOException("Tidak bisa membuat tempat rekaman.")
        writeJson(draftFile, JSONObject().put("id", draft.id).put("type", type))
        draft
    }

    fun discardDraft(id: String) = synchronized(lock) {
        if (readDraft()?.id == id) {
            draftFile.delete()
            folder(id).deleteRecursively()
        }
    }

    fun saveDraft(draft: Draft, name: String): Item = synchronized(lock) {
        val sizes = files(draft.id).map(File::length)
        if (sizes.isEmpty() || sizes.any { it <= 0 } || sizes.sum() > JOB_LIMIT) {
            throw IOException("Ukuran rekaman tidak dapat dikirim.")
        }
        val item = Item(draft.id, name, draft.type, "detail", sizes, look = nextLook(all().map(Item::look)), progressive = true)
        write(item)
        draftFile.delete()
        item
    }

    fun item(id: String): Item? = synchronized(lock) {
        readJson(itemFile(id))?.let(Item::from)
    }

    fun all(): List<Item> = synchronized(lock) {
        objects.list()?.filter { it.matches(itemId) }?.mapNotNull(::item)
            ?.sortedByDescending(Item::created).orEmpty()
    }

    fun change(id: String, update: (Item) -> Item): Item? = synchronized(lock) {
        val current = item(id) ?: return@synchronized null
        update(current).also { if (it != current) write(it) }
    }

    /** Drops replaced models and yesterday's exports. Call it before a page opens: an open page may still read an older model. */
    fun prune() = synchronized(lock) {
        staleModels(all(), models.list().orEmpty().asList()).forEach { File(models, it).delete() }
        val day = System.currentTimeMillis() - 24 * 60 * 60 * 1000L
        exports.listFiles { file -> file.lastModified() < day }?.forEach { it.delete() }
    }

    /** Gives objects from older versions their own stage colours, oldest first, once. */
    fun assignLooks() = synchronized(lock) {
        val used = all().map(Item::look).toMutableList()
        all().filter { it.look !in stages.indices }.sortedBy(Item::created).forEach { item ->
            val look = nextLook(used)
            used += look
            change(item.id) { it.copy(look = look) }
        }
    }

    fun beginRemote(id: String): Item? = synchronized(lock) {
        val item = item(id) ?: return@synchronized null
        if (item.deleting) return@synchronized null
        item.copy(remoteStarted = true, processingSince = 0).also(::write)
    }

    fun publish(id: String, partial: File, result: ModelResult, refining: Boolean): Pair<Item, Boolean>? = synchronized(lock) {
        val item = item(id)?.takeUnless { it.deleting } ?: return@synchronized null
        val file = commitModel(item, partial, "r${result.revision}")
        val received = result.copy(file = file.name)
        val first = item.state != "ready"
        val ready = item.copy(state = "ready", refining = refining, offset = item.total, message = "")
        val saved = if (!first && item.tidy != null) ready.copy(better = received) else ready.withResult(received)
        write(saved)
        saved to (first && item.modelFile.isEmpty() && item.revision == 0)
    }

    fun useBetter(id: String): Item? = synchronized(lock) {
        val item = item(id)?.takeUnless { it.deleting } ?: return@synchronized null
        val better = item.better ?: return@synchronized item
        if (modelPath(id, better.file).length() != better.bytes) throw IOException("Incomplete model")
        item.withResult(better).copy(better = null, tidy = null, tidyFile = "", tidiedSize = emptyList())
            .also(::write).also { if (item.tidyFile.isNotEmpty()) model(item).delete() }
    }

    fun saveTidy(source: Item, tidy: Tidy?, bounds: List<Float>, partial: File?): Item? = synchronized(lock) {
        val item = item(source.id)?.takeUnless { it.deleting } ?: return@synchronized null
        if (original(source).length() != source.modelBytes) throw IOException("Incomplete model")
        val newer = item.better ?: item.result.takeIf { it.revision > source.revision }
        val file = partial?.let { commitModel(item, it, "tidy").name }.orEmpty()
        item.withResult(source.result).copy(better = newer, tidy = tidy, tidyFile = file, tidiedSize = bounds)
            .also(::write).also { if (item.tidyFile.isNotEmpty()) model(item).delete() }
    }

    private fun commitModel(item: Item, partial: File, kind: String): File {
        val file = File(models, "${item.id}-$kind-${UUID.randomUUID()}.glb")
        val modified = maxOf(System.currentTimeMillis(), model(item).lastModified() + 1)
        if (!partial.renameTo(file)) throw IOException("Model could not be saved")
        file.setLastModified(modified)
        return file
    }

    fun deleteOriginal(id: String): Boolean = synchronized(lock) {
        val item = item(id) ?: return@synchronized false
        if (item.modelBytes <= 0 || original(item).length() != item.modelBytes) return@synchronized false
        source(id).deleteRecursively()
    }

    fun delete(id: String): Boolean = synchronized(lock) {
        if (modelFiles(id).any { !it.delete() && it.exists() }) return@synchronized false
        if (exports.listFiles { _, name -> name.startsWith("$id-") }
                .orEmpty().any { !it.delete() && it.exists() }) return@synchronized false
        synchronized(stickerLock) {
            if (!File(root, "stickers/$id").deleteRecursively()) return@synchronized false
        }
        val folder = folder(id)
        folder.listFiles()?.filterNot { it.name.startsWith("item.json") }?.forEach {
            if (!it.deleteRecursively()) return@synchronized false
        }
        itemFile(id).delete()
        folder.delete()
        true
    }

    private fun itemFile(id: String) = AtomicFile(File(folder(id), "item.json"))

    private fun write(item: Item) = writeJson(itemFile(item.id), item.json())

    private fun readJson(file: AtomicFile): JSONObject? =
        if (file.baseFile.exists() || File(file.baseFile.path + ".bak").exists()) {
            JSONObject(String(file.readFully(), Charsets.UTF_8))
        } else null

    private fun writeJson(file: AtomicFile, json: JSONObject) {
        val bytes = json.toString().toByteArray(Charsets.UTF_8)
        val stream = file.startWrite()
        try {
            stream.write(bytes)
        } catch (exception: Exception) {
            file.failWrite(stream)
            throw exception
        }
        file.finishWrite(stream)
        if (!file.readFully().contentEquals(bytes)) throw IOException("Item settings were not saved")
    }

    companion object {
        private val lock = Any()
        private val itemId = Regex("[a-f0-9-]{36}")
        private val photoFilename = Regex("photo_[0-9]{3}\\.jpg")
    }
}

