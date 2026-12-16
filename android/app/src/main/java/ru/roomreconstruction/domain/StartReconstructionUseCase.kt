package ru.roomreconstruction.domain

import javax.inject.Inject

interface ReconstructionRepository {
    suspend fun start(projectId: String): String
}

class StartReconstructionUseCase @Inject constructor(
    private val repository: ReconstructionRepository,
) {
    suspend operator fun invoke(projectId: String): String = repository.start(projectId)
}
