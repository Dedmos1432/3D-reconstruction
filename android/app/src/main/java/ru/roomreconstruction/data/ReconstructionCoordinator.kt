package ru.roomreconstruction.data

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.workDataOf
import dagger.hilt.android.qualifiers.ApplicationContext
import java.io.IOException
import java.util.concurrent.TimeUnit
import javax.inject.Inject
import javax.inject.Singleton
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import org.json.JSONObject
import ru.roomreconstruction.R
import ru.roomreconstruction.data.local.AtlasTooLarge
import ru.roomreconstruction.data.local.GlbVerifier
import ru.roomreconstruction.data.local.ModelTooLarge
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.data.remote.RemoteFailure
import ru.roomreconstruction.data.remote.RunRequestDto
import ru.roomreconstruction.data.remote.RunStatusDto
import ru.roomreconstruction.data.remote.checked
import ru.roomreconstruction.data.remote.explanation
import ru.roomreconstruction.domain.MAX_PHOTOS
import ru.roomreconstruction.domain.MIN_PHOTOS
import ru.roomreconstruction.domain.ReconstructionRepository
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

@Singleton
internal class ReconstructionCoordinator @Inject constructor(
    @param:ApplicationContext private val context: Context,
    private val store: RunStore,
    private val api: ReconstructionApi,
) : ReconstructionRepository {
    override suspend fun start(projectId: String): String = withContext(Dispatchers.IO + NonCancellable) {
        val run = store.create(projectId)
        schedule(projectId, run.id)
        run.id
    }

    // Восстанавливает в том числе сбой между транзакцией Room и постановкой WorkRequest.
    suspend fun recover() {
        for (run in store.pending()) schedule(run.projectId, run.id)
    }

    private suspend fun schedule(project: String, run: String) {
        try {
            val request = OneTimeWorkRequestBuilder<ReconstructionWorker>()
                .setInputData(workDataOf("projectId" to project, "runId" to run))
                .setBackoffCriteria(BackoffPolicy.LINEAR, 10, TimeUnit.SECONDS)
                .build()
            WorkManager.getInstance(context)
                .enqueueUniqueWork("reconstruction-$run", ExistingWorkPolicy.KEEP, request).result.get()
        } catch (_: Exception) {
            store.fail(project, run, context.getString(R.string.start_failed))
        }
    }

    private suspend fun submit(request: RunRequestDto) {
        suspend fun start() = api.startRun(
            request.projectId, request.runId, request.photos.map { it.id },
            request.photos.map { it.hash }, request.config,
        )

        var sent = start()
        if (sent.code() == 404 || sent.code() == 409) {
            val json = sent.errorBody()?.use { JSONObject(it.string()) }
            val error = json?.optJSONObject("error")
            sent = when {
                // Совместимость с 0.5, где у маршрута запуска нет каталога проектов.
                sent.code() == 404 && error == null -> api.submit(request.multipart())
                error != null && error.optString("code") in setOf("missing_project", "selection_changed") &&
                    store.syncSelection(request.projectId, request.photos) -> start()
                error != null -> throw RemoteFailure(error.explanation())
                else -> throw IllegalStateException("Неизвестный ответ сервера.")
            }
        }
        val receipt = sent.checked().use { JSONObject(it.string()) }
        check(sent.code() == 202 && receipt.getString("runId") == request.runId)
        check(receipt.optString("projectId", request.projectId) == request.projectId)
    }

    suspend fun process(project: String, run: String) {
        val local = store.active(project, run) ?: return
        val request = RunRequestDto(project, run, local.processingParameters, store.inputs(project, run))
        if (request.photos.size !in MIN_PHOTOS..MAX_PHOTOS) {
            store.fail(project, run, context.getString(R.string.input_missing))
            return
        }
        var report = emptyMap<String, String?>()
        var submitted = local.status == RunStatus.PROCESSING
        var lastStage = local.currentStage
        var notice = local.errorMessage != null
        var failures = 0
        var saving = false
        while (store.active(project, run) != null) {
            try {
                val response = api.status(run, project)
                if (response.code() == 404 && !submitted) {
                    response.errorBody()?.close()
                    if (request.photos.any { !it.file.isFile }) {
                        store.fail(project, run, context.getString(R.string.input_missing))
                        return
                    }
                    submit(request)
                    submitted = true
                    continue
                }
                val status = response.checked().use { RunStatusDto.parse(JSONObject(it.string()), request) }
                submitted = true
                if (notice) {
                    store.connectionNotice(project, run, null)
                    notice = false
                }
                report = status.report
                val stage = if (status.status == RunStatus.READY) RunStage.SAVING else status.stage
                if (stage != null && stage != lastStage) {
                    if (!store.advance(project, run, stage)) return
                    lastStage = stage
                }
                when (status.status) {
                    RunStatus.QUEUED, RunStatus.PROCESSING -> {
                        failures = 0
                        delay(2_000)
                    }
                    RunStatus.ERROR -> {
                        store.fail(project, run, checkNotNull(status.error), report)
                        return
                    }
                    RunStatus.READY -> {
                        saving = true
                        val model = api.model(run, project)
                        model.checked().use { body ->
                            check(model.headers()["X-Run-Id"] == run)
                            check(body.contentType()?.subtype == "gltf-binary")
                            GlbVerifier.checkSize(body.contentLength())
                            store.save(project, run, body.byteStream(), checkNotNull(status.checksum), report)
                        }
                        return
                    }
                }
            } catch (error: CancellationException) {
                throw error
            } catch (error: ModelTooLarge) {
                val message = context.getString(R.string.model_over_limit, error.bytes, GlbVerifier.MAX_BYTES)
                store.fail(project, run, message, report)
                return
            } catch (error: AtlasTooLarge) {
                val message = context.getString(
                    R.string.atlas_over_limit, error.width, error.height, GlbVerifier.MAX_SIDE,
                )
                store.fail(project, run, message, report)
                return
            } catch (error: RemoteFailure) {
                store.fail(project, run, error.explanation, report)
                return
            } catch (error: IOException) {
                currentCoroutineContext().ensureActive()
                if (!notice) {
                    val message = if (saving) R.string.model_save_failed else R.string.connection_failed
                    store.connectionNotice(project, run, context.getString(message))
                    notice = true
                }
                // WorkManager повторит запрос с тем же runId. Ошибка сети не завершает запуск.
                if (++failures >= 4) throw error
                delay(3_000L * failures)
            } catch (_: Exception) {
                val message = if (saving) R.string.model_save_failed else R.string.response_failed
                store.fail(project, run, context.getString(message), report)
                return
            }
        }
    }
}
