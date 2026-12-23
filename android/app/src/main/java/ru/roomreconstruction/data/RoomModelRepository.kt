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
import ru.roomreconstruction.domain.OpenedModel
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
                ReconstructionRun(
                    r.id, r.serverCreatedAt?.div(1_000_000) ?: r.createdAt, r.status,
                    r.currentStage, r.processingParameters, r.errorMessage, r.serverNumber,
                ),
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
        val (scene, bytes) = GlbVerifier.open(file, checksum)
        OpenedModel(project, run, scene, bytes)
    }

    override suspend fun export(model: OpenedModel, destination: String) {
        withContext(Dispatchers.IO) {
            val uri = destination.toUri()
            require(uri.scheme == "content")
            val record = dao.registered(model.projectId, model.runId) ?: throw MissingModel()
            val checksum = model.scene.checksum
            check(record.sha256 == null || record.sha256 == checksum)
            val resolver = context.contentResolver
            val source = model.bytes.asReadOnlyBuffer()
            checkNotNull(resolver.openOutputStream(uri, "wt")).use { output ->
                val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                while (source.hasRemaining()) {
                    val count = minOf(source.remaining(), buffer.size)
                    source.get(buffer, 0, count)
                    output.write(buffer, 0, count)
                }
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
