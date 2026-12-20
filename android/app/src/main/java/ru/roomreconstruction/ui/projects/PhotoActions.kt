package ru.roomreconstruction.ui.projects

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts.PickMultipleVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.annotation.StringRes
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.PhotoResult

private enum class SourceDialog { CHOICE, DENIED, NO_CAMERA, NO_PICKER }

@Composable
internal fun PhotoActions(
    viewModel: ProjectDetailsViewModel,
    count: Int,
    report: ImportState,
    @StringRes inclusionError: Int?,
    content: @Composable (onAdd: () -> Unit) -> Unit,
) {
    val context = LocalContext.current
    var dialog by rememberSaveable { mutableStateOf<SourceDialog?>(null) }
    var camera by rememberSaveable { mutableStateOf(false) }
    val permission = rememberLauncherForActivityResult(RequestPermission()) { granted ->
        if (granted) camera = true else dialog = SourceDialog.DENIED
    }
    val picker = rememberLauncherForActivityResult(PickMultipleVisualMedia()) { uris ->
        viewModel.importSelection(uris)
    }
    fun hasPermission() = ContextCompat.checkSelfPermission(
        context, Manifest.permission.CAMERA,
    ) == PackageManager.PERMISSION_GRANTED

    fun openSource(useCamera: Boolean) {
        if (useCamera) {
            if (hasPermission()) camera = true else permission.launch(Manifest.permission.CAMERA)
            return
        }
        try {
            picker.launch(
                PickVisualMediaRequest.Builder()
                    .setMediaType(PickVisualMedia.ImageOnly)
                    .setOrderedSelection(true)
                    .build(),
            )
        } catch (_: ActivityNotFoundException) {
            dialog = SourceDialog.NO_PICKER
        } catch (_: SecurityException) {
            dialog = SourceDialog.NO_PICKER
        }
    }

    // Сначала показываем, куда уйдут оригиналы. Без сети доступна локальная копия.
    var pendingCamera by rememberSaveable { mutableStateOf(false) }
    val networkPermission = rememberLauncherForActivityResult(RequestPermission()) {
        openSource(pendingCamera)
    }
    fun selectSource(useCamera: Boolean) {
        val firstChoice = dialog == SourceDialog.CHOICE
        dialog = null
        if (firstChoice && Build.VERSION.SDK_INT >= 37 &&
            context.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) != PackageManager.PERMISSION_GRANTED
        ) {
            pendingCamera = useCamera
            networkPermission.launch(Manifest.permission.ACCESS_LOCAL_NETWORK)
        } else {
            openSource(useCamera)
        }
    }

    if (camera && hasPermission()) {
        CameraScreen(
            count, report,
            onCapture = { viewModel.add(listOf(it)) },
            onClose = {
                viewModel.dismissReport()
                camera = false
            },
            onUnavailable = {
                camera = false
                dialog = SourceDialog.NO_CAMERA
            },
        )
        return
    }
    content {
        viewModel.dismissReport()
        dialog = SourceDialog.CHOICE
    }
    dialog?.let { source ->
        AlertDialog(
            onDismissRequest = { dialog = null },
            title = { Text(stringResource(R.string.add_photos)) },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(stringResource(when (source) {
                        SourceDialog.CHOICE -> R.string.source_hint
                        SourceDialog.DENIED -> R.string.permission_denied
                        SourceDialog.NO_CAMERA -> R.string.camera_unavailable
                        SourceDialog.NO_PICKER -> R.string.picker_unavailable
                    }))
                    if (source == SourceDialog.CHOICE) {
                        FilledTonalButton(
                            onClick = { selectSource(useCamera = true) },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(painterResource(R.drawable.ic_camera), null)
                            Spacer(Modifier.width(8.dp))
                            Text(stringResource(R.string.camera))
                        }
                    }
                    if (source != SourceDialog.NO_PICKER) {
                        FilledTonalButton(
                            onClick = { selectSource(useCamera = false) },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(painterResource(R.drawable.ic_photos), null)
                            Spacer(Modifier.width(8.dp))
                            Text(stringResource(R.string.gallery))
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { dialog = null }) { Text(stringResource(R.string.cancel)) }
            },
        )
    }
    if (inclusionError != null || (!report.busy && report.outcomes.isNotEmpty())) {
        AlertDialog(
            onDismissRequest = viewModel::dismissReport,
            title = { Text(stringResource(if (inclusionError != null) R.string.update_failed else R.string.import_title)) },
            text = {
                if (inclusionError != null) {
                    Text(stringResource(inclusionError))
                } else {
                    LazyColumn(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        item {
                            Text(stringResource(R.string.import_result, report.accepted, report.total))
                            if (report.restored > 0) Text(stringResource(R.string.restored, report.restored))
                        }
                        itemsIndexed(report.outcomes) { index, result ->
                            Text(stringResource(R.string.file_result, index + 1, stringResource(result.message())))
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = viewModel::dismissReport) { Text(stringResource(R.string.got_it)) }
            },
        )
    }
}

@StringRes
internal fun PhotoResult.message(): Int = when (this) {
    PhotoResult.DUPLICATE -> R.string.duplicate
    PhotoResult.EMPTY -> R.string.empty_file
    PhotoResult.UNSUPPORTED -> R.string.unsupported
    PhotoResult.CORRUPT -> R.string.corrupt
    PhotoResult.UNREADABLE -> R.string.read_error
    PhotoResult.STORAGE_ERROR -> R.string.storage_error
    PhotoResult.CONFLICT -> R.string.hash_conflict
    PhotoResult.CAMERA_ERROR -> R.string.capture_error
    PhotoResult.ADDED -> R.string.photo_added
    PhotoResult.RESTORED -> R.string.photo_restored
    PhotoResult.LOCAL_ONLY -> R.string.photo_local
    PhotoResult.TOO_LARGE -> R.string.photo_too_large
    PhotoResult.INVALID_DIMENSIONS -> R.string.photo_dimensions
    PhotoResult.INVALID_ORIENTATION -> R.string.photo_orientation
    PhotoResult.FULL -> R.string.photo_limit
    PhotoResult.SERVER_ERROR -> R.string.photo_server_error
}
