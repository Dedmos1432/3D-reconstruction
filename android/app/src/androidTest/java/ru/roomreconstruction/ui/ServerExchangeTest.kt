package ru.roomreconstruction.ui

import android.os.ParcelFileDescriptor
import android.util.Log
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

    @Test
    fun realServerContinuesAfterLeavingCard() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("exchange") == "1")
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val app = instrumentation.targetContext
        val db = Room.databaseBuilder(app, ProjectDatabase::class.java, "projects.db").build()
        val files = ProjectFiles(File(app.filesDir, "projects"))
        val repository = RoomProjectRepository(db.projectDao(), files)
        val name = "Проверка ${System.nanoTime()}"
        try {
            waitFor(hasText(label(R.string.create_project)) and isEnabled())
            compose.onNodeWithText(label(R.string.create_project)).performClick()
            compose.onNode(hasSetTextAction()).performTextReplacement(name)
            compose.onNodeWithText(label(R.string.create)).performClick()
            waitFor(hasText(label(R.string.photos)))
            val project = runBlocking {
                val id = repository.observeProjects().first().single { it.project.name == name }.project.id
                for (index in 0..3) {
                    val source = PhotoSource.fromStream {
                        val descriptor = instrumentation.uiAutomation.executeShellCommand(
                            "cat /data/local/tmp/room-stage6/0000$index.jpg",
                        )
                        ParcelFileDescriptor.AutoCloseInputStream(descriptor)
                    }
                    assertEquals(PhotoResult.ADDED, repository.importPhoto(id, source))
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
                assertFalse(files.modelFile(project, run, pending = true).exists())
            }
            open()
            compose.onNode(hasScrollToIndexAction()).performScrollToIndex(5)
            compose.onNodeWithText(label(R.string.has_model)).performScrollTo().assertIsDisplayed()
        } finally {
            db.close()
        }
    }
}
