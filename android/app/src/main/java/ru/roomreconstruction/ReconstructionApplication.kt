package ru.roomreconstruction

import android.app.Application
import android.util.Log
import dagger.hilt.android.HiltAndroidApp
import javax.inject.Inject
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import ru.roomreconstruction.data.ReconstructionCoordinator

@HiltAndroidApp
class ReconstructionApplication : Application() {
    @Inject internal lateinit var coordinator: ReconstructionCoordinator

    override fun onCreate() {
        super.onCreate()
        CoroutineScope(Dispatchers.IO).launch {
            try {
                coordinator.recover()
            } catch (error: Exception) {
                Log.e("Reconstruction", "Не удалось восстановить очередь запусков.", error)
            }
        }
    }
}
