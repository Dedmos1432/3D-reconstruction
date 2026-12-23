package ru.roomreconstruction.ui.projects

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import ru.roomreconstruction.R

@Composable
internal fun PhotoViewer(
    id: String,
    excluded: Boolean,
    viewModel: ProjectDetailsViewModel,
    onClose: () -> Unit,
) {
    BackHandler(onBack = onClose)
    Column(Modifier.fillMaxSize().background(Color.Black).safeDrawingPadding()) {
        IconButton(onClick = onClose) {
            Icon(painterResource(R.drawable.ic_back), stringResource(R.string.close_photo), tint = Color.White)
        }
        PhotoImage(id, viewModel, Modifier.fillMaxWidth().weight(1f), thumbnail = false)
        FilledTonalButton(
            onClick = {
                viewModel.setIncluded(id, excluded)
                onClose()
            },
            modifier = Modifier.align(Alignment.CenterHorizontally).padding(16.dp),
        ) {
            Text(stringResource(if (excluded) R.string.restore_photo else R.string.exclude_photo))
        }
    }
}

@Composable
internal fun PhotoTile(
    id: String,
    index: Int,
    viewModel: ProjectDetailsViewModel,
    open: () -> Unit,
) {
    val label = stringResource(R.string.open_photo, index + 1)
    PhotoImage(
        id, viewModel,
        Modifier.aspectRatio(1f).clip(RoundedCornerShape(14.dp))
            .background(MaterialTheme.colorScheme.surfaceContainer).clickable(onClickLabel = label, onClick = open),
        thumbnail = true,
        description = label,
    )
}

@Composable
internal fun PhotoImage(
    id: String,
    viewModel: ProjectDetailsViewModel,
    modifier: Modifier,
    thumbnail: Boolean,
    description: String? = null,
) {
    PhotoImage(id, viewModel::image, modifier, thumbnail, description)
}

@Composable
internal fun PhotoImage(
    id: String,
    load: suspend (String, Boolean) -> ImageBitmap?,
    modifier: Modifier,
    thumbnail: Boolean,
    description: String? = null,
) {
    var image by remember(id, thumbnail) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(id, thumbnail) { mutableStateOf(false) }
    LaunchedEffect(id, thumbnail) {
        image = load(id, thumbnail)
        failed = image == null
    }
    Box(modifier, contentAlignment = Alignment.Center) {
        val bitmap = image
        when {
            bitmap != null -> Image(
                bitmap, description, Modifier.fillMaxSize(),
                contentScale = if (thumbnail) ContentScale.Crop else ContentScale.Fit,
            )
            failed && thumbnail -> Icon(painterResource(R.drawable.ic_photos), stringResource(R.string.preview_error))
            failed -> Text(stringResource(R.string.preview_error), Modifier.padding(20.dp), color = Color.White)
            else -> CircularProgressIndicator(Modifier.size(24.dp))
        }
    }
}
