package ru.roomreconstruction.ui.projects

import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import ru.roomreconstruction.data.PhotoImageLoader
import ru.roomreconstruction.domain.ModelRepository
import ru.roomreconstruction.domain.ReconstructionRepository

@HiltViewModel
internal class RunStatusViewModel @Inject constructor(
    saved: SavedStateHandle,
    models: ModelRepository,
    private val reconstruction: ReconstructionRepository,
    private val images: PhotoImageLoader,
) : ViewModel() {
    private val projectId = checkNotNull(saved.get<String>("projectId"))
    private val runId = checkNotNull(saved.get<String>("runId"))
    val entry = observe(models.history(projectId).map { rows -> rows.find { it.run.id == runId } })
    private val updating = MutableStateFlow(false)
    val refreshing = updating.asStateFlow()
    private val failed = MutableStateFlow(false)
    val refreshFailed = failed.asStateFlow()

    fun refresh() {
        val state = entry.value
        if (state is LoadState.Content && state.value?.run?.status?.active != true) return
        if (!updating.compareAndSet(false, true)) return
        viewModelScope.launch {
            try {
                reconstruction.refresh(projectId, runId)
                failed.value = false
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                failed.value = true
            } finally {
                updating.value = false
            }
        }
    }

    suspend fun image(id: String, thumbnail: Boolean) = images.load(projectId, id, thumbnail)?.asImageBitmap()
}
