package ru.roomreconstruction.data

import android.content.Context
import android.database.sqlite.SQLiteConstraintException
import android.database.sqlite.SQLiteException
import android.system.Os
import androidx.room.Room
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.util.UUID
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.take
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.CreateProjectUseCase
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.RunStatus

@RunWith(AndroidJUnit4::class)
class ProjectStorageTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val name = "test-${UUID.randomUUID()}"
    private val root = File(context.cacheDir, name)
    private val files = ProjectFiles(root)
    private lateinit var db: ProjectDatabase
    private lateinit var repository: RoomProjectRepository
    private val sql get() = db.openHelper.writableDatabase

    @Before
    fun open() {
        db = Room.databaseBuilder(context, ProjectDatabase::class.java, name).build()
        repository = RoomProjectRepository(db.projectDao(), files)
    }

    @After
    fun cleanup() {
        db.close()
        context.deleteDatabase(name)
        root.deleteRecursively()
    }

    private fun execute(statement: String, vararg args: Any) = sql.execSQL(statement, args)

    private fun photo(id: String, projectId: String, hash: String = id) {
        execute(
            """INSERT INTO photos
            (id, projectId, filePath, thumbnailPath, width, height, orientation, contentHash, isIncluded)
            VALUES (?, ?, 'photos/test.jpg', 'thumbnails/test.jpg', 1280, 720, NULL, ?, 1)""",
            id, projectId, hash,
        )
    }

    private fun run(id: String, projectId: String, createdAt: Long = 0, status: String = "READY") {
        execute(
            """INSERT INTO reconstruction_runs (id, projectId, createdAt, status, processingParameters)
            VALUES (?, ?, ?, ?, '{}')""", id, projectId, createdAt, status,
        )
    }

    private fun attach(runId: String, photoId: String, projectId: String) {
        execute("INSERT INTO run_photos(runId, photoId, projectId) VALUES (?, ?, ?)", runId, photoId, projectId)
    }

    private fun model(id: String, runId: String) {
        execute("INSERT INTO reconstruction_models (id, runId, filePath) VALUES (?, ?, 'models/test.glb')", id, runId)
    }

    private fun count(table: String): Int = sql.query("SELECT COUNT(*) FROM $table").use {
        it.moveToFirst()
        it.getInt(0)
    }

    private fun rejects(operation: () -> Unit) {
        assertThrows(SQLiteConstraintException::class.java) { operation() }
    }

    @Test
    fun migrationPreservesVersionOneProjects() = runBlocking {
        db.close()
        context.deleteDatabase(name)
        context.openOrCreateDatabase(name, Context.MODE_PRIVATE, null).use {
            it.execSQL("CREATE TABLE projects (id TEXT NOT NULL PRIMARY KEY, name TEXT NOT NULL)")
            it.execSQL("INSERT INTO projects VALUES ('legacy', 'Мастерская')")
            it.version = 1
        }
        open()
        assertEquals(Project("legacy", "Мастерская"), repository.observeProjects().first().single().project)
        assertEquals(5, sql.version)
        photo("first", "legacy")
        assertEquals(1, repository.observeDetails("legacy").first()!!.photos.size)
    }

    @Test
    fun observeCreateReopenAndDelete() = runBlocking {
        val create = CreateProjectUseCase(repository)
        val history = withTimeout(10_000) {
            val seen = mutableListOf<Int>()
            repository.observeProjects().take(2).collect { list ->
                seen.add(list.size)
                if (list.isEmpty()) create("  Кухня  ")
            }
            seen
        }
        assertEquals(listOf(0, 1), history)
        val project = repository.observeProjects().first().single().project
        assertEquals("Кухня", project.name)
        assertTrue(File(files.directory(project.id), "photos").isDirectory)
        db.close()
        open()
        assertEquals(project, repository.observeDetails(project.id).first()!!.project)
        repository.delete(project.id)
        assertNull(repository.observeDetails(project.id).first())
        assertTrue(repository.observeProjects().first().isEmpty())
        assertFalse(files.directory(project.id).exists())
    }

    @Test
    fun constraintsProtectOwnershipUniquenessAndHistory() = runBlocking {
        repository.create(Project("a", "А"))
        repository.create(Project("b", "Б"))
        photo("p", "a", "same")
        photo("q", "b", "same")
        photo("s", "a")
        run("r", "a")
        run("t", "a")
        run("u", "b")
        rejects { photo("orphan", "unknown") }
        rejects { photo("copy", "a", "same") }
        rejects { run("orphan", "unknown") }
        rejects { model("orphan", "unknown") }
        rejects { attach("r", "q", "a") }
        rejects { attach("r", "q", "b") }
        rejects { attach("missing", "p", "a") }
        rejects { attach("r", "missing", "a") }
        attach("r", "p", "a")
        attach("r", "s", "a")
        attach("t", "p", "a")
        rejects { attach("r", "p", "a") }
        rejects { execute("UPDATE run_photos SET photoId = 'q' WHERE runId = 'r' AND photoId = 'p'") }
        rejects { execute("UPDATE photos SET projectId = 'b' WHERE id = 's'") }
        rejects { execute("UPDATE reconstruction_runs SET projectId = 'b' WHERE id = 'r'") }
        model("one", "r")
        rejects { model("two", "r") }
        assertEquals(0, db.projectDao().setIncluded("b", "p", false))
        assertEquals(1, db.projectDao().setIncluded("a", "p", false))
        assertEquals(3, count("run_photos"))
        sql.query("SELECT isUsed, exclusionReason FROM run_photos WHERE photoId = 'p'").use {
            assertTrue(it.moveToFirst())
            assertTrue(it.isNull(0) && it.isNull(1))
        }
        assertEquals(listOf("s"), repository.observeDetails("a").first()!!.photos.map { it.id })
        assertEquals(1, repository.observeProjects().first().first { it.project.id == "a" }.photoCount)
    }

    @Test
    fun detailsKeepLatestSuccessfulModelIndependentlyOfTheLatestRun() = runBlocking {
        repository.create(Project("a", "А"))
        repository.create(Project("b", "Б"))
        run("new-b", "a", 2)
        run("new-a", "a", 2)
        run("old", "a", 1)
        run("failed", "a", 3, "ERROR")
        run("other", "b", 4)
        model("selected", "new-b")
        model("sameTime", "new-a")
        model("late", "old")
        model("another", "other")
        db.close()
        open()
        val details = repository.observeDetails("a").first()!!
        assertEquals("failed", details.latestRun?.id)
        assertEquals(RunStatus.ERROR, details.latestRun?.status)
        assertEquals("selected", details.latestModel?.id)
        assertEquals("another", repository.observeDetails("b").first()!!.latestModel?.id)
    }

    @Test
    fun cascadingDeleteOnlyTouchesSelectedProjectAndRejectsLateResults() = runBlocking {
        for (id in listOf("a", "b")) {
            repository.create(Project(id, "Одинаковое название"))
            photo(id, id)
            run(id, id)
            model(id, id)
            attach(id, id, id)
            File(files.directory(id), "photos/test.jpg").writeText(id)
        }
        val exported = File(root, "export.glb").apply { writeText("Файл пользователя") }
        repository.delete("a")
        for (table in listOf("projects", "photos", "reconstruction_runs", "reconstruction_models", "run_photos")) {
            assertEquals(table, 1, count(table))
        }
        assertFalse(files.directory("a").exists())
        assertEquals("b", File(files.directory("b"), "photos/test.jpg").readText())
        assertEquals("b", repository.observeDetails("b").first()!!.latestModel?.id)
        assertTrue(exported.isFile)
        rejects { model("late", "a") }
    }

    @Test
    fun cleanupFailureSurvivesRestartAndDoesNotFollowLink() = runBlocking {
        repository.create(Project("a", "Комната"))
        repository.create(Project("b", "Комната"))
        val other = files.directory("b")
        val original = File(other, "photos/keep.jpg").apply { writeText("Снимок") }
        val dir = files.directory("a")
        val moved = File(root, "moved")
        assertTrue(dir.renameTo(moved))
        Os.symlink(other.path, dir.path)
        try {
            assertTrue(runCatching { repository.delete("a") }.exceptionOrNull() is
                ru.roomreconstruction.domain.CleanupPendingException)
            db.close()
            open()
            assertFalse(db.projectDao().exists("a"))
            assertEquals("a", db.projectDao().deletions().single().projectId)
        } finally {
            assertTrue(dir.delete())
            assertTrue(moved.renameTo(dir))
        }
        repository.cleanProject("a")
        assertTrue(db.projectDao().deletions().isEmpty())
        assertFalse(dir.exists())
        assertEquals("Снимок", original.readText())
    }

    @Test
    fun failedDeleteRestoresOriginalFolder() = runBlocking {
        repository.create(Project("a", "А"))
        val file = File(files.directory("a"), "models/file").apply { writeText("test") }
        sql.execSQL("CREATE TRIGGER fail_delete BEFORE DELETE ON projects BEGIN SELECT RAISE(ABORT, 'stop'); END")
        assertTrue(runCatching { repository.delete("a") }.exceptionOrNull() is SQLiteException)
        assertEquals("test", file.readText())
        assertTrue(db.projectDao().exists("a"))
    }

    @Test
    fun interruptedDeleteIsRecoveredOnReopen() = runBlocking {
        repository.create(Project("keep", "Оставить"))
        repository.create(Project("remove", "Удалить"))
        files.stageDeletion("keep")
        val pending = files.stageDeletion("remove")!!
        db.projectDao().delete("remove")
        db.close()
        open()
        assertEquals("keep", repository.observeProjects().first().single().project.id)
        assertTrue(files.directory("keep").isDirectory)
        assertFalse(pending.exists())
    }

    @Test
    fun failedCleanupDoesNotBlockOtherProjectsOrDeleteExternalContent() = runBlocking {
        repository.create(Project("keep", "Комната"))
        val keptFile = File(files.directory("keep"), "photos/original.jpg")
        keptFile.writeText("test")
        val link = File(root, ".deleting-stale")
        Os.symlink(files.directory("keep").absolutePath, link.absolutePath)
        try {
            db.close()
            open()
            assertEquals("keep", repository.observeProjects().first().single().project.id)
            assertEquals("test", keptFile.readText())
            assertTrue(link.exists())
        } finally {
            assertTrue(link.delete())
        }
    }

    @Test
    fun invalidLocationOrWriteFailureCannotInsertProject() = runBlocking {
        assertTrue(runCatching { repository.create(Project("../other", "А")) }.isFailure)
        assertTrue(root.createNewFile())
        assertTrue(runCatching { repository.create(Project("b", "Б")) }.isFailure)
        assertEquals(0, count("projects"))
    }
}
