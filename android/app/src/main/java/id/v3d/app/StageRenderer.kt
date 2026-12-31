package id.v3d.app

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.SurfaceTexture
import android.opengl.EGL14.*
import android.opengl.EGLConfig
import android.opengl.EGLDisplay
import android.opengl.EGLExt.eglPresentationTimeANDROID
import android.opengl.EGLExt.EGL_OPENGL_ES3_BIT_KHR
import android.opengl.GLES30.*
import android.opengl.GLUtils
import android.opengl.Matrix
import android.view.Surface
import java.nio.ByteBuffer
import kotlin.math.cos
import kotlin.math.sin

/** One EGL context on the calling thread, drawing to [surface] or to memory when it is null. */
internal class Egl private constructor(surface: Any?, width: Int, height: Int, recordable: Boolean) {
    constructor(surface: SurfaceTexture?, width: Int, height: Int) : this(surface, width, height, false)
    constructor(surface: Surface) : this(surface, 0, 0, true)

    private val display = acquireDisplay()
    private var context = EGL_NO_CONTEXT
    private var target = EGL_NO_SURFACE

    init {
        try {
            val config = checkNotNull(
                if (recordable) choose(EGL_WINDOW_BIT, 0, true)
                else {
                    val type = if (surface == null) EGL_PBUFFER_BIT else EGL_WINDOW_BIT
                    choose(type, 4, false) ?: choose(type, 0, false)
                }
            )
            context = eglCreateContext(display, config, EGL_NO_CONTEXT,
                intArrayOf(EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE), 0)
            check(context != EGL_NO_CONTEXT)
            target = if (surface != null) eglCreateWindowSurface(display, config, surface, intArrayOf(EGL_NONE), 0)
                else eglCreatePbufferSurface(display, config,
                    intArrayOf(EGL_WIDTH, width, EGL_HEIGHT, height, EGL_NONE), 0)
            check(target != EGL_NO_SURFACE && eglMakeCurrent(display, target, target, context))
        } catch (error: RuntimeException) {
            close()
            throw error
        }
    }

    private fun choose(type: Int, samples: Int, recordable: Boolean): EGLConfig? {
        val wanted = intArrayOf(EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT_KHR,
            EGL_SURFACE_TYPE, type,
            EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8,
            EGL_ALPHA_SIZE, if (recordable) 0 else 8, EGL_DEPTH_SIZE, 16,
            EGL_SAMPLES, samples) + if (recordable) intArrayOf(0x3142, 1, EGL_NONE) // EGL_RECORDABLE_ANDROID
                else intArrayOf(EGL_NONE)
        val configs = arrayOfNulls<EGLConfig>(1)
        val count = IntArray(1)
        return configs.takeIf { eglChooseConfig(display, wanted, 0, it, 0, 1, count, 0) && count[0] > 0 }?.get(0)
    }

    fun swap() = check(glGetError() == GL_NO_ERROR && eglSwapBuffers(display, target))

    fun present(nanos: Long) {
        check(eglPresentationTimeANDROID(display, target, nanos))
        swap()
    }

    fun close() {
        eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT)
        if (target != EGL_NO_SURFACE) eglDestroySurface(display, target)
        if (context != EGL_NO_CONTEXT) eglDestroyContext(display, context)
        eglReleaseThread()
        synchronized(Companion) {
            if (--users == 0) eglTerminate(display)
        }
    }

    private companion object {
        var users = 0

        // The viewer and an export can hold contexts on the same EGL display at the same time.
        @Synchronized fun acquireDisplay(): EGLDisplay {
            val display = eglGetDisplay(EGL_DEFAULT_DISPLAY)
            check(display != EGL_NO_DISPLAY)
            if (users == 0) {
                val version = IntArray(2)
                check(eglInitialize(display, version, 0, version, 1))
            }
            users++
            return display
        }
    }
}

internal data class StagePose(
    val yaw: Float, val pitch: Float = 22f, val zoom: Float = 1f, val grown: Float = 1f,
    val hop: Hop = Hop(0f, 1f, 1f), val roll: Float = 0f
)

/** Draws one object standing on the plate. Without a [Stage] only the object, on a transparent background. */
internal class StageRenderer {
    private var glb: Glb? = null
    private val parts = mutableListOf<DrawPart>()
    private val buffers = mutableListOf<Int>()
    private val objectProgram = program(VERTEX, FRAGMENT)
    private val plateProgram = program(PLATE_VERTEX, PLATE_FRAGMENT)
    private val projection = FloatArray(16)
    private val world = FloatArray(16)
    private val camera = FloatArray(16)
    private val matrix = FloatArray(16)
    private val ids = IntArray(1)

    var light = 1f

    /** Replaces the object. */
    fun load(model: Glb) {
        glDeleteBuffers(buffers.size, buffers.toIntArray(), 0)
        buffers.clear()
        glDeleteVertexArrays(parts.size, IntArray(parts.size) { parts[it].vao }, 0)
        parts.map(DrawPart::texture).distinct().toIntArray().let { glDeleteTextures(it.size, it, 0) }
        parts.clear()
        glGetIntegerv(GL_MAX_TEXTURE_SIZE, ids, 0)
        val limit = minOf(ids[0], 2048)
        val textures = mutableMapOf<Int?, Int>()
        for (part in model.parts) {
            val texture = textures.getOrPut(part.image) { createTexture(part.image?.let(model::image), limit) }
            glGenVertexArrays(1, ids, 0)
            val vao = ids[0]
            glBindVertexArray(vao)
            attribute(0, 3, part.position)
            if (part.uv != null) attribute(1, 2, part.uv)
            part.indices?.let { buffer(GL_ELEMENT_ARRAY_BUFFER, it) }
            glBindVertexArray(0)
            parts += DrawPart(vao, texture, part)
        }
        check(glGetError() == GL_NO_ERROR)
        glb = model
    }

    /** [size] shrinks the object on its plate; [ring] fills the edge of the plate, null leaves it out.
     *  [steady] keeps the plate in place whatever the height of the object and leaves the wall transparent. */
    fun draw(width: Int, height: Int, stage: Stage?, motion: Motion, size: Float = 1f, ring: Float? = null,
             steady: Boolean = false) = draw(width, height, stage,
        StagePose(motion.yaw, motion.pitch, motion.zoom, motion.grown, motion.hop), size, ring, steady)

    fun draw(width: Int, height: Int, stage: Stage?, pose: StagePose, size: Float = 1f, ring: Float? = null,
             steady: Boolean = false) {
        glViewport(0, 0, width, height)
        val wall = if (steady) 0 else stage?.wall ?: 0
        glClearColor(red(wall), green(wall), blue(wall), if (stage == null || steady) 0f else 1f)
        glDepthMask(true)
        glClear(GL_COLOR_BUFFER_BIT or GL_DEPTH_BUFFER_BIT)

        val model = glb
        val full = if (model == null) 1f else size * minOf(1f / model.height.coerceAtLeast(1e-6f),
            REACH / model.reach.coerceAtLeast(1e-6f))
        val tall = if (model == null || steady) 0.8f else model.height * full
        val scale = full * pose.grown
        val aspect = width.toFloat() / height.coerceAtLeast(1)
        val half = maxOf(0.76f, 0.56f / aspect.coerceAtLeast(0.01f)) / pose.zoom * NEAR / DISTANCE
        Matrix.frustumM(projection, 0, -half * aspect, half * aspect, -half, half, NEAR, 8f)
        Matrix.setIdentityM(world, 0)
        Matrix.translateM(world, 0, 0f, 0f, -DISTANCE)
        Matrix.rotateM(world, 0, pose.pitch, 1f, 0f, 0f)
        Matrix.translateM(world, 0, 0f, -(0.13f + 0.32f * tall), 0f)
        Matrix.multiplyMM(camera, 0, projection, 0, world, 0)

        val hop = pose.hop
        if (stage != null) drawPlate(stage, wall, steady, pose.yaw, scale, hop, ring)
        if (model == null) return

        Matrix.translateM(camera, 0, 0f, hop.height * HOP_HEIGHT * size * size, 0f)
        if (pose.roll != 0f) {
            val middle = model.height * scale * 0.5f
            Matrix.translateM(camera, 0, 0f, middle, 0f)
            Matrix.rotateM(camera, 0, pose.roll, 0f, 0f, 1f)
            Matrix.translateM(camera, 0, 0f, -middle, 0f)
        }
        Matrix.rotateM(camera, 0, pose.yaw, 0f, 1f, 0f)
        Matrix.scaleM(camera, 0, scale * hop.wide, scale * hop.tall, scale * hop.wide)
        Matrix.translateM(camera, 0, -model.center[0], -model.floor, -model.center[2])
        glEnable(GL_DEPTH_TEST)
        glUseProgram(objectProgram)
        glUniform1f(glGetUniformLocation(objectProgram, "light"), light)
        glActiveTexture(GL_TEXTURE0)
        for ((vao, texture, part) in parts) {
            Matrix.multiplyMM(matrix, 0, camera, 0, part.transform, 0)
            glUniformMatrix4fv(glGetUniformLocation(objectProgram, "mvp"), 1, false, matrix, 0)
            glUniform3fv(glGetUniformLocation(objectProgram, "tint"), 1, part.color, 0)
            glBindTexture(GL_TEXTURE_2D, texture)
            glBindVertexArray(vao)
            val index = part.indices
            if (index != null) glDrawElements(GL_TRIANGLES, index.count, index.component, 0)
            else glDrawArrays(GL_TRIANGLES, 0, part.position.count)
        }
        glBindVertexArray(0)
    }

    // The camera never goes below the floor, so the plate is always behind the object and needs no depth.
    private fun drawPlate(stage: Stage, wall: Int, hollow: Boolean, yaw: Float, scale: Float, hop: Hop, ring: Float?) {
        fun at(name: String) = glGetUniformLocation(plateProgram, name)
        fun color(name: String, value: Int) = glUniform3f(at(name), red(value), green(value), blue(value))
        glDisable(GL_DEPTH_TEST)
        glUseProgram(plateProgram)
        glUniformMatrix4fv(at("mvp"), 1, false, camera, 0)
        color("wall", wall)
        glUniform1f(at("hollow"), if (hollow) 1f else 0f)
        color("plate", stage.plate)
        glUniform1f(at("ring"), ring ?: -1f)
        val angle = Math.toRadians(yaw.toDouble())
        glUniform2f(at("turn"), cos(angle).toFloat(), sin(angle).toFloat())
        val model = glb
        val foot = model?.foot
        if (foot == null) glUniform1f(at("shade"), 0f) else {
            val spread = scale * (1 + 0.3f * hop.height)
            glUniform4f(at("foot"), (foot[0] - model.center[0]) * scale, (foot[1] - model.center[2]) * scale,
                (foot[2] * spread).coerceAtLeast(0.03f), (foot[3] * spread).coerceAtLeast(0.03f))
            glUniform1f(at("shade"), 0.6f - 0.35f * hop.height)
        }
        glDrawArrays(GL_TRIANGLE_STRIP, 0, 4)
    }

    /** What was just drawn; call before swapping. */
    fun read(width: Int, height: Int): Bitmap {
        val pixels = ByteBuffer.allocateDirect(width * height * 4)
        glReadPixels(0, 0, width, height, GL_RGBA, GL_UNSIGNED_BYTE, pixels)
        check(glGetError() == GL_NO_ERROR)
        val upsideDown = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        // Multisample coverage has already weighted RGB by alpha. Copy these bytes as premultiplied pixels.
        upsideDown.copyPixelsFromBuffer(pixels.rewind())
        val flip = android.graphics.Matrix().apply { setScale(1f, -1f) }
        try {
            return Bitmap.createBitmap(upsideDown, 0, 0, width, height, flip, false)
        } finally {
            upsideDown.recycle()
        }
    }

    private fun program(vertex: String, fragment: String): Int {
        val program = glCreateProgram()
        val shaders = listOf(GL_VERTEX_SHADER to vertex, GL_FRAGMENT_SHADER to fragment).map { (type, source) ->
            glCreateShader(type).also {
                glShaderSource(it, source)
                glCompileShader(it)
                glAttachShader(program, it)
            }
        }
        glLinkProgram(program)
        shaders.forEach(::glDeleteShader)
        val linked = IntArray(1)
        glGetProgramiv(program, GL_LINK_STATUS, linked, 0)
        check(linked[0] == GL_TRUE) { glGetProgramInfoLog(program) }
        return program
    }

    private fun attribute(index: Int, components: Int, accessor: Glb.Accessor) {
        buffer(GL_ARRAY_BUFFER, accessor)
        glEnableVertexAttribArray(index)
        glVertexAttribPointer(index, components, accessor.component, accessor.normalized, accessor.stride, 0)
    }

    private fun buffer(target: Int, accessor: Glb.Accessor) {
        glGenBuffers(1, ids, 0)
        buffers += ids[0]
        glBindBuffer(target, ids[0])
        glBufferData(target, accessor.data.remaining(), accessor.data, GL_STATIC_DRAW)
    }

    private fun createTexture(bytes: ByteArray?, limit: Int): Int {
        glGenTextures(1, ids, 0)
        val texture = ids[0]
        glBindTexture(GL_TEXTURE_2D, texture)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_REPEAT)
        glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_REPEAT)
        if (bytes == null) {
            val white = ByteBuffer.allocateDirect(4).putInt(-1).apply { rewind() }
            glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA, 1, 1, 0, GL_RGBA, GL_UNSIGNED_BYTE, white)
        } else {
            val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)
            require(limit > 0 && opts.outWidth > 0 && opts.outHeight > 0)
            var sample = 1
            while ((maxOf(opts.outWidth, opts.outHeight) + sample - 1) / sample > limit) sample *= 2
            opts.inJustDecodeBounds = false
            opts.inSampleSize = sample
            val bitmap = checkNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts))
            try {
                GLUtils.texImage2D(GL_TEXTURE_2D, 0, bitmap, 0)
            } finally {
                bitmap.recycle()
            }
        }
        glGenerateMipmap(GL_TEXTURE_2D)
        return texture
    }

    private data class DrawPart(val vao: Int, val texture: Int, val part: Glb.Part)

    private companion object {
        const val DISTANCE = 4f
        const val NEAR = 2f
        const val REACH = 0.46f
        const val HOP_HEIGHT = 0.21f

        fun red(color: Int) = (color shr 16 and 255) / 255f
        fun green(color: Int) = (color shr 8 and 255) / 255f
        fun blue(color: Int) = (color and 255) / 255f

        const val VERTEX = """#version 300 es
layout(location = 0) in vec3 position;
layout(location = 1) in vec2 uv;
uniform mat4 mvp;
out vec2 texcoord;
void main() {
    texcoord = uv;
    gl_Position = mvp * vec4(position, 1.0);
}"""
        const val FRAGMENT = """#version 300 es
precision mediump float;
in highp vec2 texcoord;
uniform sampler2D atlas;
uniform vec3 tint;
uniform float light;
out vec4 color;
void main() {
    color = vec4(texture(atlas, texcoord).rgb * tint * light, 1.0);
}"""
        const val PLATE_VERTEX = """#version 300 es
uniform mat4 mvp;
out vec2 at;
void main() {
    at = 0.72 * vec2(gl_VertexID & 1, gl_VertexID >> 1) * 2.0 - 0.72;
    gl_Position = mvp * vec4(at.x, 0.0, at.y, 1.0);
}"""
        // The ring starts in front, runs to the left and has round ends, like the one on the camera page.
        const val PLATE_FRAGMENT = """#version 300 es
precision highp float;
in vec2 at;
uniform vec3 wall, plate;
uniform vec4 foot;
uniform vec2 turn;
uniform float shade, ring, hollow;
out vec4 color;
const float RADIUS = 0.66, MIDDLE = 0.61, WIDTH = 0.014, TURN = 6.2831853;
void main() {
    float d = length(at), soft = fwidth(d);
    vec2 own = vec2(turn.x * at.x - turn.y * at.y, turn.y * at.x + turn.x * at.y) - foot.xy;
    float shadow = shade * (1.0 - smoothstep(0.5, 1.45, length(own / foot.zw)));
    vec3 c = plate * (1.0 - shadow);
    if (ring >= 0.0) {
        float band = 1.0 - smoothstep(WIDTH - soft, WIDTH + soft, abs(d - MIDDLE));
        float end = ring * TURN;
        float caps = min(length(at - vec2(0.0, MIDDLE)), length(at - MIDDLE * vec2(-sin(end), cos(end))));
        float done = mod(atan(-at.x, at.y) + TURN, TURN) <= end ? band : 0.0;
        if (ring > 0.0) done = max(done, 1.0 - smoothstep(WIDTH - soft, WIDTH + soft, caps));
        c = mix(c, vec3(1.0), max(done, 0.25 * band));
    }
    float outside = smoothstep(RADIUS - soft, RADIUS + soft, d);
    color = vec4(mix(c, wall, outside), 1.0 - hollow * outside); // premultiplied: the wall is black when hollow
}"""
    }
}
