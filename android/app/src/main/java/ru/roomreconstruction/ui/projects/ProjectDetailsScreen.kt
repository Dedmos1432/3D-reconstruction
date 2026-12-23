package ru.roomreconstruction.ui.projects

import android.Manifest
import android.content.pm.PackageManager
import android.os.Build
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.ui.platform.LocalContext
import androidx.annotation.DrawableRes
import androidx.annotation.StringRes
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.grid.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.MAX_PHOTOS
import ru.roomreconstruction.domain.Photo
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectDetails
import ru.roomreconstruction.domain.RunStage
import ru.roomreconstruction.domain.RunStatus

@Composable
internal fun ProjectDetailsScreen(
    viewModel: ProjectDetailsViewModel,
    onBack: () -> Unit,
    onDelete: (Project) -> Unit,
    onOpenModel: (String, String) -> Unit,
    onOpenStatus: (String, String) -> Unit,
    showHistory: Boolean = false,
    onHistoryShown: () -> Unit = {},
) {
    val state by viewModel.details.collectAsStateWithLifecycle()
    val excluded by viewModel.excluded.collectAsStateWithLifecycle()
    val report by viewModel.importing.collectAsStateWithLifecycle()
    val failed by viewModel.inclusionError.collectAsStateWithLifecycle()
    val historyState by viewModel.history.collectAsStateWithLifecycle()
    val history = (historyState as? LoadState.Content)?.value.orEmpty()
    val details = (state as? LoadState.Content)?.value
    val excludedPhotos = (excluded as? LoadState.Content)?.value.orEmpty()
    var selected by rememberSaveable { mutableStateOf<String?>(null) }
    var showExcluded by rememberSaveable { mutableStateOf(false) }
    val grid = rememberLazyGridState()
    val historyRefreshFailed by viewModel.historyRefreshFailed.collectAsStateWithLifecycle()
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { viewModel.refresh() }
    LaunchedEffect(viewModel) {
        viewModel.startedRuns.collect { run -> onOpenStatus(viewModel.projectId, run) }
    }
    LaunchedEffect(showHistory, details, historyState) {
        if (showHistory && details != null && historyState is LoadState.Content) {
            val visibleCount = if (showExcluded) excludedPhotos.size else details.photos.size
            if (history.isNotEmpty()) grid.scrollToItem(visibleCount + 2)
            onHistoryShown()
        }
    }
    LaunchedEffect(excludedPhotos) {
        if (excluded is LoadState.Content && excludedPhotos.isEmpty()) showExcluded = false
    }
    Surface(Modifier.fillMaxSize()) {
        PhotoActions(viewModel, details?.photos?.size ?: 0, report, failed) { onAdd ->
            val photo = selected
            if (photo != null && details != null) {
                PhotoViewer(photo, showExcluded, viewModel) { selected = null }
                return@PhotoActions
            }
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
                        if (details != null && !report.busy) DeleteProjectButton(details.project, onDelete)
                    }
                    if (details == null) {
                        Box(Modifier.fillMaxSize().padding(24.dp), contentAlignment = Alignment.Center) {
                            when (state) {
                                LoadState.Loading -> CircularProgressIndicator()
                                LoadState.ReadError -> Text(stringResource(R.string.projects_read_error))
                                is LoadState.Content -> Text(stringResource(R.string.project_missing))
                            }
                        }
                    } else {
                        LazyVerticalGrid(
                            columns = GridCells.Fixed(3),
                            state = grid,
                            contentPadding = PaddingValues(start = 20.dp, end = 20.dp, bottom = 24.dp),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            item(span = { GridItemSpan(maxLineSpan) }) {
                                PhotoHeader(
                                    details, excludedPhotos, showExcluded, report,
                                    onToggle = { showExcluded = !showExcluded },
                                    onAdd = {
                                        showExcluded = false
                                        onAdd()
                                    },
                                )
                                if (excluded is LoadState.ReadError) Text(stringResource(R.string.projects_read_error))
                            }
                            val visible = if (showExcluded) excludedPhotos else details.photos
                            itemsIndexed(visible, key = { _, item -> item.id }) { index, item ->
                                PhotoTile(item.id, index, viewModel) { selected = item.id }
                            }
                            item(span = { GridItemSpan(maxLineSpan) }) {
                                ReconstructionSections(details, report.busy, viewModel,
                                    open = { onOpenModel(details.project.id, it) },
                                    status = { onOpenStatus(details.project.id, it) },
                                )
                                if (historyRefreshFailed) {
                                    Text(stringResource(R.string.history_offline))
                                    TextButton(onClick = viewModel::refresh) { Text(stringResource(R.string.update_status)) }
                                }
                            }
                            if (historyState is LoadState.ReadError) {
                                item(span = { GridItemSpan(maxLineSpan) }) {
                                    Text(stringResource(R.string.projects_read_error))
                                }
                            }
                            if (history.isNotEmpty()) {
                                item(span = { GridItemSpan(maxLineSpan) }) {
                                    Text(
                                        stringResource(R.string.run_history),
                                        Modifier.padding(top = 10.dp),
                                        style = MaterialTheme.typography.titleLarge,
                                        fontWeight = FontWeight.SemiBold,
                                    )
                                }
                                items(history, key = { it.run.id }, span = { GridItemSpan(maxLineSpan) }) { entry ->
                                    RunHistoryCard(entry, viewModel,
                                        open = { onOpenModel(details.project.id, entry.run.id) },
                                        status = { onOpenStatus(details.project.id, entry.run.id) },
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun PhotoHeader(
    details: ProjectDetails,
    excluded: List<Photo>,
    showExcluded: Boolean,
    report: ImportState,
    onToggle: () -> Unit,
    onAdd: () -> Unit,
) {
    var tips by rememberSaveable { mutableStateOf(false) }
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text(
            details.project.name,
            style = MaterialTheme.typography.headlineLarge,
            fontWeight = FontWeight.Bold,
        )
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                stringResource(R.string.photos),
                modifier = Modifier.weight(1f),
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.SemiBold,
            )
            Surface(shape = RoundedCornerShape(12.dp), color = MaterialTheme.colorScheme.primaryContainer) {
                Text(
                    stringResource(R.string.accepted_count, details.photos.size),
                    Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                    color = MaterialTheme.colorScheme.onPrimaryContainer,
                    style = MaterialTheme.typography.labelLarge,
                )
            }
        }
        Text(
            stringResource(R.string.capture_hint),
            style = MaterialTheme.typography.bodyMedium,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        if (tips) {
            Text(
                stringResource(R.string.capture_tips),
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        TextButton(onClick = { tips = !tips }, contentPadding = PaddingValues(horizontal = 0.dp)) {
            Text(stringResource(if (tips) R.string.hide_tips else R.string.show_tips))
        }
        Button(
            onClick = onAdd,
            enabled = !report.busy,
            modifier = Modifier.fillMaxWidth().heightIn(min = 52.dp),
            shape = RoundedCornerShape(16.dp),
        ) {
            if (report.busy) {
                Text(stringResource(R.string.progress, report.processed, report.total))
            } else {
                Icon(painterResource(R.drawable.ic_plus), null)
                Spacer(Modifier.width(8.dp))
                Text(stringResource(R.string.add_photos))
            }
        }
        if (excluded.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FilterChip(selected = !showExcluded, onClick = { if (showExcluded) onToggle() }, label = {
                    Text(stringResource(R.string.in_set))
                })
                FilterChip(selected = showExcluded, onClick = { if (!showExcluded) onToggle() }, label = {
                    Text(stringResource(R.string.excluded_count, excluded.size))
                })
            }
        }
    }
}

@Composable
private fun ReconstructionSections(
    details: ProjectDetails,
    importing: Boolean,
    viewModel: ProjectDetailsViewModel,
    open: (String) -> Unit,
    status: (String) -> Unit,
) {
    val context = LocalContext.current
    val starting by viewModel.isStarting.collectAsStateWithLifecycle()
    val launchError by viewModel.launchError.collectAsStateWithLifecycle()
    val permission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { allowed ->
        if (allowed) viewModel.start() else viewModel.networkDenied()
    }
    val run = details.latestRun
    val active = run?.status == RunStatus.QUEUED || run?.status == RunStatus.PROCESSING
    Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
        ProjectSection(
            R.drawable.ic_scan,
            R.string.reconstruction,
            if (run?.status == RunStatus.ERROR) R.string.retry_model else R.string.build_model,
            enabled = !active && !starting && !importing && details.canReconstruct,
            onClick = {
                if (Build.VERSION.SDK_INT >= 37 &&
                    context.checkSelfPermission(Manifest.permission.ACCESS_LOCAL_NETWORK) != PackageManager.PERMISSION_GRANTED
                ) {
                    permission.launch(Manifest.permission.ACCESS_LOCAL_NETWORK)
                } else {
                    viewModel.start()
                }
            },
        ) {
            if (run != null) {
                RunLabel(run.status)
                TextButton(onClick = { status(run.id) }) { Text(stringResource(R.string.run_status)) }
                if (run.status == RunStatus.PROCESSING) {
                    run.currentStage?.let { Text(stringResource(it.label())) }
                }
            }
            if (active || starting) LinearProgressIndicator(Modifier.fillMaxWidth())
            if (run?.status == RunStatus.QUEUED) Text(stringResource(R.string.queued_hint))
            run?.errorMessage?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            launchError?.let { Text(stringResource(it), color = MaterialTheme.colorScheme.error) }
            if (!active && details.missingPhotos > 0) {
                Text(photoQuantity(R.plurals.missing_photos, details.missingPhotos))
            } else if (details.photos.size > MAX_PHOTOS) {
                Text(stringResource(R.string.photo_limit))
            } else if (!active && run == null) {
                Text(stringResource(R.string.enough_photos))
            }
        }
        ProjectSection(
            R.drawable.ic_cube, R.string.model, R.string.open_model,
            enabled = details.latestModel != null,
            onClick = { details.latestModel?.let { open(it.runId) } },
        ) {
            val message = when (details.latestModel?.runId) {
                null -> R.string.no_model
                run?.id -> R.string.has_model
                else -> R.string.previous_model
            }
            Text(stringResource(message))
        }
    }
}

@Composable
private fun ProjectSection(
    @DrawableRes icon: Int,
    @StringRes title: Int,
    @StringRes action: Int,
    enabled: Boolean = false,
    onClick: () -> Unit = {},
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
                enabled = enabled,
                onClick = onClick,
                modifier = Modifier.fillMaxWidth(),
                shape = RoundedCornerShape(12.dp),
            ) {
                Text(stringResource(action))
            }
        }
    }
}

@StringRes
internal fun RunStage.label(): Int = when (this) {
    RunStage.PREPARATION -> R.string.preparation
    RunStage.MATCHING -> R.string.matching
    RunStage.SFM -> R.string.sfm
    RunStage.MVS -> R.string.mvs
    RunStage.MODEL -> R.string.model_stage
    RunStage.MESH_VERIFICATION -> R.string.mesh_verification
    RunStage.TEXTURING -> R.string.texturing
    RunStage.SAVING -> R.string.saving
}
