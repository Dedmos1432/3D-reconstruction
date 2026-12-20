package ru.roomreconstruction.ui.projects

import androidx.activity.compose.BackHandler
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.view.CameraController
import androidx.camera.view.LifecycleCameraController
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.LocalLifecycleOwner
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlin.coroutines.suspendCoroutine
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.withContext
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.PhotoException
import ru.roomreconstruction.domain.PhotoResult
import ru.roomreconstruction.domain.PhotoSource

@Composable
internal fun CameraScreen(
    count: Int,
    report: ImportState,
    onCapture: (PhotoSource) -> Unit,
    onClose: () -> Unit,
    onUnavailable: () -> Unit,
) {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val controller = remember(context) { LifecycleCameraController(context) }
    var ready by remember(controller) { mutableStateOf(false) }
    val unavailable by rememberUpdatedState(onUnavailable)
    BackHandler { if (!report.busy) onClose() }
    DisposableEffect(controller, owner) {
        var active = true
        val initialized = controller.initializationFuture
        initialized.addListener({
            if (active) {
                try {
                    initialized.get()
                    controller.setEnabledUseCases(CameraController.IMAGE_CAPTURE)
                    if (!controller.hasCamera(CameraSelector.DEFAULT_BACK_CAMERA)) {
                        controller.cameraSelector = CameraSelector.DEFAULT_FRONT_CAMERA
                    }
                    controller.bindToLifecycle(owner)
                    ready = true
                } catch (_: Exception) {
                    unavailable()
                }
            }
        }, ContextCompat.getMainExecutor(context))
        onDispose {
            active = false
            controller.unbind()
        }
    }

    Column(Modifier.fillMaxSize().background(Color.Black).safeDrawingPadding()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 16.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(photoQuantity(R.plurals.photo_count, count), Modifier.weight(1f), color = Color.White)
            TextButton(onClick = onClose, enabled = !report.busy) {
                Text(stringResource(R.string.done), color = Color.White)
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            AndroidView(
                factory = {
                    PreviewView(it).apply {
                        implementationMode = PreviewView.ImplementationMode.COMPATIBLE
                        this.controller = controller
                    }
                },
                modifier = Modifier.fillMaxSize(),
            )
            if (!ready || report.busy) CircularProgressIndicator(color = Color.White)
            val result = when {
                report.busy -> R.string.saving_photo
                report.outcomes.lastOrNull() == PhotoResult.ADDED -> R.string.capture_saved
                report.outcomes.isNotEmpty() -> report.outcomes.last().message()
                else -> R.string.capture_hint
            }
            Text(
                stringResource(result),
                Modifier.align(Alignment.BottomCenter).padding(12.dp)
                    .background(Color.Black.copy(alpha = .7f), MaterialTheme.shapes.large).padding(12.dp),
                color = Color.White,
                style = MaterialTheme.typography.bodyMedium,
                textAlign = TextAlign.Center,
            )
        }
        IconButton(
            enabled = ready && !report.busy,
            onClick = { onCapture(controller.captureSource()) },
            modifier = Modifier.align(Alignment.CenterHorizontally).padding(vertical = 16.dp)
                .size(76.dp).border(3.dp, Color.White, CircleShape),
        ) {
            Surface(
                modifier = Modifier.size(62.dp),
                color = if (ready && !report.busy) Color.White else Color.Gray,
                shape = CircleShape,
            ) {
                Icon(
                    painterResource(R.drawable.ic_camera),
                    stringResource(R.string.take_photo),
                    Modifier.padding(17.dp),
                    tint = Color.Black,
                )
            }
        }
    }
}

// CameraX пишет JPEG в переданный поток на собственном исполнителе. Не закрываем
// его при отмене экрана, пока CameraX не подтвердит завершение записи.
private fun LifecycleCameraController.captureSource() = PhotoSource { output ->
    withContext(NonCancellable + Dispatchers.Main.immediate) {
        suspendCoroutine { continuation ->
            if (!isImageCaptureEnabled || cameraInfo == null) {
                throw PhotoException(PhotoResult.CAMERA_ERROR)
            }
            val options = ImageCapture.OutputFileOptions.Builder(output).build()
            takePicture(
                options,
                { task -> task.run() },
                object : ImageCapture.OnImageSavedCallback {
                    override fun onImageSaved(outputFileResults: ImageCapture.OutputFileResults) {
                        continuation.resume(Unit)
                    }

                    override fun onError(exception: ImageCaptureException) {
                        val result = if (exception.imageCaptureError == ImageCapture.ERROR_FILE_IO) {
                            PhotoResult.STORAGE_ERROR
                        } else {
                            PhotoResult.CAMERA_ERROR
                        }
                        continuation.resumeWithException(PhotoException(result))
                    }
                },
            )
        }
    }
}
