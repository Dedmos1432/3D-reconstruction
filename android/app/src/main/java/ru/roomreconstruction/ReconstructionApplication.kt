package ru.roomreconstruction

import android.app.Application
import android.util.Log
import dagger.hilt.android.HiltAndroidApp
import javax.inject.Inject
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import ru.roomreconstruction.data.ReconstructionCoordinator
import ru.roomreconstruction.data.RoomProjectRepository

@HiltAndroidApp
class ReconstructionApplication : Application() {
    @Inject internal lateinit var coordinator: ReconstructionCoordinator

    @Inject internal lateinit var projects: RoomProjectRepository

    override fun onCreate() {
        super.onCreate()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                projects.resumeDeletions()
            } catch (error: Exception) {
                Log.e("Reconstruction", "Не удалось восстановить очередь удаления.", error)
            }
            try {
                coordinator.recover()
            } catch (error: Exception) {
                Log.e("Reconstruction", "Не удалось восстановить очередь запусков.", error)
            }
        }
    }
}
