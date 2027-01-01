package id.v3d.app

import kotlin.math.exp
import kotlin.math.roundToInt

internal data class LoadingMessage(val model: String, val line: String)

private val queued = LoadingMessage("cat", "Antre dulu ya, kompornya cuma satu.")
private val stageLines = mapOf(
    "frames" to LoadingMessage("monkey", "Milih foto yang nggak goyang. Dikit ternyata."),
    "poses" to LoadingMessage("penguin", "Nginget-nginget tadi kamu muter lewat mana."),
    "masks" to LoadingMessage("blobfish", "Ngusir meja dari foto."),
    "mesh" to LoadingMessage("yeti", "Memasak model. Jangan dibuka tutupnya."),
    "texture" to LoadingMessage("cactus", "Diwarnain dulu, biar nggak pucat."),
    "export" to LoadingMessage("monkey", "Dibungkus. Karetnya dua.")
)
private val general = listOf(
    "Sabar ya, modelnya lagi dibikin.", "Tidur dulu coba, 10 abad.", "Mesinnya kecil, semangatnya gede."
)

internal fun loadingMessage(state: String, stage: String, elapsedMillis: Long): LoadingMessage? {
    val message = when (state) {
        "queued" -> queued
        "running" -> stageLines[stage]
        else -> return null
    }
    val lines = if (state == "queued") general.drop(1) else general // nothing is being made yet while queued
    val slot = elapsedMillis.coerceAtLeast(0) / 8_000
    return if (message == null) LoadingMessage("yeti", general[(slot % general.size).toInt()])
    else if (slot % 2 == 0L) message
    else message.copy(line = lines[((slot / 2) % lines.size).toInt()])
}

internal val sendingStates = setOf("uploading", "waiting", "waiting_turn", "waiting_network", "waiting_server")

internal fun loadingPercent(state: String, sent: Long, total: Long, elapsedMillis: Long): Int? = when {
    state == "queued" -> 30
    state == "running" -> (99 - 69 * exp(-elapsedMillis.coerceAtLeast(0) / 45_000.0)).roundToInt()
    state == "downloading" -> 99
    state == "ready" -> 100
    state in sendingStates -> if (sent > 0 && total > 0)
        (30 * (sent.coerceIn(0, total).toDouble() / total)).toInt().coerceAtLeast(1) else 0
    else -> null
}

internal fun Item.progressAt(now: Long): Int? {
    if (deleting) return null
    val elapsed = if (processingSince > 0 && now >= processingSince) now - processingSince else 0
    return loadingPercent(state, offset, total, elapsed)
}

/** The mascot standing in for an object that has no model yet. */
internal fun mascotFor(state: String, stage: String) = loadingMessage(state, stage, 0)?.model ?: when (state) {
    "downloading" -> "monkey"
    "failed", "blocked", "unconfigured", "server_full", "device_full", "server_error" -> "blobfish"
    else -> "cat"
}

/** What a card in the collection says. Trouble names the next step. */
internal fun cardLine(item: Item, modelReady: Boolean, percent: Int? = null) = if (item.deleting) "Sedang dihapus" else when (item.state) {
    "ready" -> if (modelReady) "Siap dimainkan" else "Unduh lagi"
    "queued" -> if (item.ahead > 0) "Antre nomor ${item.ahead + 1}" else "Menunggu giliran"
    "running" -> percent?.let { "Sedang dibuat $it%" } ?: "Sedang dibuat"
    "uploading" -> percent?.let { "Mengirim $it%" } ?: "Mengirim"
    "waiting_turn" -> percent?.takeIf { it > 0 }?.let { "Mengirim $it%" } ?: "Menunggu kiriman sebelumnya"
    "downloading" -> "Mengunduh model"
    "failed" -> "Gagal, rekam ulang"
    "blocked", "unconfigured" -> "Belum bisa dikirim"
    "server_full" -> "Tempat penuh, dicoba lagi"
    "device_full" -> "Kosongkan ruang HP"
    "server_error" -> "Dicoba lagi otomatis"
    else -> percent?.takeIf { it > 0 }?.let { "Mengirim $it%" } ?: "Menunggu dikirim"
}

internal val notConnected = "Belum tersambung." to "Rekaman aman di HP dan dikirim otomatis nanti."
internal val notAllowed = "V3D belum bisa dipakai di HP ini." to "Hubungi orang yang memberimu aplikasi."

private val technical = Regex("""server|token|fingerprint|sidik jari|sertifikat|tailscale|http|\b(vpn|url|tls)\b""", RegexOption.IGNORE_CASE)

/** Messages also come from outside and from older versions; one that talks about the system behind the app is replaced. */
internal fun plain(message: String, otherwise: String) =
    message.takeIf { it.isNotBlank() && !technical.containsMatchIn(it) } ?: otherwise
