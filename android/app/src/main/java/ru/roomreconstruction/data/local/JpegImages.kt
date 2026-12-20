package ru.roomreconstruction.data.local

import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.graphics.Matrix
import android.os.Build
import androidx.exifinterface.media.ExifInterface
import java.io.DataInputStream
import java.io.File
import java.io.IOException
import ru.roomreconstruction.domain.MAX_PHOTO_BYTES
import ru.roomreconstruction.domain.PhotoException
import ru.roomreconstruction.domain.PhotoResult

internal data class ImageMetadata(val width: Int, val height: Int, val orientation: Int?)

internal object JpegImages {
    private const val THUMBNAIL_SIZE = 384

    fun validate(original: File): ImageMetadata {
        if (original.length() == 0L) throw PhotoException(PhotoResult.EMPTY)
        if (original.length() > MAX_PHOTO_BYTES) throw PhotoException(PhotoResult.TOO_LARGE)
        checkJpeg(original)
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(original.path, bounds)
        if (bounds.outMimeType != "image/jpeg" || bounds.outWidth <= 0 || bounds.outHeight <= 0) {
            throw PhotoException(PhotoResult.CORRUPT)
        }
        if (bounds.outWidth !in 480..12_000 || bounds.outHeight !in 480..12_000 ||
            bounds.outWidth.toLong() * bounds.outHeight > 50_000_000
        ) throw PhotoException(PhotoResult.INVALID_DIMENSIONS)
        val orientation = try {
            val exif = ExifInterface(original)
            val tag = ExifInterface.TAG_ORIENTATION
            // ExifInterface подставляет служебный 0, когда в файле нет тега.
            // У синтетического значения отсутствует положительное смещение в JPEG.
            val offset = exif.getAttributeRange(tag)?.firstOrNull() ?: -1L
            if (offset <= 0) 1 else {
                exif.getAttribute(tag)?.toIntOrNull()?.takeIf { it in 1..8 }
                    ?: throw PhotoException(PhotoResult.INVALID_ORIENTATION)
            }
        } catch (_: IOException) {
            throw PhotoException(PhotoResult.CORRUPT)
        }
        return ImageMetadata(bounds.outWidth, bounds.outHeight, orientation)
    }

    fun createThumbnail(original: File, thumbnail: File, metadata: ImageMetadata) {
        val bitmap = decode(original, metadata, THUMBNAIL_SIZE)
        try {
            thumbnail.outputStream().use {
                if (!bitmap.compress(Bitmap.CompressFormat.JPEG, 88, it)) throw IOException()
                it.fd.sync()
            }
        } finally {
            bitmap.recycle()
        }
    }

    // Декодеры могут частично восстановить обрезанный JPEG. Конец вложенной EXIF-миниатюры
    // не завершает основной кадр, поэтому пропускаем сегменты заголовка по длине до SOS.
    private fun checkJpeg(file: File) {
        DataInputStream(file.inputStream().buffered()).use { input ->
            if (input.read() != 0xff || input.read() != 0xd8) throw PhotoException(PhotoResult.UNSUPPORTED)
            fun invalid(): Nothing = throw PhotoException(PhotoResult.CORRUPT)
            while (true) {
                if (input.read() != 0xff) invalid()
                var marker = input.read()
                while (marker == 0xff) marker = input.read()
                if (marker < 0 || marker == 0xd9) invalid()
                val size = (input.read() shl 8) + input.read() - 2
                if (size < 0 || input.skipBytes(size) != size) invalid()
                if (marker == 0xda) break
            }
            val bytes = ByteArray(DEFAULT_BUFFER_SIZE)
            var previous: Byte = 0
            while (true) {
                val count = input.read(bytes)
                if (count < 0) invalid()
                for (i in 0 until count) {
                    if (previous == 0xff.toByte() && bytes[i] == 0xd9.toByte()) return
                    previous = bytes[i]
                }
            }
        }
    }

    fun decode(file: File, metadata: ImageMetadata, limit: Int): Bitmap {
        val longest = maxOf(metadata.width, metadata.height)
        var sample = 1
        while (longest / sample > limit) sample *= 2
        try {
            // ImageDecoder применяет все 8 вариантов EXIF самостоятельно.
            if (Build.VERSION.SDK_INT >= 28) {
                return ImageDecoder.decodeBitmap(ImageDecoder.createSource(file)) { decoder, _, _ ->
                    decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                    decoder.setTargetSampleSize(sample)
                    decoder.setOnPartialImageListener { false }
                }
            }
            val options = BitmapFactory.Options().apply { inSampleSize = sample }
            val bitmap = BitmapFactory.decodeFile(file.path, options) ?: throw PhotoException(PhotoResult.CORRUPT)
            val matrix = Matrix().apply {
                when (metadata.orientation) {
                    2 -> setScale(-1f, 1f)
                    3 -> setRotate(180f)
                    4 -> setScale(1f, -1f)
                    5 -> {
                        setRotate(90f)
                        postScale(-1f, 1f)
                    }
                    6 -> setRotate(90f)
                    7 -> {
                        setRotate(90f)
                        postScale(1f, -1f)
                    }
                    8 -> setRotate(270f)
                    else -> return bitmap
                }
            }
            return Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, matrix, true).also {
                if (it !== bitmap) bitmap.recycle()
            }
        } catch (_: IOException) {
            throw PhotoException(PhotoResult.CORRUPT)
        } catch (_: IllegalArgumentException) {
            throw PhotoException(PhotoResult.CORRUPT)
        }
    }
}
