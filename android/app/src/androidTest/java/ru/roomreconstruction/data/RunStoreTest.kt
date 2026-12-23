package ru.roomreconstruction.data

import androidx.room.Room
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.io.IOException
import okhttp3.ResponseBody
import okhttp3.ResponseBody.Companion.toResponseBody
import retrofit2.Response
import org.json.JSONObject
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.data.remote.RemoteFailure
import ru.roomreconstruction.data.remote.checked
import java.util.UUID
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import ru.roomreconstruction.data.local.PhotoEntity
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.MissingModel
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

class RunStoreTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val db = Room.inMemoryDatabaseBuilder(context, ProjectDatabase::class.java).build()
    private val dao = db.runDao()
    private val root = File(context.cacheDir, UUID.randomUUID().toString())
    private val files = ProjectFiles(root)
    private val repository = RoomProjectRepository(db.projectDao(), files)
    private val store = RunStore(db, repository, files)
    private val report = mapOf<String, String?>("a" to null, "b" to null, "c" to null)

    @Before
    fun prepare() = runBlocking {
        repository.create(Project("p", "Зал"))
        repository.create(Project("q", "Кухня"))
        for (id in "abcx") {
            val owner = if (id == 'x') "q" else "p"
            db.projectDao().insertPhoto(
                PhotoEntity("$id", owner, "photos/$id.jpg", "thumbnails/$id.jpg", 20, 20, 1, "$id"),
            )
        }
    }

    @After
    fun cleanup() {
        db.close()
        root.deleteRecursively()
    }

    @Test
    fun snapshotDoesNotChangeAndFailureUsesNewId() = runBlocking {
        val first = store.create("p")
        val run = first.id
        val config = org.json.JSONObject(first.processingParameters)
        assertEquals(1600, config.getInt("max_image_size"))
        assertEquals(2400, config.getInt("retry_image_size"))
        store.connectionNotice("p", run, "Нет ответа")
        assertEquals(RunStatus.QUEUED, store.active("p", run)?.status)
        store.connectionNotice("p", run, null)
        assertNull(store.active("p", run)?.errorMessage)
        repository.setIncluded("p", "a", false)
        assertEquals(report.keys, store.inputs("p", run).map { it.id }.toSet())
        assertTrue(dao.participation(run).all { it.isUsed == null })
        assertTrue(runCatching { store.create("p") }.isFailure)
        assertEquals(1, dao.pending().size)
        store.fail("p", run, "Ошибка", report + ("b" to "Нет связи"))
        assertEquals(false, dao.participation(run)[1].isUsed)
        assertEquals("Нет связи", dao.participation(run)[1].exclusionReason)
        assertFalse(store.advance("p", run, RunStage.SAVING))
        db.projectDao().setIncluded("p", "a", true)
        assertNotEquals(run, store.create("p").id)
    }

    @Test
    fun onlyRegisteredIntactModelsOfTheProjectCanOpen() = runBlocking {
        val models = RoomModelRepository(db, repository, files, context)
        val id = store.create("p").id
        assertTrue(runCatching { models.open("p", id) }.exceptionOrNull() is MissingModel)
        store.advance("p", id, RunStage.SAVING)
        assertTrue(dao.finish("p", id, report, null, "models/$id.glb"))
        assertTrue(runCatching { models.open("p", id) }.exceptionOrNull() is MissingModel)
        files.modelFile("p", id).writeBytes(ByteArray(64))
        assertTrue(runCatching { models.open("q", id) }.exceptionOrNull() is MissingModel)
        assertTrue(runCatching { models.open("p", id) }.exceptionOrNull() is IllegalArgumentException)
        val next = store.create("p").id
        store.fail("p", next, "Нет связей")
        val history = models.history("p").first()
        assertEquals(2, history.size)
        assertEquals(id, history.single { it.hasModel }.run.id)
        assertTrue(history.single { it.hasModel }.photos.all { it.used == true })
        assertEquals("Нет связей", history.single { !it.hasModel }.run.errorMessage)
    }

    @Test
    fun permanentModelFailureDoesNotRetryLikeNetworkLoss() {
        fun failure(code: String, http: Int): Throwable? {
            val json = """{"error":{"code":"$code","message":"Ошибка чтения.","action":"Проверьте файл."}}"""
            return runCatching { Response.error<ResponseBody>(http, json.toResponseBody()).checked() }.exceptionOrNull()
        }
        assertTrue(failure("damaged_model", 500) is RemoteFailure)
        assertTrue(failure("missing_model", 500) is RemoteFailure)
        assertTrue(failure("storage_error", 503) is IOException)
    }

    @Test
    fun manualRefreshRetainsConfirmedStateOnNetworkFailure() = runBlocking {
        val run = store.create("p").id
        var calls = 0
        val api = object : ReconstructionApi by ReconstructionApi.create() {
            override suspend fun status(id: String, project: String): Response<ResponseBody> {
                assertEquals(run, id)
                assertEquals("p", project)
                calls++
                if (calls == 2) throw IOException("Нет связи")
                val stage = if (calls == 1) "SFM" else "MESH_GENERATION"
                return Response.success(JSONObject().apply {
                    put("runId", run)
                    put("projectId", project)
                    put("runNumber", if (calls == 4) 43 else 42)
                    put("createdAt", 123456789)
                    put("photoIds", org.json.JSONArray(listOf("a", "b", "c")))
                    put("status", "PROCESSING")
                    put("currentStage", stage)
                    if (calls > 1) put("stageDetail", "MESH_VERIFICATION")
                    put("usedPhotoIds", org.json.JSONArray())
                    put("unusedPhotos", org.json.JSONArray())
                }.toString().toResponseBody())
            }
        }
        val coordinator = ReconstructionCoordinator(context, store, api)
        coordinator.refresh("p", run)
        assertEquals(RunStage.SFM, store.active("p", run)?.currentStage)
        coordinator.refresh("p", run)
        assertEquals(RunStatus.PROCESSING, store.active("p", run)?.status)
        assertEquals(RunStage.SFM, store.active("p", run)?.currentStage)
        assertNotNull(store.active("p", run)?.errorMessage)
        coordinator.refresh("p", run)
        assertEquals(RunStage.MESH_VERIFICATION, store.active("p", run)?.currentStage)
        assertNull(store.active("p", run)?.errorMessage)
        assertEquals(42L, store.active("p", run)?.serverNumber)
        assertEquals(3, calls)
        assertEquals(1, dao.pending().size)
        assertNull(dao.model(run))
        coordinator.refresh("p", run)
        assertEquals(RunStatus.ERROR, dao.find("p", run)?.status)
        assertEquals(42L, dao.find("p", run)?.serverNumber)
        assertNull(dao.model(run))
    }

    @Test
    fun serverCreationOrderAndNumberChooseLatestModel() = runBlocking {
        val first = store.create("p").id
        val second = store.create("p").id
        assertEquals(1, store.recordServerIdentity("p", first, 10, 123456789))
        assertEquals(1, store.recordServerIdentity("p", second, 11, 123456789))
        assertEquals(0, store.recordServerIdentity("q", first, 15, 123456789))
        assertEquals(0, store.recordServerIdentity("p", first, 15, 123456789))
        for (run in listOf(second, first)) {
            store.advance("p", run, RunStage.SAVING)
            assertTrue(dao.finish("p", run, report, null, "models/$run.glb"))
        }
        assertEquals(second, repository.observeDetails("p").first()?.latestModel?.runId)
        assertEquals(listOf(second, first), dao.history("p").first().map { it.run.id })
        val later = store.create("p").id
        store.fail("p", later, "Нет общих деталей")
        assertEquals(second, repository.observeDetails("p").first()?.latestModel?.runId)
    }

    @Test
    fun finalTransitionsAndLateDeliveryAreIdempotent() = runBlocking {
        val run = store.create("p").id
        assertFalse(store.advance("q", run, RunStage.SAVING))
        assertTrue(runCatching { dao.finish("p", run, report, null, "models/$run.glb") }.isFailure)
        assertNull(dao.model(run))
        store.advance("p", run, RunStage.SAVING)
        assertTrue(dao.finish("p", run, report, null, "models/$run.glb"))
        assertFalse(dao.finish("p", run, report, null, "models/another.glb"))
        store.fail("p", run, "Поздняя ошибка")
        assertEquals(RunStatus.READY, dao.find("p", run)?.status)
        val later = store.create("p").id
        store.advance("p", later, RunStage.SAVING)
        assertTrue(runCatching { store.save("p", later, "bad".byteInputStream(), "bad", report) }.isFailure)
        assertFalse(files.modelFile("p", later, true).exists())
        store.fail("p", later, "Повреждён файл")
        assertEquals(run, repository.observeDetails("p").first()?.latestModel?.runId)
        assertEquals(3, dao.inputs("p", later).size)
        repository.delete("p")
        store.save("p", later, "late".byteInputStream(), "bad", report)
        assertFalse(files.directory("p").exists())
        assertNull(dao.find("p", later))
        assertTrue(db.projectDao().exists("q"))
    }
}
