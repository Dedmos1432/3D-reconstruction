package ru.roomreconstruction.data.remote

import java.io.File
import java.io.IOException
import java.util.UUID
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.asRequestBody
import org.json.JSONObject
import ru.roomreconstruction.domain.PhotoException
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.Project

/** Один запрос на снимок. Серверный ответ относится ровно к текущей позиции выбора. */
internal class ProjectRemote @Inject constructor(private val api: ReconstructionApi) {
    suspend fun delete(project: String) {
        val json = api.deleteProject(project).checked().use { JSONObject(it.string()) }
        check(json.getString("projectId") == project && !json.getBoolean("cleanupPending"))
    }

    suspend fun ensure(project: Project): Set<String> {
        val response = api.createProject(project.id, project.name)
        if (response.code() == 404) {
            response.errorBody()?.close()
            throw IOException("На сервере предыдущей версии отсутствует каталог проектов.")
        }
        val json = response.checked().use { JSONObject(it.string()) }
        check(json.getString("projectId") == project.id)
        val active = json.getJSONArray("includedIds")
        return buildSet { repeat(active.length()) { add(active.getString(it)) } }
    }

    // В старых проектах и при импорте без сети на сервере ещё может не быть строки.
    suspend fun exclude(project: String, photo: String) {
        val response = api.setIncluded(project, photo, false)
        if (response.code() == 404) {
            response.errorBody()?.close()
            return
        }
        response.checked().close()
    }

    suspend fun upload(project: Project, id: String, file: File, excluded: List<String>): String? {
        try {
            // Если кадр исключили без сети, освобождаем его место перед проверкой лимита.
            val active = ensure(project)
            for (photo in excluded) {
                if (photo != id && photo in active) exclude(project.id, photo)
            }
            val body = MultipartBody.Builder().setType(MultipartBody.FORM)
                .addFormDataPart("photoIds", id)
                .addFormDataPart("photos", "$id.jpg", file.asRequestBody("image/jpeg".toMediaType()))
                .build()
            val response = api.addPhoto(project.id, body)
            val json = response.checked().use { JSONObject(it.string()) }
            check(json.getString("projectId") == project.id)
            val results = json.getJSONArray("results")
            check(results.length() == 1)
            val row = results.getJSONObject(0)
            check(row.getInt("index") == 1)
            return when (row.getString("result")) {
                // При потере ответа или сбое Room восстанавливаем локальную копию по прежнему ID.
                "added", "restored", "duplicate" -> row.getString("photoId").also {
                    check(it == id || UUID.fromString(it).toString() == it)
                }
                "invalid_jpeg" -> throw PhotoException(PhotoResult.CORRUPT)
                "invalid_orientation" -> throw PhotoException(PhotoResult.INVALID_ORIENTATION)
                "invalid_dimensions" -> throw PhotoException(PhotoResult.INVALID_DIMENSIONS)
                "too_large" -> throw PhotoException(PhotoResult.TOO_LARGE)
                "full" -> throw PhotoException(PhotoResult.FULL)
                "conflict" -> throw PhotoException(PhotoResult.CONFLICT)
                else -> throw PhotoException(PhotoResult.SERVER_ERROR)
            }
        } catch (error: CancellationException) {
            throw error
        } catch (error: PhotoException) {
            throw error
        } catch (_: IOException) {
            // Локальный режим прежней версии. M3 повторно отправит оригиналы при построении.
            return null
        } catch (_: Exception) {
            throw PhotoException(PhotoResult.SERVER_ERROR)
        }
    }
}
