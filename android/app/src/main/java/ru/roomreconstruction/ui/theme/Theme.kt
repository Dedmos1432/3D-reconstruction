package ru.roomreconstruction.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.colorResource
import ru.roomreconstruction.R

@Composable
fun ReconstructionTheme(content: @Composable () -> Unit) {
    val surface = colorResource(R.color.window_background)
    val colors = if (isSystemInDarkTheme()) {
        darkColorScheme(
            primary = Color(0xFF83DCCF),
            onPrimary = Color(0xFF003732),
            primaryContainer = Color(0xFF164441),
            onPrimaryContainer = Color(0xFF9BF2E4),
            background = surface,
            surface = surface,
            surfaceContainer = Color(0xFF192A2D),
            surfaceContainerHigh = Color(0xFF203235),
            onSurface = Color(0xFFE3F1EF),
            onSurfaceVariant = Color(0xFFB8CBC9),
            outlineVariant = Color(0xFF304649),
        )
    } else {
        lightColorScheme(
            primary = Color(0xFF006D64),
            onPrimary = Color.White,
            primaryContainer = Color(0xFFD8F3ED),
            onPrimaryContainer = Color(0xFF00534B),
            background = surface,
            surface = surface,
            surfaceContainer = Color.White,
            surfaceContainerHigh = Color.White,
            onSurface = Color(0xFF123639),
            onSurfaceVariant = Color(0xFF465E60),
            outlineVariant = Color(0xFFDCE7E5),
        )
    }
    MaterialTheme(colorScheme = colors, content = content)
}
