package ru.roomreconstruction.data

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Color
import androidx.exifinterface.media.ExifInterface
import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.UUID
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.ImportPhotosUseCase
import ru.roomreconstruction.domain.PhotoException
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.PhotoSource
import ru.roomreconstruction.domain.Project

@RunWith(AndroidJUnit4::class)
class PhotoImportTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val name = "photos-" + UUID.randomUUID()
    private val root = File(context.cacheDir, name)
    private val files = ProjectFiles(File(root, "projects"))
    private lateinit var db: ProjectDatabase
    private lateinit var repository: RoomProjectRepository
    private val dao get() = db.projectDao()
    private val sql get() = db.openHelper.writableDatabase

    @Before
    fun prepare() = runBlocking {
        open()
        repository.create(Project("a", "Гостиная"))
        repository.create(Project("b", "Кухня"))
    }

    private fun open() {
        db = Room.databaseBuilder(context, ProjectDatabase::class.java, name).build()
        repository = RoomProjectRepository(dao, files)
    }

    @After
    fun cleanup() {
        db.close()
        context.deleteDatabase(name)
        root.deleteRecursively()
    }

    private fun image(
        name: String,
        color: Int = Color.RED,
        format: Bitmap.CompressFormat = Bitmap.CompressFormat.JPEG,
        width: Int = 960,
        height: Int = 640,
    ): File {
        val bitmap = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
        bitmap.eraseColor(color)
        val file = File(root, name)
        file.outputStream().use { assertTrue(bitmap.compress(format, 94, it)) }
        bitmap.recycle()
        return file
    }

    private fun File.source() = PhotoSource.fromStream { inputStream() }

    private suspend fun details(projectId: String = "a") = repository.observeDetails(projectId).first()!!

    private fun assertFileCounts(count: Int) {
        for (dir in listOf("photos", "thumbnails")) {
            assertEquals(count, File(files.directory("a"), dir).listFiles()!!.size)
        }
    }

    @Test
    fun jpegWithoutExtensionRetainsBytesAndExifAndRotatesPreviewsAfterReopen() = runBlocking {
        val file = image("без-расширения")
        ExifInterface(file).apply {
            setAttribute(ExifInterface.TAG_ORIENTATION, "6")
            saveAttributes()
        }
        val bytes = file.readBytes()
        assertEquals(PhotoResult.ADDED, repository.importPhoto("a", file.source()))
        db.close()
        open()
        val id = details().photos.single().id
        val row = dao.photo("a", id)!!
        assertEquals(960, row.width)
        assertEquals(640, row.height)
        assertEquals(6, row.orientation)
        assertEquals(MessageDigest.getInstance("SHA-256").digest(bytes).toHexString(), row.contentHash)
        assertArrayEquals(bytes, file.readBytes())
        assertArrayEquals(bytes, files.photoFile("a", row.filePath).readBytes())
        val thumb = BitmapFactory.decodeFile(files.photoFile("a", row.thumbnailPath).path)
        assertEquals(160, thumb.width)
        assertEquals(240, thumb.height)
        val preview = PhotoImageLoader(dao, files).load("a", id, false)!!
        assertEquals(640, preview.width)
        assertEquals(960, preview.height)
        assertFileCounts(1)
    }

    @Test
    fun rejectsBadInputsIndividuallyAndCompletesMixedBatch() = runBlocking {
        val first = image("1.jpg")
        val truncated = first.readBytes().dropLast(2).toByteArray()
        val damaged = byteArrayOf(-1, -40, -1, -38, 0, 2, 4, -1, -39)
        val results = ImportPhotosUseCase(repository)(
            "a",
            listOf(
                first.source(),
                PhotoSource.fromStream { byteArrayOf().inputStream() },
                PhotoSource.fromStream { truncated.inputStream() },
                PhotoSource.fromStream { damaged.inputStream() },
                image("ложный.jpg", format = Bitmap.CompressFormat.PNG).source(),
                PhotoSource.fromStream { throw IOException() },
                PhotoSource.fromStream { null },
                first.copyTo(File(root, "другое имя.jpg")).source(),
                image("2.png", Color.BLUE).source(),
            ),
        ).toList()
        assertEquals(
            listOf(
                PhotoResult.ADDED, PhotoResult.EMPTY, PhotoResult.CORRUPT, PhotoResult.CORRUPT,
                PhotoResult.UNSUPPORTED, PhotoResult.UNREADABLE, PhotoResult.UNREADABLE,
                PhotoResult.DUPLICATE, PhotoResult.ADDED,
            ),
            results,
        )
        assertFileCounts(2)
        assertEquals(2, details().photos.size)
        assertTrue(details().photos.all { it.orientation == 1 })
        assertEquals(1, details().missingPhotos)
        assertEquals(PhotoResult.ADDED, repository.importPhoto("a", image("3.jpg", Color.GREEN).source()))
        assertEquals(0, details().missingPhotos)
        assertNull(details().latestRun)
    }

    @Test
    fun boundsAndExifAreCheckedBeforeRegistration() = runBlocking {
        val badExif = image("orientation.jpg")
        ExifInterface(badExif).apply {
            setAttribute(ExifInterface.TAG_ORIENTATION, "9")
            saveAttributes()
        }
        val zeroExif = image("zero.jpg")
        ExifInterface(zeroExif).apply {
            setAttribute(ExifInterface.TAG_ORIENTATION, "0")
            saveAttributes()
        }
        val oversized = PhotoSource { output ->
            val block = ByteArray(65536)
            repeat(400) { output.write(block) }
            output.write(0)
        }
        val results = ImportPhotosUseCase(repository)(
            "a",
            listOf(
                image("short.jpg", width = 479).source(),
                image("limit.jpg", width = 480, height = 480).source(),
                badExif.source(),
                zeroExif.source(),
                oversized,
            ),
        ).toList()
        assertEquals(
            listOf(
                PhotoResult.INVALID_DIMENSIONS, PhotoResult.ADDED,
                PhotoResult.INVALID_ORIENTATION, PhotoResult.INVALID_ORIENTATION, PhotoResult.TOO_LARGE,
            ),
            results,
        )
        assertFileCounts(1)
    }

    @Test
    fun capacityAlsoAppliesToRestoringAnExcludedPhoto() = runBlocking {
        for (index in 1..80) {
            val file = image("$index.jpg", Color.rgb(index * 3, 0, 0), width = 480, height = 480)
            assertEquals(PhotoResult.ADDED, repository.importPhoto("a", file.source()))
        }
        val first = details().photos.first().id
        assertTrue(details().canReconstruct)
        val replacement = image("81.jpg", Color.GREEN).source()
        assertEquals(PhotoResult.FULL, repository.importPhoto("a", replacement))
        assertFileCounts(80)
        repository.setIncluded("a", first, false)
        assertEquals(PhotoResult.ADDED, repository.importPhoto("a", replacement))
        val error = runCatching { repository.setIncluded("a", first, true) }.exceptionOrNull()
        assertEquals(PhotoResult.FULL, (error as PhotoException).reason)
        val source = files.photoFile("a", dao.photo("a", first)!!.filePath).source()
        assertEquals(PhotoResult.FULL, repository.importPhoto("a", source))
        repository.setIncluded("a", details().photos.first().id, false)
        assertEquals(PhotoResult.RESTORED, repository.importPhoto("a", source))
        assertEquals(80, details().photos.size)
        assertFileCounts(81)
    }

    @Test
    fun exclusionAndReimportKeepOriginalIdAndRunHistory() = runBlocking {
        val file = image("исходный.jpg")
        val copy = file.copyTo(File(root, "повтор.jpg"))
        repository.importPhoto("a", file.source())
        val id = details().photos.single().id
        val original = files.photoFile("a", dao.photo("a", id)!!.filePath)
        sql.execSQL(
            """INSERT INTO reconstruction_runs(id, projectId, createdAt, status, processingParameters)
            VALUES ('r', 'a', 1, 'READY', '{}')""",
        )
        sql.execSQL("INSERT INTO run_photos(runId, photoId, projectId, isUsed) VALUES ('r', ?, 'a', 1)", arrayOf(id))
        repository.setIncluded("a", id, false)
        assertTrue(details().photos.isEmpty())
        assertEquals(id, repository.observeExcluded("a").first().single().id)
        assertArrayEquals(file.readBytes(), original.readBytes())
        assertEquals(PhotoResult.RESTORED, repository.importPhoto("a", copy.source()))
        assertEquals(id, details().photos.single().id)
        assertTrue(repository.observeExcluded("a").first().isEmpty())
        assertEquals(PhotoResult.DUPLICATE, repository.importPhoto("a", file.source()))
        repository.setIncluded("a", id, false)
        repository.setIncluded("a", id, true)
        assertEquals(id, details().photos.single().id)
        sql.query("SELECT photoId, isUsed FROM run_photos WHERE runId = 'r'").use {
            assertTrue(it.moveToFirst())
            assertEquals(id, it.getString(0))
            assertEquals(1, it.getInt(1))
        }
        assertFileCounts(1)
    }

    @Test
    fun identicalContentIsIndependentAcrossProjectsAndGalleryIsUntouched() = runBlocking {
        val source = image("галерея.jpg")
        val bytes = source.readBytes()
        for (project in listOf("a", "b")) {
            assertEquals(PhotoResult.ADDED, repository.importPhoto(project, source.source()))
        }
        val a = details().photos.single().id
        val b = details("b").photos.single().id
        assertNotEquals(a, b)
        assertNull(PhotoImageLoader(dao, files).load("b", a, true))
        assertTrue(runCatching { repository.setIncluded("b", a, false) }.isFailure)
        assertEquals(1, details().photos.size)
        repository.delete("a")
        assertEquals(PhotoResult.STORAGE_ERROR, repository.importPhoto("a", source.source()))
        assertFalse(files.directory("a").exists())
        assertEquals(b, details("b").photos.single().id)
        assertArrayEquals(bytes, files.photoFile("b", dao.photo("b", b)!!.filePath).readBytes())
        assertArrayEquals(bytes, source.readBytes())
    }

    @Test
    fun hashMatchAloneCannotRestoreDifferentBytes() = runBlocking {
        val file = image("комната.jpg")
        repository.importPhoto("a", file.source())
        val id = details().photos.single().id
        repository.setIncluded("a", id, false)
        val stored = files.photoFile("a", dao.photo("a", id)!!.filePath)
        val bytes = stored.readBytes()
        bytes[bytes.lastIndex - 5] = bytes[bytes.lastIndex - 5].inc()
        stored.writeBytes(bytes)
        assertEquals(PhotoResult.CONFLICT, repository.importPhoto("a", file.source()))
        assertTrue(runCatching { repository.setIncluded("a", id, true) }.isFailure)
        assertTrue(details().photos.isEmpty())
        assertFileCounts(1)
    }

    @Test
    fun interruptedCopyAndFailedInsertLeaveNoRegisteredOrPartialFiles() = runBlocking {
        val broken = PhotoSource {
            it.write(1)
            throw IOException()
        }
        assertEquals(PhotoResult.STORAGE_ERROR, repository.importPhoto("a", broken))
        assertFileCounts(0)
        sql.execSQL("CREATE TRIGGER fail_insert BEFORE INSERT ON photos BEGIN SELECT RAISE(ABORT, 'stop'); END")
        assertEquals(PhotoResult.STORAGE_ERROR, repository.importPhoto("a", image("снимок.jpg").source()))
        assertTrue(details().photos.isEmpty())
        assertFileCounts(0)
    }
}
