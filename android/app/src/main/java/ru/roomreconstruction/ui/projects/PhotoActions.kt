package ru.roomreconstruction.ui.projects

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts.PickMultipleVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.annotation.StringRes
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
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
    inclusionError: Boolean,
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
                            onClick = {
                                dialog = null
                                if (hasPermission()) camera = true else permission.launch(Manifest.permission.CAMERA)
                            },
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Icon(painterResource(R.drawable.ic_camera), null)
                            Spacer(Modifier.width(8.dp))
                            Text(stringResource(R.string.camera))
                        }
                    }
                    if (source != SourceDialog.NO_PICKER) {
                        FilledTonalButton(
                            onClick = {
                                dialog = null
                                try {
                                    picker.launch(PickVisualMediaRequest(PickVisualMedia.ImageOnly))
                                } catch (_: ActivityNotFoundException) {
                                    dialog = SourceDialog.NO_PICKER
                                } catch (_: SecurityException) {
                                    dialog = SourceDialog.NO_PICKER
                                }
                            },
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
    if (inclusionError || (!report.busy && (report.failures.isNotEmpty() || report.restored > 0))) {
        AlertDialog(
            onDismissRequest = viewModel::dismissReport,
            title = { Text(stringResource(if (inclusionError) R.string.update_failed else R.string.import_title)) },
            text = {
                if (inclusionError) {
                    Text(stringResource(R.string.update_error))
                } else {
                    LazyColumn(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        item {
                            Text(stringResource(R.string.import_result, report.accepted, report.total))
                            if (report.restored > 0) Text(stringResource(R.string.restored, report.restored))
                        }
                        items(report.failures.toList()) { (index, failure) ->
                            Text(stringResource(R.string.file_problem, index, stringResource(failure.message())))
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
    PhotoResult.ADDED, PhotoResult.RESTORED -> R.string.capture_saved
}
