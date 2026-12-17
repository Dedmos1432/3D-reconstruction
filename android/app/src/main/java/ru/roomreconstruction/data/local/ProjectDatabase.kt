package ru.roomreconstruction.data.local

import androidx.room.AutoMigration
import androidx.room.Database
import androidx.room.RoomDatabase

@Database(
    entities = [
        ProjectEntity::class,
        PhotoEntity::class,
        ReconstructionRunEntity::class,
        ReconstructionModelEntity::class,
        RunPhotoCrossRef::class,
    ],
    views = [IncludedPhoto::class],
    version = 3,
    autoMigrations = [AutoMigration(from = 1, to = 2), AutoMigration(from = 2, to = 3)],
)
internal abstract class ProjectDatabase : RoomDatabase() {
    abstract fun runDao(): RunDao
    abstract fun projectDao(): ProjectDao
}
