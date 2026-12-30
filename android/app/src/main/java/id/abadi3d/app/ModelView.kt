package id.abadi3d.app

import android.content.Context
import android.graphics.BitmapFactory
import android.graphics.Color
import android.opengl.GLES30.*
import android.opengl.GLSurfaceView
import android.opengl.GLUtils
import android.opengl.Matrix
import android.os.Bundle
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import android.view.accessibility.AccessibilityNodeInfo
import java.io.File
import java.nio.ByteBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.atan
import kotlin.math.sin
import kotlin.math.tan

internal class ModelView(
    context: Context, file: File, dark: Boolean, issue: (String) -> Unit
) : GLSurfaceView(context) {
    private val render = ModelRenderer({ Glb(file) }, dark) { message -> post { issue(message) } }
    private val gestures = ModelGestures(this, ::move)

    init {
        contentDescription = "Model 3D. Geser untuk memutar, cubit untuk memperbesar."
        isFocusable = true
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_YES
        setEGLContextClientVersion(3)
        setEGLConfigChooser(8, 8, 8, 0, 16, 0)
        preserveEGLContextOnPause = true
        setRenderer(render)
        renderMode = RENDERMODE_WHEN_DIRTY
    }

    override fun onTouchEvent(event: MotionEvent): Boolean = gestures.onTouchEvent(event)

    override fun onInitializeAccessibilityNodeInfo(info: AccessibilityNodeInfo) {
        super.onInitializeAccessibilityNodeInfo(info)
        actions.forEach { (id, text) -> info.addAction(AccessibilityNodeInfo.AccessibilityAction(id, text)) }
    }

    override fun performAccessibilityAction(action: Int, arguments: Bundle?): Boolean {
        when (action) {
            ROTATE_LEFT -> move { yaw -= 15f }
            ROTATE_RIGHT -> move { yaw += 15f }
            ROTATE_UP -> move { pitch = (pitch + 15f).coerceAtMost(89f) }
            ROTATE_DOWN -> move { pitch = (pitch - 15f).coerceAtLeast(-89f) }
            ZOOM_IN -> move { zoom = (zoom * 1.2f).coerceAtMost(4.5f) }
            ZOOM_OUT -> move { zoom = (zoom / 1.2f).coerceAtLeast(0.55f) }
            else -> return super.performAccessibilityAction(action, arguments)
        }
        return true
    }

    fun reset() = move {
        pitch = 15f
        yaw = -20f
        zoom = 1f
    }

    private fun move(change: ModelRenderer.() -> Unit) {
        queueEvent { render.change() }
        requestRender()
    }

    private companion object {
        const val ROTATE_LEFT = 0x01100001
        const val ROTATE_RIGHT = 0x01100002
        const val ROTATE_UP = 0x01100003
        const val ROTATE_DOWN = 0x01100004
        const val ZOOM_IN = 0x01100005
        const val ZOOM_OUT = 0x01100006
        val actions = mapOf(ROTATE_LEFT to "Putar ke kiri", ROTATE_RIGHT to "Putar ke kanan",
            ROTATE_UP to "Putar ke atas", ROTATE_DOWN to "Putar ke bawah",
            ZOOM_IN to "Perbesar", ZOOM_OUT to "Perkecil")
    }
}

internal class ModelGestures(
    private val view: View, private val move: (ModelRenderer.() -> Unit) -> Unit
) {
    private val context = view.context
    private val scaleGesture = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(detector: ScaleGestureDetector): Boolean {
            val factor = detector.scaleFactor
            move { zoom = (zoom * factor).coerceIn(0.55f, 4.5f) }
            return true
        }
    })
    private val dragGesture = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(event: MotionEvent): Boolean = true

        override fun onScroll(first: MotionEvent?, last: MotionEvent, dx: Float, dy: Float): Boolean {
            if (last.pointerCount != 1 || scaleGesture.isInProgress) return false
            val step = 180f / minOf(view.width, view.height).coerceAtLeast(1)
            move {
                yaw -= dx * step
                pitch = (pitch - dy * step).coerceIn(-89f, 89f)
            }
            return true
        }
    })

    fun onTouchEvent(event: MotionEvent): Boolean {
        scaleGesture.onTouchEvent(event)
        dragGesture.onTouchEvent(event)
        if (event.actionMasked == MotionEvent.ACTION_DOWN) view.parent?.requestDisallowInterceptTouchEvent(true)
        if (event.actionMasked == MotionEvent.ACTION_UP || event.actionMasked == MotionEvent.ACTION_CANCEL) {
            view.parent?.requestDisallowInterceptTouchEvent(false)
        }
        return true
    }
}

internal class ModelRenderer(
    private val load: () -> Glb, private val dark: Boolean, private val background: Int? = null,
    private val issue: (String) -> Unit
) : GLSurfaceView.Renderer {
    var pitch = 15f
    var yaw = -20f
    var zoom = 1f
    var spin = 0f
    var hop = 0f
    private var aspect = 1f
    private lateinit var glb: Glb
    private var program = 0
    private var matrixUniform = 0
    private var colorUniform = 0
    private val parts = mutableListOf<DrawPart>()
    private val projection = FloatArray(16)
    private val world = FloatArray(16)
    private val viewProjection = FloatArray(16)
    private val matrix = FloatArray(16)
    private val ids = IntArray(1)

    override fun onSurfaceCreated(unused: GL10?, config: EGLConfig?) {
        parts.clear()
        if (background != null) {
            glClearColor(Color.red(background) / 255f, Color.green(background) / 255f,
                Color.blue(background) / 255f, 1f)
        } else if (dark) glClearColor(0.09f, 0.13f, 0.13f, 1f) else glClearColor(0.87f, 0.91f, 0.89f, 1f)
        glEnable(GL_DEPTH_TEST)
        try {
            glb = load()
            program = glCreateProgram()
            val vertex = shader(GL_VERTEX_SHADER, VERTEX)
            val fragment = shader(GL_FRAGMENT_SHADER, FRAGMENT)
            glAttachShader(program, vertex)
            glAttachShader(program, fragment)
            glLinkProgram(program)
            glDeleteShader(vertex)
            glDeleteShader(fragment)
            glGetProgramiv(program, GL_LINK_STATUS, ids, 0)
            check(ids[0] == GL_TRUE)
            glUseProgram(program)
            glUniform1i(glGetUniformLocation(program, "atlas"), 0)
            matrixUniform = glGetUniformLocation(program, "mvp")
            colorUniform = glGetUniformLocation(program, "tint")
            glGetIntegerv(GL_MAX_TEXTURE_SIZE, ids, 0)
            val limit = minOf(ids[0], 2048)
            val textures = mutableMapOf<Int?, Int>()
            for (part in glb.parts) {
                val texture = textures.getOrPut(part.image) {
                    createTexture(part.image?.let(glb::image), limit)
                }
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
        } catch (_: Exception) {
            parts.clear()
            issue("Model tidak dapat dibuka di penampil 3D.")
        }
    }

    override fun onSurfaceChanged(unused: GL10?, width: Int, height: Int) {
        aspect = width.toFloat() / height.coerceAtLeast(1)
        glViewport(0, 0, width, height)
    }

    override fun onDrawFrame(unused: GL10?) {
        glClear(GL_COLOR_BUFFER_BIT or GL_DEPTH_BUFFER_BIT)
        if (parts.isEmpty()) return
        val verticalHalf = Math.toRadians(20.0)
        val half = minOf(verticalHalf, atan(tan(verticalHalf) * aspect.coerceAtLeast(0.01f)))
        val distance = 1.13f / sin(half).toFloat() / zoom
        Matrix.perspectiveM(projection, 0, 40f, aspect.coerceAtLeast(0.01f), 0.03f, distance + 5f)
        Matrix.setIdentityM(world, 0)
        Matrix.translateM(world, 0, 0f, hop, -distance)
        Matrix.rotateM(world, 0, pitch, 1f, 0f, 0f)
        Matrix.rotateM(world, 0, yaw + spin, 0f, 1f, 0f)
        val inverse = 1f / glb.radius
        Matrix.scaleM(world, 0, inverse, inverse, inverse)
        Matrix.translateM(world, 0, -glb.center[0], -glb.center[1], -glb.center[2])
        Matrix.multiplyMM(viewProjection, 0, projection, 0, world, 0)

        glUseProgram(program)
        glActiveTexture(GL_TEXTURE0)
        for ((vao, texture, part) in parts) {
            Matrix.multiplyMM(matrix, 0, viewProjection, 0, part.transform, 0)
            glUniformMatrix4fv(matrixUniform, 1, false, matrix, 0)
            glUniform4fv(colorUniform, 1, part.color, 0)
            glBindTexture(GL_TEXTURE_2D, texture)
            glBindVertexArray(vao)
            val index = part.indices
            if (index != null) glDrawElements(GL_TRIANGLES, index.count, index.component, 0)
            else glDrawArrays(GL_TRIANGLES, 0, part.position.count)
        }
        glBindVertexArray(0)
    }

    private fun shader(type: Int, source: String): Int {
        val shader = glCreateShader(type)
        glShaderSource(shader, source)
        glCompileShader(shader)
        glGetShaderiv(shader, GL_COMPILE_STATUS, ids, 0)
        check(ids[0] == GL_TRUE)
        return shader
    }

    private fun attribute(index: Int, components: Int, accessor: Glb.Accessor) {
        buffer(GL_ARRAY_BUFFER, accessor)
        glEnableVertexAttribArray(index)
        glVertexAttribPointer(index, components, accessor.component, accessor.normalized, accessor.stride, 0)
    }

    private fun buffer(target: Int, accessor: Glb.Accessor) {
        glGenBuffers(1, ids, 0)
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
in vec2 texcoord;
uniform sampler2D atlas;
uniform vec4 tint;
out vec4 color;
void main() {
    color = texture(atlas, texcoord) * tint;
}"""
    }
}
