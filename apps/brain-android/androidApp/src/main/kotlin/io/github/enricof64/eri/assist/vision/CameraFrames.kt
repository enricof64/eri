// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.vision

import android.content.Context
import android.graphics.Bitmap
import android.os.SystemClock
import android.util.Log
import android.util.Size
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.ImageProxy
import androidx.camera.core.Preview
import androidx.camera.core.resolutionselector.ResolutionSelector
import androidx.camera.core.resolutionselector.ResolutionStrategy
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.core.content.ContextCompat
import androidx.lifecycle.LifecycleOwner
import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

/**
 * «Videochiamata a turni» (P3): anteprima piccola + l'ULTIMO fotogramma sempre
 * pronto. Non è un video: a ogni fine del parlato si prende il fotogramma più
 * recente e parte come `screenshot` con `source: camera`.
 *
 * Latenza: l'ImageAnalysis tiene solo l'ultimo fotogramma
 * (STRATEGY_KEEP_ONLY_LATEST, RGBA) e lo converte in Bitmap al massimo ogni
 * [FRAME_EVERY_MS]; a fine parlato resta solo la codifica JPEG, fuori dal main
 * thread (~20-40 ms a 896 px, da misurare sul telefono di prova).
 */
class CameraFrames(private val context: Context) {

    private val executor: ExecutorService = Executors.newSingleThreadExecutor { r -> Thread(r, "brain-camera") }
    private var provider: ProcessCameraProvider? = null

    @Volatile private var latest: Bitmap? = null
    @Volatile private var latestRotation = 0
    @Volatile private var lastFrameAt = 0L

    var front: Boolean = false
        private set

    /** Collega anteprima e analisi alla [owner] (la sessione dell'Assist è un LifecycleOwner). */
    fun bind(owner: LifecycleOwner, surface: Preview.SurfaceProvider, useFront: Boolean = front, onError: (String) -> Unit = {}) {
        front = useFront
        val future = ProcessCameraProvider.getInstance(context)
        future.addListener({
            try {
                val p = future.get().also { provider = it }
                val preview = Preview.Builder().build().also { it.setSurfaceProvider(surface) }
                val analysis = ImageAnalysis.Builder()
                    .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                    .setOutputImageFormat(ImageAnalysis.OUTPUT_IMAGE_FORMAT_RGBA_8888)
                    .setResolutionSelector(
                        ResolutionSelector.Builder()
                            .setResolutionStrategy(
                                ResolutionStrategy(Size(1280, 960), ResolutionStrategy.FALLBACK_RULE_CLOSEST_LOWER_THEN_HIGHER),
                            )
                            .build(),
                    )
                    .build()
                    .also { it.setAnalyzer(executor, ::onFrame) }
                val selector = if (front) CameraSelector.DEFAULT_FRONT_CAMERA else CameraSelector.DEFAULT_BACK_CAMERA
                p.unbindAll()
                p.bindToLifecycle(owner, selector, preview, analysis)
            } catch (e: Exception) {
                Log.w(TAG, "fotocamera non avviata: ${e.message}")
                onError(e.message ?: "fotocamera non disponibile")
            }
        }, ContextCompat.getMainExecutor(context))
    }

    private fun onFrame(image: ImageProxy) {
        image.use {
            val now = SystemClock.elapsedRealtime()
            if (now - lastFrameAt < FRAME_EVERY_MS && latest != null) return
            lastFrameAt = now
            latestRotation = it.imageInfo.rotationDegrees
            latest = it.toBitmap()
        }
    }

    /** L'ultimo fotogramma, ruotato e codificato. Bloccante: fuori dal main thread. */
    fun grab(): ImageAttachment? {
        val b = latest ?: return null
        return Jpeg.encode(b, ImageSource.CAMERA, rotationDegrees = latestRotation)
    }

    fun unbind() {
        runCatching { provider?.unbindAll() }
        latest = null
    }

    fun release() {
        unbind()
        executor.shutdown()
    }

    companion object {
        private const val TAG = "BrainCamera"
        private const val FRAME_EVERY_MS = 150L
    }
}
