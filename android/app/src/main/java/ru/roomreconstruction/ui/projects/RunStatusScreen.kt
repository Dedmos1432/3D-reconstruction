package ru.roomreconstruction.ui.projects

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import kotlinx.coroutines.delay
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.RunStatus

@Composable
internal fun RunStatusScreen(viewModel: RunStatusViewModel, onBack: () -> Unit, onOpen: () -> Unit) {
    val state by viewModel.entry.collectAsStateWithLifecycle()
    val refreshing by viewModel.refreshing.collectAsStateWithLifecycle()
    val refreshFailed by viewModel.refreshFailed.collectAsStateWithLifecycle()
    val owner = LocalLifecycleOwner.current
    LaunchedEffect(viewModel, owner) {
        owner.lifecycle.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                viewModel.refresh()
                delay(2_000)
            }
        }
    }
    Surface(Modifier.fillMaxSize()) {
        Box(Modifier.safeDrawingPadding(), contentAlignment = Alignment.TopCenter) {
            Column(Modifier.widthIn(max = 640.dp).fillMaxWidth()) {
                Row(Modifier.padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    TextButton(onClick = onBack) {
                        Icon(painterResource(R.drawable.ic_back), stringResource(R.string.back_to_project))
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.back_to_project))
                    }
                }
                val entry = (state as? LoadState.Content)?.value
                if (entry == null) {
                    Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                        when (state) {
                            LoadState.Loading -> CircularProgressIndicator()
                            LoadState.ReadError -> Text(stringResource(R.string.projects_read_error))
                            is LoadState.Content -> Text(stringResource(R.string.run_missing))
                        }
                    }
                } else {
                    val run = entry.run
                    LazyColumn(
                        modifier = Modifier.fillMaxSize(),
                        contentPadding = PaddingValues(horizontal = 20.dp, vertical = 12.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        item {
                            Text(stringResource(R.string.run_status), style = MaterialTheme.typography.headlineLarge, fontWeight = FontWeight.Bold)
                            Text(
                                run.serverNumber?.let { stringResource(R.string.run_number, it) }
                                    ?: stringResource(R.string.run_id, run.id),
                                style = MaterialTheme.typography.bodyMedium,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        item {
                            Surface(shape = RoundedCornerShape(22.dp), color = MaterialTheme.colorScheme.surfaceContainer) {
                                Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                    RunLabel(run.status)
                                    run.currentStage?.let { Text(stringResource(it.label()), style = MaterialTheme.typography.titleMedium) }
                                    if (run.status.active) {
                                        LinearProgressIndicator(Modifier.fillMaxWidth())
                                        if (run.currentStage == null) Text(stringResource(R.string.queued_hint))
                                        if (run.errorMessage != null || refreshFailed) {
                                            Text(stringResource(R.string.last_confirmed_status), style = MaterialTheme.typography.labelLarge)
                                        }
                                    }
                                    run.errorMessage?.let { Text(it, color = MaterialTheme.colorScheme.error) }
                                    if (refreshFailed) Text(stringResource(R.string.history_offline), color = MaterialTheme.colorScheme.error)
                                    if (run.status.active) {
                                        FilledTonalButton(
                                            onClick = viewModel::refresh,
                                            enabled = !refreshing,
                                            modifier = Modifier.fillMaxWidth(),
                                        ) { Text(stringResource(R.string.update_status)) }
                                    }
                                    if (run.status == RunStatus.ERROR) {
                                        FilledTonalButton(onClick = onBack, modifier = Modifier.fillMaxWidth()) {
                                            Text(stringResource(R.string.fix_selection))
                                        }
                                    }
                                    if (entry.hasModel) {
                                        Button(onClick = onOpen, modifier = Modifier.fillMaxWidth()) { Text(stringResource(R.string.open_model)) }
                                    }
                                }
                            }
                        }
                        item {
                            Text(stringResource(R.string.run_photos), style = MaterialTheme.typography.titleLarge)
                            val count = entry.photos.count { it.used == true }
                            Text(
                                if (entry.photos.any { it.used == null }) stringResource(R.string.run_total, entry.photos.size)
                                else stringResource(R.string.run_used, count, entry.photos.size),
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        itemsIndexed(entry.photos, key = { _, photo -> photo.id }) { index, photo ->
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                PhotoImage(photo.id, viewModel::image, Modifier.size(64.dp).clip(RoundedCornerShape(12.dp)), thumbnail = true)
                                Spacer(Modifier.width(12.dp))
                                Column(Modifier.weight(1f)) {
                                    val label = when (photo.used) {
                                        true -> R.string.run_photo_used
                                        false -> R.string.run_photo_unused
                                        null -> R.string.run_photo_pending
                                    }
                                    Text(stringResource(label, index + 1), style = MaterialTheme.typography.labelLarge)
                                    photo.reason?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
