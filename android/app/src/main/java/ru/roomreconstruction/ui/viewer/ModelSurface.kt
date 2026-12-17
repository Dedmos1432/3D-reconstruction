package ru.roomreconstruction.ui.viewer

import android.content.Context
import android.opengl.GLSurfaceView
import android.view.MotionEvent
import kotlin.math.hypot
import ru.roomreconstruction.domain.ModelScene

internal class ModelSurface(context: Context) : GLSurfaceView(context) {
    private lateinit var camera: OrbitCamera
    private lateinit var renderer: ModelRenderer
    private var tap = false
    private var lastX = 0f
    private var lastY = 0f
    private var span = 0f
    private var previousCount = 0

    fun bind(scene: ModelScene, orbit: OrbitCamera, frame: (Boolean) -> Unit) {
        camera = orbit
        renderer = ModelRenderer(scene, orbit) { success -> post { frame(success) } }
        setEGLContextClientVersion(3)
        setEGLConfigChooser(8, 8, 8, 0, 16, 0)
        setRenderer(renderer)
        renderMode = RENDERMODE_WHEN_DIRTY
    }

    fun reset() {
        queueEvent { camera.reset() }
        requestRender()
    }

    override fun onPause() {
        // Контекст не сохраняется. При возобновлении onSurfaceCreated загрузит ресурсы заново.
        queueEvent { renderer.release() }
        super.onPause()
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        val count = event.pointerCount
        if (event.actionMasked == MotionEvent.ACTION_DOWN) tap = true
        if (event.actionMasked == MotionEvent.ACTION_MOVE || count > 1) tap = false
        if (event.actionMasked == MotionEvent.ACTION_UP && tap) performClick()
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> parent.requestDisallowInterceptTouchEvent(true)
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL, MotionEvent.ACTION_POINTER_UP -> {
                previousCount = 0
                if (event.actionMasked != MotionEvent.ACTION_POINTER_UP) {
                    parent.requestDisallowInterceptTouchEvent(false)
                }
                return true
            }
        }
        val x = if (count == 1) event.x else (event.x + event.getX(1)) / 2
        val y = if (count == 1) event.y else (event.y + event.getY(1)) / 2
        val separation = if (count == 2) hypot(event.x - event.getX(1), event.y - event.getY(1)) else 0f
        if (event.actionMasked == MotionEvent.ACTION_MOVE && count == previousCount && width > 0 && height > 0) {
            val dx = (x - lastX) / height
            val dy = (y - lastY) / height
            val ratio = width.toFloat() / height
            if (count == 1) {
                queueEvent { camera.rotate(dx, dy) }
            } else if (count == 2 && span > 1f && separation > 1f) {
                val scale = separation / span
                queueEvent { camera.move(dx, dy, scale, ratio) }
            }
            requestRender()
        }
        lastX = x
        lastY = y
        span = separation
        previousCount = count
        return true
    }

    override fun performClick(): Boolean = super.performClick()
}
