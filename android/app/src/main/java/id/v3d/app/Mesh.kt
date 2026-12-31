package id.v3d.app

import java.nio.ByteBuffer
import java.nio.ByteOrder
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

internal class Mesh(
    val positions: FloatArray,
    val normals: FloatArray,
    val uv: FloatArray,
    val faces: IntArray,
    val jpeg: ByteArray,
)

internal data class Tidy(
    val low: List<Float>,
    val high: List<Float>,
    val tiltX: Float,
    val tiltZ: Float,
    val light: Float,
)

private fun little(bytes: ByteArray) = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
private fun buffer(size: Int) = little(ByteArray(size))
private fun aligned(size: Int) = (size + 3) and -4

internal fun readMesh(glb: ByteArray): Mesh {
    val input = little(glb)
    require(input.int == 0x46546c67 && input.int == 2 && input.int == glb.size)
    val jsonSize = input.int
    require(input.int == 0x4e4f534a && jsonSize in 4..input.remaining() - 8 && jsonSize % 4 == 0)
    val doc = JSONObject(String(glb, input.position(), jsonSize, Charsets.UTF_8))
    input.position(input.position() + jsonSize)
    val binSize = input.int
    require(input.int == 0x004e4942 && binSize == input.remaining())
    val binStart = input.position()
    val views = doc.getJSONArray("bufferViews")
    val accessors = doc.getJSONArray("accessors")
    val primitive = doc.getJSONArray("meshes").getJSONObject(0)
        .getJSONArray("primitives").getJSONObject(0)
    require(primitive.getInt("mode") == 4)
    val attrs = primitive.getJSONObject("attributes")

    fun view(index: Int): ByteBuffer {
        val item = views.getJSONObject(index)
        val offset = item.optInt("byteOffset")
        val size = item.getInt("byteLength")
        require(item.getInt("buffer") == 0 && offset >= 0 && size in 1..binSize - offset)
        return ByteBuffer.wrap(glb, binStart + offset, size).slice().order(ByteOrder.LITTLE_ENDIAN)
    }

    fun floats(name: String, width: Int): FloatArray {
        val item = accessors.getJSONObject(attrs.getInt(name))
        val bytes = view(item.getInt("bufferView"))
        require(item.getInt("componentType") == 5126 && item.getString("type") == "VEC$width")
        require(bytes.remaining() % (width * 4) == 0 && item.getInt("count") == bytes.remaining() / (width * 4))
        return FloatArray(bytes.remaining() / 4).also { bytes.asFloatBuffer().get(it) }
    }

    val positions = floats("POSITION", 3)
    val normals = floats("NORMAL", 3)
    val uv = floats("TEXCOORD_0", 2)
    val indices = accessors.getJSONObject(primitive.getInt("indices"))
    val bytes = view(indices.getInt("bufferView"))
    val width = when (indices.getInt("componentType")) {
        5123 -> 2
        5125 -> 4
        else -> error("Unsupported GLB index type")
    }
    require(bytes.remaining() % (width * 3) == 0 && indices.getInt("count") == bytes.remaining() / width)
    val faces = IntArray(bytes.remaining() / width) {
        if (width == 2) bytes.short.toInt() and 65535 else bytes.int
    }
    require(positions.size == normals.size && positions.size / 3 == uv.size / 2)
    require(faces.all { it in 0 until positions.size / 3 })
    val image = doc.getJSONArray("images").getJSONObject(0)
    require(image.getString("mimeType") == "image/jpeg")
    val atlas = view(image.getInt("bufferView"))
    return Mesh(positions, normals, uv, faces, ByteArray(atlas.remaining()).also { atlas.get(it) })
}

internal fun Mesh.glb(scale: Float = 1f, jpeg: ByteArray = this.jpeg): ByteArray {
    require(scale.isFinite() && scale > 0f)
    val scaled = FloatArray(positions.size) { positions[it] * scale }
    val bounds = bounds(scaled.size / 3) { scaled.point(it) }
    val unitNormals = FloatArray(normals.size)
    for (i in normals.indices step 3) {
        val n = normals.point(i / 3).unit()
        unitNormals[i] = n.x.toFloat()
        unitNormals[i + 1] = n.y.toFloat()
        unitNormals[i + 2] = n.z.toFloat()
    }

    val narrow = positions.size / 3 <= 65536
    val blocks = intArrayOf(scaled.size * 4, normals.size * 4, uv.size * 4, faces.size * if (narrow) 2 else 4, jpeg.size)
    val kinds = intArrayOf(5126, 5126, 5126, if (narrow) 5123 else 5125)
    val shapes = arrayOf("VEC3", "VEC3", "VEC2", "SCALAR")
    val counts = intArrayOf(scaled.size / 3, normals.size / 3, uv.size / 2, faces.size)
    val views = JSONArray()
    val accessors = JSONArray()
    var end = 0
    for (i in blocks.indices) {
        val view = JSONObject().put("buffer", 0).put("byteOffset", end).put("byteLength", blocks[i])
        if (i < kinds.size) {
            view.put("target", if (i == 3) 34963 else 34962)
            val accessor = JSONObject().put("bufferView", i).put("componentType", kinds[i])
                .put("type", shapes[i]).put("count", counts[i])
            if (i == 0) accessor.put("min", bounds.low.json()).put("max", bounds.high.json())
            accessors.put(accessor)
        }
        views.put(view)
        end += if (i == blocks.lastIndex) blocks[i] else aligned(blocks[i])
    }

    val doc = JSONObject(
        """{
            "asset":{"version":"2.0","generator":"v3d"},
            "scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],
            "meshes":[{"primitives":[{"mode":4,"attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2},
                "indices":3,"material":0}]}],
            "materials":[{"doubleSided":true,"pbrMetallicRoughness":{
                "baseColorTexture":{"index":0},"metallicFactor":0,"roughnessFactor":1}}],
            "textures":[{"source":0,"sampler":0}],
            "samplers":[{"magFilter":9729,"minFilter":9729,"wrapS":33071,"wrapT":33071}],
            "images":[{"bufferView":4,"mimeType":"image/jpeg"}]
        }"""
    ).put("buffers", JSONArray().put(JSONObject().put("byteLength", end)))
        .put("bufferViews", views).put("accessors", accessors)

    val json = doc.toString().toByteArray(Charsets.UTF_8)
    val output = buffer(28 + aligned(json.size) + aligned(end))
    output.putInt(0x46546c67).putInt(2).putInt(output.capacity())
    output.putInt(aligned(json.size)).putInt(0x4e4f534a).put(json)
    repeat(aligned(json.size) - json.size) { output.put(32) }
    output.putInt(aligned(end)).putInt(0x004e4942)
    for (value in scaled) output.putFloat(value)
    for (value in unitNormals) output.putFloat(value)
    for (value in uv) output.putFloat(value)
    for (value in faces) {
        if (narrow) output.putShort(value.toShort()) else output.putInt(value)
    }
    repeat(aligned(blocks[3]) - blocks[3]) { output.put(0) }
    output.put(jpeg)
    return output.array()
}

private data class Point(val x: Double, val y: Double, val z: Double) : Comparable<Point> {
    operator fun get(axis: Int) = when (axis) { 0 -> x; 1 -> y; else -> z }
    operator fun plus(p: Point) = Point(x + p.x, y + p.y, z + p.z)
    operator fun minus(p: Point) = Point(x - p.x, y - p.y, z - p.z)
    operator fun times(s: Double) = Point(x * s, y * s, z * s)
    fun dot(p: Point) = x * p.x + y * p.y + z * p.z
    fun cross(p: Point) = Point(y * p.z - z * p.y, z * p.x - x * p.z, x * p.y - y * p.x)
    fun unit(): Point {
        val length = sqrt(dot(this))
        return if (length > 0 && length.isFinite()) this * (1 / length) else Point(0.0, 1.0, 0.0)
    }
    fun on(axis: Int, value: Double) = when (axis) {
        0 -> copy(x = value)
        1 -> copy(y = value)
        else -> copy(z = value)
    }
    fun put(output: ByteBuffer) {
        output.putFloat(x.toFloat()).putFloat(y.toFloat()).putFloat(z.toFloat())
    }
    fun json() = JSONArray().put(x).put(y).put(z)
    override fun compareTo(other: Point): Int {
        val first = x.compareTo(other.x)
        if (first != 0) return first
        val second = y.compareTo(other.y)
        return if (second != 0) second else z.compareTo(other.z)
    }
}

private fun Float.canonical() = if (this == 0f) 0.0 else toDouble()
private fun FloatArray.point(i: Int) = Point(this[3 * i].canonical(), this[3 * i + 1].canonical(), this[3 * i + 2].canonical())
private fun Point.floatPoint() = Point(x.toFloat().canonical(), y.toFloat().canonical(), z.toFloat().canonical())
private data class Bounds(val low: Point, val high: Point) {
    val span get() = high - low
    val centre get() = (low + high) * 0.5
}

private inline fun bounds(count: Int, point: (Int) -> Point): Bounds {
    var minX = Double.POSITIVE_INFINITY
    var minY = minX
    var minZ = minX
    var maxX = Double.NEGATIVE_INFINITY
    var maxY = maxX
    var maxZ = maxX
    repeat(count) {
        val p = point(it)
        minX = minOf(minX, p.x)
        minY = minOf(minY, p.y)
        minZ = minOf(minZ, p.z)
        maxX = maxOf(maxX, p.x)
        maxY = maxOf(maxY, p.y)
        maxZ = maxOf(maxZ, p.z)
    }
    return Bounds(Point(minX, minY, minZ), Point(maxX, maxY, maxZ))
}

private data class Corner(val p: Point, val n: Point, val u: Float, val v: Float)
private data class Triangle(val a: Corner, val b: Corner, val c: Corner) {
    fun normal() = (b.p - a.p).cross(c.p - a.p)
    fun flipped() = Triangle(a, c, b)
}
private inline fun Triangle.edges(visit: (Corner, Corner) -> Unit) {
    visit(a, b)
    visit(b, c)
    visit(c, a)
}

private fun Mesh.triangles(transform: (Point) -> Point, direction: (Point) -> Point): List<Triangle> {
    val vertices = Array(positions.size / 3) {
        Corner(transform(positions.point(it)), direction(normals.point(it)), uv[2 * it], uv[2 * it + 1])
    }
    return buildList(faces.size / 3) {
        for (i in faces.indices step 3) {
            val t = Triangle(vertices[faces[i]], vertices[faces[i + 1]], vertices[faces[i + 2]])
            if (t.normal().let { it.dot(it) > 0 }) add(t)
        }
    }
}

private fun List<Triangle>.bounds() = bounds(size * 3) {
    val triangle = this[it / 3]
    when (it % 3) { 0 -> triangle.a.p; 1 -> triangle.b.p; else -> triangle.c.p }
}

internal fun Mesh.tidied(tidy: Tidy): Mesh {
    val cutting = (0..2).any { tidy.low[it] > 0 || tidy.high[it] < 1 }
    if (!cutting && tidy.tiltX == 0f && tidy.tiltZ == 0f) return this
    val centre = bounds(positions.size / 3, positions::point).centre
    val x = Math.toRadians(tidy.tiltX.toDouble())
    val z = Math.toRadians(tidy.tiltZ.toDouble())
    val cosX = cos(x)
    val sinX = sin(x)
    val cosZ = cos(z)
    val sinZ = sin(z)
    fun rotate(p: Point): Point {
        val y = p.y * cosX - p.z * sinX
        return Point(p.x * cosZ - y * sinZ, p.x * sinZ + y * cosZ, p.y * sinX + p.z * cosX)
    }

    var result = triangles({ rotate(it - centre) }, ::rotate)
    if (result.isEmpty()) return this
    if (cutting) result = result.sealOpenings()
    val limits = result.bounds()
    for (axis in 0..2) {
        val span = limits.span[axis]
        if (span <= 0) continue
        val low = tidy.low[axis].coerceIn(0f, 1f)
        val high = tidy.high[axis].coerceIn(0f, 1f)
        if (low >= high) continue
        if (low > 0f) result = result.clip(axis, limits.low[axis] + span * low, 1, span) ?: result
        if (high < 1f) result = result.clip(axis, limits.low[axis] + span * high, -1, span) ?: result
    }
    val bounds = result.bounds()
    val origin = bounds.centre.copy(y = bounds.low.y)
    val vertices = LinkedHashMap<Corner, Int>()
    val rounded = HashMap<Point, Point>()
    val indices = IntArray(result.size * 3)
    var used = 0
    fun recenter(corner: Corner): Corner =
        corner.copy(p = rounded.getOrPut(corner.p) { (corner.p - origin).floatPoint() })
    fun index(corner: Corner) = vertices.getOrPut(corner) { vertices.size }
    for (triangle in result) {
        val a = recenter(triangle.a)
        val b = recenter(triangle.b)
        val c = recenter(triangle.c)
        // A sliver at the intersection of two cuts can collapse in GLB's float coordinates.
        val normal = (b.p - a.p).cross(c.p - a.p)
        if (normal.dot(normal) == 0.0) continue
        indices[used++] = index(a)
        indices[used++] = index(b)
        indices[used++] = index(c)
    }
    if (used == 0) return this
    val p = FloatArray(vertices.size * 3)
    val n = FloatArray(vertices.size * 3)
    val uv = FloatArray(vertices.size * 2)
    for ((corner, i) in vertices) {
        p[3 * i] = corner.p.x.toFloat()
        p[3 * i + 1] = corner.p.y.toFloat()
        p[3 * i + 2] = corner.p.z.toFloat()
        corner.n.unit().let {
            n[3 * i] = it.x.toFloat()
            n[3 * i + 1] = it.y.toFloat()
            n[3 * i + 2] = it.z.toFloat()
        }
        uv[2 * i] = corner.u
        uv[2 * i + 1] = corner.v
    }
    return Mesh(p, n, uv, indices.copyOf(used), jpeg)
}

internal fun Mesh.stl(height: Float): ByteArray {
    require(height.isFinite() && height > 0f)
    var triangles = triangles({ it }, { it })
    require(triangles.isNotEmpty())
    triangles = triangles.sealOpenings()
    if (triangles.sumOf { it.a.p.dot(it.b.p.cross(it.c.p)) } < 0) triangles = triangles.map(Triangle::flipped)
    val original = triangles.bounds()
    val base = original.low.y
    val span = original.span.y
    require(span > 0)
    val flat = triangles.any { t ->
        t.a.p.y == base && t.b.p.y == base && t.c.p.y == base && t.normal().y < 0
    }
    if (!flat) triangles = triangles.clip(1, base + span * 0.005, 1, span) ?: triangles
    val limits = triangles.bounds()
    val scale = height.toDouble() / limits.span.y
    val centre = limits.centre
    fun printPoint(p: Point) = Point(p.x - centre.x, centre.z - p.z, p.y - limits.low.y).times(scale).floatPoint()
    val output = buffer(84 + triangles.size * 50)
    output.position(84)
    var count = 0
    for (t in triangles) {
        val a = printPoint(t.a.p)
        val b = printPoint(t.b.p)
        val c = printPoint(t.c.p)
        val n = (b - a).cross(c - a)
        if (n.dot(n) == 0.0) continue
        n.unit().put(output)
        a.put(output)
        b.put(output)
        c.put(output)
        output.putShort(0)
        count++
    }
    output.putInt(80, count)
    return output.array().copyOf(84 + count * 50)
}

private data class Edge(val a: Point, val b: Point) {
    fun reverse() = Edge(b, a)
    companion object {
        fun ordered(a: Point, b: Point) = if (a <= b) Edge(a, b) else Edge(b, a)
    }
}

private fun List<Triangle>.clip(axis: Int, at: Double, side: Int, span: Double): List<Triangle>? {
    val epsilon = span * 1e-8
    val intersections = HashMap<Edge, Point>()
    val output = ArrayList<Triangle>(size)
    fun snap(c: Corner): Corner {
        val distance = abs(c.p[axis] - at)
        return if (distance > 0 && distance <= epsilon) c.copy(p = c.p.on(axis, at)) else c
    }
    fun cross(a: Corner, b: Corner): Corner {
        val edge = Edge.ordered(a.p, b.p)
        val point = intersections.getOrPut(edge) {
            val t = (at - edge.a[axis]) / (edge.b[axis] - edge.a[axis])
            (edge.a + (edge.b - edge.a) * t).on(axis, at)
        }
        val t = (at - a.p[axis]) / (b.p[axis] - a.p[axis])
        return Corner(point, (a.n + (b.n - a.n) * t).unit(),
            (a.u + (b.u - a.u) * t).toFloat(), (a.v + (b.v - a.v) * t).toFloat())
    }

    val polygon = ArrayList<Corner>(4)
    for (triangle in this) {
        val a = snap(triangle.a)
        val b = snap(triangle.b)
        val c = snap(triangle.c)
        val da = (a.p[axis] - at) * side
        val db = (b.p[axis] - at) * side
        val dc = (c.p[axis] - at) * side
        if (da >= 0 && db >= 0 && dc >= 0) {
            val kept = if (a === triangle.a && b === triangle.b && c === triangle.c) triangle else Triangle(a, b, c)
            val n = kept.normal()
            if (n.dot(n) > 0 && (da > 0 || db > 0 || dc > 0 || n[axis] * side < 0)) output.add(kept)
        } else if (da > 0 || db > 0 || dc > 0) {
            polygon.clear()
            fun append(start: Corner, end: Corner, ds: Double, de: Double) {
                if (ds >= 0) polygon.add(start)
                if (ds * de < 0) polygon.add(cross(start, end))
            }
            append(a, b, da, db)
            append(b, c, db, dc)
            append(c, a, dc, da)
            for (i in 1 until polygon.lastIndex) {
                val t = Triangle(polygon[0], polygon[i], polygon[i + 1])
                if (t.normal().let { it.dot(it) > 0 }) output.add(t)
            }
        }
    }
    if (output.isEmpty() || output.bounds().span[axis] == 0.0) return null
    val edges = output.boundary { a, b -> a[axis] == at && b[axis] == at }
    if (edges.isEmpty()) return output
    val projection = Projection(axis, -side)
    val loops = edges.loops(projection) ?: return null
    val caps = fillPlane(loops, projection) ?: return null
    output.addAll(caps)
    return output
}

private data class Rim(val a: Corner, val b: Corner)

private inline fun List<Triangle>.boundary(include: (Point, Point) -> Boolean): List<Rim> {
    val pending = HashMap<Edge, Rim>()
    for (triangle in this) triangle.edges { a, b ->
        if (include(a.p, b.p)) {
            // Reverse the surface edge so the cap shares it in the opposite direction.
            val key = Edge(b.p, a.p)
            if (pending.remove(key.reverse()) == null) pending[key] = Rim(b, a)
        }
    }
    return pending.values.toList()
}

private class Projection(val axis: Int, val sign: Int) {
    fun x(p: Point) = p[(axis + 1) % 3]
    fun y(p: Point) = sign * p[(axis + 2) % 3]
    fun normal() = Point(0.0, 0.0, 0.0).on(axis, sign.toDouble())
    fun turn(a: Point, b: Point, c: Point) =
        (x(b) - x(a)) * (y(c) - y(a)) - (y(b) - y(a)) * (x(c) - x(a))
    fun area(ring: List<Corner>): Double = (1 until ring.lastIndex).sumOf {
        turn(ring[0].p, ring[it].p, ring[it + 1].p) * 0.5
    }

    fun contains(p: Point, ring: List<Corner>): Boolean {
        var inside = false
        var a = ring.last().p
        for (corner in ring) {
            val b = corner.p
            if ((y(a) > y(p)) != (y(b) > y(p))) {
                val intersection = x(a) + (x(b) - x(a)) * ((y(p) - y(a)) / (y(b) - y(a)))
                if (x(p) < intersection) inside = !inside
            }
            a = b
        }
        return inside
    }

    fun distanceSquared(a: Point, b: Point): Double {
        val dx = x(a) - x(b)
        val dy = y(a) - y(b)
        return dx * dx + dy * dy
    }
}

private fun List<Rim>.loops(projection: Projection? = null): List<List<Corner>>? {
    val exits = indices.groupBy { this[it].a.p }
    val next = IntArray(size)
    for ((i, edge) in withIndex()) {
        val options = exits[edge.b.p] ?: return null
        next[i] = if (options.size == 1) options[0] else {
            val plane = projection ?: return null
            val p = edge.b.p
            val reverse = atan2(plane.y(edge.a.p) - plane.y(p), plane.x(edge.a.p) - plane.x(p))
            options.minByOrNull {
                val target = this[it].b.p
                val angle = atan2(plane.y(target) - plane.y(p), plane.x(target) - plane.x(p))
                (reverse - angle + 2 * Math.PI) % (2 * Math.PI)
            } ?: return null
        }
    }
    val used = BooleanArray(size)
    val rings = ArrayList<List<Corner>>()
    for (start in indices) {
        if (used[start]) continue
        val ring = ArrayList<Corner>()
        var i = start
        while (!used[i]) {
            used[i] = true
            ring.add(this[i].a)
            i = next[i]
        }
        if (i != start || ring.size < 3) return null
        rings.add(ring)
    }
    return rings
}

private fun List<Triangle>.sealOpenings(): List<Triangle> {
    val rims = boundary { _, _ -> true }
    if (rims.isEmpty()) return this
    val loops = rims.loops() ?: return this
    val additions = ArrayList<Triangle>()
    for (ring in loops) {
        val origin = ring[0].p
        var normal = Point(0.0, 0.0, 0.0)
        for (i in 1 until ring.lastIndex) normal += (ring[i].p - origin).cross(ring[i + 1].p - origin)
        val axis = (0..2).maxByOrNull { abs(normal[it]) } ?: continue
        val projection = Projection(axis, if (normal[axis] >= 0) 1 else -1)
        val cap = triangulate(ring, projection, normal.unit()) ?: continue
        additions.addAll(cap)
    }
    return this + additions
}

private fun fillPlane(rings: List<List<Corner>>, projection: Projection): List<Triangle>? {
    val positive = rings.filter { projection.area(it) > 0 }
    val holes = rings.filter { projection.area(it) < 0 }
    if (positive.size + holes.size != rings.size) return null
    val children = Array(positive.size) { ArrayList<List<Corner>>() }
    for (hole in holes) {
        val parent = positive.indices.filter { i ->
            hole.any { projection.contains(it.p, positive[i]) }
        }.minByOrNull { projection.area(positive[it]) } ?: return null
        children[parent].add(hole)
    }
    val caps = ArrayList<Triangle>()
    for ((i, outer) in positive.withIndex()) {
        val remaining = children[i].sortedBy { ring -> ring.minOf { projection.x(it.p) } }
        var polygon = outer
        for ((j, hole) in remaining.withIndex()) {
            polygon = bridge(polygon, hole, remaining.subList(j, remaining.size), projection) ?: return null
        }
        caps.addAll(triangulate(polygon, projection, projection.normal()) ?: return null)
    }
    return caps
}

private fun bridge(
    outer: List<Corner>,
    hole: List<Corner>,
    holes: List<List<Corner>>,
    plane: Projection,
): List<Corner>? {
    val start = hole.indices.minWithOrNull(compareBy({ plane.x(hole[it].p) }, { plane.y(hole[it].p) })) ?: return null
    val h = hole[start].p
    fun crosses(a: Point, b: Point, c: Point, d: Point): Boolean {
        if (a == c || a == d || b == c || b == d) return false
        if (maxOf(plane.x(a), plane.x(b)) < minOf(plane.x(c), plane.x(d)) ||
            maxOf(plane.x(c), plane.x(d)) < minOf(plane.x(a), plane.x(b)) ||
            maxOf(plane.y(a), plane.y(b)) < minOf(plane.y(c), plane.y(d)) ||
            maxOf(plane.y(c), plane.y(d)) < minOf(plane.y(a), plane.y(b))) return false
        val first = plane.turn(a, b, c) * plane.turn(a, b, d)
        val second = plane.turn(c, d, a) * plane.turn(c, d, b)
        return first <= 0 && second <= 0
    }

    val obstacles = listOf(outer) + holes
    val end = outer.indices.sortedBy { plane.distanceSquared(h, outer[it].p) }.firstOrNull { i ->
        val p = outer[i].p
        val mid = (h + p) * 0.5
        h == p || (plane.contains(mid, outer) && holes.none { plane.contains(mid, it) } &&
            obstacles.none { ring ->
                ring.indices.any { j -> crosses(h, p, ring[j].p, ring[(j + 1) % ring.size].p) }
            })
    } ?: return null
    val shared = outer[end].p == h
    return buildList(outer.size + hole.size + 2) {
        addAll(outer.subList(0, end + 1))
        for (i in (if (shared) 1 else 0)..hole.size) add(hole[(start + i) % hole.size])
        if (!shared) add(outer[end])
        addAll(outer.subList(end + 1, outer.size))
    }
}

private fun triangulate(ring: List<Corner>, plane: Projection, normal: Point): List<Triangle>? {
    val count = ring.size
    val vertices = Array(count) { ring[it].copy(n = normal) }
    val x = DoubleArray(count) { plane.x(vertices[it].p) }
    val y = DoubleArray(count) { plane.y(vertices[it].p) }
    val span = maxOf(x.maxOrNull()!! - x.minOrNull()!!, y.maxOrNull()!! - y.minOrNull()!!)
    val epsilon = span * span * 1e-14
    val previous = IntArray(count) { (it + count - 1) % count }
    val next = IntArray(count) { (it + 1) % count }
    fun turn(a: Int, b: Int, c: Int) = (x[b] - x[a]) * (y[c] - y[a]) - (y[b] - y[a]) * (x[c] - x[a])
    fun reflex(i: Int) = turn(previous[i], i, next[i]) <= epsilon
    val reflex = BooleanArray(count) { reflex(it) }
    val triangles = ArrayList<Triangle>(count - 2)

    fun ear(a: Int, b: Int, c: Int): Boolean {
        val minX = minOf(x[a], x[b], x[c])
        val maxX = maxOf(x[a], x[b], x[c])
        val minY = minOf(y[a], y[b], y[c])
        val maxY = maxOf(y[a], y[b], y[c])
        var p = next[c]
        while (p != a) {
            if (reflex[p] && x[p] in minX..maxX && y[p] in minY..maxY &&
                vertices[p].p != vertices[a].p && vertices[p].p != vertices[b].p &&
                vertices[p].p != vertices[c].p &&
                turn(a, b, p) >= -epsilon && turn(b, c, p) >= -epsilon && turn(c, a, p) >= -epsilon) return false
            p = next[p]
        }
        return true
    }

    var i = 0
    var left = count
    var missed = 0
    while (left > 3) {
        val a = previous[i]
        val c = next[i]
        if (!reflex[i] && ear(a, i, c)) {
            triangles.add(Triangle(vertices[a], vertices[i], vertices[c]))
            next[a] = c
            previous[c] = a
            reflex[a] = reflex(a)
            reflex[c] = reflex(c)
            left--
            missed = 0
        } else if (++missed >= left) return null
        i = c
    }
    val a = previous[i]
    val c = next[i]
    if (turn(a, i, c) <= epsilon) return null
    triangles.add(Triangle(vertices[a], vertices[i], vertices[c]))
    return triangles
}
