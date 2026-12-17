package ru.roomreconstruction.di

import android.content.Context
import androidx.room.Room
import dagger.Binds
import dagger.Module
import dagger.Provides
import dagger.hilt.InstallIn
import dagger.hilt.android.qualifiers.ApplicationContext
import dagger.hilt.components.SingletonComponent
import java.io.File
import javax.inject.Singleton
import ru.roomreconstruction.data.ReconstructionCoordinator
import ru.roomreconstruction.data.RoomProjectRepository
import ru.roomreconstruction.data.RoomModelRepository
import ru.roomreconstruction.domain.ModelRepository
import ru.roomreconstruction.data.remote.ReconstructionApi
import ru.roomreconstruction.domain.ReconstructionRepository
import ru.roomreconstruction.data.local.ProjectDao
import ru.roomreconstruction.data.local.ProjectDatabase
import ru.roomreconstruction.data.local.ProjectFiles
import ru.roomreconstruction.domain.PhotoRepository
import ru.roomreconstruction.domain.ProjectRepository

@Module
@InstallIn(SingletonComponent::class)
internal interface DataModule {
    @Binds
    fun bindRepository(repository: RoomProjectRepository): ProjectRepository

    @Binds
    fun bindPhotos(repository: RoomProjectRepository): PhotoRepository

    @Binds
    fun bindReconstruction(coordinator: ReconstructionCoordinator): ReconstructionRepository

    @Binds
    fun bindModels(repository: RoomModelRepository): ModelRepository

    companion object {
        @Provides
        @Singleton
        fun provideReconstructionApi(): ReconstructionApi = ReconstructionApi.create()

        @Provides
        @Singleton
        fun provideDatabase(@ApplicationContext context: Context): ProjectDatabase =
            Room.databaseBuilder(context, ProjectDatabase::class.java, "projects.db").build()

        @Provides
        fun provideProjectDao(database: ProjectDatabase): ProjectDao = database.projectDao()

        @Provides
        fun provideFiles(@ApplicationContext context: Context) =
            ProjectFiles(File(context.filesDir, "projects"))
    }
}
