package ru.roomreconstruction.domain

import java.io.InputStream
import java.io.OutputStream
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.Flow

/** Источник передаёт исходный JPEG в поток хранилища. Владельцем потока остаётся репозиторий. */
fun interface PhotoSource {
    suspend fun writeTo(output: OutputStream)

    companion object {
        fun fromStream(open: () -> InputStream?) = PhotoSource { output ->
            val input = readSource { open() ?: throw PhotoException(PhotoResult.UNREADABLE) }
            input.use {
                val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val count = readSource { input.read(buffer) }
                    if (count < 0) break
                    output.write(buffer, 0, count)
                }
            }
        }

        private inline fun <T> readSource(read: () -> T): T = try {
            read()
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            throw PhotoException(PhotoResult.UNREADABLE)
        }
    }
}

enum class PhotoResult {
    ADDED, RESTORED, LOCAL_ONLY, DUPLICATE, EMPTY, UNSUPPORTED, CORRUPT, UNREADABLE, STORAGE_ERROR,
    CONFLICT, CAMERA_ERROR, TOO_LARGE, INVALID_DIMENSIONS, INVALID_ORIENTATION, FULL, SERVER_ERROR;

    val accepted get() = this == ADDED || this == RESTORED || this == LOCAL_ONLY
}

class PhotoException(val reason: PhotoResult) : Exception()

interface PhotoRepository {
    suspend fun importPhoto(projectId: String, source: PhotoSource): PhotoResult
    suspend fun setIncluded(projectId: String, photoId: String, included: Boolean)
    fun observeExcluded(projectId: String): Flow<List<Photo>>
}
