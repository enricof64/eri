// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.R
import android.content.Context
import android.graphics.Bitmap
import android.net.Uri
import android.os.BatteryManager
import io.github.enricof64.eri.assist.vision.Jpeg
import io.github.enricof64.eri.assist.vision.PhotoFiles
import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.assist.vision.ImageStage
import io.github.enricof64.eri.shared.assist.vision.TurnImageProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.AppContainer
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.assist.voice.VoiceController
import io.github.enricof64.eri.shared.assist.voice.VoiceEvent
import io.github.enricof64.eri.shared.assist.voice.VoiceState
import io.github.enricof64.eri.shared.model.AssistMode
import io.github.enricof64.eri.shared.assist.AssistTextSession
import io.github.enricof64.eri.shared.assist.ExecutedAction
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.model.AssistContext
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.assist.local.LocalOutcome
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.shared.assist.local.TurnOrigin
import io.github.enricof64.eri.today.full.TodayExtras
import io.github.enricof64.eri.today.full.TodayFullController
import io.github.enricof64.eri.today.full.TodayUi
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonObject
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter

// ── Oggi ────────────────────────────────────────────────────────────────────

/**
 * The state of the Android «Oggi» lives in `:core:today` ([TodayFullController], SPEC 551); this is the `ViewModel` that gives it
 * a scope and the three things only Android has: the wording of a server failure, the phone's language and where the forecast
 * is kept for the offline Assist.
 */
class TodayViewModel(
    app: BrainServices,
    /** Every forecast read from the server (the host keeps it for the offline Assist: «che tempo fa?» without a network). */
    onWeather: (io.github.enricof64.eri.shared.model.Weather) -> Unit = {},
) : ViewModel() {
    private val controller = TodayFullController(
        viewModelScope, app,
        describe = { it.humanMessage() },
        language = { java.util.Locale.getDefault().language },  // i18n-ok: never shown, sent to the server
        onWeather = onWeather,
    )
    val state: StateFlow<TodayUi> get() = controller.state
    val extras: StateFlow<TodayExtras> get() = controller.extras
    /** Tasks ticked on Oggi (the check answers at once, the server after; a refresh drops them). */
    val doneTasks: StateFlow<Set<String>> get() = controller.doneTasks
    val taskError: StateFlow<String?> get() = controller.taskError

    fun refresh() = controller.refresh()
    fun toggleTask(t: io.github.enricof64.eri.shared.model.BrainTask) = controller.toggleTask(t)
    fun consumeTaskError() = controller.consumeTaskError()

    /** Debug design gallery and parity screenshots: show fixed sample data and stop loading from the server. */
    internal fun preview(ui: TodayUi, extras: TodayExtras) = controller.preview(ui, extras)
}

// ── Assist (chat testuale) ──────────────────────────────────────────────────

enum class Author { USER, ERI, SYSTEM }

data class ChatMessage(
    val id: Long,
    val author: Author,
    val text: String,
    val timings: List<Timings> = emptyList(),
    val clientMs: Long? = null,
    val actions: List<ExecutedAction> = emptyList(),
    val isError: Boolean = false,
    val model: String? = null,
    /** Turno a voce: dalla fine del parlato al primo audio di ERI, misurato sul telefono. */
    val voiceMs: Long? = null,
    /** P3: miniatura dell'immagine mandata con questo messaggio. */
    val image: Bitmap? = null,
)

data class AssistUi(
    val messages: List<ChatMessage> = emptyList(),
    val sending: Boolean = false,
    val reasoning: Boolean = false,
    val pendingConfirmation: DeviceAction? = null,
    /** Conversazione a voce attiva (null = spenta). */
    val voice: VoiceState? = null,
    /** P3: immagine scelta (galleria/foto) che parte col prossimo turno, scritto o a voce. */
    val pendingImage: ImageAttachment? = null,
    val pendingThumb: Bitmap? = null,
    /** P3: lettura della foto in corso, o errore. */
    val attaching: Boolean = false,
    val attachError: String? = null,
)

class AssistViewModel(
    private val app: AppContainer,
    private val appContext: Context,
) : ViewModel() {
    private val _state = MutableStateFlow(AssistUi())
    val state: StateFlow<AssistUi> = _state.asStateFlow()

    /** Debug design gallery: show a sample conversation. */
    internal fun preview(ui: AssistUi) { _state.value = ui }

    private var session: AssistTextSession? = null
    private var sessionProfileId: String? = null
    private var nextId = 0L
    private var confirmation: CompletableDeferred<Boolean>? = null

    init {
        viewModelScope.launch {
            app.profiles.state.map { it.active?.id }.distinctUntilChanged().collect { id ->
                if (sessionProfileId != null && id != sessionProfileId) newConversation()
            }
        }
    }

    fun toggleReasoning() = _state.update { it.copy(reasoning = !it.reasoning) }

    fun newConversation() {
        stopVoice()
        session?.let { old -> viewModelScope.launch { old.end() } }
        session = null
        _state.update { AssistUi(reasoning = it.reasoning) }
    }

    private val prompt = object : ConfirmationPrompt {
        override suspend fun confirm(action: DeviceAction): Boolean = review(action) != null

        // P2: la scheda può correggere gli argomenti (testo dell'SMS): si esegue con quelli.
        override suspend fun review(action: DeviceAction): JsonObject? {
            val d = CompletableDeferred<Boolean>()
            confirmation = d
            _state.update { it.copy(pendingConfirmation = action) }
            return try {
                if (d.await()) (_state.value.pendingConfirmation?.args ?: action.args) else null
            } finally {
                _state.update { it.copy(pendingConfirmation = null) }
            }
        }
    }

    fun resolveConfirmation(ok: Boolean) {
        confirmation?.complete(ok)
        confirmation = null
    }

    fun editConfirmation(args: JsonObject) =
        _state.update { s -> s.copy(pendingConfirmation = s.pendingConfirmation?.copy(args = args)) }
    // ── P3: immagini dalla galleria o dalla fotocamera ──────────────────────

    /** Legge, riduce e ricodifica (via l'EXIF) la foto scelta; parte col prossimo turno. */
    fun attach(uri: Uri, source: ImageSource) {
        _state.update { it.copy(attaching = true, attachError = null) }
        viewModelScope.launch {
            val r = withContext(Dispatchers.Default) {
                runCatching {
                    val img = Jpeg.fromUri(appContext, uri, source)
                    img to Jpeg.thumbnail(img, 240)
                }
            }
            if (source == ImageSource.CAMERA) PhotoFiles.clear(appContext)
            r.onSuccess { (img, thumb) -> _state.update { it.copy(pendingImage = img, pendingThumb = thumb, attaching = false) } }
                .onFailure { e -> _state.update { it.copy(attaching = false, attachError = AppText.s(R.string.vm_image_unreadable, e.message.orEmpty())) } }
        }
    }

    fun removeAttachment() = _state.update { it.copy(pendingImage = null, pendingThumb = null, attachError = null) }

    /** Prende (e toglie) l'immagine in attesa, con la sua miniatura. */
    private fun takePending(): Pair<ImageAttachment, Bitmap?>? {
        var taken: Pair<ImageAttachment, Bitmap?>? = null
        _state.update { s ->
            taken = s.pendingImage?.let { it to s.pendingThumb }
            s.copy(pendingImage = null, pendingThumb = null)
        }
        return taken
    }

    /** Per i turni a voce della chat: l'immagine scelta parte col turno successivo. */
    private val chatImages = TurnImageProvider { stage, _ ->
        if (stage == ImageStage.TRANSCRIPT) null else takePending()?.first
    }

    fun send(raw: String) {
        if (_state.value.sending) return
        val hasImage = _state.value.pendingImage != null
        // Il server vuole un testo: un'immagine da sola diventa una domanda esplicita.
        val text = raw.trim().ifEmpty { if (hasImage) AppText.s(R.string.vm_what_do_you_see) else "" }
        if (text.isEmpty()) return
        var model = if (_state.value.reasoning) "eri-high" else null
        val picked = takePending()
        _state.update { it.copy(messages = it.messages + ChatMessage(nextId++, Author.USER, text, image = picked?.second), sending = true) }
        viewModelScope.launch {
            // P4: livelli 0-1 sul telefono prima del server (SPEC §4.B); «pensaci bene» → eri-high.
            val local = try {
                app.localFirst.run(text, TurnOrigin.TYPED, prompt, thinkingToggle = _state.value.reasoning, hasImage = picked != null)
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                null
            }
            if (local is LocalOutcome.Handled) {
                val r = local.reply
                val msg = ChatMessage(
                    nextId++, Author.ERI, r.text, timings = listOf(r.timings()), clientMs = r.ms, actions = r.actions,
                    model = r.timings().model,
                )
                _state.update { it.copy(messages = it.messages + msg, sending = false) }
                return@launch
            }
            if (local is LocalOutcome.Escalate && local.tier == Tier.CLOUD_THINKING) model = "eri-high"
            val reply = try {
                val activeId = app.profiles.state.value.active?.id
                val s = session?.takeIf { sessionProfileId == activeId }
                    ?: AssistTextSession(app.repository.api(), app.deviceAgent, prompt).also {
                        session = it; sessionProfileId = activeId
                    }
                val turn = s.send(text, currentContext(), model, picked?.first)
                ChatMessage(
                    nextId++, Author.ERI, turn.text.ifBlank { AppText.s(R.string.vm_empty_reply) },
                    timings = turn.serverTimings, clientMs = turn.clientMs, actions = turn.actions, model = model,
                )
            } catch (e: BrainApiException) {
                ChatMessage(nextId++, Author.SYSTEM, e.humanMessage(), isError = true)
            } catch (e: Exception) {
                if (e is kotlinx.coroutines.CancellationException) throw e
                ChatMessage(nextId++, Author.SYSTEM, AppText.s(R.string.vm_unexpected_error, e.message.orEmpty()), isError = true)
            }
            _state.update { it.copy(messages = it.messages + reply, sending = false) }
        }
    }

    // ── Voce (P1): la stessa sessione WebSocket dell'Assist, dentro la chat ──

    private var voice: VoiceController? = null
    private var voiceJobs: List<Job> = emptyList()

    /** Tasto del microfono: la prima volta apre la conversazione a voce, poi ascolta/interrompe. */
    fun toggleVoice() {
        voice?.let { it.session.toggleMic(); return }
        val c = VoiceController(appContext, AssistMode.APP, images = chatImages)
        voice = c
        voiceJobs = listOf(
            viewModelScope.launch { c.session.state.collect { v -> _state.update { it.copy(voice = v) } } },
            viewModelScope.launch {
                c.session.events.collect { e -> if (e is VoiceEvent.TurnCompleted) addVoiceTurn(e) }
            },
        )
        c.start()
    }

    private val _listenRequest = MutableStateFlow(0L)
    /** Long-press on the nav orb: ERI should start listening (consumed by AssistScreen, which owns the mic permission). */
    val listenRequest: StateFlow<Long> = _listenRequest.asStateFlow()

    fun requestListen() { _listenRequest.value = System.nanoTime() }

    fun consumeListen() { _listenRequest.value = 0L }

    /** ERI's voice level now (0..1) for the voice strip's orb; 0 without a voice session. */
    fun voiceOutputLevel(): Float = voice?.outputLevel() ?: 0f

    fun stopVoice() {
        voice?.close()
        voice = null
        voiceJobs.forEach { it.cancel() }
        voiceJobs = emptyList()
        _state.update { it.copy(voice = null) }
    }

    fun resolveVoiceConfirmation(ok: Boolean) {
        voice?.session?.resolveConfirmation(ok)
    }

    fun editVoiceConfirmation(args: JsonObject) {
        voice?.session?.editPendingAction(args)
    }

    private fun addVoiceTurn(e: VoiceEvent.TurnCompleted) {
        if (e.userText.isBlank() && e.answer.isBlank()) return
        val add = buildList {
            val thumb = e.image?.let { runCatching { Jpeg.thumbnail(it, 240) }.getOrNull() }
            if (e.userText.isNotBlank()) add(ChatMessage(nextId++, Author.USER, e.userText, image = thumb))
            val text = when {
                e.error != null -> AppText.s(R.string.vm_error, e.error.orEmpty())
                e.cancelled -> e.answer.ifBlank { AppText.s(R.string.vm_interrupted) } + " …"
                else -> e.answer.ifBlank { AppText.s(R.string.vm_empty_reply) }
            }
            add(
                ChatMessage(
                    nextId++, if (e.error != null) Author.SYSTEM else Author.ERI, text,
                    timings = listOfNotNull(e.timings), actions = e.actions,
                    isError = e.error != null, voiceMs = e.latency?.speechEndToFirstAudioMs,
                ),
            )
        }
        _state.update { it.copy(messages = it.messages + add) }
    }

    override fun onCleared() {
        stopVoice()
        super.onCleared()
    }

    private fun currentContext(): AssistContext {
        val bm = appContext.getSystemService(BatteryManager::class.java)
        return AssistContext(
            foregroundApp = appContext.packageName,
            battery = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)?.takeIf { it in 0..100 },
            localTime = OffsetDateTime.now().format(DateTimeFormatter.ISO_OFFSET_DATE_TIME),
            timezone = ZoneId.systemDefault().id,
        )
    }
}

