package ru.roomreconstruction.data

import java.io.DataInputStream
import java.io.File
import java.io.IOException
import java.io.OutputStream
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
import ru.roomreconstruction.data.remote.ProjectRemote
import ru.roomreconstruction.domain.CleanupPendingException
import ru.roomreconstruction.domain.MAX_PHOTOS
import ru.roomreconstruction.domain.MAX_PHOTO_BYTES
import ru.roomreconstruction.domain.validProjectName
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
    private val remote: ProjectRemote? = null,
    private val scheduler: DeletionScheduler? = null,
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
        require(validProjectName(project.name))
        writes.withLock {
            recoverIfNeeded()
            withContext(NonCancellable) {
                check(dao.deletion(project.id) == null)
                files.create(project.id)
                try {
                    dao.insert(ProjectEntity(project.id, project.name.trim()))
                } catch (error: Exception) {
                    files.remove(files.directory(project.id))
                    throw error
                }
            }
        }
        try {
            remote?.ensure(project)
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            // Создание на телефоне не зависит от связи. Перед отправкой снова проверяем проект.
        }
        Unit
    }

    override fun observeExcluded(projectId: String): Flow<List<Photo>> =
        dao.observeExcluded(projectId).map { rows ->
            rows.map { Photo(it.id, it.width, it.height, it.orientation) }
        }.flowOn(Dispatchers.IO)

    override suspend fun setIncluded(projectId: String, photoId: String, included: Boolean) {
        withContext(Dispatchers.IO) {
            writes.withLock {
                recoverIfNeeded()
                val photo = checkNotNull(dao.photo(projectId, photoId))
                if (photo.isIncluded == included) return@withLock
                if (included) {
                    checkSpace(projectId)
                    val digest = MessageDigest.getInstance("SHA-256")
                    files.photoFile(projectId, photo.filePath).forEachBlock { buffer, count ->
                        digest.update(buffer, 0, count)
                    }
                    check(digest.digest().toHexString() == photo.contentHash)
                    val file = files.photoFile(projectId, photo.filePath)
                    JpegImages.validate(file)
                    upload(projectId, photo.id, file)?.let { check(it == photo.id) }
                } else {
                    try {
                        remote?.exclude(projectId, photoId)
                    } catch (_: IOException) {
                        // Состав следующего запуска берётся из Room даже при отсутствии сети.
                    }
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

    /** Досылаем снимки локального режима только пока набор на телефоне не менялся. */
    internal suspend fun syncSelection(projectId: String, photos: List<UploadPhoto>): Boolean =
        withContext(Dispatchers.IO) {
            writes.withLock {
                val server = checkNotNull(remote)
                val expected = photos.map { it.id }.toSet()
                val included = dao.includedIds(projectId).toSet()
                if (included != expected) return@withLock false
                val project = Project(projectId, dao.projectName(projectId))
                if (!validProjectName(project.name)) return@withLock false
                val active = server.ensure(project)
                val excluded = dao.excludedIds(projectId)
                // Не исключаем из проекта неизвестные клиенту кадры.
                if ((active - expected).any { it !in excluded }) return@withLock false
                for (id in active - expected) server.exclude(projectId, id)
                for (photo in photos) {
                    if (photo.id in active) continue
                    val id = server.upload(project, photo.id, photo.file, emptyList()) ?: throw IOException()
                    if (id != photo.id) return@withLock false
                }
                true
            }
        }

    private suspend fun checkSpace(projectId: String) {
        if (dao.includedCount(projectId) >= MAX_PHOTOS) throw PhotoException(PhotoResult.FULL)
    }

    private suspend fun upload(projectId: String, id: String, file: File): String? {
        if (remote == null) return id
        val name = dao.projectName(projectId)
        // Старые названия, выходящие за новые границы, не меняем автоматически.
        if (!validProjectName(name)) return null
        return remote.upload(Project(projectId, name), id, file, dao.excludedIds(projectId))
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
                val limited = LimitedPhotoOutput(hashed)
                try {
                    source.writeTo(limited)
                } catch (error: CancellationException) {
                    throw error
                } catch (error: Exception) {
                    // CameraX оборачивает ошибку записи в ImageCaptureException.
                    if (limited.exceeded) throw PhotoException(PhotoResult.TOO_LARGE)
                    throw error
                }
                hashed.flush()
                output.fd.sync()
            }
            val image = JpegImages.validate(original)
            val hash = digest.digest().toHexString()
            val existing = dao.findByHash(projectId, hash)
            if (existing != null) {
                val stored = files.photoFile(projectId, existing.filePath)
                if (!original.sameBytes(stored)) return PhotoResult.CONFLICT
                if (existing.isIncluded) return PhotoResult.DUPLICATE
                checkSpace(projectId)
                val key = upload(projectId, existing.id, original)
                check(key == null || key == existing.id)
                check(dao.setIncluded(projectId, existing.id, true) == 1)
                return if (key == null) PhotoResult.LOCAL_ONLY else PhotoResult.RESTORED
            }

            checkSpace(projectId)
            thumbnailCreated = thumbnail.createNewFile()
            check(thumbnailCreated)
            JpegImages.createThumbnail(original, thumbnail, image)
            val key = upload(projectId, id, original)
            currentCoroutineContext().ensureActive()
            // Отмена не должна удалить файлы уже зарегистрированной строки.
            withContext(NonCancellable) {
                dao.insertPhoto(
                    PhotoEntity(key ?: id, projectId, path, previewPath, image.width, image.height, image.orientation, hash),
                )
                saved = true
            }
            return if (key == null) PhotoResult.LOCAL_ONLY else PhotoResult.ADDED
        } finally {
            if (!saved) {
                original.delete()
                if (thumbnailCreated) thumbnail.delete()
            }
        }
    }

    override suspend fun delete(projectId: String) = withContext(Dispatchers.IO + NonCancellable) {
        withProjectWrite { dao.retire(projectId) }
        try {
            cleanProject(projectId)
        } catch (error: Exception) {
            // Даже при отказе WorkManager запись Room останется до следующего старта.
            runCatching { scheduler?.schedule(projectId) }
            throw CleanupPendingException(error)
        }
    }

    suspend fun resumeDeletions() {
        for (entry in dao.deletions()) scheduler?.schedule(entry.projectId)
    }

    suspend fun cleanProject(projectId: String) = withContext(Dispatchers.IO) {
        val entry = dao.deletion(projectId) ?: return@withContext
        val cancellations = entry.runIds.split(',').filter(String::isNotEmpty).map {
            runCatching { scheduler?.cancel(it) }
        }
        val local = runCatching {
            withProjectWrite {
                check(!dao.exists(projectId))
                val dir = files.directory(projectId)
                if (dir.exists()) files.remove(dir)
            }
        }
        // Отказ одной стороны не препятствует очистке другой.
        remote?.delete(projectId)
        local.getOrThrow()
        cancellations.forEach { it.getOrThrow() }
        dao.finishDeletion(projectId)
    }
}

private class LimitedPhotoOutput(private val output: OutputStream) : OutputStream() {
    private var size = 0L
    var exceeded = false
        private set

    private fun checkLimit(length: Int) {
        if (size + length > MAX_PHOTO_BYTES) {
            exceeded = true
            throw IOException("Превышен размер снимка.")
        }
    }

    override fun write(bytes: ByteArray, offset: Int, length: Int) {
        checkLimit(length)
        output.write(bytes, offset, length)
        size += length
    }

    override fun write(value: Int) {
        checkLimit(1)
        output.write(value)
        size++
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
        ReconstructionRun(
            it.id, it.serverCreatedAt?.div(1_000_000) ?: it.createdAt, it.status,
            it.currentStage, it.processingParameters, it.errorMessage, it.serverNumber,
        )
    },
    latestModel = latestModel?.let { ReconstructionModel(it.id, it.runId) },
)
