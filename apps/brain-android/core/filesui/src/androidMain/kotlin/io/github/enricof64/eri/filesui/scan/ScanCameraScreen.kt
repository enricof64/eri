// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.content.Context
import android.content.ContextWrapper
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Size
import androidx.activity.ComponentActivity
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageCapture
import androidx.camera.core.ImageCaptureException
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.AspectRatioStrategy
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.lifecycle.awaitInstance
import androidx.camera.view.PreviewView
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.FilterChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Button
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.docscan_auto
import io.github.enricof64.eri.filesui.resources.docscan_camera_error
import io.github.enricof64.eri.filesui.resources.docscan_close
import io.github.enricof64.eri.filesui.resources.docscan_done
import io.github.enricof64.eri.filesui.resources.docscan_from_gallery
import io.github.enricof64.eri.filesui.resources.docscan_hint_find
import io.github.enricof64.eri.filesui.resources.docscan_hint_hold
import io.github.enricof64.eri.filesui.resources.docscan_hint_found
import io.github.enricof64.eri.filesui.resources.docscan_pages_count
import io.github.enricof64.eri.filesui.resources.docscan_shutter
import org.jetbrains.compose.resources.stringResource
import java.io.File
import java.util.concurrent.Executors

internal tailrec fun Context.findOwner(): LifecycleOwner? = when (this) {
    is LifecycleOwner -> this
    is ContextWrapper -> baseContext.findOwner()
    else -> null
}

/**
 * The live camera of the scanner: a preview with the sheet's outline drawn over it (found on every analysed frame by the same
 * on-device detector the editor uses), a shutter, and an optional auto-shutter that fires when the outline has stayed still.
 * Nothing here leaves the phone. The photo is saved as a file in the session folder and handed to [onCaptured].
 */
@Composable
internal fun ScanCameraScreen(
    pageCount: Int,
    newFile: () -> File,
    onCaptured: (File) -> Unit,
    onGallery: () -> Unit,
    onDone: () -> Unit,
    onClose: () -> Unit,
) {
    val context = LocalContext.current
    val owner = remember(context) { context.findOwner() }
    val previewView = remember { PreviewView(context).apply { scaleType = PreviewView.ScaleType.FIT_CENTER; implementationMode = PreviewView.ImplementationMode.COMPATIBLE } }
    val imageCapture = remember {
        ImageCapture.Builder().setCaptureMode(ImageCapture.CAPTURE_MODE_MAXIMIZE_QUALITY)
            .setResolutionSelector(ResolutionSelector.Builder().setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY).build()).build()
    }
    var quad by remember { mutableStateOf<Quad?>(null) }
    var aspect by remember { mutableStateOf(3f / 4f) }
    var auto by rememberSaveable { mutableStateOf(false) }
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    val autoNow by rememberUpdatedState(auto)
    val onCapturedNow by rememberUpdatedState(onCaptured)
    val newFileNow by rememberUpdatedState(newFile)
    val main = remember { Handler(Looper.getMainLooper()) }
    val mainExecutor = remember { ContextCompat.getMainExecutor(context) }
    val analysisExecutor = remember { Executors.newSingleThreadExecutor() }

    fun shoot() {
        if (busy) return
        busy = true
        val f = newFileNow()
        imageCapture.takePicture(ImageCapture.OutputFileOptions.Builder(f).build(), mainExecutor, object : ImageCapture.OnImageSavedCallback {
            override fun onImageSaved(r: ImageCapture.OutputFileResults) { busy = false; onCapturedNow(f) }
            override fun onError(e: ImageCaptureException) { busy = false; f.delete(); failed = true }
        })
    }
    val shootNow by rememberUpdatedState(::shoot)

    LaunchedEffect(owner) {
        val o = owner ?: run { failed = true; return@LaunchedEffect }
        try {
            val provider = ProcessCameraProvider.awaitInstance(context)
            val sel = ResolutionSelector.Builder().setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY).build()
            val preview = Preview.Builder().setResolutionSelector(sel).build().also { it.surfaceProvider = previewView.surfaceProvider }
            val analysis = ImageAnalysis.Builder()
                .setResolutionSelector(ResolutionSelector.Builder().setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                    .setResolutionStrategy(ResolutionStrategy(Size(640, 480), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER)).build())
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build()
            val tracker = StabilityTracker()
            var misses = 0
            var quietUntil = 0L
            analysis.setAnalyzer(analysisExecutor) { img ->
                try {
                    val plane = img.planes[0]
                    val buf = plane.buffer
                    val bytes = ByteArray(buf.remaining()); buf.get(bytes)
                    val gray = sampleLuma(bytes, img.width, img.height, plane.rowStride, plane.pixelStride, img.imageInfo.rotationDegrees, 320)
                    val found = DocumentDetector.detect(gray)
                    val prev = quad
                    val shown = when {
                        found != null -> { misses = 0; if (prev != null && prev.maxShift(found) < 0.15) prev.lerp(found, 0.5) else found }
                        misses++ < 3 -> prev
                        else -> null
                    }
                    quad = shown
                    aspect = gray.width.toFloat() / gray.height
                    val now = SystemClock.elapsedRealtime()
                    if (now >= quietUntil && tracker.update(shown, now) && autoNow) { quietUntil = now + 2500; main.post { shootNow() } }
                } catch (_: Throwable) {
                    // one bad frame must not stop the preview
                } finally { img.close() }
            }
            provider.unbindAll()
            provider.bindToLifecycle(o, CameraSelector.DEFAULT_BACK_CAMERA, preview, imageCapture, analysis)
        } catch (e: Exception) {
            failed = true
        }
    }
    DisposableEffect(Unit) {
        onDispose {
            runCatching { ProcessCameraProvider.getInstance(context).get().unbindAll() }
            analysisExecutor.shutdown()
        }
    }

    val accent = MaterialTheme.colorScheme.primary
    Column(Modifier.fillMaxSize().background(Color.Black)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(onClose) { Text(stringResource(Res.string.docscan_close), color = Color.White) }
            Text(stringResource(Res.string.docscan_pages_count, pageCount), color = Color.White)
            FilterChip(selected = auto, onClick = { auto = !auto }, label = { Text(stringResource(Res.string.docscan_auto)) })
        }
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            Box(Modifier.aspectRatio(aspect)) {
                AndroidView(factory = { previewView }, modifier = Modifier.fillMaxSize())
                Canvas(Modifier.fillMaxSize()) {
                    val q = quad ?: return@Canvas
                    val p = q.points.map { Offset((it.x * size.width).toFloat(), (it.y * size.height).toFloat()) }
                    val path = Path().apply { moveTo(p[0].x, p[0].y); lineTo(p[1].x, p[1].y); lineTo(p[2].x, p[2].y); lineTo(p[3].x, p[3].y); close() }
                    drawPath(path, accent.copy(alpha = 0.18f))
                    drawPath(path, accent, style = Stroke(width = 4.dp.toPx()))
                }
            }
            Text(
                stringResource(if (failed) Res.string.docscan_camera_error else if (quad == null) Res.string.docscan_hint_find else if (auto) Res.string.docscan_hint_hold else Res.string.docscan_hint_found),
                color = Color.White, modifier = Modifier.align(Alignment.BottomCenter).padding(12.dp).background(Color(0x99000000), MaterialTheme.shapes.small).padding(horizontal = 12.dp, vertical = 6.dp),
            )
        }
        Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
            OutlinedButton(onGallery) { Text(stringResource(Res.string.docscan_from_gallery)) }
            val label = stringResource(Res.string.docscan_shutter)
            Box(
                Modifier.size(76.dp).clip(CircleShape).border(4.dp, Color.White, CircleShape).padding(7.dp).clip(CircleShape)
                    .background(if (busy) Color.Gray else Color.White).semantics { contentDescription = label }
                    .clickable(enabled = !busy && !failed, onClickLabel = label) { shoot() },
            )
            Button(onDone, enabled = pageCount > 0) { Text(stringResource(Res.string.docscan_done)) }
        }
    }
}
