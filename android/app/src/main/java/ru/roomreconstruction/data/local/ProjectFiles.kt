package ru.roomreconstruction.data.local

import android.util.Log
import java.io.File
import java.io.IOException

/** В приложении корень всегда находится в filesDir. Имя помещения не участвует в пути. */
internal class ProjectFiles(private val root: File) {
    private val validId = Regex("[a-zA-Z0-9_-]+")

    fun directory(id: String): File {
        require(validId.matches(id))
        return File(root.canonicalFile, id).also { checkPath(it) }
    }

    fun create(id: String) {
        val dir = directory(id)
        if (!dir.mkdirs()) throw IOException("Не удалось создать папку проекта.")
        try {
            for (part in listOf("photos", "thumbnails", "models")) {
                if (!File(dir, part).mkdir()) throw IOException("Не удалось подготовить хранилище.")
            }
        } catch (error: Exception) {
            remove(dir)
            throw error
        }
    }

    fun photoFile(projectId: String, relativePath: String): File {
        require(Regex("(photos|thumbnails)/[a-zA-Z0-9_-]+[.]jpg").matches(relativePath))
        return File(directory(projectId), relativePath).also { checkPath(it) }
    }

    fun modelFile(projectId: String, runId: String, pending: Boolean = false): File {
        require(validId.matches(runId))
        val extension = if (pending) "part" else "glb"
        return File(directory(projectId), "models/$runId.$extension").also { checkPath(it) }
    }

    fun stageDeletion(id: String): File? {
        val dir = directory(id)
        if (!dir.exists()) return null
        val pending = File(dir.parentFile, PENDING + id)
        if (!dir.isDirectory || pending.exists() || !dir.renameTo(pending)) {
            throw IOException("Не удалось подготовить папку к удалению.")
        }
        return pending
    }

    fun restore(id: String, pending: File) {
        val dir = directory(id)
        if (dir.exists() || !pending.renameTo(dir)) {
            throw IOException("Не удалось восстановить папку проекта.")
        }
    }

    suspend fun recover(projectExists: suspend (String) -> Boolean) {
        val base = root.canonicalFile
        if (!base.exists()) return
        val entries = base.listFiles() ?: throw IOException("Нет доступа к папкам проектов.")
        for (file in entries) {
            if (!file.name.startsWith(PENDING)) continue
            val id = file.name.removePrefix(PENDING)
            if (!validId.matches(id)) continue
            if (projectExists(id)) {
                checkPath(file)
                restore(id, file)
            } else {
                try {
                    remove(file)
                } catch (error: IOException) {
                    // Оставляем каталог для следующего запуска, не блокируя другие проекты.
                    Log.w("ProjectFiles", "Не удалось завершить очистку папки проекта.", error)
                }
            }
        }
    }

    fun remove(dir: File) {
        require(dir.parentFile == root.canonicalFile)
        checkPath(dir)
        removeEntry(dir)
    }

    private fun removeEntry(file: File) {
        // Не переходим по символическим ссылкам при обходе вложенных папок.
        if (file.isDirectory && file.canonicalFile == file) {
            val children = file.listFiles() ?: throw IOException("Не удалось прочитать каталог.")
            children.forEach(::removeEntry)
        }
        if (!file.delete()) throw IOException("Не удалось удалить файл проекта.")
    }

    private fun checkPath(file: File) {
        if (file.canonicalFile != file) throw IOException("Недопустимый путь проекта.")
    }

    private companion object {
        const val PENDING = ".deleting-"
    }
}
