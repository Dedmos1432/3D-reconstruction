package ru.roomreconstruction.ui.projects

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.HistoryEntry
import ru.roomreconstruction.domain.RunStatus

@Composable
internal fun RunHistoryCard(entry: HistoryEntry, viewModel: ProjectDetailsViewModel, open: () -> Unit, status: () -> Unit) {
    val run = entry.run
    val time = remember(run.createdAt) {
        SimpleDateFormat("d MMM yyyy · HH:mm:ss", Locale.forLanguageTag("ru")).format(Date(run.createdAt))
    }
    var expanded by rememberSaveable(run.id) { mutableStateOf(false) }
    Surface(shape = RoundedCornerShape(18.dp), color = MaterialTheme.colorScheme.surfaceContainer) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 14.dp)) {
            Text(time, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            Spacer(Modifier.height(4.dp))
            RunLabel(run.status)
            Text(run.serverNumber?.let { stringResource(R.string.run_number, it) }
                ?: stringResource(R.string.run_id, run.id), style = MaterialTheme.typography.bodySmall)
            if (run.status == RunStatus.PROCESSING) {
                run.currentStage?.let { Text(stringResource(it.label())) }
            }
            if (run.errorMessage != null) {
                Text(run.errorMessage, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
            }
            val count = entry.photos.count { it.used == true }
            Text(
                if (entry.photos.any { it.used == null }) {
                    stringResource(R.string.run_total, entry.photos.size)
                } else {
                    stringResource(R.string.run_used, count, entry.photos.size)
                },
                Modifier.padding(top = 6.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                style = MaterialTheme.typography.bodyMedium,
            )
            TextButton(onClick = status) { Text(stringResource(R.string.run_status)) }
            Row(verticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { expanded = !expanded }, contentPadding = PaddingValues(horizontal = 2.dp)) {
                    Text(stringResource(if (expanded) R.string.hide_run_photos else R.string.run_photos))
                }
                if (entry.hasModel) {
                    Spacer(Modifier.weight(1f))
                    FilledTonalButton(onClick = open) { Text(stringResource(R.string.history_open)) }
                }
            }
            if (expanded) {
                entry.photos.forEachIndexed { index, photo ->
                    Row(
                        Modifier.fillMaxWidth().padding(vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        PhotoImage(
                            photo.id, viewModel, Modifier.size(58.dp).clip(RoundedCornerShape(10.dp)), thumbnail = true,
                        )
                        Spacer(Modifier.width(12.dp))
                        Column(Modifier.weight(1f)) {
                            val label = when (photo.used) {
                                true -> R.string.run_photo_used
                                false -> R.string.run_photo_unused
                                null -> R.string.run_photo_pending
                            }
                            Text(stringResource(label, index + 1), style = MaterialTheme.typography.labelLarge)
                            photo.reason?.let {
                                Text(it, style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }
        }
    }
}
