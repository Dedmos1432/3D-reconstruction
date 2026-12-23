package ru.roomreconstruction.domain

const val MAX_PHOTOS = 80
const val MIN_PHOTOS = 3
const val MAX_PHOTO_BYTES = 26_214_400L

fun validProjectName(raw: String): Boolean {
    val name = raw.trim()
    return name.codePointCount(0, name.length) in 1..100 &&
        raw.none { it.isISOControl() || it == '\u2028' || it == '\u2029' }
}

// Ранее созданные проекты со старыми названиями по-прежнему можно открывать.
data class Project(val id: String, val name: String) {
    init {
        require(name.isNotBlank()) { "Введите название помещения." }
    }
}

data class ProjectSummary(
    val project: Project,
    val photoCount: Int,
    val lastStatus: RunStatus?,
)

data class ProjectDetails(
    val project: Project,
    val photos: List<Photo>,
    val latestRun: ReconstructionRun?,
    val latestModel: ReconstructionModel?,
) {
    val missingPhotos: Int get() = (MIN_PHOTOS - photos.size).coerceAtLeast(0)
    val canReconstruct: Boolean get() = photos.size in MIN_PHOTOS..MAX_PHOTOS
}

data class Photo(val id: String, val width: Int, val height: Int, val orientation: Int?)

enum class RunStatus {
    QUEUED, PROCESSING, READY, ERROR;

    val active: Boolean get() = this == QUEUED || this == PROCESSING
}

enum class RunStage { PREPARATION, MATCHING, SFM, MVS, MODEL, MESH_VERIFICATION, TEXTURING, SAVING }

data class ReconstructionRun(
    val id: String,
    val createdAt: Long,
    val status: RunStatus,
    val currentStage: RunStage?,
    val processingParameters: String,
    val errorMessage: String?,
    val serverNumber: Long? = null,
)

data class ReconstructionModel(val id: String, val runId: String)
