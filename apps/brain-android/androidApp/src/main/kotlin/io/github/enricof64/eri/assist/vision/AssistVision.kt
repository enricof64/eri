// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.vision

import android.content.Context
import android.graphics.Bitmap
import android.service.voice.VoiceInteractionSession
import android.util.Log
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.core.content.FileProvider
import io.github.enricof64.eri.shared.assist.vision.ExcludedAppsStore
import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageChoice
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.assist.vision.ImageStage
import io.github.enricof64.eri.shared.assist.vision.LookIntent
import io.github.enricof64.eri.shared.assist.vision.ScreenAccess
import io.github.enricof64.eri.shared.assist.vision.ScreenFacts
import io.github.enricof64.eri.shared.assist.vision.ScreenGate
import io.github.enricof64.eri.shared.assist.vision.ScreenText
import io.github.enricof64.eri.shared.assist.vision.TurnImageProvider
import io.github.enricof64.eri.shared.assist.vision.VisionInputs
import io.github.enricof64.eri.shared.assist.vision.VisionPolicy
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File

/** Dove dirlo all'utente se lo schermo non arriva (testo usato nella pillola e nel README). */
const val SCREEN_SETTINGS_HINT =
    "Per farmi vedere lo schermo: Impostazioni → App predefinite → Assistente digitale → attiva «Usa screenshot» e «Usa testo dello schermo»."

/**
 * Gli «occhi» dell'Assist (P3), uno per apertura della pillola:
 * - lo **schermo** dell'app sotto: testo da AssistStructure in `context.screen_text`
 *   a ogni turno, screenshot SOLO su richiesta («Guarda» o frase come «cosa vedi
 *   qui?»), mai per le app escluse o le finestre FLAG_SECURE;
 * - una **foto** scelta dall'utente (galleria o scatto), che parte col turno dopo;
 * - la **videochiamata a turni** ([CameraFrames]).
 *
 * La decisione di cosa allegare è [VisionPolicy] (shared, coi test); qui ci
 * sono solo i fatti Android e la codifica.
 */
class AssistVision(
    private val context: Context,
    private val excluded: ExcludedAppsStore,
    /** `VoiceInteractionSession.getUserDisabledShowContext()`: cosa l'utente ha spento nelle impostazioni. */
    private val userDisabled: () -> Int,
) : TurnImageProvider {

    // ── stato letto dalla pillola (Compose) ─────────────────────────────────
    var lookArmed by mutableStateOf(false)
        private set
    var pending by mutableStateOf<ImageAttachment?>(null)
        private set
    var pendingThumb by mutableStateOf<Bitmap?>(null)
        private set
    var cameraOn by mutableStateOf(false)
        private set
    var cameraFront by mutableStateOf(false)
        private set
    /** Una riga di spiegazione nella pillola (screenshot spento, app esclusa…). */
    var hint by mutableStateOf<String?>(null)
        private set

    // ── fatti consegnati dal sistema ────────────────────────────────────────
    @Volatile private var screenshot: Bitmap? = null
    @Volatile private var screenshotArrived = false
    @Volatile private var capture: ScreenCapture? = null
    @Volatile private var screenText: String? = null
    private val encodeLock = Mutex()
    private var screenJpeg: ImageAttachment? = null

    val camera: CameraFrames by lazy { CameraFrames(context) }

    fun onStructure(c: ScreenCapture?) {
        capture = c
        screenText = c?.let { cap ->
            val body = ScreenText.build(cap.nodes)
            listOfNotNull(cap.webDomain?.let { "[sito: $it]" }, body.ifBlank { null }).joinToString("\n").ifBlank { null }
        }
    }

    fun onScreenshot(b: Bitmap?) {
        screenshotArrived = true
        screenshot = b
        screenJpeg = null
    }

    val packageName: String? get() = capture?.packageName

    /**
     * Finestra protetta: struttura arrivata vuota, oppure lo screenshot è
     * arrivato nullo benché l'utente NON lo abbia spento (il sistema lo nega
     * per le finestre FLAG_SECURE).
     */
    private fun secure(): Boolean {
        val c = capture
        if (c?.secure == true) return true
        val shotDisabled = userDisabled() and VoiceInteractionSession.SHOW_WITH_SCREENSHOT != 0
        return screenshotArrived && screenshot == null && !shotDisabled && c != null
    }

    fun access(): ScreenAccess = ScreenGate.decide(ScreenFacts(capture?.packageName, secure()), excluded.patterns.value)

    /** Il testo dello schermo per il `context`, o null se non si può mandare. */
    fun screenTextForContext(): String? = if (access() == ScreenAccess.ALLOWED) screenText else null

    private fun screenAvailable() = access() == ScreenAccess.ALLOWED && screenshot != null

    /** Perché lo schermo non c'è, in una riga. */
    private fun unavailableReason(): String = when (access()) {
        ScreenAccess.EXCLUDED_APP -> "App esclusa (${capture?.packageName}): ERI non guarda il suo schermo. Si cambia in Profili → Privacy dello schermo."
        ScreenAccess.SECURE_WINDOW -> "Questa app protegge lo schermo: ERI non può guardarla."
        ScreenAccess.UNKNOWN_APP, ScreenAccess.ALLOWED -> SCREEN_SETTINGS_HINT
    }

    // ── azioni della pillola ────────────────────────────────────────────────

    /** Tasto «Guarda»: il prossimo turno porta lo screenshot. */
    fun toggleLook() {
        lookArmed = !lookArmed
        // Se lo screenshot non è ancora arrivato (arriva ~subito dopo l'apertura)
        // si resta armati: la verifica vera si rifà al momento del turno.
        val known = screenshotArrived || (capture != null && access() != ScreenAccess.ALLOWED)
        if (lookArmed && known && !screenAvailable()) {
            hint = unavailableReason()
            lookArmed = false
        } else {
            hint = null
        }
    }

    fun attach(img: ImageAttachment?) {
        pending = img
        pendingThumb = img?.let { runCatching { Jpeg.thumbnail(it, 240) }.getOrNull() }
    }

    fun startCamera() {
        cameraOn = true
        hint = null
    }

    fun stopCamera() {
        cameraOn = false
        camera.unbind()
    }

    fun flipCamera() {
        cameraFront = !cameraFront
    }

    fun showHint(text: String?) {
        hint = text
    }

    fun release() {
        runCatching { if (cameraOn) camera.release() }
        screenshot = null
    }

    // ── TurnImageProvider: chiamato dalla sessione voce, fuori dal main thread ──

    override suspend fun imageFor(stage: ImageStage, text: String?): ImageAttachment? {
        val inputs = VisionInputs(
            hasPending = pending != null,
            cameraOn = cameraOn,
            lookArmed = lookArmed,
            screenAvailable = screenAvailable(),
        )
        val choice = VisionPolicy.choose(stage, text, inputs)
        val askedLook = lookArmed || (stage != ImageStage.VOICE_END && LookIntent.matches(text))
        if (askedLook && choice == ImageChoice.NONE && !cameraOn) hint = unavailableReason()
        if (stage != ImageStage.TRANSCRIPT) lookArmed = false
        return when (choice) {
            ImageChoice.NONE -> null
            ImageChoice.PENDING -> pending.also { attach(null) }
            ImageChoice.CAMERA -> withContext(Dispatchers.Default) { camera.grab() }
            ImageChoice.SCREEN -> encodedScreen()
        }
    }

    private suspend fun encodedScreen(): ImageAttachment? = encodeLock.withLock {
        screenJpeg ?: withContext(Dispatchers.Default) {
            screenshot?.let { runCatching { Jpeg.encode(it, ImageSource.SCREEN) }.onFailure { e -> Log.w(TAG, "screenshot: ${e.message}") }.getOrNull() }
        }?.also { screenJpeg = it }
    }

    companion object {
        private const val TAG = "BrainVision"
    }
}

/**
 * Passaggio fra l'attività di supporto (galleria, scatto, permesso della
 * fotocamera) e la sessione dell'Assist, che non è un'Activity e non può
 * ricevere risultati da sola. Vale per il processo, non si salva.
 */
object AssistInbox {
    val image = MutableStateFlow<ImageAttachment?>(null)
    val openCamera = MutableStateFlow(false)
}

/** File temporanei delle foto scattate (cache dell'app, cancellati dopo la codifica). */
object PhotoFiles {
    fun newUri(context: Context): android.net.Uri {
        val dir = File(context.cacheDir, "photos").apply { mkdirs() }
        val f = File(dir, "scatto-${System.currentTimeMillis()}.jpg")
        return FileProvider.getUriForFile(context, "${context.packageName}.files", f)
    }

    /** Dopo la codifica l'originale (con il suo EXIF) non serve più. */
    fun clear(context: Context) {
        File(context.cacheDir, "photos").listFiles()?.forEach { it.delete() }
    }
}
