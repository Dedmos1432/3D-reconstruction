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
import ru.roomreconstruction.ui.projects.ProjectChange
import ru.roomreconstruction.ui.projects.ProjectDetailsScreen
import ru.roomreconstruction.ui.projects.ProjectDetailsViewModel
import ru.roomreconstruction.ui.projects.ProjectDialogContent
import ru.roomreconstruction.ui.projects.ProjectsScreen
import ru.roomreconstruction.ui.projects.ProjectsViewModel

private const val PROJECTS = "projects"

@Composable
fun ReconstructionNavHost(viewModel: ProjectsViewModel = hiltViewModel()) {
    val navController = rememberNavController()
    val dialog by viewModel.dialog.collectAsStateWithLifecycle()

    fun openProject(id: String) {
        navController.navigate("$PROJECTS/${Uri.encode(id)}") { launchSingleTop = true }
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
        ) {
            val detailsViewModel: ProjectDetailsViewModel = hiltViewModel()
            val state by detailsViewModel.details.collectAsStateWithLifecycle()
            ProjectDetailsScreen(
                state = state,
                onBack = { navController.popBackStack() },
                onDelete = viewModel::requestDeletion,
            )
        }
    }
    dialog?.let { ProjectDialogContent(it, viewModel::confirm, viewModel::dismiss) }
}
