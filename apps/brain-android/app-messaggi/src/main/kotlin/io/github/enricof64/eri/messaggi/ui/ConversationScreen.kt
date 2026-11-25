package io.github.enricof64.eri.messaggi.ui

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.EmojiEmotions
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.RadioButtonUnchecked
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.KeyboardArrowUp
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.CameraAlt
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Fullscreen
import androidx.compose.material.icons.rounded.FullscreenExit
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PermMedia
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.PlayArrow
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import android.content.pm.PackageManager
import android.Manifest
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.foundation.text.KeyboardActions
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.scale
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.FileOpening
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.LocationFetcher
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.PdfThumbnailLoader
import io.github.enricof64.eri.messaggi.data.StaticMapLoader
import io.github.enricof64.eri.messaggi.data.VoiceCaptureController
import io.github.enricof64.eri.messaggi.data.VoiceCapturePhase
import io.github.enricof64.eri.messaggi.data.VoiceCaptureState
import io.github.enricof64.eri.messaggi.data.keepScreenOnFor
import io.github.enricof64.eri.messaggi.data.WaveformExtractor
import io.github.enricof64.eri.messaggi.domain.ChatCategory
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.MessageMenuEntry
import io.github.enricof64.eri.messaggi.domain.messageActionText
import io.github.enricof64.eri.messaggi.domain.messageMenuEntries
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.MessageReaction
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.fileDisplayName
import io.github.enricof64.eri.messaggi.domain.canForwardMessage
import io.github.enricof64.eri.messaggi.domain.canSelectMessage
import io.github.enricof64.eri.messaggi.domain.planForward
import io.github.enricof64.eri.messaggi.domain.selectedInOrder
import io.github.enricof64.eri.messaggi.domain.selectionCanDelete
import io.github.enricof64.eri.messaggi.domain.selectionText
import io.github.enricof64.eri.messaggi.domain.toggleSelection
import io.github.enricof64.eri.messaggi.domain.findSearchMatches
import io.github.enricof64.eri.messaggi.domain.firstPreviewUrl
import io.github.enricof64.eri.messaggi.domain.searchMatchRanges
import io.github.enricof64.eri.messaggi.domain.shouldLoadMoreForSearch
import io.github.enricof64.eri.messaggi.domain.stepSearchMatch
import io.github.enricof64.eri.messaggi.domain.mentionHighlightRanges
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.reducedMotion
import io.github.enricof64.eri.messaggi.domain.ReplyQuote
import io.github.enricof64.eri.messaggi.domain.ReplyTarget
import io.github.enricof64.eri.messaggi.domain.canReplyTo
import io.github.enricof64.eri.messaggi.domain.resolveReplyQuote
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.snap
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlin.math.sqrt
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** The bridge's own WhatsApp edit window (verified in `mautrix-whatsapp`'s `capabilities.go`:
 * `EditMaxAge = 15 * time.Minute`) — a client-side mirror of it, just to stop offering "Modifica"
 * on a message the bridge would reject anyway; the actual send can still fail server-side near
 * the edge of the window (clock skew, a slow tap), surfaced as the normal [onEdit] error. */
private const val EDIT_MAX_AGE_MILLIS = 15 * 60 * 1000L

/** Mirrors [io.github.enricof64.eri.messaggi.domain.PendingSms.toChatMessage]'s own
 * `"local-sms-$localId"` — the one way [MessageBubble] tells a real Matrix event apart from a
 * locally-synthesized native-SMS overlay bubble with no `event_id` a reaction could ever target. */
private const val LOCAL_SMS_EVENT_ID_PREFIX = "local-sms-"

/** WhatsApp's own default quick-reaction row (feature request: `m.reaction` support, long-press
 * picker) — a fixed, short set rather than a full emoji keyboard: this app family has no reusable
 * emoji-picker component to call into instead (checked `core/designsystem` and the other app
 * modules before building this), and the task's own stated scope is exactly this round, a "more"
 * entry only if a picker already existed elsewhere to reuse. */
internal val QUICK_REACTIONS = listOf("👍", "❤️", "😂", "😮", "😢", "🙏")

/** Debounce window for the "mark read again while the chat is already open" bug fix (see this
 * screen's own `LaunchedEffect` below) — long enough to coalesce a burst of several messages
 * arriving close together (a busy group) into one read receipt, short enough that Enrico reading
 * a single new message does not sit "unread" server-side for long. */
private const val MARK_READ_DEBOUNCE_MILLIS = 1_500L

/** Poll cadence for the live recording indicator (feature request, Part A point 2) — within the
 * task's own suggested "~100-150ms" range: fast enough that the amplitude dot/elapsed timer reads
 * as live, not a perceptibly separate 1x/sec tick, cheap enough that it is not worth a faster one
 * (`MediaRecorder.getMaxAmplitude()` is explicitly designed for exactly this kind of polling). */
private const val RECORDING_POLL_INTERVAL_MILLIS = 120L

/** One conversation: header, history (oldest first) with day separators, and a composer that can
 * send text, images/video, voice notes, locations, a generic file/PDF attachment and a camera
 * shot (restyle stage 3, DESIGN.md §3 "Chat" + Part B). New messages arrive on their own from the
 * sync loop (ERI Messaggi's single source of truth — see MatrixSyncEngine). The ERI summary card
 * and the Fold pane's "Rispondi con ERI" card are currently NOT rendered (bug fix round: both
 * promised an AI feature with no real backend behind it yet, see [ChatEriSummaryCard]'s own doc).
 *
 * [ChatMessage.mine] drives which side a bubble sits on — for DISPLAY only, see [ChatMessage]'s
 * own doc: editability ([editable]/[myUserId] below) deliberately does NOT reuse it, since a
 * ghost-attributed message must never become editable just because it is shown on the right.
 *
 * The list is laid out with `reverseLayout = true` (newest item at index 0, drawn at the
 * bottom) — the standard chat-UI layout, and not just a style choice: a normal top-to-bottom
 * `LazyColumn` keeps whatever is at index 0 pinned by its key, which here is the topmost day
 * separator whenever the conversation fits on screen or Enrico is scrolled to the top. Backfilled
 * pages from the *same calendar day* as the oldest known message get inserted *between* that
 * separator and the existing messages without moving it — so the view stayed pinned to the top
 * (verified against the actual bug: opening a long, busy group landed on the oldest *visible*
 * day instead of the latest message, and scrolling up jumped by a whole page at a time). With
 * `reverseLayout`, index 0 is the newest message and never moves when older pages are appended
 * at higher indices, so the bottom anchor is stable by construction, not by any trigger logic
 * here having to fight for it.
 */
@Composable
fun ConversationScreen(
    title: String,
    messages: List<ChatMessage>,
    sending: Boolean,
    error: String?,
    /** Enrico's TRUE Matrix identity (never [ChatMessage.mine]) — a message is only ever
     * offered for editing when `message.sender == myUserId`. */
    myUserId: String?,
    /** Whether this ROOM supports editing at all (P3 feedback point 4: WhatsApp only, never
     * SMS/RCS) — combined per-message with [myUserId] and [EDIT_MAX_AGE_MILLIS] below. */
    editable: Boolean,
    /** Whether the "Posizione" composer entry sends for real (P1 point 6: WhatsApp only).
     * Verified live, 2026-11-09, in each bridge's own advertised `com.beeper.room_features`:
     * mautrix-whatsapp declares `location_message: 2` (full support); mautrix-gmessages
     * (SMS/RCS) declares none at all. On a room where this is `false` the entry still shows
     * [R.string.location_unsupported] instead of silently sending an event that would just sit
     * in the room with nothing ever delivered to the other side — see
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.sendLocation]'s doc. */
    locationSupported: Boolean,
    /** Whether a generic `m.file`/PDF attachment (restyle stage 3, Part B) sends for real. Only
     * mautrix-whatsapp's own advertised capabilities were checked for voice/location this round
     * (2026-11-09) — `m.file` itself was NOT separately re-verified live, so this stays gated the
     * same honest way [locationSupported] already is (WhatsApp rooms only) rather than guessed
     * open for SMS/RCS. Tapping "Documento" on an unsupported room shows
     * [R.string.file_unsupported] instead of silently sending nothing. */
    fileSupported: Boolean = false,
    uploadingMedia: Boolean,
    onBack: () -> Unit,
    /** [List<RoomMention>] is whichever of [roomMembers] the composer's "@" autocomplete actually
     * selected AND are still present in the sent text (see [activeMentions]'s own doc) — empty
     * for an ordinary message, same payload-shape guarantee
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.send]'s own doc makes. */
    onSend: (String, List<RoomMention>) -> Unit,
    onLoadOlder: () -> Unit,
    onEdit: (eventId: String, newBody: String) -> Unit,
    /** Bug fix (real-device report: "quando scatto un'immagine... invia immediatamente...
     * invece dovrebbe tornare sul messaggio"): a picked/captured image or video lands here to be
     * STAGED for review, not sent straight away — see [stagedAttachment]'s own doc. Replaces the
     * earlier `onSendImage`/`onSendVideo` (both auto-sent). Default no-op so [PendingComposeHost]
     * (`attachmentsEnabled = false` there, so neither picker/camera entry point is even reachable)
     * and every preview below keep compiling unchanged. */
    onStageImage: (PickedMedia) -> Unit = {},
    onStageVideo: (PickedMedia) -> Unit = {},
    /** Feature request (real-device report: "appena clicco per fermare la registrazione lo invia
     * automaticamente, mentre in WhatsApp ti dà la possibilità di scegliere se inviarlo,
     * cancellarlo..."): a just-finished recording lands here to be STAGED for review, not sent
     * straight away — mirrors [onStageImage]/[onStageVideo] exactly. Default deletes the file (a
     * cache file with nothing to show it to — same honest limit [PendingComposeHost]'s own
     * `onSendAudio` default used to have: that lane carries plain text only, see this screen's own
     * doc on [attachmentsEnabled]) rather than leaking it. */
    onStageVoiceNote: (file: File, durationMillis: Long) -> Unit = { file, _ -> file.delete() },
    onSendLocation: (latitude: Double, longitude: Double) -> Unit,
    /** Restyle stage 3, Part B point 1: a generic file/PDF attachment, picked via
     * `ActivityResultContracts.OpenDocument()`. A no-op default so [fileSupported] staying
     * `false` (every call site this round except a real WhatsApp room) never needs to pass one. */
    onSendFile: (PickedMedia) -> Unit = {},
    /** The one image/video currently staged for review (bug fix — see
     * [ConversationViewModel.stagedAttachment]'s own doc), or `null` most of the time. */
    stagedAttachment: StagedAttachment? = null,
    onClearStagedAttachment: () -> Unit = {},
    /** Sends [stagedAttachment] plus, if the current draft is non-blank, a separate follow-up
     * text message — see [ConversationViewModel.sendStagedAttachment]'s own doc on why two
     * messages, not a caption field on the media event itself. */
    onSendStagedAttachment: (caption: String) -> Unit = {},
    /** The one voice note currently staged for review (feature request, Part B — see
     * [onStageVoiceNote]'s own doc), or `null` most of the time. Replaces the whole composer row
     * with [VoiceNoteReviewRow] while non-null — a voice note carries no caption (neither does a
     * real WhatsApp one), so there is nothing for the ordinary text composer to do underneath it,
     * unlike [stagedAttachment], which keeps the composer visible for exactly that reason. */
    stagedVoiceNote: StagedVoiceNote? = null,
    onClearStagedVoiceNote: () -> Unit = {},
    /** Sends [stagedVoiceNote] — no caption parameter (see that field's own doc on why). */
    onSendStagedVoiceNote: () -> Unit = {},
    /** "Resume" on a staged (paused / interrupted) voice note: the screen asks the permission first
     * if needed, then calls this with the function that opens a new recording segment on top of
     * the note — see [ConversationViewModel.resumeStagedVoiceNote]. */
    onResumeStagedVoiceNote: ((StagedVoiceNote) -> Boolean) -> Unit = {},
    /** Process-level voice capture (SPEC 496): owns the recorder so a rotation never loses audio.
     * `null` only in previews and the "no room yet" composer, where recording is unavailable. */
    voiceCapture: VoiceCaptureController? = null,
    /** The room a recording started here belongs to (a recording of another room is not shown). */
    voiceRoomId: String = "",
    /** Bug fix (the OTHER half of "apro la chat, esco, mi restano notifiche come non lette" —
     * see this screen's own `LaunchedEffect`/`DisposableEffect` below): re-sends the read receipt
     * whenever a new message lands while this screen is actually visible, and once more when it
     * stops being visible or is left for good. Default no-op so [PendingComposeHost] (no live
     * Matrix room behind it, nothing to mark read) keeps compiling unchanged. */
    onMarkRead: () -> Unit = {},
    maxUploadSizeBytes: suspend () -> Long,
    imageThumbnails: ImageThumbnailLoader,
    fullImages: FullImageLoader,
    mediaFiles: MediaFileCache,
    /** PDF-only preview thumbnail for [FileBubble] — see that function's own doc for the
     * download-before-preview decision this exists to serve. */
    pdfThumbnails: PdfThumbnailLoader,
    /** Static map thumbnail for [LocationBubble] (`m.location`, feature request 2026-11-11) — a
     * public OSM-based renderer, no Matrix auth involved (see [StaticMapLoader]'s own doc). */
    staticMaps: StaticMapLoader,
    /** Bug fix (post-v1.0.50): owned by [ConversationViewModel] now, not a plain `remember` here
     * — see that class's own doc on [ConversationViewModel.audioController] for why a rotation
     * used to stop playback. This screen is purely a consumer: it neither builds nor releases it
     * (the ViewModel's `onCleared` does that), just reads its play/pause/position state and
     * forwards taps to [AudioPlaybackController.toggle]/[AudioPlaybackController.seekTo] via
     * [MessageBubble]/[AudioBubble]. */
    audioController: AudioPlaybackController,
    /** `null` = the title is not tappable (no phone-shaped contact candidate for this room — see
     * [io.github.enricof64.eri.messaggi.domain.ChatRoom.contactPhoneCandidate]'s doc). */
    onTitleClick: (() -> Unit)?,
    /** Obj 2's "no Matrix room yet" screen (`PendingComposeHost`) uses this for a persistent "in
     * attesa" line under the title — `null` on every ordinary, already-synced room. */
    banner: String? = null,
    /** Pinned at the very top of the message area, after [banner] (the calendar card, SPEC §362). */
    topSlot: @Composable () -> Unit = {},
    // ── restyle stage 3, DESIGN.md §3 "Chat" header (defaults: PendingComposeHost's "no room
    // yet" screen, which has no avatar/badge/account to show — a plain back+title, same as
    // before this restyle). ──
    avatarMxc: String? = null,
    contactPhoneCandidate: String? = null,
    avatars: AvatarLoader? = null,
    /** Chats offered by the «Inoltra» picker (empty hides «Inoltra»); [onForwardMessages] sends the chosen messages there. */
    forwardRooms: List<ChatRoom> = emptyList(),
    /** GIF / sticker button: shown for Matrix chats with attachments ([gifsAvailable] adds the GIF tab, only when brain-assist has it). */
    gifStickerEnabled: Boolean = false,
    gifsAvailable: Boolean = false,
    onLoadGifs: suspend (String) -> List<io.github.enricof64.eri.shared.model.GifItem> = { emptyList() },
    onLoadGifPreview: suspend (String) -> ByteArray? = { null },
    onSendGif: (io.github.enricof64.eri.shared.model.GifItem) -> Unit = {},
    onSendSticker: (String) -> Unit = {},
    /** Link previews through the homeserver; `null` = off for this chat (setting off, end-to-end encrypted, or a phone-only SMS chat). */
    linkPreviews: io.github.enricof64.eri.messaggi.data.LinkPreviewLoader? = null,
    /** «Inoltra» (long press, or from the multi-selection): the chosen messages, in chat order, text and attachments. */
    onForwardMessages: (ChatRoom, List<ChatMessage>) -> Unit = { _, _ -> },
    /** Whether this chat lets the account delete its own messages (the bridge turns the redaction into «delete for everyone»). */
    deleteEnabled: Boolean = false,
    onDeleteMessages: (List<ChatMessage>) -> Unit = {},
    headerBadge: MessagingApp? = null,
    /** Precomputed "WA FR · +33 6 39 98 xx xx"-style line (short chip label + full number, see
     * [MessagingAppPresentation.shortChipLabel]) — computed by the caller ([ConversationHost]),
     * which already has the room's [io.github.enricof64.eri.messaggi.domain.ChatCategory] and
     * [io.github.enricof64.eri.messaggi.domain.ChatRoom.contactPhoneCandidate] at hand; this
     * screen stays a dumb display layer. `null` hides the line entirely. */
    headerSubtitle: String? = null,
    /** DESIGN.md §3: a call button next to the header orb. ERI Messaggi has no calling feature of
     * its own (it is a messaging bridge, not a dialer — `app-phone` is the calling app in this
     * family) — stays a no-op/TODO (unlike the orb right next to it, which this round wires for
     * real — see [chatAssist]'s own doc). */
    onCallClick: () -> Unit = {},
    /** DESIGN.md §4 restyle stage 5, Fold chat pane header only: the second outlined button
     * ("video" — same no-calling-feature honesty as [onCallClick], same no-op treatment). Unused
     * on the phone header ([ChatHeader], which has no video button at all per DESIGN.md §3). */
    onVideoClick: () -> Unit = {},
    /** DESIGN.md §4 restyle stage 5, Fold chat pane header only: the third outlined button (an
     * overflow menu) — no-op, same reasoning as [onCallClick]/[onVideoClick]. Unused on the phone
     * header. */
    onMenuClick: () -> Unit = {},
    /** DESIGN.md §3's header orb — "ERI on this chat" — now a real action sheet ("Riassumi" /
     * "Chiedi a ERI" / "Bozza di risposta", DESIGN.md's own "Call button, then orb 32" line) over
     * `brain-assist`'s `/v1/messaging/chat-*` endpoints, no longer the no-op/TODO this screen's
     * earlier doc described. [chatAssist] is [ConversationViewModel.chatAssist] — the ONE
     * in-flight/last action's state (see that property's own doc on why a single slot, not a
     * per-message map like [messageAi]). Defaulted to [ChatAssistState.Idle]/no-op lambdas so
     * [PendingComposeHost]'s "no room yet" screen (an empty [messages] list the server would 422
     * on — see [ConversationViewModel.summarizeChat]'s own guard) and every `@Preview` below keep
     * compiling unchanged; the ViewModel itself also silently no-ops on an empty conversation, so
     * tapping the menu there is inert rather than confusing. */
    chatAssist: ChatAssistState = ChatAssistState.Idle,
    onSummarizeChat: () -> Unit = {},
    onAskEri: (String) -> Unit = {},
    onDraftReply: (String?) -> Unit = {},
    onResetChatAssist: () -> Unit = {},
    // ── restyle stage 3 composer "INVIA CON" row (DESIGN.md §3) ──
    /** The room's own account chip label (e.g. "WA FR", "SMS/RCS") — `null` hides the whole row.
     * A Matrix room already fixes which bridge/account a message goes through (see
     * [ComposerChannel]'s own doc: that type is for picking a BRAND NEW room's account, not an
     * existing one's), so unlike "Nuovo messaggio" this is not a real choice among several
     * bridge logins — it is shown for the same "which account am I sending from" visibility
     * DESIGN.md asks for, selected by default and (for a WhatsApp room) the only chip at all. */
    roomChannelLabel: String? = null,
    roomChannelBadge: MessagingApp? = null,
    /** The ONE real alternative available inside an already-open room (restyle stage 3, Part B
     * wiring of an existing Obj 2 capability): bypass the bridge and send a plain SMS straight
     * through a specific SIM, exactly like the composer's own "SMS IT (solo SMS)" chip — `null`
     * on a WhatsApp room, or an SMS/RCS room with no Italian SIM active (see `NativeSmsSims`). */
    nativeSmsChannel: ComposerChannel.NativeSms? = null,
    selectedSendChannelId: String? = null,
    onSelectSendChannel: (String) -> Unit = {},
    onSendNative: (ComposerChannel.NativeSms, String) -> Unit = { _, _ -> },
    // ── restyle stage 3, Part B: attachments gate (PendingComposeHost's native-SMS-only lane
    // carries plain text and nothing else, same honest limit it already had before this round;
    // see ConversationHost/PendingComposeHost's own call sites). ──
    attachmentsEnabled: Boolean = true,
    /** Restyle stage 3: fed the ERI summary card (DESIGN.md §3), currently NOT rendered (bug fix
     * round — see this screen's own doc and [ChatEriSummaryCard]'s). Kept as a real parameter
     * (not removed) for when that card comes back: [initialUnreadCount] must be captured by the
     * caller BEFORE [ConversationViewModel.init]'s own `markRead` call zeroes the room's live
     * unread count (see `ConversationHost`'s own `remember(room.roomId)` snapshot), or it would
     * never reflect a real pre-open count at all — that capture-timing requirement does not go
     * away just because nothing currently reads this value inside this screen's body. */
    initialUnreadCount: Int = 0,
    /** DESIGN.md §4 restyle stage 5 — the Fold chat pane: a 72dp outlined-button header instead
     * of [ChatHeader]'s back-arrow one (there is nothing to go "back" to from in-pane — the rail
     * is always one tap away, and the list pane reappears on its own once this chat closes, see
     * [MessaggiApp]'s own `foldLayoutMode` doc for when it collapses instead of staying put), a 70%
     * bubble-width cap instead of 80% ([bubbleMaxWidth] below), and a 300dp voice bubble instead
     * of 250dp ([VOICE_BUBBLE_WIDTH]) — `false` (the phone/plain-wide presentation,
     * unchanged from before this stage) everywhere this isn't explicitly passed. */
    isFoldWidth: Boolean = false,
    /** "Focus on this chat" (PO bug report, Fold 8 unfolded): hides the rail (and, by then being
     * the only pane left over [WideLayout]'s collapsed list, see [MessaggiApp]'s own
     * `foldLayoutMode`) too, for a full-width, chrome-minimal reading view — applies at EVERY wide
     * width, not only [isFoldWidth] (see [foldLayoutMode]'s own doc on why it isn't gated on that).
     * [onToggleFocus] is nullable, not defaulted to a no-op: `null` is how the phone/narrow call
     * site (the only one with no rail to hide in the first place) tells both [ChatHeader] and
     * [FoldChatHeader] to skip the button entirely, rather than show one that visibly does
     * nothing. Backs the SAME button either header renders when non-null (expand when
     * [isFocusMode] is off, collapse when on) — one spot for both directions, not a separate
     * "exit" affordance, so there is exactly one place on screen Enrico ever has to look for it. */
    isFocusMode: Boolean = false,
    onToggleFocus: (() -> Unit)? = null,
    /** The current room's joined members eligible for the composer's "@" mention autocomplete
     * (feature request: "@" mention support) — see
     * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.membersFor]'s own doc. Empty on
     * [PendingComposeHost]'s "no room yet" screen (nothing to mention) and on a 1:1 with no other
     * member seen yet — never a crash either way, the autocomplete just has nothing to suggest. */
    roomMembers: List<RoomMention> = emptyList(),
    /** Roadmap item 5 (on-demand transcription + summary) — [messageAi] is
     * [ConversationViewModel.messageAi]'s whole map, read per-bubble in the items loop below
     * (keyed by `event_id`, defaulting to [MessageAiState.Idle] for every message with nothing in
     * flight/done/failed yet — the overwhelming majority). The three callbacks are the exact
     * three actions [MediaBubbles.kt]'s "Trascrivi"/"Riassumi" chips can trigger: a voice note's
     * own transcription, a voice note's summary (chains through transcription first if needed —
     * see [ConversationViewModel.summarizeVoiceNote]'s own doc), and a long text message's
     * summary. Defaulted to no-ops/empty so [PendingComposeHost] (no AI feature on that screen)
     * and every `@Preview` below keep compiling. */
    messageAi: Map<String, MessageAiState> = emptyMap(),
    onTranscribe: (ChatMessage) -> Unit = {},
    onSummarizeVoice: (ChatMessage) -> Unit = {},
    onSummarizeText: (eventId: String, text: String) -> Unit = { _, _ -> },
    /** Whether a bubble on THIS room offers reacting at all (feature request: `m.reaction`
     * support) — same honest per-bridge gate [editable]/[locationSupported]/[fileSupported] above
     * already use: mautrix-whatsapp's own reaction support was not separately re-verified live
     * this round (same limit [fileSupported]'s own doc states for `m.file`), so this defaults to
     * `false` and [io.github.enricof64.eri.messaggi.ui.MessaggiApp]'s own `ConversationHost` only
     * ever passes `true` for a WhatsApp room. `false` never hides an EXISTING reaction pill (a
     * received reaction is shown regardless — there is nothing bridge-specific about rendering
     * one), it only disables adding/removing one from here: no long-press quick-react row, and an
     * existing pill is no longer tappable. [PendingComposeHost]'s own "no room yet" screen also
     * relies on this default: its messages are never real Matrix events at all (see
     * [io.github.enricof64.eri.messaggi.domain.PendingSms.toChatMessage]'s own doc), so there is
     * nothing a reaction could even target there. */
    reactionsEnabled: Boolean = false,
    /** Toggles THIS account's own reaction with the tapped emoji on a message (a pill tap, or a
     * quick-react choice from the long-press menu — see [MessageBubble]'s own doc) — only ever
     * wired live when [reactionsEnabled]; the default no-op keeps [PendingComposeHost] and every
     * `@Preview` below compiling unchanged. */
    onToggleReaction: (ChatMessage, String) -> Unit = { _, _ -> },
    /** Real Matrix replies (swipe right on a bubble, or «Rispondi» in the long-press menu): false
     * where the user cannot post (read-only channel) and on [PendingComposeHost], so no reply UI
     * shows there. [replyTarget] is the pending reply (owned by the ViewModel, so it survives
     * rotation and applies to every send kind); the next send consumes it. */
    canReply: Boolean = false,
    replyTarget: ReplyTarget? = null,
    onStartReply: (ChatMessage) -> Unit = {},
    onCancelReply: () -> Unit = {},
    /** One more older page for the in-conversation search; `false` = no more history (see [ConversationViewModel.loadOlderForSearch]). */
    onSearchLoadOlder: suspend () -> Boolean = { false },
) {
    val c = BrainTheme.colors
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    // Bug fix (real-device report: "mentre sto scrivendo un messaggio, se giro il telefono...
    // mi cancella tutto il testo"): plain `remember` does NOT survive the Activity being
    // destroyed+recreated on a rotation (this app declares no `android:configChanges`, same root
    // cause already documented on [ConversationViewModel.audioController] for the post-v1.0.50
    // "audio stops on rotation" fix) — `rememberSaveable` does. A `String` needs no custom
    // `Saver` (unlike that audio case, which needed a whole ViewModel because a `MediaPlayer`
    // isn't `Saveable` at all): this is the simplest correct fix for a plain primitive, not a
    // ViewModel hoist.
    var draft by rememberSaveable { mutableStateOf("") }
    var viewerMxcUrl by remember { mutableStateOf<String?>(null) }
    var playerMxcUrl by remember { mutableStateOf<String?>(null) }
    var mediaError by remember { mutableStateOf<String?>(null) }
    // Feature request ("Media, link e documenti" per-chat gallery, WhatsApp-style): a local
    // dialog, same pattern as [viewerMxcUrl]/[playerMxcUrl] right above — see
    // [ChatMediaGalleryDialog]'s own doc for why this stays self-contained here instead of a new
    // `MessaggiApp` `OverlayRoute`.
    var showMediaGallery by rememberSaveable { mutableStateOf(false) }
    // Resolved up front, with stringResource() (a composable call, only legal here, in the
    // composable body) — never `context.getString(...)` from inside a launcher/coroutine
    // callback below: Android Lint's Compose rules forbid that pattern (`LocalContextGet
    // ResourceValueCall`) precisely because it bypasses the usual recomposition-aware resource
    // lookup; these plain strings, captured once, are what those callbacks assign instead.
    val mediaPickFailedMessage = stringResource(Res.string.media_pick_failed)
    val locationUnsupportedMessage = stringResource(Res.string.location_unsupported)
    val locationFailedMessage = stringResource(Res.string.location_failed)
    val fileUnsupportedMessage = stringResource(Res.string.file_unsupported)
    val fileOpenFailedMessage = stringResource(Res.string.file_open_failed)
    val recordingTooShortMessage = stringResource(Res.string.recording_too_short)
    val mediaTooLargeTemplate = stringResource(Res.string.media_too_large)
    val micPermissionDeniedMessage = stringResource(Res.string.mic_permission_denied)
    val locationPermissionDeniedMessage = stringResource(Res.string.location_permission_denied)
    // Non-null while editing an existing message (P3 feedback point 4): the composer below
    // switches its Send button to call [onEdit] instead of [onSend], and shows a small banner so
    // Enrico can tell he is not about to post a brand new message.
    var editingMessage by remember { mutableStateOf<ChatMessage?>(null) }
    // Messages waiting in the «Inoltra a…» picker (null = picker closed).
    var forwardingBatch by remember { mutableStateOf<List<ChatMessage>?>(null) }
    val forwardContext = LocalContext.current
    val forwardedText = stringResource(Res.string.forward_sent_toast)
    val forwardSkippedTemplate = stringResource(R.string.forward_skipped_toast)
    // Message flashed after tapping a quote (scroll-to-original); cleared after ~1.5 s.
    var highlightedEventId by remember { mutableStateOf<String?>(null) }
    val reduceMotion = reducedMotion()
    // Which of the header orb's three actions is currently showing its own card/dialog (DESIGN.md
    // §3's "Call button, then orb 32" — see [ChatHeader]'s own doc). `null` = the menu itself is
    // closed/nothing is showing. Local to this screen, not hoisted to the ViewModel: it is pure
    // navigation state (which UI surface is open), not data — [chatAssist] (the ViewModel's own
    // state) is what actually drives each surface's content.
    var assistAction by remember { mutableStateOf<ChatAssistAction?>(null) }
    // "@" mention support (feature request): every [RoomMention] the composer's autocomplete has
    // actually inserted into [draft] so far, keyed by nothing more than this list — a plain
    // `remember`, not `rememberSaveable`, same precedent [editingMessage] right above already
    // sets for a type with no natural Saver (see [activeMentions]'s own doc on why a stale entry
    // here, e.g. after a rotation loses it or after Enrico manually deletes the "@Name" text, is
    // harmless: it is always re-filtered against the CURRENT [draft] right before sending, never
    // trusted blindly).
    var selectedMentions by remember { mutableStateOf<List<RoomMention>>(emptyList()) }
    // DESIGN.md §3's own explicit bug report: "today 'Edo' appears above every message" — fixed
    // by [isGroupConversation] below, which this used to get wrong too (counting ALL distinct
    // senders, including Enrico's own account/ghost, misclassified a real 1:1 — see that
    // function's own doc).
    val isGroup = remember(messages) { isGroupConversation(messages) }
    val timelineItems = remember(messages) { buildTimelineItems(messages) }
    // Feature request (WhatsApp-parity image viewer restyle): every image currently loaded for
    // THIS room, in chronological order — what [ImageViewerDialog] pages through on a swipe. See
    // [imageViewerItems]'s own doc on why this is never re-sorted/re-fetched for the viewer.
    val viewerImages = remember(messages) { imageViewerItems(messages) }
    // Newest-first, to match `reverseLayout = true` below (a plain `List.asReversed()` view, not
    // a copy — cheap even for a long history).
    val reversedTimelineItems = remember(timelineItems) { timelineItems.asReversed() }

    // Scroll to the newest message (index 0, under `reverseLayout`) only when Enrico is already
    // close to it (within 2 items) or the new message is his own — otherwise it is the whole
    // point of point 3 (scrolling up into old history) made unusable: any message from anyone,
    // anywhere in a busy group, would yank the view straight back down mid-read. No separate
    // "first jump" case is needed: a freshly `remember`'d `LazyListState` already starts at index
    // 0, which is the bottom under `reverseLayout` — a brand new conversation opens already
    // anchored there.
    LaunchedEffect(messages.lastOrNull()?.eventId) {
        if (timelineItems.isEmpty()) return@LaunchedEffect
        if (listState.firstVisibleItemIndex <= 2 || messages.last().mine) listState.animateScrollToItem(0)
    }
    // `firstVisibleItemIndex` alone never fires again once the first (short) page already fits
    // on screen without scrolling — verified live against a group with thousands of real
    // messages but a first `/sync` page of only a handful: the index just stays 0 and
    // `onLoadOlder` was never called again.
    //
    // This reads `listState.layoutInfo`/`canScrollForward` directly, not a locally `remember`'d
    // list: this `LaunchedEffect` is keyed on `listState` itself, which never changes identity
    // for the life of this screen, so it only ever *launches* once — reading any other local
    // `val` here (e.g. `timelineItems`) would freeze it at whatever that `val` happened to be at
    // that single launch (here: still empty, before the first messages had loaded). Reading
    // through `listState` instead sees its live, current state on every recomposition.
    // `canScrollForward` (not `canScrollBackward`): under `reverseLayout`, index increases from
    // the bottom (newest) toward the top (oldest), so "forward" is toward older content — `!
    // canScrollForward` means the oldest loaded message is fully in view, i.e. time to fetch more.
    //
    // Keyed on the live item COUNT, not a plain "am I at the oldest edge" boolean: a boolean can
    // stay `true` across several consecutive prepends (a backfilled page from the very same
    // calendar day as what was already the oldest known message does not move that edge) —
    // `distinctUntilChanged` would then never re-emit and backfill would silently stall. The item
    // count strictly grows with every successful prepend, so it is always a new value to react to
    // for as long as there is still history to fetch.
    val loadOlder = rememberUpdatedState(onLoadOlder)
    LaunchedEffect(listState) {
        snapshotFlow { listState.layoutInfo.totalItemsCount.takeIf { it > 0 && !listState.canScrollForward } }
            .distinctUntilChanged()
            .collect { stillAtOldestEdge -> if (stillAtOldestEdge != null) loadOlder.value() }
    }

    // Bug fix (real-device report: "apro la chat, esco, mi restano notifiche come non lette"):
    // [ConversationViewModel.init]'s own `markRead` only ever fires once, at open — a message
    // that lands WHILE this screen is already open (far more common in a busy group/broadcast
    // than in a quiet 1:1) was never receipted again. Keyed on the NEWEST message's own eventId,
    // never on `messages.size`: a `loadOlder` backfill also grows that size by prepending OLDER
    // history, which must never retrigger this. The key restart IS the debounce (several messages
    // arriving in a burst keep cancelling/restarting this delay, so only one call goes out once
    // they stop) — no separate timer/job needed. Gated on the screen genuinely being RESUMED
    // (not merely STARTED): collecting+marking this straight from the ViewModel instead — whose
    // `viewModelScope` outlives the Activity — would receipt a message that arrived while the
    // phone sits in a pocket, the opposite of "Enrico is looking at it".
    val markRead = rememberUpdatedState(onMarkRead)
    val lifecycleOwner = LocalLifecycleOwner.current
    LaunchedEffect(messages.lastOrNull()?.eventId) {
        if (messages.isEmpty()) return@LaunchedEffect
        delay(MARK_READ_DEBOUNCE_MILLIS)
        if (lifecycleOwner.lifecycle.currentState.isAtLeast(Lifecycle.State.RESUMED)) markRead.value()
    }
    // The other half: once more when the screen stops being visible (`ON_STOP` — covers the case
    // above firing its own debounced call too late, i.e. the delay elapsing AFTER the app was
    // already backgrounded, which the check right above this deliberately skips) or is left for
    // good (`onDispose` — back navigation, switching to a different chat).
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event -> if (event == Lifecycle.Event.ON_STOP) { markRead.value(); audioController.onHostStopped() } }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose {
            lifecycleOwner.lifecycle.removeObserver(observer)
            markRead.value()
        }
    }

    // ── multi-selection (long press → «Select», then tap to add/remove) ──
    var selectedIds by rememberSaveable { mutableStateOf<List<String>>(emptyList()) }
    val selectedMessages = remember(messages, selectedIds) { selectedInOrder(messages, selectedIds) }
    val selectionMode = selectedMessages.isNotEmpty()
    var confirmDeleteSelection by remember { mutableStateOf(false) }
    val meLabel = stringResource(Res.string.selection_me_label)
    val selectionTimeFormat = remember { DateTimeFormatter.ofPattern("HH:mm") }
    val clipboardForSelection = LocalClipboardManager.current
    val selectionCopiedText = stringResource(Res.string.copied_toast)
    BackHandler(enabled = selectionMode) { selectedIds = emptyList() }
    forwardingBatch?.let { batch ->
        ForwardDialog(
            rooms = forwardRooms, avatars = avatars,
            isBlocked = { room -> planForward(batch, room).items.isEmpty() },
            onPick = { room ->
                forwardingBatch = null
                selectedIds = emptyList()
                val skipped = planForward(batch, room).skippedAttachments
                onForwardMessages(room, batch)
                val toast = if (skipped > 0) String.format(forwardSkippedTemplate, skipped) else forwardedText
                android.widget.Toast.makeText(forwardContext, toast, android.widget.Toast.LENGTH_SHORT).show()
            },
            onDismiss = { forwardingBatch = null },
        )
    }
    if (confirmDeleteSelection) {
        AlertDialog(
            onDismissRequest = { confirmDeleteSelection = false },
            title = { Text(stringResource(Res.string.selection_delete_title, selectedMessages.size)) },
            text = { Text(stringResource(Res.string.selection_delete_body)) },
            confirmButton = {
                TextButton(onClick = {
                    confirmDeleteSelection = false
                    onDeleteMessages(selectedMessages)
                    selectedIds = emptyList()
                }) { Text(stringResource(Res.string.selection_delete_yes), color = c.rose) }
            },
            dismissButton = { TextButton(onClick = { confirmDeleteSelection = false }) { Text(stringResource(Res.string.cancel)) } },
        )
    }

    // ── search inside the conversation ──
    var searchActive by rememberSaveable { mutableStateOf(false) }
    var searchQuery by rememberSaveable { mutableStateOf("") }
    var currentMatchId by rememberSaveable { mutableStateOf<String?>(null) }
    var searchLoading by remember { mutableStateOf(false) }
    // Where the list was when the search opened, put back when it closes.
    var searchReturnKey by rememberSaveable { mutableStateOf<String?>(null) }
    var searchReturnOffset by rememberSaveable { mutableStateOf(0) }
    val searchMatches = remember(messages, searchQuery, searchActive) {
        if (searchActive) findSearchMatches(messages, searchQuery) else emptyList()
    }
    val effectiveMatch = currentMatchId?.takeIf { it in searchMatches } ?: searchMatches.lastOrNull()
    val latestMessages = rememberUpdatedState(messages)
    val searchLoadOlder = rememberUpdatedState(onSearchLoadOlder)
    fun openSearch() {
        searchReturnKey = reversedTimelineItems.getOrNull(listState.firstVisibleItemIndex)?.key
        searchReturnOffset = listState.firstVisibleItemScrollOffset
        searchActive = true
    }
    fun closeSearch() {
        searchActive = false
        searchQuery = ""
        currentMatchId = null
        val key = searchReturnKey
        searchReturnKey = null
        val idx = if (key == null) -1 else reversedTimelineItems.indexOfFirst { it.key == key }
        if (idx >= 0) scope.launch { listState.scrollToItem(idx, searchReturnOffset) }
    }
    BackHandler(enabled = searchActive) { closeSearch() }
    LaunchedEffect(effectiveMatch) {
        val id = effectiveMatch ?: return@LaunchedEffect
        val idx = reversedTimelineItems.indexOfFirst { it is TimelineItem.Message && it.message.eventId == id }
        if (idx >= 0) { if (reduceMotion) listState.scrollToItem(idx) else listState.animateScrollToItem(idx) }
    }
    // Pages older history in (up to MAX_SEARCH_MESSAGES) while a query is typed; cancelled with the query.
    LaunchedEffect(searchActive, searchQuery) {
        if (!searchActive || searchQuery.isBlank()) { searchLoading = false; return@LaunchedEffect }
        delay(350)
        searchLoading = true
        try {
            var stalls = 0
            while (true) {
                val before = latestMessages.value.size
                if (!shouldLoadMoreForSearch(before, true)) break
                if (!searchLoadOlder.value()) break
                delay(60)
                if (latestMessages.value.size <= before) { if (++stalls >= 3) break } else stalls = 0
            }
        } finally {
            searchLoading = false
        }
    }
    val searchStatus = when {
        searchQuery.isBlank() -> null
        searchMatches.isNotEmpty() -> stringResource(Res.string.search_counter, searchMatches.indexOf(effectiveMatch) + 1, searchMatches.size)
        !searchLoading -> stringResource(Res.string.search_no_results)
        else -> null
    }
    val searchLoadingLabel = if (searchLoading) stringResource(Res.string.search_loading, messages.size) else null

    Column(Modifier.fillMaxSize().background(c.bg)) {
        if (selectionMode) {
            val selectionPlainText = selectionText(selectedMessages, meLabel) { selectionTimeFormat.format(Instant.ofEpochMilli(it).atZone(ZoneId.systemDefault())) }
            SelectionBar(
                count = selectedMessages.size,
                canCopyShare = selectionPlainText != null,
                canForward = forwardRooms.isNotEmpty() && selectedMessages.any { canForwardMessage(it) },
                showDelete = deleteEnabled,
                canDelete = selectionCanDelete(selectedMessages, myUserId, deleteEnabled, LOCAL_SMS_EVENT_ID_PREFIX),
                onClose = { selectedIds = emptyList() },
                onCopy = {
                    selectionPlainText?.let { text ->
                        clipboardForSelection.setText(AnnotatedString(text))
                        if (android.os.Build.VERSION.SDK_INT < 33) {
                            android.widget.Toast.makeText(forwardContext, selectionCopiedText, android.widget.Toast.LENGTH_SHORT).show()
                        }
                    }
                    selectedIds = emptyList()
                },
                onForward = { forwardingBatch = selectedMessages },
                onShare = {
                    selectionPlainText?.let { text ->
                        val send = android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                            type = "text/plain"
                            putExtra(android.content.Intent.EXTRA_TEXT, text)
                        }
                        runCatching { context.startActivity(android.content.Intent.createChooser(send, null).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
                    }
                },
                onDelete = { confirmDeleteSelection = true },
            )
        } else if (searchActive) {
            ConversationSearchBar(
                query = searchQuery, onQueryChange = { searchQuery = it; currentMatchId = null },
                status = searchStatus, loadingLabel = searchLoadingLabel, canStep = searchMatches.size > 1,
                onPrev = { currentMatchId = stepSearchMatch(searchMatches, effectiveMatch, towardsNewer = false) },
                onNext = { currentMatchId = stepSearchMatch(searchMatches, effectiveMatch, towardsNewer = true) },
                onClose = ::closeSearch,
            )
        } else if (isFoldWidth) {
            FoldChatHeader(
                title = title, subtitle = headerSubtitle, avatarMxc = avatarMxc, contactPhoneCandidate = contactPhoneCandidate,
                avatars = avatars, badge = headerBadge, onTitleClick = onTitleClick,
                onCallClick = onCallClick, onVideoClick = onVideoClick, onMenuClick = onMenuClick,
                onMediaGalleryClick = { showMediaGallery = true },
                // Only ever reached with a real (non-null) callback — see [WideLayout]'s own Fold
                // branch, the sole caller that passes `isFoldWidth = true` — so the coalesce is
                // just to satisfy this header's own non-nullable param, never a user-visible no-op.
                isFocusMode = isFocusMode, onToggleFocus = onToggleFocus ?: {},
                onSearchClick = ::openSearch,
            )
        } else {
            ChatHeader(
                title = title, subtitle = headerSubtitle, avatarMxc = avatarMxc, contactPhoneCandidate = contactPhoneCandidate,
                avatars = avatars, badge = headerBadge, onBack = onBack, onTitleClick = onTitleClick,
                onCallClick = onCallClick,
                // Guarded on a non-empty [messages] here, not only inside the ViewModel's own
                // methods: [PendingComposeHost]'s "no room yet" screen reuses this same composable
                // with nothing loaded yet (see [chatAssist]'s own doc) — the menu tap should be
                // inert there, never open an action sheet whose only possible outcome is a 422.
                onAssistSummarize = { if (messages.isNotEmpty()) { assistAction = ChatAssistAction.SUMMARY; onSummarizeChat() } },
                // Ask/Draft need an input field before anything is called — [onResetChatAssist]
                // first, so re-opening either one never starts by flashing the OTHER action's
                // stale result/loading state (see [ConversationViewModel.resetChatAssist]'s doc).
                onAssistAskEri = { if (messages.isNotEmpty()) { onResetChatAssist(); assistAction = ChatAssistAction.ASK } },
                onAssistDraftReply = { if (messages.isNotEmpty()) { onResetChatAssist(); assistAction = ChatAssistAction.DRAFT } },
                onMediaGalleryClick = { showMediaGallery = true },
                // "Focus on this chat" at the 600-840dp (not-Fold-width) band — see this screen's
                // own doc on [onToggleFocus] for why `null` here (the phone/narrow call site) means
                // ChatHeader renders no button at all, rather than one that does nothing.
                isFocusMode = isFocusMode, onToggleFocus = onToggleFocus,
                onSearchClick = ::openSearch,
            )
        }
        // System back closes the assist panel first, rather than leaving the whole chat — same
        // "back dismisses the topmost thing" rule [MessaggiApp]'s own `BackHandler`s for
        // Info-chat/Partecipanti already follow.
        BackHandler(enabled = assistAction != null) { assistAction = null; onResetChatAssist() }
        if (banner != null) {
            Text(
                banner, color = c.t3, style = BrainType.meta,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp),
            )
        }
        topSlot()
        // Bug fix round (real-device report: "apro la chat... non c'è nessun messaggio, quindi
        // non capisco"): this card used to render here, triggered by a FROZEN [initialUnreadCount]
        // snapshot and/or a bare character-count heuristic over recent history — including
        // already-read messages — with no indication of which message it was even about, and a
        // tap action that did nothing (no real summary exists yet). Intentionally disabled
        // pending the real brain-assist-backed summary: [ChatEriSummaryCard] itself is left
        // defined below, not deleted, in case a future round wants that exact heuristic card back.
        //
        // This round wires the REAL thing instead, in the same slot: the header orb's menu now
        // calls `POST /v1/messaging/chat-summary|chat-ask|chat-draft-reply` for real (see
        // [ChatHeader]'s own doc) and shows its state here, INLINE — never a modal [Dialog]: the
        // task's own explicit requirement is that ERI thinking (~57s for Ask/Draft) must not block
        // the rest of the screen, so [ChatAssistSummaryCard]/[ChatAssistPanel] are plain cards in
        // the normal layout flow, same lilac visual language as [ChatEriSummaryCard]/
        // [ReplyWithEriCard] — the list below keeps scrolling and the composer keeps typing while
        // either is showing.
        if (assistAction == ChatAssistAction.SUMMARY) {
            ChatAssistSummaryCard(
                chatAssist, onDismiss = { assistAction = null; onResetChatAssist() },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
            )
        }
        if (assistAction == ChatAssistAction.ASK) {
            ChatAssistPanel(
                title = stringResource(Res.string.chat_assist_ask_title),
                inputLabel = stringResource(Res.string.chat_assist_question_label),
                submitLabel = stringResource(Res.string.chat_assist_ask_button),
                inputRequired = true,
                state = chatAssist,
                onSubmit = onAskEri,
                onDismiss = { assistAction = null; onResetChatAssist() },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
            )
        }
        // "Bozza di risposta": [instruction] is OPTIONAL steering text, and a successful draft
        // shows an explicit "Usa questa bozza" action — see [onResultAction]'s own doc on why this
        // never auto-fills the composer. `editingMessage`/`selectedMentions` are cleared the same
        // way tapping a plain composer row already does (this screen's own `MessageBubble`
        // `onStartEdit` callback above): loading a fresh draft while mid-edit of an old message
        // would otherwise leave an ambiguous "what does Send do now" state.
        if (assistAction == ChatAssistAction.DRAFT) {
            ChatAssistPanel(
                title = stringResource(Res.string.chat_assist_draft_title),
                inputLabel = stringResource(Res.string.chat_assist_instruction_label),
                submitLabel = stringResource(Res.string.chat_assist_draft_button),
                inputRequired = false,
                state = chatAssist,
                onSubmit = { instruction -> onDraftReply(instruction.ifBlank { null }) },
                onDismiss = { assistAction = null; onResetChatAssist() },
                resultActionLabel = stringResource(Res.string.chat_assist_use_draft),
                onResultAction = { text ->
                    editingMessage = null
                    selectedMentions = emptyList()
                    draft = text
                    assistAction = null
                    onResetChatAssist()
                },
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
            )
        }

        BoxWithConstraints(Modifier.weight(1f).fillMaxWidth()) {
            // DESIGN.md §3 "Bubbles: max width 80%", DESIGN.md §4 (restyle stage 5) "max width
            // 70%" on the Fold chat pane — computed ONCE here (not per bubble/item): every
            // [MessageBubble] below reads this same value, see that function's own doc.
            val bubbleMaxWidth = maxWidth * (if (isFoldWidth) 0.7f else 0.8f)
            // DESIGN.md §4 (restyle stage 5): 300dp instead of the phone's 250dp
            // ([VOICE_BUBBLE_WIDTH]) — same "computed once, read by every bubble" reasoning as
            // [bubbleMaxWidth] just above. Still subject to [bubbleMaxWidth] itself: on a
            // moderately-wide Fold pane 70% of the available width is narrower than 300dp, in
            // which case [MessageBubble]'s own `widthIn(max = maxWidth)` wins and this bubble
            // renders narrower than the full 300dp it asked for (see the PR description for the
            // measured numbers) — never WIDER than the 70% cap either way.
            val voiceBubbleWidth = if (isFoldWidth) 300.dp else VOICE_BUBBLE_WIDTH
            // PO bug report (screenshot vs Element): a group bubble showed the sender's name but
            // no photo next to it. [roomMembers] already carries each member's `avatar_url` (the
            // same list the "@" mention dropdown reads) — keyed here by MXID once per
            // [roomMembers] change, not per bubble, same "computed once" reasoning as
            // [bubbleMaxWidth] above.
            val senderAvatarsByUserId = remember(roomMembers) { roomMembers.associate { it.userId to it.avatarMxc } }
            LazyColumn(
                Modifier.fillMaxSize(), state = listState, reverseLayout = true,
                contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 8.dp),
            ) {
                items(reversedTimelineItems, key = { it.key }) { item ->
                    when (item) {
                        is TimelineItem.DaySeparator -> DaySeparatorLine(item.label)
                        is TimelineItem.Message -> {
                            val msg = item.message
                            val canEdit = editable && myUserId != null && msg.sender == myUserId &&
                                msg.msgtype == "m.text" && (System.currentTimeMillis() - msg.timestampMillis) < EDIT_MAX_AGE_MILLIS
                            val replyQuote = msg.replyToEventId?.let { resolveReplyQuote(messages, it) }
                            MessageBubble(
                                msg, showSenderName = isGroup,
                                forwardAvailable = forwardRooms.isNotEmpty(),
                                linkPreviews = linkPreviews,
                                selectionMode = selectionMode,
                                selected = msg.eventId in selectedIds,
                                onToggleSelect = { if (canSelectMessage(msg)) selectedIds = toggleSelection(selectedIds, msg.eventId) },
                                onForward = { forwardingBatch = listOf(msg) },
                                canReply = canReplyTo(msg, canReply, LOCAL_SMS_EVENT_ID_PREFIX),
                                onReply = { if (editingMessage != null) { editingMessage = null; selectedMentions = emptyList(); draft = "" }; onStartReply(msg) },
                                quote = replyQuote,
                                highlighted = highlightedEventId == msg.eventId || (searchActive && effectiveMatch == msg.eventId),
                                searchQuery = if (searchActive) searchQuery else "",
                                onQuoteClick = { id ->
                                    val idx = reversedTimelineItems.indexOfFirst { it is TimelineItem.Message && it.message.eventId == id }
                                    if (idx >= 0) scope.launch {
                                        if (reduceMotion) listState.scrollToItem(idx) else listState.animateScrollToItem(idx)
                                        highlightedEventId = id
                                        delay(1500)
                                        if (highlightedEventId == id) highlightedEventId = null
                                    }
                                },
                                reduceMotion = reduceMotion, senderAvatarMxc = senderAvatarsByUserId[msg.sender], avatars = avatars,
                                maxWidth = bubbleMaxWidth, voiceBubbleWidth = voiceBubbleWidth, canEdit = canEdit, onStartEdit = {
                                    // A staged attachment (bug fix) or voice note (feature
                                    // request, Part B) makes no sense alongside editing an old
                                    // message — discard either rather than leave an ambiguous
                                    // "what does Send do now" state.
                                    onClearStagedAttachment()
                                    onClearStagedVoiceNote()
                                    onCancelReply()
                                    editingMessage = msg
                                    // Edits never carry a mention of their own ([onEdit] has no
                                    // [RoomMention] parameter — out of scope this round, same as
                                    // every other edit limit already documented on [onEdit]'s own
                                    // call site): any pending autocomplete selection from whatever
                                    // was being composed before this long-press is now stale.
                                    selectedMentions = emptyList()
                                    draft = msg.body
                                },
                                imageThumbnails = imageThumbnails, mediaFiles = mediaFiles, pdfThumbnails = pdfThumbnails, staticMaps = staticMaps,
                                audioController = audioController,
                                onOpenImage = { viewerMxcUrl = it }, onOpenVideo = { playerMxcUrl = it },
                                onOpenFile = { file, filename, mimeType ->
                                    val intent = FileOpening.openFileIntent(context, file, filename, mimeType)
                                    if (intent == null) {
                                        mediaError = fileOpenFailedMessage
                                    } else {
                                        runCatching { context.startActivity(intent) }.onFailure { mediaError = fileOpenFailedMessage }
                                    }
                                },
                                onFileOpenFailed = { mediaError = fileOpenFailedMessage },
                                aiState = messageAi[msg.eventId] ?: MessageAiState.Idle,
                                onTranscribe = { onTranscribe(msg) },
                                onSummarizeVoice = { onSummarizeVoice(msg) },
                                onSummarizeText = { onSummarizeText(msg.eventId, msg.body) },
                                reactionsEnabled = reactionsEnabled,
                                onToggleReaction = { key -> onToggleReaction(msg, key) },
                            )
                        }
                    }
                }
            }
        }

        if (error != null) {
            Text(error, color = c.rose, style = BrainType.meta, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }

        if (editingMessage != null) {
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(
                    stringResource(Res.string.editing_message), color = c.t3, style = BrainType.meta,
                    modifier = Modifier.weight(1f),
                )
                IconButton(onClick = { editingMessage = null; selectedMentions = emptyList(); draft = "" }, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
                }
            }
        }

        val pendingQuote = if (canReply && editingMessage == null && nativeSmsChannel?.id?.let { it == selectedSendChannelId } != true) {
            replyTarget?.let { resolveReplyQuote(messages, it.eventId) }
        } else {
            null
        }
        if (pendingQuote != null) ReplyComposerChip(pendingQuote, onCancel = onCancelReply)

        if (mediaError != null) {
            Text(mediaError.orEmpty(), color = c.rose, style = BrainType.meta, modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp))
        }

        val pickVisualMedia = rememberLauncherForActivityResult(ActivityResultContracts.PickVisualMedia()) { uri ->
            if (uri == null) return@rememberLauncherForActivityResult
            scope.launch {
                val max = maxUploadSizeBytes()
                val mimeType = context.contentResolver.getType(uri).orEmpty()
                val outcome = if (mimeType.startsWith("video/")) readPickedVideo(context, uri, max) else readPickedImage(context, uri, max)
                when (outcome) {
                    // Bug fix: STAGES the pick instead of sending it immediately — same
                    // review-before-send step the camera shortcut below now also gets.
                    is PickOutcome.Ready -> {
                        mediaError = null
                        if (mimeType.startsWith("video/")) onStageVideo(outcome.media) else onStageImage(outcome.media)
                    }
                    is PickOutcome.TooLarge -> mediaError = tooLargeMessage(mediaTooLargeTemplate, outcome.maxBytes)
                    PickOutcome.Failed -> mediaError = mediaPickFailedMessage
                }
            }
        }

        // Restyle stage 3, Part B point 1: a generic file/PDF attachment. `OpenDocument` (not
        // `GetContent`) is the modern picker that grants a real, revocable read URI without any
        // storage permission — same "no extra permission" posture as `PickVisualMedia` already
        // has for images/video (see MediaPicking.kt's own doc).
        val pickDocument = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
            if (uri == null) return@rememberLauncherForActivityResult
            scope.launch {
                val max = maxUploadSizeBytes()
                when (val outcome = readPickedFile(context, uri, max)) {
                    is PickOutcome.Ready -> { mediaError = null; onSendFile(outcome.media) }
                    is PickOutcome.TooLarge -> mediaError = tooLargeMessage(mediaTooLargeTemplate, outcome.maxBytes)
                    PickOutcome.Failed -> mediaError = mediaPickFailedMessage
                }
            }
        }

        // Restyle stage 3, Part B point 4: in-the-moment camera capture — STAGED for review
        // (bug fix, real-device report: "quando scatto un'immagine... invia immediatamente...
        // invece dovrebbe tornare sul messaggio"), same `readPickedImage` downstream path and the
        // SAME staging step the gallery picker above now also goes through, just fed the
        // camera's own output Uri instead of a picker result. The temp file's path (not the
        // `File`/`Uri` themselves — neither survives process death cleanly) is kept in
        // `rememberSaveable`: the system camera app routinely kills this process while it is in
        // the foreground, and without this the capture result would arrive with nothing left to
        // read it into.
        var pendingCameraPath by rememberSaveable { mutableStateOf<String?>(null) }
        val takePicture = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { success ->
            val path = pendingCameraPath
            pendingCameraPath = null
            val file = path?.let { File(it) }
            if (success && file != null && file.length() > 0L) {
                val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
                scope.launch {
                    val max = maxUploadSizeBytes()
                    when (val outcome = readPickedImage(context, uri, max)) {
                        is PickOutcome.Ready -> { mediaError = null; onStageImage(outcome.media) }
                        is PickOutcome.TooLarge -> mediaError = tooLargeMessage(mediaTooLargeTemplate, outcome.maxBytes)
                        PickOutcome.Failed -> mediaError = mediaPickFailedMessage
                    }
                    file.delete()
                }
            } else {
                file?.delete()
            }
        }
        val cameraUnavailableMessage = stringResource(Res.string.camera_unavailable)
        fun startCamera() {
            val dir = File(context.cacheDir, "camera").apply { mkdirs() }
            val file = File(dir, "capture-${System.currentTimeMillis()}.jpg")
            pendingCameraPath = file.absolutePath
            // never let a refused capture intent take the app down: say what happened instead
            runCatching { takePicture.launch(FileProvider.getUriForFile(context, "${context.packageName}.files", file)) }
                .onFailure { pendingCameraPath = null; file.delete(); mediaError = cameraUnavailableMessage }
        }
        // The merged manifest declares CAMERA (the QR scanner of :core:onboarding brings it in), so the
        // system capture intent throws SecurityException unless the permission is also GRANTED: ask first,
        // as ERI Chat does (real-device crash report, 2026-11-18).
        val cameraPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (granted) startCamera() else mediaError = cameraUnavailableMessage
        }
        fun launchCamera() {
            if (ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) startCamera()
            else cameraPermission.launch(Manifest.permission.CAMERA)
        }

        // SPEC 496: the recorder is NOT a field of this composition. It lives in [voiceCapture]
        // (process-level) with its foreground service, so rotating / recreating the activity, going
        // to the background or switching screen off never touches the recording. This composable
        // only reads its state and sends it commands.
        val capture = voiceCapture
        val idleCaptureState = remember { kotlinx.coroutines.flow.MutableStateFlow(VoiceCaptureState()) }
        val captureState by (capture?.state ?: idleCaptureState).collectAsStateWithLifecycle()
        val isRecording = capture != null && captureState.phase != VoiceCapturePhase.IDLE && captureState.roomId == voiceRoomId
        val isPaused = isRecording && captureState.phase == VoiceCapturePhase.PAUSED
        // The screen stays on while a note is being recorded (also paused) and while the draft is
        // waiting for Send/Discard; always restored on dispose (rotation, leaving the chat).
        val keepOn = keepScreenOnFor(isRecording, stagedVoiceNote != null)
        val hostView = androidx.compose.ui.platform.LocalView.current
        DisposableEffect(keepOn) {
            hostView.keepScreenOn = keepOn
            onDispose { hostView.keepScreenOn = false }
        }
        // Live recording indicator (feature request, Part A): [elapsedMillis]/[amplitude] are
        // polled off the session every [RECORDING_POLL_INTERVAL_MILLIS] — ONE loop for both, so a
        // mid-recording pause freezes both together ([VoiceCaptureSession.elapsedMillis] is the
        // source of truth, including the part of a note recorded before an interruption).
        var elapsedMillis by remember { mutableStateOf(0L) }
        var amplitude by remember { mutableStateOf(0) }
        // SPEC 430: rolling level history behind the live dots/waveform; [levelsVersion] bumps on every sample
        // so the (non-state) buffer is re-read. Frozen, not cleared, while paused.
        val levels = remember { LevelHistory(WaveformExtractor.BAR_COUNT) }
        var levelsVersion by remember { mutableStateOf(0) }
        var confirmDiscard by remember { mutableStateOf(false) }
        var pausedByDialog by remember { mutableStateOf(false) }
        val micStartFailedMessage = stringResource(Res.string.recording_start_failed)
        val pauseFailedMessage = stringResource(Res.string.recording_pause_failed)
        val resumeFailedMessage = stringResource(Res.string.recording_resume_failed)
        LaunchedEffect(isRecording) {
            if (!isRecording) {
                elapsedMillis = 0L
                amplitude = 0
                levels.clear()
                levelsVersion++
                return@LaunchedEffect
            }
            while (isRecording) {
                elapsedMillis = capture?.session?.elapsedMillis() ?: 0L
                amplitude = capture?.session?.amplitude() ?: 0
                if (!isPaused) {
                    levels.add(normalizedAmplitude(amplitude))
                    levelsVersion++
                }
                delay(RECORDING_POLL_INTERVAL_MILLIS)
            }
        }
        fun finishRecording() {
            confirmDiscard = false
            // STAGES the recording for review instead of sending it straight away — see [onStageVoiceNote]'s own doc.
            // The session also persists it as a draft; staging the same note again is a no-op.
            val note = capture?.session?.finish()
            if (note != null) onStageVoiceNote(note.file, note.durationMillis) else mediaError = recordingTooShortMessage
        }
        fun discardRecording() {
            capture?.session?.discard()
            confirmDiscard = false
            pausedByDialog = false
        }
        fun togglePause() {
            val session = capture?.session ?: return
            if (isPaused) {
                if (!session.resume()) mediaError = resumeFailedMessage
            } else {
                if (!session.pause()) mediaError = pauseFailedMessage
            }
        }
        // Resuming a staged draft needs the microphone permission like a fresh recording does.
        var resumeAfterPermission by remember { mutableStateOf(false) }
        fun resumeStaged() {
            val c = capture ?: return
            onResumeStagedVoiceNote { base ->
                val ok = c.start(voiceRoomId, base)
                if (!ok) mediaError = micStartFailedMessage
                ok
            }
        }
        val requestRecordPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (granted) {
                if (resumeAfterPermission) resumeStaged()
                else if (capture?.start(voiceRoomId) != true) mediaError = micStartFailedMessage
            } else mediaError = micPermissionDeniedMessage
            resumeAfterPermission = false
        }

        val locationFetcher = remember { LocationFetcher(context) }
        var requestingLocation by remember { mutableStateOf(false) }
        val requestLocationPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { grants ->
            if (grants.values.any { it }) {
                requestingLocation = true
                scope.launch {
                    val location = locationFetcher.currentLocation()
                    requestingLocation = false
                    if (location != null) {
                        onSendLocation(location.latitude, location.longitude)
                    } else {
                        mediaError = locationFailedMessage
                    }
                }
            } else {
                mediaError = locationPermissionDeniedMessage
            }
        }

        val busy = sending || uploadingMedia || isRecording || stagedVoiceNote != null

        // Bug fix round: same reasoning as the removed ChatEriSummaryCard above — "Rispondi con
        // ERI" promises an AI-drafted reply that does not exist yet (no backend call happens
        // here, see [ReplyWithEriCard]'s own doc). Intentionally disabled pending the real
        // backend; [ReplyWithEriCard] itself is left defined below, not deleted.

        if (stagedAttachment != null) {
            StagedAttachmentPreview(stagedAttachment, onRemove = onClearStagedAttachment)
        }

        // Feature request, Part B — "in WhatsApp... ti dà la possibilità di scegliere se
        // inviarlo, cancellarlo... prima di inviarlo": REPLACES the whole composer below (channel
        // chips, "@" mentions, text field, attach/mic button) rather than sitting above it the
        // way [StagedAttachmentPreview] does for a photo — a voice note carries no caption to
        // type underneath it (see [stagedVoiceNote]'s own doc), so there is nothing left for the
        // ordinary composer to do while one is being reviewed.
        if (stagedVoiceNote != null) {
            VoiceNoteReviewRow(
                staged = stagedVoiceNote,
                audioController = audioController,
                onDiscard = { audioController.stopIfPlaying(STAGED_VOICE_NOTE_EVENT_ID); onClearStagedVoiceNote() },
                onSend = { audioController.stopIfPlaying(STAGED_VOICE_NOTE_EVENT_ID); onSendStagedVoiceNote() },
                onResume = if (capture == null) null else ({
                    audioController.stopIfPlaying(STAGED_VOICE_NOTE_EVENT_ID)
                    if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                        resumeStaged()
                    } else {
                        resumeAfterPermission = true
                        requestRecordPermission.launch(Manifest.permission.RECORD_AUDIO)
                    }
                }),
                modifier = Modifier.fillMaxWidth().navigationBarsPadding().imePadding().padding(horizontal = 12.dp, vertical = 8.dp),
            )
            return@Column
        }

        if (roomChannelLabel != null) {
            SendWithRow(
                roomLabel = roomChannelLabel, roomBadge = roomChannelBadge, nativeSms = nativeSmsChannel,
                selectedId = selectedSendChannelId, onSelect = onSelectSendChannel,
            )
        }

        // "@" mention autocomplete (feature request) — the trailing "@query" token at the END of
        // [draft] only (see [trailingMentionQuery]'s own doc on why: this composer tracks no
        // cursor position, a plain `String`, not a `TextFieldValue`), filtered against
        // [roomMembers] (naturally empty in a 1:1 with no other member yet, or on
        // [PendingComposeHost]'s "no room yet" screen — the row below just never shows).
        val mentionQuery = remember(draft) { trailingMentionQuery(draft) }
        val mentionCandidates = remember(mentionQuery, roomMembers) {
            if (mentionQuery == null) {
                emptyList()
            } else {
                roomMembers.filter { it.displayName.contains(mentionQuery, ignoreCase = true) }.take(MENTION_SUGGESTION_LIMIT)
            }
        }
        if (mentionCandidates.isNotEmpty()) {
            MentionSuggestions(mentionCandidates, avatars) { member ->
                val at = draft.lastIndexOf('@')
                if (at >= 0) {
                    draft = draft.substring(0, at) + "@${member.displayName} "
                    selectedMentions = selectedMentions.filterNot { it.userId == member.userId } + member
                }
            }
        }

        if (isRecording) {
            VoiceRecordingPanel(
                elapsedMillis = elapsedMillis,
                levels = remember(levelsVersion) { levels.snapshot() },
                isPaused = isPaused,
                onTogglePause = ::togglePause,
                onDiscard = {
                    if (needsDiscardConfirmation(elapsedMillis)) {
                        // Pause while asking, so the question does not eat into the note.
                        if (!isPaused && capture?.session?.pause() == true) pausedByDialog = true
                        confirmDiscard = true
                    } else {
                        discardRecording()
                    }
                },
                onSend = ::finishRecording,
                modifier = Modifier.fillMaxWidth().navigationBarsPadding().imePadding().padding(horizontal = 12.dp, vertical = 8.dp),
            )
        } else {
        Row(
            Modifier.fillMaxWidth().navigationBarsPadding().imePadding().padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (attachmentsEnabled) {
                var attachMenuOpen by remember { mutableStateOf(false) }
                Box {
                    IconButton(onClick = { attachMenuOpen = true }, enabled = !busy) {
                        Icon(Icons.Rounded.Add, contentDescription = stringResource(Res.string.attach_media), tint = c.t2)
                    }
                    DropdownMenu(expanded = attachMenuOpen, onDismissRequest = { attachMenuOpen = false }) {
                        DropdownMenuItem(
                            text = { Text(stringResource(Res.string.attach_photo_video)) },
                            leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, contentDescription = null) },
                            onClick = {
                                attachMenuOpen = false
                                pickVisualMedia.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo))
                            },
                        )
                        DropdownMenuItem(
                            text = { Text(stringResource(Res.string.attach_camera)) },
                            leadingIcon = { Icon(Icons.Rounded.CameraAlt, contentDescription = null) },
                            onClick = { attachMenuOpen = false; launchCamera() },
                        )
                        DropdownMenuItem(
                            text = { Text(stringResource(Res.string.attach_document)) },
                            leadingIcon = { Icon(Icons.Rounded.InsertDriveFile, contentDescription = null) },
                            onClick = {
                                attachMenuOpen = false
                                if (fileSupported) pickDocument.launch(arrayOf("*/*")) else mediaError = fileUnsupportedMessage
                            },
                        )
                        DropdownMenuItem(
                            text = { Text(stringResource(Res.string.send_location)) },
                            leadingIcon = {
                                if (requestingLocation) CircularProgressIndicator(modifier = Modifier.size(18.dp))
                                else Icon(Icons.Rounded.LocationOn, contentDescription = null)
                            },
                            onClick = {
                                attachMenuOpen = false
                                if (locationSupported) {
                                    requestLocationPermission.launch(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION))
                                } else {
                                    mediaError = locationUnsupportedMessage
                                }
                            },
                        )
                    }
                }
            }

            if (gifStickerEnabled) {
                var pickerOpen by rememberSaveable { mutableStateOf(false) }
                IconButton(onClick = { pickerOpen = true }, enabled = !busy) {
                    Icon(Icons.Rounded.EmojiEmotions, contentDescription = stringResource(Res.string.gif_sticker_cd), tint = c.t2)
                }
                if (pickerOpen) {
                    GifStickerPicker(
                        gifsAvailable = gifsAvailable, loadGifs = onLoadGifs, loadPreview = onLoadGifPreview,
                        onPickGif = { pickerOpen = false; onSendGif(it) },
                        onPickSticker = { pickerOpen = false; onSendSticker(it) },
                        onDismiss = { pickerOpen = false },
                    )
                }
            }

            // DESIGN.md §3 "a 46dp pill text field with a camera icon inside it" — plain
            // `OutlinedTextField` cannot go below Material3's own 56dp minimum height, so this is
            // a `BasicTextField` in a hand-drawn pill instead (same reason the rest of this
            // family's denser inputs already do this). While [isRecording] this pill's content is
            // replaced by the live recording indicator (feature request, Part A: "non vedo che il
            // messaggio si sta registrando... da quanto tempo") — same pill, same position, never
            // a second one bolted on beside it.
            Box(
                // The camera button inside the pill is a full 48 dp target now, so the pill's own vertical
                // padding moves to the text box and the start padding shrinks by the button's inner margin.
                Modifier.weight(1f).heightIn(min = 48.dp).clip(RoundedCornerShape(24.dp)).background(c.s2)
                    .padding(start = 2.dp, end = 14.dp),
                contentAlignment = Alignment.CenterStart,
            ) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(0.dp)) {
                    IconButton(onClick = { launchCamera() }, enabled = !busy && attachmentsEnabled, modifier = Modifier.size(48.dp)) {
                        Icon(Icons.Rounded.CameraAlt, contentDescription = stringResource(Res.string.attach_camera), tint = c.t3, modifier = Modifier.size(22.dp))
                    }
                    Box(Modifier.weight(1f).padding(vertical = 12.dp)) {
                        if (draft.isEmpty()) Text(stringResource(Res.string.message_hint), color = c.t3, style = BrainType.body)
                        BasicTextField(
                            value = draft, onValueChange = { draft = it },
                            textStyle = BrainType.body.copy(color = c.t1),
                            cursorBrush = SolidColor(c.aqua),
                            modifier = Modifier.fillMaxWidth(),
                            maxLines = 4,
                        )
                    }
                }
            }

            // Bug fix: a staged attachment (FIX 5) must show Send even with an empty draft — a
            // photo with no caption is a perfectly normal send, same as WhatsApp — see
            // [canSendComposer]'s own doc (pulled out as a plain function for that reason).
            if (!canSendComposer(draft, stagedAttachment)) {
                ComposerCircleButton(
                    onClick = { requestRecordPermission.launch(android.Manifest.permission.RECORD_AUDIO) },
                    enabled = !sending && !uploadingMedia,
                ) {
                    Icon(Icons.Rounded.Mic, contentDescription = stringResource(Res.string.recording_start), tint = c.bg)
                }
            } else {
                ComposerCircleButton(
                    onClick = {
                        if (sending || uploadingMedia) return@ComposerCircleButton
                        val editing = editingMessage
                        val nativeChannel = nativeSmsChannel
                        when {
                            editing != null -> onEdit(editing.eventId, draft)
                            // Checked BEFORE the native-SMS branch below: that bypass cannot
                            // carry an attachment at all (plain `SmsManager` text only, see
                            // [ConversationViewModel.sendStagedAttachment]'s own doc) — sending
                            // the image through the normal bridge path regardless of which
                            // "INVIA CON" chip is selected beats silently dropping it.
                            stagedAttachment != null -> onSendStagedAttachment(draft)
                            nativeChannel != null && selectedSendChannelId == nativeChannel.id -> { onCancelReply(); onSendNative(nativeChannel, draft) }
                            // Re-filtered against the final [draft] right before sending (see
                            // [activeMentions]'s own doc) — never the raw [selectedMentions] list
                            // as tracked: a mention Enrico manually deleted the "@Name" text for
                            // must not reach the wire as a stale `m.mentions` entry with nothing
                            // in the body to back it.
                            else -> onSend(draft, activeMentions(draft, selectedMentions))
                        }
                        editingMessage = null
                        selectedMentions = emptyList()
                        draft = ""
                    },
                    enabled = canSendComposer(draft, stagedAttachment) && !sending && !uploadingMedia,
                ) {
                    Icon(Icons.Rounded.ArrowUpward, contentDescription = stringResource(Res.string.send), tint = c.bg)
                }
            }
        }        }

        if (confirmDiscard) {
            AlertDialog(
                onDismissRequest = {
                    confirmDiscard = false
                    if (pausedByDialog) { pausedByDialog = false; if (capture?.session?.resume() != true) mediaError = resumeFailedMessage }
                },
                title = { Text(stringResource(Res.string.recording_discard_confirm_title)) },
                text = { Text(stringResource(Res.string.recording_discard_confirm_body, formatDuration(elapsedMillis))) },
                confirmButton = { TextButton(onClick = ::discardRecording) { Text(stringResource(Res.string.recording_discard_confirm_yes), color = c.rose) } },
                dismissButton = {
                    TextButton(onClick = {
                        confirmDiscard = false
                        if (pausedByDialog) { pausedByDialog = false; if (capture?.session?.resume() != true) mediaError = resumeFailedMessage }
                    }) { Text(stringResource(Res.string.recording_discard_confirm_no)) }
                },
            )
        }
    }

    viewerMxcUrl?.let { url ->
        ImageViewerDialog(
            images = viewerImages, initialIndex = initialPageIndexFor(viewerImages, url),
            loader = fullImages, mediaFiles = mediaFiles, onDismiss = { viewerMxcUrl = null },
        )
    }
    playerMxcUrl?.let { url -> VideoPlayerDialog(url, mediaFiles, onDismiss = { playerMxcUrl = null }) }
    if (showMediaGallery) {
        ChatMediaGalleryDialog(
            roomTitle = title, messages = messages, imageThumbnails = imageThumbnails, fullImages = fullImages,
            mediaFiles = mediaFiles, pdfThumbnails = pdfThumbnails, onDismiss = { showMediaGallery = false },
        )
    }
}

/** DESIGN.md §3 "ERI summary" lookback window and length threshold — a short recent slice, never
 * the whole history (a conversation can have thousands of messages; re-scanning all of them on
 * every recomposition for a placeholder heuristic would be pure waste). */
private const val ERI_CARD_LOOKBACK = 20
/** `internal`, not `private`: roadmap item 5 reuses this SAME threshold for the real "Riassumi"
 * chip's own long-text-message gate (see [MessageBubble]'s own call site, and
 * [shouldOfferVoiceSummary] in `MediaBubbles.kt` for the long-voice-note fallback that also reads
 * it) — one number for "what counts as long enough to summarize", not two that could drift apart. */
internal const val ERI_CARD_LONG_MESSAGE_CHARS = 280

/** Bug fix (FIX 5): whether the composer's trailing button should be "Send" (and enabled) rather
 * than the mic — pulled out as a plain function, not inlined at its two call sites, so the core
 * behavioural change ("a staged photo with an empty draft is still a real send, same as
 * WhatsApp — it is no longer true that an empty draft always means 'nothing to send'") is
 * unit-testable without Compose, and so the two call sites (the mic-vs-send branch, the Send
 * button's own `enabled`) can never drift apart on the same question. */
internal fun canSendComposer(draft: String, stagedAttachment: StagedAttachment?): Boolean =
    draft.isNotBlank() || stagedAttachment != null

/** At most this many suggestions in the "@" autocomplete dropdown (feature request) — a group
 * rarely has more than a handful of members worth scrolling through for this, and capping it
 * keeps the dropdown from pushing the composer itself off-screen on a small phone. */
private const val MENTION_SUGGESTION_LIMIT = 5

/** The trailing "@query" token at the END of [text] — e.g. `"Ciao @mar"` -> `"mar"`,
 * `"Ciao @"` -> `""`, `"Ciao"` -> `null`, `"mario@example.com"` -> `null` (an "@" preceded by a
 * non-whitespace, non-start character is not a mention trigger — the same convention WhatsApp's
 * own client and Element both use). Drives the composer's "@" mention autocomplete (feature
 * request: ERI Messaggi had zero mention support before this). Matched ONLY at the END of
 * [text], never mid-string: this composer's draft is a plain `String` via a `BasicTextField`, not
 * a `TextFieldValue` with a tracked cursor position (see [ConversationScreen]'s own `draft`
 * declaration) — covering every possible cursor position would need migrating that whole field,
 * a much larger change than this feature needs for the overwhelmingly common case of typing a
 * mention as the very next thing. A pure function, unit-testable without Compose. */
internal fun trailingMentionQuery(text: String): String? {
    val at = text.lastIndexOf('@')
    if (at < 0) return null
    if (at > 0 && !text[at - 1].isWhitespace()) return null
    val query = text.substring(at + 1)
    if (query.any { it.isWhitespace() }) return null
    return query
}

/** The subset of [tracked] (every [RoomMention] the composer's autocomplete has inserted into the
 * draft SO FAR — see [ConversationScreen]'s own `selectedMentions` doc) whose own "@" text is
 * still actually present in [text] right now — called right before a send, never trusting
 * [tracked] blindly: Enrico can select a suggestion and then simply backspace over it (or the
 * whole draft) before hitting send, and a stale mention must never reach
 * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.send] with nothing left in the body to
 * back it (an `m.mentions.user_ids` entry/pill for a name that is not actually in the message
 * would be, at best, confusing, and mautrix-whatsapp's own outbound conversion needs the pill to
 * actually be there to produce a real WhatsApp mention at all — see
 * [io.github.enricof64.eri.messaggi.data.mentionMessageContent]'s own doc). A pure function,
 * unit-testable without Compose. */
internal fun activeMentions(text: String, tracked: List<RoomMention>): List<RoomMention> =
    tracked.filter { text.contains("@${it.displayName}") }

/** The "@" autocomplete dropdown itself (feature request) — a plain `Column` of rows right above
 * the composer, DESIGN.md's own established "no new colours" rule: `s2`/`t1`/`line2`, the exact
 * same tokens [SendWithChip] right below already uses for its own pill, nothing invented for this
 * feature. Both themes work for free — every colour here comes from [BrainTheme.colors], which is
 * already theme-aware.
 *
 * [avatars] is the SAME [AvatarLoader] [ConversationScreen] threads to [ChatHeader]/
 * [FoldChatHeader] (bug fix: "quando taggo qualcuno posso vedere anche la sua foto?" — this
 * dropdown used to render a bare name, no [ChatAvatar] at all, unlike every other person-row in
 * this app). `null` only on [PendingComposeHost]'s "no room yet" screen (same guard
 * [ChatHeader]/[FoldChatHeader] already use for the exact same reason) — [roomMembers] is always
 * empty there too, so this row never actually shows with no loader to feed it; the guard is just
 * defensive, not a case ever hit live. No [ChatAvatar.phoneCandidate] here: a member's phone
 * candidate IS resolvable now (see [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.memberPhoneCandidate],
 * added for the "Partecipanti" screen), but this dense autocomplete row still skips the
 * Android-contacts-photo fallback on purpose — it would mean a synchronous contacts query per
 * keystroke while typing "@", for a dropdown the bridge avatar/initials already serve well
 * enough. Sized [MENTION_AVATAR_SIZE],
 * smaller than the 38-42dp header/bubble avatars: a dense, scannable dropdown row, not a header. */
@Composable
private fun MentionSuggestions(candidates: List<RoomMention>, avatars: AvatarLoader?, onSelect: (RoomMention) -> Unit) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxWidth().padding(horizontal = 12.dp)
            .clip(RoundedCornerShape(14.dp)).background(c.s2)
            .border(BorderStroke(1.dp, c.line2), RoundedCornerShape(14.dp)),
    ) {
        candidates.forEach { member ->
            Row(
                Modifier.fillMaxWidth().clickable { onSelect(member) }.padding(horizontal = 14.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                if (avatars != null) {
                    ChatAvatar(
                        displayName = member.displayName, avatarMxc = member.avatarMxc, phoneCandidate = null,
                        avatars = avatars, size = MENTION_AVATAR_SIZE, badgeBorderColor = c.s2,
                    )
                }
                Text(member.displayName, color = c.t1, style = BrainType.body)
            }
        }
    }
}

/** Dense-dropdown-row avatar size (see [MentionSuggestions]'s own doc) — smaller than every
 * header/bubble [ChatAvatar] (38-48dp across this screen and [ChatListScreen]), closer to the
 * compact 28dp avatar other dense list rows in this app already use. */
private val MENTION_AVATAR_SIZE = 28.dp

/** Group-bubble sender avatar, next to the name row above a received bubble (PO bug report vs
 * Element's own UI). Smaller than the dense-row 28dp [MENTION_AVATAR_SIZE] since this sits inline
 * with one line of small ([BrainType.meta]) text, but not smaller than 20dp: [Avatar]'s initials
 * fallback (common here — many WhatsApp ghosts never set a photo) uses a fixed ~13.5sp/18sp-line
 * `labelLarge` style below 44dp (see [io.github.enricof64.eri.ui.components.Avatar]) that already
 * clips at the dropdown's own 28dp only by a comfortable margin — 16dp made two bold initials
 * clip outright, so this stays at the top of the 16-20dp range instead. */
private val SENDER_AVATAR_SIZE = 20.dp

/** No inline media rendering (SPEC for this phase) — a photo/video/voice/file message shows a
 * short labelled placeholder instead of an empty-looking bubble or a raw filename, used only when
 * [ChatMessage.mediaUrl] itself is missing (see [mediaPreviewText]'s own doc). */
private fun tooLargeMessage(template: String, maxBytes: Long): String {
    val maxMb = maxBytes / (1024 * 1024)
    return String.format(java.util.Locale.getDefault(), template, maxMb)
}

/** DESIGN.md §3 "Header": back, 38dp avatar+badge, name 16sp/600 with the mono subtitle under it,
 * a call button, then the 32dp ERI orb — now a real menu ("Riassumi" / "Chiedi a ERI" / "Bozza di
 * risposta"), same anchored-[DropdownMenu]-on-its-own-button pattern this screen's own "+"
 * attachment menu and [ChatListScreen]'s [MuteDurationMenu] already use, not a new bottom sheet
 * invented for this one spot. */
@Composable
private fun ChatHeader(
    title: String,
    subtitle: String?,
    avatarMxc: String?,
    contactPhoneCandidate: String?,
    avatars: AvatarLoader?,
    badge: MessagingApp?,
    onBack: () -> Unit,
    onTitleClick: (() -> Unit)?,
    onCallClick: () -> Unit,
    onAssistSummarize: () -> Unit,
    onAssistAskEri: () -> Unit,
    onAssistDraftReply: () -> Unit,
    /** Feature request ("Media, link e documenti" per-chat gallery) — this header had no
     * overflow/menu affordance of its own before this round (unlike [FoldChatHeader]'s
     * [onMenuClick], which this round repurposes instead), so a new dedicated icon button is the
     * minimal addition, not a rewire of [onTitleClick] (that tap is reserved for the native
     * contact card / the "Partecipanti" group screen — see this screen's own doc on [onTitleClick]). */
    onMediaGalleryClick: () -> Unit = {},
    onSearchClick: () -> Unit = {},
    /** "Focus on this chat" (PO bug report, Fold 8 unfolded) at the 600-840dp width, where this
     * header (not [FoldChatHeader]) is what's shown — see [ConversationScreen]'s own doc on why
     * [onToggleFocus] is nullable: `null` (the phone/narrow call site's default) renders no button
     * at all, since that layout has no rail to hide in the first place. */
    isFocusMode: Boolean = false,
    onToggleFocus: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    // A dedicated key, not the shared [R.string.eri_summary_cd] ("ERI summary" — also used by
    // [ChatListScreen]'s own single-purpose summary orb and [CategoryPanel]'s): this orb is now a
    // three-action menu, not a summary shortcut, so "ERI summary" alone would mislabel it for
    // accessibility.
    val chatAssistCd = stringResource(Res.string.chat_assist_cd)
    var assistMenuOpen by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconButton(onClick = onBack) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(Res.string.back), tint = c.t1)
        }
        if (avatars != null) {
            ChatAvatar(title, avatarMxc, contactPhoneCandidate, avatars, size = 38.dp, app = badge, badgeBorderColor = c.bg)
            Spacer(modifier = Modifier.size(10.dp))
        }
        Column(
            Modifier.weight(1f).clickable(enabled = onTitleClick != null) { onTitleClick?.invoke() },
        ) {
            Text(
                title, style = BrainType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), color = c.t1,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            if (subtitle != null) {
                Text(
                    subtitle, style = BrainType.mono.copy(fontSize = 10.5.sp), color = c.t3,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        IconButton(onClick = onSearchClick) {
            Icon(Icons.Rounded.Search, contentDescription = stringResource(Res.string.search_cd), tint = c.t1)
        }
        IconButton(onClick = onMediaGalleryClick) {
            Icon(Icons.Rounded.PermMedia, contentDescription = stringResource(Res.string.media_gallery_cd), tint = c.t1)
        }
        IconButton(onClick = onCallClick) {
            Icon(Icons.Rounded.Call, contentDescription = stringResource(Res.string.call_cd), tint = c.t1)
        }
        if (onToggleFocus != null) {
            IconButton(onClick = onToggleFocus) {
                Icon(
                    if (isFocusMode) Icons.Rounded.FullscreenExit else Icons.Rounded.Fullscreen,
                    contentDescription = stringResource(if (isFocusMode) Res.string.collapse_chat_cd else Res.string.expand_chat_cd),
                    tint = c.t1,
                )
            }
        }
        Box {
            Box(
                Modifier.size(32.dp).clip(CircleShape).clickable(role = Role.Button, onClick = { assistMenuOpen = true })
                    .semantics { contentDescription = chatAssistCd },
                contentAlignment = Alignment.Center,
            ) { EriOrb(size = 32.dp, style = OrbStyle.TopBar) }
            DropdownMenu(expanded = assistMenuOpen, onDismissRequest = { assistMenuOpen = false }) {
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.chat_assist_summarize)) },
                    onClick = { assistMenuOpen = false; onAssistSummarize() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.chat_assist_ask)) },
                    onClick = { assistMenuOpen = false; onAssistAskEri() },
                )
                DropdownMenuItem(
                    text = { Text(stringResource(Res.string.chat_assist_draft)) },
                    onClick = { assistMenuOpen = false; onAssistDraftReply() },
                )
            }
        }
    }
}

/** DESIGN.md §4 (restyle stage 5), the Fold chat pane's own header: 72dp, 42dp avatar+badge, name
 * + mono subtitle, then OUTLINED (not filled) buttons for call/video/menu — [BrainOutlineIconButton],
 * the same component the rest of this app family already uses for an outlined circular action
 * (e.g. `PhoneApp`'s own header icons). No back arrow: unlike [ChatHeader], this pane has nothing
 * of its own to go "back" to — the rail is always one tap away (or, in focus mode, this header's
 * own fifth button right below) — and no ERI orb either: DESIGN.md §4's own one-line spec for this
 * header only calls out the avatar/name and the three outlined buttons, and this pane already has
 * its own ERI entry point lower down ([ReplyWithEriCard]), so a second one up here felt like
 * scope beyond what was actually asked, not a removal of anything that existed before (this
 * header is new in this stage, it never had an orb to begin with).
 *
 * Deviation this round (feature request, "Media, link e documenti"): a FOURTH outlined button,
 * one more than DESIGN.md §4's own three-button spec for this pane. [onMenuClick] itself is left
 * untouched (its own doc already calls it a no-op reserved for a future generic overflow menu —
 * repurposing it for this one specific feature would risk colliding with whatever that menu ends
 * up holding), so this adds a dedicated icon instead, matching the plain [ChatHeader]'s own new
 * button one-for-one rather than leaving the Fold pane without the feature at all.
 *
 * Second deviation, same round (PO bug report, Fold 8 unfolded): a FIFTH outlined button, "focus
 * on this chat" ([isFocusMode]/[onToggleFocus] — see [ConversationScreen]'s own doc on them). Not
 * in DESIGN.md §4 either, same "add a dedicated icon rather than overload [onMenuClick]" reasoning
 * as the media-gallery one right above it. One button, two icons: `Fullscreen` (expand) when
 * [isFocusMode] is off, `FullscreenExit` (collapse) when it's on — the single spot the task's own
 * "an obvious way back" requirement asks for, rather than a second button appearing only in focus
 * mode that Enrico would have to hunt for. */
@Composable
private fun FoldChatHeader(
    title: String,
    subtitle: String?,
    avatarMxc: String?,
    contactPhoneCandidate: String?,
    avatars: AvatarLoader?,
    badge: MessagingApp?,
    onTitleClick: (() -> Unit)?,
    onCallClick: () -> Unit,
    onVideoClick: () -> Unit,
    onMenuClick: () -> Unit,
    onMediaGalleryClick: () -> Unit = {},
    isFocusMode: Boolean = false,
    onToggleFocus: () -> Unit = {},
    onSearchClick: () -> Unit = {},
) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().statusBarsPadding().height(72.dp).padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        if (avatars != null) {
            ChatAvatar(title, avatarMxc, contactPhoneCandidate, avatars, size = 42.dp, app = badge, badgeBorderColor = c.bg)
        }
        Column(Modifier.weight(1f).clickable(enabled = onTitleClick != null) { onTitleClick?.invoke() }) {
            Text(
                title, style = BrainType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), color = c.t1,
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            if (subtitle != null) {
                Text(
                    subtitle, style = BrainType.mono.copy(fontSize = 10.5.sp), color = c.t3,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
            }
        }
        BrainOutlineIconButton(Icons.Rounded.Search, stringResource(Res.string.search_cd), onSearchClick, size = 36.dp)
        BrainOutlineIconButton(Icons.Rounded.PermMedia, stringResource(Res.string.media_gallery_cd), onMediaGalleryClick, size = 36.dp)
        BrainOutlineIconButton(Icons.Rounded.Call, stringResource(Res.string.call_cd), onCallClick, size = 36.dp)
        BrainOutlineIconButton(Icons.Rounded.Videocam, stringResource(Res.string.video_cd), onVideoClick, size = 36.dp)
        BrainOutlineIconButton(Icons.Rounded.MoreVert, stringResource(Res.string.menu_cd), onMenuClick, size = 36.dp)
        BrainOutlineIconButton(
            if (isFocusMode) Icons.Rounded.FullscreenExit else Icons.Rounded.Fullscreen,
            stringResource(if (isFocusMode) Res.string.collapse_chat_cd else Res.string.expand_chat_cd),
            onToggleFocus, size = 36.dp,
        )
    }
}

/** DESIGN.md §4 (restyle stage 5), the Fold chat pane's own "ERI card": "Rispondi con ERI" — ERI
 * drafting a reply Enrico can edit before sending is a real-feature-shaped idea, but this restyle
 * (same rule as every other ERI card in this app — [ChatListScreen]'s and this screen's own
 * [ChatEriSummaryCard]) makes no LLM/backend call. Deviation, noted in the PR: rather than
 * prefilling the composer with a generic placeholder draft (the other option DESIGN.md's own
 * handoff allowed), tapping this shows the same clear "not yet available" line
 * [AudioBubble]'s "Trascrivi" chip already uses for the identical honesty reason — a prefilled
 * draft is one accidental tap away from actually being SENT to a real contact, which is a much
 * worse failure mode than a chip that visibly does nothing yet. */
@Composable
private fun ReplyWithEriCard(onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = false)
        Text(stringResource(Res.string.reply_with_eri), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.weight(1f))
    }
}

/** DESIGN.md §3 "ERI summary": lilac 8% over `s1`, lilac 22% border, same pattern as [ChatListScreen]'s
 * own ERI card — a placeholder/local-heuristic line, no LLM/API call (see [ConversationScreen]'s
 * own doc on [initialUnreadCount]). */
@Composable
private fun ChatEriSummaryCard(unreadCount: Int, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val text = if (unreadCount > 0) {
        org.jetbrains.compose.resources.pluralStringResource(Res.plurals.eri_chat_summary_unread, unreadCount, unreadCount)
    } else {
        stringResource(Res.string.eri_chat_summary_long)
    }
    Row(
        modifier.fillMaxWidth().clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .clickable(onClick = onClick)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = false)
        Text(text, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
    }
}

/** The header orb's menu (see [ChatHeader]'s own doc): which of the three `/v1/messaging/chat-*`
 * actions is currently showing its own card/dialog. `null` (not part of this enum) means the
 * menu itself is closed — see [ConversationScreen]'s own `assistAction` doc. */
private enum class ChatAssistAction { SUMMARY, ASK, DRAFT }

/** "Riassumi"'s own inline card, in the exact slot [ChatEriSummaryCard] used to occupy — same
 * lilac visual language (lilac 8% over `s1`, lilac 22% border, [EriOrb] + one line of text,
 * DESIGN.md §3 "ERI summary"), but driven by a REAL [ChatAssistState] instead of a frozen count.
 * Capped height + scroll ([heightIn]/[verticalScroll]): a real tool/LLM answer can run to a full
 * paragraph, and this card must never push the message list off screen to make room for it. */
@Composable
private fun ChatAssistSummaryCard(state: ChatAssistState, onDismiss: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val isFailed = state is ChatAssistState.Failed
    Row(
        modifier.clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = state is ChatAssistState.Loading)
        val text = when (state) {
            // "Riassumi" is the fast, tool-less path (same shape as `/summarize`, `messaging.py`'s
            // own doc) — [R.string.summarizing_chip]'s existing "Riassunto…" copy fits it, not
            // [R.string.chat_assist_thinking]'s "can take about a minute" ([ChatAssistPanel]'s own
            // Ask/Draft loading copy, which both run a real ~57s tool-using turn instead).
            ChatAssistState.Loading -> stringResource(Res.string.summarizing_chip)
            is ChatAssistState.Done -> state.text.ifBlank { stringResource(Res.string.chat_assist_empty) }
            is ChatAssistState.Failed -> chatAssistErrorText(state.code)
            ChatAssistState.Idle -> ""
        }
        // A real tool/LLM answer can run to a full paragraph — capped + scrollable so this card
        // never pushes the message list below it off screen (same reasoning [ChatAssistDialog]'s
        // own `Done` branch documents for its own result text).
        Text(
            text, style = BrainType.bodySmall, color = if (isFailed) c.rose else c.t1,
            modifier = Modifier.weight(1f).heightIn(max = 180.dp).verticalScroll(rememberScrollState()),
        )
        IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
            Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
        }
    }
}

/** `no_profile`/`no_token` (ERI linking is optional in this app, SPEC §0) get the SAME clearer
 * hint [AiChip] already uses for the identical reason; `scope.primary_only` (the inbox-wide
 * "Chiedi a ERI" panel, single-tenant like `/pending-replies` — see [ChatListScreen]'s own
 * `InboxAssistSheet` doc) gets its own line rather than the generic failure text, since it is
 * not transient — every other code (network/HTTP/LLM) is a true error. Internal, not private:
 * [InboxAssistSheet] (a different file, same module) reuses it instead of a second copy. */
@Composable
internal fun chatAssistErrorText(code: String): String = when (code) {
    "no_profile", "no_token" -> stringResource(Res.string.ai_feature_needs_eri_profile)
    "scope.primary_only" -> stringResource(Res.string.chat_assist_primary_only)
    else -> stringResource(Res.string.chat_assist_failed)
}

/** Shared by "Chiedi a ERI" and "Bozza di risposta" (DESIGN.md §3's header orb menu): an INLINE
 * card in the normal layout flow — same lilac visual language as [ChatAssistSummaryCard] — never
 * a modal [Dialog]. The task's own explicit requirement is that waiting for ERI (~57s for either
 * of these two, `messaging.py`'s own doc) must not block the rest of the chat screen: a `Dialog`
 * is a separate window that eats every touch outside it, so the ONLY way back to the chat while
 * loading would be dismissing it — which would also abandon the question/draft just submitted.
 * Rendered where [ChatEriSummaryCard] used to live (see [ConversationScreen]'s own call site),
 * the list below keeps scrolling and the composer keeps working while this is showing.
 *
 * [state] is [ConversationViewModel.chatAssist] — [Idle]/[Failed] show the input field + submit
 * button (a failure never locks the user out of retrying from the SAME card), [Loading] shows
 * "ERI sta pensando…" instead of a bare spinner (the task's own explicit ask: not "a spinner that
 * looks stuck"), [Done] shows the result text and, if [resultActionLabel] is non-null (draft
 * only — [chat-ask] has nothing to "use"), the explicit action button that loads it elsewhere. */
@Composable
private fun ChatAssistPanel(
    title: String,
    inputLabel: String,
    submitLabel: String,
    inputRequired: Boolean,
    state: ChatAssistState,
    onSubmit: (String) -> Unit,
    onDismiss: () -> Unit,
    resultActionLabel: String? = null,
    onResultAction: (String) -> Unit = {},
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    var input by rememberSaveable { mutableStateOf("") }
    Column(
        modifier.clip(shape)
            .background(c.s1).background(c.lilac.copy(alpha = 0.08f))
            .border(1.dp, c.lilac.copy(alpha = 0.22f), shape)
            .padding(16.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = state is ChatAssistState.Loading)
            Text(
                title, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1,
                modifier = Modifier.weight(1f),
            )
            IconButton(onClick = onDismiss, modifier = Modifier.size(28.dp)) {
                Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
            }
        }
        Spacer(Modifier.size(10.dp))
        when (state) {
            ChatAssistState.Loading -> {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    CircularProgressIndicator(strokeWidth = 2.dp, color = c.lilac, modifier = Modifier.size(16.dp))
                    Text(stringResource(Res.string.chat_assist_thinking), style = BrainType.bodySmall, color = c.t2)
                }
            }
            is ChatAssistState.Done -> {
                Text(
                    state.text.ifBlank { stringResource(Res.string.chat_assist_empty) },
                    style = BrainType.bodySmall, color = c.t1,
                    modifier = Modifier.heightIn(max = 220.dp).verticalScroll(rememberScrollState()),
                )
                if (resultActionLabel != null && state.text.isNotBlank()) {
                    Spacer(Modifier.size(12.dp))
                    Button(onClick = { onResultAction(state.text) }, modifier = Modifier.align(Alignment.End)) {
                        Text(resultActionLabel)
                    }
                }
            }
            else -> {
                // Idle (first open) or Failed (retry without leaving this card) both show the
                // same input + submit — a failure's error text on top of it, never instead of it.
                if (state is ChatAssistState.Failed) {
                    Text(
                        chatAssistErrorText(state.code), style = BrainType.bodySmall, color = c.rose,
                        modifier = Modifier.padding(bottom = 10.dp),
                    )
                }
                OutlinedTextField(
                    value = input, onValueChange = { input = it },
                    label = { Text(inputLabel) },
                    modifier = Modifier.fillMaxWidth(),
                )
                Spacer(Modifier.size(12.dp))
                Button(
                    onClick = { onSubmit(input.trim()) },
                    enabled = inputRequired.not() || input.isNotBlank(),
                    modifier = Modifier.align(Alignment.End),
                ) { Text(submitLabel) }
            }
        }
    }
}

/** Bug fix (FIX 5, real-device report: "quando scatto un'immagine... invia immediatamente...
 * invece dovrebbe tornare sul messaggio"): the WhatsApp-style "staged, awaiting caption + explicit
 * send" row for a just-picked/just-captured [StagedAttachment], shown right above the composer —
 * see [ConversationViewModel.stagedAttachment]'s own doc. Deliberately a simple icon+label chip,
 * not a real decoded thumbnail: this is a bug-fix round, not a redesign, and the behavioural fix
 * (stage, don't auto-send) does not need one to be correct — a future stage can add a real
 * preview image on top of this same staging mechanism. */
@Composable
private fun StagedAttachmentPreview(staged: StagedAttachment, onRemove: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Row(
        modifier.fillMaxWidth().clip(shape).background(c.s2)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Box(
            Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)).background(c.s1),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                if (staged.isVideo) Icons.Rounded.Videocam else Icons.Rounded.PhotoLibrary,
                contentDescription = null, tint = c.t2, modifier = Modifier.size(18.dp),
            )
        }
        Text(
            stringResource(if (staged.isVideo) Res.string.staged_video_ready else Res.string.staged_photo_ready),
            style = BrainType.bodySmall, color = c.t2, maxLines = 2, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f),
        )
        IconButton(onClick = onRemove, modifier = Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.cancel), tint = c.t3)
        }
    }
}

/** Synthetic [AudioPlaybackController] event id for a staged, not-yet-sent voice note (feature
 * request, Part B) — the file has no real `event_id` yet (the message does not exist on the wire
 * until Send is tapped), but [AudioPlaybackController.toggle]/[stopIfPlaying] need SOME stable
 * key to track "is THIS the thing currently playing" against. Never collides with a real one:
 * Matrix event ids always start with `$`. */
private const val STAGED_VOICE_NOTE_EVENT_ID = "staged-voice-note"

/** Raw `MediaRecorder.getMaxAmplitude()` output (0..32767 for 16-bit audio) to a `0f..1f` visual
 * scale for [RecordingIndicatorContent]'s pulsing dot (feature request, Part A point 2) — a pure
 * function so it is unit-testable without a real recorder (see [VoiceRecorder.currentAmplitude]'s
 * own doc on why that one itself is not, in this module with no Robolectric/mockk). `sqrt`, same
 * compression [bucketize] in `WaveformExtractor.kt` already uses for the received-voice-note
 * waveform (loudness reads as roughly logarithmic, and a plain linear scale makes normal speech
 * barely move the dot) — a small floor keeps the dot from ever visually "turning off" while still
 * recording, same `0.05f`-style convention [bucketize] documents for its own bars. */
internal fun normalizedAmplitude(raw: Int): Float =
    sqrt((raw.coerceAtLeast(0) / 32767f).coerceIn(0f, 1f)).coerceIn(0.22f, 1f)

/** WhatsApp-style recording panel (SPEC 430) shown in place of the composer row while recording:
 * a top line with the elapsed time (frozen while paused) and the live level bars from [levels],
 * and below it a row with the round trash button (discard), a wide pill that pauses
 * ("Pausa") or resumes ("Riprendi") and the round green send button (stop and stage).
 * All state lives in the caller; this only draws and reports taps. While paused the bars stay
 * frozen as the waveform captured so far. Listening back is not offered mid-recording: the
 * encoder's file is not finalised until it stops, so playback happens in [VoiceNoteReviewRow]
 * right after Send. */
@Composable
private fun VoiceRecordingPanel(
    elapsedMillis: Long,
    levels: FloatArray,
    isPaused: Boolean,
    onTogglePause: () -> Unit,
    onDiscard: () -> Unit,
    onSend: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val dotScale by animateFloatAsState(
        targetValue = if (isPaused) 0.6f else 0.7f + 0.3f * (levels.lastOrNull() ?: 0f),
        animationSpec = tween(RECORDING_POLL_INTERVAL_MILLIS.toInt()), label = "recording-dot",
    )
    val recordingDescription = stringResource(Res.string.recording_in_progress_cd)
    Column(modifier, verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 6.dp).semantics { contentDescription = recordingDescription },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Box(Modifier.size(12.dp).scale(dotScale).clip(CircleShape).background(c.rose.copy(alpha = if (isPaused) 0.5f else 1f)))
            Text(formatDuration(elapsedMillis), style = BrainType.mono.copy(fontSize = 15.sp), color = c.t1)
            WaveformBars(
                waveform = levels, playedFraction = 1f, fg = if (isPaused) c.t3 else c.rose, onSeek = {},
                modifier = Modifier.weight(1f).height(28.dp),
            )
        }
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            IconButton(
                onClick = onDiscard,
                modifier = Modifier.size(48.dp).clip(CircleShape).background(c.rose.copy(alpha = 0.16f)),
            ) {
                Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.discard_voice_note_cd), tint = c.rose)
            }
            val pillBg = if (isPaused) VoicePausedPillGreen else c.s2
            val pillFg = if (isPaused) VoicePausedPillText else c.t1
            val pillLabel = stringResource(if (isPaused) Res.string.recording_resume_label else Res.string.recording_pause_label)
            Row(
                Modifier.weight(1f).height(48.dp).clip(RoundedCornerShape(24.dp)).background(pillBg)
                    .clickable(role = Role.Button, onClick = onTogglePause)
                    .semantics { contentDescription = pillLabel },
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.Center,
            ) {
                Icon(if (isPaused) Icons.Rounded.Mic else Icons.Rounded.Pause, contentDescription = null, tint = pillFg, modifier = Modifier.size(20.dp))
                Spacer(Modifier.width(8.dp))
                Text(pillLabel, style = BrainType.body, color = pillFg)
            }
            IconButton(
                onClick = onSend,
                modifier = Modifier.size(48.dp).clip(CircleShape).background(VoiceSendGreen),
            ) {
                Icon(Icons.Rounded.ArrowUpward, contentDescription = stringResource(Res.string.recording_send_cd), tint = Color.White)
            }
        }
    }
}

// Fixed, theme-independent greens (WhatsApp-like, contrast checked against white / dark-green text).
private val VoiceSendGreen = Color(0xFF1B8A4B)
private val VoicePausedPillGreen = Color(0xFFD6F0DD)
private val VoicePausedPillText = Color(0xFF14532D)

/** The WhatsApp-style "review before send" row for a just-finished, staged recording (feature
 * request, Part B — the request's own primary ask: "ti dà la possibilità di scegliere se
 * inviarlo, cancellarlo... potenzialmente riascoltarlo prima di inviarlo"). Reuses the EXACT same
 * playback mechanism as a received voice note's own bubble — [AudioPlaybackController] already
 * plays from a plain local [java.io.File] (see that class's own doc: that is exactly what a
 * staged, not-yet-uploaded recording already is), and [WaveformExtractor]/[WaveformBars] decode
 * and render it the same way [AudioBubble] does for a finished, downloaded one — no second player
 * or waveform renderer built for this. */
@Composable
private fun VoiceNoteReviewRow(
    staged: StagedVoiceNote,
    audioController: AudioPlaybackController,
    onDiscard: () -> Unit,
    onSend: () -> Unit,
    /** Continue recording on top of this note; `null` hides the button (previews). */
    onResume: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    var waveform by remember(staged.file) { mutableStateOf<FloatArray?>(null) }
    LaunchedEffect(staged.file) { waveform = WaveformExtractor.extract(staged.file) }
    val isThis = audioController.playingEventId == STAGED_VOICE_NOTE_EVENT_ID
    val durationMillis = if (isThis && audioController.durationMillis > 0) audioController.durationMillis else staged.durationMillis.toInt()
    val positionMillis = if (isThis) audioController.positionMillis else 0
    val playedFraction = if (durationMillis > 0) (positionMillis.toFloat() / durationMillis).coerceIn(0f, 1f) else 0f

    Column(modifier) {
    if (staged.interrupted) {
        // SPEC 496: the recording was cut short by something other than Enrico; nothing was lost.
        Text(
            stringResource(Res.string.voice_draft_interrupted),
            color = c.t2, style = BrainType.meta,
            modifier = Modifier.padding(start = 4.dp, bottom = 6.dp),
        )
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        IconButton(
            onClick = onDiscard,
            modifier = Modifier.size(48.dp).clip(CircleShape).background(c.s2),
        ) {
            Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.discard_voice_note_cd), tint = c.rose)
        }
        if (onResume != null) {
            IconButton(
                onClick = onResume,
                modifier = Modifier.size(48.dp).clip(CircleShape).background(c.s2),
            ) {
                Icon(Icons.Rounded.Mic, contentDescription = stringResource(Res.string.voice_draft_resume_cd), tint = c.t1)
            }
        }
        Box(
            Modifier.weight(1f).heightIn(min = 46.dp).clip(RoundedCornerShape(23.dp)).background(c.s2)
                .padding(horizontal = 10.dp, vertical = 8.dp),
            contentAlignment = Alignment.CenterStart,
        ) {
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                IconButton(
                    onClick = { audioController.toggle(STAGED_VOICE_NOTE_EVENT_ID, staged.file) },
                    modifier = Modifier.size(32.dp).clip(CircleShape).background(c.t1),
                ) {
                    if (isThis && audioController.isPlaying) {
                        Icon(Icons.Rounded.Pause, contentDescription = stringResource(Res.string.audio_pause), tint = c.bg)
                    } else {
                        Icon(Icons.Rounded.PlayArrow, contentDescription = stringResource(Res.string.audio_play), tint = c.bg)
                    }
                }
                WaveformBars(
                    waveform = waveform, playedFraction = playedFraction, fg = c.t1,
                    onSeek = { fraction -> if (isThis && durationMillis > 0) audioController.seekTo((fraction * durationMillis).toInt()) },
                    modifier = Modifier.weight(1f).height(28.dp),
                )
                Text(
                    formatDuration(if (isThis && audioController.isPlaying) (durationMillis - positionMillis).toLong() else durationMillis.toLong()),
                    style = BrainType.mono.copy(fontSize = 10.sp), color = c.t2,
                )
            }
        }
        ComposerCircleButton(
            onClick = onSend,
        ) {
            Icon(Icons.Rounded.ArrowUpward, contentDescription = stringResource(Res.string.send), tint = c.bg)
        }
    }
    }
}

/** DESIGN.md §3 composer "INVIA CON" row: one chip per account genuinely available for sending in
 * THIS room right now — the room's own account (always shown, always the default) plus, only on
 * an SMS/RCS room with an Italian SIM active, the native-SMS bypass alternative (see
 * [ConversationScreen]'s own doc on [ComposerChannel.NativeSms] for why this is the one real
 * choice an already-open room can offer, unlike "Nuovo messaggio"'s full channel picker). */
@Composable
private fun SendWithRow(
    roomLabel: String,
    roomBadge: MessagingApp?,
    nativeSms: ComposerChannel.NativeSms?,
    selectedId: String?,
    onSelect: (String) -> Unit,
) {
    val c = BrainTheme.colors
    if (nativeSms == null) {
        // No real choice (the common case): a quiet one-line caption saying which account sends, not a row of
        // chips with a lone chip in it — it takes a third of the height and nothing to tap.
        Row(
            Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 2.dp).semantics(mergeDescendants = true) {},
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            if (roomBadge != null) SendWithBadge(roomBadge, size = 14.dp)
            Text(stringResource(Res.string.composer_send_with_label), color = c.t3, style = BrainType.meta)
            Text(roomLabel, color = c.t2, style = BrainType.meta.copy(fontWeight = FontWeight.SemiBold), maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        return
    }
    Row(
        Modifier.fillMaxWidth().padding(horizontal = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Text(stringResource(Res.string.composer_send_with_label), color = c.t3, style = BrainType.meta, modifier = Modifier.padding(end = 4.dp))
        MessaggiChip(
            label = roomLabel, selected = selectedId == null || selectedId == ROOM_CHANNEL_ID, compact = true,
            onClick = { onSelect(ROOM_CHANNEL_ID) }, leading = roomBadge?.let { badge -> { SendWithBadge(badge, size = 16.dp) } },
        )
        MessaggiChip(label = nativeSms.label, selected = selectedId == nativeSms.id, compact = true, onClick = { onSelect(nativeSms.id) })
    }
}

@Composable
private fun SendWithBadge(app: MessagingApp, size: androidx.compose.ui.unit.Dp) {
    Box(Modifier.size(size).clip(CircleShape).background(app.color), contentAlignment = Alignment.Center) {
        Icon(app.icon, contentDescription = null, tint = Color.White, modifier = Modifier.size(size * 0.6f))
    }
}

/** Stable id for "this room's own channel" selection — never persisted across rooms (see
 * [io.github.enricof64.eri.messaggi.data.ComposerPrefs.channelIdFor]'s doc: it is keyed by
 * roomId, this constant is only ever compared within one already-selected room). */
internal const val ROOM_CHANNEL_ID = "this-room"

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun MessageBubble(
    msg: ChatMessage, showSenderName: Boolean,
    /** Group-bubble sender photo (PO bug report vs Element) — looked up by [ConversationScreen]
     * from [RoomMention.avatarMxc] (its own `senderAvatarsByUserId` doc), `null` whenever the
     * bridge never sent that member an `avatar_url`. [avatars] is the SAME [AvatarLoader]
     * [ConversationScreen] threads to its header/mention dropdown — `null` here only for this
     * function's own `@Preview`s below, which render no real loader. */
    senderAvatarMxc: String? = null,
    avatars: AvatarLoader? = null,
    maxWidth: Dp, voiceBubbleWidth: Dp = VOICE_BUBBLE_WIDTH, canEdit: Boolean, onStartEdit: () -> Unit,
    imageThumbnails: ImageThumbnailLoader, mediaFiles: MediaFileCache, pdfThumbnails: PdfThumbnailLoader, staticMaps: StaticMapLoader,
    audioController: AudioPlaybackController,
    onOpenImage: (String) -> Unit, onOpenVideo: (String) -> Unit,
    onOpenFile: (file: File, filename: String, mimeType: String?) -> Unit, onFileOpenFailed: () -> Unit,
    /** Roadmap item 5 (on-demand transcription + summary) — [aiState] is this ONE message's own
     * [MessageAiState] (`Idle` for everything except the handful currently transcribing/
     * summarizing/done/failed — see [ConversationViewModel.messageAi]'s own doc), the three
     * callbacks forward a tap on "Trascrivi"/"Riassumi" to [ConversationViewModel.transcribe]/
     * [ConversationViewModel.summarizeVoiceNote]/[ConversationViewModel.summarizeText]. Defaulted
     * so this function's own `@Preview`s below (which render no real AI state) keep compiling. */
    aiState: MessageAiState = MessageAiState.Idle,
    onTranscribe: () -> Unit = {},
    onSummarizeVoice: () -> Unit = {},
    onSummarizeText: () -> Unit = {},
    /** See [ConversationScreen]'s own doc on [ConversationScreen]'s `reactionsEnabled` parameter —
     * gates BOTH the long-press quick-react row and whether an existing pill is tappable, never
     * whether one is SHOWN (a received reaction always renders, see that doc). */
    reactionsEnabled: Boolean = false,
    onToggleReaction: (String) -> Unit = {},
    canReply: Boolean = false,
    onReply: () -> Unit = {},
    quote: ReplyQuote? = null,
    highlighted: Boolean = false,
    /** The in-conversation search text: every occurrence in a text bubble is marked. */
    searchQuery: String = "",
    onQuoteClick: (String) -> Unit = {},
    reduceMotion: Boolean = false,
    /** Long-press «Inoltra» is offered only when there is somewhere to forward to. */
    forwardAvailable: Boolean = false,
    onForward: () -> Unit = {},
    /** Multi-selection: while [selectionMode] a tap (or long press) anywhere on the row toggles it. */
    selectionMode: Boolean = false,
    selected: Boolean = false,
    onToggleSelect: () -> Unit = {},
    linkPreviews: io.github.enricof64.eri.messaggi.data.LinkPreviewLoader? = null,
) {
    if (msg.msgtype == "m.notice") {
        NoticeLine(msg.body)
        return
    }
    val c = BrainTheme.colors
    // A native-SMS overlay bubble (feature request: never a real Matrix event — see
    // [io.github.enricof64.eri.messaggi.domain.PendingSms.toChatMessage]'s own doc) can never be
    // reacted to even on an otherwise-[reactionsEnabled] room: there is no `event_id` a reaction
    // could target. Defensive on top of [reactionsEnabled] already defaulting to `false` on the
    // one screen ([PendingComposeHost]) that ever shows these — not expected to matter today, but
    // cheap insurance against a future call site enabling reactions on a merged list like
    // [io.github.enricof64.eri.messaggi.ui.ConversationViewModel.messages] without re-checking this.
    val canReact = reactionsEnabled && !msg.eventId.startsWith(LOCAL_SMS_EVENT_ID_PREFIX)
    // Long-press menu rows (Copia/Inoltra/Condividi work on ANY message with text — SMS and
    // received ones included — so the old "only if canEdit/canReact/canReply" gate is gone).
    val menuEntries = messageMenuEntries(msg, canReact, canReply, canEdit, forwardAvailable, canSelect = true)
    val menuContext = LocalContext.current
    val copiedText = stringResource(Res.string.copied_toast)
    val clipboard = LocalClipboardManager.current
    // DESIGN.md §3 "Bubbles": received = `s1` bg, radius 20/20/20/6 (tail bottom-left); sent =
    // `t1` bg with `bg`-colour text, radius 20/20/6/20 (tail bottom-right).
    // SPEC §411: a sent bubble takes the chat's tone from the preset in force (pastel per chat by default);
    // «Minimal» (no tone) keeps the original `t1` bubble with `bg` text.
    val tone = if (msg.mine) LocalChatColorPreset.current.toneFor(msg.roomId) else null
    val bg = if (!msg.mine) c.s1 else tone?.bg(c.isDark) ?: c.t1
    val fg = if (!msg.mine) c.t1 else tone?.fg(c.isDark) ?: c.bg
    val shape = if (msg.mine) {
        RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomEnd = 6.dp, bottomStart = 20.dp)
    } else {
        RoundedCornerShape(topStart = 20.dp, topEnd = 20.dp, bottomEnd = 20.dp, bottomStart = 6.dp)
    }
    val align = if (msg.mine) Alignment.End else Alignment.Start
    val highlightColor by animateColorAsState(
        if (highlighted) c.t3.copy(alpha = 0.22f) else Color.Transparent,
        animationSpec = if (reduceMotion) snap() else tween(300), label = "replyHighlight",
    )
    val selectedTint = if (selected) c.aqua.copy(alpha = 0.16f) else Color.Transparent
    SwipeToReplyBox(enabled = canReply && !selectionMode, onReply = onReply, modifier = Modifier.fillMaxWidth().background(highlightColor).background(selectedTint)) {
    Box(Modifier.fillMaxWidth()) {
    Column(Modifier.fillMaxWidth().padding(start = if (selectionMode) 36.dp else 12.dp, end = 12.dp, top = 4.dp, bottom = 4.dp), horizontalAlignment = align) {
        // DESIGN.md §3's own explicit bug fix: a sender name is shown ONLY in a real group chat
        // with more than one non-mine sender — never in a 1:1, however many MXIDs a ghost/own-
        // account quirk happens to add to the room (see [isGroupConversation]'s own doc).
        if (!msg.mine && showSenderName) {
            Row(
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
                modifier = Modifier.padding(bottom = 2.dp, start = 4.dp),
            ) {
                // Same [ChatAvatar] every other avatar in this app uses (header, Partecipanti,
                // "@" mention dropdown) — never a bespoke renderer, so a missing photo falls back
                // to initials exactly like everywhere else, never a crash or a blank gap.
                if (avatars != null) {
                    ChatAvatar(displayName = msg.senderName, avatarMxc = senderAvatarMxc, phoneCandidate = null, avatars = avatars, size = SENDER_AVATAR_SIZE)
                }
                Text(msg.senderName, style = BrainType.meta, color = senderColor(msg.sender))
            }
        }
        // Long-press menu (feature request: `m.reaction` quick-react row — EXTENDS the existing
        // "long-press to edit" gesture rather than adding a conflicting sibling one, per this
        // module's own PR description: a single long-press now opens ONE anchored menu with
        // whichever of the two actions actually apply here, same pattern [ChatHeader]'s own
        // `assistMenuOpen`/[DropdownMenu] already uses). `remember` (not hoisted) is correct for
        // this plain per-bubble open/closed flag: each [MessageBubble] call in the `LazyColumn`
        // above is keyed by its own `event_id` (see [TimelineItem.Message.key]), so this slot never
        // bleeds into a different message's menu across recomposition/reordering.
        var reactionMenuOpen by remember { mutableStateOf(false) }
        // SPEC §411: a voice message has its two round AI buttons to the right of the bubble.
        val voiceActions = msg.msgtype == "m.audio" && msg.mediaUrl != null
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        Box {
            Box(
                Modifier.widthIn(max = if (voiceActions) maxWidth - VOICE_ACTION_SIZE - 6.dp else maxWidth).clip(shape).background(bg)
                    // `combinedClickable` still needs an `onClick` even when there is nothing to
                    // do with a plain tap on a bubble. `null` (no long-press feedback at all,
                    // today's exact pre-reaction behaviour) only when NEITHER editing NOR reacting
                    // applies here — never a dead gesture that opens an empty menu.
                    .combinedClickable(onClick = {}, onLongClick = if (menuEntries.isNotEmpty() && !selectionMode) { { reactionMenuOpen = true } } else null)
                    .padding(horizontal = 12.dp, vertical = 8.dp),
            ) {
                Column {
                if (quote != null) ReplyQuoteBlock(quote, fg, onClick = { onQuoteClick(msg.replyToEventId.orEmpty()) })
                when (msg.msgtype) {
                    "m.image" -> Box(Modifier.padding(4.dp)) { ImageBubble(msg, imageThumbnails, fg, onOpen = onOpenImage) }
                    "m.video" -> Box(Modifier.padding(4.dp)) { VideoBubble(msg, onOpen = onOpenVideo) }
                    "m.audio" -> AudioBubble(
                        msg, mediaFiles, audioController, fg, bg, aiState,
                        onTranscribe = onTranscribe, onSummarize = onSummarizeVoice, width = voiceBubbleWidth,
                    )
                    "m.file" -> FileBubble(msg, mediaFiles, pdfThumbnails, fg, onOpen = onOpenFile, onFailed = onFileOpenFailed)
                    "m.location" -> LocationBubble(msg, fg, staticMaps)
                    else -> {
                        val bodyText = displayBody(msg)
                        if (searchQuery.isNotBlank() && msg.msgtype == "m.text") {
                            Text(searchHighlighted(mentionHighlightedText(bodyText, msg.mentions), searchQuery, fg), color = fg, style = BrainType.body)
                        } else if (msg.mentions.isEmpty()) {
                            Text(bodyText, color = fg, style = BrainType.body)
                        } else {
                            // Visually recognizing a received "@" mention (feature request) —
                            // bold, not a new colour, per DESIGN.md's monochrome-with-sparse-color
                            // rule (same choice already made for every other restyle accent in
                            // this module). Only the plain-text `m.text` bubble: a caption on a
                            // media bubble would need its own span-aware renderer, out of scope
                            // this round.
                            Text(mentionHighlightedText(bodyText, msg.mentions), color = fg, style = BrainType.body)
                        }
                        if (linkPreviews != null && msg.msgtype == "m.text" && !msg.fromPhone) {
                            val previewUrl = remember(msg.body) { firstPreviewUrl(msg.body) }
                            if (previewUrl != null) LinkPreviewCard(previewUrl, linkPreviews, imageThumbnails, fg, Modifier.padding(top = 6.dp))
                        }
                        // Roadmap item 5: "Riassumi" on a long TEXT message only (`m.text` — a
                        // media event with no url that fell back to this same branch, e.g. a
                        // `m.video` with no `info`, has nothing of its own worth summarizing).
                        if (msg.msgtype == "m.text" && !msg.fromPhone && bodyText.length >= ERI_CARD_LONG_MESSAGE_CHARS) {
                            Row(Modifier.padding(top = 4.dp)) {
                                AiChip(
                                    label = stringResource(Res.string.summarize_chip), loadingLabel = stringResource(Res.string.summarizing_chip),
                                    failedLabel = stringResource(Res.string.summarize_failed), state = aiState, forTranscript = false,
                                    fg = fg, onClick = onSummarizeText,
                                )
                            }
                            AiFailureLine(aiState, stringResource(Res.string.summarize_failed), fg, Modifier.padding(top = 2.dp))
                            val summary = (aiState as? MessageAiState.Done)?.summary
                            if (summary != null) {
                                AiResultBlock(transcript = null, summary = summary, fg = fg, modifier = Modifier.padding(top = 4.dp))
                            }
                        }
                    }
                }
                Row(Modifier.padding(top = if (voiceActions) 4.dp else 0.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (msg.edited) {
                        // DESIGN.md §3: "time inside the bubble, mono 10sp, 60% opacity" — the
                        // same 60% applies to this suffix, now that both sit directly on the
                        // bubble's own `bg` (never the screen default `t3`, which disappears on
                        // a sent `t1` bubble — see this function's own [fg] doc).
                        Text(stringResource(Res.string.edited_suffix), color = fg.copy(alpha = 0.6f), style = BrainType.mono.copy(fontSize = 10.sp))
                    }
                    if (msg.fromPhone) {
                        // «from this phone»: this message exists only in the phone's own SMS provider.
                        Text(stringResource(Res.string.sms_from_phone_marker), color = fg.copy(alpha = 0.6f), style = BrainType.mono.copy(fontSize = 10.sp))
                    }
                    Text(
                        bubbleTimeFormatter.format(Instant.ofEpochMilli(msg.timestampMillis).atZone(ZoneId.systemDefault())),
                        color = fg.copy(alpha = 0.6f), style = BrainType.mono.copy(fontSize = 10.sp),
                    )
                }
                }
            }
            // The menu this long press opens — a quick-react row ([canReact]) and/or "Modifica"
            // ([canEdit]), whichever actually apply to THIS message (see this function's own doc
            // on why both now share one gesture instead of two conflicting ones).
            DropdownMenu(expanded = reactionMenuOpen, onDismissRequest = { reactionMenuOpen = false }) {
                if (canReact) {
                    Row(
                        Modifier.padding(horizontal = 12.dp, vertical = 6.dp),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        for (emoji in QUICK_REACTIONS) {
                            Text(
                                emoji, style = BrainType.body.copy(fontSize = 22.sp),
                                modifier = Modifier.clickable {
                                    reactionMenuOpen = false
                                    onToggleReaction(emoji)
                                },
                            )
                        }
                    }
                }
                if (MessageMenuEntry.REPLY in menuEntries) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.reply_action)) },
                        onClick = { reactionMenuOpen = false; onReply() },
                    )
                }
                if (MessageMenuEntry.COPY in menuEntries) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.copy_action)) },
                        onClick = {
                            reactionMenuOpen = false
                            messageActionText(msg)?.let { text ->
                                clipboard.setText(AnnotatedString(text))
                                // Android 13+ shows its own clipboard confirmation: no second toast.
                                if (android.os.Build.VERSION.SDK_INT < 33) {
                                    android.widget.Toast.makeText(menuContext, copiedText, android.widget.Toast.LENGTH_SHORT).show()
                                }
                            }
                        },
                    )
                }
                if (MessageMenuEntry.FORWARD in menuEntries) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.forward_action)) },
                        onClick = { reactionMenuOpen = false; onForward() },
                    )
                }
                if (MessageMenuEntry.SHARE in menuEntries) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.share_action)) },
                        onClick = {
                            reactionMenuOpen = false
                            messageActionText(msg)?.let { text ->
                                val send = android.content.Intent(android.content.Intent.ACTION_SEND).apply {
                                    type = "text/plain"
                                    putExtra(android.content.Intent.EXTRA_TEXT, text)
                                }
                                runCatching {
                                    menuContext.startActivity(
                                        android.content.Intent.createChooser(send, null).addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK),
                                    )
                                }
                            }
                        },
                    )
                }
                if (canEdit) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.edit_message_action)) },
                        onClick = { reactionMenuOpen = false; onStartEdit() },
                    )
                }
                if (MessageMenuEntry.SELECT in menuEntries) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.select_action)) },
                        onClick = { reactionMenuOpen = false; onToggleSelect() },
                    )
                }
            }
        }
        if (voiceActions) {
            VoiceAiActions(msg, aiState, onTranscribe = onTranscribe, onSummarize = onSummarizeVoice)
        }
        }
        // The small "👍 2"-style pills (feature request: `m.reaction` support) — only when this
        // message actually has at least one, same "never shown for the overwhelming common case"
        // expectation [ChatMessage.reactions]'s own doc states. Aligned by the enclosing Column's
        // own [align] (no separate alignment logic needed here: a plain Column child already
        // follows its parent's `horizontalAlignment`, same as the sender-name Row above it does).
        if (msg.reactions.isNotEmpty()) {
            ReactionPillsRow(msg.reactions, canReact = canReact, onToggle = onToggleReaction)
        }
    }
    if (selectionMode) {
        // Covers the whole row (it sits above the bubble's own gestures: photo, voice, links) so a tap only selects.
        Box(
            Modifier.matchParentSize().combinedClickable(onClick = onToggleSelect, onLongClick = onToggleSelect),
        ) {
            Icon(
                if (selected) Icons.Rounded.CheckCircle else Icons.Rounded.RadioButtonUnchecked,
                contentDescription = stringResource(if (selected) Res.string.selection_selected_cd else Res.string.selection_not_selected_cd),
                tint = if (selected) c.aqua else c.t3,
                modifier = Modifier.align(Alignment.CenterStart).padding(start = 8.dp).size(22.dp),
            )
        }
    }
    }
    }
}

/** The small "👍 2"-style reaction pills under a bubble (feature request: `m.reaction` support) —
 * same rounded-pill visual language [DaySeparatorLine]/[SendWithChip] already establish elsewhere
 * in this screen, not a new shape invented for this one spot. A pill this account has reacted
 * with gets the SAME tinted/filled treatment [SendWithChip]'s own `selected` state already uses
 * (bg `c.t1`, fg `c.bg`) — the house way this app already expresses "this is yours" (see
 * [MessageBubble]'s own `mine`-bubble `bg`/`fg` for the identical convention one level up); one it
 * has not gets the plain outlined treatment every unselected chip
 * elsewhere already uses. Tapping a pill toggles OWN reaction with that key — add if not already
 * reacted with it, retract if already reacted with it, the one behaviour every chat app's own
 * reaction pills share — but ONLY when [canReact] (see [MessageBubble]'s own doc on why some rooms
 * don't offer this): a pill is always SHOWN regardless (a received reaction is never hidden), just
 * not tappable when `false`. A plain non-wrapping [Row], not a flow layout: WhatsApp reactions
 * rarely exceed 3-4 distinct emoji on one message, and this screen has no flow-layout precedent
 * elsewhere to justify pulling in an experimental API for the rare overflow case. */
@Composable
private fun ReactionPillsRow(reactions: List<MessageReaction>, canReact: Boolean, onToggle: (String) -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.padding(top = 2.dp, start = 4.dp, end = 4.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        for (reaction in reactions) {
            val bg = if (reaction.mine) c.t1 else Color.Transparent
            val fg = if (reaction.mine) c.bg else c.t2
            val border = if (reaction.mine) c.t1 else c.line2
            Row(
                Modifier.clip(CircleShape).background(bg).border(BorderStroke(1.dp, border), CircleShape)
                    .let { base -> if (canReact) base.clickable { onToggle(reaction.key) } else base }
                    .padding(horizontal = 8.dp, vertical = 3.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                Text(reaction.key, style = BrainType.meta)
                Text(reaction.count.toString(), style = BrainType.meta.copy(fontSize = 10.sp), color = fg)
            }
        }
    }
}

/** A bridge/system line (e.g. "Failed to bridge photo"): centered, grey, never a chat bubble —
 * it did not come from either side of the conversation. */
@Composable
private fun NoticeLine(body: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(horizontal = 24.dp, vertical = 4.dp), contentAlignment = Alignment.Center) {
        Text(body, color = c.t3, style = BrainType.meta, fontStyle = FontStyle.Italic)
    }
}

/** DESIGN.md §3 "Day separators": a pill on `s2` with mono 10.5sp text, e.g. "MAR 27 OTT" — there
 * were none at all before P3, and this restyle gives them the pill shape the design doc asks for
 * (plain centered text before this). */
@Composable
private fun DaySeparatorLine(label: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
        Text(
            label.uppercase(), style = BrainType.mono.copy(fontSize = 10.5.sp), color = c.t3,
            modifier = Modifier.clip(RoundedCornerShape(50)).background(c.s2).padding(horizontal = 12.dp, vertical = 4.dp),
        )
    }
}

/** A message bubble, or a day separator between two of them — see [buildTimelineItems]. */
private sealed interface TimelineItem {
    val key: String
    data class Message(val message: ChatMessage) : TimelineItem {
        override val key get() = message.eventId
    }
    // Keyed on the calendar day itself (epoch day), never on the rendered [label]: two different
    // years can render the same "EEE d MMM" text (no year in it below a year ago), which made
    // LazyColumn crash with "Key was already used" on backfill deep enough to cross a year
    // boundary — a label is display text, not an identity.
    data class DaySeparator(val epochDay: Long, val label: String) : TimelineItem {
        override val key get() = "day-$epochDay"
    }
}

private val daySeparatorFormatter = DateTimeFormatter.ofPattern("EEE d MMM")
private val daySeparatorWithYearFormatter = DateTimeFormatter.ofPattern("EEE d MMM yyyy")

/** Inserts a [TimelineItem.DaySeparator] whenever the calendar day changes between two
 * consecutive (already chronological) messages — including right before the very first one, so
 * the oldest visible message is never left without its own date. */
private fun buildTimelineItems(messages: List<ChatMessage>): List<TimelineItem> {
    val out = ArrayList<TimelineItem>(messages.size + 4)
    var lastDay: java.time.LocalDate? = null
    for (msg in messages) {
        val day = Instant.ofEpochMilli(msg.timestampMillis).atZone(ZoneId.systemDefault()).toLocalDate()
        if (day != lastDay) {
            out += TimelineItem.DaySeparator(day.toEpochDay(), dayLabel(day))
            lastDay = day
        }
        out += TimelineItem.Message(msg)
    }
    return out
}

private fun dayLabel(day: java.time.LocalDate): String {
    val today = java.time.LocalDate.now()
    return when {
        day == today -> "Oggi"
        day == today.minusDays(1) -> "Ieri"
        day.year == today.year -> daySeparatorFormatter.format(day)
        else -> daySeparatorWithYearFormatter.format(day)
    }
}

/** Whether [messages] belong to a real group chat (DESIGN.md §3's own explicit bug report:
 * "today 'Edo' appears above every message" in a 1:1). Counts DISTINCT NON-MINE senders only
 * (`mine`, see [ChatMessage]'s own doc, and a bridge/system `m.notice` is never a "sender" in
 * this sense either) — the bug this fixes was counting ALL distinct senders including Enrico's
 * own account/ghost: a 1:1 WhatsApp room with the live own-ghost-attribution quirk (see
 * [io.github.enricof64.eri.messaggi.domain.RoomAccumulator.isOwnGhost]'s doc) can carry THREE
 * distinct MXIDs — `@enrico`, one of his own ghosts, and the other party — for what is still, to
 * Enrico, a conversation with exactly one other person. `> 1`, not `> 2`: a true 1:1 has exactly
 * one non-mine sender; two or more means an actual group. */
internal fun isGroupConversation(messages: List<ChatMessage>): Boolean =
    messages.asSequence().filter { !it.mine && it.msgtype != "m.notice" }.map { it.sender }.toSet().size > 1

/** One of 4 accent colours from the palette, picked by a stable hash of the sender's own MXID —
 * same sender, same colour, every time this room is open, with no per-room bookkeeping needed. */
@Composable
private fun senderColor(sender: String): Color {
    val c = BrainTheme.colors
    val palette = listOf(c.amber, c.lilac, c.aqua, c.rose)
    return palette[(sender.hashCode().and(Int.MAX_VALUE)) % palette.size]
}

private val bubbleTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")

/** No inline media rendering for anything [MediaBubbles.kt]'s dedicated bubbles do not already
 * cover (there is none left after this restyle — every msgtype has a real bubble now) — kept as
 * the plain-text fallback for a media event with no [ChatMessage.mediaUrl] at all. */
@Composable
internal fun displayBody(msg: ChatMessage): String = when (msg.msgtype) {
    "m.image" -> stringResource(Res.string.media_photo)
    "m.video" -> stringResource(Res.string.media_video)
    "m.audio" -> stringResource(Res.string.media_voice)
    // Bug fix: same `filename`-first fallback as [mediaPreviewText]/[FileBubble] — see
    // [io.github.enricof64.eri.messaggi.domain.ChatMessage.fileDisplayName]'s own doc.
    "m.file" -> msg.fileDisplayName?.let { "📎 $it" } ?: stringResource(Res.string.media_file)
    else -> msg.body
}

/** [body] with every [mentionHighlightRanges] span rendered semibold (feature request: visually
 * recognizing a received "@" mention) — bold/semibold, never a new colour, per the restyle's own
 * monochrome-with-sparse-color rule. A plain function (not `@Composable`): `buildAnnotatedString`
 * needs no composition context. */
private fun mentionHighlightedText(body: String, mentions: List<RoomMention>): AnnotatedString =
    buildAnnotatedString {
        append(body)
        for (range in mentionHighlightRanges(body, mentions)) {
            addStyle(SpanStyle(fontWeight = FontWeight.SemiBold), range.first, range.last + 1)
        }
    }

/** The top bar while messages are selected: X, «N selected», then Copy, Forward, Share and (when the chat allows it) Delete. */
@Composable
private fun SelectionBar(
    count: Int,
    canCopyShare: Boolean,
    canForward: Boolean,
    showDelete: Boolean,
    canDelete: Boolean,
    onClose: () -> Unit,
    onCopy: () -> Unit,
    onForward: () -> Unit,
    onShare: () -> Unit,
    onDelete: () -> Unit,
) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 4.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.selection_close_cd), tint = c.t1) }
        Text(
            stringResource(Res.string.selection_count, count), color = c.t1,
            style = BrainType.body.copy(fontSize = 16.sp, fontWeight = FontWeight.SemiBold), modifier = Modifier.weight(1f),
        )
        IconButton(onClick = onCopy, enabled = canCopyShare) {
            Icon(Icons.Rounded.ContentCopy, contentDescription = stringResource(Res.string.copy_action), tint = if (canCopyShare) c.t1 else c.t3)
        }
        IconButton(onClick = onForward, enabled = canForward) {
            Icon(Icons.AutoMirrored.Rounded.ArrowForward, contentDescription = stringResource(Res.string.forward_action), tint = if (canForward) c.t1 else c.t3)
        }
        IconButton(onClick = onShare, enabled = canCopyShare) {
            Icon(Icons.Rounded.Share, contentDescription = stringResource(Res.string.share_action), tint = if (canCopyShare) c.t1 else c.t3)
        }
        if (showDelete) {
            IconButton(onClick = onDelete, enabled = canDelete) {
                Icon(Icons.Rounded.Delete, contentDescription = stringResource(Res.string.selection_delete_cd), tint = if (canDelete) c.rose else c.t3)
            }
        }
    }
}

/** [base] with every occurrence of [query] marked (accent/case-insensitive, see [searchMatchRanges]). */
private fun searchHighlighted(base: AnnotatedString, query: String, color: Color): AnnotatedString =
    buildAnnotatedString {
        append(base)
        for (range in searchMatchRanges(base.text, query)) {
            addStyle(SpanStyle(background = color.copy(alpha = 0.28f), fontWeight = FontWeight.Bold), range.first, range.last + 1)
        }
    }

/** The top bar while searching a conversation: close, the query, a «3 of 12» counter and the up (older) / down (newer) arrows. */
@Composable
private fun ConversationSearchBar(
    query: String,
    onQueryChange: (String) -> Unit,
    status: String?,
    loadingLabel: String?,
    canStep: Boolean,
    onPrev: () -> Unit,
    onNext: () -> Unit,
    onClose: () -> Unit,
) {
    val c = BrainTheme.colors
    val focus = remember { FocusRequester() }
    LaunchedEffect(Unit) { runCatching { focus.requestFocus() } }
    Column(Modifier.fillMaxWidth().statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onClose) {
                Icon(Icons.Rounded.Close, contentDescription = stringResource(Res.string.search_close_cd), tint = c.t1)
            }
            Box(
                Modifier.weight(1f).heightIn(min = 44.dp).clip(RoundedCornerShape(22.dp)).background(c.s2).padding(horizontal = 14.dp),
                contentAlignment = Alignment.CenterStart,
            ) {
                if (query.isEmpty()) Text(stringResource(Res.string.search_hint), color = c.t3, style = BrainType.body)
                BasicTextField(
                    value = query, onValueChange = onQueryChange, singleLine = true,
                    textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.aqua),
                    keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                    keyboardActions = KeyboardActions(onSearch = { if (canStep) onPrev() }),
                    modifier = Modifier.fillMaxWidth().focusRequester(focus),
                )
            }
            if (status != null) {
                Text(status, color = c.t3, style = BrainType.meta, modifier = Modifier.padding(horizontal = 8.dp))
            }
            IconButton(onClick = onPrev, enabled = canStep) {
                Icon(Icons.Rounded.KeyboardArrowUp, contentDescription = stringResource(Res.string.search_prev_cd), tint = if (canStep) c.t1 else c.t3)
            }
            IconButton(onClick = onNext, enabled = canStep) {
                Icon(Icons.Rounded.KeyboardArrowDown, contentDescription = stringResource(Res.string.search_next_cd), tint = if (canStep) c.t1 else c.t3)
            }
        }
        if (loadingLabel != null) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                CircularProgressIndicator(modifier = Modifier.size(14.dp), strokeWidth = 2.dp)
                Text(loadingLabel, color = c.t3, style = BrainType.meta)
            }
        }
    }
}

// ── Previews ─────────────────────────────────────────────────────────────────────────────────
// No Compose screenshot-test harness in this repo (see the module README): a Preview that
// compiles cleanly stands in for one. Names/numbers below are fictional placeholders, never real
// data (see the repo's privacy rules) — same convention as ChatListScreen's own previews.

/** The 4th/5th preview loaders ([PdfThumbnailLoader]/[StaticMapLoader]) have no `api`/`session` of
 * their own (see their own docs: neither ever talks to the Matrix homeserver) — a plain data
 * class rather than extending [Triple] to a non-existent `Quintuple`. */
private data class PreviewLoaders(
    val thumbnails: ImageThumbnailLoader, val fullImages: FullImageLoader, val mediaFiles: MediaFileCache, val pdfThumbnails: PdfThumbnailLoader,
    val staticMaps: StaticMapLoader,
)

@Composable
private fun previewLoaders(): PreviewLoaders {
    val api = io.github.enricof64.eri.messaggi.data.MatrixApi(io.ktor.client.HttpClient())
    val session = io.github.enricof64.eri.messaggi.data.MatrixSession(
        io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), io.github.enricof64.eri.shared.profile.InMemorySecretStorage(),
    )
    val cacheDir = LocalContext.current.cacheDir
    return remember {
        PreviewLoaders(
            ImageThumbnailLoader(api, session), FullImageLoader(api, session), MediaFileCache(api, session, cacheDir), PdfThumbnailLoader(),
            StaticMapLoader(),
        )
    }
}

@Composable
private fun previewAvatarLoader(): AvatarLoader {
    val api = io.github.enricof64.eri.messaggi.data.MatrixApi(io.ktor.client.HttpClient())
    val session = io.github.enricof64.eri.messaggi.data.MatrixSession(
        io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), io.github.enricof64.eri.shared.profile.InMemorySecretStorage(),
    )
    return remember { AvatarLoader(api, session) }
}

private fun previewMessage(
    eventId: String, sender: String, senderName: String, body: String, mine: Boolean,
    minutesAgo: Long, msgtype: String = "m.text", mediaSizeBytes: Long? = null, mediaMimeType: String? = null,
) = ChatMessage(
    eventId = eventId, roomId = "!preview:example.org", sender = sender, senderName = senderName, body = body,
    timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = mine, msgtype = msgtype,
    mediaSizeBytes = mediaSizeBytes, mediaMimeType = mediaMimeType,
)

/** A 1:1 chat (DESIGN.md §3's own bug report): text + image + voice note + file bubbles, both
 * sides — confirms [isGroupConversation] keeps the sender name HIDDEN here even though the
 * preview deliberately includes a third "own ghost"-shaped sender (see that function's own doc),
 * and that a sent `t1` bubble's text/time/file-size stay legible ([MessageBubble]'s `fg`). */
private val previewOneOnOneMessages = listOf(
    previewMessage("\$1", "@alice:example.org", "Alice", "Ci vediamo stasera per cena?", mine = false, minutesAgo = 40),
    previewMessage("\$2", "@enrico:example.org", "Enrico", "Sì, verso le 20!", mine = true, minutesAgo = 38),
    previewMessage("\$3", "@enrico-ghost-1:example.org", "Enrico", "Porto anche il dolce", mine = true, minutesAgo = 37),
    previewMessage("\$4", "@alice:example.org", "Alice", "Perfetto 🎉", mine = false, minutesAgo = 20, msgtype = "m.image"),
    previewMessage("\$5", "@enrico:example.org", "Enrico", "Voice message.ogg", mine = true, minutesAgo = 15, msgtype = "m.audio"),
    previewMessage("\$6", "@alice:example.org", "Alice", "contratto.pdf", mine = false, minutesAgo = 5, msgtype = "m.file", mediaSizeBytes = 204_800L, mediaMimeType = "application/pdf"),
)

/** A real group chat — the SAME [isGroupConversation] check, proving the fix is specific to a
 * true 1:1 and not a blanket "never show names" regression: two distinct non-mine senders here
 * means the sender name (colour-coded, see [senderColor]) is shown above every received bubble. */
private val previewGroupMessages = listOf(
    previewMessage("\$g1", "@alice:example.org", "Alice", "Qualcuno porta le bevande?", mine = false, minutesAgo = 30),
    previewMessage("\$g2", "@bob:example.org", "Bob", "Ci penso io!", mine = false, minutesAgo = 28),
    previewMessage("\$g3", "@enrico:example.org", "Enrico", "Grazie Bob 🙏", mine = true, minutesAgo = 27),
)

@Composable
private fun ConversationScreenPreviewContent(
    messages: List<ChatMessage>,
    title: String,
    /** Bug fix (FIX 5): a non-null value here previews [StagedAttachmentPreview] above the
     * composer, exactly as it renders once a real camera/gallery pick is staged. */
    stagedAttachment: StagedAttachment? = null,
    /** Feature request, Part B: a non-null value here previews [VoiceNoteReviewRow] in place of
     * the ordinary composer, exactly as it renders once recording has been stopped. */
    stagedVoiceNote: StagedVoiceNote? = null,
) {
    val (thumbnails, fullImages, mediaFiles, pdfThumbnails, staticMaps) = previewLoaders()
    val previewScope = rememberCoroutineScope()
    val previewContext = LocalContext.current
    val audioController = remember { AudioPlaybackController(previewScope, previewContext.applicationContext) }
    ConversationScreen(
        title = title,
        messages = messages,
        sending = false,
        error = null,
        myUserId = "@enrico:example.org",
        editable = true,
        locationSupported = true,
        fileSupported = true,
        uploadingMedia = false,
        onBack = {},
        onSend = { _, _ -> },
        onLoadOlder = {},
        onEdit = { _, _ -> },
        onSendLocation = { _, _ -> },
        onSendFile = {},
        stagedAttachment = stagedAttachment,
        stagedVoiceNote = stagedVoiceNote,
        maxUploadSizeBytes = { 50L * 1024 * 1024 },
        imageThumbnails = thumbnails,
        fullImages = fullImages,
        mediaFiles = mediaFiles,
        pdfThumbnails = pdfThumbnails,
        staticMaps = staticMaps,
        onTitleClick = {},
        avatars = previewAvatarLoader(),
        headerSubtitle = "WA FR · +33 6 39 98 xx xx",
        roomChannelLabel = "WA FR",
        nativeSmsChannel = null,
        initialUnreadCount = 2,
        audioController = audioController,
    )
}

@Preview(name = "Chat 1:1 — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun ConversationScreenOneOnOneDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice") }
}

@Preview(name = "Chat 1:1 — light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 900)
@Composable
private fun ConversationScreenOneOnOneLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice") }
}

// Bug fix (FIX 5, real-device report: "quando scatto un'immagine... invia immediatamente...
// invece dovrebbe tornare sul messaggio"): the staged-attachment preview row above the composer.

private val previewStagedPhoto = StagedAttachment(PickedMedia(bytes = ByteArray(0), filename = "foto.jpg", mimeType = "image/jpeg"), isVideo = false)

@Preview(name = "Chat 1:1 — foto in attesa, dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun ConversationScreenStagedAttachmentDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedAttachment = previewStagedPhoto) }
}

@Preview(name = "Chat 1:1 — foto in attesa, light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 900)
@Composable
private fun ConversationScreenStagedAttachmentLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedAttachment = previewStagedPhoto) }
}

// Feature request, Part B: the voice-note review row in place of the composer — the file does
// not need to exist on disk for the preview (no real decode happens inside the Compose preview
// renderer either way; [WaveformExtractor.extract]'s own `runCatching` just falls back to the
// flat placeholder bar, same as a genuinely undecodable file on a real device would).

private val previewStagedVoiceNote = StagedVoiceNote(File("/preview/voice-note.ogg"), durationMillis = 7_000L)

@Preview(name = "Chat 1:1 — vocale in revisione, dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 900)
@Composable
private fun ConversationScreenStagedVoiceNoteDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedVoiceNote = previewStagedVoiceNote) }
}

@Preview(name = "Chat 1:1 — vocale in revisione, light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 900)
@Composable
private fun ConversationScreenStagedVoiceNoteLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewOneOnOneMessages, "Alice", stagedVoiceNote = previewStagedVoiceNote) }
}

@Preview(name = "Chat gruppo — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, heightDp = 700)
@Composable
private fun ConversationScreenGroupDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { ConversationScreenPreviewContent(previewGroupMessages, "Cena di sabato") }
}

@Preview(name = "Chat gruppo — light", showBackground = true, backgroundColor = 0xFFF7F7F5, heightDp = 700)
@Composable
private fun ConversationScreenGroupLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { ConversationScreenPreviewContent(previewGroupMessages, "Cena di sabato") }
}

// ── Fold (DESIGN.md §4, restyle stage 5) three-pane preview: rail + list pane + chat pane, both
// themes — [FoldRail]/[ChatListScreen] are plain composables (no `MessaggiContainer` needed), so
// this renders them directly rather than going through [io.github.enricof64.eri.messaggi.ui.MessaggiApp]'s
// own `WideLayout` (which needs a real app/view-model). Fictional data only, same already-vetted
// placeholder strings this module's other previews already use (never a fresh name/number) —
// "Alice"/"Bob"/"Team Cantina"/"Carla" from [ChatListScreen]'s own previews, "+33 6 39 98 xx xx"/
// "+39 345 xx xx xxx" from [ComposerScreen]'s own previews. ──

private val foldPreviewCategories = listOf(
    ChatCategory("wa-fr", "+33 6 39 98 xx xx", RoomSource.WHATSAPP),
    ChatCategory("wa-it", "+39 345 xx xx xxx", RoomSource.WHATSAPP),
    ChatCategory("sms-rcs", "SMS/RCS", RoomSource.SMS_RCS),
)

private fun foldPreviewRoom(
    id: String, name: String, source: RoomSource, category: ChatCategory, body: String,
    unread: Int = 0, pinned: Boolean = false, minutesAgo: Long = 5,
) = ChatRoom(
    roomId = id, displayName = name, source = source,
    lastMessage = ChatMessage(
        eventId = "\$$id", roomId = id, sender = "@preview:example.org", senderName = name, body = body,
        timestampMillis = System.currentTimeMillis() - minutesAgo * 60_000, mine = false, msgtype = "m.text",
    ),
    unreadCount = unread, categories = setOf(category), pinned = pinned,
)

private val foldPreviewRooms = listOf(
    foldPreviewRoom("!1", "Alice", RoomSource.WHATSAPP, foldPreviewCategories[0], "Ci vediamo stasera?", unread = 2, pinned = true, minutesAgo = 4),
    foldPreviewRoom("!2", "Bob", RoomSource.WHATSAPP, foldPreviewCategories[0], "Il codice è 48213, grazie!", unread = 1, minutesAgo = 20),
    foldPreviewRoom("!3", "Team Cantina", RoomSource.SMS_RCS, foldPreviewCategories[2], "Vocale ricevuto", minutesAgo = 60),
    foldPreviewRoom("!4", "Carla", RoomSource.WHATSAPP, foldPreviewCategories[0], "Foto inviata", minutesAgo = 180),
)

@Composable
private fun FoldThreePaneContent() {
    val c = BrainTheme.colors
    val (thumbnails, fullImages, mediaFiles, pdfThumbnails, staticMaps) = previewLoaders()
    val previewScope = rememberCoroutineScope()
    val previewContext = LocalContext.current
    val audioController = remember { AudioPlaybackController(previewScope, previewContext.applicationContext) }
    Row(Modifier.fillMaxSize().background(c.bg)) {
        FoldRail(
            categories = foldPreviewCategories, rooms = foldPreviewRooms, selected = null, onSelect = {},
            modifier = Modifier.width(84.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        ChatListScreen(
            rooms = foldPreviewRooms, categories = foldPreviewCategories, selectedCategory = null, onSelectCategory = {},
            syncError = null, hasSyncedOnce = true, showCategoryChips = false, onOpen = {}, onSignOut = {}, onNewChat = {},
            avatars = previewAvatarLoader(), onTogglePin = {}, isFoldWidth = true, selectedRoomId = "!1",
            modifier = Modifier.width(400.dp).fillMaxHeight(),
        )
        Box(Modifier.width(1.dp).fillMaxHeight().background(c.line))
        Box(Modifier.weight(1f).fillMaxHeight()) {
            ConversationScreen(
                title = "Alice", messages = previewOneOnOneMessages, sending = false, error = null,
                myUserId = "@enrico:example.org", editable = true, locationSupported = true, fileSupported = true,
                uploadingMedia = false, onBack = {}, onSend = { _, _ -> }, onLoadOlder = {}, onEdit = { _, _ -> },
                onSendLocation = { _, _ -> }, onSendFile = {},
                maxUploadSizeBytes = { 50L * 1024 * 1024 }, imageThumbnails = thumbnails, fullImages = fullImages, mediaFiles = mediaFiles,
                pdfThumbnails = pdfThumbnails, staticMaps = staticMaps,
                onTitleClick = {}, avatars = previewAvatarLoader(), headerSubtitle = "WA FR · +33 6 39 98 xx xx",
                roomChannelLabel = "WA FR", nativeSmsChannel = null, initialUnreadCount = 2, isFoldWidth = true,
                audioController = audioController,
            )
        }
    }
}

@Preview(name = "Fold (3 pannelli) — dark", showBackground = true, backgroundColor = 0xFF0C0D0F, widthDp = 900, heightDp = 700)
@Composable
private fun FoldThreePaneDarkPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { FoldThreePaneContent() }
}

@Preview(name = "Fold (3 pannelli) — light", showBackground = true, backgroundColor = 0xFFF7F7F5, widthDp = 900, heightDp = 700)
@Composable
private fun FoldThreePaneLightPreview() {
    BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { FoldThreePaneContent() }
}
