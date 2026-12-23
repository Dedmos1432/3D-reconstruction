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
        compose.waitUntil(30_000) {
            try {
                compose.onAllNodes(matcher).fetchSemanticsNodes().isNotEmpty()
            } catch (error: IllegalStateException) {
                if (error.message?.contains("No compose hierarchies") != true) throw error
                false // The system picker still owns the foreground window.
            }
        }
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
        compose.onNodeWithText(label(R.string.export_glb)).performClick()
        val deadline = android.os.SystemClock.elapsedRealtime() + 15_000
        while (automation.rootInActiveWindow?.packageName?.toString()?.contains("documentsui", ignoreCase = true) != true) {
            check(android.os.SystemClock.elapsedRealtime() < deadline) { "Системный диалог экспорта не открыт" }
            android.os.SystemClock.sleep(200)
        }
        automation.executeShellCommand("input keyevent KEYCODE_BACK").close()
        compose.waitUntil(15_000) { sample() == zoomed }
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
            waitFor(hasText(label(R.string.run_status)))
            waitFor(hasText(label(R.string.queued)) or hasText(label(R.string.processing)))
            waitFor(hasText(label(R.string.update_status)))
            compose.onNodeWithContentDescription(label(R.string.back_to_project)).performClick()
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
            compose.onNodeWithContentDescription(label(R.string.back_to_status)).performClick()
            waitFor(hasText(label(R.string.run_status)))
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

    /** Uses a project built by the preceding real exchange, only with an explicit projectId. */
    @Test
    fun exportAndRepairFailedSelection() {
        val project = InstrumentationRegistry.getArguments().getString("reuseProject")
        assumeTrue("Нужен проект с реальной готовой моделью", !project.isNullOrBlank())
        val id = checkNotNull(project)
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val app = instrumentation.targetContext
        val db = Room.databaseBuilder(app, ProjectDatabase::class.java, "projects.db").build()
        val files = ProjectFiles(File(app.filesDir, "projects"))
        val repository = RoomProjectRepository(db.projectDao(), files, ProjectRemote(ReconstructionApi.create()))
        val dao = db.runDao()
        try {
            val initial = runBlocking { checkNotNull(repository.observeDetails(id).first()) }
            val originalRun = checkNotNull(initial.latestModel).runId
            val originalPhotos = runBlocking {
                dao.inputs(id, originalRun).map { it.id }.also { original ->
                    initial.photos.filter { it.id !in original }.forEach { repository.setIncluded(id, it.id, false) }
                    original.filter { photo -> initial.photos.none { it.id == photo } }
                        .forEach { repository.setIncluded(id, it, true) }
                }
            }

            fun openCard(count: Int) {
                waitFor(hasText(initial.project.name) and hasClickAction())
                compose.onNodeWithText(initial.project.name).performClick()
                waitFor(hasText(label(R.string.photos)))
                compose.onNode(hasScrollToIndexAction()).performScrollToIndex(count + 1)
            }

            fun backFromViewer() {
                compose.onNodeWithContentDescription(label(R.string.back_to_status)).performClick()
                waitFor(hasText(label(R.string.run_status)))
                compose.onNodeWithContentDescription(label(R.string.back_to_project)).performClick()
                waitFor(hasScrollToIndexAction())
            }

            fun leaveCard() {
                compose.onNodeWithContentDescription(label(R.string.back)).performClick()
                waitFor(hasText(initial.project.name) and hasClickAction())
            }

            fun openPreviousModel(count: Int) {
                compose.onNode(hasScrollToIndexAction()).performScrollToIndex(count + 1)
                compose.onNodeWithText(label(R.string.open_model)).performScrollTo().performClick()
                waitFor(hasText(label(R.string.reset_view)) and isEnabled())
            }

            openCard(originalPhotos.size)
            openPreviousModel(originalPhotos.size)
            compose.onNodeWithText(label(R.string.export_glb)).performClick()
            val automation = instrumentation.uiAutomation
            val until = android.os.SystemClock.elapsedRealtime() + 20_000
            var saved = false
            val exportName = "stage7-$originalRun-${System.nanoTime()}.glb"
            while (!saved && android.os.SystemClock.elapsedRealtime() < until) {
                val root = automation.rootInActiveWindow
                if (root?.packageName?.toString()?.contains("documentsui", ignoreCase = true) == true) {
                    val filename = root.findAccessibilityNodeInfosByViewId("android:id/title").firstOrNull()
                    if (filename != null && filename.text?.toString() != exportName) {
                        val args = android.os.Bundle().apply {
                            putCharSequence(android.view.accessibility.AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, exportName)
                        }
                        filename.performAction(android.view.accessibility.AccessibilityNodeInfo.ACTION_SET_TEXT, args)
                    }
                    val button = (root.findAccessibilityNodeInfosByViewId("android:id/button1") +
                        root.findAccessibilityNodeInfosByText("Save") +
                        root.findAccessibilityNodeInfosByText("Сохранить")).firstOrNull {
                        val text = it.text?.toString().orEmpty()
                        it.isEnabled && (text.equals("Save", ignoreCase = true) ||
                            text.equals("Сохранить", ignoreCase = true))
                    }
                    if (button != null) {
                        val target = if (button.isClickable) button else button.parent
                        saved = target?.performAction(android.view.accessibility.AccessibilityNodeInfo.ACTION_CLICK) == true
                    }
                }
                if (!saved) android.os.SystemClock.sleep(200)
            }
            assertTrue("Не удалось сохранить модель через системный диалог", saved)
            waitFor(hasText(label(R.string.export_done)))
            Log.i("RoomExchange", "Export verified for run=$originalRun")
            backFromViewer()
            leaveCard()

            // Three distinct valid JPEGs with no features, only as negative test input.
            val rejected = runBlocking {
                originalPhotos.forEach { repository.setIncluded(id, it, false) }
                for (color in listOf(android.graphics.Color.RED, android.graphics.Color.GREEN, android.graphics.Color.BLUE)) {
                    val image = android.graphics.Bitmap.createBitmap(640, 480, android.graphics.Bitmap.Config.ARGB_8888)
                    image.eraseColor(color)
                    val bytes = java.io.ByteArrayOutputStream().use { out ->
                        check(image.compress(android.graphics.Bitmap.CompressFormat.JPEG, 90, out))
                        out.toByteArray()
                    }
                    image.recycle()
                    val imported = repository.importPhoto(id, PhotoSource.fromStream { bytes.inputStream() })
                    assertTrue(imported in setOf(PhotoResult.ADDED, PhotoResult.RESTORED))
                }
                checkNotNull(repository.observeDetails(id).first()).photos.map { it.id }
            }
            openCard(rejected.size)
            compose.onNodeWithText(label(R.string.build_model)).performScrollTo().performClick()
            waitFor(hasText(label(R.string.fix_selection)))
            compose.onNodeWithText("Без связей", substring = true).assertIsDisplayed()
            val failedRun = runBlocking {
                val details = checkNotNull(repository.observeDetails(id).first())
                val failed = checkNotNull(details.latestRun)
                assertEquals(RunStatus.ERROR, failed.status)
                assertNotEquals(originalRun, failed.id)
                assertEquals(originalRun, details.latestModel?.runId)
                failed.id
            }
            compose.onNodeWithText(label(R.string.fix_selection)).performClick()
            waitFor(hasScrollToIndexAction())
            openPreviousModel(rejected.size)
            backFromViewer()
            leaveCard()

            runBlocking {
                rejected.forEach { repository.setIncluded(id, it, false) }
                originalPhotos.forEach { repository.setIncluded(id, it, true) }
            }
            openCard(originalPhotos.size)
            compose.onNodeWithText(label(R.string.retry_model)).performScrollTo().performClick()
            waitFor(hasText(label(R.string.run_status)))
            val retried = runBlocking {
                withTimeout(30_000) {
                    while (true) {
                        val run = checkNotNull(repository.observeDetails(id).first()).latestRun
                        if (run != null && run.id != originalRun && run.id != failedRun && run.serverNumber != null) {
                            return@withTimeout run.id
                        }
                        delay(300)
                    }
                    error("Запуск не принят")
                }
            }
            Log.i("RoomExchange", "repaired=$retried failed=$failedRun previous=$originalRun")
            // Leave the app after the server accepts the new run.
            automation.executeShellCommand("input keyevent KEYCODE_HOME").close()
            runBlocking {
                withTimeout(300_000) {
                    while (true) {
                        val run = checkNotNull(dao.find(id, retried))
                        if (run.status == RunStatus.ERROR) fail(run.errorMessage)
                        if (run.status == RunStatus.READY) break
                        delay(500)
                    }
                }
                assertEquals(retried, repository.observeDetails(id).first()?.latestModel?.runId)
                assertNotNull(dao.model(originalRun))
            }
        } finally {
            db.close()
        }
    }

    @Test
    fun missingModelLinksToHistoryAndCanReopen() {
        val project = InstrumentationRegistry.getArguments().getString("reuseProject")
        assumeTrue("Нужен проект с реальной готовой моделью", !project.isNullOrBlank())
        val id = checkNotNull(project)
        val app = InstrumentationRegistry.getInstrumentation().targetContext
        val db = Room.databaseBuilder(app, ProjectDatabase::class.java, "projects.db").build()
        val files = ProjectFiles(File(app.filesDir, "projects"))
        val repository = RoomProjectRepository(db.projectDao(), files)
        try {
            val details = runBlocking { checkNotNull(repository.observeDetails(id).first()) }
            val run = checkNotNull(details.latestModel).runId
            val source = files.modelFile(id, run)
            val backup = File(source.parentFile, "$run.glb.probe")
            check(source.isFile && !backup.exists() && source.renameTo(backup))
            try {
                waitFor(hasText(details.project.name) and hasClickAction())
                compose.onNodeWithText(details.project.name).performClick()
                waitFor(hasScrollToIndexAction())
                compose.onNode(hasScrollToIndexAction()).performScrollToIndex(details.photos.size + 1)
                compose.onNodeWithText(label(R.string.open_model)).performScrollTo().performClick()
                waitFor(hasText(label(R.string.model_missing)))
                compose.onNodeWithText(label(R.string.retry_view)).assertIsEnabled()
                compose.onNodeWithText(label(R.string.back_to_history)).performClick()
                waitFor(hasText(label(R.string.run_history)))
            } finally {
                check(backup.renameTo(source))
            }
            compose.onAllNodesWithText(label(R.string.history_open)).onFirst().performScrollTo().performClick()
            waitFor(hasText(label(R.string.reset_view)) and isEnabled())
            assertTrue(source.isFile)
        } finally {
            db.close()
        }
    }
}
