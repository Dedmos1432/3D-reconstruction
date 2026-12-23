package ru.roomreconstruction.ui.viewer

import android.app.ActivityManager
import android.content.ActivityNotFoundException
import android.content.Context
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.view.WindowCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import ru.roomreconstruction.R

@Composable
internal fun ModelViewerScreen(viewModel: ModelViewerViewModel, onBack: () -> Unit, onHistory: () -> Unit) {
    val state by viewModel.state.collectAsStateWithLifecycle()
    val exporting by viewModel.exporting.collectAsStateWithLifecycle()
    val message by viewModel.message.collectAsStateWithLifecycle()
    val context = LocalContext.current
    val window = LocalActivity.current?.window
    DisposableEffect(window) {
        val controller = window?.let { WindowCompat.getInsetsController(it, it.decorView) }
        val status = controller?.isAppearanceLightStatusBars
        val navigation = controller?.isAppearanceLightNavigationBars
        controller?.isAppearanceLightStatusBars = false
        controller?.isAppearanceLightNavigationBars = false
        onDispose {
            if (status != null) controller.isAppearanceLightStatusBars = status
            if (navigation != null) controller.isAppearanceLightNavigationBars = navigation
        }
    }
    val supported = remember(context) {
        val manager = context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        manager.deviceConfigurationInfo.reqGlEsVersion >= 0x30000
    }
    val create = rememberLauncherForActivityResult(
        ActivityResultContracts.CreateDocument("model/gltf-binary"), viewModel::export,
    )
    val snackbar = remember { SnackbarHostState() }
    val alert = message?.let { stringResource(it) }
    LaunchedEffect(alert) {
        alert?.let {
            snackbar.showSnackbar(it)
            viewModel.showMessage(null)
        }
    }
    BackHandler(enabled = exporting) { }
    var surface by remember { mutableStateOf<ModelSurface?>(null) }
    var rendered by remember(state) { mutableStateOf<Boolean?>(null) }
    val mint = Color(0xFF8AE4D5)
    Box(Modifier.fillMaxSize().background(Color(0xFF111D22)).safeDrawingPadding()) {
        Column(Modifier.fillMaxSize()) {
            Row(
                Modifier.fillMaxWidth().padding(start = 4.dp, end = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onBack, enabled = !exporting) {
                    Icon(painterResource(R.drawable.ic_back), stringResource(R.string.back_to_status), tint = Color.White)
                }
                Text(
                    stringResource(R.string.model), Modifier.weight(1f),
                    style = MaterialTheme.typography.titleLarge, color = Color.White, fontWeight = FontWeight.SemiBold,
                )
                TextButton(enabled = rendered == true, onClick = { surface?.reset() }) {
                    Text(stringResource(R.string.reset_view), color = if (rendered == true) mint else Color.Gray)
                }
            }
            Box(Modifier.fillMaxWidth().weight(1f), contentAlignment = Alignment.Center) {
                val model = state
                when {
                    model is ViewerState.Error -> ViewerError(model.message, viewModel::load, onHistory)
                    model is ViewerState.Loaded && (!supported || rendered == false) ->
                        ViewerError(R.string.renderer_failed, if (supported) viewModel::load else null, onHistory)
                    model is ViewerState.Loaded -> {
                        val label = stringResource(R.string.viewer_gestures)
                        AndroidView(
                            modifier = Modifier.fillMaxSize().semantics { contentDescription = label },
                            factory = { ctx ->
                                ModelSurface(ctx).apply {
                                    bind(model.scene, model.camera) { rendered = it }
                                    surface = this
                                }
                            },
                            onRelease = { surface = null },
                        )
                        val owner = LocalLifecycleOwner.current
                        DisposableEffect(owner, surface) {
                            val view = surface
                            val observer = LifecycleEventObserver { _, event ->
                                when (event) {
                                    Lifecycle.Event.ON_PAUSE -> view?.onPause()
                                    Lifecycle.Event.ON_RESUME -> view?.onResume()
                                    else -> Unit
                                }
                            }
                            owner.lifecycle.addObserver(observer)
                            onDispose { owner.lifecycle.removeObserver(observer) }
                        }
                        if (rendered == null) CircularProgressIndicator(color = mint)
                    }
                    else -> CircularProgressIndicator(color = mint)
                }
            }
            BoxWithConstraints(Modifier.fillMaxWidth().background(Color(0xFF192B31))) {
                val compact = maxWidth >= 600.dp
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                        Text(
                            stringResource(R.string.scale_note), color = mint,
                            style = MaterialTheme.typography.labelLarge,
                        )
                        Text(
                            stringResource(R.string.viewer_gestures), color = Color(0xFFD2E6E6),
                            style = MaterialTheme.typography.bodySmall,
                        )
                        if (!compact) Spacer(Modifier.height(48.dp))
                    }
                    if (compact) Spacer(Modifier.width(190.dp))
                }
                Button(
                    modifier = Modifier.align(if (compact) Alignment.CenterEnd else Alignment.BottomCenter)
                        .padding(horizontal = 18.dp, vertical = 8.dp)
                        .then(if (compact) Modifier.width(168.dp) else Modifier.fillMaxWidth()),
                    enabled = state is ViewerState.Loaded && !exporting,
                    onClick = {
                        try {
                            create.launch(viewModel.filename)
                        } catch (_: ActivityNotFoundException) {
                            viewModel.showMessage(R.string.export_picker_missing)
                        }
                    },
                    shape = RoundedCornerShape(14.dp),
                    colors = ButtonDefaults.buttonColors(containerColor = mint, contentColor = Color(0xFF063F3B)),
                ) {
                    Text(stringResource(if (exporting) R.string.exporting else R.string.export_glb))
                }
            }
        }
        SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter))
    }
}

@Composable
private fun ViewerError(message: Int, retry: (() -> Unit)?, onHistory: () -> Unit) {
    Column(
        Modifier.padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Text(stringResource(message), color = Color.White)
        if (retry != null) FilledTonalButton(onClick = retry) {
            Text(stringResource(R.string.retry_view))
        }
        FilledTonalButton(onClick = onHistory) { Text(stringResource(R.string.back_to_history)) }
    }
}
