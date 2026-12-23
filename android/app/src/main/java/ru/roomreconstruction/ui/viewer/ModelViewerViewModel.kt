package ru.roomreconstruction.ui.viewer

import android.net.Uri
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.MissingModel
import ru.roomreconstruction.domain.ModelRepository
import ru.roomreconstruction.domain.OpenedModel

internal sealed interface ViewerState {
    data object Loading : ViewerState
    class Error(val message: Int) : ViewerState
    class Loaded(val model: OpenedModel, val camera: OrbitCamera) : ViewerState {
        val scene get() = model.scene
    }
}

@HiltViewModel
internal class ModelViewerViewModel @Inject constructor(
    saved: SavedStateHandle,
    private val models: ModelRepository,
) : ViewModel() {
    private val projectId = checkNotNull(saved.get<String>("projectId"))
    private val runId = checkNotNull(saved.get<String>("runId"))
    val filename = "model-$runId.glb"
    private val current = MutableStateFlow<ViewerState>(ViewerState.Loading)
    val state = current.asStateFlow()
    private val saving = MutableStateFlow(false)
    val exporting = saving.asStateFlow()
    private val notice = MutableStateFlow<Int?>(null)
    val message = notice.asStateFlow()

    init {
        load()
    }

    fun load() {
        current.value = ViewerState.Loading
        viewModelScope.launch {
            current.value = try {
                val model = models.open(projectId, runId)
                withContext(Dispatchers.Default) { ViewerState.Loaded(model, OrbitCamera(model.scene)) }
            } catch (error: CancellationException) {
                throw error
            } catch (_: MissingModel) {
                ViewerState.Error(R.string.model_missing)
            } catch (_: OutOfMemoryError) {
                ViewerState.Error(R.string.viewer_memory)
            } catch (_: Exception) {
                ViewerState.Error(R.string.model_corrupt)
            }
        }
    }

    fun export(uri: Uri?) {
        val loaded = current.value as? ViewerState.Loaded ?: return
        if (uri == null || !saving.compareAndSet(false, true)) return
        viewModelScope.launch {
            try {
                models.export(loaded.model, uri.toString())
                notice.value = R.string.export_done
            } catch (error: CancellationException) {
                throw error
            } catch (_: MissingModel) {
                notice.value = R.string.model_missing
            } catch (_: OutOfMemoryError) {
                notice.value = R.string.export_failed
            } catch (_: Exception) {
                notice.value = R.string.export_failed
            } finally {
                saving.value = false
            }
        }
    }

    fun showMessage(id: Int?) {
        notice.value = id
    }
}
