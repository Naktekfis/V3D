package id.abadi3d.app

import android.opengl.GLES30.GL_FLOAT
import android.opengl.GLES30.GL_UNSIGNED_BYTE
import android.opengl.GLES30.GL_UNSIGNED_INT
import android.opengl.GLES30.GL_UNSIGNED_SHORT
import android.opengl.Matrix
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.RandomAccessFile
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.channels.FileChannel
import kotlin.math.hypot

internal class Glb private constructor(private val data: ByteBuffer) {
    constructor(file: File) : this(RandomAccessFile(file, "r").use {
        require(it.length() in 20..MODEL_LIMIT)
        it.channel.map(FileChannel.MapMode.READ_ONLY, 0, it.length()).order(ByteOrder.LITTLE_ENDIAN)
    })

    constructor(bytes: ByteArray) : this(ByteBuffer.allocateDirect(bytes.size.also {
        require(it.toLong() in 20..MODEL_LIMIT)
    }).order(ByteOrder.LITTLE_ENDIAN).apply {
        put(bytes)
        rewind()
    })
    private val json: JSONObject
    private val binary: ByteBuffer
    val parts: List<Part>
    val center: FloatArray
    val floor: Float
    val height: Float
    /** Farthest vertex from the vertical axis through [center]. */
    val reach: Float
    /** Centre and half size, along x and z, of what touches the floor. */
    val foot: FloatArray

    init {
        require(data.getInt(0) == 0x46546C67 && data.getInt(4) == 2 && data.getInt(8) == data.capacity())
        val jsonLength = data.getInt(12)
        require(jsonLength > 0 && jsonLength <= data.capacity() - 28 && data.getInt(16) == 0x4E4F534A)
        val jsonBytes = ByteArray(jsonLength)
        data.duplicate().apply { position(20) }.get(jsonBytes)
        json = JSONObject(String(jsonBytes, Charsets.UTF_8))
        val binHeader = 20 + jsonLength
        require(data.getInt(binHeader + 4) == 0x004E4942)
        binary = slice(data, binHeader + 8, data.getInt(binHeader))

        val nodes = json.optJSONArray("nodes") ?: JSONArray()
        val scenes = json.optJSONArray("scenes")
        val meshes = json.getJSONArray("meshes")
        val output = mutableListOf<Part>()
        fun mesh(index: Int, matrix: FloatArray) {
            val primitives = meshes.getJSONObject(index).getJSONArray("primitives")
            for (i in 0 until primitives.length()) {
                val primitive = primitives.getJSONObject(i)
                require(primitive.optInt("mode", 4) == 4)
                val attributes = primitive.getJSONObject("attributes")
                val positions = accessor(attributes.getInt("POSITION"), "VEC3", 3)
                require(positions.component == GL_FLOAT && positions.count > 0)
                val indices = if (primitive.has("indices")) accessor(primitive.getInt("indices"), "SCALAR", 1) else null
                require(indices == null || indices.component != GL_FLOAT && indices.stride == indices.elementSize)
                val material = json.optJSONArray("materials")?.optJSONObject(primitive.optInt("material", -1))
                    ?.optJSONObject("pbrMetallicRoughness")
                val texture = material?.optJSONObject("baseColorTexture")
                val coordinates = if (texture != null) {
                    accessor(attributes.getInt("TEXCOORD_${texture.optInt("texCoord")}"), "VEC2", 2)
                } else null
                require(coordinates == null || coordinates.count == positions.count)
                val image = texture?.let {
                    json.getJSONArray("textures").getJSONObject(it.getInt("index")).getInt("source")
                }
                val color = material?.optJSONArray("baseColorFactor")
                output += Part(
                    positions, coordinates, indices, matrix, image,
                    FloatArray(4) { color?.optDouble(it, 1.0)?.toFloat() ?: 1f }
                )
            }
        }
        fun node(index: Int, parent: FloatArray, depth: Int) {
            require(depth < 32 && output.size < 64)
            val node = nodes.getJSONObject(index)
            val world = FloatArray(16)
            Matrix.multiplyMM(world, 0, parent, 0, transform(node), 0)
            if (node.has("mesh")) mesh(node.getInt("mesh"), world)
            val children = node.optJSONArray("children")
            for (i in 0 until (children?.length() ?: 0)) node(children!!.getInt(i), world, depth + 1)
        }
        val sceneNodes = scenes?.getJSONObject(json.optInt("scene", 0))?.optJSONArray("nodes")
        val identity = FloatArray(16).also { Matrix.setIdentityM(it, 0) }
        if (sceneNodes != null) {
            for (i in 0 until sceneNodes.length()) node(sceneNodes.getInt(i), identity, 0)
        } else {
            for (i in 0 until meshes.length()) mesh(i, identity)
        }
        require(output.isNotEmpty())
        parts = output

        val points = FloatArray(3 * parts.sumOf { it.position.count })
        val xyz = floatArrayOf(0f, 0f, 0f, 1f)
        val transformed = FloatArray(4)
        var filled = 0
        for (part in parts) {
            val position = part.position
            for (index in 0 until position.count) {
                for (axis in 0..2) xyz[axis] = position.data.getFloat(index * position.stride + axis * 4)
                Matrix.multiplyMV(transformed, 0, part.transform, 0, xyz, 0)
                transformed.copyInto(points, filled, 0, 3)
                filled += 3
            }
        }
        val (minimum, maximum) = bounds(points, Float.POSITIVE_INFINITY)
        center = FloatArray(3) { (minimum[it] + maximum[it]) / 2 }
        floor = minimum[1]
        height = maximum[1] - floor
        var farthest = 0f
        for (at in points.indices step 3) {
            farthest = maxOf(farthest, hypot(points[at] - center[0], points[at + 2] - center[2]))
        }
        reach = farthest
        require(center.all(Float::isFinite) && height.isFinite() && reach.isFinite() && maxOf(height, reach) > 0f)
        val (from, to) = bounds(points, floor + 0.12f * height)
        foot = floatArrayOf((from[0] + to[0]) / 2, (from[2] + to[2]) / 2, (to[0] - from[0]) / 2, (to[2] - from[2]) / 2)
    }

    private fun bounds(points: FloatArray, below: Float): Pair<FloatArray, FloatArray> {
        val minimum = FloatArray(3) { Float.POSITIVE_INFINITY }
        val maximum = FloatArray(3) { Float.NEGATIVE_INFINITY }
        for (at in points.indices step 3) {
            if (points[at + 1] > below) continue
            for (axis in 0..2) {
                minimum[axis] = minOf(minimum[axis], points[at + axis])
                maximum[axis] = maxOf(maximum[axis], points[at + axis])
            }
        }
        return minimum to maximum
    }

    fun image(index: Int): ByteArray {
        val image = json.getJSONArray("images").getJSONObject(index)
        val view = view(image.getInt("bufferView"))
        return ByteArray(view.remaining()).also { view.get(it) }
    }

    private fun accessor(index: Int, type: String, components: Int): Accessor {
        val metadata = json.getJSONArray("accessors").getJSONObject(index)
        require(metadata.getString("type") == type && !metadata.has("sparse"))
        val component = metadata.getInt("componentType")
        val count = metadata.getInt("count")
        val element = components * when (component) {
            GL_FLOAT, GL_UNSIGNED_INT -> 4
            GL_UNSIGNED_SHORT -> 2
            GL_UNSIGNED_BYTE -> 1
            else -> throw IllegalArgumentException("Unsupported GLB component")
        }
        val viewIndex = metadata.getInt("bufferView")
        val stride = json.getJSONArray("bufferViews").getJSONObject(viewIndex).optInt("byteStride", element)
        require(count > 0 && stride in element..252)
        val length = (count.toLong() - 1) * stride + element
        require(length <= binary.capacity())
        val data = slice(view(viewIndex), metadata.optInt("byteOffset"), length.toInt())
        return Accessor(data, component, count, stride, element, metadata.optBoolean("normalized"))
    }

    private fun view(index: Int): ByteBuffer {
        val view = json.getJSONArray("bufferViews").getJSONObject(index)
        require(view.optInt("buffer") == 0)
        return slice(binary, view.optInt("byteOffset"), view.getInt("byteLength"))
    }

    private fun slice(source: ByteBuffer, offset: Int, length: Int): ByteBuffer {
        require(offset >= 0 && length >= 0 && offset.toLong() + length <= source.capacity())
        return source.duplicate().apply {
            position(offset)
            limit(offset + length)
        }.slice().order(ByteOrder.LITTLE_ENDIAN)
    }

    private fun transform(node: JSONObject): FloatArray {
        node.optJSONArray("matrix")?.let { matrix ->
            return FloatArray(16) { matrix.getDouble(it).toFloat() }
        }
        val translation = node.optJSONArray("translation")
        val scale = node.optJSONArray("scale")
        val rotation = node.optJSONArray("rotation")
        val result = FloatArray(16)
        Matrix.setIdentityM(result, 0)
        if (translation != null) Matrix.translateM(result, 0, translation.getDouble(0).toFloat(),
            translation.getDouble(1).toFloat(), translation.getDouble(2).toFloat())
        if (rotation != null) {
            val x = rotation.getDouble(0).toFloat()
            val y = rotation.getDouble(1).toFloat()
            val z = rotation.getDouble(2).toFloat()
            val w = rotation.getDouble(3).toFloat().coerceIn(-1f, 1f)
            if (x * x + y * y + z * z > 0f) Matrix.rotateM(result, 0,
                Math.toDegrees(2 * kotlin.math.acos(w.toDouble())).toFloat(), x, y, z)
        }
        if (scale != null) Matrix.scaleM(result, 0, scale.getDouble(0).toFloat(),
            scale.getDouble(1).toFloat(), scale.getDouble(2).toFloat())
        return result
    }

    data class Part(
        val position: Accessor, val uv: Accessor?, val indices: Accessor?,
        val transform: FloatArray, val image: Int?, val color: FloatArray
    )

    data class Accessor(
        val data: ByteBuffer, val component: Int, val count: Int, val stride: Int,
        val elementSize: Int, val normalized: Boolean
    )
}
