package ru.roomreconstruction.data

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.WorkerParameters
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import ru.roomreconstruction.ReconstructionApplication

class ReconstructionWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val project = inputData.getString("projectId") ?: return@withContext Result.failure()
        val run = inputData.getString("runId") ?: return@withContext Result.failure()
        val coordinator = (applicationContext as ReconstructionApplication).coordinator
        try {
            // Для долгих расчётов продолжаем опрос с тем же runId в следующем окне WorkManager.
            withTimeoutOrNull(6 * 60_000L) {
                coordinator.process(project, run)
                Result.success()
            } ?: Result.retry()
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            Result.retry()
        }
    }
}
