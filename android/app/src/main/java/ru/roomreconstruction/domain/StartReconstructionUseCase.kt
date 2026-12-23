package ru.roomreconstruction.domain

import javax.inject.Inject

interface ReconstructionRepository {
    suspend fun start(projectId: String): String
    suspend fun refresh(projectId: String, runId: String)
    suspend fun refreshProject(projectId: String): Boolean
}

class StartReconstructionUseCase @Inject constructor(
    private val repository: ReconstructionRepository,
) {
    suspend operator fun invoke(projectId: String): String = repository.start(projectId)
}
