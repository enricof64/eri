package io.github.enricof64.eri.messaggi.ui

import android.net.Uri
import android.widget.MediaController
import android.widget.VideoView
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.decodeSampledBitmap

/** Full-screen image viewer (P1 point 1), minimal pinch-zoom/pan (`detectTransformGestures`) —
 * no gallery/swipe-between-photos, not asked for ("non serve un gallery viewer sofisticato").
 * Downsamples to roughly the screen's own pixel size ([decodeSampledBitmap]'s doc) rather than
 * the full original resolution — a 12 MP photo decoded at full size just to show it on a
 * 1080p-ish screen is the textbook way to OOM this. */
@Composable
fun ImageViewerDialog(mxcUrl: String, loader: FullImageLoader, onDismiss: () -> Unit) {
    var bitmap by remember(mxcUrl) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    val density = LocalDensity.current
    LaunchedEffect(mxcUrl) {
        val bytes = loader.load(mxcUrl)
        if (bytes == null) {
            failed = true
            return@LaunchedEffect
        }
        // A generous fixed cap rather than reading the real display metrics: this runs inside a
        // Dialog with no guaranteed LocalConfiguration yet, and 2048px is already well above what
        // any phone screen needs for a photo filling it.
        val reqPx = with(density) { 2048.dp.toPx().toInt() }
        bitmap = decodeSampledBitmap(bytes, reqPx, reqPx)?.asImageBitmap()
        if (bitmap == null) failed = true
    }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        var scale by remember { mutableFloatStateOf(1f) }
        var offsetX by remember { mutableFloatStateOf(0f) }
        var offsetY by remember { mutableFloatStateOf(0f) }
        Box(
            Modifier.fillMaxSize().background(Color.Black)
                .pointerInput(mxcUrl) {
                    detectTransformGestures { _, pan, zoom, _ ->
                        scale = (scale * zoom).coerceIn(1f, 5f)
                        offsetX += pan.x
                        offsetY += pan.y
                    }
                },
            contentAlignment = Alignment.Center,
        ) {
            val current = bitmap
            when {
                current != null -> Image(
                    current, contentDescription = null, contentScale = ContentScale.Fit,
                    modifier = Modifier.fillMaxSize().graphicsLayer(
                        scaleX = scale, scaleY = scale, translationX = offsetX, translationY = offsetY,
                    ),
                )
                failed -> Text(stringResource(R.string.media_load_failed), color = Color.White)
                else -> CircularProgressIndicator(color = Color.White)
            }
        }
    }
}

/** Full-screen video player (P1 point 3) — plain `VideoView` + its stock `MediaController`
 * (play/pause/seek bar), not an inline/advanced player (not asked for: "va bene aprire un player
 * a schermo intero semplice"). Downloads to [MediaFileCache] first (that class's doc explains
 * why — no `Range` support on this homeserver, so a live-URL stream would make the controller's
 * own seek bar misbehave); the dialog shows a spinner until that finishes. */
@Composable
fun VideoPlayerDialog(mxcUrl: String, mediaFiles: MediaFileCache, onDismiss: () -> Unit) {
    var fileUri by remember(mxcUrl) { mutableStateOf<Uri?>(null) }
    var failed by remember(mxcUrl) { mutableStateOf(false) }
    LaunchedEffect(mxcUrl) {
        val file = mediaFiles.fileFor(mxcUrl)
        if (file == null) failed = true else fileUri = Uri.fromFile(file)
    }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black), contentAlignment = Alignment.Center) {
            val uri = fileUri
            when {
                uri != null -> AndroidView(
                    factory = { ctx ->
                        VideoView(ctx).apply {
                            setVideoURI(uri)
                            val controller = MediaController(ctx)
                            controller.setAnchorView(this)
                            setMediaController(controller)
                            setOnPreparedListener { start() }
                        }
                    },
                    modifier = Modifier.fillMaxSize(),
                )
                failed -> Text(stringResource(R.string.media_load_failed), color = Color.White)
                else -> CircularProgressIndicator(color = Color.White)
            }
        }
    }
}
