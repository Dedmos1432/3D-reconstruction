package ru.roomreconstruction.ui.projects

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.unit.dp
import ru.roomreconstruction.R
import ru.roomreconstruction.domain.validProjectName

@Composable
internal fun ProjectDialogContent(state: ProjectDialog, onConfirm: (String) -> Unit, onDismiss: () -> Unit) {
    val target = state.deletionTarget
    if (state.error == DialogError.CLEANUP) {
        AlertDialog(
            onDismissRequest = onDismiss,
            title = { Text(stringResource(R.string.cleanup_title)) },
            text = { Text(stringResource(R.string.cleanup_error)) },
            confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(R.string.got_it)) } },
        )
        return
    }

    var name by rememberSaveable { mutableStateOf("") }
    val canConfirm = !state.busy && (target != null || validProjectName(name))
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(if (target == null) R.string.new_project else R.string.delete_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                if (target == null) {
                    val focus = remember { FocusRequester() }
                    LaunchedEffect(Unit) { focus.requestFocus() }
                    val invalid = name.isNotEmpty() && !validProjectName(name)
                    OutlinedTextField(
                        value = name,
                        onValueChange = { name = it },
                        modifier = Modifier.focusRequester(focus),
                        label = { Text(stringResource(R.string.room_name)) },
                        placeholder = { Text(stringResource(R.string.name_example)) },
                        singleLine = true,
                        readOnly = state.busy,
                        isError = invalid,
                        keyboardOptions = KeyboardOptions(
                            capitalization = KeyboardCapitalization.Sentences,
                            imeAction = ImeAction.Done,
                        ),
                        keyboardActions = KeyboardActions(onDone = { if (canConfirm) onConfirm(name) }),
                    )
                    if (invalid) ErrorText(stringResource(R.string.name_required))
                } else {
                    Text(stringResource(R.string.delete_message, target.name))
                }
                if (state.error != null) {
                    ErrorText(stringResource(if (target == null) R.string.create_error else R.string.delete_error))
                }
            }
        },
        confirmButton = {
            Button(
                onClick = { onConfirm(name) },
                enabled = canConfirm,
                colors = if (target == null) ButtonDefaults.buttonColors() else ButtonDefaults.buttonColors(
                    containerColor = MaterialTheme.colorScheme.error,
                    contentColor = MaterialTheme.colorScheme.onError,
                ),
            ) {
                if (state.busy) {
                    CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
                } else {
                    Text(stringResource(if (target == null) R.string.create else R.string.delete))
                }
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss, enabled = !state.busy) { Text(stringResource(R.string.cancel)) }
        },
    )
}

@Composable
private fun ErrorText(message: String) {
    Text(message, Modifier.padding(top = 8.dp), color = MaterialTheme.colorScheme.error)
}
