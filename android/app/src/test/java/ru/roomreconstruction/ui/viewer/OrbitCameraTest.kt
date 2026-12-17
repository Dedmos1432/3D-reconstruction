package ru.roomreconstruction.ui.viewer

import java.nio.FloatBuffer
import java.nio.IntBuffer
import org.junit.Assert.*
import org.junit.Test
import ru.roomreconstruction.domain.ModelScene
import ru.roomreconstruction.domain.TexturedPart

class OrbitCameraTest {
    private val camera = OrbitCamera(
        ModelScene(
            listOf(
                TexturedPart(
                    FloatBuffer.wrap(floatArrayOf(-2f, 1f, -4f, 1f, -1f, -4f, 0f, 1f, -4f)),
                    FloatBuffer.allocate(6), IntBuffer.wrap(intArrayOf(0, 1, 2)), 0, FloatArray(4),
                ),
            ),
            emptyList(),
            "",
        ),
    )

    @Test
    fun orbitZoomPanAndReset() {
        val initial = camera.frame(0.6f)
        assertEquals(0f, initial.eyeZ, 0.0001f)
        camera.move(0f, 0f, 2f, 0.6f)
        assertEquals(-2f, camera.frame(0.6f).eyeZ, 0.0001f)
        camera.move(0f, 0f, 0.5f, 0.6f)
        assertEquals(initial, camera.frame(0.6f))
        camera.rotate(0.17f, -0.2f)
        val rotated = camera.frame(0.6f)
        assertNotEquals(initial.eyeX, rotated.eyeX)
        assertNotEquals(initial.eyeY, rotated.eyeY)
        assertEquals(initial.targetZ, rotated.targetZ)
        camera.move(0.2f, 0.3f, 1f, 0.6f)
        val shifted = camera.frame(0.6f)
        assertNotEquals(rotated.targetX, shifted.targetX)
        assertEquals(rotated.eyeX - rotated.targetX, shifted.eyeX - shifted.targetX, 0.0001f)
        camera.reset()
        assertEquals(initial, camera.frame(0.6f))
    }

    @Test
    fun firstFrameFitsPortraitAndLandscape() {
        for (aspect in listOf(0.5f, 2f)) {
            val frame = camera.frame(aspect)
            assertTrue(frame.tangent * aspect * 4 > 2)
            assertTrue(frame.tangent * 4 > 1)
            assertTrue(frame.near > 0 && frame.far > 4)
        }
    }
}
