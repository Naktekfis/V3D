package id.vt3d.app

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

private val order = listOf("frames", "poses", "masks", "mesh", "texture", "export")

/** Place of this state among the seven steps, or null before the queue and after the work. */
internal fun loadingStep(state: String, stage: String): Int? = when (state) {
    "queued" -> 1
    "running" -> order.indexOf(stage).takeIf { it >= 0 }?.plus(2)
    else -> null
}

/** The mascot standing in for an object that has no model yet. */
internal fun mascotFor(state: String, stage: String) = loadingMessage(state, stage, 0)?.model ?: when (state) {
    "downloading" -> "monkey"
    "failed", "blocked", "unconfigured", "server_full", "device_full", "server_error" -> "blobfish"
    else -> "cat"
}

/** What a card in the collection says. Trouble names the next step. */
internal fun cardLine(item: Item, modelReady: Boolean) = if (item.deleting) "Sedang dihapus" else when (item.state) {
    "ready" -> if (modelReady) "Siap dimainkan" else "Unduh lagi"
    "queued" -> if (item.ahead > 0) "Antre nomor ${item.ahead + 1}" else "Menunggu giliran"
    "running" -> when (item.stage) {
        "frames" -> "Memilih foto"
        "poses" -> "Mencari posisi kamera"
        "masks" -> "Memisahkan benda"
        "mesh" -> "Membentuk model"
        "texture" -> "Mewarnai"
        "export" -> "Membungkus"
        else -> "Sedang dibuat"
    }
    "uploading" -> if (item.total > 0) "Mengirim ${item.offset * 100 / item.total}%" else "Mengirim"
    "waiting_turn" -> "Menunggu kiriman sebelumnya"
    "downloading" -> "Mengunduh model"
    "failed" -> "Gagal, rekam ulang"
    "blocked", "unconfigured" -> "Belum bisa dikirim"
    "server_full" -> "Tempat penuh, dicoba lagi"
    "device_full" -> "Kosongkan ruang HP"
    "server_error" -> "Dicoba lagi otomatis"
    else -> "Menunggu dikirim"
}

internal val notConnected = "Belum tersambung." to "Rekaman aman di HP dan dikirim otomatis nanti."
internal val notAllowed = "Vt3D belum bisa dipakai di HP ini." to "Hubungi orang yang memberimu aplikasi."

private val technical = Regex("""server|token|fingerprint|sidik jari|sertifikat|tailscale|http|\b(vpn|url|tls)\b""", RegexOption.IGNORE_CASE)

/** Messages also come from outside and from older versions; one that talks about the system behind the app is replaced. */
internal fun plain(message: String, otherwise: String) =
    message.takeIf { it.isNotBlank() && !technical.containsMatchIn(it) } ?: otherwise
