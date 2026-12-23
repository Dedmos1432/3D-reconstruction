package ru.roomreconstruction.data.remote

import java.io.File
import java.security.MessageDigest
import java.util.UUID
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.asRequestBody
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import ru.roomreconstruction.BuildConfig

/** Проверка настоящего Retrofit и локального Uvicorn без Android Runtime. */
class RunApiExchangeTest {
    @Test
    fun acceptedSetSurvivesEditAndRetry() {
        val folder = System.getenv("TKR_EXCHANGE_IMAGES")
        assumeTrue("Нужны четыре контрольных JPEG и локальный сервер", !folder.isNullOrBlank())
        check(BuildConfig.BASE_URL == "http://127.0.0.1:8000/")
        val files = File(requireNotNull(folder)).listFiles().orEmpty()
            .filter { it.isFile && it.extension.lowercase() in setOf("jpg", "jpeg") }.sorted()
        require(files.size == 4)
        val ids = listOf("a", "b", "c", "d")
        val hashes = files.map { digest(it.readBytes()) }
        val project = UUID.randomUUID().toString()
        val run = UUID.randomUUID().toString()
        val api = ReconstructionApi.create()

        runBlocking {
            api.createProject(project, "Проверка обмена").checked().close()
            for ((id, file) in ids.zip(files)) {
                val body = MultipartBody.Builder().setType(MultipartBody.FORM)
                    .addFormDataPart("photoIds", id)
                    .addFormDataPart("photos", file.name, file.asRequestBody("image/jpeg".toMediaType()))
                    .build()
                api.addPhoto(project, body).checked().close()
            }
            suspend fun start() = api.startRun(project, run, ids, hashes, "{}").let { response ->
                assertEquals(202, response.code())
                response.checked().use { it.string() }
            }
            val receipt = start()
            assertTrue(receipt.contains(run))
            val number = checkNotNull(Regex("\\\"runNumber\\\":(\\d+)").find(receipt)).groupValues[1]
            val history = api.history(project).checked().use { it.string() }
            assertTrue(history.contains(run))
            assertTrue(history.contains("\"runNumber\":$number"))
            api.setIncluded(project, ids.last(), false).checked().close()
            assertEquals(receipt, start())
            val foreign = api.status(run, UUID.randomUUID().toString())
            foreign.errorBody()?.close()
            assertEquals(404, foreign.code())

            withTimeout(300_000) {
                while (true) {
                    val state = api.status(run, project).checked().use { it.string() }
                    check(!state.contains("\"ERROR\"")) { state }
                    if (state.contains("\"READY\"")) {
                        val model = api.model(run, project)
                        assertEquals(run, model.headers()["X-Run-Id"])
                        val bytes = model.checked().use { it.bytes() }
                        assertEquals("glTF", bytes.decodeToString(0, 4))
                        assertTrue(state.contains(digest(bytes)))
                        val completed = api.history(project).checked().use { it.string() }
                        assertTrue(completed.contains("\"latestModelRunId\":\"$run\""))
                        assertTrue(completed.contains("\"runNumber\":$number"))
                        val removal = api.deleteProject(project).checked().use { it.string() }
                        assertTrue(removal.contains("\"cleanupPending\":false"))
                        val removed = api.model(run, project)
                        removed.errorBody()?.close()
                        assertEquals(404, removed.code())
                        break
                    }
                    delay(2_000)
                }
            }
        }
    }

    private fun digest(bytes: ByteArray) = MessageDigest.getInstance("SHA-256")
        .digest(bytes).joinToString("") { "%02x".format(it) }
}
