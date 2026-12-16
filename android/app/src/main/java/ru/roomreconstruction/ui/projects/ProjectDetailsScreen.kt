package ru.roomreconstruction.ui.projects

import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectDetails
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

@Composable
fun ProjectDetailsScreen(
    state: LoadState<ProjectDetails?>,
    onBack: () -> Unit,
    onDelete: (Project) -> Unit,
) {
    val details = (state as? LoadState.Content)?.value
    Surface(Modifier.fillMaxSize()) {
        Box(Modifier.safeDrawingPadding(), contentAlignment = Alignment.TopCenter) {
            Column(Modifier.widthIn(max = 640.dp).fillMaxWidth()) {
                Row(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    TextButton(onClick = onBack) {
                        Icon(painterResource(R.drawable.ic_back), stringResource(R.string.back))
                        Spacer(Modifier.width(8.dp))
                        Text(stringResource(R.string.projects_title))
                    }
                    Spacer(Modifier.weight(1f))
                    if (details != null) DeleteProjectButton(details.project, onDelete)
                }
                if (details != null) {
                    ProjectOverview(details)
                } else {
                    Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                        when (state) {
                            LoadState.Loading -> CircularProgressIndicator()
                            LoadState.ReadError -> Text(stringResource(R.string.projects_read_error))
                            is LoadState.Content -> Text(stringResource(R.string.project_missing))
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ProjectOverview(details: ProjectDetails) {
    val count = details.photos.size
    Column(
        Modifier.verticalScroll(rememberScrollState()).padding(start = 20.dp, end = 20.dp, bottom = 24.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(
            details.project.name,
            modifier = Modifier.padding(bottom = 6.dp),
            style = MaterialTheme.typography.headlineLarge,
            fontWeight = FontWeight.Bold,
        )
        ProjectSection(R.drawable.ic_photos, R.string.photos, R.string.add_photos) {
            Text(photoQuantity(R.plurals.photo_count, count))
        }
        ProjectSection(R.drawable.ic_scan, R.string.reconstruction, R.string.build_model) {
            val run = details.latestRun
            if (run == null) {
                Text(stringResource(R.string.no_run))
            } else {
                RunLabel(run.status)
                if (run.status == RunStatus.PROCESSING) {
                    run.currentStage?.let { Text(stringResource(it.label())) }
                }
            }
            if (count < 3) Text(photoQuantity(R.plurals.missing_photos, 3 - count))
        }
        ProjectSection(R.drawable.ic_cube, R.string.model, R.string.open_model) {
            Text(stringResource(if (details.latestModel == null) R.string.no_model else R.string.has_model))
        }
        Text(
            stringResource(R.string.unavailable),
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.padding(horizontal = 4.dp),
        )
    }
}

@Composable
private fun ProjectSection(
    @DrawableRes icon: Int,
    @StringRes title: Int,
    @StringRes action: Int,
    content: @Composable ColumnScope.() -> Unit,
) {
    Surface(
        shape = RoundedCornerShape(22.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    ) {
        Column(Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 14.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(painterResource(icon), null, tint = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.width(10.dp))
                Text(
                    stringResource(title),
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                )
            }
            ProvideTextStyle(MaterialTheme.typography.bodyMedium.copy(color = MaterialTheme.colorScheme.onSurfaceVariant)) {
                Column(
                    Modifier.padding(top = 8.dp, bottom = 6.dp),
                    verticalArrangement = Arrangement.spacedBy(4.dp),
                    content = content,
                )
            }
            FilledTonalButton(
                enabled = false,
                onClick = {},
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(12.dp),
            ) {
                Text(stringResource(action))
            }
        }
    }
}

@StringRes
private fun RunStage.label(): Int = when (this) {
    RunStage.PREPARATION -> R.string.preparation
    RunStage.MATCHING -> R.string.matching
    RunStage.SFM -> R.string.sfm
    RunStage.MVS -> R.string.mvs
    RunStage.MODEL -> R.string.model_stage
    RunStage.SAVING -> R.string.saving
}
