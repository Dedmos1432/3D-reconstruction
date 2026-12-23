package ru.roomreconstruction.domain

import java.nio.ByteBuffer
import java.nio.FloatBuffer
import java.nio.IntBuffer
import kotlinx.coroutines.flow.Flow

internal data class RunPhoto(val id: String, val used: Boolean?, val reason: String?)

internal data class HistoryEntry(
    val run: ReconstructionRun,
    val hasModel: Boolean,
    val photos: List<RunPhoto>,
)

internal class TexturedPart(
    val positions: FloatBuffer,
    val uv: FloatBuffer,
    val indices: IntBuffer,
    val atlas: Int,
    val tint: FloatArray,
)

internal class ModelScene(
    val parts: List<TexturedPart>,
    val atlases: List<ByteArray>,
    val checksum: String,
)

internal class OpenedModel(
    val projectId: String,
    val runId: String,
    val scene: ModelScene,
    val bytes: ByteBuffer,
)

internal class MissingModel : Exception()

internal interface ModelRepository {
    fun history(project: String): Flow<List<HistoryEntry>>
    suspend fun open(project: String, run: String): OpenedModel
    suspend fun export(model: OpenedModel, destination: String)
}
