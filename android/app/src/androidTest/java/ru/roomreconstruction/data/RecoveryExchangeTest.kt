package ru.roomreconstruction.data

import android.graphics.Bitmap
import android.graphics.Color
import androidx.room.Room
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.io.IOException
import java.util.UUID
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.ResponseBody
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import retrofit2.Response
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.data.remote.ProjectRemote
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.data.remote.checked
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.PhotoSource
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.RunStatus

class RecoveryExchangeTest {
    @Test
    fun lostReceiptSurvivesReopenAndResumesFromHistory() = runBlocking {
        assumeTrue(InstrumentationRegistry.getArguments().getString("exchange") == "1")
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val project = UUID.randomUUID().toString()
        val root = File(context.cacheDir, project)
        val files = ProjectFiles(root)
        val server = ReconstructionApi.create()
        var starts = 0
        val api = object : ReconstructionApi by server {
            override suspend fun startRun(
                project: String,
                runId: String,
                photoIds: List<String>,
                photoHashes: List<String>,
                config: String,
            ): Response<ResponseBody> {
                starts++
                val response = server.startRun(project, runId, photoIds, photoHashes, config)
                assertEquals(202, response.code())
                response.checked().close()
                throw IOException("Потеря подтверждения после приёма запуска")
            }
        }
        fun open() = Room.databaseBuilder(context, ProjectDatabase::class.java, project).build()
        var db = open()
        try {
            val repository = RoomProjectRepository(db.projectDao(), files, ProjectRemote(api))
            repository.create(Project(project, "Потеря ответа"))
            // Три однотонных JPEG дают реальный отказ сопоставления.
            for (color in listOf(Color.RED, Color.GREEN, Color.BLUE)) {
                val source = PhotoSource { output ->
                    val image = Bitmap.createBitmap(640, 480, Bitmap.Config.ARGB_8888)
                    image.eraseColor(color)
                    check(image.compress(Bitmap.CompressFormat.JPEG, 90, output))
                    image.recycle()
                }
                assertEquals(PhotoResult.ADDED, repository.importPhoto(project, source))
            }
            val store = RunStore(db, repository, files)
            val run = store.create(project).id
            ReconstructionCoordinator(context, store, api).refresh(project, run)
            val local = requireNotNull(store.active(project, run))
            assertEquals(RunStatus.QUEUED, local.status)
            assertNotNull(local.errorMessage)
            db.close()
            db = open()
            val reopened = RoomProjectRepository(db.projectDao(), files, ProjectRemote(api))
            val restored = RunStore(db, reopened, files)
            val coordinator = ReconstructionCoordinator(context, restored, api)
            repeat(2) { assertTrue(coordinator.refreshProject(project)) }
            withTimeout(90_000) {
                while (restored.active(project, run) != null) {
                    delay(500)
                    coordinator.refresh(project, run)
                }
            }
            db.close()
            db = open()
            val row = db.runDao().history(project).first().single()
            assertEquals(run, row.run.id)
            assertEquals(RunStatus.ERROR, row.run.status)
            assertTrue(row.run.errorMessage.orEmpty().contains("связанную серию"))
            assertEquals(3, row.photos.size)
            val runs = api.history(project).checked().use { JSONObject(it.string()).getJSONArray("runs") }
            assertEquals(1, runs.length())
            assertEquals(row.run.serverNumber, runs.getJSONObject(0).getLong("runNumber"))
            assertEquals(1, starts)
        } finally {
            db.close()
            context.deleteDatabase(project)
            root.deleteRecursively()
            ProjectRemote(server).delete(project)
        }
    }
}
