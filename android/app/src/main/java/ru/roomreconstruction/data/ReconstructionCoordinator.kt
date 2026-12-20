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
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.data.remote.RemoteFailure
import ru.roomreconstruction.data.remote.RunRequestDto
import ru.roomreconstruction.data.remote.RunStatusDto
import ru.roomreconstruction.data.remote.checked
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
        var failures = 0
        var saving = false
        while (store.active(project, run) != null) {
            try {
                val response = api.status(run)
                if (response.code() == 404 && !submitted) {
                    response.errorBody()?.close()
                    if (request.photos.any { !it.file.isFile }) {
                        store.fail(project, run, context.getString(R.string.input_missing))
                        return
                    }
                    val sent = api.submit(request.multipart())
                    val receipt = sent.checked().use { JSONObject(it.string()) }
                    check(sent.code() == 202 && receipt.getString("runId") == run)
                    submitted = true
                    continue
                }
                val status = response.checked().use { RunStatusDto.parse(JSONObject(it.string()), request) }
                submitted = true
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
                        val model = api.model(run)
                        model.checked().use { body ->
                            check(model.headers()["X-Run-Id"] == run)
                            check(body.contentType()?.subtype == "gltf-binary")
                            store.save(project, run, body.byteStream(), checkNotNull(status.checksum), report)
                        }
                        return
                    }
                }
            } catch (error: CancellationException) {
                throw error
            } catch (error: RemoteFailure) {
                store.fail(project, run, error.explanation, report)
                return
            } catch (_: IOException) {
                currentCoroutineContext().ensureActive()
                if (++failures >= 4) {
                    val message = if (saving) R.string.model_save_failed else R.string.connection_failed
                    store.fail(project, run, context.getString(message), report)
                    return
                }
                delay(3_000L * failures)
            } catch (_: Exception) {
                val message = if (saving) R.string.model_save_failed else R.string.response_failed
                store.fail(project, run, context.getString(message), report)
                return
            }
        }
    }
}
