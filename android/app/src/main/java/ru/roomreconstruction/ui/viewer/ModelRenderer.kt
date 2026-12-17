package ru.roomreconstruction.ui.viewer

import android.graphics.BitmapFactory
import android.opengl.GLES30.*
import android.opengl.GLSurfaceView
import android.opengl.GLUtils
import android.opengl.Matrix
import java.nio.Buffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import ru.roomreconstruction.domain.ModelScene

/** Все операции с GPU, включая загрузку атласов, выполняются в потоке EGL. */
internal class ModelRenderer(
    private val scene: ModelScene,
    private val camera: OrbitCamera,
    private val onFrame: (Boolean) -> Unit,
) : GLSurfaceView.Renderer {
    private var program = 0
    private val textures = IntArray(scene.atlases.size)
    private val buffers = IntArray(scene.parts.size * 3)
    private var aspect = 1f
    private var firstFrame = true
    private val projection = FloatArray(16)
    private val view = FloatArray(16)
    private val matrix = FloatArray(16)

    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        program = 0
        textures.fill(0)
        buffers.fill(0)
        firstFrame = true
        try {
            glClearColor(0.065f, 0.115f, 0.135f, 1f)
            glEnable(GL_DEPTH_TEST)
            program = glCreateProgram()
            shader(GL_VERTEX_SHADER, VERTEX)
            shader(GL_FRAGMENT_SHADER, FRAGMENT)
            glLinkProgram(program)
            val status = IntArray(1)
            glGetProgramiv(program, GL_LINK_STATUS, status, 0)
            check(status[0] == GL_TRUE)
            glGenTextures(textures.size, textures, 0)
            glGetIntegerv(GL_MAX_TEXTURE_SIZE, status, 0)
            scene.atlases.forEachIndexed { index, bytes ->
                val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options)
                options.inJustDecodeBounds = false
                options.inSampleSize = 1
                val limit = minOf(4096, status[0])
                check(limit > 0)
                while (maxOf(options.outWidth, options.outHeight) / options.inSampleSize > limit) {
                    options.inSampleSize *= 2
                }
                val bitmap = checkNotNull(BitmapFactory.decodeByteArray(bytes, 0, bytes.size, options))
                try {
                    glBindTexture(GL_TEXTURE_2D, textures[index])
                    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR_MIPMAP_LINEAR)
                    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
                    GLUtils.texImage2D(GL_TEXTURE_2D, 0, bitmap, 0)
                    glGenerateMipmap(GL_TEXTURE_2D)
                } finally {
                    bitmap.recycle()
                }
            }
            glGenBuffers(buffers.size, buffers, 0)
            scene.parts.forEachIndexed { i, part ->
                upload(3 * i, part.positions)
                upload(3 * i + 1, part.uv)
                upload(3 * i + 2, part.indices, GL_ELEMENT_ARRAY_BUFFER)
            }
            check(glGetError() == GL_NO_ERROR)
        } catch (_: Exception) {
            release()
            onFrame(false)
        } catch (_: OutOfMemoryError) {
            release()
            onFrame(false)
        }
    }

    private fun shader(type: Int, source: String) {
        val id = glCreateShader(type)
        try {
            glShaderSource(id, source)
            glCompileShader(id)
            val status = IntArray(1)
            glGetShaderiv(id, GL_COMPILE_STATUS, status, 0)
            check(status[0] == GL_TRUE)
            glAttachShader(program, id)
        } finally {
            glDeleteShader(id)
        }
    }

    private fun upload(index: Int, data: Buffer, target: Int = GL_ARRAY_BUFFER) {
        glBindBuffer(target, buffers[index])
        glBufferData(target, data.remaining() * 4, data, GL_STATIC_DRAW)
    }

    override fun onSurfaceChanged(gl: GL10?, width: Int, height: Int) {
        glViewport(0, 0, width, height)
        aspect = width.coerceAtLeast(1).toFloat() / height.coerceAtLeast(1)
    }

    override fun onDrawFrame(gl: GL10?) {
        if (program == 0) return
        glClear(GL_COLOR_BUFFER_BIT or GL_DEPTH_BUFFER_BIT)
        val f = camera.frame(aspect)
        val top = f.near * f.tangent
        val right = top * aspect
        Matrix.frustumM(projection, 0, -right, right, -top, top, f.near, f.far)
        Matrix.setLookAtM(view, 0, f.eyeX, f.eyeY, f.eyeZ, f.targetX, f.targetY, f.targetZ, 0f, 1f, 0f)
        Matrix.multiplyMM(matrix, 0, projection, 0, view, 0)
        glUseProgram(program)
        glUniformMatrix4fv(glGetUniformLocation(program, "mvp"), 1, false, matrix, 0)
        glEnableVertexAttribArray(0)
        glEnableVertexAttribArray(1)
        scene.parts.forEachIndexed { i, part ->
            glBindTexture(GL_TEXTURE_2D, textures[part.atlas])
            glUniform4fv(glGetUniformLocation(program, "tint"), 1, part.tint, 0)
            glBindBuffer(GL_ARRAY_BUFFER, buffers[3 * i])
            glVertexAttribPointer(0, 3, GL_FLOAT, false, 0, 0)
            glBindBuffer(GL_ARRAY_BUFFER, buffers[3 * i + 1])
            glVertexAttribPointer(1, 2, GL_FLOAT, false, 0, 0)
            glBindBuffer(GL_ELEMENT_ARRAY_BUFFER, buffers[3 * i + 2])
            glDrawElements(GL_TRIANGLES, part.indices.limit(), GL_UNSIGNED_INT, 0)
        }
        if (glGetError() != GL_NO_ERROR) {
            release()
            onFrame(false)
        } else if (firstFrame) {
            firstFrame = false
            onFrame(true)
        }
    }

    fun release() {
        if (program == 0) return
        glDeleteBuffers(buffers.size, buffers, 0)
        glDeleteTextures(textures.size, textures, 0)
        glUseProgram(0)
        glDeleteProgram(program)
        program = 0
    }

    private companion object {
        const val VERTEX = """#version 300 es
            layout(location=0) in vec3 position;
            layout(location=1) in vec2 texCoord;
            uniform mat4 mvp;
            out vec2 uv;
            void main() {
                gl_Position = mvp * vec4(position, 1.0);
                uv = texCoord;
            }"""
        // Освещение уже присутствует на фотографиях. Верхняя строка атласа соответствует v=0.
        const val FRAGMENT = """#version 300 es
            precision highp float;
            uniform sampler2D atlas;
            uniform vec4 tint;
            in vec2 uv;
            out vec4 color;
            void main() {
                color = texture(atlas, uv) * tint;
            }"""
    }
}
