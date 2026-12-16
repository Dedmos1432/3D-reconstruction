package ru.roomreconstruction.domain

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
    val missingPhotos: Int get() = (3 - photos.size).coerceAtLeast(0)
}

data class Photo(val id: String, val width: Int, val height: Int, val orientation: Int?)

enum class RunStatus { QUEUED, PROCESSING, READY, ERROR }

enum class RunStage { PREPARATION, MATCHING, SFM, MVS, MODEL, SAVING }

data class ReconstructionRun(
    val id: String,
    val createdAt: Long,
    val status: RunStatus,
    val currentStage: RunStage?,
    val processingParameters: String,
    val errorMessage: String?,
)

data class ReconstructionModel(val id: String, val runId: String)
