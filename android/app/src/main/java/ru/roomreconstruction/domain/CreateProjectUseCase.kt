package ru.roomreconstruction.domain

import java.util.UUID
import javax.inject.Inject

class CreateProjectUseCase @Inject constructor(private val repository: ProjectRepository) {
    suspend operator fun invoke(name: String): Project {
        require(validProjectName(name))
        val project = Project(UUID.randomUUID().toString(), name.trim())
        repository.create(project)
        return project
    }
}
