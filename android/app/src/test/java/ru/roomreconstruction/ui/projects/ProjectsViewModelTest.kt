package ru.roomreconstruction.ui.projects

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import ru.roomreconstruction.domain.CreateProjectUseCase
import ru.roomreconstruction.domain.Project
import ru.roomreconstruction.domain.ProjectDetails
import ru.roomreconstruction.domain.ProjectRepository
import ru.roomreconstruction.domain.ProjectSummary

@OptIn(ExperimentalCoroutinesApi::class)
class ProjectsViewModelTest {
    private val repository = TestRepository()
    private val create = CreateProjectUseCase(repository)

    @Before
    fun setUp() = Dispatchers.setMain(StandardTestDispatcher())

    @After
    fun tearDown() = Dispatchers.resetMain()

    @Test
    fun emptyDatabaseIsDifferentFromLoading() = runTest {
        val model = ProjectsViewModel(repository, create)
        assertEquals(LoadState.Loading, model.projects.value)
        assertEquals(LoadState.Content(emptyList<ProjectSummary>()), model.firstResult())
    }

    @Test
    fun projectsRetainTheirIdentifiersAndNames() = runTest {
        val first = create("  Кабинет  ")
        val second = create("Кабинет")
        assertNotEquals(first.id, second.id)
        assertEquals("Кабинет", first.name)
        val model = ProjectsViewModel(repository, create)
        assertEquals(LoadState.Content(repository.rows.value), model.firstResult())
    }

    @Test
    fun readFailureIsNotReportedAsAnEmptyDatabase() = runTest {
        repository.readError = true
        assertEquals(LoadState.ReadError, ProjectsViewModel(repository, create).firstResult())
    }

    @Test
    fun invalidNameNeverReachesStorage() = runTest {
        for (name in listOf("", "   ", "\t\n", "\u00A0", "А\tБ", "\nЗал", "Зал\r", "А\u0085", "а\u2028б", "я".repeat(101))) {
            assertTrue(runCatching { create(name) }.exceptionOrNull() is IllegalArgumentException)
        }
        assertTrue(repository.rows.value.isEmpty())
        val limit = "я".repeat(99) + "🏠"
        assertEquals(limit, create("  $limit  ").name)
    }

    @Test
    fun confirmationCannotCreateTwoProjects() = runTest {
        val model = ProjectsViewModel(repository, create)
        model.requestCreation()
        model.confirm("  ")
        assertFalse(model.dialog.value!!.busy)
        model.confirm("Кухня")
        model.confirm("Кухня")
        runCurrent()
        val project = repository.rows.value.single().project
        assertEquals(ProjectChange.Created(project.id), model.projectChanges.first())
        assertNull(model.dialog.value)
    }

    @Test
    fun deletionRequiresConfirmationAndFailureKeepsTheDialogOpen() = runTest {
        val project = create("Зал")
        val model = ProjectsViewModel(repository, create)
        model.requestDeletion(project)
        model.dismiss()
        model.confirm("")
        runCurrent()
        assertEquals(project, repository.rows.value.single().project)
        repository.deleteError = true
        model.requestDeletion(project)
        model.confirm("")
        runCurrent()
        assertEquals(DialogError.DELETE, model.dialog.value?.error)
        repository.deleteError = false
        model.confirm("")
        runCurrent()
        assertEquals(ProjectChange.Deleted, model.projectChanges.first())
        assertTrue(repository.rows.value.isEmpty())
    }

    private suspend fun ProjectsViewModel.firstResult() = projects.first { it != LoadState.Loading }

    private class TestRepository : ProjectRepository {
        val rows = MutableStateFlow(emptyList<ProjectSummary>())
        var readError = false
        var deleteError = false

        override fun observeProjects(): Flow<List<ProjectSummary>> =
            if (readError) flow { error("Нет доступа к данным") } else rows

        override fun observeDetails(projectId: String): Flow<ProjectDetails?> = flowOf(null)

        override suspend fun create(project: Project) {
            rows.value += ProjectSummary(project, 0, null)
        }

        override suspend fun delete(projectId: String) {
            check(!deleteError)
            rows.value = rows.value.filterNot { it.project.id == projectId }
        }
    }
}
