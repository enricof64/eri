package io.github.enricof64.eri.messaggi.ui

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.data.NativeSmsSender
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.PendingSms
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.launch

data class ConversationUi(
    val sending: Boolean = false,
    val loadingOlder: Boolean = false,
    val error: String? = null,
    /** True while a picked/recorded file is being read+uploaded (P1 points 4/5) — the composer
     * shows an indeterminate progress indicator instead of letting Enrico fire a second send on
     * top of one already in flight (same reasoning as [sending] for a plain text message, just
     * covering a step that can take a lot longer than one PUT). */
    val uploadingMedia: Boolean = false,
)

/** Obj 2's native-SMS bubble "disappears" once a real (bridge-synced) message with the same body
 * from Enrico lands in this room within this window — otherwise a pending bubble that the bridge
 * does end up echoing on its own (unverified either way on a real device, see the module
 * README's native-SMS section) would stay doubled forever. Generous on purpose: a slow
 * SMSC/bridge re-sync, not a tight race. */
private const val PENDING_SMS_DEDUPE_WINDOW_MILLIS = 10 * 60 * 1000L

/** Cosmetic only (see [ChatMessage.senderName]'s own doc: only ever read for `mine == false`) —
 * a native-SMS bubble is always `mine == true`, so this is never actually shown. */
private const val MY_SMS_SENDER_NAME = "Tu"

class ConversationViewModel(
    private val app: MessaggiContainer,
    private val roomId: String,
    /** [io.github.enricof64.eri.shared.calls.PhoneNumbers.matchKey] of the room's other party —
     * from [io.github.enricof64.eri.messaggi.domain.ChatRoom.contactPhoneCandidate], passed in by
     * `ConversationHost` (see its own doc). `null` whenever the bridge exposed nothing
     * phone-shaped for this room's other party: there is then simply no native-SMS overlay to
     * merge in (Obj 2), same "nothing to guess" rule as everywhere else this candidate is used. */
    private val contactMatchKey: String? = null,
    /** The room's other party RAW phone candidate (restyle stage 3, Part B wiring of the
     * composer's "INVIA CON" row inside an already-open room — see [sendNative]'s own doc) —
     * distinct from [contactMatchKey] (a normalized matching key, not necessarily a dial-able
     * number): [io.github.enricof64.eri.shared.calls.PhoneNumbers.toE164] is applied to THIS at
     * send time, the same way [PendingComposeViewModel.send] already does for the "no room yet"
     * lane. `null` whenever [contactMatchKey] is (same "nothing to guess" source). */
    private val contactPhoneCandidate: String? = null,
) : ViewModel() {
    /** Bug fix (post-v1.0.50, real-device report: "se mentre sto play un messaggio audio cambia
     * l'orientamento del telefono, stoppa il play dell'audio" — rotating the phone mid-playback
     * stopped it). This used to be a plain `remember { AudioPlaybackController(...) } ` inside
     * [ConversationScreen], which does NOT survive the Activity being destroyed+recreated on a
     * rotation (this app declares no `android:configChanges`, so that is Android's own default
     * behaviour) — the screen's `DisposableEffect.onDispose` released the [MediaPlayer] on every
     * such recreation, discarding playback state. A [ViewModel] DOES survive a configuration
     * change (its [androidx.lifecycle.ViewModelStore] is retained across it), so it now lives
     * here instead, built once (field-initializer order stands in for `init`) and released in
     * [onCleared] — which fires exactly when this conversation is actually left for good (back
     * navigation, or the room closing), never on a mere rotation. [viewModelScope] stands in for
     * the `rememberCoroutineScope()` the composable used to pass, [MessaggiContainer.appContext]
     * for `context.applicationContext` (same value; [MessaggiContainer] already resolves it once
     * in its own constructor). */
    val audioController = AudioPlaybackController(viewModelScope, app.appContext)

    override fun onCleared() {
        audioController.release()
    }

    val messages: StateFlow<List<ChatMessage>> =
        combine(
            app.engine.messages.map { it[roomId] ?: emptyList() },
            app.pendingSms.byKey,
        ) { real, pendingByKey ->
            val pending = contactMatchKey?.let { pendingByKey[it] }.orEmpty()
                .filterNot { p ->
                    real.any { r ->
                        r.mine && r.body == p.body && r.timestampMillis >= p.timestampMillis &&
                            r.timestampMillis - p.timestampMillis < PENDING_SMS_DEDUPE_WINDOW_MILLIS
                    }
                }
            if (pending.isEmpty()) real else (real + pending.map { it.toChatMessage(MY_SMS_SENDER_NAME) }).sortedBy { it.timestampMillis }
        }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** Enrico's TRUE Matrix identity — never the display-only [ChatMessage.mine] fallback (see
     * its own doc). Used only to gate editing (P3 feedback point 4): a message a ghost actually
     * sent can never be edited from here, however it is displayed. */
    val myUserId: String? = app.session.current()?.userId

    private val _ui = MutableStateFlow(ConversationUi())
    val ui: StateFlow<ConversationUi> = _ui.asStateFlow()

    init {
        app.engine.markRead(roomId)
    }

    fun send(body: String) {
        val text = body.trim()
        if (text.isEmpty() || _ui.value.sending) return
        _ui.value = _ui.value.copy(sending = true, error = null)
        viewModelScope.launch {
            try {
                app.engine.send(roomId, text)
                _ui.value = _ui.value.copy(sending = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(sending = false, error = e.message)
            }
        }
    }

    /** Edits an already-sent message (P3 feedback point 4). [ConversationScreen] only ever offers
     * this for a message that passes its own `editable` check (true sender match, WhatsApp room,
     * inside the bridge's edit window) — this just forwards to the engine, same shape as [send]. */
    fun edit(eventId: String, newBody: String) {
        val text = newBody.trim()
        if (text.isEmpty() || _ui.value.sending) return
        _ui.value = _ui.value.copy(sending = true, error = null)
        viewModelScope.launch {
            try {
                app.engine.edit(roomId, eventId, text)
                _ui.value = _ui.value.copy(sending = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(sending = false, error = e.message)
            }
        }
    }

    /** The cap a picked file is checked against BEFORE it is read into memory (P1 point 4/5 —
     * "non bloccare l'UI su file enormi"). See [io.github.enricof64.eri.messaggi.data.
     * MatrixSyncEngine.maxUploadSizeBytes]'s doc: a cached round trip to Synapse's own
     * `/media/config`, never a guess. */
    suspend fun maxUploadSizeBytes(): Long = app.engine.maxUploadSizeBytes()

    /** Common "upload then send" progress/error wrapper for every media kind (P1 points 2-5) —
     * [body] does the actual upload+send (already-read bytes in, nothing back), this just owns
     * [ConversationUi.uploadingMedia]/[ConversationUi.error] around it so each call site
     * (sendImage/sendVideo/sendAudio/sendLocation below) stays a one-liner. */
    private fun launchMediaSend(body: suspend () -> Unit) {
        if (_ui.value.uploadingMedia || _ui.value.sending) return
        _ui.value = _ui.value.copy(uploadingMedia = true, error = null)
        viewModelScope.launch {
            try {
                body()
                _ui.value = _ui.value.copy(uploadingMedia = false)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(uploadingMedia = false, error = e.message)
            }
        }
    }

    /** [bytes] is already read from the picked `Uri` and already checked against
     * [maxUploadSizeBytes] by the caller ([io.github.enricof64.eri.messaggi.ui.MediaPicking]) —
     * this is purely the "hand it to the engine" step. */
    fun sendImage(bytes: ByteArray, filename: String, mimeType: String, widthPx: Int?, heightPx: Int?) =
        launchMediaSend { app.engine.sendImage(roomId, bytes, filename, mimeType, widthPx, heightPx) }

    fun sendVideo(bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, widthPx: Int?, heightPx: Int?) =
        launchMediaSend { app.engine.sendVideo(roomId, bytes, filename, mimeType, durationMillis, widthPx, heightPx) }

    fun sendAudio(bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, isVoice: Boolean) =
        launchMediaSend { app.engine.sendAudio(roomId, bytes, filename, mimeType, durationMillis, isVoice) }

    fun sendLocation(latitude: String, longitude: String) =
        launchMediaSend { app.engine.sendLocation(roomId, latitude, longitude) }

    /** Restyle stage 3, Part B point 1: a generic file/PDF attachment — same upload+send wrapper
     * as [sendImage]/[sendVideo]/[sendAudio], just for `m.file`. */
    fun sendFile(bytes: ByteArray, filename: String, mimeType: String) =
        launchMediaSend { app.engine.sendFile(roomId, bytes, filename, mimeType) }

    /** Restyle stage 3: the composer's "INVIA CON" row inside an already-open SMS/RCS room,
     * selecting the native-SMS bypass chip — the SAME Obj 2 capability
     * [PendingComposeViewModel.send] already uses for a number with no room yet, just now also
     * reachable from inside one. Never touches [app.engine.send]/the bridge at all (same as
     * [PendingComposeViewModel]'s own doc on why: this is a deliberate bypass, not a fallback).
     * The resulting local-only [io.github.enricof64.eri.messaggi.domain.PendingSms] bubble is
     * already merged into THIS room's own [messages] above via [contactMatchKey] — no separate
     * "pending lane" screen is needed here, unlike the no-room-yet case. */
    fun sendNative(channel: ComposerChannel.NativeSms, body: String) {
        val text = body.trim()
        val candidate = contactPhoneCandidate
        val matchKey = contactMatchKey
        if (text.isEmpty() || candidate == null || matchKey == null) return
        val e164 = PhoneNumbers.toE164(candidate) ?: candidate
        val localId = app.pendingSms.add(matchKey, text)
        NativeSmsSender.send(app.appContext, channel.subscriptionId, e164, text) { success ->
            app.pendingSms.updateState(matchKey, localId, if (success) PendingSms.State.SENT else PendingSms.State.FAILED)
        }
    }

    fun loadOlder() {
        if (_ui.value.loadingOlder) return
        _ui.value = _ui.value.copy(loadingOlder = true, error = null)
        viewModelScope.launch {
            // Before this screen called this on every open (not just on an explicit "load more"
            // tap), an unlucky network drop here (e.g. a Tailscale blip) would crash the whole app
            // — `send()` above already guarded against exactly this, this one never did.
            try {
                app.engine.loadOlder(roomId)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(error = e.message)
            } finally {
                _ui.value = _ui.value.copy(loadingOlder = false)
            }
        }
    }
}
