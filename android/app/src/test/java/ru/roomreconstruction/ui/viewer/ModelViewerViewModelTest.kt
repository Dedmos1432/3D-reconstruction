package ru.roomreconstruction.ui.viewer

import androidx.lifecycle.SavedStateHandle
import java.nio.ByteBuffer
import java.nio.FloatBuffer
import java.nio.IntBuffer
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.flow.filterIsInstance
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import ru.roomreconstruction.domain.HistoryEntry
import ru.roomreconstruction.domain.ModelRepository
import ru.roomreconstruction.domain.ModelScene
import ru.roomreconstruction.domain.OpenedModel
import ru.roomreconstruction.domain.TexturedPart

@OptIn(ExperimentalCoroutinesApi::class)
class ModelViewerViewModelTest {
    @Before
    fun setUp() = Dispatchers.setMain(UnconfinedTestDispatcher())

    @After
    fun tearDown() = Dispatchers.resetMain()

    @Test
    fun cancelExportKeepsLoadedModelAndCamera() = runBlocking {
        val scene = ModelScene(
            listOf(TexturedPart(
                FloatBuffer.wrap(floatArrayOf(-2f, 1f, -4f, 1f, -1f, -4f, 0f, 1f, -4f)),
                FloatBuffer.allocate(6), IntBuffer.wrap(intArrayOf(0, 1, 2)), 0, FloatArray(4),
            )),
            emptyList(), "test",
        )
        val model = OpenedModel("p", "r", scene, ByteBuffer.allocate(0))
        var opens = 0
        var exports = 0
        val repository = object : ModelRepository {
            override fun history(project: String) = flowOf(emptyList<HistoryEntry>())
            override suspend fun open(project: String, run: String): OpenedModel {
                assertEquals("p", project)
                assertEquals("r", run)
                opens++
                return model
            }
            override suspend fun export(model: OpenedModel, destination: String) { exports++ }
        }
        val viewModel = ModelViewerViewModel(SavedStateHandle(mapOf("projectId" to "p", "runId" to "r")), repository)
        val loaded = withTimeout(5_000) { viewModel.state.filterIsInstance<ViewerState.Loaded>().first() }
        loaded.camera.rotate(0.2f, 0.1f)
        loaded.camera.move(0.1f, 0f, 1.5f, 0.8f)
        val frame = loaded.camera.frame(0.8f)
        viewModel.export(null)
        assertSame(loaded, viewModel.state.value)
        assertSame(model, loaded.model)
        assertEquals(frame, loaded.camera.frame(0.8f))
        assertFalse(viewModel.exporting.value)
        assertEquals(1, opens)
        assertEquals(0, exports)
    }
}
