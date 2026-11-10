package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.LocationOn
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Send
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.data.FullImageLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.LocationFetcher
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.VoiceRecorder
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch

/** The bridge's own WhatsApp edit window (verified in `mautrix-whatsapp`'s `capabilities.go`:
 * `EditMaxAge = 15 * time.Minute`) — a client-side mirror of it, just to stop offering "Modifica"
 * on a message the bridge would reject anyway; the actual send can still fail server-side near
 * the edge of the window (clock skew, a slow tap), surfaced as the normal [onEdit] error. */
private const val EDIT_MAX_AGE_MILLIS = 15 * 60 * 1000L

/**
 * One conversation: history (oldest first), a «load older» trigger when the
 * list is scrolled to the top, and a composer that sends plain text. New
 * messages arrive on their own from the sync loop (ERI Messaggi's single
 * source of truth — see MatrixSyncEngine).
 *
 * [ChatMessage.mine] drives which side a bubble sits on — for DISPLAY only, see [ChatMessage]'s
 * own doc: editability ([editable]/[myUserId] below) deliberately does NOT reuse it, since a
 * ghost-attributed message must never become editable just because it is shown on the right. A
 * day separator is inserted between any two
 * consecutive messages on different calendar days; a group chat (more than one non-mine sender
 * seen in [messages]) also colours each sender's name consistently (P3 punch list point 6).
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
    /** Whether the "Posizione" composer button sends for real (P1 point 6: WhatsApp only).
     * Verified live, 2026-11-09, in each bridge's own advertised `com.beeper.room_features`:
     * mautrix-whatsapp declares `location_message: 2` (full support); mautrix-gmessages
     * (SMS/RCS) declares none at all. On a room where this is `false` the button still shows
     * [R.string.location_unsupported] instead of silently sending an event that would just sit
     * in the room with nothing ever delivered to the other side — see
     * [io.github.enricof64.eri.messaggi.data.MatrixSyncEngine.sendLocation]'s doc. */
    locationSupported: Boolean,
    uploadingMedia: Boolean,
    onBack: () -> Unit,
    onSend: (String) -> Unit,
    onLoadOlder: () -> Unit,
    onEdit: (eventId: String, newBody: String) -> Unit,
    onSendImage: (PickedMedia) -> Unit,
    onSendVideo: (PickedMedia) -> Unit,
    onSendAudio: (file: java.io.File, durationMillis: Long) -> Unit,
    onSendLocation: (latitude: Double, longitude: Double) -> Unit,
    maxUploadSizeBytes: suspend () -> Long,
    imageThumbnails: ImageThumbnailLoader,
    fullImages: FullImageLoader,
    mediaFiles: MediaFileCache,
    /** `null` = the title is not tappable (no phone-shaped contact candidate for this room — see
     * [io.github.enricof64.eri.messaggi.domain.ChatRoom.contactPhoneCandidate]'s doc). */
    onTitleClick: (() -> Unit)?,
    /** Obj 2's "no Matrix room yet" screen (`PendingComposeHost`) uses this for a persistent "in
     * attesa" line under the title — `null` on every ordinary, already-synced room. */
    banner: String? = null,
) {
    val c = BrainTheme.colors
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val listState = rememberLazyListState()
    var draft by remember { mutableStateOf("") }
    var viewerMxcUrl by remember { mutableStateOf<String?>(null) }
    var playerMxcUrl by remember { mutableStateOf<String?>(null) }
    var mediaError by remember { mutableStateOf<String?>(null) }
    // Resolved up front, with stringResource() (a composable call, only legal here, in the
    // composable body) — never `context.getString(...)` from inside a launcher/coroutine
    // callback below: Android Lint's Compose rules forbid that pattern (`LocalContextGet
    // ResourceValueCall`) precisely because it bypasses the usual recomposition-aware resource
    // lookup; these plain strings, captured once, are what those callbacks assign instead.
    val mediaPickFailedMessage = stringResource(R.string.media_pick_failed)
    val locationUnsupportedMessage = stringResource(R.string.location_unsupported)
    val locationFailedMessage = stringResource(R.string.location_failed)
    val recordingTooShortMessage = stringResource(R.string.recording_too_short)
    val mediaTooLargeTemplate = stringResource(R.string.media_too_large)
    val micPermissionDeniedMessage = stringResource(R.string.mic_permission_denied)
    val locationPermissionDeniedMessage = stringResource(R.string.location_permission_denied)
    val audioController = remember { AudioPlaybackController(scope, context.applicationContext) }
    DisposableEffect(Unit) { onDispose { audioController.release() } }
    // Non-null while editing an existing message (P3 feedback point 4): the composer below
    // switches its Send button to call [onEdit] instead of [onSend], and shows a small banner so
    // Enrico can tell he is not about to post a brand new message.
    var editingMessage by remember { mutableStateOf<ChatMessage?>(null) }
    // A bridge/system notice (see msgtype == "m.notice" below) is never rendered as a named
    // bubble, but its sender would still inflate this count if it were included — excluded so a
    // stray notice never misclassifies a real 1:1 DM as a group.
    val isGroup = remember(messages) { messages.filter { it.msgtype != "m.notice" }.mapTo(mutableSetOf()) { it.sender }.size > 2 }
    val timelineItems = remember(messages) { buildTimelineItems(messages) }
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

    Column(Modifier.fillMaxSize().background(c.bg)) {
        Row(
            Modifier.fillMaxWidth().statusBarsPadding().padding(horizontal = 8.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconButton(onClick = onBack) {
                Icon(Icons.AutoMirrored.Rounded.ArrowBack, contentDescription = stringResource(R.string.back), tint = c.t1)
            }
            Text(
                title, style = MaterialTheme.typography.titleMedium, color = c.t1,
                modifier = Modifier.padding(start = 4.dp)
                    .clickable(enabled = onTitleClick != null) { onTitleClick?.invoke() },
            )
        }
        if (banner != null) {
            Text(
                banner, color = c.t3, style = BrainType.meta,
                modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 2.dp),
            )
        }

        LazyColumn(
            Modifier.weight(1f).fillMaxWidth(), state = listState, reverseLayout = true,
            contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = 8.dp),
        ) {
            items(reversedTimelineItems, key = { it.key }) { item ->
                when (item) {
                    is TimelineItem.DaySeparator -> DaySeparatorLine(item.label)
                    is TimelineItem.Message -> {
                        val msg = item.message
                        val canEdit = editable && myUserId != null && msg.sender == myUserId &&
                            msg.msgtype == "m.text" && (System.currentTimeMillis() - msg.timestampMillis) < EDIT_MAX_AGE_MILLIS
                        MessageBubble(
                            msg, showSenderColor = isGroup, canEdit = canEdit, onStartEdit = {
                                editingMessage = msg
                                draft = msg.body
                            },
                            imageThumbnails = imageThumbnails, mediaFiles = mediaFiles, audioController = audioController,
                            onOpenImage = { viewerMxcUrl = it }, onOpenVideo = { playerMxcUrl = it },
                        )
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
                    stringResource(R.string.editing_message), color = c.t3, style = BrainType.meta,
                    modifier = Modifier.weight(1f),
                )
                IconButton(onClick = { editingMessage = null; draft = "" }, modifier = Modifier.size(32.dp)) {
                    Icon(Icons.Rounded.Close, contentDescription = stringResource(R.string.cancel), tint = c.t3)
                }
            }
        }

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
                    is PickOutcome.Ready -> {
                        mediaError = null
                        if (mimeType.startsWith("video/")) onSendVideo(outcome.media) else onSendImage(outcome.media)
                    }
                    is PickOutcome.TooLarge -> mediaError = tooLargeMessage(mediaTooLargeTemplate, outcome.maxBytes)
                    PickOutcome.Failed -> mediaError = mediaPickFailedMessage
                }
            }
        }

        val recorder = remember { VoiceRecorder(context, context.cacheDir) }
        var isRecording by remember { mutableStateOf(false) }
        val requestRecordPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
            if (granted) isRecording = recorder.start() else mediaError = micPermissionDeniedMessage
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

        val busy = sending || uploadingMedia || isRecording
        Row(
            Modifier.fillMaxWidth().navigationBarsPadding().imePadding().padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            IconButton(
                onClick = { pickVisualMedia.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageAndVideo)) },
                enabled = !busy,
            ) {
                Icon(Icons.Rounded.AttachFile, contentDescription = stringResource(R.string.attach_media), tint = c.t2)
            }
            IconButton(
                onClick = {
                    if (locationSupported) {
                        requestLocationPermission.launch(arrayOf(android.Manifest.permission.ACCESS_FINE_LOCATION, android.Manifest.permission.ACCESS_COARSE_LOCATION))
                    } else {
                        mediaError = locationUnsupportedMessage
                    }
                },
                enabled = !busy && !requestingLocation,
            ) {
                if (requestingLocation) {
                    CircularProgressIndicator(color = c.t2, modifier = Modifier.size(18.dp))
                } else {
                    Icon(Icons.Rounded.LocationOn, contentDescription = stringResource(R.string.send_location), tint = c.t2)
                }
            }
            OutlinedTextField(
                value = draft, onValueChange = { draft = it },
                placeholder = { Text(stringResource(R.string.message_hint)) },
                modifier = Modifier.weight(1f),
                maxLines = 4,
            )
            if (draft.isBlank()) {
                IconButton(
                    onClick = {
                        if (isRecording) {
                            isRecording = false
                            val result = recorder.stopAndFinish()
                            if (result != null) onSendAudio(result.first, result.second) else mediaError = recordingTooShortMessage
                        } else {
                            requestRecordPermission.launch(android.Manifest.permission.RECORD_AUDIO)
                        }
                    },
                    enabled = !sending && !uploadingMedia,
                ) {
                    if (isRecording) {
                        Icon(Icons.Rounded.Stop, contentDescription = stringResource(R.string.recording_stop), tint = c.rose)
                    } else {
                        Icon(Icons.Rounded.Mic, contentDescription = stringResource(R.string.recording_start), tint = c.t2)
                    }
                }
            } else {
                IconButton(
                    onClick = {
                        if (draft.isBlank() || sending) return@IconButton
                        val editing = editingMessage
                        if (editing != null) onEdit(editing.eventId, draft) else onSend(draft)
                        editingMessage = null
                        draft = ""
                    },
                    enabled = draft.isNotBlank() && !sending,
                ) {
                    Icon(Icons.Rounded.Send, contentDescription = stringResource(R.string.send), tint = c.aqua)
                }
            }
        }
    }

    viewerMxcUrl?.let { url -> ImageViewerDialog(url, fullImages, onDismiss = { viewerMxcUrl = null }) }
    playerMxcUrl?.let { url -> VideoPlayerDialog(url, mediaFiles, onDismiss = { playerMxcUrl = null }) }
}

/** Synapse's own upload cap in a human-readable form (P1 point 4: "non bloccare l'UI su file
 * enormi" — this is the message Enrico sees when a picked file is rejected before it is even
 * read, not after a slow failed upload). [template] is [R.string.media_too_large] already
 * resolved via `stringResource` by the caller — see the doc on why this never calls
 * `context.getString` itself. */
private fun tooLargeMessage(template: String, maxBytes: Long): String {
    val maxMb = maxBytes / (1024 * 1024)
    return String.format(java.util.Locale.getDefault(), template, maxMb)
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun MessageBubble(
    msg: ChatMessage, showSenderColor: Boolean, canEdit: Boolean, onStartEdit: () -> Unit,
    imageThumbnails: ImageThumbnailLoader, mediaFiles: MediaFileCache, audioController: AudioPlaybackController,
    onOpenImage: (String) -> Unit, onOpenVideo: (String) -> Unit,
) {
    if (msg.msgtype == "m.notice") {
        NoticeLine(msg.body)
        return
    }
    val c = BrainTheme.colors
    val bg = if (msg.mine) c.aquaContainer else c.s2
    val align = if (msg.mine) Alignment.End else Alignment.Start
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 4.dp), horizontalAlignment = align) {
        if (!msg.mine) {
            val nameColor = if (showSenderColor) senderColor(msg.sender) else c.t3
            Text(msg.senderName, style = BrainType.meta, color = nameColor, modifier = Modifier.padding(bottom = 2.dp, start = 4.dp))
        }
        Box(
            Modifier.widthIn(max = 280.dp).clip(RoundedCornerShape(16.dp)).background(bg)
                // Long-press to edit (P3 feedback point 4) — only ever wired live when [canEdit];
                // `combinedClickable` still needs an `onClick` even when there is nothing to do
                // with a plain tap on a bubble.
                .combinedClickable(onClick = {}, onLongClick = if (canEdit) onStartEdit else null)
                .padding(horizontal = 12.dp, vertical = 8.dp),
        ) {
            Column {
                when (msg.msgtype) {
                    "m.image" -> ImageBubble(msg, imageThumbnails, onOpen = onOpenImage)
                    "m.video" -> VideoBubble(msg, onOpen = onOpenVideo)
                    "m.audio" -> AudioBubble(msg, mediaFiles, audioController)
                    "m.location" -> LocationBubble(msg)
                    else -> Text(displayBody(msg), color = c.t1, style = BrainType.body)
                }
                Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (msg.edited) {
                        Text(stringResource(R.string.edited_suffix), color = c.t3, style = BrainType.meta)
                    }
                    Text(bubbleTimeFormatter.format(Instant.ofEpochMilli(msg.timestampMillis).atZone(ZoneId.systemDefault())), color = c.t3, style = BrainType.meta)
                }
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

/** "Oggi" / "Ieri" / "lun 3 nov" between two messages on different calendar days (P3 punch list
 * point 6) — there were none at all before, so a long conversation read as one undifferentiated
 * wall of bubbles. */
@Composable
private fun DaySeparatorLine(label: String) {
    val c = BrainTheme.colors
    Box(Modifier.fillMaxWidth().padding(vertical = 8.dp), contentAlignment = Alignment.Center) {
        Text(label, color = c.t3, style = BrainType.meta)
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

/** One of 4 accent colours from the palette, picked by a stable hash of the sender's own MXID —
 * same sender, same colour, every time this room is open, with no per-room bookkeeping needed. */
@Composable
private fun senderColor(sender: String): androidx.compose.ui.graphics.Color {
    val c = BrainTheme.colors
    val palette = listOf(c.amber, c.lilac, c.aqua, c.rose)
    return palette[(sender.hashCode().and(Int.MAX_VALUE)) % palette.size]
}

private val bubbleTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")

/** No inline media rendering yet (SPEC for this phase) — a photo/video/voice/file message shows a
 * short labelled placeholder instead of an empty-looking bubble or a raw filename. */
@Composable
private fun displayBody(msg: ChatMessage): String = when (msg.msgtype) {
    "m.image" -> stringResource(R.string.media_photo)
    "m.video" -> stringResource(R.string.media_video)
    "m.audio" -> stringResource(R.string.media_voice)
    "m.file" -> if (msg.body.isNotBlank()) "📎 ${msg.body}" else stringResource(R.string.media_file)
    else -> msg.body
}
