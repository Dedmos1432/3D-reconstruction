package ru.roomreconstruction.ui

import android.net.Uri
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.hilt.lifecycle.viewmodel.compose.hiltViewModel
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.navigation.NavType
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import androidx.navigation.navArgument
import ru.roomreconstruction.ui.viewer.ModelViewerScreen
import ru.roomreconstruction.ui.projects.ProjectChange
import ru.roomreconstruction.ui.projects.ProjectDetailsScreen
import ru.roomreconstruction.ui.projects.ProjectDetailsViewModel
import ru.roomreconstruction.ui.projects.ProjectDialogContent
import ru.roomreconstruction.ui.projects.ProjectsScreen
import ru.roomreconstruction.ui.projects.ProjectsViewModel
import ru.roomreconstruction.ui.projects.RunStatusScreen

private const val PROJECTS = "projects"

@Composable
fun ReconstructionNavHost(viewModel: ProjectsViewModel = hiltViewModel()) {
    val navController = rememberNavController()
    val dialog by viewModel.dialog.collectAsStateWithLifecycle()

    fun openProject(id: String) {
        navController.navigate("$PROJECTS/${Uri.encode(id)}") { launchSingleTop = true }
    }

    fun openStatus(project: String, run: String) {
        navController.navigate("$PROJECTS/${Uri.encode(project)}/runs/${Uri.encode(run)}") { launchSingleTop = true }
    }

    fun openModel(project: String, run: String) {
        navController.navigate("$PROJECTS/${Uri.encode(project)}/model/${Uri.encode(run)}") { launchSingleTop = true }
    }

    LaunchedEffect(viewModel, navController) {
        viewModel.projectChanges.collect { change ->
            when (change) {
                is ProjectChange.Created -> openProject(change.projectId)
                ProjectChange.Deleted -> navController.popBackStack(PROJECTS, inclusive = false)
            }
        }
    }

    NavHost(navController = navController, startDestination = PROJECTS) {
        composable(PROJECTS) {
            val state by viewModel.projects.collectAsStateWithLifecycle()
            ProjectsScreen(state, viewModel::requestCreation, ::openProject, viewModel::requestDeletion)
        }
        composable(
            "$PROJECTS/{projectId}",
            arguments = listOf(navArgument("projectId") { type = NavType.StringType }),
        ) { entry ->
            val detailsViewModel: ProjectDetailsViewModel = hiltViewModel()
            val showHistory by entry.savedStateHandle.getStateFlow("showHistory", false).collectAsStateWithLifecycle()
            ProjectDetailsScreen(
                viewModel = detailsViewModel,
                onBack = { navController.popBackStack() },
                onDelete = viewModel::requestDeletion,
                onOpenModel = { project, run ->
                    openStatus(project, run)
                    openModel(project, run)
                },
                onOpenStatus = ::openStatus,
                showHistory = showHistory,
                onHistoryShown = { entry.savedStateHandle["showHistory"] = false },
            )
        }
        composable(
            "$PROJECTS/{projectId}/runs/{runId}",
            arguments = listOf(
                navArgument("projectId") { type = NavType.StringType },
                navArgument("runId") { type = NavType.StringType },
            ),
        ) { entry ->
            RunStatusScreen(
                hiltViewModel(),
                onBack = { navController.popBackStack() },
                onOpen = { openModel(checkNotNull(entry.arguments?.getString("projectId")), checkNotNull(entry.arguments?.getString("runId"))) },
            )
        }
        composable(
            "$PROJECTS/{projectId}/model/{runId}",
            arguments = listOf(
                navArgument("projectId") { type = NavType.StringType },
                navArgument("runId") { type = NavType.StringType },
            ),
        ) { entry ->
            ModelViewerScreen(hiltViewModel(), onBack = { navController.popBackStack() }, onHistory = {
                val project = checkNotNull(entry.arguments?.getString("projectId"))
                val route = "$PROJECTS/${Uri.encode(project)}"
                navController.getBackStackEntry(route).savedStateHandle["showHistory"] = true
                navController.popBackStack(route, inclusive = false)
            })
        }
    }
    dialog?.let { ProjectDialogContent(it, viewModel::confirm, viewModel::dismiss) }
}
