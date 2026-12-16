package ru.roomreconstruction.domain

import kotlinx.coroutines.flow.Flow

interface ProjectRepository {
    fun observeProjects(): Flow<List<ProjectSummary>>
    fun observeDetails(projectId: String): Flow<ProjectDetails?>
    suspend fun create(project: Project)
    suspend fun delete(projectId: String)
}

class CleanupPendingException(cause: Throwable) : Exception(cause)
