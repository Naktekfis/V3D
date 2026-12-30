package id.abadi3d.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.IOException
import java.nio.ByteBuffer
import java.nio.ByteOrder

class TransferTest {
    @get:Rule
    val temporaryFolder = TemporaryFolder()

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
        assertNull(settings.validate())
        assertNotNull(settings.copy(lan = "", token = "", fingerprint = "").validate())
        assertNotNull(settings.copy(lan = "http://10.0.2.2").validate())
        assertNotNull(settings.copy(vpn = "https://example.net/v1").validate())
        assertNotNull(settings.copy(token = "test token").validate())
        assertNotNull(settings.copy(fingerprint = pin.dropLast(1)).validate())
    }

    @Test
    fun chunkDigestUsesLowercaseSha256Hex() {
        assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
            sha256("abc".toByteArray()))
    }
}
