package id.vt3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class LoadingTest {
    @Test
    fun queueIgnoresStage() {
        assertEquals(LoadingMessage("cat", "Antre dulu ya, kompornya cuma satu."),
            loadingMessage("queued", "export", 0))
    }

    @Test
    fun eachRunningStageHasItsOwnModelAndLine() {
        val expected = mapOf(
            "frames" to LoadingMessage("monkey", "Milih foto yang nggak goyang. Dikit ternyata."),
            "poses" to LoadingMessage("penguin", "Nginget-nginget tadi kamu muter lewat mana."),
            "masks" to LoadingMessage("blobfish", "Ngusir meja dari foto."),
            "mesh" to LoadingMessage("yeti", "Memasak model. Jangan dibuka tutupnya."),
            "texture" to LoadingMessage("cactus", "Diwarnain dulu, biar nggak pucat."),
            "export" to LoadingMessage("monkey", "Dibungkus. Karetnya dua.")
        )
        expected.forEach { (stage, message) -> assertEquals(message, loadingMessage("running", stage, 0)) }
    }

    @Test
    fun unknownOrEmptyStageCyclesOnlyGeneralLines() {
        for (stage in listOf("", "new_stage")) {
            assertEquals(LoadingMessage("yeti", "Sabar ya, modelnya lagi dibikin."),
                loadingMessage("running", stage, 0))
            assertEquals(LoadingMessage("yeti", "Tidur dulu coba, 10 abad."),
                loadingMessage("running", stage, 8_000))
            assertEquals(LoadingMessage("yeti", "Mesinnya kecil, semangatnya gede."),
                loadingMessage("running", stage, 16_000))
            assertEquals(loadingMessage("running", stage, 0), loadingMessage("running", stage, 24_000))
        }
    }

    @Test
    fun stageAndGeneralLinesAlternateEveryEightSecondsWithoutChangingModel() {
        val stage = loadingMessage("running", "mesh", 0)
        assertEquals(stage, loadingMessage("running", "mesh", 7_999))
        assertEquals(LoadingMessage("yeti", "Sabar ya, modelnya lagi dibikin."),
            loadingMessage("running", "mesh", 8_000))
        assertEquals(stage, loadingMessage("running", "mesh", 16_000))
        assertEquals(LoadingMessage("yeti", "Tidur dulu coba, 10 abad."),
            loadingMessage("running", "mesh", 24_000))
        assertEquals(LoadingMessage("yeti", "Mesinnya kecil, semangatnya gede."),
            loadingMessage("running", "mesh", 40_000))
        assertEquals(loadingMessage("running", "mesh", 8_000), loadingMessage("running", "mesh", 56_000))
        assertEquals(LoadingMessage("cat", "Tidur dulu coba, 10 abad."), loadingMessage("queued", "", 8_000))
        assertEquals(LoadingMessage("cat", "Mesinnya kecil, semangatnya gede."), loadingMessage("queued", "", 24_000))
        assertEquals(loadingMessage("queued", "", 8_000), loadingMessage("queued", "", 40_000))
    }

    @Test
    fun otherStatesHaveNoMascot() {
        for (state in listOf("waiting", "uploading", "downloading", "ready", "blocked", "failed")) {
            assertNull(loadingMessage(state, "mesh", 0))
        }
    }

    @Test
    fun stepsCountFromTheQueueToTheExport() {
        assertEquals(1, loadingStep("queued", ""))
        assertEquals(listOf(2, 3, 4, 5, 6, 7),
            listOf("frames", "poses", "masks", "mesh", "texture", "export").map { loadingStep("running", it) })
        assertNull(loadingStep("running", "new_stage"))
        assertNull(loadingStep("uploading", ""))
    }

    @Test
    fun cardsNameTheNextStep() {
        fun item(state: String, ahead: Int = -1) = Item("a", "Gelas", "video", "detail", listOf(100), 0, state = state, ahead = ahead)
        assertEquals("Siap dimainkan", cardLine(item("ready"), true))
        assertEquals("Unduh lagi", cardLine(item("ready"), false))
        assertEquals("Gagal, rekam ulang", cardLine(item("failed"), false))
        assertEquals("Antre nomor 3", cardLine(item("queued", 2), false))
        assertEquals("Menunggu giliran", cardLine(item("queued"), false))
        assertEquals("Menunggu kiriman sebelumnya", cardLine(item("waiting_turn"), false))
    }

    @Test
    fun technicalMessagesNeverReachTheUser() {
        for (message in listOf("Token server ditolak. Periksa Pengaturan.", "Sidik jari sertifikat berbeda.", "HTTP 500", "")) {
            assertEquals("Coba lagi.", plain(message, "Coba lagi."))
        }
        assertEquals("Fotonya terlalu goyang.", plain("Fotonya terlalu goyang.", "Coba lagi."))
        for (state in listOf("blocked", "unconfigured", "server_full", "server_error", "waiting_server", "failed")) {
            val line = cardLine(Item("a", "Gelas", "video", "detail", listOf(100), 0, state = state), false)
            assertEquals(line, plain(line, "technical"))
        }
    }
}
