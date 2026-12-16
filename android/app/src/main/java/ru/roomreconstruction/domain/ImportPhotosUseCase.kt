package ru.roomreconstruction.domain

import javax.inject.Inject
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow

class ImportPhotosUseCase @Inject constructor(private val repository: PhotoRepository) {
    operator fun invoke(projectId: String, sources: List<PhotoSource>): Flow<PhotoResult> = flow {
        // Обрабатываем по одному файлу, чтобы размер серии не определял расход памяти.
        for (source in sources) emit(repository.importPhoto(projectId, source))
    }
}
