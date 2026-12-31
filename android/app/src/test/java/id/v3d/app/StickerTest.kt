package id.v3d.app

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder.LITTLE_ENDIAN

class StickerTest {
    @Test fun buildsAnAnimatedRiffFromLossyAndLosslessImages() {
        val alpha = byteArrayOf(0, 1, 2)
        val lossy = byteArrayOf(3, 4, 5, 6, 7)
        val lossless = byteArrayOf(8, 9)
        val first = still("VP8X" to ByteArray(10), "ALPH" to alpha, "VP8 " to lossy, "EXIF" to byteArrayOf(42))
        val second = still("VP8L" to lossless)
        val bytes = animatedWebp(513, 770, listOf(WebpFrame(first, 83), WebpFrame(second, 384)))
        val riff = chunks(bytes).single()
        assertEquals("RIFF", riff.first)
        assertEquals(bytes.size - 8, riff.second.size)
        assertEquals("WEBP", String(riff.second, 0, 4, Charsets.US_ASCII))
        val webp = chunks(riff.second, 4)
        assertEquals(listOf("VP8X", "ANIM", "ANMF", "ANMF"), webp.map { it.first })
        assertArrayEquals(byteArrayOf(0x12, 0, 0, 0, 0, 2, 0, 1, 3, 0), webp[0].second)
        assertArrayEquals(ByteArray(6), webp[1].second)

        val frame1 = webp[2].second
        val frame2 = webp[3].second
        assertArrayEquals(byteArrayOf(0, 0, 0, 0, 0, 0, 0, 2, 0, 1, 3, 0, 83, 0, 0, 2),
            frame1.copyOf(16))
        assertArrayEquals(byteArrayOf(0, 0, 0, 0, 0, 0, 0, 2, 0, 1, 3, 0, -128, 1, 0, 2),
            frame2.copyOf(16))
        val image1 = chunks(frame1, 16)
        assertEquals(listOf("ALPH", "VP8 "), image1.map { it.first })
        assertArrayEquals(alpha, image1[0].second)
        assertArrayEquals(lossy, image1[1].second)
        val image2 = chunks(frame2, 16).single()
        assertEquals("VP8L", image2.first)
        assertArrayEquals(lossless, image2.second)
    }

    @Test fun rejectsBadFramesAndDurations() {
        val image = still("VP8L" to byteArrayOf(1))
        for (frames in listOf(
            listOf(WebpFrame(image.copyOf(image.size - 1), 83)),
            listOf(WebpFrame(still("ICCP" to byteArrayOf(1)), 83)),
            listOf(WebpFrame(still("ALPH" to byteArrayOf(1), "VP8L" to byteArrayOf(1)), 83)),
            listOf(WebpFrame(image, 7)),
            listOf(WebpFrame(image, 5000), WebpFrame(image, 5001)),
            emptyList()
        )) assertThrows(IllegalArgumentException::class.java) { animatedWebp(512, 512, frames) }
    }

    @Test fun validatesStickerProviderRoutesAndAssetNames() {
        val id = "0c0d86a2-e0a1-41d9-8825-4d75e06aeca9"
        assertEquals(StickerPath.Metadata(null), stickerPath(listOf("metadata")))
        assertEquals(StickerPath.Metadata(id), stickerPath(listOf("metadata", id)))
        assertEquals(StickerPath.Stickers(id), stickerPath(listOf("stickers", id)))
        for (file in stickerFiles + STICKER_TRAY)
            assertEquals(StickerPath.Asset(id, file), stickerPath(listOf("stickers_asset", id, file)))

        for (segment in listOf(".", "..", "", "a/b", "a\\b", "%2e%2e", "a\u0000b", "a".repeat(129))) {
            assertNull(stickerPath(listOf("metadata", segment)))
            assertNull(stickerPath(listOf("stickers", segment)))
            assertNull(stickerPath(listOf("stickers_asset", segment, STICKER_TRAY)))
        }
        for (file in listOf("pack.json", "../tray.png", "/tray.png", "..\\tray.png", "%2e%2e", "TRAY.PNG"))
            assertNull(stickerPath(listOf("stickers_asset", id, file)))
        assertNull(stickerPath(listOf("stickers_asset", id, STICKER_TRAY, "")))
        assertNull(stickerPath(listOf("stickers", id, STICKER_TRAY)))
        assertNull(stickerPath(listOf("other", id)))
    }

    private fun chunks(bytes: ByteArray, start: Int = 0): List<Pair<String, ByteArray>> {
        val buffer = ByteBuffer.wrap(bytes).order(LITTLE_ENDIAN).apply { position(start) }
        return buildList {
            while (buffer.hasRemaining()) {
                val name = ByteArray(4).also { buffer.get(it) }
                val size = buffer.int
                val data = ByteArray(size).also { buffer.get(it) }
                if (size % 2 != 0) assertEquals(0, buffer.get().toInt())
                add(String(name, Charsets.US_ASCII) to data)
            }
            assertEquals(bytes.size, buffer.position())
        }
    }

    private fun still(vararg chunks: Pair<String, ByteArray>): ByteArray {
        val buffer = ByteBuffer.allocate(12 + chunks.sumOf { (_, bytes) -> 8 + bytes.size + bytes.size % 2 })
            .order(LITTLE_ENDIAN)
        buffer.put("RIFF".toByteArray()).putInt(buffer.capacity() - 8).put("WEBP".toByteArray())
        for ((tag, bytes) in chunks) {
            buffer.put(tag.toByteArray()).putInt(bytes.size).put(bytes)
            if (bytes.size % 2 != 0) buffer.put(0)
        }
        return buffer.array()
    }
}
