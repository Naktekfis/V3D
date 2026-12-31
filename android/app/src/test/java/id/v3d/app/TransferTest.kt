package id.v3d.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.json.JSONObject
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder
import javax.net.ssl.SSLHandshakeException

class TransferTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

    @Test
    fun nextUploadIsTheOldestWaitingTurn() {
        val oldest = uploadItem("oldest", 10, "waiting_turn")
        val items = listOf(
            uploadItem("newer", 20, "waiting_turn"),
            uploadItem("blocked", 1, "blocked"),
            uploadItem("server-full", 2, "server_full"),
            uploadItem("device-full", 3, "device_full"),
            uploadItem("offline", 4, "waiting_network"),
            uploadItem("deleting", 5, "waiting_turn").copy(deleting = true),
            uploadItem("released", 6, "waiting_turn"),
            oldest
        )
        assertEquals(oldest, nextUpload(items, "released"))
        assertNull(nextUpload(items.drop(1).dropLast(1), "released"))
        assertNull(nextUpload(emptyList(), "released"))
    }

    @Test
    fun uploadSlotIsReleasedAndWakesTheNextItemAfterAnException() {
        val slot = UploadSlot()
        var released = 0
        assertThrows(IOException::class.java) {
            slot.tryRun({ released++ }) {
                assertFalse(slot.tryRun({ error("A busy slot cannot release") }) {
                    error("A busy slot cannot send")
                })
                throw IOException("Upload failed")
            }
        }
        assertEquals(1, released)
        assertTrue(slot.tryRun({ released++ }) {})
        assertEquals(2, released)
    }

    private fun uploadItem(id: String, created: Long, state: String) =
        Item(id, "Gelas", "video", "detail", listOf(100), created, state = state)

    @Test
    fun resumeAllowsChunkBoundariesAndFinalOffset() {
        val chunk = 4L * 1024 * 1024
        val total = chunk + 23
        assertEquals(0L, checkedOffset(0, total))
        assertEquals(chunk, checkedOffset(chunk, total))
        assertEquals(total, checkedOffset(total, total))
        for (invalid in listOf(-1, 1, chunk + 1, total + 1)) {
            assertThrows(InvalidResponse::class.java) { checkedOffset(invalid, total) }
        }
    }

    @Test
    fun chunkCrossesPhotoBoundariesInOriginalOrder() {
        val files = listOf("abcd", "e", "fghi").mapIndexed { index, value ->
            temporaryFolder.newFile("photo-$index").apply { writeText(value) }
        }
        val sizes = files.map { it.length() }
        assertArrayEquals("cdefg".toByteArray(), readChunk(files, sizes, 2, 5))
        assertArrayEquals("hi".toByteArray(), readChunk(files, sizes, 7, 2))
        assertThrows(IOException::class.java) { readChunk(files, sizes, 7, 3) }
    }

    @Test
    fun modelHeaderReportsMismatchedFileLength() {
        val model = temporaryFolder.newFile("model.glb")
        model.writeBytes(ByteBuffer.allocate(20).order(ByteOrder.LITTLE_ENDIAN)
            .putInt(0x46546c67).putInt(2).putInt(20).array())
        assertTrue(hasGlbHeader(model))
        model.appendBytes(byteArrayOf(0))
        assertFalse(hasGlbHeader(model))
    }

    @Test
    fun settingsRequireHttpsAndAcceptFormattedFingerprints() {
        val pin = List(32) { "AA" }.joinToString(":")
        val settings = Settings("https://10.0.2.2:8443/", "https://example.net:8443", "test-token", pin, false)
        assertEquals("AA".repeat(32), settings.normalizedPin)
        assertTrue(settings.valid)
        assertFalse(settings.copy(lan = "", token = "", fingerprint = "").valid)
        assertFalse(settings.copy(lan = "http://10.0.2.2").valid)
        assertFalse(settings.copy(vpn = "https://example.net/v1").valid)
        assertFalse(settings.copy(token = "test token").valid)
        assertFalse(settings.copy(fingerprint = pin.dropLast(1)).valid)
    }

    @Test
    fun chunkDigestUsesLowercaseSha256Hex() {
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            sha256("abc".toByteArray()))
    }

    @Test
    fun choosesFirstBetterAndFinishedRevisions() {
        val waiting = uploadItem("recording", 10, "waiting")
        val ready = waiting.copy(state = "ready", modelBytes = 200, revision = 1, refining = true)
        val tidied = ready.copy(tidy = originalTidy.copy(light = 1.2f), tidyFile = "tidied.glb")
        assertEquals(RevisionDecision.FIRST, revisionDecision(waiting, 1, true))
        assertEquals(RevisionDecision.WAIT, revisionDecision(ready, 1, true))
        assertEquals(RevisionDecision.REPLACE, revisionDecision(ready, 2, false))
        assertEquals(RevisionDecision.KEEP_TIDIED, revisionDecision(tidied, 2, false))
        assertEquals(RevisionDecision.STOP, revisionDecision(ready, 1, false))
        val pending = ModelResult(2, 300, JSONObject().put("glb_bytes", 300), "better.glb")
        assertEquals(RevisionDecision.STOP, revisionDecision(tidied.copy(better = pending), 2, false))
        assertEquals(RevisionDecision.FIRST, revisionDecision(waiting, null, false))
        assertEquals(RevisionDecision.STOP, revisionDecision(ready, null, false))
    }

    @Test
    fun loadsBeta5ItemAndKeepsItsPresetAndModel() {
        val old = JSONObject("""
            {"id":"be098cac-39ca-4293-ac12-beff3fefeb02","name":"Gelas","type":"video",
             "preset":"preview","sizes":[1234],"created":8,"remoteId":"old-job","remoteStarted":true,
             "state":"ready","modelBytes":456,"metrics":{"glb_bytes":456},"look":1}
        """.trimIndent())
        val item = Item.from(old)
        assertEquals("preview", item.preset)
        assertEquals("old-job", item.remoteId)
        assertEquals(456L, item.modelBytes)
        assertEquals("", item.displayedFile)
        assertEquals(0, item.revision)
        assertFalse(item.progressive)
        assertFalse(item.refining)
        assertFalse(item.needsSync)
        assertNull(item.tidy)
        assertNull(item.better)
        assertEquals(456, Item.from(item.json()).metrics.getInt("glb_bytes"))

        val first = item.copy(revision = 1, refining = true, modelFile = "first.glb")
        val newer = ModelResult(2, 789, JSONObject().put("glb_bytes", 789), "better.glb")
        val edits = originalTidy.copy(tiltX = -7f, light = 1.25f)
        val saved = Item.from(first.copy(tidy = edits, tidyFile = "tidy.glb", hasLink = true, better = newer,
            tidiedSize = listOf(6f, 7f, 8f)).json())
        assertTrue(saved.needsSync)
        assertTrue(saved.hasLink)
        assertEquals(edits, saved.tidy)
        assertEquals("tidy.glb", saved.displayedFile)
        assertEquals("first.glb", saved.modelFile)
        assertEquals("better.glb", saved.better?.file)
        assertEquals(2, saved.latestRevision)
        assertEquals(456, saved.metrics.getInt("glb_bytes"))
        assertEquals(789, saved.withResult(checkNotNull(saved.better)).metrics.getInt("glb_bytes"))
    }

    @Test
    fun publicLinkKeepsOnlyHttpsHostAndValidatedPath() {
        val path = "/s/a123456789_abc-D"
        val vpn = "https://vpn.example.test:8443/"
        assertEquals("https://vpn.example.test$path", publicAddress(vpn, path))
        assertNull(publicAddress("http://vpn.example.test", path))
        assertNull(publicAddress("https://user@vpn.example.test", path))
        assertNull(publicAddress("https://vpn.example.test/nested", path))
        assertNull(publicAddress("", path))
        for (bad in listOf("/s/short", "/s/${"a".repeat(129)}", "$path/model.glb", "$path?x=y",
            "$path#fragment", "${path}%2F", "//elsewhere.test$path", "https://elsewhere.test$path")) {
            assertNull(publicAddress(vpn, bad))
        }
        assertEquals("https://vpn.example.test/s/${"a".repeat(128)}", publicAddress(vpn, "/s/${"a".repeat(128)}"))
    }

    @Test
    fun printHeightAcceptsCentimetresWithEitherSeparator() {
        assertEquals(125f, printHeightMm("12,5"))
        assertEquals(125f, printHeightMm(" 12.5 "))
        assertEquals(10f, printHeightMm("1"))
        assertEquals(500f, printHeightMm("50"))
        for (bad in listOf("", "0.99", "50,01", "1,2.3", "1e1", "NaN", "-1", "10 cm", "10,")) {
            assertNull(printHeightMm(bad))
        }
    }

    @Test
    fun trimmingUsesTheAxesOfTheFrontView() {
        val edges = mapOf(CutSide.LEFT to 0, CutSide.BOTTOM to 1, CutSide.BACK to 2)
        for ((side, axis) in edges) {
            val cut = side.apply(originalTidy, 0.25f)
            assertEquals(List(3) { if (it == axis) 0.25f else 0f }, cut.low)
            assertEquals(originalTidy.high, cut.high)
        }
        val opposite = mapOf(CutSide.RIGHT to 0, CutSide.TOP to 1, CutSide.FRONT to 2)
        for ((side, axis) in opposite) {
            val cut = side.apply(originalTidy, 0.25f)
            assertEquals(List(3) { if (it == axis) 0.75f else 1f }, cut.high)
            assertEquals(originalTidy.low, cut.low)
        }
    }

    private fun preferences(values: Map<String, Any>) = java.lang.reflect.Proxy.newProxyInstance(javaClass.classLoader,
        arrayOf(android.content.SharedPreferences::class.java)) { _, _, given -> values[given[0]] ?: given[1] }
        as android.content.SharedPreferences

    // Plain comparisons, so a failure never prints what is in local.properties.
    @Test
    fun oldSavedAddressesAreIgnoredButTheTokenStays() {
        val old = Settings.from(preferences(mapOf("lan" to "https://old:1", "vpn" to "https://old:2",
            "fingerprint" to "old", "token" to " saved ", "mobile" to true)))
        assertTrue(old.lan == BuildConfig.SERVER_URL.trim())
        assertTrue(old.vpn == BuildConfig.VPN_URL.trim())
        assertTrue(old.fingerprint == BuildConfig.CERT_SHA256.trim())
        assertTrue(old.token == "saved")
        assertTrue(old.mobile)
        for (values in listOf(emptyMap(), mapOf("token" to " "))) {
            val settings = Settings.from(preferences(values))
            assertTrue(settings.token == BuildConfig.PHONE_TOKEN.trim())
            assertFalse(settings.mobile)
        }
    }

    @Test
    fun aCutHandshakeIsNotARefusal() {
        assertFalse(untrusted(SSLHandshakeException("connection closed")))
        assertTrue(untrusted(SSLHandshakeException("chain").apply { initCause(PinRejected()) }))
    }

    @Test
    fun pruningKeepsEveryModelStillInUse() {
        val old = Item("old", "Lama", "video", "detail", listOf(1L), state = "ready", modelBytes = 1)
        val tidied = Item("new", "Baru", "video", "detail", listOf(1L), state = "ready", modelBytes = 1,
            modelFile = "new-r1-a.glb", tidyFile = "new-tidy-b.glb",
            better = ModelResult(2, 1, JSONObject(), "new-r2-c.glb"))
        val names = listOf("old.glb", "new-r1-a.glb", "new-tidy-b.glb", "new-r2-c.glb", "new-r1-z.glb", "new.part", "other.glb")
        assertEquals(listOf("new-r1-z.glb"), staleModels(listOf(old, tidied), names))
    }
}
