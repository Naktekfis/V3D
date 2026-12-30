package id.vt3d.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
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
}
