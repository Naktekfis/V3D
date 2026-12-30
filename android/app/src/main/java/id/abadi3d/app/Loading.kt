package id.abadi3d.app

internal data class LoadingMessage(val model: String, val line: String)

private val queued = LoadingMessage("cat", "Antre dulu ya, kompornya cuma satu.")
private val stages = mapOf(
    "frames" to LoadingMessage("monkey", "Milih foto yang nggak goyang. Dikit ternyata."),
    "poses" to LoadingMessage("penguin", "Nginget-nginget tadi kamu muter lewat mana."),
    "masks" to LoadingMessage("blobfish", "Ngusir meja dari foto."),
    "mesh" to LoadingMessage("yeti", "Memasak model. Jangan dibuka tutupnya."),
    "texture" to LoadingMessage("cactus", "Diwarnain dulu, biar nggak pucat."),
    "export" to LoadingMessage("monkey", "Dibungkus. Karetnya dua.")
)
private val general = listOf(
    "Sabar ya, modelnya lagi dibikin.", "Tidur dulu coba, 10 abad.", "Jetson-nya kecil, semangatnya gede."
)

internal fun loadingMessage(state: String, stage: String, elapsedMillis: Long): LoadingMessage? {
    val message = when (state) {
        "queued" -> queued
        "running" -> stages[stage]
        else -> return null
    }
    val lines = if (state == "queued") general.drop(1) else general // nothing is being made yet while queued
    val slot = elapsedMillis.coerceAtLeast(0) / 8_000
    return if (message == null) LoadingMessage("yeti", general[(slot % general.size).toInt()])
    else if (slot % 2 == 0L) message
    else message.copy(line = lines[((slot / 2) % lines.size).toInt()])
}
