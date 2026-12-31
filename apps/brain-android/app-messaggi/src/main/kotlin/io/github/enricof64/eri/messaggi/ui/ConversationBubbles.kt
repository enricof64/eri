// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.messaggi.domain.OtpCodeDetector
import io.github.enricof64.eri.messaggi.push.OtpClipboard
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.RadioButtonUnchecked
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.toArgb
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.data.AvatarLoader
import io.github.enricof64.eri.messaggi.data.ImageThumbnailLoader
import io.github.enricof64.eri.messaggi.data.MediaFileCache
import io.github.enricof64.eri.messaggi.data.PdfThumbnailLoader
import io.github.enricof64.eri.messaggi.data.StaticMapLoader
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.MessageMenuEntry
import io.github.enricof64.eri.messaggi.domain.messageActionText
import io.github.enricof64.eri.messaggi.domain.messageMenuEntries
import io.github.enricof64.eri.messaggi.domain.MessageReaction
import io.github.enricof64.eri.messaggi.domain.RoomMention
import io.github.enricof64.eri.messaggi.domain.fileDisplayName
import io.github.enricof64.eri.messaggi.domain.firstPreviewUrl
import io.github.enricof64.eri.messaggi.domain.mentionHighlightRanges
import io.github.enricof64.eri.messaggi.domain.ReplyQuote
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.snap
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import io.github.enricof64.eri.ui.theme.BrainType
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Group-bubble sender avatar, next to the name row above a received bubble (PO bug report vs
 * Element's own UI). Smaller than the dense-row 28dp [MENTION_AVATAR_SIZE] since this sits inline
 * with one line of small ([BrainType.meta]) text, but not smaller than 20dp: [Avatar]'s initials
 * fallback (common here — many WhatsApp ghosts never set a photo) uses a fixed ~13.5sp/18sp-line
 * `labelLarge` style below 44dp (see [io.github.enricof64.eri.ui.components.Avatar]) that already
 * clips at the dropdown's own 28dp only by a comfortable margin — 16dp made two bold initials
 * clip outright, so this stays at the top of the 16-20dp range instead. */
private val SENDER_AVATAR_SIZE = 20.dp

/** The group chat's photo gutter (SPEC §682): a 28dp photo plus 6dp of air, on the last bubble of a run. */
private val GROUP_AVATAR_SIZE = 28.dp
private val GROUP_GUTTER_WIDTH = GROUP_AVATAR_SIZE + 6.dp

@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun MessageBubble(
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
    /** Position inside a run of messages from the same sender (SPEC §682): tight inner corners, the
     * sender name on the first bubble, the time and the group avatar on the last. */
    groupPosition: BubbleGroupPosition = BubbleGroupPosition.Alone,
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
    // Quiet text on the bubble (time, edited, read): a solid colour at 4.5:1 or better on this bubble's own bg, not fg at 60 % alpha.
    val meta = remember(bg, fg) { Color(metaColor(bg.toArgb().toLong() and 0xFFFFFFFFL, fg.toArgb().toLong() and 0xFFFFFFFFL)) }
    // SPEC §682: inside a run of bubbles from one sender the corners facing that sender's side are
    // tight (6dp); the run's first bubble keeps the round 20dp top corner, every bubble keeps the 6dp
    // tail at the bottom (an inner corner or the tail, same size).
    val topInner = if (groupPosition.first) Radii.bubble else Radii.bubbleTail
    val shape = if (msg.mine) {
        RoundedCornerShape(topStart = Radii.bubble, topEnd = topInner, bottomEnd = Radii.bubbleTail, bottomStart = Radii.bubble)
    } else {
        RoundedCornerShape(topStart = topInner, topEnd = Radii.bubble, bottomEnd = Radii.bubble, bottomStart = Radii.bubbleTail)
    }
    // A group chat reserves a left gutter for the sender's photo, drawn on the run's last bubble.
    val groupGutter = !msg.mine && showSenderName && avatars != null
    val bubbleMaxWidth = if (groupGutter) maxWidth - GROUP_GUTTER_WIDTH else maxWidth
    val align = if (msg.mine) Alignment.End else Alignment.Start
    val highlightColor by animateColorAsState(
        if (highlighted) c.t3.copy(alpha = 0.22f) else Color.Transparent,
        animationSpec = if (reduceMotion) snap() else tween(300), label = "replyHighlight",
    )
    val selectedTint = if (selected) c.aqua.copy(alpha = 0.16f) else Color.Transparent
    SwipeToReplyBox(enabled = canReply && !selectionMode, onReply = onReply, modifier = Modifier.fillMaxWidth().background(highlightColor).background(selectedTint)) {
    Box(Modifier.fillMaxWidth()) {
    Row(
        Modifier.fillMaxWidth().padding(
            start = if (selectionMode) 36.dp else 12.dp, end = 12.dp,
            top = if (groupPosition.first) 4.dp else 1.dp, bottom = if (groupPosition.last) 4.dp else 1.dp,
        ),
        verticalAlignment = Alignment.Bottom,
    ) {
    if (groupGutter) {
        Box(Modifier.width(GROUP_GUTTER_WIDTH).padding(end = 6.dp)) {
            if (groupPosition.last) {
                ChatAvatar(displayName = msg.senderName, avatarMxc = senderAvatarMxc, phoneCandidate = null, avatars = avatars!!, size = GROUP_AVATAR_SIZE)
            }
        }
    }
    Column(Modifier.weight(1f), horizontalAlignment = align) {
        // DESIGN.md §3's own explicit bug fix: a sender name is shown ONLY in a real group chat
        // with more than one non-mine sender — never in a 1:1, however many MXIDs a ghost/own-
        // account quirk happens to add to the room (see [isGroupConversation]'s own doc).
        if (!msg.mine && showSenderName && groupPosition.first) {
            Row(
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
                modifier = Modifier.padding(bottom = 2.dp, start = 4.dp),
            ) {
                // Same [ChatAvatar] every other avatar in this app uses (header, Partecipanti,
                // "@" mention dropdown) — never a bespoke renderer, so a missing photo falls back
                // to initials exactly like everywhere else, never a crash or a blank gap.
                // Without a loader (previews) the photo stays inline next to the name.
                if (avatars != null && !groupGutter) {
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
                Modifier.widthIn(max = if (voiceActions) bubbleMaxWidth - VOICE_ACTION_SIZE - 6.dp else bubbleMaxWidth).clip(shape).background(bg)
                    // `combinedClickable` still needs an `onClick` even when there is nothing to
                    // do with a plain tap on a bubble. `null` (no long-press feedback at all,
                    // today's exact pre-reaction behaviour) only when NEITHER editing NOR reacting
                    // applies here — never a dead gesture that opens an empty menu.
                    .combinedClickable(onClick = {}, onLongClickLabel = stringResource(Res.string.a11y_message_actions), onLongClick = if (menuEntries.isNotEmpty() && !selectionMode) { { reactionMenuOpen = true } } else null)
                    .padding(horizontal = 12.dp, vertical = 8.dp),
            ) {
                Column {
                if (quote != null) ReplyQuoteBlock(quote, fg, onClick = { onQuoteClick(msg.replyToEventId.orEmpty()) })
                when (msg.msgtype) {
                    // SPEC §720: a post/reel shared from Instagram is a card, not a bare picture.
                    "m.image" -> if (msg.sharedLink != null) {
                        SharedLinkCard(msg.sharedLink!!, imageThumbnails, fg, Modifier.widthIn(min = 220.dp))
                    } else Box(Modifier.padding(4.dp)) { ImageBubble(msg, imageThumbnails, fg, onOpen = onOpenImage) }
                    "m.video" -> Column {
                        Box(Modifier.padding(4.dp)) {
                            // SPEC §707: a video the bridge marked as a GIF plays by itself, looped and muted.
                            if (msg.mediaIsGif) GifVideoBubble(msg, mediaFiles, reduceMotion, onOpen = onOpenVideo) else VideoBubble(msg, onOpen = onOpenVideo)
                        }
                        // SPEC §720: a fully downloaded shared video keeps its title, caption and «open» link (the video is the picture).
                        msg.sharedLink?.let { SharedLinkCard(it.copy(imageMxc = null), imageThumbnails, fg, Modifier.padding(top = 4.dp)) }
                    }
                    "m.audio" -> AudioBubble(
                        msg, mediaFiles, audioController, fg, bg, aiState,
                        onTranscribe = onTranscribe, onSummarize = onSummarizeVoice, width = voiceBubbleWidth,
                    )
                    "m.file" -> FileBubble(msg, mediaFiles, pdfThumbnails, fg, onOpen = onOpenFile, onFailed = onFileOpenFailed)
                    "m.location" -> LocationBubble(msg, fg, staticMaps)
                    else -> {
                        val bodyText = displayBody(msg)
                        val onOpenLink = rememberLinkOpener()
                        val linkable = msg.msgtype == "m.text" || msg.msgtype == "m.notice"
                        if (searchQuery.isNotBlank() && msg.msgtype == "m.text") {
                            Text(searchHighlighted(mentionHighlightedText(bodyText, msg.mentions), searchQuery, fg).let { if (linkable) withClickableLinks(it, onOpenLink) else it }, color = fg, style = BrainType.body)
                        } else if (msg.mentions.isEmpty()) {
                            Text(if (linkable) withClickableLinks(AnnotatedString(bodyText), onOpenLink) else AnnotatedString(bodyText), color = fg, style = BrainType.body)
                        } else {
                            // Visually recognizing a received "@" mention (feature request) —
                            // bold, not a new colour, per DESIGN.md's monochrome-with-sparse-color
                            // rule (same choice already made for every other restyle accent in
                            // this module). Only the plain-text `m.text` bubble: a caption on a
                            // media bubble would need its own span-aware renderer, out of scope
                            // this round.
                            Text(mentionHighlightedText(bodyText, msg.mentions).let { if (linkable) withClickableLinks(it, onOpenLink) else it }, color = fg, style = BrainType.body)
                        }
                        // A verification code in a message from someone else: «Copia codice» under the text. Computed
                        // locally (OtpCodeDetector), nothing leaves the phone; the clipboard copy is cleared after a minute.
                        if (!msg.mine && (msg.msgtype == "m.text" || msg.msgtype == "m.notice")) {
                            val otpCode = remember(bodyText) { OtpCodeDetector.detect(bodyText) }
                            if (otpCode != null) {
                                Row(Modifier.padding(top = 4.dp)) {
                                    val copyLabel = androidx.compose.ui.res.stringResource(R.string.action_copy_code)
                                    AiChip(
                                        label = copyLabel, loadingLabel = copyLabel, failedLabel = copyLabel,
                                        state = MessageAiState.Idle, forTranscript = false, fg = fg,
                                        onClick = { OtpClipboard.copy(menuContext, otpCode) },
                                    )
                                }
                            }
                        }
                        val embedded = msg.sharedLink
                        if (embedded != null && msg.msgtype == "m.text") {
                            // The bridge already put the preview in the event: no `preview_url` request at all.
                            SharedLinkCard(embedded, imageThumbnails, fg, Modifier.padding(top = 6.dp).widthIn(min = 220.dp))
                        } else if (linkPreviews != null && msg.msgtype == "m.text" && !msg.fromPhone) {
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
                // SPEC §697: the caption of a photo/video/voice/file sits under the media, in the bubble.
                msg.caption?.let { caption ->
                    val captionText = if (searchQuery.isNotBlank()) searchHighlighted(AnnotatedString(caption), searchQuery, fg) else AnnotatedString(caption)
                    Text(captionText, color = fg, style = BrainType.body, modifier = Modifier.padding(top = 4.dp, start = if (msg.msgtype == "m.image" || msg.msgtype == "m.video") 4.dp else 0.dp, end = 4.dp))
                }
                // The time sits on the last bubble of a run only; the per-message markers stay on every one.
                if (groupPosition.last || msg.edited || msg.fromPhone || msg.readByOther) Row(Modifier.padding(top = if (voiceActions) 4.dp else 0.dp), horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    if (msg.edited) {
                        // Time and markers sit directly on the bubble's own `bg` in [meta] (never the screen
                        // default `t3`, which disappears on a sent `t1` bubble — see this function's own [fg] doc).
                        Text(stringResource(Res.string.edited_suffix), color = meta, style = BrainType.caption)
                    }
                    if (msg.fromPhone) {
                        // «from this phone»: this message exists only in the phone's own SMS provider.
                        Text(stringResource(Res.string.sms_from_phone_marker), color = meta, style = BrainType.caption)
                    }
                    if (msg.mine && msg.readByOther) {
                        // SPEC §683: only from a real receipt of the other party, on the newest message it covers.
                        Text(stringResource(Res.string.read_label), color = meta, style = BrainType.caption)
                    }
                    if (groupPosition.last) Text(
                        bubbleTimeFormatter.format(Instant.ofEpochMilli(msg.timestampMillis).atZone(ZoneId.systemDefault())),
                        color = meta, style = BrainType.caption,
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
                                emoji, style = BrainType.body.copy(fontSize = GlyphSize.reaction),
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
                Modifier.reactionPop(reaction.count to reaction.mine, rememberReduceMotion())
                    .clip(CircleShape).background(bg).border(BorderStroke(1.dp, border), CircleShape)
                    .let { base -> if (canReact) base.clickable { onToggle(reaction.key) } else base }
                    .padding(horizontal = 8.dp, vertical = 3.dp),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(3.dp),
            ) {
                Text(reaction.key, style = BrainType.meta)
                Text(reaction.count.toString(), style = BrainType.caption, color = fg)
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
