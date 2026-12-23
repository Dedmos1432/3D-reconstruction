package ru.roomreconstruction.data.local

import androidx.room.Entity
import androidx.room.ForeignKey
import androidx.room.Index
import androidx.room.PrimaryKey
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

@Entity(tableName = "projects")
internal data class ProjectEntity(@PrimaryKey val id: String, val name: String)

@Entity(
    tableName = "photos",
    foreignKeys = [
        ForeignKey(ProjectEntity::class, ["id"], ["projectId"], onDelete = ForeignKey.CASCADE),
    ],
    indices = [
        Index(value = ["id", "projectId"], unique = true),
        Index(value = ["projectId", "contentHash"], unique = true),
        Index(value = ["projectId", "isIncluded"]),
    ],
)
internal data class PhotoEntity(
    @PrimaryKey val id: String,
    val projectId: String,
    val filePath: String,
    val thumbnailPath: String,
    val width: Int,
    val height: Int,
    val orientation: Int?,
    val contentHash: String,
    val isIncluded: Boolean = true,
)

@Entity(
    tableName = "reconstruction_runs",
    foreignKeys = [
        ForeignKey(ProjectEntity::class, ["id"], ["projectId"], onDelete = ForeignKey.CASCADE),
    ],
    indices = [
        Index(value = ["id", "projectId"], unique = true),
        Index(value = ["projectId", "createdAt", "id"]),
    ],
)
internal data class ReconstructionRunEntity(
    @PrimaryKey val id: String,
    val projectId: String,
    val createdAt: Long,
    val status: RunStatus,
    val currentStage: RunStage?,
    val processingParameters: String,
    val errorMessage: String?,
    val serverNumber: Long? = null,
    val serverCreatedAt: Long? = null,
)

@Entity(
    tableName = "reconstruction_models",
    foreignKeys = [
        ForeignKey(ReconstructionRunEntity::class, ["id"], ["runId"], onDelete = ForeignKey.CASCADE),
    ],
    indices = [Index(value = ["runId"], unique = true)],
)
internal data class ReconstructionModelEntity(
    @PrimaryKey val id: String,
    val runId: String,
    val filePath: String,
    val sha256: String? = null,
)

// Оба внешних ключа разделяют projectId. SQLite проверяет принадлежность и при UPDATE.
@Entity(
    tableName = "run_photos",
    primaryKeys = ["runId", "photoId"],
    foreignKeys = [
        ForeignKey(
            ReconstructionRunEntity::class,
            ["id", "projectId"],
            ["runId", "projectId"],
            onDelete = ForeignKey.CASCADE,
        ),
        ForeignKey(
            PhotoEntity::class,
            ["id", "projectId"],
            ["photoId", "projectId"],
            onDelete = ForeignKey.CASCADE,
        ),
    ],
    indices = [Index("runId", "projectId"), Index("photoId", "projectId")],
)
internal data class RunPhotoCrossRef(
    val runId: String,
    val photoId: String,
    val projectId: String,
    val isUsed: Boolean? = null,
    val exclusionReason: String? = null,
)
