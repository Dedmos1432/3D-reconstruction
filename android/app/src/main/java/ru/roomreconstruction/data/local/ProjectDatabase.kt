package ru.roomreconstruction.data.local

import androidx.room.AutoMigration
import androidx.room.Database
import androidx.room.RoomDatabase

@Database(
    entities = [
        ProjectEntity::class,
        PendingDeletion::class,
        PhotoEntity::class,
        ReconstructionRunEntity::class,
        ReconstructionModelEntity::class,
        RunPhotoCrossRef::class,
    ],
    views = [IncludedPhoto::class],
    version = 5,
    autoMigrations = [AutoMigration(from = 1, to = 2), AutoMigration(from = 2, to = 3), AutoMigration(from = 3, to = 4),
        AutoMigration(from = 4, to = 5),
    ],
)
internal abstract class ProjectDatabase : RoomDatabase() {
    abstract fun runDao(): RunDao
    abstract fun projectDao(): ProjectDao
}
