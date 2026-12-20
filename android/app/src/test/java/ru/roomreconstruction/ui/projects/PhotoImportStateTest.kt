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
        assertEquals(
            listOf(PhotoResult.EMPTY, PhotoResult.ADDED, PhotoResult.DUPLICATE, PhotoResult.RESTORED),
            report.outcomes,
        )
    }

    @Test
    fun onlyCurrentSetDeterminesHowManyImagesAreMissing() {
        val room = Project("id", "Прихожая")
        val thresholds = listOf(2, 3, 80, 81).map { count ->
            val series = List(count) { Photo(it.toString(), 480, 640, 1) }
            ProjectDetails(room, series, null, null).canReconstruct
        }
        assertEquals(listOf(false, true, true, false), thresholds)
        val photos = List(4) { Photo(it.toString(), 32, 64, null) }
        val missing = (0..photos.size).map { ProjectDetails(room, photos.take(it), null, null).missingPhotos }
        assertEquals(listOf(3, 2, 1, 0, 0), missing)
    }
}
