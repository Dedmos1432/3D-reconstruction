package ru.roomreconstruction.data

import android.content.Context
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import dagger.hilt.android.qualifiers.ApplicationContext
import javax.inject.Inject
import kotlinx.coroutines.CancellationException
import ru.roomreconstruction.ReconstructionApplication

internal class DeletionScheduler @Inject constructor(@param:ApplicationContext private val context: Context) {
    private val manager get() = WorkManager.getInstance(context)

    fun cancel(run: String) {
        manager.cancelUniqueWork("reconstruction-$run").result.get()
    }

    fun schedule(project: String) {
        val request = OneTimeWorkRequestBuilder<DeletionWorker>()
            .setInputData(workDataOf("projectId" to project))
            .build()
        manager.enqueueUniqueWork("delete-$project", ExistingWorkPolicy.KEEP, request).result.get()
    }
}

class DeletionWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        val project = inputData.getString("projectId") ?: return Result.failure()
        return try {
            (applicationContext as ReconstructionApplication).projects.cleanProject(project)
            Result.success()
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            Result.retry()
        }
    }
}
