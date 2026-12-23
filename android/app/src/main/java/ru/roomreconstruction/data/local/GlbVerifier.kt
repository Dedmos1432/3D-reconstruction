package ru.roomreconstruction.data.local

import android.graphics.BitmapFactory
import java.io.File
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.channels.FileChannel
import java.security.MessageDigest
import org.json.JSONObject
import ru.roomreconstruction.domain.ModelScene
import ru.roomreconstruction.domain.TexturedPart

internal class ModelTooLarge(val bytes: Long) : Exception()
internal class AtlasTooLarge(val width: Int, val height: Int) : Exception()

/** Подмножество glTF, записываемое M6. Читаем именно файл D2, а не ответ HTTP. */
internal object GlbVerifier {
    const val MAX_BYTES = 64L * 1024 * 1024
    const val MAX_SIDE = 4096

    fun checkSize(bytes: Long) {
        if (bytes > MAX_BYTES) throw ModelTooLarge(bytes)
    }

    fun checkAtlas(width: Int, height: Int) {
        require(width > 0 && height > 0)
        if (maxOf(width, height) > MAX_SIDE) throw AtlasTooLarge(width, height)
    }

    fun verify(file: File, sha256: String?, incoming: Boolean): ModelScene =
        read(file, sha256, incoming, snapshot = false).first

    fun open(file: File, sha256: String?): Pair<ModelScene, ByteBuffer> =
        read(file, sha256, incoming = false, snapshot = true)

    private fun read(file: File, sha256: String?, incoming: Boolean, snapshot: Boolean): Pair<ModelScene, ByteBuffer> {
        // Новые пределы действуют при загрузке. Модели из прежней истории остаются доступны.
        if (incoming) checkSize(file.length())
        return file.inputStream().channel.use { channel ->
            val size = channel.size()
            require(size in 28..Int.MAX_VALUE.toLong())
            val source = if (snapshot) {
                // Owned snapshot survives a system export dialog and changes to the disk file.
                ByteBuffer.allocateDirect(size.toInt()).apply {
                    while (hasRemaining()) check(channel.read(this) >= 0)
                    check(channel.size() == size)
                    rewind()
                }
            } else channel.map(FileChannel.MapMode.READ_ONLY, 0, size)
            val raw = source.asReadOnlyBuffer()
            val digest = MessageDigest.getInstance("SHA-256")
            digest.update(raw.duplicate())
            val actual = digest.digest().toHexString()
            check(sha256 == null || actual == sha256)
            val bytes = raw.duplicate().order(ByteOrder.LITTLE_ENDIAN)
            require(bytes.int == 0x46546C67 && bytes.int == 2 && bytes.int == size.toInt())
            val jsonSize = bytes.int
            require(bytes.int == 0x4E4F534A && jsonSize in 1..(bytes.remaining() - 8) && jsonSize % 4 == 0)
            val json = ByteArray(jsonSize)
            bytes.get(json)
            val doc = JSONObject(json.toString(Charsets.UTF_8))
            val binSize = bytes.int
            require(bytes.int == 0x004E4942 && binSize == bytes.remaining() && binSize % 4 == 0)
            validate(doc, bytes.slice().order(ByteOrder.LITTLE_ENDIAN), actual, incoming) to raw
        }
    }

    private fun validate(doc: JSONObject, bin: ByteBuffer, digest: String, incoming: Boolean): ModelScene {
        require(doc.getJSONObject("asset").getString("version") == "2.0")
        require(!doc.has("extensionsRequired"))
        val buffers = doc.getJSONArray("buffers")
        val buffer = buffers.getJSONObject(0)
        val size = buffer.getInt("byteLength")
        require(buffers.length() == 1 && !buffer.has("uri") && size > 0 && bin.limit() - size in 0..3)

        fun view(index: Int): ByteBuffer {
            val item = doc.getJSONArray("bufferViews").getJSONObject(index)
            val start = item.optInt("byteOffset", 0)
            val count = item.getInt("byteLength")
            require(item.getInt("buffer") == 0 && !item.has("byteStride"))
            require(start in 0 until size && start % 4 == 0 && count in 1..(size - start))
            val copy = bin.duplicate()
            copy.position(start)
            copy.limit(start + count)
            return copy.slice().order(ByteOrder.LITTLE_ENDIAN)
        }

        val parts = mutableListOf<TexturedPart>()
        val atlases = mutableListOf<ByteArray>()
        val images = doc.getJSONArray("images")
        require(images.length() > 0)
        if (incoming) {
            require(images.length() == 1 && doc.getJSONArray("textures").length() == 1)
            require(!doc.has("extensionsUsed"))
        }
        for (i in 0 until images.length()) {
            val image = images.getJSONObject(i)
            require(!image.has("uri"))
            val bytes = view(image.getInt("bufferView"))
            val content = ByteArray(bytes.remaining())
            bytes.get(content)
            atlases.add(content)
            val options = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeByteArray(content, 0, content.size, options)
            require(options.outWidth > 0 && options.outHeight > 0)
            if (incoming) checkAtlas(options.outWidth, options.outHeight)
            require(options.outMimeType in listOf("image/jpeg", "image/png"))
            require(options.outMimeType == image.getString("mimeType"))
            options.inJustDecodeBounds = false
            options.inSampleSize = (maxOf(options.outWidth, options.outHeight) / 128).coerceAtLeast(1)
            checkNotNull(BitmapFactory.decodeByteArray(content, 0, content.size, options)).recycle()
        }

        fun accessor(index: Int, type: String, component: Int, stride: Int): ByteBuffer {
            val item = doc.getJSONArray("accessors").getJSONObject(index)
            require(!item.has("sparse") && item.getString("type") == type)
            require(item.getInt("componentType") == component)
            val bytes = view(item.getInt("bufferView"))
            val offset = item.optInt("byteOffset", 0)
            val count = item.getInt("count")
            require(offset in 0 until bytes.limit() && offset % 4 == 0)
            require(count in 1..((bytes.limit() - offset) / stride))
            bytes.position(offset)
            bytes.limit(offset + count * stride)
            return bytes.slice().order(ByteOrder.LITTLE_ENDIAN)
        }

        val meshes = doc.getJSONArray("meshes")
        require(meshes.length() > 0)
        val scene = doc.getJSONArray("scenes").getJSONObject(doc.getInt("scene"))
        val nodes = doc.getJSONArray("nodes")
        val reachable = mutableSetOf<Int>()
        val visited = mutableSetOf<Int>()
        val pending = ArrayDeque<Int>()
        val roots = scene.getJSONArray("nodes")
        repeat(roots.length()) { pending.add(roots.getInt(it)) }
        while (pending.isNotEmpty()) {
            val id = pending.removeFirst()
            require(visited.add(id))
            val node = nodes.getJSONObject(id)
            // В M6 единое преобразование уже применено к позициям.
            require(!node.has("matrix") && !node.has("translation") && !node.has("rotation") && !node.has("scale"))
            if (node.has("mesh")) reachable.add(node.getInt("mesh"))
            node.optJSONArray("children")?.let { children ->
                repeat(children.length()) { pending.add(children.getInt(it)) }
            }
        }
        require(reachable == (0 until meshes.length()).toSet())
        for (i in 0 until meshes.length()) {
            val primitives = meshes.getJSONObject(i).getJSONArray("primitives")
            require(primitives.length() > 0)
            for (j in 0 until primitives.length()) {
                val part = primitives.getJSONObject(j)
                require(part.optInt("mode", 4) == 4)
                val mat = doc.getJSONArray("materials").getJSONObject(part.getInt("material"))
                val color = mat.getJSONObject("pbrMetallicRoughness").getJSONObject("baseColorTexture")
                require(color.optInt("texCoord", 0) == 0)
                val texture = doc.getJSONArray("textures").getJSONObject(color.getInt("index"))
                val atlas = texture.getInt("source")
                require(atlas in atlases.indices)
                val factor = mat.getJSONObject("pbrMetallicRoughness").optJSONArray("baseColorFactor")
                val tint = FloatArray(4) { k ->
                    (factor?.getDouble(k)?.toFloat() ?: 1f).also { require(it in 0f..1f) }
                }
                val attrs = part.getJSONObject("attributes")
                val positions = accessor(attrs.getInt("POSITION"), "VEC3", 5126, 12).asFloatBuffer()
                val uv = accessor(attrs.getInt("TEXCOORD_0"), "VEC2", 5126, 8).asFloatBuffer()
                val count = positions.limit() / 3
                require(count >= 3 && uv.limit() == count * 2)
                while (positions.hasRemaining()) require(positions.get().isFinite())
                while (uv.hasRemaining()) {
                    val value = uv.get()
                    require(value.isFinite() && (!incoming || value in 0f..1f))
                }
                // Экспортёр M6 использует UNSIGNED_INT для всех индексов.
                val indices = accessor(part.getInt("indices"), "SCALAR", 5125, 4).asIntBuffer()
                require(indices.remaining() % 3 == 0)
                while (indices.hasRemaining()) {
                    val a = indices.get()
                    val b = indices.get()
                    val c = indices.get()
                    require(a in 0 until count && b in 0 until count && c in 0 until count)
                    require(a != b && a != c && b != c)
                    if (incoming) {
                        val du = uv[2 * b].toDouble() - uv[2 * a]
                        val dv = uv[2 * b + 1].toDouble() - uv[2 * a + 1]
                        val su = uv[2 * c].toDouble() - uv[2 * a]
                        val sv = uv[2 * c + 1].toDouble() - uv[2 * a + 1]
                        require(du * sv != dv * su)
                    }
                    val x = positions[3 * b].toDouble() - positions[3 * a]
                    val y = positions[3 * b + 1].toDouble() - positions[3 * a + 1]
                    val z = positions[3 * b + 2].toDouble() - positions[3 * a + 2]
                    val u = positions[3 * c].toDouble() - positions[3 * a]
                    val v = positions[3 * c + 1].toDouble() - positions[3 * a + 1]
                    val w = positions[3 * c + 2].toDouble() - positions[3 * a + 2]
                    require(x * v != y * u || y * w != z * v || z * u != x * w)
                }
                positions.rewind()
                uv.rewind()
                indices.rewind()
                parts.add(TexturedPart(positions, uv, indices, atlas, tint))
            }
        }
        return ModelScene(parts, atlases, digest)
    }
}
