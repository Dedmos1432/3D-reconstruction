package ru.roomreconstruction.ui

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import ru.roomreconstruction.MainActivity
import ru.roomreconstruction.R

@RunWith(AndroidJUnit4::class)
class ProjectsScreenTest {
    @get:Rule
    val compose = createAndroidComposeRule<MainActivity>()

    private fun text(id: Int) = compose.onNodeWithText(compose.activity.getString(id))

    private fun waitFor(matcher: SemanticsMatcher) {
        compose.waitUntil(timeoutMillis = 15_000) {
            compose.onAllNodes(matcher).fetchSemanticsNodes().size == 1
        }
    }

    @Test
    fun createOpenCancelThenConfirmDeletion() {
        val name = "Кабинет ${System.nanoTime()}"
        waitFor(hasText(compose.activity.getString(R.string.create_project)) and isEnabled())
        text(R.string.create_project).performClick()
        val input = compose.onNode(hasSetTextAction())
        input.performTextInput("   ")
        text(R.string.create).assertIsNotEnabled()
        input.performTextReplacement(name)
        text(R.string.create).assertIsEnabled().performClick()
        waitFor(hasText(compose.activity.getString(R.string.photos)))
        compose.onNodeWithText(name).assertIsDisplayed()
        text(R.string.add_photos).assertIsEnabled().performClick()
        text(R.string.camera).assertIsEnabled()
        text(R.string.gallery).assertIsEnabled()
        text(R.string.cancel).performClick()
        text(R.string.build_model).assertIsNotEnabled()
        text(R.string.open_model).assertIsNotEnabled()
        val delete = compose.activity.getString(R.string.delete_project, name)
        compose.onNodeWithContentDescription(delete).performClick()
        text(R.string.cancel).performClick()
        compose.onNodeWithContentDescription(compose.activity.getString(R.string.back)).performClick()
        waitFor(hasText(name) and hasClickAction())
        compose.onNodeWithText(name).performClick()
        waitFor(hasText(compose.activity.getString(R.string.photos)))
        compose.onNodeWithContentDescription(delete).performClick()
        text(R.string.delete).performClick()
        waitFor(hasText(compose.activity.getString(R.string.create_project)) and isEnabled())
        compose.waitUntil(10_000) {
            compose.onAllNodesWithText(name).fetchSemanticsNodes().isEmpty()
        }
    }
}
