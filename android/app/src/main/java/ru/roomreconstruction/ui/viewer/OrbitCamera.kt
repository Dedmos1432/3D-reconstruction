package ru.roomreconstruction.ui.viewer

import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.sin
import ru.roomreconstruction.domain.ModelScene

/** Первая камера M6 находится в начале координат и смотрит вдоль −Z. */
internal class OrbitCamera(scene: ModelScene) {
    private var x = 0f
    private var y = 0f
    private var z = 0f
    private var yaw = 0f
    private var pitch = 0f
    private var zoom = 1f
    private val depth: Float
    private val extent: Float
    private val halfWidth: Float
    private val halfHeight: Float

    init {
        val depths = mutableListOf<Float>()
        var radius = 0f
        var horizontal = 0f
        var vertical = 0f
        for (part in scene.parts) {
            val p = part.positions
            val step = max(1, p.limit() / 3 / 4096)
            for (i in 0 until p.limit() step 3) {
                val px = abs(p[i])
                val py = abs(p[i + 1])
                val distance = -p[i + 2]
                radius = maxOf(radius, px, py, abs(distance))
                if (distance > 0f) {
                    horizontal = max(horizontal, px / distance)
                    vertical = max(vertical, py / distance)
                    if ((i / 3) % step == 0) depths.add(distance)
                }
            }
        }
        require(radius > 0)
        depths.sort()
        depth = depths.getOrNull(depths.size / 2) ?: radius
        extent = radius
        halfWidth = horizontal.coerceIn(0.04f, 1.3f)
        halfHeight = vertical.coerceIn(0.04f, 1.3f)
        reset()
    }

    fun reset() {
        yaw = 0f
        pitch = 0f
        zoom = 1f
        x = 0f
        y = 0f
        z = -depth
    }

    fun rotate(dx: Float, dy: Float) {
        yaw -= dx * 4f
        pitch = (pitch + dy * 4f).coerceIn(-1.55f, 1.55f)
    }

    private fun tangent(aspect: Float) = 1.08f * max(halfHeight, halfWidth / aspect)

    fun move(dx: Float, dy: Float, scale: Float, aspect: Float) {
        val factor = 2f * tangent(aspect) * depth / zoom
        // Смещение в плоскости экрана относительно текущих осей камеры.
        x -= factor * (dx * cos(yaw) + dy * sin(pitch) * sin(yaw))
        y += factor * dy * cos(pitch)
        z += factor * (dx * sin(yaw) - dy * sin(pitch) * cos(yaw))
        zoom = (zoom * scale).coerceIn(0.1f, 24f)
    }

    fun frame(aspect: Float): Frame {
        val distance = depth / zoom
        return Frame(
            x + distance * sin(yaw) * cos(pitch),
            y + distance * sin(pitch),
            z + distance * cos(yaw) * cos(pitch),
            x, y, z, tangent(aspect), depth * 0.001f, extent * 8f + distance,
        )
    }

    data class Frame(
        val eyeX: Float, val eyeY: Float, val eyeZ: Float,
        val targetX: Float, val targetY: Float, val targetZ: Float,
        val tangent: Float, val near: Float, val far: Float,
    )
}
