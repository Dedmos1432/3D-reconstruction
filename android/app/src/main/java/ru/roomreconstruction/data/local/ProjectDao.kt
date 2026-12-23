package ru.roomreconstruction.data.local

import androidx.room.Dao
import androidx.room.DatabaseView
import androidx.room.Embedded
import androidx.room.Entity
import androidx.room.PrimaryKey
import androidx.room.Insert
import androidx.room.Query
import androidx.room.Relation
import androidx.room.Transaction
import kotlinx.coroutines.flow.Flow
import ru.roomreconstruction.domain.RunStatus

internal data class ProjectSummaryRow(
    @Embedded val project: ProjectEntity,
    val photoCount: Int,
    val lastStatus: RunStatus?,
)

@DatabaseView(
    "SELECT id, projectId, width, height, orientation FROM photos WHERE isIncluded = 1",
    viewName = "included_photos",
)
internal data class IncludedPhoto(
    val id: String,
    val projectId: String,
    val width: Int,
    val height: Int,
    val orientation: Int?,
)

internal data class ProjectDetailsRow(
    @Embedded val project: ProjectEntity,
    @Relation(parentColumn = "id", entityColumn = "projectId")
    val photos: List<IncludedPhoto>,
    @Embedded(prefix = "run_") val latestRun: ReconstructionRunEntity?,
    @Embedded(prefix = "model_") val latestModel: ReconstructionModelEntity?,
)

@Entity(tableName = "pending_deletions")
internal data class PendingDeletion(@PrimaryKey val projectId: String, val runIds: String)

@Dao
internal interface ProjectDao {
    @Query("SELECT id FROM reconstruction_runs WHERE projectId = :projectId")
    suspend fun runsForDeletion(projectId: String): List<String>

    @Insert
    suspend fun queueDeletion(entry: PendingDeletion)

    @Transaction
    suspend fun retire(projectId: String) {
        queueDeletion(PendingDeletion(projectId, runsForDeletion(projectId).joinToString(",")))
        check(delete(projectId) == 1)
    }

    @Query("SELECT * FROM pending_deletions")
    suspend fun deletions(): List<PendingDeletion>

    @Query("SELECT * FROM pending_deletions WHERE projectId = :projectId")
    suspend fun deletion(projectId: String): PendingDeletion?

    @Query("DELETE FROM pending_deletions WHERE projectId = :projectId")
    suspend fun finishDeletion(projectId: String)

    @Insert
    suspend fun insert(project: ProjectEntity)

    @Query("DELETE FROM projects WHERE id = :projectId")
    suspend fun delete(projectId: String): Int

    @Query("SELECT EXISTS(SELECT 1 FROM projects WHERE id = :projectId)")
    suspend fun exists(projectId: String): Boolean

    @Query(
        """
        SELECT p.*,
            (SELECT COUNT(*) FROM included_photos WHERE projectId = p.id) AS photoCount,
            (SELECT status FROM reconstruction_runs WHERE projectId = p.id
                ORDER BY COALESCE(serverCreatedAt, createdAt * 1000000) DESC, serverNumber DESC, id DESC LIMIT 1) AS lastStatus
        FROM projects p ORDER BY p.name, p.id
        """,
    )
    fun observeProjects(): Flow<List<ProjectSummaryRow>>

    @Transaction
    @Query(
        """
        SELECT p.*, r.id AS run_id, r.projectId AS run_projectId, r.createdAt AS run_createdAt,
            r.status AS run_status, r.currentStage AS run_currentStage,
            r.processingParameters AS run_processingParameters, r.errorMessage AS run_errorMessage,
            r.serverNumber AS run_serverNumber, r.serverCreatedAt AS run_serverCreatedAt,
            m.id AS model_id, m.runId AS model_runId, m.filePath AS model_filePath,
            m.sha256 AS model_sha256
        FROM projects p
        LEFT JOIN reconstruction_runs r ON r.id = (
            SELECT id FROM reconstruction_runs WHERE projectId = p.id
            ORDER BY COALESCE(serverCreatedAt, createdAt * 1000000) DESC, serverNumber DESC, id DESC LIMIT 1
        )
        LEFT JOIN reconstruction_models m ON m.runId = (
            SELECT s.id FROM reconstruction_runs s
            JOIN reconstruction_models result ON result.runId = s.id
            WHERE s.projectId = p.id AND s.status = 'READY'
            ORDER BY COALESCE(s.serverCreatedAt, s.createdAt * 1000000) DESC, s.serverNumber DESC, s.id DESC LIMIT 1
        )
        WHERE p.id = :projectId
        """,
    )
    fun observeDetails(projectId: String): Flow<ProjectDetailsRow?>

    @Insert
    suspend fun insertPhoto(photo: PhotoEntity)

    @Query("SELECT name FROM projects WHERE id = :projectId")
    suspend fun projectName(projectId: String): String

    @Query("SELECT COUNT(*) FROM photos WHERE projectId = :projectId AND isIncluded = 1")
    suspend fun includedCount(projectId: String): Int

    @Query("SELECT id FROM photos WHERE projectId = :projectId AND isIncluded = 1")
    suspend fun includedIds(projectId: String): List<String>

    @Query("SELECT id FROM photos WHERE projectId = :projectId AND isIncluded = 0")
    suspend fun excludedIds(projectId: String): List<String>

    @Query("SELECT * FROM photos WHERE projectId = :projectId AND contentHash = :hash")
    suspend fun findByHash(projectId: String, hash: String): PhotoEntity?

    @Query("SELECT * FROM photos WHERE projectId = :projectId AND id = :photoId")
    suspend fun photo(projectId: String, photoId: String): PhotoEntity?

    @Query("SELECT * FROM photos WHERE projectId = :projectId AND isIncluded = 0 ORDER BY rowid")
    fun observeExcluded(projectId: String): Flow<List<PhotoEntity>>

    @Query("UPDATE photos SET isIncluded = :included WHERE id = :photoId AND projectId = :projectId")
    suspend fun setIncluded(projectId: String, photoId: String, included: Boolean): Int
}
