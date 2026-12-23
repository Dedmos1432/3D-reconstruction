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
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject
import ru.roomreconstruction.R
import ru.roomreconstruction.data.local.AtlasTooLarge
import ru.roomreconstruction.data.local.GlbVerifier
import ru.roomreconstruction.data.local.ModelTooLarge
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.data.remote.RemoteFailure
import ru.roomreconstruction.data.remote.RunRequestDto
import ru.roomreconstruction.data.remote.RunStatusDto
import ru.roomreconstruction.data.remote.ServerRunIdentity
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

    // UI and WorkManager use identical operations. A lock covers one HTTP
    // exchange and its local commit, with no lock held during polling delays.
    private val pollingLocks = Array(32) { Mutex() }

    override suspend fun refresh(projectId: String, runId: String) {
        withContext(Dispatchers.IO) { poll(projectId, runId) }
    }

    override suspend fun refreshProject(projectId: String): Boolean = withContext(Dispatchers.IO) {
        val active = store.pending().filter { it.projectId == projectId }
        // History is requested on entry even if all known runs have finished.
        // Missing local snapshots cannot be imported from an unrelated client.
        val historyAvailable = try {
            val response = api.history(projectId)
            if (response.code() == 404) {
                response.errorBody()?.close()
            } else {
                val json = response.checked().use { JSONObject(it.string()) }
                require(json.getString("projectId") == projectId)
                val runs = json.getJSONArray("runs")
                repeat(runs.length()) { index ->
                    val row = runs.getJSONObject(index)
                    val identity = requireNotNull(ServerRunIdentity.parse(row))
                    store.recordServerIdentity(projectId, row.getString("runId"), identity.number, identity.createdAt)
                }
            }
            true
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            false
        }
        for (run in active) poll(projectId, run.id)
        historyAvailable
    }

    suspend fun process(project: String, run: String) {
        var failures = 0
        while (true) {
            when (poll(project, run)) {
                PollResult.DONE -> return
                PollResult.PENDING -> {
                    failures = 0
                    delay(2_000)
                }
                PollResult.RETRY -> {
                    if (++failures >= 4) throw IOException()
                    delay(3_000L * failures)
                }
            }
        }
    }

    private enum class PollResult { DONE, PENDING, RETRY }

    private suspend fun poll(project: String, run: String): PollResult =
        pollingLocks[(run.hashCode() and Int.MAX_VALUE) % pollingLocks.size].withLock {
            val local = store.active(project, run) ?: return@withLock PollResult.DONE
            val request = RunRequestDto(project, run, local.processingParameters, store.inputs(project, run))
            if (request.photos.size !in MIN_PHOTOS..MAX_PHOTOS) {
                store.fail(project, run, context.getString(R.string.input_missing))
                return@withLock PollResult.DONE
            }
            var report = emptyMap<String, String?>()
            var saving = local.currentStage == RunStage.SAVING
            try {
                val response = api.status(run, project)
                if (response.code() == 404 && local.status == RunStatus.QUEUED && local.serverNumber == null) {
                    response.errorBody()?.close()
                    if (request.photos.any { !it.file.isFile }) {
                        store.fail(project, run, context.getString(R.string.input_missing))
                        return@withLock PollResult.DONE
                    }
                    submit(request)
                    return@withLock PollResult.PENDING
                }
                val status = response.checked().use { RunStatusDto.parse(JSONObject(it.string()), request) }
                status.identity?.let {
                    if (store.recordServerIdentity(project, run, it.number, it.createdAt) != 1) {
                        if (store.active(project, run) == null) return@withLock PollResult.DONE
                        error("Серверные метаданные запуска изменились.")
                    }
                }
                if (local.errorMessage != null) store.connectionNotice(project, run, null)
                report = status.report
                val stage = if (status.status == RunStatus.READY) RunStage.SAVING else status.stage
                if (stage != null && stage != local.currentStage) {
                    if (!store.advance(project, run, stage)) return@withLock PollResult.DONE
                }
                when (status.status) {
                    RunStatus.QUEUED, RunStatus.PROCESSING -> PollResult.PENDING
                    RunStatus.ERROR -> {
                        val reason = checkNotNull(status.error)
                        val message = if (status.affectedFrames.isEmpty()) reason else context.getString(
                            R.string.run_frame_error, reason, status.affectedFrames.joinToString(", "),
                        )
                        store.fail(project, run, message, report)
                        PollResult.DONE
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
                        PollResult.DONE
                    }
                }
            } catch (error: CancellationException) {
                throw error
            } catch (error: ModelTooLarge) {
                val message = context.getString(R.string.model_over_limit, error.bytes, GlbVerifier.MAX_BYTES)
                store.fail(project, run, message, report)
                PollResult.DONE
            } catch (error: AtlasTooLarge) {
                val message = context.getString(
                    R.string.atlas_over_limit, error.width, error.height, GlbVerifier.MAX_SIDE,
                )
                store.fail(project, run, message, report)
                PollResult.DONE
            } catch (error: RemoteFailure) {
                store.fail(project, run, error.explanation, report)
                PollResult.DONE
            } catch (_: android.database.sqlite.SQLiteFullException) {
                // Если даже запись уведомления невозможна, WorkManager повторит тот же запуск.
                store.connectionNotice(project, run, context.getString(R.string.database_full))
                PollResult.RETRY
            } catch (error: IOException) {
                currentCoroutineContext().ensureActive()
                val message = if (saving) R.string.model_save_retry else R.string.connection_failed
                store.connectionNotice(project, run, context.getString(message))
                PollResult.RETRY
            } catch (_: SecurityException) {
                store.connectionNotice(project, run, context.getString(R.string.connection_failed))
                PollResult.RETRY
            } catch (_: Exception) {
                val message = if (saving) R.string.model_save_failed else R.string.response_failed
                store.fail(project, run, context.getString(message), report)
                PollResult.DONE
            }
        }
}
