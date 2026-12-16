package ru.roomreconstruction.ui.projects

import org.junit.Assert.*
import org.junit.Test
import ru.roomreconstruction.domain.Photo
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectDetails

class PhotoImportStateTest {
    @Test
    fun reportKeepsSelectionNumbersAndCountsOnlyAcceptedImages() {
        val partial = ImportState(total = 4).next(PhotoResult.EMPTY).next(PhotoResult.ADDED)
        assertTrue(partial.busy)
        val report = partial.next(PhotoResult.DUPLICATE).next(PhotoResult.RESTORED)
        assertFalse(report.busy)
        assertEquals(2, report.accepted)
        assertEquals(1, report.restored)
        assertEquals(mapOf(1 to PhotoResult.EMPTY, 3 to PhotoResult.DUPLICATE), report.failures)
    }

    @Test
    fun onlyCurrentSetDeterminesHowManyImagesAreMissing() {
        val room = Project("id", "Прихожая")
        val photos = List(4) { Photo(it.toString(), 32, 64, null) }
        val missing = (0..photos.size).map { ProjectDetails(room, photos.take(it), null, null).missingPhotos }
        assertEquals(listOf(3, 2, 1, 0, 0), missing)
    }
}
