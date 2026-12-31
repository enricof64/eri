// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.hardware.display.DisplayManager
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.SystemClock
import android.view.Display
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.drawable.ColorDrawable
import android.os.Bundle
import android.service.voice.VoiceInteractionSession
import android.util.Log
import android.view.View
import android.view.WindowManager
import android.widget.FrameLayout
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.remember
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.ViewCompositionStrategy
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.ViewModelStore
import androidx.lifecycle.ViewModelStoreOwner
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.lifecycle.setViewTreeViewModelStoreOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import io.github.enricof64.eri.assist.vision.AssistInbox
import io.github.enricof64.eri.assist.vision.AssistVision
import io.github.enricof64.eri.assist.vision.ScreenStructure
import io.github.enricof64.eri.assist.voice.VoiceController
import io.github.enricof64.eri.device.DevicePermissions
import io.github.enricof64.eri.device.DeviceUiHooks
import io.github.enricof64.eri.device.LocalDeviceUiHooks
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.AssistActivity
import io.github.enricof64.eri.shared.assist.AssistEndReason
import io.github.enricof64.eri.shared.assist.AssistHidePolicy
import io.github.enricof64.eri.shared.assist.HideFacts
import io.github.enricof64.eri.shared.assist.HideFollowUp
import io.github.enricof64.eri.shared.assist.AssistSessionGuard
import io.github.enricof64.eri.shared.assist.PillDiagnosis
import io.github.enricof64.eri.shared.assist.PillFacts
import io.github.enricof64.eri.shared.assist.OutsideTapPolicy
import io.github.enricof64.eri.shared.assist.PillLayout
import io.github.enricof64.eri.shared.assist.WindowFrame
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.model.AssistMode
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import java.lang.ref.WeakReference
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.runtime.collectAsState
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.ui.theme.ThemeSettings

/**
 * La sessione dell'Assist: la pillola che sale SOPRA l'app corrente quando si
 * tiene premuto il tasto laterale, col bagliore sui bordi e la voce in tempo
 * reale sul WebSocket (P1).
 *
 * Una VoiceInteractionSession non è un'Activity, quindi Compose non trova da
 * solo Lifecycle, SavedState e ViewModelStore: la sessione li fornisce lei e li
 * aggancia alla decorView della sua finestra (il Recomposer li cerca dalla
 * radice della gerarchia, non dalla ComposeView).
 *
 * Ciclo: onShow → nuovo [VoiceController] (apre subito il WebSocket: il server
 * fa il prewarm del prompt mentre l'utente comincia a parlare) → onHide → chiude
 * microfono, audio e WebSocket.
 *
 * La sessione si chiude SEMPRE da sola quando non può più essere usata (telefono di prova,
 * 07/10: una sessione rimasta appesa e invisibile bloccava il tasto laterale
 * fino a un `am force-stop`): schermo spento, display spento (pieghevole chiuso),
 * schermata di blocco, finestra invisibile per qualche secondo, inattività,
 * eccezioni. Ogni passaggio scrive una riga `BrainAssist` col motivo.
 *
 * Telefono bloccato (telefono di prova, 07/10): la finestra di una VoiceInteractionSession
 * NON si disegna sopra la schermata di blocco — il sistema la nasconde dopo
 * ~800 ms senza che abbia mai avuto un display. Quindi da bloccato la sessione
 * non prova nemmeno a mostrarsi (setUiEnabled(false) in onPrepareShow), apre il
 * pannello minimo sopra il blocco ([AssistLockActivity]: ora, data, meteo,
 * timer, sveglia; tutto il resto chiede lo sblocco) e si chiude con finish().
 *
 * Sessione appesa: una sessione nascosta prima di disegnarsi viene SEMPRE chiusa
 * con finish() ([AssistHidePolicy]); a ogni apertura una sessione precedente
 * ancora agganciata viene chiusa prima di tutto: una sola finestra alla volta.
 */
class BrainAssistSession(context: Context) :
    VoiceInteractionSession(context), LifecycleOwner, SavedStateRegistryOwner, ViewModelStoreOwner {

    private val lifecycleRegistry = LifecycleRegistry(this)
    private val savedStateController = SavedStateRegistryController.create(this)
    private val store = ViewModelStore()

    override val lifecycle: Lifecycle get() = lifecycleRegistry
    override val savedStateRegistry: SavedStateRegistry get() = savedStateController.savedStateRegistry
    override val viewModelStore: ViewModelStore get() = store

    private var controller by mutableStateOf<VoiceController?>(null)
    private var screenshot by mutableStateOf<ImageBitmap?>(null)
    /** Contatore delle aperture: la pillola riparte da zero a ogni onShow. */
    private var showId by mutableIntStateOf(0)
    @Volatile private var foregroundPackage: String? = null
    /** Real window size + insets (null until the first layout with insets). */
    private var frame by mutableStateOf<WindowFrame?>(null)
    /** The pill may be composed: the window has a size and insets were dispatched. */
    private var layoutReady by mutableStateOf(false)
    private var contentRoot: View? = null
    /** The pill's ComposeView and the recomposer the session owns for it. */
    private var composeView: ComposeView? = null
    private var composeHost: SessionRecomposer? = null
    /** The show whose ComposeView was already recreated once (self-heal). */
    private var healedShowId = 0
    private var lastInsets: WindowInsetsCompat? = null
    /** P3: schermo, foto e fotocamera di questa apertura dell'Assist. */
    private var vision by mutableStateOf<AssistVision?>(null)

    // ── Guardia del ciclo di vita (vedi AssistSessionGuard) ─────────────────
    private val handler = Handler(Looper.getMainLooper())
    private val guard = AssistSessionGuard()
    private var showScope: CoroutineScope? = null
    private var screenReceiver: BroadcastReceiver? = null
    private var displayListener: DisplayManager.DisplayListener? = null
    /** Motivo della chiusura chiesta da noi (null = l'ha chiusa il sistema). */
    private var endingReason: AssistEndReason? = null
    private var shownAt = 0L
    /** SPEC §189.30: the tool profile this opening was asked with (ERI Phone), until hidden. */
    @Volatile private var pillProfile: PillRequest.Active? = null
    private var contentViewCreated = false
    private var composedShowId = 0
    private var renderedShowId = 0
    /** Lo show di cui la pillola è già stata giudicata (mostrata o motivo loggato). */
    private var pillJudgedShowId = 0
    @Volatile private var destroyed = false
    /** Questo show è partito col telefono bloccato (deciso in onPrepareShow). */
    private var lockedShow = false
    private var finishRequested = false

    private fun log(msg: String) = Log.i(BrainVoiceInteractionService.TAG, msg)

    private fun ensureVision(): AssistVision =
        vision ?: AssistVision(context, context.container.excludedApps) { userDisabledShowContext }.also { vision = it }

    override fun onCreate() {
        super.onCreate()
        closeStaleSession("onCreate")
        live = WeakReference(this)
        log("sessione: creata")
        savedStateController.performRestore(null)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_CREATE)
        // Finestra a tutto schermo e trasparente: il bagliore deve arrivare fino
        // agli angoli arrotondati, sotto barra di stato e di navigazione.
        window.window?.let { w ->
            WindowCompat.setDecorFitsSystemWindows(w, false)
            w.setBackgroundDrawable(ColorDrawable(Color.TRANSPARENT))
            w.clearFlags(WindowManager.LayoutParams.FLAG_DIM_BEHIND)
            // Mentre l'Assist è aperto (si parla senza toccare) lo schermo resta acceso.
            w.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            w.attributes = w.attributes.apply {
                layoutInDisplayCutoutMode = WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS
            }
            @Suppress("DEPRECATION")
            w.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE)
        }
    }

    override fun onCreateContentView(): View = try {
        createContent().also { contentViewCreated = true; log("sessione: vista del pannello creata") } // i18n-ok: diagnostic log text, not shown to the user
    } catch (e: Exception) {
        Log.e(BrainVoiceInteractionService.TAG, "sessione: onCreateContentView fallito", e)
        handler.post { endSession(AssistEndReason.ERROR, "onCreateContentView: ${e.message}") }
        View(context)
    }

    private fun createContent(): View {
        window.window?.decorView?.let { attachOwners(it) }
        val compose = newComposeView()
        // The wrapper observes the real window size and the dispatched insets, and
        // gates the pill on them (foldable cover screen: the first layout had a 0x0
        // window and no insets). The listener returns the insets untouched, so
        // Compose's WindowInsets inside still receive them.
        return FrameLayout(context).apply {
            attachOwners(this)
            addView(compose, FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
            ViewCompat.setOnApplyWindowInsetsListener(this) { _, insets ->
                lastInsets = insets
                updateFrame("insets")
                insets
            }
            addOnLayoutChangeListener { _, l, t, r, b, ol, ot, or, ob ->
                if (r - l != or - ol || b - t != ob - ot) updateFrame("layout")
            }
            contentRoot = this
        }
    }

    /**
     * The pill's ComposeView, with its own [SessionRecomposer] (frame clock that
     * survives Samsung's background Choreographer block, never paused by the
     * lifecycle): see [FallbackFrameClock] for the 13/10 case.
     */
    private fun newComposeView(): ComposeView {
        composeHost?.cancel()
        val host = SessionRecomposer { blocked ->
            if (blocked) Log.w(BrainVoiceInteractionService.TAG, "show#$showId frame clock: vsync bloccato (Choreographer in background), frame a timer")
            else log("show#$showId frame clock: vsync tornato") // i18n-ok: diagnostic log text, not shown to the user
        }.also { composeHost = it }
        return ComposeView(context).apply {
            attachOwners(this)
            setParentCompositionContext(host.recomposer)
            setViewCompositionStrategy(ViewCompositionStrategy.DisposeOnDetachedFromWindow)
            composeView = this
            setContent {
                // redesign v1: the pill follows the app's theme (system / light / dark)
                val themeMode by remember { ThemeSettings.mode(context) }.collectAsState()
                BrainTheme(themeMode ?: ThemeMode.SYSTEM) {
                    val v = vision
                    // The session's context follows the SYSTEM language: strings follow the app's (AppLocales);
                    // icons get the pill text's colour instead of the default black.
                    val base = LocalContext.current
                    val config = LocalConfiguration.current
                    val localized = remember(base, config) { AppLocales.wrap(base) }
                    controller?.let { c ->
                        // P2: permessi degli strumenti chiesti con startAssistantActivity, modifiche alla scheda → sessione.
                        CompositionLocalProvider(
                            LocalDeviceUiHooks provides DeviceUiHooks(::requestDevicePermission, c.session::editPendingAction),
                            LocalContext provides localized,
                            LocalContentColor provides MaterialTheme.colorScheme.onSurface,
                        ) {
                            if (v != null) {
                                // Risultati dell'attività di supporto (galleria, scatto, permesso fotocamera).
                                LaunchedEffect(v) {
                                    AssistInbox.image.collect { img -> if (img != null) { v.attach(img); AssistInbox.image.value = null } }
                                }
                                LaunchedEffect(v) {
                                    AssistInbox.openCamera.collect { open -> if (open) { v.startCamera(); AssistInbox.openCamera.value = false } }
                                }
                            }
                            AssistOverlayPanel(
                                controller = c,
                                screenshot = screenshot,
                                onClose = { endSession(AssistEndReason.CLOSE_BUTTON) },
                                onOutsideTap = ::onOutsideTap,
                                frame = frame,
                                layoutReady = layoutReady,
                                onRequestMic = ::requestMic,
                                vision = v,
                                onMedia = ::openMedia,
                                showId = showId,
                                onActivity = { guard.onActivity(SystemClock.elapsedRealtime()) },
                                onComposed = { id -> composedShowId = id },
                                onPillResult = ::onPillResult,
                                onContinueInChat = ::continueInChat,
                            )
                        }
                    }
                }
            }
        }
    }

    /**
     * Self-heal: the window is visible and laid out but this show's composition
     * has not started after [PILL_HEAL_MS] → the ComposeView (and its recomposer)
     * is recreated ONCE per show; attaching it composes synchronously with the
     * current state, so the pill appears even if the old composition was stuck.
     */
    private fun healComposition(id: Int) {
        if (id != showId || endingReason != null || destroyed || composedShowId == id || healedShowId == id) return
        val root = contentRoot as? FrameLayout ?: return
        if (!layoutReady || controller == null || !windowVisible()) return
        healedShowId = id
        val since = SystemClock.elapsedRealtime() - shownAt
        Log.w(
            BrainVoiceInteractionService.TAG,
            "show#$id composizione non partita dopo ${since}ms → ricreo la ComposeView " + // i18n-ok: diagnostic log text, not shown to the user
                "(lifecycle=${lifecycle.currentState} frame a timer=${composeHost?.clock?.timerFrames} " +
                "recomposer=${composeHost?.recomposer?.currentState?.value})",
        )
        runCatching {
            // old view out first (its composition is disposed), then its recomposer, then the new one in
            val oldHost = composeHost
            composeHost = null
            composeView?.let { root.removeView(it) }
            oldHost?.cancel()
            root.addView(newComposeView(), FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT))
        }.onFailure { Log.e(BrainVoiceInteractionService.TAG, "show#$id ricreazione della ComposeView fallita", it) }
    }

    /** Re-reads size + insets of the content root; flips [layoutReady] when they are real. */
    private fun updateFrame(why: String) {
        val v = contentRoot ?: return
        val ins = lastInsets ?: ViewCompat.getRootWindowInsets(v)
        fun bottom(type: Int) = ins?.getInsets(type)?.bottom ?: 0
        val f = WindowFrame(
            width = v.width,
            height = v.height,
            navBottom = bottom(WindowInsetsCompat.Type.navigationBars()),
            imeBottom = bottom(WindowInsetsCompat.Type.ime()),
            tappableBottom = bottom(WindowInsetsCompat.Type.tappableElement()),
            gesturesBottom = bottom(WindowInsetsCompat.Type.mandatorySystemGestures()),
            statusTop = ins?.getInsets(WindowInsetsCompat.Type.statusBars())?.top ?: 0,
            insetsDispatched = ins != null,
        )
        if (f != frame) frame = f
        if (!layoutReady && guard.shown && PillLayout.ready(f, SystemClock.elapsedRealtime() - shownAt)) {
            layoutReady = true
            log("show#$showId layout pronto ($why) dopo ${SystemClock.elapsedRealtime() - shownAt}ms: ${f.describe()}") // i18n-ok: diagnostic log text, not shown to the user
        }
    }

    /** Tap outside the pill: closes only once the pill is on screen ([OutsideTapPolicy]). */
    private fun onOutsideTap(pillVisible: Boolean) {
        val since = SystemClock.elapsedRealtime() - shownAt
        if (OutsideTapPolicy.accept(since, pillVisible)) {
            controller?.session?.let { s -> if (s.state.value.pendingAction != null) s.resolveConfirmation(false) }
            endSession(AssistEndReason.TOUCH_OUTSIDE, "dopo ${since}ms")
        } else {
            log("show#$showId touch_fuori ignorato: dopo ${since}ms pillola visibile=$pillVisible") // i18n-ok: diagnostic log text, not shown to the user
        }
    }

    override fun onBackPressed() {
        endSession(AssistEndReason.BACK)
    }

    private fun attachOwners(v: View) {
        v.setViewTreeLifecycleOwner(this)
        v.setViewTreeSavedStateRegistryOwner(this)
        v.setViewTreeViewModelStoreOwner(this)
    }

    /**
     * Una sessione precedente non è mai arrivata a onDestroy: la si libera ora,
     * altrimenti resta una finestra fantasma (invisibile, agganciata) che tiene
     * microfono e WebSocket e fa rifiutare al sistema gli show successivi
     * (`setSessionWindowVisible does not match active session`).
     */
    private fun closeStaleSession(where: String) {
        val old = live.get()?.takeIf { it !== this && !it.destroyed } ?: return
        Log.w(BrainVoiceInteractionService.TAG, "sessione ($where): la precedente (show#${old.showId}) è ancora agganciata → finish()")
        old.releaseAll("sostituita da una sessione nuova") // i18n-ok: diagnostic log text, not shown to the user
        old.finishRequested = true
        runCatching { old.finish() }.onFailure { Log.w(BrainVoiceInteractionService.TAG, "finish() della precedente fallito: ${it.message}") }
    }

    private fun keyguardLocked(): Boolean {
        val km = context.getSystemService(KeyguardManager::class.java) ?: return false
        return km.isKeyguardLocked || km.isDeviceLocked
    }

    /**
     * Prima di qualsiasi UI: col telefono bloccato la finestra della sessione non
     * va nemmeno creata (non si disegnerebbe e resterebbe appesa), si passa al
     * pannello sopra il blocco in onShow.
     */
    override fun onPrepareShow(args: Bundle?, showFlags: Int) {
        super.onPrepareShow(args, showFlags)
        closeStaleSession("onPrepareShow")
        finishRequested = false
        lockedShow = keyguardLocked()
        runCatching { setUiEnabled(!lockedShow) }
        log("prepara show#${showId + 1}: bloccato=$lockedShow ui=${!lockedShow} flags=$showFlags") // i18n-ok: diagnostic log text, not shown to the user
    }

    override fun onShow(args: Bundle?, showFlags: Int) {
        super.onShow(args, showFlags)
        io.github.enricof64.eri.push.BrainFocus.pillShown(true)
        if (guard.shown && endingReason == null && controller != null && !lockedShow) {
            // A second side-key press while the Assist is open: it must keep the
            // panel open, never close it nor restart it.
            log("show#$showId tasto_ripetuto: già aperta, resta aperta (layout pronto=$layoutReady)") // i18n-ok: diagnostic log text, not shown to the user
            guard.onActivity(SystemClock.elapsedRealtime())
            updateFrame("tasto_ripetuto")
            return
        }
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_START)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_RESUME)
        showId++
        endingReason = null
        shownAt = SystemClock.elapsedRealtime()
        layoutReady = false
        try {
            show(showFlags)
        } catch (e: Exception) {
            Log.e(BrainVoiceInteractionService.TAG, "show#$showId: errore in apertura", e)
            endSession(AssistEndReason.ERROR, "onShow: ${e.message}")
        }
    }

    private fun show(showFlags: Int) {
        window.window?.let { w ->
            val d = w.decorView
            log(
                "show#$showId flags=$showFlags finestra=${d.width}x${d.height} display=${d.display?.displayId} " + // i18n-ok: diagnostic log text, not shown to the user
                    "rotazione=${d.display?.rotation} controller=${if (controller != null) "riusato" else "nuovo"}",
            )
        }
        val pm = context.getSystemService(PowerManager::class.java)
        if (pm != null && !pm.isInteractive) {
            endSession(AssistEndReason.SCREEN_OFF, "schermo già spento all'apertura") // i18n-ok: diagnostic log text, not shown to the user
            return
        }
        if (lockedShow || keyguardLocked()) {
            openLockPanel("show#$showId")
            endSession(AssistEndReason.LOCKED)
            return
        }
        pillProfile = PillRequest.take(SystemClock.elapsedRealtime())
        pillProfile?.let { log("show#$showId profilo ${it.profile} (numero=${it.number != null})") } // i18n-ok: diagnostic log text, not shown to the user
        // Una sessione aperta per riprendere una domanda fatta sopra il blocco.
        val pending = BrainVoiceInteractionService.takePendingQuestion()
        watch()
        val v = ensureVision()
        val c = controller ?: VoiceController(
            context, AssistMode.OVERLAY,
            foregroundApp = { foregroundPackage },
            screenText = { v.screenTextForContext() },
            images = v,
            pill = { pillProfile },
        ).also { controller = it }
        c.refreshPermission()
        if (pending != null) {
            log("show#$showId riprendo la domanda fatta col telefono bloccato (${pending.length} caratteri)") // i18n-ok: diagnostic log text, not shown to the user
            c.start(listen = false)
            c.session.sendText(pending)
        } else {
            c.start()
        }
        followActivity(c)
        // A reused window may already be laid out (no new callbacks): check now,
        // then once per frame for a moment, then at the zero-insets deadline.
        updateFrame("show")
        contentRoot?.post { updateFrame("frame") }
        handler.postDelayed({ updateFrame("attesa insets") }, PillLayout.ZERO_INSETS_WAIT_MS + 50) // i18n-ok: diagnostic log text, not shown to the user
        // Il modello locale (se acceso e scaricato) si tiene caldo: serve subito se il server non risponde.
        runCatching { context.container.localModels.keepWarm("assist show#$showId") } // i18n-ok: diagnostic log text, not shown to the user
        val id = showId
        handler.postDelayed({ healComposition(id) }, PILL_HEAL_MS)
        handler.postDelayed({ judgePill(id, hidden = false) }, PILL_CHECK_MS)
    }

    /**
     * Telefono bloccato: il pannello minimo sopra il blocco ([AssistLockActivity]).
     * Prima con startAssistantActivity (vale solo mentre la sessione è attiva),
     * poi come attività normale (il servizio dell'assistente attivo può farlo).
     */
    private fun openLockPanel(why: String) {
        val intent = AssistLockActivity.intent(context, why)
        val viaSession = runCatching { startAssistantActivity(intent) }
        if (viaSession.isSuccess) {
            log("$why: pannello sopra il blocco aperto (startAssistantActivity)") // i18n-ok: diagnostic log text, not shown to the user
            return
        }
        Log.w(BrainVoiceInteractionService.TAG, "$why: startAssistantActivity fallito (${viaSession.exceptionOrNull()?.message}), provo startActivity")
        runCatching { context.startActivity(intent) }
            .onSuccess { log("$why: pannello sopra il blocco aperto (startActivity)") } // i18n-ok: diagnostic log text, not shown to the user
            .onFailure { Log.w(BrainVoiceInteractionService.TAG, "$why: pannello sopra il blocco NON aperto: ${it.message}") }
    }

    /** Schermo spento, display spento, controllo periodico della finestra e dell'inattività. */
    private fun watch() {
        unwatch()
        guard.onShow(SystemClock.elapsedRealtime())
        screenReceiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context?, i: Intent?) {
                if (i?.action == Intent.ACTION_SCREEN_OFF) endSession(AssistEndReason.SCREEN_OFF)
            }
        }.also {
            runCatching {
                ContextCompat.registerReceiver(context, it, IntentFilter(Intent.ACTION_SCREEN_OFF), ContextCompat.RECEIVER_NOT_EXPORTED)
            }.onFailure { e -> Log.w(BrainVoiceInteractionService.TAG, "ricevitore schermo spento non registrato: ${e.message}") }
        }
        val dm = context.getSystemService(DisplayManager::class.java)
        displayListener = object : DisplayManager.DisplayListener {
            override fun onDisplayAdded(displayId: Int) = Unit
            override fun onDisplayRemoved(displayId: Int) {
                if (displayId == window.window?.decorView?.display?.displayId) endSession(AssistEndReason.DISPLAY_OFF, "display $displayId rimosso") // i18n-ok: diagnostic log text, not shown to the user
            }
            override fun onDisplayChanged(displayId: Int) {
                val d = window.window?.decorView?.display ?: return
                if (d.displayId != displayId) return
                if (d.state == Display.STATE_OFF || d.state == Display.STATE_DOZE || d.state == Display.STATE_DOZE_SUSPEND) {
                    endSession(AssistEndReason.DISPLAY_OFF, "display $displayId stato=${d.state}") // i18n-ok: diagnostic log text, not shown to the user
                }
            }
        }.also { l -> runCatching { dm?.registerDisplayListener(l, handler) } }
        handler.removeCallbacks(tick)
        handler.postDelayed(tick, TICK_MS)
    }

    private fun unwatch() {
        handler.removeCallbacks(tick)
        screenReceiver?.let { runCatching { context.unregisterReceiver(it) } }
        screenReceiver = null
        displayListener?.let { l -> runCatching { context.getSystemService(DisplayManager::class.java)?.unregisterDisplayListener(l) } }
        displayListener = null
        showScope?.cancel()
        showScope = null
        guard.onHide()
    }

    private fun windowVisible(): Boolean {
        val d = window.window?.decorView ?: return false
        return d.isAttachedToWindow && d.windowVisibility == View.VISIBLE && d.isShown
    }

    private val tick = object : Runnable {
        override fun run() {
            if (!guard.shown || endingReason != null) return
            val st = controller?.session?.state?.value
            val busy = st != null && st.phase != VoicePhase.IDLE && st.phase != VoicePhase.ERROR
            val reason = guard.check(
                SystemClock.elapsedRealtime(),
                AssistActivity(voiceBusy = busy, pendingAction = st?.pendingAction != null, windowVisible = windowVisible()),
            )
            if (reason != null) {
                endSession(reason, "fase=${st?.phase}")
                return
            }
            handler.postDelayed(this, TICK_MS)
        }
    }

    /** Ogni cambiamento della conversazione conta come attività (per l'inattività). */
    private fun followActivity(c: VoiceController) {
        showScope?.cancel()
        showScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate).also { scope ->
            scope.launch {
                c.session.state
                    .map { listOf(it.phase, it.transcript, it.answer, it.pendingAction?.id, it.status) }
                    .distinctUntilChanged()
                    .collect { guard.onActivity(SystemClock.elapsedRealtime()) }
            }
        }
    }

    /**
     * Closes the session for [reason]: hide() and then ALWAYS finish(), so the
     * next side-key press starts from a fresh session (an attached, invisible
     * session window is what made the side key look dead on the test phone).
     */
    private fun endSession(reason: AssistEndReason, detail: String = "") {
        if (endingReason != null || destroyed) return
        endingReason = reason
        log("show#$showId chiusura motivo=${reason.code}${if (detail.isNotEmpty()) " ($detail)" else ""} finish=true") // i18n-ok: diagnostic log text, not shown to the user
        runCatching { hide() }.onFailure { Log.w(BrainVoiceInteractionService.TAG, "hide() fallito: ${it.message}") }
        if (!finishRequested && !destroyed) {
            finishRequested = true
            runCatching { finish() }.onFailure { Log.w(BrainVoiceInteractionService.TAG, "finish() fallito: ${it.message}") }
        }
    }

    private fun onPillResult(id: Int, shown: Boolean) {
        if (shown) {
            renderedShowId = id
            if (pillJudgedShowId >= id) log("pillola show#$id comparsa in ritardo (dopo ${SystemClock.elapsedRealtime() - shownAt} ms)") // i18n-ok: diagnostic log text, not shown to the user
        }
        judgePill(id, hidden = false, measuredNothing = !shown)
    }

    /** Ogni show finisce con la pillola mostrata o con una riga «pillola NON mostrata: <motivo>». */
    private fun judgePill(id: Int, hidden: Boolean, measuredNothing: Boolean = false) {
        if (pillJudgedShowId >= id) return
        if (renderedShowId == id) { pillJudgedShowId = id; return }
        val since = SystemClock.elapsedRealtime() - shownAt
        if (!hidden && !measuredNothing && id == showId) {
            // non ancora misurata e la sessione è viva: aspetta il controllo a tempo
            if (since < PILL_CHECK_MS) return
            // composizione partita ma il pannello non ha ancora risposto (prima apertura a
            // freddo: misurato 2,9 s sull'emulatore): si riguarda più tardi, fino a un tetto
            if (composedShowId == id && since < PILL_GIVE_UP_MS) {
                handler.postDelayed({ judgePill(id, hidden = false) }, 1_000)
                return
            }
        }
        pillJudgedShowId = id
        val d = window.window?.decorView
        val facts = PillFacts(
            contentViewCreated = contentViewCreated,
            controllerPresent = controller != null,
            windowAttached = d?.isAttachedToWindow == true,
            windowVisible = windowVisible(),
            hiddenBeforeRender = hidden || id != showId,
            composed = composedShowId == id,
            displayOn = d?.display?.state?.let { it == Display.STATE_ON } ?: true,
            layoutReady = layoutReady,
        )
        Log.w(
            BrainVoiceInteractionService.TAG,
            "pillola NON mostrata: show#$id motivo=${PillDiagnosis.reason(facts)} " + // i18n-ok: diagnostic log text, not shown to the user
                "dopo=${since}ms chiusura=${endingReason?.code} $facts", // i18n-ok: diagnostic log text, not shown to the user
        )
    }

    override fun onLockscreenShown() {
        log("show#$showId: schermata di blocco comparsa") // i18n-ok: diagnostic log text, not shown to the user
        endSession(AssistEndReason.KEYGUARD)
    }

    override fun onHide() {
        io.github.enricof64.eri.push.BrainFocus.pillShown(false)
        pillProfile = null
        val d = window.window?.decorView
        val rendered = renderedShowId == showId || windowVisible()
        val facts = HideFacts(
            endingReason = endingReason,
            rendered = rendered,
            windowHasDisplay = d?.display != null,
            keyguardLocked = keyguardLocked(),
            msSinceShow = SystemClock.elapsedRealtime() - shownAt,
            retriedRecently = BrainVoiceInteractionService.retriedRecently(),
            unlockedRecently = BrainVoiceInteractionService.unlockedRecently(),
        )
        val decision = AssistHidePolicy.decide(facts)
        log(
            "show#$showId nascosta motivo=${endingReason?.code ?: AssistEndReason.SYSTEM_CODE} hiddenBeforeRender=${!rendered} " + // i18n-ok: diagnostic log text, not shown to the user
                "display=${d?.display?.displayId ?: "nessuno"} bloccato=${facts.keyguardLocked} dopo=${facts.msSinceShow}ms " +
                "→ finish=${decision.finish} seguito=${decision.followUp} (${decision.why})",
        )
        handler.removeCallbacksAndMessages(null)
        if (endingReason != AssistEndReason.LOCKED) judgePill(showId, hidden = true)
        else pillJudgedShowId = showId // aperta da bloccato: la pillola non doveva comparire
        releaseAll("onHide")
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_PAUSE)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_STOP)
        super.onHide()
        when (decision.followUp) {
            HideFollowUp.LOCK_PANEL -> openLockPanel("show#$showId nascosta da bloccato") // i18n-ok: diagnostic log text, not shown to the user
            HideFollowUp.RESHOW -> BrainVoiceInteractionService.reshowAfterSystemHide("show#$showId")
            HideFollowUp.NONE -> Unit
        }
        // Every hide ends the session (AssistHidePolicy): finish() even when the system hid it.
        if (!finishRequested) {
            finishRequested = true
            // Fuori da onHide: finish() rientra nel sistema che ci sta nascondendo.
            Handler(Looper.getMainLooper()).post {
                if (!destroyed) runCatching { finish() }.onFailure { Log.w(BrainVoiceInteractionService.TAG, "finish() fallito: ${it.message}") }
            }
        }
    }

    /** Microfono, WebSocket, occhi e guardie: tutto giù. Idempotente. */
    private fun releaseAll(why: String) {
        unwatch()
        if (controller != null || vision != null) log("show#$showId rilascio controller/visione ($why)") // i18n-ok: diagnostic log text, not shown to the user
        runCatching { controller?.close() }
        controller = null
        screenshot = null
        layoutReady = false
        runCatching { vision?.release() }
        vision = null
    }

    /**
     * Lo screenshot dell'app sotto: serve al vetro della pillola e resta in
     * memoria per la sessione. Esce dal telefono SOLO se l'utente chiede di
     * guardare (tasto «Guarda» o frase), e mai per le app escluse (P3).
     */
    override fun onHandleScreenshot(screenshot: Bitmap?) {
        this.screenshot = screenshot?.asImageBitmap()
        ensureVision().onScreenshot(screenshot)
    }

    override fun onHandleAssist(state: AssistState) {
        // Con più finestre (multi-finestra, pieghevoli) arriva una chiamata per attività: vale quella col focus.
        if (!state.isFocused && foregroundPackage != null) return
        val structure = state.assistStructure
        foregroundPackage = structure?.activityComponent?.packageName
        ensureVision().onStructure(structure?.let { runCatching { ScreenStructure.read(it) }.getOrNull() })
    }

    /**
     * "Continue in the chat app": the hand-off activity is started while the
     * session is still active (startAssistantActivity), then the session ends,
     * which stops TTS, microphone and WebSocket (releaseAll). The activity asks
     * for the unlock if needed and opens the chat app on [conversationId].
     */
    private fun continueInChat(conversationId: String) {
        val st = controller?.session?.state?.value
        val intent = io.github.enricof64.eri.chat.ContinueInChatActivity.intent(context, conversationId, st?.firstMessageId, st?.lastMessageId)
        runCatching { controller?.session?.interrupt() }
        val started = runCatching { startAssistantActivity(intent) }
            .recoverCatching { context.startActivity(intent) }
        if (started.isFailure) {
            Log.w(BrainVoiceInteractionService.TAG, "show#$showId continue in chat: activity not started: ${started.exceptionOrNull()?.message}")
            return
        }
        endSession(AssistEndReason.CONTINUE_IN_CHAT)
    }

    /** Galleria, scatto o permesso della fotocamera: li fa un'attività trasparente (P3). */
    private fun openMedia(mode: String) {
        try {
            startAssistantActivity(
                Intent(context, AssistMediaActivity::class.java)
                    .putExtra(AssistMediaActivity.EXTRA_MODE, mode)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        } catch (e: Exception) {
            Log.w(BrainVoiceInteractionService.TAG, "attività media non avviata: ${e.message}")
        }
    }

    /** Il permesso si chiede da un'attività: la sessione non può farlo da sola. */
    private fun requestMic() {
        try {
            startAssistantActivity(
                Intent(context, MicPermissionActivity::class.java)
                    .putExtra(MicPermissionActivity.EXTRA_REOPEN_ASSIST, true)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
            )
        } catch (e: Exception) {
            Log.w(BrainVoiceInteractionService.TAG, "attività del permesso non avviata: ${e.message}")
        }
    }

    /** P2: come per il microfono, il permesso di uno strumento si chiede da un'attività. */
    private fun requestDevicePermission(p: DevicePermission) {
        try {
            startAssistantActivity(DevicePermissions.requestIntent(context, p, reopenAssist = true))
        } catch (e: Exception) {
            Log.w(BrainVoiceInteractionService.TAG, "attività del permesso non avviata: ${e.message}")
        }
    }

    override fun onDestroy() {
        log("sessione: distrutta (ultimo show#$showId)") // i18n-ok: diagnostic log text, not shown to the user
        destroyed = true
        io.github.enricof64.eri.push.BrainFocus.pillShown(false)
        handler.removeCallbacksAndMessages(null)
        releaseAll("onDestroy")
        if (live.get() === this) live = WeakReference(null)
        lifecycleRegistry.handleLifecycleEvent(Lifecycle.Event.ON_DESTROY)
        composeHost?.cancel()
        composeHost = null
        store.clear()
        super.onDestroy()
    }

    companion object {
        private const val TICK_MS = 1_000L
        /** Oltre questo tempo dall'apertura una pillola non misurata è «NON mostrata». */
        private const val PILL_CHECK_MS = 2_500L
        /** Composition not started this long after onShow (window visible) → recreate the ComposeView once. */
        private const val PILL_HEAL_MS = 800L
        /** Con la composizione partita si aspetta il verdetto del pannello fino a qui. */
        private const val PILL_GIVE_UP_MS = 8_000L

        /** L'ultima sessione creata: se è ancora viva quando ne nasce un'altra, la si chiude. */
        @Volatile private var live: WeakReference<BrainAssistSession> = WeakReference(null)

        /** Per [BrainVoiceInteractionService.reopen]: c'è una sessione non distrutta? */
        fun liveSession(): BrainAssistSession? = live.get()?.takeIf { !it.destroyed }
    }

    /** Diagnostica per il servizio: show corrente e se la finestra è visibile. */
    fun describe(): String = "show#$showId visibile=${runCatching { windowVisible() }.getOrDefault(false)} chiusura=${endingReason?.code}" // i18n-ok: diagnostic log text, not shown to the user
}
