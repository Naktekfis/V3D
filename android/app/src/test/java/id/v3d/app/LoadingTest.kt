package id.v3d.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.json.JSONObject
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
    fun progressMovesFromZeroToReadyWithoutGoingBackwards() {
        for (state in sendingStates) {
            assertEquals(0, loadingPercent(state, 0, 100, 0))
            assertEquals(1, loadingPercent(state, 1, 100, 0))
            assertEquals(30, loadingPercent(state, 100, 100, 0))
        }
        val sending = (0L..100).map { checkNotNull(loadingPercent("uploading", it, 100, 0)) }
        val queued = checkNotNull(loadingPercent("queued", 0, 0, 0))
        val running = (0L..600).map { checkNotNull(loadingPercent("running", 0, 0, it * 1000)) }
        val download = checkNotNull(loadingPercent("downloading", 0, 0, 0))
        val ready = checkNotNull(loadingPercent("ready", 0, 0, 0))
        val values = sending + queued + running + download + ready
        assertTrue(values.zipWithNext().all { (before, after) -> before <= after })
        assertEquals(30, queued)
        assertEquals(30, running.first())
        assertTrue(running[60] in 75..85)
        assertTrue(running[120] in 90..97)
        assertEquals(99, running[240])
        assertEquals(99, running.last())
        assertEquals(99, download)
        assertEquals(100, ready)
        assertTrue(values.dropLast(1).none { it == 100 })
    }

    @Test
    fun troubleNeverShowsProgressEvenWithBytesOrAnOldStart() {
        val item = Item("a", "Gelas", "video", "detail", listOf(100), 0, offset = 80, processingSince = 1000)
        for (state in listOf("failed", "blocked", "server_full", "device_full", "server_error", "unconfigured", "deleting")) {
            assertNull(state, item.copy(state = state).progressAt(180_000))
        }
        assertNull(item.copy(state = "running", deleting = true).progressAt(180_000))
    }

    @Test
    fun anUnknownStartOrClockSetBackUsesZeroElapsedTime() {
        val item = Item("a", "Gelas", "video", "detail", listOf(100), 0, state = "running")
        assertEquals(30, item.progressAt(180_000))
        assertEquals(30, item.copy(processingSince = 180_000).progressAt(120_000))
        assertTrue(checkNotNull(item.copy(processingSince = 120_000).progressAt(180_000)) > 30)
    }

    @Test
    fun runningStartSurvivesStageChangesAndStorageAndClearsOnResend() {
        val legacy = JSONObject("""{"id":"a","name":"Gelas","type":"video","preset":"detail","sizes":[100],"created":1}""")
        assertEquals(0L, Item.from(legacy).processingSince)
        val running = Item.from(legacy).withSyncState("running", 1000).copy(stage = "frames")
        val nextStage = running.withSyncState("running", 8000).copy(stage = "mesh")
        assertEquals(1000L, Item.from(nextStage.json()).processingSince)
        val interrupted = nextStage.withSyncState("waiting_network", 9000).withSyncState("running", 10_000)
        assertEquals(1000L, interrupted.processingSince)
        val resent = interrupted.withSyncState("uploading", 11_000)
        assertEquals(0L, resent.processingSince)
        assertEquals(12_000L, resent.withSyncState("running", 12_000).processingSince)
    }

    @Test
    fun cardsShareThePercentageAndOmitTheStage() {
        val item = Item("a", "Gelas", "video", "detail", listOf(100), 0, state = "uploading", offset = 40)
        assertEquals("Mengirim 12%", cardLine(item, false, item.progressAt(0)))
        assertEquals("Mengirim 0%", cardLine(item.copy(offset = 0), false, 0))
        assertEquals("Mengirim 12%", cardLine(item.copy(state = "waiting_turn"), false, 12))
        assertEquals("Sedang dibuat 82%", cardLine(item.copy(state = "running", stage = "mesh"), false, 82))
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
