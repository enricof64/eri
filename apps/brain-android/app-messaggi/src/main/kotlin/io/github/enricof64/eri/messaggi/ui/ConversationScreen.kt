// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Videocam
import androidx.compose.material.icons.rounded.EmojiEmotions
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.CameraAlt
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Pause
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.AlertDialog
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
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import android.content.pm.PackageManager
import android.Manifest
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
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
import io.github.enricof64.eri.messaggi.domain.ComposerChannel
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.domain.canForwardMessage
import io.github.enricof64.eri.messaggi.domain.canSelectMessage
import io.github.enricof64.eri.messaggi.domain.planForward
import io.github.enricof64.eri.messaggi.domain.selectedInOrder
import io.github.enricof64.eri.messaggi.domain.selectionCanDelete
import io.github.enricof64.eri.messaggi.domain.selectionText
import io.github.enricof64.eri.messaggi.domain.toggleSelection
import io.github.enricof64.eri.messaggi.domain.SearchScope
import io.github.enricof64.eri.messaggi.domain.findSearchMatches
import io.github.enricof64.eri.messaggi.domain.shouldLoadMoreForSearch
import io.github.enricof64.eri.messaggi.domain.stepSearchMatch
import io.github.enricof64.eri.ui.components.reducedMotion
import io.github.enricof64.eri.ui.components.brainAnimateItem
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import io.github.enricof64.eri.messaggi.domain.ReplyTarget
import io.github.enricof64.eri.messaggi.domain.canReplyTo
import io.github.enricof64.eri.messaggi.domain.resolveReplyQuote
import io.github.enricof64.eri.ui.components.MessagingApp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.video.VideoInviteDialogs
import io.github.enricof64.eri.ui.video.VideoInviteMode
import io.github.enricof64.eri.ui.video.VideoInviteRequest
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch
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
internal const val LOCAL_SMS_EVENT_ID_PREFIX = "local-sms-"

/** WhatsApp's own default quick-reaction row (feature request: `m.reaction` support, long-press
 * picker) — a fixed, short set rather than a full emoji keyboard: this app family has no reusable
 * emoji-picker component to call into instead (checked `core/designsystem` and the other app
 * modules before building this), and the task's own stated scope is exactly this round, a "more"
 * entry only if a picker already existed elsewhere to reuse. */
internal val QUICK_REACTIONS = listOf("👍", "❤️", "😂", "😮", "😢", "🙏")

/** Debounce window for the "mark read again while the chat is already open" bug fix (see this
 * screen's own `LaunchedEffect` below) — long enough to coalesce a burst of several messages
 * arriving close together (a busy group) into one read receipt, short enough that the owner reading
 * a single new message does not sit "unread" server-side for long. */
private const val MARK_READ_DEBOUNCE_MILLIS = 1_500L

/** Poll cadence for the live recording indicator (feature request, Part A point 2) — within the
 * task's own suggested "~100-150ms" range: fast enough that the amplitude dot/elapsed timer reads
 * as live, not a perceptibly separate 1x/sec tick, cheap enough that it is not worth a faster one
 * (`MediaRecorder.getMaxAmplitude()` is explicitly designed for exactly this kind of polling). */
internal const val RECORDING_POLL_INTERVAL_MILLIS = 120L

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
 * separator whenever the conversation fits on screen or the owner is scrolled to the top. Backfilled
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
    /** A failed send's text, to put back in the composer (the field is cleared on tap). */
    unsentDraft: String? = null,
    onUnsentDraftRestored: () -> Unit = {},
    /** The owner's TRUE Matrix identity (never [ChatMessage.mine]) — a message is only ever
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
    /** Bug fix (real-device report: "when I take a picture... it sends immediately...
     * instead it should go back to the message"): a picked/captured image or video lands here to be
     * STAGED for review, not sent straight away — see [stagedAttachment]'s own doc. Replaces the
     * earlier `onSendImage`/`onSendVideo` (both auto-sent). Default no-op so [PendingComposeHost]
     * (`attachmentsEnabled = false` there, so neither picker/camera entry point is even reachable)
     * and every preview below keep compiling unchanged. */
    onStageImage: (PickedMedia) -> Unit = {},
    onStageVideo: (PickedMedia) -> Unit = {},
    /** Feature request (real-device report: "as soon as I tap to stop the recording it sends it
     * automatically, whereas in WhatsApp you get to choose whether to send it,
     * delete it..."): a just-finished recording lands here to be STAGED for review, not sent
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
    /** Bug fix (the OTHER half of "I open the chat, leave, and notifications stay unread" —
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
    topSlot: @Composable (startDraft: () -> Unit) -> Unit = {},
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
     * its own (it is a messaging bridge, not a dialer; `app-phone` is the calling app in this
     * family), so the button is NOT a no-op: [MessaggiApp] passes a handler only when the chat has
     * a phone number, and it opens ERI Phone on it (see `dialInEriPhone`). `null` (groups, chats
     * without a number, the default) hides the button: nothing on screen does nothing. */
    onCallClick: (() -> Unit)? = null,
    /** DESIGN.md §4 restyle stage 5, Fold chat pane header only: the second outlined button
     * ("video"). Messaggi has no video calls and no caller passes it, so it stays `null` and the
     * button is hidden (not drawn as a dead control). Unused on the phone header ([ChatHeader]). */
    onVideoClick: (() -> Unit)? = null,
    /** DESIGN.md §4 restyle stage 5, Fold chat pane header only: the third outlined button (an
     * overflow menu). No caller passes it, so like [onVideoClick] it is hidden while `null`.
     * Unused on the phone header. */
    onMenuClick: (() -> Unit)? = null,
    /** DESIGN.md §3's header orb — "ERI on this chat" — now a real action sheet ("Riassumi" /
     * "Chiedi a ERI" / "Bozza di risposta", DESIGN.md's own "Call button, then orb 32" line) over
     * `brain-assist`'s `/v1/messaging/chat-*` endpoints, no longer the no-op this screen's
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
    /** Video-call invites (menu entries «Invite to video call» / «Start video call»); null or capability off = no entries. */
    video: VideoInviteHost? = null,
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
     * "exit" affordance, so there is exactly one place on screen the owner ever has to look for it. */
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
    /** The other party is typing (SPEC §684): a three-dot bubble under the last message. */
    otherTyping: Boolean = false,
    /** A GIF is being fetched and sent (SPEC §708): a local «Invio GIF…» bubble with a cancel button. */
    gifSending: Boolean = false,
    onCancelGif: () -> Unit = {},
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
    // Bug fix (real-device report: "while I am typing a message, if I rotate the phone...
    // it wipes all the text"): plain `remember` does NOT survive the Activity being
    // destroyed+recreated on a rotation (this app declares no `android:configChanges`, same root
    // cause already documented on [ConversationViewModel.audioController] for the post-v1.0.50
    // "audio stops on rotation" fix) — `rememberSaveable` does. A `String` needs no custom
    // `Saver` (unlike that audio case, which needed a whole ViewModel because a `MediaPlayer`
    // isn't `Saveable` at all): this is the simplest correct fix for a plain primitive, not a
    // ViewModel hoist.
    var draft by rememberSaveable { mutableStateOf("") }
    LaunchedEffect(unsentDraft) {
        if (unsentDraft != null) {
            draft = if (draft.isBlank()) unsentDraft else draft + "\n" + unsentDraft
            onUnsentDraftRestored()
        }
    }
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
    // the owner can tell he is not about to post a brand new message.
    var editingMessage by remember { mutableStateOf<ChatMessage?>(null) }
    // Messages waiting in the «Inoltra a…» picker (null = picker closed).
    var forwardingBatch by remember { mutableStateOf<List<ChatMessage>?>(null) }
    val forwardContext = LocalContext.current
    val forwardedText = stringResource(Res.string.forward_sent_toast)
    val forwardSkippedTemplate = stringResource(R.string.forward_skipped_toast)
    // Message flashed after tapping a quote (scroll-to-original); cleared after ~1.5 s.
    var highlightedEventId by remember { mutableStateOf<String?>(null) }
    val reduceMotion = reducedMotion()
    val haptics = rememberBrainHaptics()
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
    // here, e.g. after a rotation loses it or after the owner manually deletes the "@Name" text, is
    // harmless: it is always re-filtered against the CURRENT [draft] right before sending, never
    // trusted blindly).
    var selectedMentions by remember { mutableStateOf<List<RoomMention>>(emptyList()) }
    // DESIGN.md §3's own explicit bug report: "today 'Edo' appears above every message" — fixed
    // by [isGroupConversation] below, which this used to get wrong too (counting ALL distinct
    // senders, including the owner's own account/ghost, misclassified a real 1:1 — see that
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
    val groupPositions = remember(timelineItems) { bubbleGroupPositions(timelineItems) }

    // Scroll to the newest message (index 0, under `reverseLayout`) only when the owner is already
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

    // Bug fix (real-device report: "I open the chat, leave, and notifications stay unread"):
    // [ConversationViewModel.init]'s own `markRead` only ever fires once, at open — a message
    // that lands WHILE this screen is already open (far more common in a busy group/broadcast
    // than in a quiet 1:1) was never receipted again. Keyed on the NEWEST message's own eventId,
    // never on `messages.size`: a `loadOlder` backfill also grows that size by prepending OLDER
    // history, which must never retrigger this. The key restart IS the debounce (several messages
    // arriving in a burst keep cancelling/restarting this delay, so only one call goes out once
    // they stop) — no separate timer/job needed. Gated on the screen genuinely being RESUMED
    // (not merely STARTED): collecting+marking this straight from the ViewModel instead — whose
    // `viewModelScope` outlives the Activity — would receipt a message that arrived while the
    // phone sits in a pocket, the opposite of "the owner is looking at it".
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
    var searchScope by rememberSaveable { mutableStateOf(SearchScope.ALL) }
    // How many matches each type filter would show, for the chip counts (SPEC §686).
    val searchScopeCounts = remember(messages, searchQuery, searchActive) {
        if (searchActive && searchQuery.isNotBlank()) SearchScope.entries.associateWith { findSearchMatches(messages, searchQuery, it).size } else emptyMap()
    }
    val searchMatches = remember(messages, searchQuery, searchActive, searchScope) {
        if (searchActive) findSearchMatches(messages, searchQuery, searchScope) else emptyList()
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
        searchScope = SearchScope.ALL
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
                scope = searchScope, scopeCounts = searchScopeCounts, onScope = { searchScope = it; currentMatchId = null },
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
        // [startDraft]: the reply suggestion card opens THIS screen's own «Bozza di risposta» panel and asks for the draft;
        // «Usa questa bozza» still only fills the composer, nothing is ever sent by itself.
        topSlot { if (messages.isNotEmpty()) { onResetChatAssist(); assistAction = ChatAssistAction.DRAFT; onDraftReply(null) } }
        // Bug fix round (real-device report: "I open the chat... there is no message, so
        // I do not understand"): this card used to render here, triggered by a FROZEN [initialUnreadCount]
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
                if (gifSending) item(key = "gif-sending") { GifSendingBubble(messages.lastOrNull()?.roomId.orEmpty(), onCancelGif) }
                if (otherTyping) item(key = "typing") { TypingBubble() }
                items(reversedTimelineItems, key = { it.key }) { item ->
                    when (item) {
                        is TimelineItem.DaySeparator -> DaySeparatorLine(item.label)
                        is TimelineItem.Message -> {
                            val msg = item.message
                            val canEdit = editable && myUserId != null && msg.sender == myUserId &&
                                msg.msgtype == "m.text" && (System.currentTimeMillis() - msg.timestampMillis) < EDIT_MAX_AGE_MILLIS
                            val replyQuote = msg.replyToEventId?.let { resolveReplyQuote(messages, it) }
                            val arriving = !reduceMotion && isFreshArrival(msg.timestampMillis, System.currentTimeMillis())
                            Box(Modifier.fillMaxWidth().then(brainAnimateItem()).riseOnArrival(arriving)) {
                            MessageBubble(
                                msg, showSenderName = isGroup,
                                groupPosition = groupPositions[msg.eventId] ?: BubbleGroupPosition.Alone,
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
                                onToggleReaction = { key -> haptics.tick(); onToggleReaction(msg, key) },
                            )
                            }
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
        // (bug fix, real-device report: "when I take a picture... it sends immediately...
        // instead it should go back to the message"), same `readPickedImage` downstream path and the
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

        // Feature request, Part B — "in WhatsApp... you get to choose whether to send it,
        // delete it... before sending it": REPLACES the whole composer below (channel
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
                var videoRequest by remember { mutableStateOf<VideoInviteRequest?>(null) }
                // the invite text goes into the message input; the person presses send
                if (video != null) VideoInviteDialogs(videoRequest, video.capability, video.profiles, video.http,
                    onDone = { videoRequest = null },
                    onText = { text -> draft = if (draft.isBlank()) text else draft + "\n" + text })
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
                        if (video?.capability?.enabled == true) {
                            DropdownMenuItem(
                                text = { Text(io.github.enricof64.eri.ui.video.videoInviteLabel()) },
                                leadingIcon = { Icon(Icons.Rounded.Videocam, contentDescription = null) },
                                onClick = { attachMenuOpen = false; videoRequest = VideoInviteRequest(VideoInviteMode.INSERT, name = title) },
                            )
                            DropdownMenuItem(
                                text = { Text(io.github.enricof64.eri.ui.video.videoStartLabel()) },
                                leadingIcon = { Icon(Icons.Rounded.Videocam, contentDescription = null) },
                                onClick = { attachMenuOpen = false; videoRequest = VideoInviteRequest(VideoInviteMode.HOST, name = title) },
                            )
                        }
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
            // replaced by the live recording indicator (feature request, Part A: "I cannot see that the
            // message is being recorded... for how long") — same pill, same position, never
            // a second one bolted on beside it.
            Box(
                // The camera button inside the pill is a full 48 dp target now, so the pill's own vertical
                // padding moves to the text box and the start padding shrinks by the button's inner margin.
                Modifier.weight(1f).heightIn(min = 48.dp).clip(RoundedCornerShape(Radii.pill)).background(c.s2)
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
                        haptics.confirm()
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
                            // as tracked: a mention the owner manually deleted the "@Name" text for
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

/** No inline media rendering (SPEC for this phase) — a photo/video/voice/file message shows a
 * short labelled placeholder instead of an empty-looking bubble or a raw filename, used only when
 * [ChatMessage.mediaUrl] itself is missing (see [mediaPreviewText]'s own doc). */
private fun tooLargeMessage(template: String, maxBytes: Long): String {
    val maxMb = maxBytes / (1024 * 1024)
    return String.format(java.util.Locale.getDefault(), template, maxMb)
}
