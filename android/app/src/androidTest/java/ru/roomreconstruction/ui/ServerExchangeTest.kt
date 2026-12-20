package ru.roomreconstruction.ui

import android.os.ParcelFileDescriptor
import android.util.Log
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.room.Room
import androidx.test.platform.app.InstrumentationRegistry
import java.io.File
import java.security.MessageDigest
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import ru.roomreconstruction.MainActivity
import ru.roomreconstruction.R
import ru.roomreconstruction.data.RoomProjectRepository
import ru.roomreconstruction.data.remote.ProjectRemote
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.PhotoSource
import ru.roomreconstruction.domain.RunStatus

/** Только по явному параметру. Используются четыре тестовых JPEG из /data/local/tmp. */
class ServerExchangeTest {
    @get:Rule
    val compose = createAndroidComposeRule<MainActivity>()

    private fun label(id: Int) = compose.activity.getString(id)

    private fun waitFor(matcher: SemanticsMatcher) {
        compose.waitUntil(30_000) { compose.onAllNodes(matcher).fetchSemanticsNodes().isNotEmpty() }
    }

    /** Снимок окна включает отдельный слой GLSurfaceView. Сравниваем только область модели. */
    private fun checkGestures() {
        val area = compose.onNodeWithContentDescription(label(R.string.viewer_gestures))
        val bounds = area.fetchSemanticsNode().boundsInWindow
        val automation = InstrumentationRegistry.getInstrumentation().uiAutomation
        fun sample(): List<Int> {
            val screen = checkNotNull(automation.takeScreenshot())
            return try {
                List(20 * 20) { i ->
                    val x = bounds.left + bounds.width * (i % 20 + 1) / 21
                    val y = bounds.top + bounds.height * (i / 20 + 1) / 21
                    screen.getPixel(x.toInt(), y.toInt())
                }
            } finally {
                screen.recycle()
            }
        }
        compose.waitUntil(10_000) { sample().distinct().size > 50 }
        val initial = sample()
        fun checkChange(previous: List<Int>) {
            compose.waitUntil(10_000) {
                val current = sample()
                current.indices.count { current[it] != previous[it] } > 50
            }
        }
        area.performTouchInput {
            val delta = Offset(width * 0.12f, 0f)
            down(0, center - delta)
            down(1, center + delta)
            moveTo(0, center - delta * 2f)
            moveTo(1, center + delta * 2f)
            up(1)
            up(0)
        }
        checkChange(initial)
        val zoomed = sample()
        area.performTouchInput {
            val delta = Offset(width * 0.12f, 0f)
            down(0, center - delta)
            down(1, center + delta)
            updatePointerTo(0, center)
            updatePointerTo(1, center + delta * 2f)
            move()
            up(1)
            up(0)
        }
        checkChange(zoomed)
        compose.onNodeWithText(label(R.string.reset_view)).performClick()
        compose.waitUntil(10_000) { sample() == initial }
    }

    @Test
    fun realServerContinuesAfterLeavingCard() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("exchange") == "1")
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val app = instrumentation.targetContext
        val db = Room.databaseBuilder(app, ProjectDatabase::class.java, "projects.db").build()
        val files = ProjectFiles(File(app.filesDir, "projects"))
        val repository = RoomProjectRepository(db.projectDao(), files, ProjectRemote(ReconstructionApi.create()))
        val name = "Проверка ${System.nanoTime()}"
        try {
            waitFor(hasText(label(R.string.create_project)) and isEnabled())
            compose.onNodeWithText(label(R.string.create_project)).performClick()
            compose.onNode(hasSetTextAction()).performTextReplacement(name)
            compose.onNodeWithText(label(R.string.create)).performClick()
            waitFor(hasText(label(R.string.photos)))
            val project = runBlocking {
                val id = repository.observeProjects().first().single { it.project.name == name }.project.id
                val local = RoomProjectRepository(db.projectDao(), files)
                for (index in 0..3) {
                    val source = PhotoSource.fromStream {
                        val descriptor = instrumentation.uiAutomation.executeShellCommand(
                            "cat /data/local/tmp/room-stage6/0000$index.jpg",
                        )
                        ParcelFileDescriptor.AutoCloseInputStream(descriptor)
                    }
                    assertEquals(PhotoResult.ADDED, repository.importPhoto(id, source))
                    if (index == 0) {
                        val photo = repository.observeDetails(id).first()!!.photos.single().id
                        assertEquals(PhotoResult.DUPLICATE, repository.importPhoto(id, source))
                        repository.setIncluded(id, photo, false)
                        assertEquals(PhotoResult.RESTORED, repository.importPhoto(id, source))
                        assertEquals(photo, repository.observeDetails(id).first()!!.photos.single().id)
                        // Исключение без соединения будет передано перед добавлением второго файла.
                        local.setIncluded(id, photo, false)
                    }
                    if (index == 1) {
                        val room = repository.observeDetails(id).first()!!.project
                        val active = ProjectRemote(ReconstructionApi.create()).ensure(room)
                        assertEquals(setOf(repository.observeDetails(id).first()!!.photos.single().id), active)
                        val excluded = repository.observeExcluded(id).first().single()
                        repository.setIncluded(id, excluded.id, true)
                    }
                }
                id
            }

            fun leave() {
                compose.onNodeWithContentDescription(label(R.string.back)).performClick()
                waitFor(hasText(name) and hasClickAction())
            }
            fun open() {
                compose.onNodeWithText(name).performClick()
                waitFor(hasText(label(R.string.photos)))
                compose.onNode(hasScrollToIndexAction()).performScrollToIndex(5)
            }
            leave()
            open()
            val build = hasText(label(R.string.build_model)) and isEnabled()
            waitFor(build)
            compose.onNode(build).performScrollTo().performClick()
            waitFor(hasText(label(R.string.queued)) or hasText(label(R.string.processing)))
            leave()
            runBlocking {
                val run = repository.observeDetails(project).first()!!.latestRun!!.id
                Log.i("RoomExchange", "project=$project run=$run")
                val dao = db.runDao()
                withTimeout(300_000) {
                    var previous = ""
                    while (true) {
                        val current = checkNotNull(dao.find(project, run))
                        val state = "${current.status} ${current.currentStage}"
                        if (state != previous) Log.i("RoomExchange", state)
                        previous = state
                        if (current.status == RunStatus.ERROR) fail(current.errorMessage)
                        if (current.status == RunStatus.READY) break
                        assertNull(dao.model(run))
                        delay(300)
                    }
                }
                assertEquals(4, dao.participation(run).count { it.isUsed == true })
                assertEquals("models/$run.glb", dao.model(run)?.filePath)
                val result = files.modelFile(project, run)
                val sha = MessageDigest.getInstance("SHA-256")
                result.forEachBlock { bytes, count -> sha.update(bytes, 0, count) }
                Log.i("RoomExchange", "bytes=${result.length()} sha256=${sha.digest().toHexString()}")
                assertTrue(result.length() > 28)
                assertNotNull(dao.model(run)?.sha256)
                assertFalse(files.modelFile(project, run, pending = true).exists())
            }
            open()
            compose.onNode(hasScrollToIndexAction()).performScrollToIndex(5)
            compose.onNodeWithText(label(R.string.has_model)).performScrollTo().assertIsDisplayed()
            compose.onNodeWithText(label(R.string.open_model)).performScrollTo().performClick()
            val rendered = hasText(label(R.string.reset_view)) and isEnabled()
            waitFor(rendered)
            checkGestures()
            compose.onNodeWithText(label(R.string.export_glb)).assertIsEnabled()
            compose.onNodeWithContentDescription(label(R.string.back_to_project)).performClick()
            waitFor(hasScrollToIndexAction())
            compose.onNode(hasScrollToIndexAction()).performScrollToIndex(7)
            compose.onNodeWithText(label(R.string.run_photos)).performScrollTo().performClick()
            waitFor(hasText(app.getString(R.string.run_photo_used, 1)))
            compose.onNodeWithText(label(R.string.history_open)).performScrollTo().performClick()
            waitFor(rendered)
            compose.onNodeWithText(label(R.string.scale_note)).assertIsDisplayed()
        } finally {
            db.close()
        }
    }
}
