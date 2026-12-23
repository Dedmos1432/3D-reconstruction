package ru.roomreconstruction.data.remote

import java.io.IOException
import java.util.concurrent.TimeUnit
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.ResponseBody
import org.json.JSONObject
import retrofit2.Response
import retrofit2.Retrofit
import retrofit2.http.Body
import retrofit2.http.DELETE
import retrofit2.http.Field
import retrofit2.http.FormUrlEncoded
import retrofit2.http.GET
import retrofit2.http.POST
import retrofit2.http.PUT
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Streaming
import ru.roomreconstruction.BuildConfig
import ru.roomreconstruction.data.UploadPhoto
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

internal interface ReconstructionApi {
    @DELETE("api/projects/{project}")
    suspend fun deleteProject(@Path("project") project: String): Response<ResponseBody>

    @PUT("api/projects/{project}")
    @FormUrlEncoded
    suspend fun createProject(@Path("project") project: String, @Field("name") name: String): Response<ResponseBody>

    @POST("api/projects/{project}/photos")
    suspend fun addPhoto(@Path("project") project: String, @Body body: MultipartBody): Response<ResponseBody>

    @PUT("api/projects/{project}/photos/{photo}")
    suspend fun setIncluded(
        @Path("project") project: String,
        @Path("photo") photo: String,
        @Query("included") included: Boolean,
    ): Response<ResponseBody>

    @FormUrlEncoded
    @POST("api/projects/{project}/runs")
    suspend fun startRun(
        @Path("project") project: String,
        @Field("runId") runId: String,
        @Field("photoIds") photoIds: List<String>,
        @Field("photoHashes") photoHashes: List<String>,
        @Field("config") config: String,
    ): Response<ResponseBody>

    @POST("api/reconstructions")
    suspend fun submit(@Body body: MultipartBody): Response<ResponseBody>

    @GET("api/projects/{project}/runs")
    suspend fun history(@Path("project") project: String): Response<ResponseBody>

    @GET("api/reconstructions/{runId}")
    suspend fun status(@Path("runId") id: String, @Query("projectId") project: String): Response<ResponseBody>

    @Streaming
    @GET("api/reconstructions/{runId}/model")
    suspend fun model(@Path("runId") id: String, @Query("projectId") project: String): Response<ResponseBody>

    companion object {
        fun create(): ReconstructionApi {
            val http = OkHttpClient.Builder()
                .connectTimeout(10, TimeUnit.SECONDS)
                .writeTimeout(90, TimeUnit.SECONDS)
                .readTimeout(90, TimeUnit.SECONDS)
                .callTimeout(180, TimeUnit.SECONDS)
                .followRedirects(false)
                .build()
            return Retrofit.Builder().baseUrl(BuildConfig.BASE_URL).client(http).build()
                .create(ReconstructionApi::class.java)
        }
    }
}

internal data class RunRequestDto(
    val projectId: String,
    val runId: String,
    val config: String,
    val photos: List<UploadPhoto>,
) {
    fun multipart(): MultipartBody {
        val body = MultipartBody.Builder().setType(MultipartBody.FORM)
            .addFormDataPart("projectId", projectId)
            .addFormDataPart("runId", runId)
            .addFormDataPart("config", JSONObject(config).apply { remove("retry_image_size") }.toString())
        for (photo in photos) {
            body.addFormDataPart("photoIds", photo.id)
            body.addFormDataPart("photos", "${photo.id}.jpg", photo.file.asRequestBody("image/jpeg".toMediaType()))
        }
        return body.build()
    }
}

internal class RemoteFailure(val explanation: String) : Exception(explanation)

internal fun JSONObject.explanation(): String =
    listOf(getString("message"), getString("action")).joinToString(" ")

internal fun Response<ResponseBody>.checked(): ResponseBody {
    if (isSuccessful) return checkNotNull(body())
    val json = errorBody()?.use { it.string() }
    val error = json?.let { runCatching { JSONObject(it).optJSONObject("error") }.getOrNull() }
    // Повтор загрузки не исправит отсутствие или повреждение уже зарегистрированного файла.
    val unavailableModel = code() == 500 && error?.optString("code") in setOf("missing_model", "damaged_model")
    if (code() == 429 || (code() in 500..599 && !unavailableModel)) throw IOException()
    if (error != null) throw RemoteFailure(error.explanation())
    error("Некорректный ответ сервера.")
}

internal data class ServerRunIdentity(val number: Long, val createdAt: Long) {
    companion object {
        fun parse(json: JSONObject): ServerRunIdentity? {
            if (!json.has("runNumber")) return null // Older server responses.
            val number = json.getLong("runNumber")
            val createdAt = json.getLong("createdAt")
            require(number > 0 && createdAt > 0)
            return ServerRunIdentity(number, createdAt)
        }
    }
}

internal data class RunStatusDto(
    val status: RunStatus,
    val stage: RunStage?,
    val report: Map<String, String?>,
    val error: String?,
    val checksum: String?,
    val identity: ServerRunIdentity?,
    val affectedFrames: List<Int>,
) {
    companion object {
        fun parse(json: JSONObject, request: RunRequestDto): RunStatusDto {
            require(json.getString("runId") == request.runId && json.getString("projectId") == request.projectId)
            val ids = request.photos.map { it.id }.toSet()
            val source = json.getJSONArray("photoIds")
            require(source.length() == ids.size && (0 until source.length()).map { source.getString(it) }.toSet() == ids)
            val status = RunStatus.valueOf(json.getString("status"))
            val stage = when (val name = json.optString("currentStage", "")) {
                "", "null" -> null
                "MESH_GENERATION" -> if (json.optString("stageDetail") == "MESH_VERIFICATION") {
                    RunStage.MESH_VERIFICATION
                } else {
                    RunStage.MODEL
                }
                else -> RunStage.valueOf(name)
            }
            val report = mutableMapOf<String, String?>()
            val used = json.getJSONArray("usedPhotoIds")
            val unused = json.getJSONArray("unusedPhotos")
            repeat(used.length()) { report[used.getString(it)] = null }
            repeat(unused.length()) {
                val item = unused.getJSONObject(it)
                report[item.getString("photoId")] = item.getString("reason").also { reason -> require(reason.isNotBlank()) }
            }
            require(report.size == used.length() + unused.length())
            if (status == RunStatus.READY || status == RunStatus.ERROR) require(report.keys == ids)
            if (status == RunStatus.PROCESSING) requireNotNull(stage)
            val failure = if (status == RunStatus.ERROR) json.getJSONObject("error") else null
            val details = failure?.optJSONObject("details")
            val affected = buildSet {
                details?.optString("photoId")?.let { add(it) }
                details?.optJSONArray("photoIds")?.let { array ->
                    repeat(array.length()) { add(array.optString(it)) }
                }
            }
            val frames = request.photos.mapIndexedNotNull { index, photo ->
                if (photo.id in affected) index + 1 else null
            }
            val checksum = if (status == RunStatus.READY) {
                require(used.length() >= 3)
                json.getString("modelSha256").also { require(it.matches(Regex("[a-f0-9]{64}"))) }
            } else null
            val identity = ServerRunIdentity.parse(json)
            return RunStatusDto(status, stage, report, failure?.explanation(), checksum, identity, frames)
        }
    }
}
