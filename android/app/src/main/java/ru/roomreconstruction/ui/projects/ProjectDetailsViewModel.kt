package ru.roomreconstruction.ui.projects

import android.content.Context
import android.net.Uri
import androidx.compose.ui.graphics.asImageBitmap
import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.StartReconstructionUseCase
import ru.roomreconstruction.data.PhotoImageLoader
import ru.roomreconstruction.domain.ImportPhotosUseCase
import ru.roomreconstruction.domain.PhotoRepository
import ru.roomreconstruction.domain.ModelRepository
import ru.roomreconstruction.domain.PhotoException
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.PhotoSource
import ru.roomreconstruction.domain.ProjectRepository
import ru.roomreconstruction.domain.ReconstructionRepository

internal data class ImportState(
    val total: Int = 0,
    val processed: Int = 0,
    val accepted: Int = 0,
    val restored: Int = 0,
    val outcomes: List<PhotoResult> = emptyList(),
) {
    val busy get() = processed < total

    fun next(result: PhotoResult) = copy(
        processed = processed + 1,
        accepted = if (result.accepted) accepted + 1 else accepted,
        restored = if (result == PhotoResult.RESTORED) restored + 1 else restored,
        outcomes = outcomes + result,
    )
}

@HiltViewModel
internal class ProjectDetailsViewModel @Inject constructor(
    savedStateHandle: SavedStateHandle,
    repository: ProjectRepository,
    models: ModelRepository,
    private val photos: PhotoRepository,
    private val images: PhotoImageLoader,
    private val startReconstruction: StartReconstructionUseCase,
    private val reconstruction: ReconstructionRepository,
    private val importPhotos: ImportPhotosUseCase,
    @param:ApplicationContext private val context: Context,
) : ViewModel() {
    val projectId = checkNotNull(savedStateHandle.get<String>("projectId"))
    val history = observe(models.history(projectId))
    val details = observe(repository.observeDetails(projectId))
    val excluded = observe(photos.observeExcluded(projectId))
    private val currentImport = MutableStateFlow(ImportState())
    val importing = currentImport.asStateFlow()
    private val updateFailed = MutableStateFlow<Int?>(null)
    val inclusionError = updateFailed.asStateFlow()

    private val starting = MutableStateFlow(false)
    val isStarting = starting.asStateFlow()
    private val launchFailure = MutableStateFlow<Int?>(null)
    val launchError = launchFailure.asStateFlow()
    private val started = Channel<String>(Channel.BUFFERED)
    val startedRuns = started.receiveAsFlow()
    private var refreshJob: Job? = null
    private val refreshFailed = MutableStateFlow(false)
    val historyRefreshFailed = refreshFailed.asStateFlow()

    fun refresh() {
        if (refreshJob?.isActive == true) return
        refreshJob = viewModelScope.launch {
            refreshFailed.value = try {
                !reconstruction.refreshProject(projectId)
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                true
            }
        }
    }

    fun networkDenied() {
        launchFailure.value = R.string.network_denied
    }

    fun start() {
        if (!starting.compareAndSet(false, true)) return
        launchFailure.value = null
        viewModelScope.launch {
            try {
                started.send(startReconstruction(projectId))
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                launchFailure.value = R.string.start_failed
            } finally {
                starting.value = false
            }
        }
    }

    fun importSelection(uris: List<Uri>) {
        add(uris.map { uri ->
            PhotoSource.fromStream {
                if (uri.scheme == "content") context.contentResolver.openInputStream(uri) else null
            }
        })
    }

    fun add(sources: List<PhotoSource>) {
        if (sources.isEmpty() || currentImport.value.busy) return
        currentImport.value = ImportState(total = sources.size)
        viewModelScope.launch {
            importPhotos(projectId, sources).collect { result ->
                currentImport.value = currentImport.value.next(result)
            }
        }
    }

    fun dismissReport() {
        if (!currentImport.value.busy) currentImport.value = ImportState()
        updateFailed.value = null
    }

    fun setIncluded(id: String, included: Boolean) {
        viewModelScope.launch {
            try {
                photos.setIncluded(projectId, id, included)
            } catch (error: CancellationException) {
                throw error
            } catch (error: PhotoException) {
                updateFailed.value = error.reason.message()
            } catch (_: Exception) {
                updateFailed.value = R.string.update_error
            }
        }
    }

    suspend fun image(id: String, thumbnail: Boolean) =
        images.load(projectId, id, thumbnail)?.asImageBitmap()
}
