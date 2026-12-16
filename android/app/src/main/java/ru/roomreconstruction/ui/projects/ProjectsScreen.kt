package ru.roomreconstruction.ui.projects

import android.annotation.SuppressLint
import android.content.res.Configuration
import androidx.annotation.PluralsRes
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import java.util.Locale
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectSummary
import ru.roomreconstruction.domain.RunStatus
import ru.roomreconstruction.ui.theme.ReconstructionTheme

@Composable
fun ProjectsScreen(
    state: LoadState<List<ProjectSummary>>,
    onCreate: () -> Unit,
    onOpen: (String) -> Unit,
    onDelete: (Project) -> Unit,
) {
    Surface(Modifier.fillMaxSize()) {
        Column(
            Modifier.safeDrawingPadding().widthIn(max = 640.dp).fillMaxSize().padding(horizontal = 20.dp),
        ) {
            Row(
                Modifier.padding(top = 24.dp, bottom = 20.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Icon(
                    painterResource(R.drawable.ic_scan), null,
                    Modifier.size(32.dp), tint = MaterialTheme.colorScheme.primary,
                )
                Text(
                    stringResource(R.string.projects_title),
                    style = MaterialTheme.typography.headlineLarge,
                    fontWeight = FontWeight.Bold,
                )
            }
            Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
                when (state) {
                    LoadState.Loading -> CircularProgressIndicator()
                    LoadState.ReadError -> Text(
                        stringResource(R.string.projects_read_error),
                        color = MaterialTheme.colorScheme.error,
                    )
                    is LoadState.Content -> if (state.value.isEmpty()) {
                        EmptyProjects()
                    } else {
                        LazyColumn(
                            Modifier.fillMaxSize(),
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            items(state.value, key = { it.project.id }) { summary ->
                                ProjectCard(summary, onOpen, onDelete)
                            }
                        }
                    }
                }
            }
            Button(
                onClick = onCreate,
                enabled = state is LoadState.Content,
                modifier = Modifier.fillMaxWidth().padding(vertical = 16.dp).heightIn(min = 56.dp),
                shape = RoundedCornerShape(18.dp),
            ) {
                Icon(painterResource(R.drawable.ic_plus), null)
                Spacer(Modifier.width(8.dp))
                Text(stringResource(R.string.create_project), style = MaterialTheme.typography.titleMedium)
            }
        }
    }
}

@Composable
private fun ProjectCard(summary: ProjectSummary, onOpen: (String) -> Unit, onDelete: (Project) -> Unit) {
    val project = summary.project
    Surface(
        onClick = { onOpen(project.id) },
        shape = RoundedCornerShape(22.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(start = 14.dp, top = 16.dp, bottom = 16.dp, end = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Image(
                painterResource(R.drawable.ic_room), null,
                Modifier.size(60.dp).background(MaterialTheme.colorScheme.primaryContainer, RoundedCornerShape(16.dp)),
            )
            Column(Modifier.weight(1f).padding(horizontal = 14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Text(
                    project.name, maxLines = 2, overflow = TextOverflow.Ellipsis,
                    style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold,
                )
                Text(
                    photoQuantity(R.plurals.photo_count, summary.photoCount),
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    style = MaterialTheme.typography.bodyMedium,
                )
                summary.lastStatus?.let { RunLabel(it) }
            }
            DeleteProjectButton(project, onDelete)
        }
    }
}

@Composable
internal fun DeleteProjectButton(project: Project, onDelete: (Project) -> Unit) {
    IconButton(onClick = { onDelete(project) }) {
        Icon(
            painterResource(R.drawable.ic_trash),
            stringResource(R.string.delete_project, project.name),
            modifier = Modifier.size(21.dp),
            tint = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
internal fun RunLabel(status: RunStatus) {
    val label = when (status) {
        RunStatus.QUEUED -> R.string.queued
        RunStatus.PROCESSING -> R.string.processing
        RunStatus.READY -> R.string.ready
        RunStatus.ERROR -> R.string.failed
    }
    Text(
        stringResource(label),
        color = if (status == RunStatus.ERROR) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.primary,
        style = MaterialTheme.typography.labelLarge,
    )
}

// Локальная конфигурация выбирает только правило склонения. Все строки лежат в базовом values.
@SuppressLint("AppBundleLocaleChanges")
@Composable
internal fun photoQuantity(@PluralsRes id: Int, count: Int): String {
    val context = LocalContext.current
    val config = LocalConfiguration.current
    val resources = remember(context, config) {
        context.createConfigurationContext(Configuration(config).apply { setLocale(Locale.forLanguageTag("ru")) }).resources
    }
    return resources.getQuantityString(id, count, count)
}

@Composable
private fun EmptyProjects() {
    Column(
        modifier = Modifier.widthIn(max = 324.dp).verticalScroll(rememberScrollState()),
        horizontalAlignment = Alignment.CenterHorizontally,
    ) {
        Image(painterResource(R.drawable.empty_room), contentDescription = null, Modifier.width(240.dp).aspectRatio(264f / 210f))
        Text(
            stringResource(R.string.projects_empty),
            Modifier.padding(top = 24.dp),
            style = MaterialTheme.typography.headlineSmall,
            fontWeight = FontWeight.SemiBold,
            textAlign = TextAlign.Center,
        )
        Text(
            stringResource(R.string.projects_hint),
            modifier = Modifier.padding(top = 8.dp, bottom = 32.dp),
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            textAlign = TextAlign.Center,
        )
    }
}

@Preview(locale = "ru", showSystemUi = true)
@Preview(locale = "ru", showSystemUi = true, uiMode = Configuration.UI_MODE_NIGHT_YES)
@Composable
private fun EmptyProjectsPreview() {
    ReconstructionTheme {
        ProjectsScreen(LoadState.Content(emptyList()), {}, {}, {})
    }
}
