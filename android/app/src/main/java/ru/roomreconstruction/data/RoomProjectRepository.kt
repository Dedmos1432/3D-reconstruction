package ru.roomreconstruction.data

import java.io.DataInputStream
import java.io.File
import java.security.DigestOutputStream
import java.security.MessageDigest
import java.util.UUID
import javax.inject.Inject
import javax.inject.Singleton
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import ru.roomreconstruction.data.local.JpegImages
import ru.roomreconstruction.data.local.PhotoEntity
import ru.roomreconstruction.data.local.ProjectDao
import ru.roomreconstruction.data.local.ProjectDetailsRow
import ru.roomreconstruction.data.local.ProjectEntity
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.CleanupPendingException
import ru.roomreconstruction.domain.Photo
import ru.roomreconstruction.domain.PhotoException
import ru.roomreconstruction.domain.PhotoRepository
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.PhotoSource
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
) : ProjectRepository, PhotoRepository {
    private val writes = Mutex()
    private var recovered = false

    private suspend fun recoverIfNeeded() {
        if (!recovered) {
            files.recover(dao::exists)
            recovered = true
        }
    }

    // Та же критическая секция для публикации модели, восстановления и удаления проекта.
    internal suspend fun <T> withProjectWrite(action: suspend () -> T): T =
        withContext(Dispatchers.IO) {
            writes.withLock {
                recoverIfNeeded()
                withContext(NonCancellable) { action() }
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

    override fun observeExcluded(projectId: String): Flow<List<Photo>> =
        dao.observeExcluded(projectId).map { rows ->
            rows.map { Photo(it.id, it.width, it.height, it.orientation) }
        }.flowOn(Dispatchers.IO)

    override suspend fun setIncluded(projectId: String, photoId: String, included: Boolean) {
        withContext(Dispatchers.IO) {
            writes.withLock {
                recoverIfNeeded()
                if (included) {
                    val photo = checkNotNull(dao.photo(projectId, photoId))
                    val digest = MessageDigest.getInstance("SHA-256")
                    files.photoFile(projectId, photo.filePath).forEachBlock { buffer, count ->
                        digest.update(buffer, 0, count)
                    }
                    check(digest.digest().toHexString() == photo.contentHash)
                }
                check(dao.setIncluded(projectId, photoId, included) == 1)
            }
        }
    }

    override suspend fun importPhoto(projectId: String, source: PhotoSource): PhotoResult =
        withContext(Dispatchers.IO) {
            try {
                writes.withLock {
                    recoverIfNeeded()
                    check(dao.exists(projectId))
                    savePhoto(projectId, source)
                }
            } catch (error: CancellationException) {
                throw error
            } catch (error: PhotoException) {
                error.reason
            } catch (_: Exception) {
                PhotoResult.STORAGE_ERROR
            }
        }

    private suspend fun savePhoto(projectId: String, source: PhotoSource): PhotoResult {
        val id = UUID.randomUUID().toString()
        val path = "photos/$id.jpg"
        val previewPath = "thumbnails/$id.jpg"
        val original = files.photoFile(projectId, path)
        val thumbnail = files.photoFile(projectId, previewPath)
        val digest = MessageDigest.getInstance("SHA-256")
        check(original.createNewFile())
        var thumbnailCreated = false
        var saved = false
        try {
            original.outputStream().use { output ->
                val hashed = DigestOutputStream(output, digest)
                source.writeTo(hashed)
                hashed.flush()
                output.fd.sync()
            }
            val hash = digest.digest().toHexString()
            val existing = dao.findByHash(projectId, hash)
            if (existing != null) {
                val stored = files.photoFile(projectId, existing.filePath)
                if (!original.sameBytes(stored)) return PhotoResult.CONFLICT
                if (existing.isIncluded) return PhotoResult.DUPLICATE
                check(dao.setIncluded(projectId, existing.id, true) == 1)
                return PhotoResult.RESTORED
            }

            thumbnailCreated = thumbnail.createNewFile()
            check(thumbnailCreated)
            val image = JpegImages.createThumbnail(original, thumbnail)
            currentCoroutineContext().ensureActive()
            // Отмена не должна удалить файлы уже зарегистрированной строки.
            withContext(NonCancellable) {
                dao.insertPhoto(
                    PhotoEntity(id, projectId, path, previewPath, image.width, image.height, image.orientation, hash),
                )
                saved = true
            }
            return PhotoResult.ADDED
        } finally {
            if (!saved) {
                original.delete()
                if (thumbnailCreated) thumbnail.delete()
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

private fun File.sameBytes(other: File): Boolean {
    if (length() != other.length()) return false
    inputStream().use { left ->
        DataInputStream(other.inputStream()).use { right ->
            val a = ByteArray(DEFAULT_BUFFER_SIZE)
            val b = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val count = left.read(a)
                if (count < 0) return right.read() == -1
                right.readFully(b, 0, count)
                for (i in 0 until count) if (a[i] != b[i]) return false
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
