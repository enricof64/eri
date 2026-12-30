// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import android.content.Context
import android.content.ContextWrapper
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.util.Size
import androidx.activity.ComponentActivity
import androidx.camera.core.Camera
import androidx.camera.core.CameraFilter
import androidx.camera.core.CameraSelector
import androidx.camera.core.FocusMeteringAction
import androidx.camera.core.SurfaceOrientedMeteringPointFactory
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
import androidx.compose.foundation.gestures.detectTapGestures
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
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.docscan_auto
import io.github.enricof64.eri.filesui.resources.docscan_blurred
import io.github.enricof64.eri.filesui.resources.docscan_torch
import io.github.enricof64.eri.filesui.resources.docscan_camera_error
import io.github.enricof64.eri.filesui.resources.docscan_close
import io.github.enricof64.eri.filesui.resources.docscan_done
import io.github.enricof64.eri.filesui.resources.docscan_from_gallery
import io.github.enricof64.eri.filesui.resources.docscan_hint_find
import io.github.enricof64.eri.filesui.resources.docscan_hint_corners
import io.github.enricof64.eri.filesui.resources.docscan_hint_hold
import io.github.enricof64.eri.filesui.resources.docscan_hint_light
import io.github.enricof64.eri.filesui.resources.docscan_hint_steady
import io.github.enricof64.eri.filesui.resources.docscan_hint_found
import io.github.enricof64.eri.filesui.resources.docscan_pages_count
import io.github.enricof64.eri.filesui.resources.docscan_shutter
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.scanengine.LensPicker
import io.github.enricof64.eri.scanengine.Sharpness
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.Executors

/** At most one analysed frame every this many milliseconds: the detector is slower than the camera, and the phone should not run hot. */
private const val ANALYSIS_INTERVAL_MS = 160L

/** An analysis frame (RGBA) as an upright bitmap. */
private fun androidx.camera.core.ImageProxy.toUprightBitmap(): android.graphics.Bitmap {
    val b = toBitmap()
    val r = imageInfo.rotationDegrees
    if (r == 0) return b
    val out = android.graphics.Bitmap.createBitmap(b, 0, 0, b.width, b.height, android.graphics.Matrix().apply { postRotate(r.toFloat()) }, true)
    if (out !== b) b.recycle()
    return out
}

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
    /** The photo, and the outline of the sheet the live preview had when the shutter fired (fractions of the frame; null if none). */
    onCaptured: (File, Quad?) -> Unit,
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
    var torch by rememberSaveable { mutableStateOf(false) }
    var hasTorch by remember { mutableStateOf(false) }
    var blurredNote by remember { mutableStateOf(false) }
    var dark by remember { mutableStateOf(false) }
    var hintShown by remember { mutableStateOf(ScanHint.FIND) }
    val debouncer = remember { HintDebouncer() }
    var busy by remember { mutableStateOf(false) }
    var failed by remember { mutableStateOf(false) }
    var camera by remember { mutableStateOf<Camera?>(null) }
    val autoNow by rememberUpdatedState(auto)
    val onCapturedNow by rememberUpdatedState(onCaptured)
    val newFileNow by rememberUpdatedState(newFile)
    val scope = rememberCoroutineScope()
    val main = remember { Handler(Looper.getMainLooper()) }
    val mainExecutor = remember { ContextCompat.getMainExecutor(context) }
    val analysisExecutor = remember { Executors.newSingleThreadExecutor() }
    val gate = remember { BlurGate(Sharpness.BLUR_THRESHOLD) }
    var liveAtShot by remember { mutableStateOf<Quad?>(null) }

    /** Meters focus and exposure on [x],[y] (0..1 of the sheet frame) and holds them for a moment: the shot that follows is sharp and evenly lit. */
    suspend fun lockFocus(x: Float, y: Float) {
        val cam = camera ?: return
        try {
            val factory = SurfaceOrientedMeteringPointFactory(1f, 1f)
            val action = FocusMeteringAction.Builder(factory.createPoint(x, y), FocusMeteringAction.FLAG_AF or FocusMeteringAction.FLAG_AE)
                .setAutoCancelDuration(2, java.util.concurrent.TimeUnit.SECONDS).build()
            cam.cameraControl.startFocusAndMetering(action)
            delay(450)
        } catch (_: Throwable) {
            // no focus control on this camera: shoot anyway
        }
    }

    fun takeOne() {
        val f = newFileNow()
        imageCapture.takePicture(ImageCapture.OutputFileOptions.Builder(f).build(), mainExecutor, object : ImageCapture.OnImageSavedCallback {
            override fun onImageSaved(r: ImageCapture.OutputFileResults) {
                scope.launch {
                    val variance = withContext(Dispatchers.Default) {
                        val b = ScanBitmaps.loadUpright(f.absolutePath, 0, Sharpness.ANALYSIS_MAX_DIM)
                        if (b == null) Float.MAX_VALUE else try { Sharpness.laplaceVariance(b) } finally { b.recycle() }
                    }
                    when (val v = gate.offer(f, variance)) {
                        is BlurGate.Verdict.Retake -> { lockFocus(0.5f, 0.5f); takeOne() }
                        is BlurGate.Verdict.Keep -> { busy = false; blurredNote = v.blurred; onCapturedNow(v.file, liveAtShot) }
                    }
                }
            }
            override fun onError(e: ImageCaptureException) {
                f.delete()
                val kept = gate.giveUp()
                busy = false
                if (kept != null) { blurredNote = true; onCapturedNow(kept, liveAtShot) } else failed = true
            }
        })
    }

    fun shoot() {
        if (busy) return
        busy = true
        blurredNote = false
        liveAtShot = quad
        scope.launch { lockFocus(0.5f, 0.5f); takeOne() }
    }
    val shootNow by rememberUpdatedState(::shoot)

    LaunchedEffect(owner) {
        val o = owner ?: run { failed = true; return@LaunchedEffect }
        try {
            val provider = ProcessCameraProvider.awaitInstance(context)
            val sel = ResolutionSelector.Builder().setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY).build()
            val preview = Preview.Builder().setResolutionSelector(sel).build().also { it.surfaceProvider = previewView.surfaceProvider }
            // Live frames arrive as RGBA: the OpenCV detector reads colour (paper against table is a colour cue as much as an edge).
            val analysis = ImageAnalysis.Builder()
                .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                .setResolutionSelector(ResolutionSelector.Builder().setAspectRatioStrategy(AspectRatioStrategy.RATIO_4_3_FALLBACK_AUTO_STRATEGY)
                    .setResolutionStrategy(ResolutionStrategy(Size(1280, 960), ResolutionStrategy.FALLBACK_RULE_CLOSEST_HIGHER_THEN_LOWER)).build())
                .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST).build()
            val tracker = StabilityTracker()
            var misses = 0
            var quietUntil = 0L
            var lastFrameAt = 0L
            analysis.setAnalyzer(analysisExecutor) { img ->
                try {
                    val now = SystemClock.elapsedRealtime()
                    if (now - lastFrameAt < ANALYSIS_INTERVAL_MS) return@setAnalyzer
                    lastFrameAt = now
                    val frame = img.toUprightBitmap()
                    val found = try {
                        dark = ScanGuidance.tooDark(ScanGuidance.meanLuma(frame.width, frame.height) { x, y -> frame.getPixel(x, y) }, dark)
                        ScanEngine.detectLive(frame)
                    } finally { frame.recycle() }
                    val prev = quad
                    val shift = if (prev != null && found != null) prev.maxShift(found) else 0.0
                    val shown = when {
                        found != null -> { misses = 0; if (prev != null && prev.maxShift(found) < 0.15) prev.lerp(found, 0.5) else found }
                        misses++ < 3 -> prev
                        else -> null
                    }
                    quad = shown
                    hintShown = debouncer.update(ScanGuidance.hint(dark, shown, shift, autoNow))
                    val upright = if (img.imageInfo.rotationDegrees % 180 == 0) img.width.toFloat() / img.height else img.height.toFloat() / img.width
                    aspect = upright
                    val t = SystemClock.elapsedRealtime()
                    if (t >= quietUntil && tracker.update(shown, t) && autoNow) { quietUntil = t + 2500; main.post { shootNow() } }
                } catch (_: Throwable) {
                    // one bad frame must not stop the preview
                } finally { img.close() }
            }
            // The back lens with the biggest still, not whatever the platform picks first (CameraManager reads are binder calls: off the main thread).
            val lens = withContext(Dispatchers.IO) { LensPicker.pickBackLens(LensPicker.backLensCandidates(context)) }
            val selector = if (lens != null) CameraSelector.Builder()
                .addCameraFilter(CameraFilter { infos -> infos.filter { it.cameraIdentifier?.cameraIds?.contains(lens.id) == true } }).build()
            else CameraSelector.DEFAULT_BACK_CAMERA
            provider.unbindAll()
            val cam = provider.bindToLifecycle(o, selector, preview, imageCapture, analysis)
            camera = cam
            hasTorch = cam.cameraInfo.hasFlashUnit()
        } catch (e: Exception) {
            failed = true
        }
    }
    LaunchedEffect(camera, torch) { runCatching { camera?.cameraControl?.enableTorch(torch) } }
    DisposableEffect(Unit) {
        onDispose {
            runCatching { camera?.cameraControl?.enableTorch(false) }
            runCatching { ProcessCameraProvider.getInstance(context).get().unbindAll() }
            analysisExecutor.shutdown()
        }
    }

    val accent = MaterialTheme.colorScheme.primary
    Column(Modifier.fillMaxSize().background(Color.Black)) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
            TextButton(onClose) { Text(stringResource(Res.string.docscan_close), color = Color.White) }
            Text(stringResource(Res.string.docscan_pages_count, pageCount), color = Color.White)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (hasTorch) FilterChip(selected = torch, onClick = { torch = !torch }, label = { Text(stringResource(Res.string.docscan_torch)) })
                FilterChip(selected = auto, onClick = { auto = !auto }, label = { Text(stringResource(Res.string.docscan_auto)) })
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth(), contentAlignment = Alignment.Center) {
            Box(Modifier.aspectRatio(aspect).pointerInput(camera) {
                detectTapGestures { p -> scope.launch { lockFocus((p.x / size.width).coerceIn(0f, 1f), (p.y / size.height).coerceIn(0f, 1f)) } }
            }) {
                AndroidView(factory = { previewView }, modifier = Modifier.fillMaxSize())
                Canvas(Modifier.fillMaxSize()) {
                    val q = quad ?: return@Canvas
                    val p = q.points.map { Offset((it.x * size.width).toFloat(), (it.y * size.height).toFloat()) }
                    val path = Path().apply { moveTo(p[0].x, p[0].y); lineTo(p[1].x, p[1].y); lineTo(p[2].x, p[2].y); lineTo(p[3].x, p[3].y); close() }
                    drawPath(path, accent.copy(alpha = 0.18f))
                    drawPath(path, accent, style = Stroke(width = 4.dp.toPx()))
                }
            }
            val hint = when (hintShown) {
                ScanHint.MORE_LIGHT -> Res.string.docscan_hint_light
                ScanHint.FIND -> Res.string.docscan_hint_find
                ScanHint.SHOW_CORNERS -> Res.string.docscan_hint_corners
                ScanHint.HOLD_STEADY -> Res.string.docscan_hint_steady
                ScanHint.HOLD_STILL_AUTO -> Res.string.docscan_hint_hold
                ScanHint.FOUND -> Res.string.docscan_hint_found
            }
            // A live region: a screen reader reads the line out each time it changes, so a person who cannot see the preview is guided too.
            Text(
                stringResource(if (failed) Res.string.docscan_camera_error else if (blurredNote) Res.string.docscan_blurred else hint),
                color = Color.White,
                modifier = Modifier.align(Alignment.BottomCenter).padding(12.dp).background(Color(0xCC000000), MaterialTheme.shapes.small).padding(horizontal = 12.dp, vertical = 6.dp)
                    .semantics { liveRegion = LiveRegionMode.Polite },
            )
        }
        Row(Modifier.fillMaxWidth().padding(12.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
            OutlinedButton(onGallery) { Text(stringResource(Res.string.docscan_from_gallery)) }
            val label = stringResource(Res.string.docscan_shutter)
            Box(
                Modifier.size(76.dp).clip(CircleShape).border(4.dp, Color.White, CircleShape).padding(7.dp).clip(CircleShape)
                    .background(if (busy) Color.Gray else Color.White).semantics { contentDescription = label; role = Role.Button }
                    .clickable(enabled = !busy && !failed, onClickLabel = label) { shoot() },
            )
            Button(onDone, enabled = pageCount > 0) { Text(stringResource(Res.string.docscan_done)) }
        }
    }
}
