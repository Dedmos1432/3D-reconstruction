package ru.roomreconstruction.ui.projects

import androidx.lifecycle.SavedStateHandle
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import dagger.hilt.android.lifecycle.HiltViewModel
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch
import ru.roomreconstruction.domain.CleanupPendingException
import ru.roomreconstruction.domain.CreateProjectUseCase
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectRepository

sealed interface LoadState<out T> {
    data object Loading : LoadState<Nothing>
    data class Content<T>(val value: T) : LoadState<T>
    data object ReadError : LoadState<Nothing>
}

private fun <T> ViewModel.observe(source: Flow<T>): StateFlow<LoadState<T>> =
    source.map<T, LoadState<T>> { LoadState.Content(it) }
        .catch { emit(LoadState.ReadError) }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), LoadState.Loading)

sealed interface ProjectChange {
    data class Created(val projectId: String) : ProjectChange
    data object Deleted : ProjectChange
}

enum class DialogError { CREATE, DELETE, CLEANUP }

data class ProjectDialog(
    val deletionTarget: Project? = null,
    val busy: Boolean = false,
    val error: DialogError? = null,
)

@HiltViewModel
class ProjectsViewModel @Inject constructor(
    private val repository: ProjectRepository,
    private val createProject: CreateProjectUseCase,
) : ViewModel() {
    val projects = observe(repository.observeProjects())
    private val currentDialog = MutableStateFlow<ProjectDialog?>(null)
    val dialog = currentDialog.asStateFlow()
    private val changes = Channel<ProjectChange>(Channel.BUFFERED)
    val projectChanges = changes.receiveAsFlow()

    fun requestCreation() {
        currentDialog.compareAndSet(null, ProjectDialog())
    }

    fun requestDeletion(project: Project) {
        currentDialog.compareAndSet(null, ProjectDialog(deletionTarget = project))
    }

    fun dismiss() {
        val state = currentDialog.value ?: return
        if (state.busy) return
        currentDialog.value = null
        if (state.error == DialogError.CLEANUP) changes.trySend(ProjectChange.Deleted)
    }

    fun confirm(name: String) {
        val state = currentDialog.value ?: return
        val target = state.deletionTarget
        if (state.busy || state.error == DialogError.CLEANUP || (target == null && name.isBlank())) return
        currentDialog.value = state.copy(busy = true, error = null)
        viewModelScope.launch {
            try {
                val change = if (target == null) {
                    ProjectChange.Created(createProject(name).id)
                } else {
                    repository.delete(target.id)
                    ProjectChange.Deleted
                }
                currentDialog.value = null
                changes.send(change)
            } catch (error: CancellationException) {
                throw error
            } catch (_: CleanupPendingException) {
                currentDialog.value = state.copy(error = DialogError.CLEANUP)
            } catch (_: Exception) {
                currentDialog.value = state.copy(
                    error = if (target == null) DialogError.CREATE else DialogError.DELETE,
                )
            }
        }
    }
}

@HiltViewModel
class ProjectDetailsViewModel @Inject constructor(
    savedStateHandle: SavedStateHandle,
    repository: ProjectRepository,
) : ViewModel() {
    private val projectId = checkNotNull(savedStateHandle.get<String>("projectId"))
    val details = observe(repository.observeDetails(projectId))
}
