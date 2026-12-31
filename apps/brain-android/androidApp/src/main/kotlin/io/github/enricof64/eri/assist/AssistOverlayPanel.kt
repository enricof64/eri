// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.animation.AnimatedContent
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.animateContentSize
import androidx.compose.animation.core.MutableTransitionState
import androidx.compose.animation.core.spring
import androidx.compose.animation.expandVertically
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.shrinkVertically
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.tappableElement
import androidx.compose.foundation.layout.mandatorySystemGestures
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.OpenInNew
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Keyboard
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MicOff
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.IconButtonDefaults
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.focus.onFocusChanged
import androidx.compose.ui.graphics.BlurEffect
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.TileMode
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.boundsInWindow
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.foundation.layout.statusBars
import androidx.compose.ui.unit.Dp
import android.view.WindowManager
import android.view.View
import android.graphics.Point
import android.util.Log
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.geometry.Rect
import kotlinx.coroutines.delay
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.text.PlainText
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.vision.AssistVision
import io.github.enricof64.eri.assist.voice.VoiceController
import io.github.enricof64.eri.device.ConfirmBody
import io.github.enricof64.eri.device.PermissionChipFor
import io.github.enricof64.eri.device.missingPermissionOf
import io.github.enricof64.eri.shared.assist.PillLayout
import io.github.enricof64.eri.shared.assist.WindowFrame
import io.github.enricof64.eri.shared.assist.voice.VoicePhase
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.VoiceOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.TimeOfDay
import io.github.enricof64.eri.ui.components.VoiceVisuals
import io.github.enricof64.eri.ui.components.VoiceWaveform
import io.github.enricof64.eri.ui.components.rememberVoiceVisuals
import io.github.enricof64.eri.ui.theme.Motion
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/** Oltre questa lunghezza la risposta non sta nella pillola: si espande. */
private const val LONG_ANSWER = 90

fun VoicePhase.glow(): GlowMode = when (this) {
    VoicePhase.LISTENING, VoicePhase.HEARING -> GlowMode.LISTENING
    VoicePhase.THINKING, VoicePhase.CONFIRMING, VoicePhase.CONNECTING -> GlowMode.THINKING
    VoicePhase.SPEAKING -> GlowMode.SPEAKING
    VoicePhase.ERROR -> GlowMode.ERROR
    VoicePhase.IDLE -> GlowMode.OFF
}

/** The pill orb's mode: the same look as ERI Chat's voice mode (core/designsystem VoiceOrb). */
fun VoicePhase.orb(): OrbMode = when (this) {
    VoicePhase.LISTENING, VoicePhase.HEARING -> OrbMode.LISTENING
    VoicePhase.THINKING, VoicePhase.CONFIRMING, VoicePhase.CONNECTING -> OrbMode.THINKING
    VoicePhase.SPEAKING -> OrbMode.SPEAKING
    VoicePhase.ERROR -> OrbMode.ERROR
    VoicePhase.IDLE -> OrbMode.IDLE
}

/**
 * The orb's «answered on the phone» cue: while the phone (rules, on-device
 * model, offline voice) answers and while its answer is on screen. Not while
 * the user talks (the orb is then about their voice) nor on an error.
 */
internal fun VoiceState.answeredOnPhone(): Boolean =
    onDevice && phase != VoicePhase.LISTENING && phase != VoicePhase.HEARING && phase != VoicePhase.ERROR

/**
 * Il pannello dell'Assist sopra l'app corrente (requisiti del 06/10 dopo la
 * prova sul telefono di prova):
 * - una **pillola** fluttuante in basso, ~10% dello schermo, che si espande solo
 *   quando serve (risposta lunga, conferma, tastiera, permesso) e si richiude al
 *   turno successivo;
 * - fondo **a vetro**: se il sistema passa lo screenshot all'assistente
 *   («Usa screenshot» nelle impostazioni dell'assistente) la pillola mostra
 *   l'app sotto sfocata; altrimenti è semitrasparente;
 * - il **bagliore** sui bordi dello schermo ([EdgeGlow]) che non intercetta i tocchi;
 * - tocco fuori dalla pillola = chiudi (only once the pill is on screen: the
 *   session decides, see OutsideTapPolicy);
 * - nothing is composed until the window has a real size and insets
 *   (`layoutReady`): on a foldable's cover screen the pill was otherwise placed
 *   in a 0x0 window without insets and ended up under the navigation bar.
 */
@Composable
fun AssistOverlayPanel(
    controller: VoiceController,
    screenshot: ImageBitmap?,
    onClose: () -> Unit,
    onRequestMic: () -> Unit,
    /** Tap outside the pill; the argument says whether the pill was on screen. */
    onOutsideTap: (Boolean) -> Unit = { onClose() },
    /** Real window size and insets from the session (null = not known yet). */
    frame: WindowFrame? = null,
    /** False until the window has a size and insets: nothing is composed before. */
    layoutReady: Boolean = true,
    /** P3: occhi dell'Assist (schermo, foto, fotocamera); null = funzioni nascoste. */
    vision: AssistVision? = null,
    /** P3: apre l'attività di supporto (`gallery`, `photo`, `camera`). */
    onMedia: (String) -> Unit = {},
    /**
     * Cambia a ogni onShow: tutto lo stato di passaggio della pillola (tastiera,
     * dettaglio aperto, animazione d'ingresso, misure) riparte da zero a ogni
     * apertura, anche quando la sessione riusa la stessa composizione.
     */
    showId: Int = 0,
    /** L'utente ha fatto qualcosa (scrive, tocca): azzera l'inattività della sessione. */
    onActivity: () -> Unit = {},
    /** La composizione di questo show è partita (diagnostica della pillola). */
    onComposed: (Int) -> Unit = {},
    /** Dopo l'animazione d'ingresso: la pillola è stata misurata (true) o no (false). */
    onPillResult: (Int, Boolean) -> Unit = { _, _ -> },
    /** "Continue in the chat app" with this conversation id; null = no button. */
    onContinueInChat: ((String) -> Unit)? = null,
) {
    if (!layoutReady) return
    key(showId) {
        OverlayContent(
            controller, screenshot, onClose, onRequestMic, onOutsideTap, frame, vision, onMedia, showId, onActivity, onComposed,
            onPillResult, onContinueInChat,
        )
    }
}

@Composable
private fun OverlayContent(
    controller: VoiceController,
    screenshot: ImageBitmap?,
    onClose: () -> Unit,
    onRequestMic: () -> Unit,
    onOutsideTap: (Boolean) -> Unit,
    frame: WindowFrame?,
    vision: AssistVision?,
    onMedia: (String) -> Unit,
    showId: Int,
    onActivity: () -> Unit,
    onComposed: (Int) -> Unit,
    onPillResult: (Int, Boolean) -> Unit,
    onContinueInChat: ((String) -> Unit)?,
) {
    val state by controller.session.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val view = LocalView.current
    val density = LocalDensity.current
    val appear = remember { MutableTransitionState(false).apply { targetState = true } }
    // Text mode lives in the session: switching to it closes the mic and silences ERI there.
    val keyboard = state.textMode
    var input by remember { mutableStateOf("") }
    var userExpanded by remember { mutableStateOf(false) }
    var micDismissed by remember { mutableStateOf(false) }
    var windowH by remember { mutableStateOf(0) }
    var windowW by remember { mutableStateOf(0) }
    var pill by remember { mutableStateOf<Rect?>(null) }
    // Rete di sicurezza: se la pillola misurata cade fuori dalla finestra (il
    // difetto del telefono di prova, «il bagliore c'è, la pillola no») la si ancora in alto.
    var rescueTop by remember { mutableStateOf(false) }
    val safe = keyboardSafeArea(windowH, frame)
    val bottomPad = safe.bottom
    val room = safe.room
    val atTop = keyboard || rescueTop

    // Una riga di log a ogni apertura (dopo l'animazione d'ingresso): finestra,
    // display, insets e dove sta la pillola. Serve a leggere i casi del telefono.
    val now by rememberUpdatedState(safe)
    val shotNow by rememberUpdatedState(screenshot)
    val kbNow by rememberUpdatedState(keyboard)
    val frameNow by rememberUpdatedState(frame)
    LaunchedEffect(Unit) {
        onComposed(showId)
        delay(900)
        val safe = now
        val screenshot = shotNow
        val keyboard = kbNow
        // Senza misura la pillola non c'è: niente riga «pillola show#», ci pensa la
        // sessione a scrivere «pillola NON mostrata: <motivo>».
        if (pill != null) {
            Log.i(
                BrainVoiceInteractionService.TAG,
                "pillola show#$showId: ${safe.describe()} frame=${frameNow?.describe()} keyboard=$keyboard appear=${appear.currentState}/${appear.targetState} " + // i18n-ok: diagnostic log text, not shown to the user
                    "pill=${pill?.let { "[${it.left.toInt()},${it.top.toInt()}][${it.right.toInt()},${it.bottom.toInt()}]" }} " +
                    "screenshot=${screenshot?.let { "${it.width}x${it.height}" }} density=${density.density}",
            )
        }
        onPillResult(showId, pill != null)
    }
    // Pillola fuori dalla finestra (anche solo in parte): si registra e si salva.
    LaunchedEffect(pill, windowH, windowW, appear.currentState, frame, keyboard) {
        val r = pill ?: return@LaunchedEffect
        // durante lo scivolamento d'ingresso la pillola è legittimamente più in basso
        if (windowH <= 0 || windowW <= 0 || !appear.currentState || !appear.isIdle) return@LaunchedEffect
        // il fondo utile è il più alto fra quello della finestra e quello del display
        // (una finestra più alta dello schermo su cui sta nasconde la pillola in basso)
        val floor = if (safe.screenH > 0) minOf(windowH, safe.screenH - safe.windowTop) else windowH
        // one frame after layout: the pill must also stay above the navigation bar
        withFrameNanos { }
        val f = frame
        val underBars = f != null && f.hasSize && !keyboard && PillLayout.overflows(r.top, r.bottom, f)
        val outside = r.top < -1f || r.bottom > floor + 1f || r.height < 1f || r.right < 1f || r.left > windowW - 1f
        if ((outside || underBars) && !atTop) {
            Log.w(
                BrainVoiceInteractionService.TAG,
                "pillola fuori dalla finestra ${windowW}x$windowH (sotto le barre=$underBars): $r → ancorata in alto " + // i18n-ok: diagnostic log text, not shown to the user
                    "(${safe.describe()} frame=${f?.describe()})",
            )
            rescueTop = true
        }
    }

    // Un turno nuovo (l'utente riprende a parlare) richiude la pillola.
    val hearing = state.phase == VoicePhase.HEARING
    LaunchedEffect(hearing) { if (hearing) userExpanded = false }

    val needMic = !state.micAvailable && !controller.usingTestWav && !micDismissed
    val longAnswer = state.answer.length > LONG_ANSWER &&
        state.phase in setOf(VoicePhase.SPEAKING, VoicePhase.IDLE, VoicePhase.LISTENING, VoicePhase.ERROR)
    // P2: uno strumento senza permesso → la pillola si apre per mostrare il chip «Consenti».
    val needPermission = missingPermissionOf(state.lastAction) != null
    val expanded = state.pendingAction != null || keyboard || needMic || state.error != null || longAnswer || userExpanded ||
        needPermission

    fun send() {
        val t = input.trim()
        if (t.isEmpty()) return
        input = ""
        controller.session.sendText(t)
    }

    Box(
        Modifier.fillMaxSize()
            .onSizeChanged { windowH = it.height; windowW = it.width }
            .clickable(remember { MutableInteractionSource() }, indication = null) {
                // the session decides (grace period, pill on screen) and resolves any pending confirmation
                onOutsideTap(pill != null && appear.currentState && appear.isIdle)
            },
    ) {
        // Velo leggero solo in basso: l'app resta visibile, il testo resta leggibile.
        Box(
            Modifier.align(Alignment.BottomCenter).fillMaxWidth().fillMaxHeight(0.3f)
                .background(Brush.verticalGradient(listOf(Color.Transparent, Color.Black.copy(alpha = if (BrainTheme.colors.isDark) 0.35f else 0.14f)))),
        )
        // Orb + waveform of the pill: one frame loop, levels read per frame (no recomposition).
        val visuals = rememberVoiceVisuals(
            mode = if (keyboard) OrbMode.IDLE else state.phase.orb(),
            inputLevel = { controller.session.state.value.inputLevel },
            outputLevel = controller::outputLevel,
            onDevice = state.answeredOnPhone(),
        )
        EdgeGlow(
            mode = state.phase.glow(),
            inputLevel = { controller.session.state.value.inputLevel },
            outputLevel = controller::outputLevel,
            flashKey = state.actionsDone,
        )
        AnimatedVisibility(
            visibleState = appear,
            enter = slideInVertically(Motion.enter(420)) { it / 2 } + fadeIn(Motion.enter()),
            // Con la tastiera la pillola va IN ALTO, sotto la barra di stato:
            // tastiera in basso e pillola in alto non possono sovrapporsi, comunque
            // il sistema riporti la tastiera (sullo schermo esterno del pieghevole di prova la pillola
            // ancorata in basso usciva dallo schermo anche dopo la correzione
            // degli insets). Altezza massima ~42% della finestra.
            modifier = Modifier.align(if (atTop) Alignment.TopCenter else Alignment.BottomCenter),
        ) {
            val topPad = if (atTop) with(density) { WindowInsets.statusBars.getTop(this).toDp() } else 0.dp
          Column(horizontalAlignment = Alignment.End) {
            // P3: videochiamata a turni, anteprima piccola sopra la pillola
            if (vision?.cameraOn == true) {
                CameraCard(vision, Modifier.padding(end = Space.lg))
            }
            Pill(
                state = state,
                visuals = visuals,
                expanded = expanded,
                screenshot = screenshot,
                topPad = topPad,
                bottomPad = if (atTop) 0.dp else bottomPad,
                room = when {
                    // typing with the keyboard's inset known: all the room above it (the chat needs it)
                    keyboard && safe.ime > 0 -> room
                    atTop -> with(density) { (windowH * 0.42f).toDp() }.coerceAtLeast(MIN_ROOM)
                    else -> room
                },
                windowHeight = with(density) { (if (windowH > 0) windowH else safe.screenH).toDp() },
                onBounds = { pill = it },
                keyboard = keyboard,
                input = input,
                needMic = needMic,
                testWav = controller.usingTestWav,
                onInput = { input = it; onActivity() },
                onSend = ::send,
                onToggleKeyboard = {
                    if (keyboard) controller.session.exitTextMode() else controller.session.enterTextMode()
                    onActivity()
                },
                onFocusInput = { controller.session.enterTextMode() },
                onToggleExpand = { userExpanded = !userExpanded; onActivity() },
                onMic = {
                    if (!state.micAvailable && !controller.usingTestWav) { micDismissed = false; onRequestMic() }
                    else controller.session.toggleMic()
                },
                onRequestMic = onRequestMic,
                onDismissMic = { micDismissed = true; controller.session.enterTextMode() },
                onConfirm = controller.session::resolveConfirmation,
                onReplay = controller.session::replayAnswer,
                onClose = onClose,
                vision = vision,
                onGallery = { onMedia(AssistMediaActivity.MODE_GALLERY) },
                onPhoto = { onMedia(AssistMediaActivity.MODE_PHOTO) },
                onVideo = {
                    if (vision?.cameraOn == true) vision.stopCamera()
                    else if (ctx.hasCameraPermission()) vision?.startCamera()
                    else onMedia(AssistMediaActivity.MODE_CAMERA)
                },
                onContinueInChat = onContinueInChat?.let { go ->
                    state.conversationId?.takeIf { state.canContinueInChat }?.let { cid -> { go(cid) } }
                },
                // SPEC §217: a server restart cut the last request: offered once the server is back
                onRetry = state.interrupted?.takeIf { it.canRetry && !state.reconnecting && !state.turnActive }
                    ?.let { { controller.session.retryInterrupted() } },
            )
          }
        }
    }
}

@Composable
private fun Pill(
    state: VoiceState,
    visuals: VoiceVisuals,
    expanded: Boolean,
    screenshot: ImageBitmap?,
    topPad: Dp,
    bottomPad: Dp,
    room: Dp,
    windowHeight: Dp,
    onBounds: (Rect) -> Unit,
    keyboard: Boolean,
    input: String,
    needMic: Boolean,
    testWav: Boolean,
    onInput: (String) -> Unit,
    onSend: () -> Unit,
    onToggleKeyboard: () -> Unit,
    onFocusInput: () -> Unit,
    onToggleExpand: () -> Unit,
    onMic: () -> Unit,
    onRequestMic: () -> Unit,
    onDismissMic: () -> Unit,
    onConfirm: (Boolean) -> Unit,
    onReplay: () -> Unit = {},
    onClose: () -> Unit,
    vision: AssistVision? = null,
    onGallery: () -> Unit = {},
    onPhoto: () -> Unit = {},
    onVideo: () -> Unit = {},
    /** Shown only after an exchange stored on the server and outside a turn (VoiceState.canContinueInChat). */
    onContinueInChat: (() -> Unit)? = null,
    /** SPEC §217: «retry» of the request a server restart cut (VoiceState.interrupted); null = no button. */
    onRetry: (() -> Unit)? = null,
) {
    val shape = RoundedCornerShape(if (expanded) 28.dp else 34.dp)
    // Il dettaglio non deve mai spingere la pillola fuori dallo schermo: con la
    // tastiera aperta resta poco spazio (sul telefono di prova la pillola "schizzava" in alto).
    // L'altezza è quella della FINESTRA, non LocalConfiguration: sui pieghevoli la
    // configurazione del contesto del servizio può essere quella dell'altro schermo.
    // Typing: the chat takes up to ~60% of the window, never more than the room above the keyboard.
    val maxBody = minOf(windowHeight * if (keyboard) 0.6f else 0.45f, room - 150.dp).coerceAtLeast(96.dp)
    var origin by remember { mutableStateOf(IntOffset.Zero) }

    Box(
        Modifier
            // Barra di navigazione e tastiera: vedi keyboardSafeArea.
            .padding(top = topPad, bottom = bottomPad)
            .padding(horizontal = Space.md, vertical = Space.md)
            .widthIn(max = 640.dp)
            .fillMaxWidth()
            .onGloballyPositioned {
                val r = it.boundsInWindow()
                origin = IntOffset(r.left.toInt(), r.top.toInt())
                onBounds(r)
            }
            .clip(shape)
            // un tocco DENTRO la pillola non chiude l'Assist: apre o richiude il dettaglio
            .clickable(remember { MutableInteractionSource() }, indication = null, onClick = onToggleExpand)
            .animateContentSize(spring(dampingRatio = 0.85f, stiffness = 420f)),
    ) {
        Glass(screenshot, origin, Modifier.matchParentSize())
        // redesign v1: monochrome glass, 1 px line2 border (accents only from the orb)
        Box(Modifier.matchParentSize().border(1.dp, BrainTheme.colors.line2, shape))
        Column(Modifier.fillMaxWidth()) {
            AnimatedVisibility(expanded, enter = expandVertically() + fadeIn(), exit = shrinkVertically() + fadeOut()) {
                if (keyboard) {
                    ChatBody(
                        state, input, needMic, maxBody, onInput, onSend, onFocusInput, onRequestMic, onDismissMic, onConfirm, onClose, onReplay,
                    )
                } else {
                    Column(
                        Modifier.fillMaxWidth().heightIn(max = maxBody).verticalScroll(rememberScrollState())
                            .padding(start = Space.lg, end = Space.lg, top = Space.lg),
                    ) {
                        ExpandedBody(state, needMic, onRequestMic, onDismissMic, onConfirm, onClose, onReplay)
                    }
                }
            }
            vision?.let { VisionStrip(it) }
            BarRow(state, visuals, testWav, onToggleKeyboard, onMic) {
                onRetry?.let { RetryInterruptedButton(it) }
                onContinueInChat?.let { ContinueInChatButton(it) }
                vision?.let { v ->
                    LookButton(v.lookArmed, v::toggleLook)
                    AttachMenuButton(onGallery = onGallery, onPhoto = onPhoto, onVideo = onVideo)
                }
            }
        }
    }
}

/**
 * Il vetro: lo screenshot dell'app sotto, sfocato e ritagliato esattamente
 * dietro la pillola (stesse coordinate della finestra, che è a tutto schermo),
 * più una velatura. Senza screenshot resta la sola velatura, più coprente.
 */
@Composable
private fun Glass(screenshot: ImageBitmap?, origin: IntOffset, modifier: Modifier) {
    val view = LocalView.current
    val blur = with(LocalDensity.current) { 28.dp.toPx() }
    // Lo screenshot vale solo se è dello schermo su cui sta la finestra: dopo
    // aver aperto/chiuso il pieghevole (o ruotato) può essere dell'altro, e il vetro
    // mostrerebbe un pezzo d'app sbagliato. Allora resta la velatura piena.
    if (screenshot != null && sameShape(screenshot, view.width, view.height)) {
        Canvas(modifier.graphicsLayer { renderEffect = BlurEffect(blur, blur, TileMode.Clamp) }) {
            drawImage(
                screenshot,
                dstOffset = IntOffset(-origin.x, -origin.y),
                dstSize = IntSize(view.width, view.height),
            )
        }
        Box(modifier.background(BrainTheme.colors.bg.copy(alpha = 0.6f)))
    } else {
        Box(modifier.background(BrainTheme.colors.glass))
    }
}

@Composable
private fun BarRow(
    state: VoiceState,
    visuals: VoiceVisuals,
    testWav: Boolean,
    onToggleKeyboard: () -> Unit,
    onMic: () -> Unit,
    extra: @Composable () -> Unit = {},
) {
    Row(
        Modifier.fillMaxWidth().height(68.dp).padding(start = Space.md, end = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // the living orb: swells with the user's voice, orbits while thinking, pulses with ERI's voice
        // EriOrb v2, small orb mode (halo, no rings), with the time-of-day colour bias
        VoiceOrb(visuals, size = 46.dp, style = OrbStyle.Voice.copy(bias = remember { TimeOfDay.now().bias }))
        Spacer(Modifier.width(Space.sm))
        Box(Modifier.weight(1f).fillMaxHeight(), contentAlignment = Alignment.CenterStart) {
            // a faint waveform behind the line, same level as the orb
            VoiceWaveform(visuals, Modifier.fillMaxWidth().height(40.dp).alpha(0.32f))
            AnimatedContent(
                targetState = barLine(state, testWav),
                transitionSpec = { fadeIn(Motion.enter(220)) togetherWith fadeOut(Motion.exit(120)) },
                modifier = Modifier.fillMaxWidth(),
                // SPEC §91: the live partials replace each other in place, no fade every second
                contentKey = { if (it.tentative) "tentative" else it },
                label = "line",
            ) { line ->
                Text(
                    line.text,
                    style = if (line.secondary) MaterialTheme.typography.bodyMedium else MaterialTheme.typography.bodyLarge,
                    fontStyle = if (line.quote) FontStyle.Italic else FontStyle.Normal,
                    color = if (line.secondary) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        extra()
        IconButton(onClick = onToggleKeyboard, modifier = Modifier.size(40.dp).testTag("assist_keyboard")) {
            Icon(
                Icons.Rounded.Keyboard, if (state.textMode) stringResource(R.string.overlay_close_keyboard) else stringResource(R.string.overlay_write),
                tint = if (state.textMode) BrainTheme.colors.t1 else BrainTheme.colors.t2,
            )
        }
        val listening = state.phase == VoicePhase.LISTENING || state.phase == VoicePhase.HEARING
        val busy = state.phase == VoicePhase.THINKING || state.phase == VoicePhase.SPEAKING
        FilledIconButton(
            onClick = onMic,
            colors = IconButtonDefaults.filledIconButtonColors(
                containerColor = if (listening) BrainTheme.colors.t1 else BrainTheme.colors.s2,
                contentColor = if (listening) BrainTheme.colors.bg else BrainTheme.colors.t1,
            ),
            modifier = Modifier.size(48.dp),
        ) {
            // in text mode the mic button is the way back to voice: always the mic
            val icon = when {
                !state.micAvailable && !testWav -> Icons.Rounded.MicOff
                state.textMode -> Icons.Rounded.Mic
                busy -> Icons.Rounded.Stop
                else -> Icons.Rounded.Mic
            }
            Icon(
                icon,
                when {
                    state.textMode -> stringResource(R.string.overlay_speak)
                    busy -> stringResource(R.string.overlay_stop_assistant, assistantLabel())
                    listening -> stringResource(R.string.overlay_stop_listening)
                    else -> stringResource(R.string.overlay_speak)
                },
            )
        }
    }
}

/** Compact «retry» button of the pill bar: sends again the request a server restart cut. */
@Composable
private fun RetryInterruptedButton(onClick: () -> Unit) {
    IconButton(onClick = onClick, modifier = Modifier.size(40.dp).testTag("assist_retry_interrupted")) {
        Icon(Icons.Rounded.Refresh, stringResource(Res.string.assist_retry_interrupted))
    }
}

/** Compact "Continue in <chat app>" button of the pill bar. */
@Composable
private fun ContinueInChatButton(onClick: () -> Unit) {
    val label = stringResource(R.string.continue_in_chat, stringResource(R.string.chat_app_name))
    IconButton(onClick = onClick, modifier = Modifier.size(40.dp).testTag("assist_continue_in_chat")) {
        Icon(Icons.AutoMirrored.Rounded.OpenInNew, label)
    }
}

/** The answer is Markdown: the chat's renderer, with the labels the chat uses for code blocks. */
@Composable
private fun AnswerMarkdown(md: String) {
    val labels = io.github.enricof64.eri.ui.components.ChatMarkdownLabels(
        copyCode = stringResource(Res.string.work_md_copy_code),
        copied = stringResource(Res.string.work_md_copied),
        code = stringResource(Res.string.work_md_code),
    )
    io.github.enricof64.eri.ui.components.ChatMarkdown(md, labels, Modifier.fillMaxWidth())
}

/** The spoken answer was not heard (the player said why): a visible hint and a «play» button. */
@Composable
private fun AudioTroubleRow(why: String, onReplay: () -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(bottom = Space.sm).testTag("assist_audio_trouble")) {
        Icon(Icons.Rounded.WarningAmber, null, tint = BrainTheme.colors.rose, modifier = Modifier.size(18.dp))
        Spacer(Modifier.width(Space.sm))
        Text(stringResource(R.string.overlay_audio_trouble, why), style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
        androidx.compose.material3.TextButton(onClick = onReplay) { Text(stringResource(R.string.overlay_audio_play)) }
    }
}

private data class BarLine(val text: String, val secondary: Boolean = false, val quote: Boolean = false, val tentative: Boolean = false)

/** SPEC §91: what is being said, tentative; the line has room for two rows, so the newest words win. */
private fun tentativeLine(partial: String): BarLine =
    BarLine("«${if (partial.length > 90) "…" + partial.takeLast(90).trimStart() else partial}»", secondary = true, quote = true, tentative = true) // i18n-ok: diagnostic log text, not shown to the user

@Composable
private fun barLine(s: VoiceState, testWav: Boolean): BarLine {
    val status = s.status
    // Typing: the answer is in the chat above, the bar only says what is going on.
    if (s.textMode) return when {
        s.phase == VoicePhase.CONFIRMING -> BarLine(stringResource(R.string.overlay_status_confirm), secondary = true)
        s.phase == VoicePhase.ERROR -> BarLine(s.error ?: stringResource(R.string.overlay_status_error), secondary = true)
        s.turnActive || s.phase == VoicePhase.CONNECTING -> BarLine(status ?: stringResource(R.string.overlay_status_thinking), secondary = true)
        else -> BarLine(stringResource(R.string.overlay_status_text_hint), secondary = true)
    }
    return when (s.phase) {
        VoicePhase.CONNECTING -> BarLine(stringResource(R.string.overlay_status_connecting), secondary = true)
        VoicePhase.LISTENING -> when {
            status != null -> BarLine(status, secondary = true)
            s.followup && s.answer.isNotBlank() -> BarLine(PlainText.fromMarkdown(s.answer))
            else -> BarLine(if (testWav) stringResource(R.string.overlay_status_listening_test) else stringResource(R.string.overlay_status_listening), secondary = true)
        }
        VoicePhase.HEARING ->
            if (s.partialTranscript.isNotBlank()) tentativeLine(s.partialTranscript) else BarLine(stringResource(R.string.overlay_status_listening), secondary = true)
        VoicePhase.THINKING -> when {
            s.answer.isNotBlank() -> BarLine(PlainText.fromMarkdown(s.answer))
            status != null -> BarLine(status, secondary = true)
            s.transcript.isNotBlank() -> BarLine("«${s.transcript}»", secondary = true, quote = true)
            s.partialTranscript.isNotBlank() -> tentativeLine(s.partialTranscript)
            else -> BarLine(stringResource(R.string.overlay_status_thinking), secondary = true)
        }
        VoicePhase.SPEAKING -> BarLine(PlainText.fromMarkdown(s.answer).ifBlank { "…" })
        VoicePhase.CONFIRMING -> BarLine(stringResource(R.string.overlay_status_confirm), secondary = true)
        VoicePhase.ERROR -> BarLine(s.error ?: stringResource(R.string.overlay_status_error), secondary = true)
        VoicePhase.IDLE -> when {
            s.answer.isNotBlank() -> BarLine(PlainText.fromMarkdown(s.answer))
            !s.micAvailable && !testWav -> BarLine(stringResource(R.string.overlay_status_mic_denied), secondary = true)
            else -> BarLine(stringResource(R.string.overlay_status_idle), secondary = true)
        }
    }
}

@Composable
private fun ExpandedBody(
    state: VoiceState,
    needMic: Boolean,
    onRequestMic: () -> Unit,
    onDismissMic: () -> Unit,
    onConfirm: (Boolean) -> Unit,
    onClose: () -> Unit,
    onReplay: () -> Unit = {},
) {
    if (needMic) {
        MicRationaleCard(permanentlyDenied = false, onAllow = onRequestMic, onOpenSettings = onRequestMic, onLater = onDismissMic)
        Spacer(Modifier.height(Space.md))
    }
    if (state.transcript.isNotBlank()) {
        Text(stringResource(R.string.overlay_you), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(state.transcript, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Spacer(Modifier.height(Space.md))
    } else if (state.partialTranscript.isNotBlank()) {
        // SPEC §91: tentative, replaced by the transcript
        Text(stringResource(R.string.overlay_you), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(
            state.partialTranscript, style = MaterialTheme.typography.bodyMedium, fontStyle = FontStyle.Italic,
            color = BrainTheme.colors.t3,
        )
        Spacer(Modifier.height(Space.md))
    }
    if (state.answer.isNotBlank()) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(assistantLabel(), style = io.github.enricof64.eri.ui.theme.BrainType.overline, color = BrainTheme.colors.t3, modifier = Modifier.weight(1f))
            // P4: livello del routing accanto al tempo della voce («L0» = regole sul telefono).
            val tierLabel = state.tier?.let { if (state.offline) stringResource(R.string.overlay_tier_offline, it) else "L$it" }
            val voiceLabel = state.latency?.speechEndToFirstAudioMs?.let { stringResource(R.string.overlay_voice_latency, "%.1f".format(it / 1000.0)) }
            listOfNotNull(voiceLabel, tierLabel).takeIf { it.isNotEmpty() }?.joinToString(" · ")?.let {
                Text(
                    it,
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
        AnswerMarkdown(state.answer)
        Spacer(Modifier.height(Space.md))
    }
    TurnExtras(state, onConfirm, onClose, onReplay)
}

/** Confirmation card, permission chip and error row: the same in voice and text mode. */
@Composable
private fun TurnExtras(state: VoiceState, onConfirm: (Boolean) -> Unit, onClose: () -> Unit, onReplay: () -> Unit = {}) {
    state.audioTrouble?.let { AudioTroubleRow(it, onReplay) }
    state.pendingAction?.let { ConfirmCard(it, onConfirm, listening = state.confirmListening) }
    PermissionChipFor(state.lastAction, Modifier.padding(bottom = Space.sm))
    state.error?.let {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.WarningAmber, null, tint = BrainTheme.colors.rose, modifier = Modifier.size(18.dp))
            Spacer(Modifier.width(Space.sm))
            Text(it, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
            IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, stringResource(R.string.overlay_close)) }
        }
        Spacer(Modifier.height(Space.sm))
    }
}

/** One bubble of the pill's chat. */
private data class ChatLine(val key: String, val fromUser: Boolean, val text: String, val secondary: Boolean = false)

/**
 * The bubbles of the pill's chat, NEWEST FIRST (the list is drawn bottom-up):
 * the finished exchanges of the session plus the turn in flight, whose answer
 * grows with the `text_delta`s.
 */
private fun chatLines(s: VoiceState): List<ChatLine> {
    val out = mutableListOf<ChatLine>()
    for (e in s.history) {
        if (e.userText.isNotBlank()) out += ChatLine("${e.turnId}-u", true, e.userText)
        val error = e.error
        when {
            e.answer.isNotBlank() -> out += ChatLine("${e.turnId}-a", false, e.answer + if (e.cancelled) " …" else "")
            error != null -> out += ChatLine("${e.turnId}-a", false, error, secondary = true)
            e.cancelled -> out += ChatLine("${e.turnId}-a", false, "(interrotta)", secondary = true)
        }
    }
    val id = s.turnId
    if (s.turnActive && id != null) {
        if (s.transcript.isNotBlank()) out += ChatLine("$id-u", true, s.transcript)
        else if (s.partialTranscript.isNotBlank()) out += ChatLine("$id-u", true, s.partialTranscript, secondary = true)
        out += if (s.answer.isNotBlank()) ChatLine("$id-a", false, s.answer)
        else ChatLine("$id-a", false, s.status ?: "…", secondary = true)
    }
    return out.asReversed()
}

/**
 * Text mode: the pill becomes a small chat — the conversation of this session
 * (scrollable, newest at the bottom, follows new messages) and the input field
 * under it. The pill sits at the top with the keyboard open, so the field is
 * never under the keyboard; [maxBody] already leaves the keyboard's room.
 */
@Composable
private fun ChatBody(
    state: VoiceState,
    input: String,
    needMic: Boolean,
    maxBody: Dp,
    onInput: (String) -> Unit,
    onSend: () -> Unit,
    onFocusInput: () -> Unit,
    onRequestMic: () -> Unit,
    onDismissMic: () -> Unit,
    onConfirm: (Boolean) -> Unit,
    onClose: () -> Unit,
    onReplay: () -> Unit = {},
) {
    val lines = chatLines(state)
    val list = rememberLazyListState()
    // a new bubble scrolls back to the bottom; a growing answer stays anchored there by itself
    LaunchedEffect(lines.size) { if (lines.isNotEmpty()) list.animateScrollToItem(0) }
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) {
        delay(120) // after the expand animation has attached the field
        runCatching { focus.requestFocus() }
    }
    Column(
        Modifier.fillMaxWidth().heightIn(max = maxBody).padding(start = Space.lg, end = Space.lg, top = Space.lg),
    ) {
        if (needMic) {
            MicRationaleCard(permanentlyDenied = false, onAllow = onRequestMic, onOpenSettings = onRequestMic, onLater = onDismissMic)
            Spacer(Modifier.height(Space.md))
        }
        if (lines.isEmpty()) {
            Text(
                stringResource(R.string.overlay_empty_hint, assistantLabel()),
                style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.padding(bottom = Space.md),
            )
        } else {
            LazyColumn(
                state = list,
                reverseLayout = true,
                verticalArrangement = Arrangement.spacedBy(Space.sm),
                modifier = Modifier.fillMaxWidth().weight(1f, fill = false).testTag("assist_chat"),
            ) {
                items(lines, key = { it.key }) { ChatBubble(it) }
            }
            Spacer(Modifier.height(Space.md))
        }
        TurnExtras(state, onConfirm, onClose, onReplay)
        OutlinedTextField(
            value = input, onValueChange = onInput,
            placeholder = { Text(stringResource(Res.string.assist_write, assistantLabel())) },
            singleLine = true,
            shape = MaterialTheme.shapes.extraLarge,
            keyboardOptions = KeyboardOptions(imeAction = ImeAction.Send),
            keyboardActions = KeyboardActions(onSend = { onSend() }),
            trailingIcon = {
                IconButton(onClick = onSend, enabled = input.isNotBlank()) { Icon(Icons.AutoMirrored.Rounded.Send, stringResource(R.string.overlay_send)) }
            },
            modifier = Modifier.fillMaxWidth().focusRequester(focus)
                .onFocusChanged { if (it.isFocused) onFocusInput() }
                .testTag("assist_input"),
        )
        Spacer(Modifier.height(Space.sm))
    }
}

@Composable
private fun ChatBubble(line: ChatLine) {
    Box(
        Modifier.fillMaxWidth().padding(start = if (line.fromUser) 48.dp else 0.dp, end = if (line.fromUser) 0.dp else 48.dp),
        contentAlignment = if (line.fromUser) Alignment.CenterEnd else Alignment.CenterStart,
    ) {
        if (!line.fromUser && !line.secondary) {
            // ERI's reply is Markdown (bold, lists): the chat's own renderer
            Box(Modifier.padding(vertical = Space.xs)) { AnswerMarkdown(line.text) }
        } else Text(
            line.text,
            style = MaterialTheme.typography.bodyMedium,
            fontStyle = if (line.secondary) FontStyle.Italic else FontStyle.Normal,
            color = if (line.secondary || line.fromUser) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.onSurface,
            // redesign v1: the user's bubble is s2 (20/20/6/20), ERI's reply is plain text
            modifier = if (line.fromUser) Modifier.clip(RoundedCornerShape(Radii.bubble, Radii.bubble, Radii.bubbleTail, Radii.bubble))
                .background(BrainTheme.colors.s2)
                .padding(horizontal = 14.dp, vertical = 10.dp)
            else Modifier.padding(vertical = Space.xs),
        )
    }
}

/** Scheda di conferma per una device_action a rischio medio o alto. */
@Composable
private fun ConfirmCard(action: DeviceAction, onConfirm: (Boolean) -> Unit, listening: Boolean = false) {
    Column(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.large)
            .background(BrainTheme.colors.s2).border(1.dp, BrainTheme.colors.line, MaterialTheme.shapes.large).padding(Space.lg),
    ) {
        Text(stringResource(R.string.overlay_confirm_title), style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.height(Space.xs))
        ConfirmBody(action)
        // SPEC §82: the answer can be spoken; the buttons stay
        if (listening) {
            Spacer(Modifier.height(Space.xs))
            Text(stringResource(R.string.overlay_confirm_voice_hint), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
        }
        Spacer(Modifier.height(Space.md))
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(Space.md, Alignment.End)) {
            OutlinedButton(onClick = { onConfirm(false) }) { Text(stringResource(R.string.overlay_cancel)) }
            Button(onClick = { onConfirm(true) }) { Text(stringResource(R.string.overlay_run)) }
        }
    }
    Spacer(Modifier.height(Space.md))
}

/** Altezza minima garantita al corpo della pillola (barra + margini). */
private val MIN_ROOM = 120.dp

private fun sameShape(img: ImageBitmap, w: Int, h: Int): Boolean =
    w > 0 && h > 0 && kotlin.math.abs(img.width.toFloat() / img.height - w.toFloat() / h) < 0.02f

/** Spazio sotto la pillola, altezza utile e le misure da cui vengono (per il log). */
private class SafeArea(
    val bottom: Dp, val room: Dp, val screenH: Int, val serviceH: Int,
    val windowTop: Int, val windowH: Int, val ime: Int, val nav: Int, val top: Int,
) {
    fun describe() = "window=${windowH}@$windowTop display=$screenH servizio=$serviceH ime=$ime nav=$nav status=$top " + // i18n-ok: diagnostic log text, not shown to the user
        "bottom=$bottom room=$room" // i18n-ok: diagnostic log text, not shown to the user
}

/**
 * Spazio sotto la pillola e altezza utile, robusti alla tastiera.
 *
 * La finestra dell'assistente è a tutto schermo (edge-to-edge) e la tastiera
 * arriva come inset. Ma su alcuni telefoni (Samsung) la finestra della sessione
 * viene ANCHE rimpicciolita dalla tastiera: sommare l'inset avrebbe contato la
 * tastiera due volte, spingendo la pillola fuori dallo schermo. Quindi si toglie
 * dall'inset la parte di cui la finestra è già stata accorciata.
 *
 * Il display di riferimento è quello su cui sta DAVVERO la finestra
 * (`view.display`), non `maximumWindowMetrics` del contesto del servizio: su un
 * pieghevole quello può descrivere l'altro schermo. Il risultato è sempre
 * limitato: la pillola ha almeno [MIN_ROOM] e non viene mai spinta oltre il bordo.
 */
@Composable
private fun keyboardSafeArea(windowH: Int, frame: WindowFrame?): SafeArea {
    val density = LocalDensity.current
    val view = LocalView.current
    val context = LocalContext.current
    val config = LocalConfiguration.current
    val screenH = remember(config, windowH) { displayHeight(view) }
    val serviceH = remember(config) {
        runCatching { context.getSystemService(WindowManager::class.java)?.maximumWindowMetrics?.bounds?.height() }
            .getOrNull() ?: 0
    }
    val windowTop = remember(config, windowH) { IntArray(2).also { view.rootView.getLocationOnScreen(it) }[1] }
    val ime = WindowInsets.ime.getBottom(density)
    // Navigation bar, tappable element (3-button bar) and mandatory gestures
    // (gesture handle): whichever is larger, from Compose and from the session's frame.
    val nav = maxOf(
        maxOf(WindowInsets.navigationBars.getBottom(density), WindowInsets.tappableElement.getBottom(density)),
        WindowInsets.mandatorySystemGestures.getBottom(density),
        frame?.systemBottom ?: 0,
    )
    val top = maxOf(WindowInsets.statusBars.getTop(density), frame?.statusTop ?: 0)
    val h = if (windowH > 0) windowH else frame?.height?.takeIf { it > 0 } ?: screenH
    // Di quanto la finestra finisce sopra il fondo del display (Samsung: già accorciata dalla tastiera).
    val shrunk = if (windowH > 0 && screenH > 0) (screenH - (windowTop + windowH)).coerceAtLeast(0) else 0
    val minRoom = with(density) { MIN_ROOM.roundToPx() }
    val bottom = maxOf(nav, ime - shrunk).coerceIn(0, (h - top - minRoom).coerceAtLeast(0))
    val room = (h - bottom - top).coerceAtLeast(minRoom)
    return with(density) {
        SafeArea(bottom.toDp(), room.toDp(), screenH, serviceH, windowTop, windowH, ime, nav, top)
    }
}

/** Altezza del display della finestra (0 se la vista non è ancora attaccata). */
private fun displayHeight(view: View): Int {
    val d = view.display ?: return 0
    val p = Point()
    @Suppress("DEPRECATION")
    d.getRealSize(p)
    return p.y
}

/**
 * The pill alone, with a given [state] and fake audio levels: for the debug
 * design gallery (emulator screenshots of every voice phase, light and dark).
 * Not used by the session.
 */
@Composable
internal fun PillPreview(state: VoiceState, expanded: Boolean, inputLevel: () -> Float, outputLevel: () -> Float) {
    val visuals = rememberVoiceVisuals(
        state.phase.orb(), inputLevel = inputLevel, outputLevel = outputLevel, haptics = false, onDevice = state.answeredOnPhone(),
    )
    Pill(
        state = state, visuals = visuals, expanded = expanded, screenshot = null,
        topPad = 0.dp, bottomPad = 0.dp, room = 640.dp, windowHeight = 800.dp, onBounds = {},
        keyboard = false, input = "", needMic = false, testWav = false,
        onInput = {}, onSend = {}, onToggleKeyboard = {}, onFocusInput = {}, onToggleExpand = {},
        onMic = {}, onRequestMic = {}, onDismissMic = {}, onConfirm = {}, onClose = {},
    )
}
