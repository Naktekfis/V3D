package id.abadi3d.app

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
    val look: Int = -1 // stage colours, -1 in files written before they existed
) {
    val total get() = sizes.sum()

    fun json() = JSONObject()
        .put("id", id).put("name", name).put("type", type).put("preset", preset)
        .put("sizes", JSONArray(sizes)).put("created", created).put("remoteId", remoteId)
        .put("remoteStarted", remoteStarted).put("state", state).put("stage", stage)
        .put("offset", offset).put("message", message).put("modelBytes", modelBytes)
        .put("deleting", deleting).put("metrics", metrics).put("ahead", ahead).put("look", look)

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
                json.optInt("ahead", -1), json.optInt("look", -1)
            )
        }
    }
}

internal class Store(context: Context) {
    private val root = context.filesDir
    private val objects = File(root, "objects").apply { mkdirs() }
    private val models = File(root, "models").apply { mkdirs() }
    private val draftFile = AtomicFile(File(root, "draft.json"))

    fun folder(id: String) = File(objects, id)
    fun source(id: String) = File(folder(id), "source")
    fun model(id: String) = File(models, "$id.glb")
    fun thumb(id: String) = File(folder(id), "thumb.jpg")
    fun sprite(id: String) = File(folder(id), "sprite.png")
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

    fun saveDraft(draft: Draft, name: String, preset: String): Item = synchronized(lock) {
        val sizes = files(draft.id).map(File::length)
        if (sizes.isEmpty() || sizes.any { it <= 0 } || sizes.sum() > JOB_LIMIT) {
            throw IOException("Ukuran rekaman tidak dapat dikirim.")
        }
        val item = Item(draft.id, name, draft.type, preset, sizes, look = nextLook(all().map(Item::look)))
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
        item(id)?.let { update(it).also(::write) }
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
        item.copy(remoteStarted = true).also(::write)
    }

    fun deleteOriginal(id: String): Boolean = synchronized(lock) {
        val item = item(id) ?: return@synchronized false
        if (item.modelBytes <= 0 || model(id).length() != item.modelBytes) return@synchronized false
        source(id).deleteRecursively()
    }

    fun delete(id: String): Boolean = synchronized(lock) {
        if (!model(id).delete() && model(id).exists()) return@synchronized false
        File(models, "$id.part").delete()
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
        val stream = file.startWrite()
        try {
            stream.write(json.toString().toByteArray(Charsets.UTF_8))
            file.finishWrite(stream)
        } catch (exception: Exception) {
            file.failWrite(stream)
            throw exception
        }
    }

    companion object {
        private val lock = Any()
        private val itemId = Regex("[a-f0-9-]{36}")
        private val photoFilename = Regex("photo_[0-9]{3}\\.jpg")
    }
}

