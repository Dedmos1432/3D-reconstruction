package ru.roomreconstruction.data

import javax.inject.Inject
import javax.inject.Singleton
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import ru.roomreconstruction.data.local.ProjectDao
import ru.roomreconstruction.data.local.ProjectDetailsRow
import ru.roomreconstruction.data.local.ProjectEntity
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.CleanupPendingException
import ru.roomreconstruction.domain.Photo
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectDetails
import ru.roomreconstruction.domain.ProjectRepository
import ru.roomreconstruction.domain.ProjectSummary
import ru.roomreconstruction.domain.ReconstructionModel
import ru.roomreconstruction.domain.ReconstructionRun

@Singleton
internal class RoomProjectRepository @Inject constructor(
    private val dao: ProjectDao,
    private val files: ProjectFiles,
) : ProjectRepository {
    private val writes = Mutex()
    private var recovered = false

    private suspend fun recoverIfNeeded() {
        if (!recovered) {
            files.recover(dao::exists)
            recovered = true
        }
    }

    override fun observeProjects(): Flow<List<ProjectSummary>> = flow {
        writes.withLock { recoverIfNeeded() }
        emitAll(dao.observeProjects().map { rows ->
            rows.map { ProjectSummary(it.project.toDomain(), it.photoCount, it.lastStatus) }
        })
    }.flowOn(Dispatchers.IO)

    override fun observeDetails(projectId: String): Flow<ProjectDetails?> = flow {
        writes.withLock { recoverIfNeeded() }
        emitAll(dao.observeDetails(projectId).map { it?.toDomain() })
    }.flowOn(Dispatchers.IO)

    override suspend fun create(project: Project) = withContext(Dispatchers.IO) {
        writes.withLock {
            recoverIfNeeded()
            withContext(NonCancellable) {
                files.create(project.id)
                try {
                    dao.insert(ProjectEntity(project.id, project.name))
                } catch (error: Exception) {
                    files.remove(files.directory(project.id))
                    throw error
                }
            }
        }
    }

    override suspend fun delete(projectId: String) = withContext(Dispatchers.IO) {
        writes.withLock {
            recoverIfNeeded()
            withContext(NonCancellable) {
                check(dao.exists(projectId))
                // После прерывания процесса наличие строки определяет, вернуть папку или очистить.
                val pending = files.stageDeletion(projectId)
                try {
                    check(dao.delete(projectId) == 1)
                } catch (error: Exception) {
                    recovered = false
                    if (pending != null) files.restore(projectId, pending)
                    throw error
                }
                if (pending != null) {
                    try {
                        files.remove(pending)
                    } catch (error: Exception) {
                        recovered = false
                        throw CleanupPendingException(error)
                    }
                }
            }
        }
    }
}

private fun ProjectEntity.toDomain() = Project(id, name)

private fun ProjectDetailsRow.toDomain() = ProjectDetails(
    project = project.toDomain(),
    photos = photos.map { Photo(it.id, it.width, it.height, it.orientation) },
    latestRun = latestRun?.let {
        ReconstructionRun(it.id, it.createdAt, it.status, it.currentStage, it.processingParameters, it.errorMessage)
    },
    latestModel = latestModel?.let { ReconstructionModel(it.id, it.runId) },
)
