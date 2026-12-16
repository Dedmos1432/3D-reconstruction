package ru.roomreconstruction

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import dagger.hilt.android.AndroidEntryPoint
import ru.roomreconstruction.ui.ReconstructionNavHost
import ru.roomreconstruction.ui.theme.ReconstructionTheme

@AndroidEntryPoint
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            ReconstructionTheme {
                ReconstructionNavHost()
            }
        }
    }
}
