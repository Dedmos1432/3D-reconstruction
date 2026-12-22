package ru.roomreconstruction.data

import android.content.Context
import androidx.core.net.toUri
import dagger.hilt.android.qualifiers.ApplicationContext
import java.io.File
import java.security.MessageDigest
import javax.inject.Inject
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.flowOn
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.withContext
import ru.roomreconstruction.data.local.GlbVerifier
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.HistoryEntry
import ru.roomreconstruction.domain.MissingModel
import ru.roomreconstruction.domain.ModelRepository
import ru.roomreconstruction.domain.ReconstructionRun
import ru.roomreconstruction.domain.RunPhoto

internal class RoomModelRepository @Inject constructor(
    database: ProjectDatabase,
    private val projects: RoomProjectRepository,
    private val files: ProjectFiles,
    @param:ApplicationContext private val context: Context,
) : ModelRepository {
    private val dao = database.runDao()

    override fun history(project: String) = dao.history(project).map { rows ->
        rows.map { row ->
            val r = row.run
            HistoryEntry(
                ReconstructionRun(r.id, r.createdAt, r.status, r.currentStage, r.processingParameters, r.errorMessage),
                row.modelId != null,
                row.photos.sortedBy { it.photoId }.map { RunPhoto(it.photoId, it.isUsed, it.exclusionReason) },
            )
        }
    }.flowOn(Dispatchers.IO)

    private suspend fun registered(project: String, run: String): Pair<File, String?> =
        projects.withProjectWrite {
            val record = dao.registered(project, run) ?: throw MissingModel()
            check(record.filePath == "models/$run.glb")
            val file = files.modelFile(project, run)
            if (!file.isFile || !file.canRead()) throw MissingModel()
            file to record.sha256
        }

    override suspend fun open(project: String, run: String) = withContext(Dispatchers.IO) {
        val (file, checksum) = registered(project, run)
        GlbVerifier.verify(file, checksum, incoming = false)
    }

    override suspend fun export(project: String, run: String, checksum: String, destination: String) {
        withContext(Dispatchers.IO) {
            val uri = destination.toUri()
            require(uri.scheme == "content")
            val (file, stored) = registered(project, run)
            check(stored == null || stored == checksum)
            // Источник мог измениться, пока был открыт системный диалог.
            GlbVerifier.verify(file, checksum, incoming = false)
            val resolver = context.contentResolver
            file.inputStream().use { input ->
                checkNotNull(resolver.openOutputStream(uri, "wt")).use { output -> input.copyTo(output) }
            }
            val digest = MessageDigest.getInstance("SHA-256")
            checkNotNull(resolver.openInputStream(uri)).use { input ->
                val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                }
            }
            check(digest.digest().toHexString() == checksum)
        }
    }
}
