package ru.roomreconstruction.data

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import javax.inject.Inject
import javax.inject.Singleton
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import ru.roomreconstruction.data.local.ImageMetadata
import ru.roomreconstruction.data.local.JpegImages
import ru.roomreconstruction.data.local.ProjectDao
import ru.roomreconstruction.data.local.ProjectFiles

@Singleton
internal class PhotoImageLoader @Inject constructor(
    private val dao: ProjectDao,
    private val files: ProjectFiles,
) {
    private val dispatcher = Dispatchers.IO.limitedParallelism(2)

    suspend fun load(projectId: String, photoId: String, thumbnail: Boolean): Bitmap? =
        withContext(dispatcher) {
            try {
                val row = dao.photo(projectId, photoId) ?: return@withContext null
                if (thumbnail) {
                    BitmapFactory.decodeFile(files.photoFile(projectId, row.thumbnailPath).path)
                } else {
                    JpegImages.decode(
                        files.photoFile(projectId, row.filePath),
                        ImageMetadata(row.width, row.height, row.orientation),
                        limit = 2048,
                    )
                }
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                null
            }
        }
}
