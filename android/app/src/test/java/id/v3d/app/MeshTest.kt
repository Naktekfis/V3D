package id.v3d.app

import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class MeshTest {
    @Test fun boxClipsAllSixPlanesAcrossTextureSeams() {
        val box = blocks(Cell(0, 0, 0))
        val cut = box.tidied(Tidy(List(3) { .2f }, List(3) { .8f }, 0f, 0f, 1f))
        closedVolume(cut, .6 * .6 * .6)
        assertEquals(0f, cut.positions.axis(1).minOrNull()!!, 0f)
        assertEquals(.6f, cut.positions.axis(1).maxOrNull()!!, 1e-6f)
        for (axis in listOf(0, 2)) {
            val coords = cut.positions.axis(axis)
            assertEquals(0f, coords.minOrNull()!! + coords.maxOrNull()!!, 1e-6f)
        }
    }

    @Test fun sphereHasAnalyticSliceVolume() {
        val cut = sphere().tidied(tidy(1, .5f, .75f))
        closedVolume(cut, PI * (.5 - .125 / 3))
    }

    @Test fun torusCutThroughBothArms() {
        val cut = torus().tidied(tidy(0, .5f))
        closedVolume(cut, PI * PI * 2 * .65 * .65)
    }

    @Test fun torusCutThroughItsHole() {
        val cut = torus().tidied(tidy(1, .5f))
        closedVolume(cut, PI * PI * 2 * .65 * .65)
        val cap = cut.faces.toList().chunked(3).filter { face ->
            face.all { cut.positions[3 * it + 1] == 0f }
        }
        assertTrue(cap.isNotEmpty())
        val area = cap.sumOf { (a, b, c) ->
            val ab = cut.positions.vertex(b) - cut.positions.vertex(a)
            val ac = cut.positions.vertex(c) - cut.positions.vertex(a)
            abs(ab.cross(ac).y) / 2
        }
        val annulus = PI * (2.65 * 2.65 - 1.35 * 1.35)
        assertEquals(annulus, area, annulus * .01)
    }

    @Test fun lShapeUsesConcaveCap() {
        val l = blocks(Cell(0, 0, 0), Cell(1, 0, 0), Cell(0, 0, 1))
        closedVolume(l.tidied(tidy(1, .5f)), 1.5)
        closedVolume(l.tidied(tidy(0, 0f, .5f)), 2.0)
    }

    @Test fun planeContainingExistingEdgesKeepsThoseEdgesWelded() {
        val stacked = blocks(Cell(0, 0, 0), Cell(0, 1, 0))
        closedVolume(stacked.tidied(tidy(1, .5f)), 1.0)
        closedVolume(stacked.tidied(tidy(1, 1f)), 2.0)
    }

    @Test fun planeThroughSaddleVertexCapsTouchingLoops() {
        val points = listOf(
            V(0.0, 1.0, 0.0), V(0.0, -2.0, 0.0),
            V(1.0, 2.0, 0.0), V(0.0, 0.0, 1.0),
            V(-1.0, 2.0, 0.0), V(0.0, 0.0, -1.0),
        )
        val model = builder {
            for (i in 0..3) {
                val a = points[2 + i]
                val b = points[2 + (i + 1) % 4]
                triangle(points[0], b, a)
                triangle(points[1], a, b)
            }
        }
        val cut = model.tidied(tidy(1, .75f))
        closedVolume(cut, 2 * (.75 * 1.0 / 2) / 3)
    }

    @Test fun identityAndGlbRoundTripPreserveMesh() {
        val original = blocks(Cell(0, 0, 0))
        val mesh = original.tidied(tidy(0, 0f))
        val roundTrip = readMesh(mesh.glb())
        assertArrayEquals(original.positions, roundTrip.positions, 0f)
        assertArrayEquals(original.normals, roundTrip.normals, 1e-6f)
        assertArrayEquals(original.uv, roundTrip.uv, 0f)
        assertArrayEquals(original.faces, roundTrip.faces)
        assertArrayEquals(original.jpeg, roundTrip.jpeg)
        val scaled = readMesh(mesh.glb(.0625f, byteArrayOf(8, 9)))
        assertArrayEquals(FloatArray(mesh.positions.size) { mesh.positions[it] / 16 }, scaled.positions, 0f)
        assertArrayEquals(byteArrayOf(8, 9), scaled.jpeg)
        val large = sphere(128, 96)
        assertTrue(large.positions.size / 3 > 65536)
        assertArrayEquals(large.faces, readMesh(large.glb()).faces)
    }

    @Test fun tiltedBoxRemainsClosed() {
        val box = blocks(Cell(0, 0, 0))
        val tilted = box.tidied(tidy(0, 0f).copy(tiltX = 29f, tiltZ = -17f))
        closedVolume(tilted, 1.0)
        assertEquals(0f, tilted.positions.axis(1).minOrNull()!!, 0f)
    }

    @Test fun stlUsesMillimetresAndZUpAndAddsAFlatBase() {
        val boxStl = stlTriangles(blocks(Cell(0, 0, 0)).stl(23f))
        assertEquals(12, boxStl.size)
        assertEquals(23.0 * 23.0 * 23.0, closedVolume(boxStl), 1e-6)
        val triangles = stlTriangles(sphere().stl(80f))
        assertTrue(triangles.any { t -> t.all { it.z == 0.0 } })
        assertEquals(0.0, triangles.flatten().minOf { it.z }, 0.0)
        assertEquals(80.0, triangles.flatten().maxOf { it.z }, 0.0)
        val radius = 80 / 1.99
        val removed = .01 * radius
        val expected = 4 * PI * radius * radius * radius / 3 - PI * removed * removed * (radius - removed / 3)
        assertEquals(expected, closedVolume(triangles), expected * .01)
    }

    @Test fun stlRepairsOpenBaseBeforeScaling() {
        val box = blocks(Cell(0, 0, 0))
        val open = box.faces.toList().chunked(3).filterNot { face ->
            face.all { box.positions[3 * it + 1] == 0f }
        }.flatten().toIntArray()
        val model = Mesh(box.positions, box.normals, box.uv, open, box.jpeg)
        val triangles = stlTriangles(model.stl(35f))
        assertEquals(35.0 * 35.0 * 35.0, closedVolume(triangles), 1e-6)
    }

    private fun tidy(axis: Int, low: Float, high: Float = 1f) =
        Tidy(List(3) { if (it == axis) low else 0f }, List(3) { if (it == axis) high else 1f }, 0f, 0f, 1f)

    private fun FloatArray.axis(axis: Int) = indices.filter { it % 3 == axis }.map { this[it] }
    private fun FloatArray.vertex(i: Int) = V(this[3 * i].toDouble(), this[3 * i + 1].toDouble(), this[3 * i + 2].toDouble())

    private fun closedVolume(mesh: Mesh, expected: Double) {
        val triangles = mesh.faces.toList().chunked(3).map { face ->
            face.map { mesh.positions.vertex(it) }
        }
        assertEquals(expected, closedVolume(triangles), expected * .01)
    }

    private fun closedVolume(triangles: List<List<V>>): Double {
        val ids = HashMap<V, Int>()
        val edges = HashMap<Pair<Int, Int>, IntArray>()
        var volume = 0.0
        for ((a, b, c) in triangles) {
            val area = (b - a).cross(c - a)
            assertTrue("Degenerate triangle", area.dot(area) > 0)
            volume += a.dot(b.cross(c)) / 6
            val face = listOf(a, b, c).map { p ->
                val canonical = V(p.x + 0.0, p.y + 0.0, p.z + 0.0)
                ids.getOrPut(canonical) { ids.size }
            }
            for (i in 0..2) {
                val from = face[i]
                val to = face[(i + 1) % 3]
                val edge = minOf(from, to) to maxOf(from, to)
                edges.getOrPut(edge) { IntArray(2) }[if (from < to) 0 else 1]++
            }
        }
        assertTrue("Inconsistent edges: ${edges.count { (_, n) -> n[0] != 1 || n[1] != 1 }}",
            edges.values.all { it[0] == 1 && it[1] == 1 })
        assertTrue("Inward winding", volume > 0)
        return volume
    }

    private fun stlTriangles(bytes: ByteArray): List<List<V>> {
        val input = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        input.position(80)
        val count = input.int
        assertEquals(84 + count * 50, bytes.size)
        fun read() = V(input.float.toDouble(), input.float.toDouble(), input.float.toDouble())
        return List(count) {
            val normal = read()
            val triangle = List(3) { read() }
            val (a, b, c) = triangle
            assertTrue((b - a).cross(c - a).dot(normal) > 0)
            input.short
            triangle
        }
    }

    private data class V(val x: Double, val y: Double, val z: Double) {
        operator fun plus(b: V) = V(x + b.x, y + b.y, z + b.z)
        operator fun minus(b: V) = V(x - b.x, y - b.y, z - b.z)
        fun dot(b: V) = x * b.x + y * b.y + z * b.z
        fun cross(b: V) = V(y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x)
    }

    private class Builder {
        private val points = ArrayList<V>()
        private val normals = ArrayList<V>()
        fun triangle(a: V, b: V, c: V) {
            val n = (b - a).cross(c - a)
            val length = kotlin.math.sqrt(n.dot(n))
            points.addAll(listOf(a, b, c))
            repeat(3) { normals.add(V(n.x / length, n.y / length, n.z / length)) }
        }

        fun quad(a: V, b: V, c: V, d: V) {
            triangle(a, b, c)
            triangle(a, c, d)
        }

        fun mesh(): Mesh {
            fun flatten(list: List<V>) = list.flatMap { listOf(it.x.toFloat(), it.y.toFloat(), it.z.toFloat()) }.toFloatArray()
            val midX = (points.minOf { it.x } + points.maxOf { it.x }) / 2
            val base = points.minOf { it.y }
            val midZ = (points.minOf { it.z } + points.maxOf { it.z }) / 2
            val offset = V(midX, base, midZ)
            return Mesh(flatten(points.map { it - offset }), flatten(normals),
                FloatArray(points.size * 2) { (it % 6) / 5f },
                IntArray(points.size) { it }, byteArrayOf(-1, -40, -1, -39))
        }
    }

    private fun builder(fill: Builder.() -> Unit) = Builder().apply(fill).mesh()
    private data class Cell(val x: Int, val y: Int, val z: Int)

    private fun blocks(vararg cells: Cell) = builder {
        val axes = listOf(V(1.0, 0.0, 0.0), V(0.0, 1.0, 0.0), V(0.0, 0.0, 1.0))
        val present = cells.toSet()
        for (cell in cells) for (axis in 0..2) {
            val p = V(cell.x.toDouble(), cell.y.toDouble(), cell.z.toDouble())
            val d = axes[axis]
            val u = axes[(axis + 1) % 3]
            val v = axes[(axis + 2) % 3]
            fun has(q: V) = Cell(q.x.toInt(), q.y.toInt(), q.z.toInt()) in present
            if (!has(p + d)) quad(p + d, p + d + u, p + d + u + v, p + d + v)
            if (!has(p - d)) quad(p, p + v, p + u + v, p + u)
        }
    }

    private fun sphere(sides: Int = 96, bands: Int = 60) = builder {
        val points = List(bands + 1) { i ->
            List(sides) { j ->
                val theta = 2 * PI * j / sides
                val latitude = PI * i / bands - PI / 2
                when (i) {
                    0 -> V(0.0, -1.0, 0.0)
                    bands -> V(0.0, 1.0, 0.0)
                    else -> V(cos(latitude) * cos(theta), sin(latitude), cos(latitude) * sin(theta))
                }
            }
        }
        for (i in 0 until bands) for (j in 0 until sides) {
            val next = (j + 1) % sides
            if (i < bands - 1) triangle(points[i][j], points[i + 1][j], points[i + 1][next])
            if (i > 0) triangle(points[i][j], points[i + 1][next], points[i][next])
        }
    }

    private fun torus(sides: Int = 96, bands: Int = 56) = builder {
        val points = List(bands) { i ->
            List(sides) { j ->
                val theta = 2 * PI * j / sides
                val phi = 2 * PI * i / bands
                val radius = 2 + .65 * cos(phi)
                V(radius * cos(theta), .65 * sin(phi), radius * sin(theta))
            }
        }
        for (i in 0 until bands) for (j in 0 until sides) {
            val u = (i + 1) % bands
            val v = (j + 1) % sides
            quad(points[i][j], points[u][j], points[u][v], points[i][v])
        }
    }
}
