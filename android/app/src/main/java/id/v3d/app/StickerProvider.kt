package id.v3d.app

import android.content.ContentProvider
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.database.Cursor
import android.database.MatrixCursor
import android.net.Uri
import android.os.ParcelFileDescriptor
import org.json.JSONObject
import java.io.File
import java.io.FileNotFoundException
import java.io.IOException
import java.security.MessageDigest

private val objectId = Regex("[A-Za-z0-9][A-Za-z0-9_-]{0,127}")
private val publishedAssets = stickerFiles + STICKER_TRAY
private val whatsapp = listOf("com.whatsapp", "com.whatsapp.w4b")
private const val enablePack = "com.whatsapp.intent.action.ENABLE_STICKER_PACK"

internal sealed interface StickerPath {
    data class Metadata(val id: String?) : StickerPath
    data class Stickers(val id: String) : StickerPath
    data class Asset(val id: String, val file: String) : StickerPath
}

internal fun stickerPath(parts: List<String>): StickerPath? {
    val id = parts.getOrNull(1)?.takeIf(objectId::matches)
    return when (parts.firstOrNull()) {
        "metadata" -> when {
            parts.size == 1 -> StickerPath.Metadata(null)
            parts.size == 2 && id != null -> StickerPath.Metadata(id)
            else -> null
        }
        "stickers" -> if (parts.size == 2 && id != null) StickerPath.Stickers(id) else null
        "stickers_asset" -> if (parts.size == 3 && id != null && parts[2] in publishedAssets)
            StickerPath.Asset(id, parts[2]) else null
        else -> null
    }
}

private fun child(parent: File, name: String): File? {
    val file = File(parent, name)
    return try {
        file.takeIf { file.canonicalFile == File(parent.canonicalFile, name) }
    } catch (_: IOException) {
        null
    }
}

private fun stickerRoot(context: Context) = checkNotNull(child(context.filesDir, "stickers"))

internal fun makeStickerPack(
    context: Context, id: String, name: String, glb: File, progress: (Float) -> Unit
): StickerPack {
    require(objectId.matches(id))
    val folder = checkNotNull(child(stickerRoot(context), id))
    val title = name.trim().take(128).trimEnd { Character.isHighSurrogate(it) }.ifBlank { "Benda" }
    writeStickers(glb, folder, title, progress)
    return StickerPack(folder)
}

internal fun stickerPackIntent(context: Context, id: String, preferBusiness: Boolean = false): Intent? {
    require(objectId.matches(id))
    val name = synchronized(stickerLock) { publishedPack(stickerRoot(context), id)?.name } ?: return null
    val packages = if (preferBusiness) whatsapp.asReversed() else whatsapp
    return packages.firstNotNullOfOrNull { pkg ->
        Intent(enablePack).setPackage(pkg)
            .putExtra("sticker_pack_id", id)
            .putExtra("sticker_pack_authority", stickerAuthority(context))
            .putExtra("sticker_pack_name", name)
            .takeIf { context.packageManager.resolveActivity(it, PackageManager.MATCH_DEFAULT_ONLY) != null }
    }
}

private fun stickerAuthority(context: Context) = "${context.packageName}.stickers"

internal fun packName(info: File): String? {
    if (!info.isFile || info.length() !in 1..4096) return null
    return runCatching { JSONObject(info.readText()).getString("name").takeIf(String::isNotBlank) }.getOrNull()
}

private data class PublishedPack(val folder: File, val id: String, val name: String) {
    fun version(): String {
        val digest = MessageDigest.getInstance("SHA-256")
        for (asset in publishedAssets) {
            val file = File(folder, asset)
            digest.update(asset.toByteArray(Charsets.UTF_8))
            digest.update(file.readBytes())
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}

private fun publishedPack(root: File, id: String): PublishedPack? {
    if (!objectId.matches(id)) return null
    val folder = child(root, id)?.takeIf(File::isDirectory) ?: return null
    val info = child(folder, STICKER_INFO) ?: return null
    val name = packName(info) ?: return null
    if (!publishedAssets.all {
            val file = child(folder, it)
            val limit = if (it == STICKER_TRAY) 49_999L else 500_000L
            file != null && file.isFile && file.length() in 1..limit
        }) return null
    return PublishedPack(folder, id, name)
}

class StickerProvider : ContentProvider() {
    override fun onCreate() = true

    private fun path(uri: Uri): StickerPath? {
        val context = checkNotNull(context)
        if (uri.scheme != "content" || uri.authority != stickerAuthority(context)) return null
        val path = uri.encodedPath ?: return null
        return stickerPath(path.removePrefix("/").split('/').map(Uri::decode))
    }

    override fun getType(uri: Uri): String? {
        val prefix = "vnd.android.cursor"
        val suffix = "vnd.${stickerAuthority(checkNotNull(context))}"
        return when (val route = path(uri)) {
            is StickerPath.Metadata -> "$prefix.${if (route.id == null) "dir" else "item"}/$suffix.metadata"
            is StickerPath.Stickers -> "$prefix.dir/$suffix.stickers"
            is StickerPath.Asset -> if (route.file == STICKER_TRAY) "image/png" else "image/webp"
            null -> null
        }
    }

    override fun query(
        uri: Uri, projection: Array<out String>?, selection: String?, selectionArgs: Array<out String>?,
        sortOrder: String?
    ): Cursor? {
        val route = path(uri) ?: return null
        val root = stickerRoot(checkNotNull(context))
        return synchronized(stickerLock) {
            when (route) {
                is StickerPath.Metadata -> {
                    val ids = route.id?.let(::listOf) ?: root.list()?.sorted().orEmpty()
                    MatrixCursor(metadataColumns).apply {
                        for (id in ids) {
                            val pack = publishedPack(root, id) ?: continue
                            addRow(arrayOf(pack.id, pack.name, "V3D", STICKER_TRAY, "", "", "", "", "", "",
                                pack.version(), 0, 1))
                        }
                    }
                }
                is StickerPath.Stickers -> MatrixCursor(stickerColumns).apply {
                    if (publishedPack(root, route.id) != null) {
                        for ((index, file) in stickerFiles.withIndex())
                            addRow(arrayOf(file, emoji[index], description[index]))
                    }
                }
                is StickerPath.Asset -> null
            }
        }
    }

    override fun openFile(uri: Uri, mode: String): ParcelFileDescriptor {
        val route = path(uri) as? StickerPath.Asset ?: throw FileNotFoundException()
        if (mode != "r") throw FileNotFoundException()
        val root = stickerRoot(checkNotNull(context))
        return synchronized(stickerLock) {
            val pack = publishedPack(root, route.id) ?: throw FileNotFoundException()
            val file = child(pack.folder, route.file) ?: throw FileNotFoundException()
            ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
        }
    }

    override fun insert(uri: Uri, values: ContentValues?): Uri? = throw UnsupportedOperationException()
    override fun update(uri: Uri, values: ContentValues?, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException()
    override fun delete(uri: Uri, selection: String?, selectionArgs: Array<out String>?): Int =
        throw UnsupportedOperationException()

    private companion object {
        val metadataColumns = arrayOf(
            "sticker_pack_identifier", "sticker_pack_name", "sticker_pack_publisher", "sticker_pack_icon",
            "android_play_store_link", "ios_app_download_link", "sticker_pack_publisher_email",
            "sticker_pack_publisher_website", "sticker_pack_privacy_policy_website",
            "sticker_pack_license_agreement_website", "image_data_version",
            "whatsapp_will_not_cache_stickers", "animated_sticker_pack"
        )
        val stickerColumns = arrayOf("sticker_file_name", "sticker_emoji", "sticker_accessibility_text")
        val emoji = arrayOf("🔄", "⬆️", "↔️")
        val description = arrayOf("Benda berputar", "Benda melompat", "Benda berayun")
    }
}
