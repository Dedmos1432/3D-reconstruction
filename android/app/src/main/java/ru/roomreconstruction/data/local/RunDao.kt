package ru.roomreconstruction.data.local

import androidx.room.Dao
import androidx.room.Embedded
import androidx.room.Insert
import androidx.room.Relation
import kotlinx.coroutines.flow.Flow
import androidx.room.Query
import androidx.room.Transaction
import androidx.room.Update
import ru.roomreconstruction.domain.MAX_PHOTOS
import ru.roomreconstruction.domain.MIN_PHOTOS
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

internal data class RunHistoryRow(
    @Embedded val run: ReconstructionRunEntity,
    val modelId: String?,
    @Relation(parentColumn = "id", entityColumn = "runId")
    val photos: List<RunPhotoCrossRef>,
)

@Dao
internal abstract class RunDao {
    @Transaction
    @Query(
        """SELECT r.*, m.id AS modelId FROM reconstruction_runs r
           LEFT JOIN reconstruction_models m ON r.id = m.runId AND r.status = 'READY'
           WHERE r.projectId = :project
           ORDER BY COALESCE(r.serverCreatedAt, r.createdAt * 1000000) DESC, r.serverNumber DESC, r.id DESC""",
    )
    abstract fun history(project: String): Flow<List<RunHistoryRow>>

    @Query(
        """SELECT m.* FROM reconstruction_models m JOIN reconstruction_runs r ON m.runId = r.id
           WHERE r.projectId = :project AND r.id = :run AND r.status = 'READY'""",
    )
    abstract suspend fun registered(project: String, run: String): ReconstructionModelEntity?

    @Query("""UPDATE reconstruction_runs SET serverNumber=:number, serverCreatedAt=:createdAt
        WHERE projectId=:project AND id=:run AND
        (serverNumber IS NULL OR serverNumber=:number) AND
        (serverCreatedAt IS NULL OR serverCreatedAt=:createdAt)""")
    abstract suspend fun recordServerIdentity(project: String, run: String, number: Long, createdAt: Long): Int

    @Query("SELECT * FROM reconstruction_runs WHERE status IN ('QUEUED','PROCESSING')")
    abstract suspend fun pending(): List<ReconstructionRunEntity>

    @Query("SELECT * FROM reconstruction_runs WHERE projectId = :projectId AND id = :runId")
    abstract suspend fun find(projectId: String, runId: String): ReconstructionRunEntity?

    @Query("SELECT id FROM photos WHERE projectId = :projectId AND isIncluded = 1 ORDER BY id")
    protected abstract suspend fun included(projectId: String): List<String>

    @Insert
    protected abstract suspend fun insertRun(run: ReconstructionRunEntity)

    @Insert
    protected abstract suspend fun insertSet(photos: List<RunPhotoCrossRef>)

    @Transaction
    open suspend fun create(run: ReconstructionRunEntity) {
        require(run.status == RunStatus.QUEUED && run.currentStage == null)
        val ids = included(run.projectId)
        check(ids.size in MIN_PHOTOS..MAX_PHOTOS)
        insertRun(run)
        insertSet(ids.map { RunPhotoCrossRef(run.id, it, run.projectId) })
    }

    @Query(
        """SELECT p.* FROM photos p INNER JOIN run_photos s
           ON s.photoId = p.id AND s.projectId = p.projectId
           WHERE s.runId = :runId AND s.projectId = :projectId ORDER BY p.id""",
    )
    abstract suspend fun inputs(projectId: String, runId: String): List<PhotoEntity>

    @Query("SELECT * FROM run_photos WHERE runId = :runId ORDER BY photoId")
    abstract suspend fun participation(runId: String): List<RunPhotoCrossRef>

    @Query(
        """UPDATE reconstruction_runs SET status='PROCESSING', currentStage=:stage
           WHERE id=:runId AND projectId=:projectId AND status IN ('QUEUED','PROCESSING')""",
    )
    abstract suspend fun advance(projectId: String, runId: String, stage: RunStage): Int

    @Query(
        """UPDATE reconstruction_runs SET errorMessage=:message
           WHERE id=:runId AND projectId=:projectId AND status IN ('QUEUED','PROCESSING')""",
    )
    abstract suspend fun connectionNotice(projectId: String, runId: String, message: String?)

    @Update
    protected abstract suspend fun updateRun(run: ReconstructionRunEntity)

    @Update
    protected abstract suspend fun updateSet(photos: List<RunPhotoCrossRef>)

    @Insert
    protected abstract suspend fun insertModel(model: ReconstructionModelEntity)

    @Query("SELECT * FROM reconstruction_models WHERE runId = :runId")
    abstract suspend fun model(runId: String): ReconstructionModelEntity?

    @Transaction
    open suspend fun finish(
        projectId: String,
        runId: String,
        report: Map<String, String?>,
        error: String?,
        path: String? = null,
        checksum: String? = null,
    ): Boolean {
        val run = find(projectId, runId) ?: return false
        if (run.status == RunStatus.ERROR || run.status == RunStatus.READY) return false
        val rows = participation(runId)
        check(rows.size >= 3)
        if (error == null) {
            check(run.status == RunStatus.PROCESSING && run.currentStage == RunStage.SAVING)
            check(report.keys == rows.map { it.photoId }.toSet() && report.values.count { it == null } >= 3)
            insertModel(ReconstructionModelEntity(run.id, run.id, checkNotNull(path), checksum))
        }
        updateSet(rows.map { row ->
            val reason = if (report.containsKey(row.photoId)) report[row.photoId] else checkNotNull(error)
            row.copy(isUsed = reason == null, exclusionReason = reason)
        })
        updateRun(run.copy(
            status = if (error == null) RunStatus.READY else RunStatus.ERROR,
            currentStage = run.currentStage,
            errorMessage = error,
        ))
        return true
    }
}
