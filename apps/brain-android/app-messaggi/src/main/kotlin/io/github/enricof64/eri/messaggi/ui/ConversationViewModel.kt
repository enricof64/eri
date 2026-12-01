// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.Manifest
import android.content.pm.PackageManager
import androidx.core.content.ContextCompat
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.MessageAiStore
import io.github.enricof64.eri.messaggi.data.NativeSmsSender
import io.github.enricof64.eri.messaggi.data.NativeSmsSims
import io.github.enricof64.eri.messaggi.data.StoredAiResult
import io.github.enricof64.eri.messaggi.data.sms.SmsLocalNotifications
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.ReplyTarget
import io.github.enricof64.eri.messaggi.domain.PendingSms
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.data.EmojiStickerRenderer
import io.github.enricof64.eri.messaggi.data.forwardedMediaContent
import io.github.enricof64.eri.messaggi.domain.gifFileName
import io.github.enricof64.eri.messaggi.domain.gifMessageType
import io.github.enricof64.eri.shared.model.GifItem
import io.github.enricof64.eri.messaggi.domain.ForwardItem
import io.github.enricof64.eri.messaggi.domain.planForward
import io.github.enricof64.eri.messaggi.domain.sms.SmsBridgeHealth
import io.github.enricof64.eri.messaggi.domain.sms.SmsMerge
import io.github.enricof64.eri.messaggi.domain.sms.isLocalRoomId
import io.github.enricof64.eri.messaggi.domain.sms.localRoomKey
import io.github.enricof64.eri.messaggi.push.MessaggiNotifier
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.model.ChatAssistMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import java.io.File
import io.github.enricof64.eri.messaggi.data.mediaMessageContent
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.sync.withPermit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharingStarted
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.flow.stateIn
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

data class ConversationUi(
    val sending: Boolean = false,
    val loadingOlder: Boolean = false,
    val error: String? = null,
    /** Text of a message whose send FAILED: the composer puts it back in the field (it clears the
     * field on tap) and calls [ConversationViewModel.consumeUnsentDraft]. */
    val unsentDraft: String? = null,
    /** True while a picked/recorded file is being read+uploaded (P1 points 4/5) — the composer
     * shows an indeterminate progress indicator instead of letting the owner fire a second send on
     * top of one already in flight (same reasoning as [sending] for a plain text message, just
     * covering a step that can take a lot longer than one PUT). */
    val uploadingMedia: Boolean = false,
)

/** Transcription (roadmap item 5)/summary (roadmap item 5) state for ONE message, keyed by its
 * `event_id` in [ConversationViewModel.messageAi] — a `Map`, not a field on [ChatMessage] itself:
 * [ChatMessage] is rebuilt from the sync engine on every emission (see [RoomAccumulator]), so
 * anything stored directly on it would be lost the moment a new message arrives anywhere in the
 * room. [Done] carries BOTH a transcript and a summary (either or both may be present) so a voice
 * note that gets transcribed and then summarized keeps showing its transcript underneath, rather
 * than the summary replacing it. */
sealed interface MessageAiState {
    data object Idle : MessageAiState
    data object Loading : MessageAiState
    /** [busy]/[failure]: a new action running or failing on a message that ALREADY has a result must not
     * erase it (before, [Loading]/[Failed] replaced [Done], so the transcript — and the «Riassumi» chip —
     * vanished while summarising, or for good after one failure). */
    data class Done(
        val transcript: String? = null,
        val summary: String? = null,
        val busy: Boolean = false,
        val failure: AiFailure? = null,
    ) : MessageAiState
    /** [code] is the server's own `error.code` (or `"error"`/`"no_profile"` for a local failure)
     * — never a human string: [ConversationScreen] maps it to copy via `stringResource`, the same
     * "no raw message in a ViewModel" rule this screen's own `LocalContextGetResourceValueCall`
     * doc already follows for every other error path. */
    data class Failed(val code: String) : MessageAiState
}

/** The last failed action on a message that keeps its earlier result ([MessageAiState.Done.failure]). */
data class AiFailure(val code: String, val forTranscript: Boolean)

/** The "ERI on this chat" assist panel (Riassunto/Chiedi a ERI/Bozza di risposta, DESIGN.md §3's
 * header orb) — ONE slot for whichever of the three actions is currently running, not keyed per
 * message like [MessageAiState]: only one of these can be open/running at a time (a single menu,
 * one action chosen at a time), so a per-action `Map` would be pure overhead. Same
 * Idle/Loading/Done/Failed shape as [MessageAiState] for consistency, under its own property
 * ([ConversationViewModel.chatAssist]) rather than reusing [MessageAiState]'s map, which is keyed
 * per-message-event and has nothing to do with the whole-conversation actions this panel runs. */
sealed interface ChatAssistState {
    data object Idle : ChatAssistState
    data object Loading : ChatAssistState
    data class Done(val text: String) : ChatAssistState
    data class Failed(val code: String) : ChatAssistState
}

/** `summarizeMessage`'s own 1-20000 char input cap (SPEC): a voice-note transcript near the
 * server's ~25MB audio cap can easily run past 20k characters, which the server would otherwise
 * reject with 422 `text.empty`-adjacent validation — truncating client-side is simpler and safer
 * than surfacing that as a confusing failure on a chip that just said "Riassumi". */
private const val MAX_SUMMARIZE_INPUT_CHARS = 20_000

/** The chat assist panel's own recent-window cap (mirrors `messaging.py`'s
 * `chat_assist_max_messages=30`): sending the WHOLE history of a long-lived room on every tap
 * would be both pointless (the server itself only reads its own last 30 anyway) and a privacy/
 * bandwidth concern for a long group chat. Capped client-side too, not just trusted to the
 * server's own 1-200 schema limit — see [buildChatAssistMessages]'s own doc. */
internal const val CHAT_ASSIST_MAX_MESSAGES = 30

/** `ChatMessageIn.body`'s own server-side cap (`max_length=4_000`, `messaging.py`): a very long
 * pasted message would otherwise 422 the WHOLE chat-assist call, not just get truncated — the
 * server clips each body further to 600 chars anyway, so no meaning is lost by clipping here too. */
private const val CHAT_ASSIST_BODY_MAX_CHARS = 4_000

/** [ChatMessage.body] for a non-text message is either blank or a media filename — neither is
 * useful context for "Riassumi"/"Chiedi a ERI"/"Bozza di risposta" to read. A short, plain (no
 * [androidx.compose.ui.res.stringResource] — this runs outside Compose) English label stands in
 * instead, same branches [io.github.enricof64.eri.messaggi.ui.mediaPreviewText] already uses for
 * display, just not localized: this text is backend prompt input, never shown to the owner. */
internal fun chatAssistBody(msg: ChatMessage): String = when (msg.msgtype) {
    "m.image" -> "[photo]"
    "m.video" -> "[video]"
    "m.audio" -> if (msg.mediaIsVoice) "[voice note]" else "[audio]"
    "m.file" -> "[file]"
    "m.location" -> "[location]"
    else -> msg.body
}

/** Builds the `messages` payload every chat-assist call sends — [messages] is whatever
 * [ConversationViewModel.messages] currently holds for this room (oldest-first, see that
 * property's own `sortedBy` merge), windowed to the most recent [maxMessages]
 * ([CHAT_ASSIST_MAX_MESSAGES]). `sender` is always sent as a real string even for a `fromMe` row
 * (never omitted): the server's `ChatMessageIn.sender` is `min_length=1` and ignores it in favour
 * of a literal "Me" for those rows either way (`messaging.py`'s own `_render_transcript`) — a
 * blank/omitted sender there would simply 422 the whole call for no benefit. A pure function (no
 * ViewModel/Compose dependency), the one piece of this feature a JVM unit test can exercise
 * directly. */
internal fun buildChatAssistMessages(messages: List<ChatMessage>, maxMessages: Int = CHAT_ASSIST_MAX_MESSAGES): List<ChatAssistMessage> =
    // PRIVACY: a message read from this phone's SMS provider is never part of what is sent to the server.
    messages.filterNot { it.fromPhone }.takeLast(maxMessages).map { msg ->
        ChatAssistMessage(
            sender = if (msg.mine) "Me" else msg.senderName.ifBlank { "?" }.take(200),
            body = chatAssistBody(msg).take(CHAT_ASSIST_BODY_MAX_CHARS),
            fromMe = msg.mine,
        )
    }

/** The exact filename/mimetype `ConversationHost` (`MessaggiApp.kt`) passed to the old
 * immediate-send `onSendAudio` callback this PR replaces — see [ConversationViewModel.sendStagedVoiceNote]'s
 * own doc on why this round carries them over verbatim rather than re-deriving them. */
private const val VOICE_NOTE_FILENAME = "Voice message.ogg"
private const val VOICE_NOTE_MIME_TYPE = "audio/ogg; codecs=opus"

/** Obj 2's native-SMS bubble "disappears" once a real (bridge-synced) message with the same body
 * from the owner lands in this room within this window — otherwise a pending bubble that the bridge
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
    contactMatchKey: String? = null,
    /** The room's other party RAW phone candidate (restyle stage 3, Part B wiring of the
     * composer's "INVIA CON" row inside an already-open room — see [sendNative]'s own doc) —
     * distinct from [contactMatchKey] (a normalized matching key, not necessarily a dial-able
     * number): [io.github.enricof64.eri.shared.calls.PhoneNumbers.toE164] is applied to THIS at
     * send time, the same way [PendingComposeViewModel.send] already does for the "no room yet"
     * lane. `null` whenever [contactMatchKey] is (same "nothing to guess" source). */
    contactPhoneCandidate: String? = null,
    /** The local SMS conversation key merged into this room ([ChatRoom.smsKey]); `null` when the
     * phone's SMS are not part of this conversation. */
    smsKey: String? = null,
) : ViewModel() {
    /** A conversation that exists only on this phone (`local-sms:<key>`): there is NO Matrix room
     * behind it, so every call that would reach the homeserver is skipped for it. */
    private val isLocalRoom = isLocalRoomId(roomId)

    /** The local SMS conversation key merged into this room. Reactive because this ViewModel
     * outlives the room list: it can be created before the phone's SMS finished loading (or before
     * the switch was turned on), and the host updates it via [setSmsKey]. A phone-only room's key
     * is fixed by its id. */
    /** Who a native reply goes to: (raw phone candidate, match key). Reactive like [smsKeyFlow]: a bridge
     * room that only gets its candidate from the phone thread (joined by name) has none when this
     * ViewModel is created. */
    private val sendTarget = MutableStateFlow(contactPhoneCandidate to contactMatchKey)
    fun setSendTarget(candidate: String?, matchKey: String?) {
        sendTarget.value = candidate to matchKey
    }

    private val smsKeyFlow = MutableStateFlow(smsKey ?: localRoomKey(roomId))
    private val currentSmsKey: String? get() = smsKeyFlow.value
    fun setSmsKey(key: String?) {
        if (!isLocalRoom) smsKeyFlow.value = key
    }
    private val mmsPlaceholder = app.appContext.getString(R.string.sms_mms_placeholder)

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

    /** Feature request, Part B — see [VoiceNoteStaging]'s own doc on why this is a separate plain
     * class rather than fields directly on this ViewModel: it is the one piece of the staged-
     * voice-note flow a JVM unit test can exercise, since this ViewModel itself cannot be built
     * outside a running app (no Robolectric/mockk in this module — see that class's doc). */
    private val voiceNoteStaging = VoiceNoteStaging()

    override fun onCleared() {
        audioController.release()
        // Deliberately NOT discarding a staged voice note here (it used to): leaving the chat, a
        // rotation of the whole screen or the process being cleaned up must never delete audio
        // the owner has not chosen to discard. The note lives on disk in [VoiceCaptureController]'s
        // drafts folder and is staged again, from there, when this chat is opened next.
    }

    /** The other party is typing in this room (`m.typing`; only when the bridge forwards it), SPEC §684. */
    val otherTyping: StateFlow<Boolean> = app.engine.typingRooms.map { roomId in it }
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), false)

    val messages: StateFlow<List<ChatMessage>> =
        combine(
            app.engine.messages.map { it[roomId] ?: emptyList() },
            app.pendingSms.byKey,
            app.localSms.state.combine(smsKeyFlow) { st, key -> if (key == null || !st.active) emptyList() else st.messages.filter { it.key == key } }.distinctUntilChanged(),
            sendTarget,
        ) { matrix, pendingByKey, local, target ->
            // This phone's SMS merged read-only into the bridge's timeline: a message in both shows
            // once (the Matrix event), a phone-only one is marked `fromPhone`.
            val real = if (local.isEmpty()) matrix else SmsMerge.mergeConversation(roomId, matrix, local, mmsPlaceholder)
            val pending = target.second?.let { pendingByKey[it] }.orEmpty()
                .filterNot { p ->
                    // Also drops the overlay once the system has stored the sent SMS in the provider
                    // (a non-default app's send is recorded there within seconds); a failed provider
                    // row replaces it and shows its own failure marker.
                    SmsMerge.pendingIsCovered(p.body, p.timestampMillis, real, PENDING_SMS_DEDUPE_WINDOW_MILLIS)
                }
            if (pending.isEmpty()) real else (real + pending.map { it.toChatMessage(MY_SMS_SENDER_NAME) }).sortedBy { it.timestampMillis }
        }.stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), emptyList())

    /** The owner's TRUE Matrix identity — never the display-only [ChatMessage.mine] fallback (see
     * its own doc). Used only to gate editing (P3 feedback point 4): a message a ghost actually
     * sent can never be edited from here, however it is displayed. */
    val myUserId: String? = app.session.current()?.userId

    private val _ui = MutableStateFlow(ConversationUi())
    val ui: StateFlow<ConversationUi> = _ui.asStateFlow()

    init {
        if (!isLocalRoom) app.engine.markRead(roomId)
        markLocalRead()
        // Bug fix, the OTHER half of "mi restano notifiche come non lette": `MessaggiNotifier`
        // posts one notification per room that otherwise only ever clears on a TAP
        // (`setAutoCancel` — see its own doc) — clear it the moment this room is actually open,
        // same reasoning as the read receipt right above, not a separate concern.
        MessaggiNotifier.cancelFor(app.appContext, roomId)
    }

    /** Re-sends the read receipt AND re-clears this room's own notification (bug fix, real-device
     * report: "apro la chat, esco, mi restano notifiche come non lette" — [init]'s own calls
     * above only ever fire ONCE, at open, so a message that lands WHILE the chat is already
     * open — the common case in a busy group or broadcast channel, far more than in a quiet 1:1
     * — was never receipted (or had its notification cleared) again). Called again by
     * [ConversationScreen] whenever its own `messages` list grows while the screen is actually
     * visible (debounced there, a plain passthrough here — no debounce logic belongs in a
     * ViewModel whose [viewModelScope] outlives the Activity: collecting this list and marking it
     * read directly from here would receipt a message that arrived while the phone sits in a
     * pocket) and once more when the screen stops being visible or is left for good. A thin
     * wrapper, not duplicated logic — both calls are exactly what [init] already makes. */
    fun markReadNow() {
        if (!isLocalRoom) app.engine.markRead(roomId)
        markLocalRead()
        MessaggiNotifier.cancelFor(app.appContext, roomId)
    }

    /** The bridge is not delivering this conversation's SMS (see [SmsBridgeHealth]): the default
     * reply channel becomes native SMS. Re-evaluated once a minute while the screen is shown, since
     * "older than a few minutes" is about time passing, not only about new messages. */
    val bridgeLooksStale: StateFlow<Boolean> = combine(
        messages,
        kotlinx.coroutines.flow.flow { while (true) { emit(Unit); kotlinx.coroutines.delay(60_000) } },
    ) { msgs, _ -> currentSmsKey != null && SmsBridgeHealth.conversationLooksStale(msgs, System.currentTimeMillis()) }
        .distinctUntilChanged()
        .stateIn(viewModelScope, SharingStarted.WhileSubscribed(5_000), false)

    /** The phone's SMS of this conversation count as read (local mark only: the provider's own
     * `read` flag belongs to the default SMS app and this app never writes it). */
    private fun markLocalRead() {
        val key = currentSmsKey ?: return
        val latest = app.localSms.state.value.messages.filter { it.key == key }.maxOfOrNull { it.timestampMillis } ?: return
        app.localSmsRead.markRead(key, latest)
        SmsLocalNotifications.cancelFor(app.appContext, key)
    }

    // ── preferred login for an ambiguous portal (#268 follow-up) ────────────

    private val _preferredLoginLabel = MutableStateFlow<String?>(null)

    /** The resolved label of the ONE WhatsApp login actually sending in this room right now
     * (e.g. `"WA FR"`) — non-null only while [resolvePreferredLogin] was last called with more
     * than one own-source category AND `matrix-login-proxy` answered `"set"` for a login this
     * app can map back to one of them. `null` in every other case: not ambiguous, the proxy not
     * configured/unreachable, nobody has run `!wa set-preferred-login` yet (`"not_set"`), the
     * bridge's own invariant broken (`"ambiguous"`), or a `login_id` this app has no
     * [io.github.enricof64.eri.messaggi.domain.MessagingAccount] for. [MessaggiApp]'s own
     * `roomChannelLabel` falls back to [combinedAccountLabel] on `null` exactly the way that
     * function already falls back to [io.github.enricof64.eri.messaggi.domain.ChatRoom.displayName]
     * on ITS `null` — one fallback chain, never a second guess. */
    val preferredLoginLabel: StateFlow<String?> = _preferredLoginLabel.asStateFlow()

    /** Called by [MessaggiApp] whenever this room's own-source categories are (re)computed. The
     * matching/mapping logic itself is [resolvePreferredLoginLabel] (pure, unit-tested) — this is
     * only the network call + the "never half-guess" error handling around it: a no-op, clearing
     * any stale label, whenever [ownCategories] is not genuinely ambiguous (the overwhelming
     * majority of rooms, so this never fires a network call for an ordinary 1:1 or single-account
     * group); and [BrainApiException] (e.g. a non-primary profile's token getting 403
     * `scope.primary_only`) or any other exception (most commonly the proxy being unreachable)
     * both land on the same `null` [resolvePreferredLoginLabel] itself returns for every
     * non-`"set"` status — one fallback path, not two. */
    fun resolvePreferredLogin(ownCategories: Collection<ChatCategory>) {
        if (ownCategories.size <= 1) {
            _preferredLoginLabel.value = null
            return
        }
        viewModelScope.launch {
            _preferredLoginLabel.value = try {
                val result = app.repository.api().preferredLogin(roomId)
                resolvePreferredLoginLabel(ownCategories, app.engine.accounts.value, result)
            } catch (e: Exception) {
                null
            }
        }
    }

    private val _replyTarget = MutableStateFlow<ReplyTarget?>(null)

    /** The message the composer is replying to (swipe or «Rispondi»), or null. Held here, not in
     * the screen, so it survives rotation and applies to EVERY send kind (text, photo, voice note,
     * file, position) with no per-callback plumbing; consumed (cleared) by the next send. */
    val replyTarget: StateFlow<ReplyTarget?> = _replyTarget.asStateFlow()

    fun startReply(message: ChatMessage) { _replyTarget.value = ReplyTarget(message.eventId, message.sender) }

    fun cancelReply() { _replyTarget.value = null }

    private fun takeReply(): ReplyTarget? = _replyTarget.value.also { _replyTarget.value = null }

    private val _stagedAttachment = MutableStateFlow<StagedAttachment?>(null)

    /** The one picked/captured image or video currently staged for review (bug fix, real-device
     * report: "quando scatto un'immagine... invia immediatamente... invece dovrebbe tornare sul
     * messaggio" — a camera shot, and a gallery pick, both used to call [sendImage]/[sendVideo]
     * directly). Owned here, not a plain `remember` in [ConversationScreen] — same reasoning as
     * [audioController]'s own doc on why THAT moved to this ViewModel: an Activity recreation
     * (rotation) does not survive a `remember`, and a `ByteArray` this size cannot go through
     * `rememberSaveable` either — losing a just-taken photo on a rotation would be a worse
     * regression than the bug this fixes. */
    val stagedAttachment: StateFlow<StagedAttachment?> = _stagedAttachment.asStateFlow()

    fun stageImage(media: PickedMedia) {
        _stagedAttachment.value = StagedAttachment(media, isVideo = false)
    }

    fun stageVideo(media: PickedMedia) {
        _stagedAttachment.value = StagedAttachment(media, isVideo = true)
    }

    fun clearStagedAttachment() {
        _stagedAttachment.value = null
    }

    /** The just-recorded voice note currently staged for review (feature request, Part B — "in
     * WhatsApp ti dà la possibilità di scegliere se inviarlo, cancellarlo... prima di inviarlo"),
     * or `null` most of the time. See [VoiceNoteStaging]'s own doc; this ViewModel is purely a
     * thin, Matrix-aware front for it, same shape [stagedAttachment] already is for its own plain
     * `MutableStateFlow` field above (the one difference: that state lives directly on this
     * ViewModel, this one is delegated — see [voiceNoteStaging]'s own doc on why). */
    val stagedVoiceNote: StateFlow<StagedVoiceNote?> = voiceNoteStaging.staged

    init {
        // SPEC 496: a draft (finished, or interrupted by a call / lost audio focus / a killed
        // process) is persisted by [VoiceCaptureController]; present it again whenever this chat
        // is opened, and whenever a recording closes while it is open.
        val session = app.voiceCapture.session
        viewModelScope.launch(Dispatchers.IO) {
            runCatching { session.recover(roomId) }
            session.draftVersion.collect {
                if (voiceNoteStaging.staged.value == null) session.pendingDraft(roomId)?.let(voiceNoteStaging::stage)
            }
        }
    }

    /** "Resume" on the staged note: hands it to [start] (which opens a new recording segment on
     * top of it); if the microphone could not be opened the note goes back on screen untouched. */
    fun resumeStagedVoiceNote(start: (StagedVoiceNote) -> Boolean) {
        val note = voiceNoteStaging.takeForResume() ?: return
        if (!start(note)) voiceNoteStaging.stage(note)
    }

    /** Stages [file] (just returned by [io.github.enricof64.eri.messaggi.data.VoiceRecorder.stopAndFinish])
     * for review instead of sending it straight away — the other half of the bug this PR fixes
     * (the mic used to call [sendAudio]-equivalent logic directly on stop). */
    fun stageVoiceNote(file: File, durationMillis: Long) = voiceNoteStaging.stage(file, durationMillis)

    /** The owner chose "Discard": the staged audio and its on-disk draft are both deleted. */
    fun clearStagedVoiceNote() {
        voiceNoteStaging.discard()
        app.voiceCapture.session.draftConsumed(roomId)
    }

    /** Sends [stagedVoiceNote] (a no-op if there is none, or if a send/upload is already in
     * flight — same [launchMediaSend] guard every other media kind already gets). [VOICE_NOTE_FILENAME]/
     * [VOICE_NOTE_MIME_TYPE] are the exact values `ConversationHost` (`MessaggiApp.kt`) used to
     * pass to the old immediate-send [onSendAudio] callback, carried over verbatim — see
     * [io.github.enricof64.eri.messaggi.data.VoiceRecorder]'s own doc on why this specific
     * mimetype (not plain `audio/ogg`) is what makes mautrix-whatsapp advertise full ("level 2")
     * voice-note support. Bytes are read off [Dispatchers.IO], same as [fetchTranscript] below.
     * [VoiceNoteStaging.send] itself owns the "restore staged state on failure, delete the file on
     * success" discipline — see that function's own doc. */
    fun sendStagedVoiceNote() {
        val reply = takeReply()
        launchMediaSend {
        voiceNoteStaging.send { staged ->
            val bytes = withContext(Dispatchers.IO) { staged.file.readBytes() }
            app.engine.sendAudio(roomId, bytes, VOICE_NOTE_FILENAME, VOICE_NOTE_MIME_TYPE, staged.durationMillis, isVoice = true, replyTo = reply)
        }
        // Sent (send() throws on failure and keeps the staged note): the draft record can go.
        app.voiceCapture.session.draftConsumed(roomId)
        }
    }

    /** Sends [stagedAttachment] (a no-op if there is none) plus, if [caption] is non-blank, a
     * separate follow-up text message AFTER it — chosen over a caption field ON the media event
     * itself: `mediaMessageContent`'s own doc notes `body`/`filename` are sent as the SAME string
     * on purpose today, and neither bridge's own caption support was re-verified live this round
     * (unlike `locationSupported`/`fileSupported`, which were) — see this PR's own description.
     * A two-message send is the honest option here, never a caption silently dropped.
     *
     * Both sends happen in ONE [launchMediaSend] coroutine, image/video strictly BEFORE the text
     * — not [sendImage]/[send] called back-to-back from here, which would race two independent
     * [viewModelScope] coroutines against each other: the plain-text PUT has nothing to upload
     * first and can easily land before the media one finishes, putting the caption ABOVE the
     * photo instead of "sotto" it, exactly backwards from the real-device report this fixes. A
     * failed upload restores [stagedAttachment] (never silently drops the photo) and never sends
     * the orphaned caption at all — [launchMediaSend]'s own `catch` surfaces the error the same
     * way every other media send already does.
     *
     * Always sends through the normal bridge path, regardless of which "INVIA CON" chip happens
     * to be selected: the native-SMS bypass ([sendNative]) cannot carry an attachment at all
     * (plain `SmsManager` text only), and silently dropping the image to honour that selection
     * would be strictly worse than sending it through the one channel that actually can. */
    fun sendStagedAttachment(caption: String) {
        val staged = _stagedAttachment.value ?: return
        if (_ui.value.uploadingMedia || _ui.value.sending) return
        _stagedAttachment.value = null
        val text = caption.trim()
        val media = staged.media
        val reply = takeReply()
        launchMediaSend {
            try {
                if (staged.isVideo) {
                    app.engine.sendVideo(roomId, media.bytes, media.filename, media.mimeType, media.durationMillis, media.widthPx, media.heightPx, reply)
                } else {
                    app.engine.sendImage(roomId, media.bytes, media.filename, media.mimeType, media.widthPx, media.heightPx, reply)
                }
            } catch (e: Exception) {
                _stagedAttachment.value = staged
                throw e
            }
            if (text.isNotEmpty()) app.engine.send(roomId, text)
        }
    }

    /** [mentions] is the SUBSET of the composer's locally-tracked selections whose "@" text is
     * still actually present in [body] (see [io.github.enricof64.eri.messaggi.ui.activeMentions]'s
     * own doc — the composer filters before calling this, so a mention manually deleted from the
     * draft never reaches here as a stale entry). Empty keeps today's exact plain-text send (see
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.send]'s own doc). */
    fun send(body: String, mentions: List<RoomMention> = emptyList()) {
        val text = body.trim()
        if (isLocalRoom) { if (text.isNotEmpty()) rejectLocalRoom(); return }
        if (text.isEmpty() || _ui.value.sending) return
        _ui.value = _ui.value.copy(sending = true, error = null)
        val reply = takeReply()
        viewModelScope.launch {
            try {
                app.engine.send(roomId, text, mentions, reply)
                _ui.value = _ui.value.copy(sending = false)
            } catch (e: Exception) {
                if (reply != null && _replyTarget.value == null) _replyTarget.value = reply
                _ui.value = _ui.value.copy(
                    sending = false,
                    error = app.appContext.getString(R.string.send_failed),
                    unsentDraft = text,
                )
            }
        }
    }

    /** The composer has restored [ConversationUi.unsentDraft] into its field. */
    fun consumeUnsentDraft() {
        if (_ui.value.unsentDraft != null) _ui.value = _ui.value.copy(unsentDraft = null)
    }

    /** Current joined members of this room eligible for the composer's "@" mention autocomplete
     * — see [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.membersFor]'s own doc. A
     * thin, synchronous passthrough (no suspend needed: it is already an in-memory read on the
     * engine's side), called by [io.github.enricof64.eri.messaggi.ui.ConversationScreen] whenever
     * the draft changes, same as [canSendComposer] already is for every keystroke. */
    fun membersFor(): List<RoomMention> = app.engine.membersFor(roomId)

    /** Edits an already-sent message (P3 feedback point 4). [ConversationScreen] only ever offers
     * this for a message that passes its own `editable` check (true sender match, WhatsApp room,
     * inside the bridge's edit window) — this just forwards to the engine, same shape as [send]. */
    fun edit(eventId: String, newBody: String) {
        val text = newBody.trim()
        if (isLocalRoom || msgIsLocal(eventId)) return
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

    /** In-flight (eventId, key) pairs for [toggleReaction] — a tap-debounce, NOT the race
     * [MatrixSyncEngine.toggleReaction]'s own local-optimistic-flip already closes (that one
     * covers the window between a send/redact succeeding and its `/sync` echo landing; this one
     * covers the narrower window between tapping and that same call's own, possibly slow, network
     * round trip even STARTING to update local state at all). Keyed by the pair, not a single
     * in-flight flag, so reacting to two different messages (or two different emoji on the same
     * one) at once is never blocked by an unrelated in-flight tap. */
    private val reactionTogglesInFlight = mutableSetOf<Pair<String, String>>()

    /** Toggles this account's own reaction with [key] on [msg] (feature request: `m.reaction`
     * support — tapping an existing pill or a quick-react choice both land here, same action
     * either way: [MatrixSyncEngine.toggleReaction] is what actually decides send-vs-redact). A
     * failed call surfaces through [ui]'s own [ConversationUi.error], same user-visible channel
     * [send]/[edit] already use — never swallowed silently, but also never blocking the composer
     * (`sending`/`uploadingMedia` are deliberately left alone: a reaction is a much smaller, much
     * more frequent action than sending a whole message, and gating it behind the same flags would
     * make a slow in-flight send also block reacting to an unrelated older message). */
    fun toggleReaction(msg: ChatMessage, key: String) {
        if (isLocalRoom || msg.fromPhone) return
        val pending = msg.eventId to key
        if (pending in reactionTogglesInFlight) return
        reactionTogglesInFlight += pending
        viewModelScope.launch {
            try {
                app.engine.toggleReaction(roomId, msg.eventId, key)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(error = e.message)
            } finally {
                reactionTogglesInFlight -= pending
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
        if (isLocalRoom) { rejectLocalRoom(); return }
        if (_ui.value.uploadingMedia || _ui.value.sending) return
        _ui.value = _ui.value.copy(uploadingMedia = true, error = null)
        viewModelScope.launch {
            try {
                body()
                _ui.value = _ui.value.copy(uploadingMedia = false)
            } catch (e: Exception) {
                // A blank message (an exception with no text) used to leave the error line empty or showing «null».
                _ui.value = _ui.value.copy(uploadingMedia = false, error = e.message?.takeIf { it.isNotBlank() } ?: app.appContext.getString(R.string.media_send_failed))
            }
        }
    }

    /** [bytes] is already read from the picked `Uri` and already checked against
     * [maxUploadSizeBytes] by the caller ([io.github.enricof64.eri.messaggi.ui.MediaPicking]) —
     * this is purely the "hand it to the engine" step. */
    fun sendImage(bytes: ByteArray, filename: String, mimeType: String, widthPx: Int?, heightPx: Int?) =
        launchMediaSend { val r = takeReply(); app.engine.sendImage(roomId, bytes, filename, mimeType, widthPx, heightPx, r) }

    fun sendVideo(bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, widthPx: Int?, heightPx: Int?) =
        launchMediaSend { val r = takeReply(); app.engine.sendVideo(roomId, bytes, filename, mimeType, durationMillis, widthPx, heightPx, r) }

    fun sendAudio(bytes: ByteArray, filename: String, mimeType: String, durationMillis: Long?, isVoice: Boolean) =
        launchMediaSend { val r = takeReply(); app.engine.sendAudio(roomId, bytes, filename, mimeType, durationMillis, isVoice, r) }

    // ── GIFs and stickers ──

    private val _gifsAvailable = MutableStateFlow(false)

    /** The server has GIF search switched on (brain-assist `GIF_PROVIDER` + key). `false` until known, and for good
     * when it answers 404/501 or ERI is not linked: the GIF tab is then simply not offered. */
    val gifsAvailable: StateFlow<Boolean> = _gifsAvailable.asStateFlow()

    init {
        if (!isLocalRoom) {
            viewModelScope.launch {
                val status = try { app.repository.api().gifsStatus() } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
                _gifsAvailable.value = status != null
                gifServerUpload = status?.serverUpload == true
            }
        }
    }

    /** The server can download a picked GIF and upload it to the homeserver itself (SPEC §708). */
    private var gifServerUpload = false

    /** preview proxy path -> GIF id, so a preview can be cached on disk under a key that outlives the one-hour token. */
    private val gifPreviewKeys = java.util.concurrent.ConcurrentHashMap<String, String>()

    suspend fun gifPage(query: String): List<GifItem> {
        val api = app.repository.api()
        val items = (if (query.isBlank()) api.gifsTrending() else api.gifsSearch(query.trim().take(50))).items
        items.forEach { if (it.id.isNotBlank()) gifPreviewKeys[it.previewUrl] = it.id }
        // Start every preview now (bounded, see [gifPreviewGate]) so the grid fills while it is still laying out.
        viewModelScope.launch { items.map { async { gifPreview(it.previewUrl) } }.awaitAll() }
        return items
    }

    private val gifPreviewCache = object : LinkedHashMap<String, ByteArray>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, ByteArray>?): Boolean = size > 120
    }

    /** At most this many preview downloads at once over the phone's network. */
    private val gifPreviewGate = kotlinx.coroutines.sync.Semaphore(6)
    private val gifPreviewDir by lazy { java.io.File(app.appContext.cacheDir, "gif-previews").apply { mkdirs() } }
    private var gifPreviewWrites = 0

    /** A GIF's small preview: memory, then the disk cache (kept across searches and restarts), then brain-assist's proxy
     * (bounded parallelism), or `null`. */
    suspend fun gifPreview(path: String): ByteArray? {
        synchronized(gifPreviewCache) { gifPreviewCache[path] }?.let { return it }
        val key = gifPreviewKeys[path]?.filter { it.isLetterOrDigit() }?.take(40)?.takeIf { it.isNotEmpty() }
        val onDisk = key?.let { java.io.File(gifPreviewDir, "$it.prev") }
        if (onDisk != null) {
            val cached = withContext(Dispatchers.IO) { runCatching { if (onDisk.isFile) onDisk.readBytes().also { onDisk.setLastModified(System.currentTimeMillis()) } else null }.getOrNull() }
            if (cached != null) { synchronized(gifPreviewCache) { gifPreviewCache[path] = cached }; return cached }
        }
        return try {
            val bytes = gifPreviewGate.withPermit { app.repository.api().gifBytes(path) }
            synchronized(gifPreviewCache) { gifPreviewCache[path] = bytes }
            if (onDisk != null) withContext(Dispatchers.IO) { runCatching { onDisk.writeBytes(bytes) }; trimGifPreviewDir() }
            bytes
        } catch (e: CancellationException) { throw e } catch (e: Exception) { null }
    }

    /** Keeps the disk cache at most ~400 files / 40 MB, dropping the least recently used. */
    private fun trimGifPreviewDir() {
        if (++gifPreviewWrites % 20 != 0) return
        val files = gifPreviewDir.listFiles()?.sortedByDescending { it.lastModified() } ?: return
        var total = 0L
        files.forEachIndexed { i, f -> total += f.length(); if (i >= 400 || total > 40L * 1024 * 1024) f.delete() }
    }

    private val _gifSending = MutableStateFlow(false)

    /** A GIF is being fetched/sent: the chat shows a local «Invio GIF…» bubble with a cancel button. */
    val gifSending: StateFlow<Boolean> = _gifSending.asStateFlow()
    private var gifJob: kotlinx.coroutines.Job? = null

    /** «Annulla» on the sending bubble: drops the transfer in flight (nothing was sent yet while it shows). */
    fun cancelGif() { gifJob?.cancel() }

    /** Sends [item]: its bytes come through brain-assist's proxy (the phone never talks to the provider) and go up as
     * an ordinary photo/video of this chat. */
    fun sendGif(item: GifItem, preferVideo: Boolean = false) {
        if (isLocalRoom) { rejectLocalRoom(); return }
        if (_ui.value.uploadingMedia || _ui.value.sending || gifJob?.isActive == true) return
        _ui.value = _ui.value.copy(uploadingMedia = true, error = null)
        _gifSending.value = true
        gifJob = viewModelScope.launch {
            try {
                sendGifNow(item, preferVideo)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(error = gifErrorText(e))
            } finally {
                _gifSending.value = false
                _ui.value = _ui.value.copy(uploadingMedia = false)
            }
        }
    }

    private suspend fun sendGifNow(item: GifItem, preferVideo: Boolean) {
        // SPEC §708: WhatsApp turns every GIF into an mp4 anyway, so send the mp4 (often 5-10x smaller) there.
        val mp4 = if (preferVideo) item.urls["mp4"] else null
        val path = mp4 ?: item.url
        val mime = if (mp4 != null) "video/mp4" else item.mime
        val name = gifFileName(item.id, mime)
        val isVideo = gifMessageType(mime) == "m.video"
        val limit = app.engine.maxUploadSizeBytes()
        val t0 = android.os.SystemClock.elapsedRealtime()
        if (gifServerUpload) {
            // The server fetches it and puts it on the homeserver: the phone then sends only the event.
            val up = try { app.repository.api().gifUpload(path) } catch (e: CancellationException) { throw e } catch (e: Exception) {
                android.util.Log.d(GIF_TAG, "server upload failed (${e.javaClass.simpleName}); falling back to the phone"); null
            }
            if (up != null) {
                if (up.size > limit) throw GifTooBigException(limit)
                val t1 = android.os.SystemClock.elapsedRealtime()
                val content = mediaMessageContent(
                    if (isVideo) "m.video" else "m.image", up.mxc, name, mime, up.size, item.width, item.height, null, isGif = isVideo,
                )
                app.engine.sendForwardedContent(roomId, content, takeReply())
                val t2 = android.os.SystemClock.elapsedRealtime()
                android.util.Log.d(GIF_TAG, "server upload=${t1 - t0}ms event=${t2 - t1}ms bytes=${up.size} mime=$mime")
                return
            }
        }
        val bytes = app.repository.api().gifBytes(path)
        val t1 = android.os.SystemClock.elapsedRealtime()
        if (bytes.size > limit) throw GifTooBigException(limit)
        val r = takeReply()
        // SPEC §707: an mp4 GIF goes up as a video carrying the GIF flags, so a WhatsApp receiver sees a GIF.
        if (isVideo) app.engine.sendVideo(roomId, bytes, name, mime, null, item.width, item.height, r, isGif = true)
        else app.engine.sendImage(roomId, bytes, name, mime, item.width, item.height, r)
        val t2 = android.os.SystemClock.elapsedRealtime()
        android.util.Log.d(GIF_TAG, "download=${t1 - t0}ms upload+send=${t2 - t1}ms bytes=${bytes.size} mime=$mime")
    }

    private fun gifErrorText(e: Exception): String {
        val ctx = app.appContext
        return when (classifyGifFailure(e)) {
            GifFailure.EXPIRED -> ctx.getString(R.string.gif_error_expired)
            GifFailure.DOWNLOAD -> ctx.getString(R.string.gif_error_download)
            GifFailure.OFFLINE -> ctx.getString(R.string.gif_error_offline)
            GifFailure.TOO_BIG -> ctx.getString(R.string.gif_error_too_big, ((e as? GifTooBigException)?.limitBytes ?: DEFAULT_GIF_LIMIT_BYTES) / (1024 * 1024))
            GifFailure.REFUSED -> ctx.getString(R.string.gif_error_refused)
            GifFailure.OTHER -> ctx.getString(R.string.gif_error_other, e.message.orEmpty().take(120))
        }
    }

    /** Sends one of the built-in emoji stickers: [asStickerEvent] true on WhatsApp chats (a real sticker), else a picture. */
    fun sendEmojiSticker(emoji: String, asStickerEvent: Boolean) {
        if (isLocalRoom) { rejectLocalRoom(); return }
        launchMediaSend {
            val png = withContext(Dispatchers.Default) { EmojiStickerRenderer.render(emoji) }
            val code = emoji.codePoints().toArray().joinToString("-") { Integer.toHexString(it) }
            app.engine.sendSticker(roomId, png, "sticker-$code.png", emoji, "image/png", EmojiStickerRenderer.SIZE_PX, asStickerEvent)
        }
    }

    fun sendLocation(latitude: String, longitude: String) =
        launchMediaSend { val r = takeReply(); app.engine.sendLocation(roomId, latitude, longitude, r) }

    /** Restyle stage 3, Part B point 1: a generic file/PDF attachment — same upload+send wrapper
     * as [sendImage]/[sendVideo]/[sendAudio], just for `m.file`. */
    fun sendFile(bytes: ByteArray, filename: String, mimeType: String) =
        launchMediaSend { val r = takeReply(); app.engine.sendFile(roomId, bytes, filename, mimeType, r) }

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
        val (candidate, matchKey) = sendTarget.value
        if (text.isEmpty()) return
        if (candidate == null || matchKey == null) {
            // Never lose a typed message silently: the composer already cleared the draft.
            showError(app.appContext.getString(R.string.sms_no_number_to_reply))
            return
        }
        val e164 = PhoneNumbers.toE164(candidate) ?: candidate
        val localId = app.pendingSms.add(matchKey, text)
        NativeSmsSender.send(app.appContext, channel.subscriptionId, e164, text) { success ->
            app.pendingSms.updateState(matchKey, localId, if (success) PendingSms.State.SENT else PendingSms.State.FAILED)
        }
    }

    /** «Inoltra»: sends [body] (plain text) to ANOTHER chat [target] through that chat's normal send
     * path — a phone-only SMS conversation goes out as a native SMS (the same SIM rule the composer
     * uses), anything else through the Matrix engine (the bridge turns it into WhatsApp/SMS/RCS).
     * Failures surface in this conversation's error line, never silently. */
    fun forward(target: ChatRoom, body: String) {
        val text = body.trim()
        if (text.isEmpty()) return
        if (isLocalRoomId(target.roomId)) {
            val ctx = app.appContext
            val candidate = target.contactPhoneCandidate
            val matchKey = candidate?.let { PhoneNumbers.matchKey(it) ?: target.smsKey?.takeIf { k -> k.startsWith("s:") } }
            val channel = NativeSmsSims.channelForThread(ctx, app.localSms.state.value.messages.lastOrNull { it.key == target.smsKey }?.subscriptionId)
            when {
                candidate == null || matchKey == null || channel == null -> showError(ctx.getString(R.string.sms_no_number_to_reply))
                ContextCompat.checkSelfPermission(ctx, Manifest.permission.SEND_SMS) != PackageManager.PERMISSION_GRANTED ->
                    showError(ctx.getString(R.string.sms_send_permission_denied))
                else -> {
                    val e164 = PhoneNumbers.toE164(candidate) ?: candidate
                    val localId = app.pendingSms.add(matchKey, text)
                    NativeSmsSender.send(ctx, channel.subscriptionId, e164, text) { success ->
                        app.pendingSms.updateState(matchKey, localId, if (success) PendingSms.State.SENT else PendingSms.State.FAILED)
                    }
                }
            }
            return
        }
        viewModelScope.launch {
            try {
                app.engine.send(target.roomId, text, emptyList(), null)
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(error = e.message)
            }
        }
    }

    /** «Inoltra» of one or several messages: texts and attachments, in chat order, one after the other (a single coroutine,
     * so a slow network cannot swap two of them). A phone-only SMS target goes through [forward]. */
    fun forwardMessages(target: ChatRoom, messages: List<ChatMessage>) {
        val plan = planForward(messages, target)
        if (plan.items.isEmpty()) return
        if (isLocalRoomId(target.roomId)) {
            // No MMS sender in this app: only the texts go (the plan already counted the skipped attachments).
            plan.items.filterIsInstance<ForwardItem.Text>().forEach { forward(target, it.text) }
            return
        }
        viewModelScope.launch {
            try {
                for (item in plan.items) {
                    when (item) {
                        is ForwardItem.Text -> app.engine.send(target.roomId, item.text.trim(), emptyList(), null)
                        // Same mxc:// file, nothing re-uploaded; no «forwarded» marker.
                        is ForwardItem.Media -> forwardedMediaContent(item.message)?.let { app.engine.sendForwardedContent(target.roomId, it) }
                    }
                }
            } catch (e: Exception) {
                _ui.value = _ui.value.copy(error = e.message)
            }
        }
    }

    /** Deletes [messages] (own, real Matrix events only — the screen already checked with
     * [io.github.enricof64.eri.messaggi.domain.selectionCanDelete]); they leave the list when the
     * redaction echoes back on sync. */
    fun deleteMessages(messages: List<ChatMessage>) {
        if (isLocalRoom) return
        viewModelScope.launch {
            for (m in messages) {
                if (m.fromPhone || m.eventId.startsWith("local-sms")) continue
                try {
                    app.engine.redactMessage(roomId, m.eventId)
                } catch (e: Exception) {
                    _ui.value = _ui.value.copy(error = e.message)
                    break
                }
            }
        }
    }

    fun loadOlder() {
        // A conversation opened by the person: bring its whole phone thread in (the list only
        // reads a recent window).
        currentSmsKey?.let { key ->
            app.localSms.state.value.messages.filter { it.key == key }.map { it.threadId }.distinct().forEach(app.localSms::loadThread)
        }
        if (isLocalRoom) return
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

    /** One more older page for the in-conversation search. `true` = there may be more history, `false` =
     * nothing left (or a failure): the search then stops paging. A phone-only SMS conversation brings its
     * whole thread in from the local cache ([loadOlder]'s own first step) and has nothing to page. Shares
     * the [ConversationUi.loadingOlder] flag with [loadOlder] so the two never fetch the same page twice. */
    suspend fun loadOlderForSearch(): Boolean {
        currentSmsKey?.let { key ->
            app.localSms.state.value.messages.filter { it.key == key }.map { it.threadId }.distinct().forEach(app.localSms::loadThread)
        }
        if (isLocalRoom) return false
        while (_ui.value.loadingOlder) kotlinx.coroutines.delay(100)
        _ui.value = _ui.value.copy(loadingOlder = true)
        return try {
            app.engine.loadOlder(roomId)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            false
        } finally {
            _ui.value = _ui.value.copy(loadingOlder = false)
        }
    }

    // ── on-demand transcription + summaries (roadmap item 5) ─────────────────

    private val aiStore = MessageAiStore(app.appContext)

    // Starts from what was transcribed/summarised in earlier visits to this chat (see [MessageAiStore]).
    private val _messageAi = MutableStateFlow<Map<String, MessageAiState>>(
        aiStore.loadAll().mapValues { MessageAiState.Done(transcript = it.value.transcript, summary = it.value.summary) },
    )

    /** Transcript/summary state per message `event_id` — cached client-side for the lifetime of
     * this screen/ViewModel (see [MessageAiState]'s own doc), same "ViewModel-held, not re-fetched
     * on recomposition" convention [stagedAttachment] above already follows. */
    val messageAi: StateFlow<Map<String, MessageAiState>> = _messageAi.asStateFlow()

    private fun setMessageAi(eventId: String, state: MessageAiState) {
        _messageAi.update { it + (eventId to state) }
        if (state is MessageAiState.Done && !state.busy && state.failure == null) {
            aiStore.save(eventId, StoredAiResult(state.transcript, state.summary))
        }
    }

    private fun isBusy(eventId: String): Boolean = when (val st = _messageAi.value[eventId]) {
        is MessageAiState.Loading -> true
        is MessageAiState.Done -> st.busy
        else -> false
    }

    /** Marks an action as running, keeping any result the message already has. */
    private fun beginAi(eventId: String) {
        val prev = doneOf(eventId)
        setMessageAi(eventId, prev?.copy(busy = true, failure = null) ?: MessageAiState.Loading)
    }

    /** Marks an action as failed, keeping any result the message already has. */
    private fun failAi(eventId: String, code: String, forTranscript: Boolean) {
        val prev = doneOf(eventId)
        setMessageAi(eventId, prev?.copy(busy = false, failure = AiFailure(code, forTranscript)) ?: MessageAiState.Failed(code))
    }

    /** "Trascrivi" on a voice-note bubble (roadmap item 5): [msg]'s own cached local file (already
     * downloaded by [AudioBubble] itself to make playback work — see [MediaFileCache]'s own doc —
     * so this never re-downloads it), sent to `POST /v1/messaging/transcribe`. A no-op while
     * already [MessageAiState.Loading] for this event (double-tap debounce) or with no media url
     * at all. Server-side cached by (profile, event_id, content hash), so a re-tap of an already
     * transcribed bubble is a cheap, safe re-fetch — but this still only re-runs it on an explicit
     * tap, never automatically. */
    fun transcribe(msg: ChatMessage) {
        val mxcUrl = msg.mediaUrl ?: return
        if (isBusy(msg.eventId)) return
        beginAi(msg.eventId)
        viewModelScope.launch {
            try {
                val transcript = fetchTranscript(msg, mxcUrl)
                setMessageAi(msg.eventId, MessageAiState.Done(transcript = transcript, summary = doneOf(msg.eventId)?.summary))
            } catch (e: BrainApiException) {
                failAi(msg.eventId, e.code, true)
            } catch (e: Exception) {
                failAi(msg.eventId, "error", true)
            }
        }
    }

    /** "Riassumi" on a long TEXT message (roadmap item 5): [text] is that message's own body,
     * [eventId] its `event_id` — a one-line wrapper over `POST /v1/messaging/summarize`, same
     * debounce/caching rules as [transcribe]. */
    /** A phone-only SMS conversation has no Matrix room: say so instead of silently doing nothing. */
    private fun rejectLocalRoom() {
        _ui.value = _ui.value.copy(error = app.appContext.getString(R.string.sms_phone_only_unsupported))
    }

    /** Shows [message] in the conversation's error line (e.g. the SMS permission was refused). */
    fun showError(message: String) {
        _ui.value = _ui.value.copy(error = message)
    }

    private fun msgIsLocal(eventId: String) = eventId.startsWith("local-sms:")

    fun summarizeText(eventId: String, text: String) {
        if (msgIsLocal(eventId)) return // a phone SMS never goes to a server
        if (text.isBlank() || isBusy(eventId)) return
        beginAi(eventId)
        viewModelScope.launch {
            try {
                val summary = app.repository.api().summarizeMessage(eventId, text.take(MAX_SUMMARIZE_INPUT_CHARS))
                setMessageAi(eventId, MessageAiState.Done(transcript = doneOf(eventId)?.transcript, summary = summary))
            } catch (e: BrainApiException) {
                failAi(eventId, e.code, false)
            } catch (e: Exception) {
                failAi(eventId, "error", false)
            }
        }
    }

    /** "Riassumi" on a long VOICE NOTE (roadmap item 5): if [msg] already has a transcript (the owner
     * tapped "Trascrivi" first), this just summarizes it. Otherwise — the "tap Riassumi directly
     * on a not-yet-transcribed long voice note" case the PR description calls out as an explicit
     * judgment call — it silently CHAINS transcribe then summarize under ONE [MessageAiState.Loading],
     * rather than making the owner tap twice: a voice note has no text to summarize until it has been
     * transcribed anyway, so a single combined action reads as "Riassumi" doing the one sensible
     * thing, not two separate steps bolted together. */
    fun summarizeVoiceNote(msg: ChatMessage) {
        if (isBusy(msg.eventId)) return
        val existingTranscript = doneOf(msg.eventId)?.transcript
        if (existingTranscript != null) {
            summarizeText(msg.eventId, existingTranscript)
            return
        }
        val mxcUrl = msg.mediaUrl ?: return
        beginAi(msg.eventId)
        viewModelScope.launch {
            try {
                val transcript = fetchTranscript(msg, mxcUrl)
                val summary = app.repository.api().summarizeMessage(msg.eventId, transcript.take(MAX_SUMMARIZE_INPUT_CHARS))
                setMessageAi(msg.eventId, MessageAiState.Done(transcript = transcript, summary = summary))
            } catch (e: BrainApiException) {
                failAi(msg.eventId, e.code, false)
            } catch (e: Exception) {
                failAi(msg.eventId, "error", false)
            }
        }
    }

    private fun doneOf(eventId: String): MessageAiState.Done? = _messageAi.value[eventId] as? MessageAiState.Done

    // ── chat assist panel: Riassunto / Chiedi a ERI / Bozza di risposta ──────

    private val _chatAssist = MutableStateFlow<ChatAssistState>(ChatAssistState.Idle)

    /** The ONE in-flight/last chat-assist action's state — see [ChatAssistState]'s own doc on why
     * this is a single property, not a per-action map. */
    val chatAssist: StateFlow<ChatAssistState> = _chatAssist.asStateFlow()

    /** Guards [_chatAssist] against a slow "Chiedi a ERI" (measured ~57s, `messaging.py`'s own
     * doc) landing AFTER a fast "Riassumi" fired later and overwriting its result — only ONE of
     * the three actions is ever meant to be in flight at a time (one menu, one choice), so
     * starting a new one always cancels whatever the previous one left running. */
    private var chatAssistJob: Job? = null

    private fun runChatAssist(block: suspend () -> String) {
        chatAssistJob?.cancel()
        _chatAssist.value = ChatAssistState.Loading
        chatAssistJob = viewModelScope.launch {
            try {
                _chatAssist.value = ChatAssistState.Done(block())
            } catch (e: CancellationException) {
                throw e
            } catch (e: BrainApiException) {
                _chatAssist.value = ChatAssistState.Failed(e.code)
            } catch (e: Exception) {
                _chatAssist.value = ChatAssistState.Failed("error")
            }
        }
    }

    /** "Riassumi": summarizes [messages]' own current recent window. A no-op on an empty
     * conversation (the server's `messages` field is `min_length=1` — [PendingComposeHost]'s own
     * "no room yet" screen reuses [ConversationScreen] with nothing loaded yet, see that screen's
     * own call site; there is nothing there to summarize, so this silently does nothing rather
     * than firing a call that can only 422). */
    fun summarizeChat() {
        if (messages.value.none { !it.fromPhone }) return
        runChatAssist { app.repository.api().chatSummary(buildChatAssistMessages(messages.value)) }
    }

    /** "Chiedi a ERI": [question] is the free-form question typed in the panel — same 1-2000 char
     * cap as the server's own `ChatAskBody.question`, clipped client-side so an over-long question
     * truncates instead of 422ing the whole call. A no-op on a blank question or an empty
     * conversation (same reasoning as [summarizeChat]'s own doc). */
    fun askEri(question: String) {
        val q = question.trim()
        if (q.isBlank() || messages.value.none { !it.fromPhone }) return
        runChatAssist { app.repository.api().chatAsk(buildChatAssistMessages(messages.value), q.take(2_000)) }
    }

    /** "Bozza di risposta": [instruction] is the optional steering text ("più breve", "dì che non
     * posso venire") — blank/null is sent as `null`, never an empty string (the server's own
     * `instruction` field is optional, and an empty string there would read as "an instruction
     * that says nothing" rather than "no instruction given"). TEXT ONLY: nothing here ever sends
     * anything — [ConversationScreen]'s own "Usa questa bozza" action is what loads the result
     * into the composer, and only on an explicit tap. */
    fun draftReply(instruction: String?) {
        if (messages.value.none { !it.fromPhone }) return
        val steer = instruction?.trim()?.take(1_000)?.takeIf { it.isNotEmpty() }
        runChatAssist { app.repository.api().chatDraftReply(buildChatAssistMessages(messages.value), steer) }
    }

    /** Cancels whatever chat-assist action is in flight and resets the panel to [ChatAssistState.Idle]
     * — called when [ConversationScreen] opens a DIFFERENT one of the three actions (so it never
     * flashes the previous action's stale result/loading state before its own call starts) and
     * when the panel's own card/dialog is dismissed. */
    fun resetChatAssist() {
        chatAssistJob?.cancel()
        chatAssistJob = null
        _chatAssist.value = ChatAssistState.Idle
    }

    /** Shared by [transcribe] and [summarizeVoiceNote]'s own chain — reads [mxcUrl]'s local file
     * (downloading it first if [AudioBubble] has not already, same [MediaFileCache.fileFor] it
     * uses) off the main thread, then calls `POST /v1/messaging/transcribe` with the active ERI
     * profile's client ([BrainRepository.api], SPEC: the same bearer every other brain-assist call
     * in this app already uses). Throws [BrainApiException] (`no_profile`/`no_token` if ERI is not
     * linked at all — ERI linking is optional in this app, SPEC §0) on any failure; callers map it
     * to [MessageAiState.Failed]. */
    private suspend fun fetchTranscript(msg: ChatMessage, mxcUrl: String): String {
        val file = app.mediaFiles.fileFor(mxcUrl) ?: throw BrainApiException(0, "media_unavailable", "Voice note file unavailable")
        val bytes = withContext(Dispatchers.IO) { file.readBytes() }
        val mime = msg.mediaMimeType?.takeIf { it.isNotBlank() } ?: "audio/ogg"
        val extension = mime.substringAfter('/').takeIf { it.isNotBlank() && it.length <= 5 } ?: "ogg"
        val fileName = msg.mediaFilename?.takeIf { it.isNotBlank() } ?: "voice-note.$extension"
        return app.repository.api().transcribeMessage(msg.eventId, bytes, mime, fileName)
    }
}

/** One picked/captured image or video staged for review (bug fix: FIX 5 — see
 * [ConversationViewModel.stagedAttachment]'s own doc). */
data class StagedAttachment(val media: PickedMedia, val isVideo: Boolean)

private const val GIF_TAG = "MessaggiGif"
private const val DEFAULT_GIF_LIMIT_BYTES = 50L * 1024 * 1024
