package ru.roomreconstruction.data

import java.io.File
import java.io.InputStream
import java.util.UUID
import javax.inject.Inject
import ru.roomreconstruction.data.local.GlbVerifier
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.data.local.ReconstructionRunEntity
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

internal data class UploadPhoto(val id: String, val file: File, val hash: String)

internal class RunStore @Inject constructor(
    database: ProjectDatabase,
    private val projects: RoomProjectRepository,
    private val files: ProjectFiles,
) {
    private val dao = database.runDao()

    suspend fun create(project: String): ReconstructionRunEntity {
        val run = ReconstructionRunEntity(
            UUID.randomUUID().toString(), project, System.currentTimeMillis(),
            RunStatus.QUEUED, null, PARAMETERS, null,
        )
        dao.create(run)
        return run
    }

    suspend fun pending() = dao.pending()

    suspend fun active(project: String, run: String) = dao.find(project, run)?.takeIf {
        it.status == RunStatus.QUEUED || it.status == RunStatus.PROCESSING
    }

    suspend fun inputs(project: String, run: String) = projects.withProjectWrite {
        dao.inputs(project, run).map { UploadPhoto(it.id, files.photoFile(project, it.filePath), it.contentHash) }
    }

    suspend fun syncSelection(project: String, photos: List<UploadPhoto>) =
        projects.syncSelection(project, photos)

    suspend fun connectionNotice(project: String, run: String, message: String?) =
        dao.connectionNotice(project, run, message)

    suspend fun advance(project: String, run: String, stage: RunStage) =
        dao.advance(project, run, stage) == 1

    suspend fun fail(project: String, run: String, message: String, report: Map<String, String?> = emptyMap()) {
        projects.withProjectWrite {
            if (dao.finish(project, run, report, error = message)) {
                files.modelFile(project, run, pending = true).delete()
                files.modelFile(project, run).delete()
            }
        }
    }

    suspend fun save(
        project: String,
        run: String,
        stream: InputStream,
        checksum: String,
        report: Map<String, String?>,
    ) {
        val temp = projects.withProjectWrite {
            if (active(project, run) == null) return@withProjectWrite null
            files.modelFile(project, run, pending = true)
        } ?: return
        try {
            // Не держим блокировку проекта во время сети и проверки.
            temp.outputStream().use { output ->
                stream.copyTo(output)
                output.fd.sync()
            }
            GlbVerifier.verify(temp, checksum)
            projects.withProjectWrite {
                if (active(project, run) == null) return@withProjectWrite
                val target = files.modelFile(project, run)
                check(temp.renameTo(target))
                var registered = false
                try {
                    registered = dao.finish(project, run, report, null, "models/$run.glb", checksum)
                    check(registered)
                } finally {
                    if (!registered) target.delete()
                }
            }
        } finally {
            temp.delete()
        }
    }

    private companion object {
        const val PARAMETERS = """{"ratio":0.8,"min_inliers":15,"geometry_error_px":2.0,"min_angle_deg":1.0,"reprojection_error_px":4.0,"use_two_view_tracks":true,"max_image_size":1600,"max_features":8192,"retry_image_size":2400}"""
    }
}
