// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowForward
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.ChevronLeft
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.rounded.ThumbDown
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Image
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.SaveAlt
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material.icons.rounded.TravelExplore
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.artifacts.ArtifactCard
import io.github.enricof64.eri.chat.artifacts.InlineCardSlot
import io.github.enricof64.eri.chatui.artifacts.InlineCards
import io.github.enricof64.eri.chat.conversation.ChatSources
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.history.Citation
import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.shared.history.MessageSiblings
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.Waiting
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.offset
import androidx.compose.material.icons.automirrored.rounded.Reply
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** What a message row can do; null = action not offered. */
class MessageActions(
    val onCopy: (UiMessage) -> Unit,
    val onShare: (UiMessage) -> Unit,
    val onEdit: ((UiMessage) -> Unit)?,
    val onRegenerate: ((UiMessage) -> Unit)?,
    val onReadAloud: ((UiMessage) -> Unit)?,
    val onSwitchBranch: ((String) -> Unit)?,
    val onPromote: ((UiMessage) -> Unit)?,
    /** Opens an artifact of an answer in the viewer (SPEC §18). */
    val onOpenArtifact: ((ArtifactRef) -> Unit)? = null,
    /** The artifact the viewer is showing, highlighted on its card. */
    val openArtifactId: String? = null,
    /** #354: OpenUI cards drawn inside the answer; null = every artifact is a chip. */
    val inlineCards: InlineCardSlot? = null,
    /** Opens a cited project file (SPEC §21.4); null = chips not tappable. */
    val onCitation: ((Citation) -> Unit)? = null,
    /** «Salva nella cartella del progetto» (SPEC §21.7); null = not a project with folders. */
    val onSaveToProject: ((UiMessage) -> Unit)? = null,
    /** «Retry» on an answer whose connection was lost (SPEC §16.8): reconnect or reload, never resend. */
    val onReconnect: ((UiMessage) -> Unit)? = null,
    /** «Annulla» on a timer card (SPEC §33); null = read-only cards. */
    val onCancelTimer: ((io.github.enricof64.eri.shared.history.ChatTimer) -> Unit)? = null,
    /** Opens a numbered source of an answer (SPEC §37.1): a chip of «Fonti» or an inline `[n]`; null = not tappable. */
    val onSource: ((ChatSource) -> Unit)? = null,
    /** The user's «Mostra il ragionamento» (SPEC §37.3): false = no reasoning block. */
    val showThinking: Boolean = true,
    /** SPEC §312.5b: the `animations` preference for the progress lists; null = playful. */
    val animations: String? = null,
    /** «Scarica» on a file ERI Code's agent shared (SPEC §137); null = the card shows no button. */
    val onDownloadShared: ((io.github.enricof64.eri.chat.conversation.SharedFile) -> Unit)? = null,
    /** «Apri sessione» on an ERI Code session started from the chat (SPEC §144); null = no button. */
    val onOpenCodeSession: ((String) -> Unit)? = null,
    /** «Non va» on an answer → automatic diagnosis (SPEC §152); null = not the conversation's owner. */
    val onFeedback: ((UiMessage) -> Unit)? = null,
    /** «Rispondi» (SPEC §350): quote this message in the next turn; null = not offered (read-only, offline, Code). */
    val onReply: ((UiMessage) -> Unit)? = null,
    /** The answer being read aloud now (its action shows «Stop», iOS only so far); null = none, or the host cannot tell. */
    val readingId: String? = null,
    /** SPEC §313: tap on a sent attachment with a stored copy; null = chips are plain (nothing opens). */
    val onOpenAttachment: ((io.github.enricof64.eri.shared.history.HistoryAttachment) -> Unit)? = null,
    /** SPEC §666: loads the pictures of sent images (thumbnail in the bubble, original in the viewer); null = images stay chips. */
    val imageLoader: AttachmentImageLoader? = null,
)

@Composable
fun MessageItem(
    m: UiMessage,
    assistantName: String,
    isLastAssistant: Boolean,
    actions: MessageActions,
    status: String?,
    markdownLabels: ChatMarkdownLabels,
    reasoningModel: String?,
    /** Where the chat answers now (the orb of a streaming answer shows it). */
    orbLink: ChatOrbLink = ChatOrbLink.SERVER,
    /** Its question card (SPEC §22) can be answered now; [onAnswerAsk] sends the answer. */
    askAnswerable: Boolean = false,
    onAnswerAsk: ((io.github.enricof64.eri.chat.conversation.AskDraft) -> Unit)? = null,
    /** The text of the reply that followed its question card (the chosen chip stays filled). */
    askAnswer: String? = null,
    /** Under an answer's text (ERI Code: how the turn ended, SPEC §91); null = nothing. */
    footer: (@Composable () -> Unit)? = null,
    /** SPEC §153.2: [status] came after the latest step (the live line shows it instead of the step). */
    statusFresh: Boolean = false,
    /** SPEC §153.2: when the running turn started (ms, this phone's clock); 0 = unknown. */
    turnStartedAt: Long = 0,
    /** SPEC §350: «Rispondi» is offered on this message now (the pane decides: stored, online, not read-only). */
    replyable: Boolean = false,
    /** Tap on a quoted block (SPEC §350.3): go to the quoted message's id; null = quotes not tappable. */
    onOpenQuote: ((String) -> Unit)? = null,
) {
    when {
        m.backgroundResult -> BackgroundResultChip(m)
        // SPEC §312.4: the outcome of an approval is a compact row, also a batch ("12 done, 2 failed") rebuilt from the history
        m.outcomes.isNotEmpty() -> androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.approval.LocalChatAnimations provides actions.animations) { io.github.enricof64.eri.chatui.approval.ApprovalOutcomeView(m.outcomes,
            androidx.compose.runtime.remember { io.github.enricof64.eri.chatui.approval.OutcomeStrings.forLanguage(deviceLanguage()) },
            progressStrings = androidx.compose.runtime.remember { io.github.enricof64.eri.chatui.approval.ProgressStrings.forLanguage(deviceLanguage()) }) }
        m.role == Role.USER -> UserMessage(m, actions, assistantName, replyable, onOpenQuote)
        else -> AssistantMessage(m, assistantName, isLastAssistant, actions, status, markdownLabels, reasoningModel,
            askAnswerable && onAnswerAsk != null, onAnswerAsk, askAnswer, footer, orbLink, statusFresh, turnStartedAt, replyable, onOpenQuote)
    }
}

/** The user's message (redesign v1): s2 bubble 20/20/6/20 on the right, copy and edit underneath. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun UserMessage(m: UiMessage, actions: MessageActions, assistantName: String, replyable: Boolean, onOpenQuote: ((String) -> Unit)?) {
    val c = BrainTheme.colors
    BoxWithConstraints(Modifier.fillMaxWidth()) {
        val maxBubble = (maxWidth * 0.82f).coerceAtMost(560.dp)
        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(4.dp)) {
            if (m.deepResearch) {
                // sent with «Deep Search» on (SPEC §29.1): the report arrives later in this chat
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.TravelExplore, null, Modifier.size(14.dp), tint = c.t3)
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(Res.string.deep_search_sent).uppercase(), style = BrainType.overline, color = c.t3)
                }
            }
            if (m.imageMode) {
                // sent in the composer's image mode (SPEC §712): the picture is the answer
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(Icons.Rounded.Image, null, Modifier.size(14.dp), tint = c.t3)
                    Spacer(Modifier.width(Space.xs))
                    Text(stringResource(Res.string.image_mode_sent).uppercase(), style = BrainType.overline, color = c.t3)
                }
            }
            MessageAttachments(m.attachments, actions, maxBubble, alignEnd = true, stateKey = m.id)
            if (m.text.isNotEmpty() || m.replyTo != null) {
                Box(Modifier.widthIn(max = maxBubble).clip(RoundedCornerShape(Radii.bubble, Radii.bubble, Radii.bubbleTail, Radii.bubble)).background(c.s2)) {
                    Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        m.replyTo?.let { q -> ReplyQuoteBlock(q, assistantName, onOpenQuote) }
                        if (m.text.isNotEmpty()) SelectionContainer {
                            Text(m.text, style = BrainType.body.copy(lineHeight = 21.75.sp), color = c.t1)
                        }
                    }
                }
            }
            if (!m.local) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.offset(x = 12.dp)) {
                    m.siblings?.let { s -> actions.onSwitchBranch?.let { BranchSwitcher(s, it) } }
                    MessageAction(Icons.Rounded.ContentCopy, stringResource(Res.string.action_copy), { actions.onCopy(m) }, 17.dp)
                    if (replyable) actions.onReply?.let { r -> MessageAction(Icons.AutoMirrored.Rounded.Reply, stringResource(Res.string.action_reply), { r(m) }, 17.dp) }
                    actions.onEdit?.let { e -> MessageAction(Icons.Rounded.Edit, stringResource(Res.string.action_edit), { e(m) }, 17.dp) }
                }
            }
        }
    }
}

/** The orb of an ERI message: thinking before the first word, speaking while it writes, error, else idle. */
fun messageOrbMode(m: UiMessage): OrbMode = when {
    m.isError -> OrbMode.ERROR
    m.streaming && m.text.isEmpty() -> OrbMode.THINKING
    m.streaming -> OrbMode.SPEAKING
    else -> OrbMode.IDLE
}

/**
 * An ERI message (redesign v1): no bubble. Header (26 dp orb, name, Mono meta
 * «ragionato»), the steps pill, the text 15.5/1.55, the reply chips of a
 * question, then the actions (copy, read aloud, share…).
 */
@Composable
private fun AssistantMessage(
    m: UiMessage,
    assistantName: String,
    isLastAssistant: Boolean,
    actions: MessageActions,
    status: String?,
    labels: ChatMarkdownLabels,
    reasoningModel: String?,
    askAnswerable: Boolean,
    onAnswerAsk: ((io.github.enricof64.eri.chat.conversation.AskDraft) -> Unit)?,
    askAnswer: String?,
    footer: (@Composable () -> Unit)? = null,
    orbLink: ChatOrbLink = ChatOrbLink.SERVER,
    statusFresh: Boolean = false,
    turnStartedAt: Long = 0,
    replyable: Boolean = false,
    onOpenQuote: ((String) -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        val reasoned = (reasoningModel != null && m.model == reasoningModel) || StepTimeline.summary(m.steps).reasoned
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            val link = messageOrbLink(m, orbLink)
            EriOrb(Modifier.orbLinkSemantics(link), size = 26.dp, mode = messageOrbMode(m), style = OrbStyle.Avatar, onDevice = link.onDevice)
            Text(assistantName, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s13_5), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f, fill = false))
            val meta = when {
                m.offline -> stringResource(Res.string.meta_offline)
                reasoned -> stringResource(Res.string.meta_reasoned)
                else -> null
            }
            meta?.let { Text(it, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3, maxLines = 1) }
        }
        m.replyTo?.let { q -> ReplyQuoteBlock(q, assistantName, onOpenQuote) }
        // SPEC §666: a file ERI sent back shows like one the person sent
        if (m.attachments.isNotEmpty()) BoxWithConstraints(Modifier.fillMaxWidth()) {
            MessageAttachments(m.attachments, actions, (maxWidth * 0.82f).coerceAtMost(560.dp), alignEnd = false, stateKey = m.id)
        }
        if (m.steps.isNotEmpty()) TurnTimelineBlock(m.steps, stateKey = "steps-" + (m.turnId ?: m.id), showThinking = actions.showThinking,
            totalMs = m.totalMs, labels = labels, animations = actions.animations)
        when {
            m.isError -> Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.WarningAmber, null, tint = c.rose, modifier = Modifier.size(18.dp))
                Spacer(Modifier.width(Space.sm))
                Text(m.text, style = BrainType.bodySmall, color = c.rose)
            }
            // SPEC §153.2: once a step exists, the live line says which one and for how long
            m.text.isEmpty() && m.streaming && (m.steps.isNotEmpty() || (statusFresh && status != null)) ->
                NowLineView(m.steps, status, statusFresh, turnStartedAt)
            m.text.isEmpty() && m.streaming -> Typing(status ?: stringResource(when (StepTimeline.waiting(m.steps, m.reasoning)) {
                Waiting.THINKING -> Res.string.steps_thinking
                Waiting.WORKING -> Res.string.steps_working
                Waiting.WRITING -> Res.string.steps_writing
            }))
            m.text.isEmpty() -> Unit
            else -> {
                // SPEC §37.1: `[n]` of a known source → a number chip, tap = that source
                val known = remember(m.sources) { ChatSources.numbers(m.sources) }
                val onSource = actions.onSource
                SelectionContainer {
                    ChatMarkdown(m.text, labels, citations = known,
                        onCitation = onSource?.let { open -> { n: Int -> m.sources.firstOrNull { it.n == n }?.let(open) } })
                }
                StreamingCaret(m.streaming)
            }
        }
        AnswerReadyAnnouncer(m.streaming, hasText = m.text.isNotEmpty(), isError = m.isError, assistantName = assistantName)
        // SPEC §137: the files ERI Code's agent shared, as cards (not hidden in the steps pill)
        StepTimeline.sharedFiles(m.steps).forEach { f -> SharedFileCard(f, actions.onDownloadShared) }
        // SPEC §144: an ERI Code session started from the chat — its state, «Apri sessione», the PR
        StepTimeline.codeTasks(m.steps).forEach { t -> CodeTaskCard(t, actions.onOpenCodeSession) }
        footer?.invoke()
        if (!m.isError) SourcesRow(m.sources, actions.onSource)
        if (m.connectionLost) actions.onReconnect?.let { reconnect ->
            BrainButton(stringResource(Res.string.retry), onClick = { reconnect(m) }, filled = false, icon = Icons.Rounded.Refresh, height = 34.dp)
        }
        if (m.kind == "background_task") {
            Text(stringResource(Res.string.background_task_report).uppercase(), style = BrainType.overline, color = c.t3)
        }
        actions.onOpenArtifact?.let { open ->
            val inline = actions.inlineCards
            m.artifacts.forEach { a ->
                // #354: a card is the answer itself, drawn here; every other type keeps its chip
                if (inline != null && InlineCards.isInline(a)) inline.Card(a, onOpenFull = open)
                else ArtifactCard(a, selected = a.id == actions.openArtifactId, onOpen = open)
            }
            if (inline != null && InlineCards.pending(m)) inline.Pending()
        }
        CitationChips(m.citations) { ct -> actions.onCitation?.invoke(ct) }
        // SPEC §263: the email ERI prepared; the person's click on Send is the only way it leaves
        m.mailCard?.let { ref -> io.github.enricof64.eri.chatui.mailcard.MailCardSlotView(ref, Modifier.padding(top = 8.dp)) }
        // brain-assist SPEC §838: the key is typed into this card, never into the chat
        m.secretCard?.let { ref -> io.github.enricof64.eri.chatui.secretcard.SecretCardSlotView(ref, Modifier.padding(top = 8.dp)) }
        m.ask?.takeIf { it.questions.isNotEmpty() }?.let { ask -> AskCard(ask, askAnswerable, onSend = { d -> onAnswerAsk?.invoke(d) }, answer = askAnswer) }
        m.timers.forEach { t -> TimerCard(t, actions.onCancelTimer) }
        if (m.steps.isEmpty()) ToolsUsed(m)
        m.paid?.let { p ->
            p.cost?.let { cost ->
                Text(listOfNotNull(stringResource(Res.string.model_turn_cost, moneyText(cost, p.currency)), p.model).joinToString(" · "),
                    style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3)
            }
        }
        if (!m.streaming && !m.isError && m.text.isNotEmpty()) {
            // Owner decision 31/12: Copy, Read aloud and Share stay visible; everything else lives in the overflow menu.
            val more = buildList {
                if (replyable) actions.onReply?.let { r -> add(MessageMenuItem(Icons.AutoMirrored.Rounded.Reply, stringResource(Res.string.action_reply)) { r(m) }) }
                if (isLastAssistant && !m.local) actions.onRegenerate?.let { r -> add(MessageMenuItem(Icons.Rounded.Refresh, stringResource(Res.string.action_regenerate)) { r(m) }) }
                if (!m.local) actions.onPromote?.let { p -> add(MessageMenuItem(Icons.AutoMirrored.Rounded.ArrowForward, stringResource(Res.string.action_promote)) { p(m) }) }
                if (!m.local) actions.onSaveToProject?.let { sv -> add(MessageMenuItem(Icons.Rounded.SaveAlt, stringResource(Res.string.pf_save_action)) { sv(m) }) }
                if (!m.local) actions.onFeedback?.let { fb -> add(MessageMenuItem(Icons.Rounded.ThumbDown, stringResource(Res.string.feedback_action)) { fb(m) }) }
            }
            Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.offset(x = (-15).dp)) {
                m.siblings?.let { s -> actions.onSwitchBranch?.let { BranchSwitcher(s, it) } }
                MessageAction(Icons.Rounded.ContentCopy, stringResource(Res.string.action_copy), { actions.onCopy(m) })
                actions.onReadAloud?.let { r ->
                    if (actions.readingId == m.id) MessageAction(Icons.Rounded.Stop, stringResource(Res.string.chat_read_aloud_stop), { r(m) })
                    else MessageAction(Icons.AutoMirrored.Rounded.VolumeUp, stringResource(Res.string.action_read_aloud), { r(m) })
                }
                MessageAction(Icons.Rounded.Share, stringResource(Res.string.action_share), { actions.onShare(m) })
                MessageActionOverflow(more)
            }
        }
    }
}

/** "‹ 2/3 ›": the alternatives of a regenerated answer or an edited question. */
@Composable
fun BranchSwitcher(s: MessageSiblings, onSwitch: (String) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = { s.previous?.let(onSwitch) }, enabled = s.previous != null, modifier = Modifier.size(48.dp)) {
            Icon(Icons.Rounded.ChevronLeft, stringResource(Res.string.branch_previous), Modifier.size(18.dp), tint = BrainTheme.colors.t3)
        }
        Text(s.label, style = BrainType.mono, color = BrainTheme.colors.t3)
        IconButton(onClick = { s.next?.let(onSwitch) }, enabled = s.next != null, modifier = Modifier.size(48.dp)) {
            Icon(Icons.Rounded.ChevronRight, stringResource(Res.string.branch_next), Modifier.size(18.dp), tint = BrainTheme.colors.t3)
        }
    }
}

/** "Tools used (n)": names from the archive, with source/results/ms for turns of this session. Closed by default. */
@Composable
private fun ToolsUsed(m: UiMessage) {
    val names = m.toolTimings.map { it.label }.ifEmpty { m.tools }
    if (names.isEmpty()) return
    var open by remember { mutableStateOf(false) }
    val muted = BrainTheme.colors.t3
    Column {
        Row(
            Modifier.height(30.dp).clip(CircleShape).border(1.dp, BrainTheme.colors.line2, CircleShape)
                .clickable { open = !open }.padding(horizontal = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.Build, null, Modifier.size(15.dp), tint = BrainTheme.colors.t2)
            Spacer(Modifier.width(6.dp))
            Text(stringResource(Res.string.tools_used, names.size), style = BrainType.label, color = BrainTheme.colors.t2)
        }
        if (open) {
            val comma = decimalComma()
            if (m.toolTimings.isNotEmpty()) m.toolTimings.forEach { t ->
                val parts = listOfNotNull(
                    t.label,
                    t.source,
                    t.results?.let { pluralStringResource(Res.plurals.tool_results, it, it) },
                    t.ms?.let { if (it >= 1000) oneDecimal(it / 1000, comma) + " s" else "${it.toInt()} ms" },
                    t.err?.let { stringResource(Res.string.tool_error, it.substringBefore(": ").take(60)) },
                )
                Text(parts.joinToString(" · "), style = BrainType.meta,
                    color = if (t.ok == false) BrainTheme.colors.rose else muted, modifier = Modifier.padding(top = 4.dp, start = 12.dp))
            } else m.tools.forEach { Text(it, style = BrainType.meta, color = muted, modifier = Modifier.padding(top = 4.dp, start = 12.dp)) }
        }
    }
}

/** «File condiviso: app.apk · 12.3 MB» with the agent's note and «Scarica» (SPEC §137). */
@Composable
fun SharedFileCard(f: io.github.enricof64.eri.chat.conversation.SharedFile,
                   onDownload: ((io.github.enricof64.eri.chat.conversation.SharedFile) -> Unit)?) {
    val c = BrainTheme.colors
    val what = listOf(f.name, StepTimeline.bytes(f.size)).filter { it.isNotBlank() }.joinToString(" · ")
    val label = stringResource(Res.string.code_shared_file, what)
    Row(
        Modifier.fillMaxWidth().clip(androidx.compose.foundation.shape.RoundedCornerShape(Radii.iconTile))
            .border(1.dp, c.s2, androidx.compose.foundation.shape.RoundedCornerShape(Radii.iconTile))
            .padding(horizontal = 12.dp, vertical = 8.dp)
            .semantics(mergeDescendants = true) { contentDescription = label },
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.AttachFile, null, Modifier.size(18.dp), tint = c.t2)
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            Text(label, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            if (f.note.isNotBlank()) Text(f.note, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
        }
        onDownload?.let { dl ->
            Spacer(Modifier.width(8.dp))
            BrainButton(stringResource(Res.string.code_shared_download), onClick = { dl(f) }, filled = false,
                icon = Icons.Rounded.SaveAlt, height = 34.dp)
        }
    }
}

/** «Sessione ERI Code avviata su Acme» with the task, the mode, «Apri sessione» and «Apri PR» (SPEC §144). */
@Composable
fun CodeTaskCard(t: io.github.enricof64.eri.chat.conversation.CodeTask, onOpen: ((String) -> Unit)?) {
    val c = BrainTheme.colors
    val uri = androidx.compose.ui.platform.LocalUriHandler.current
    val head = stringResource(codeTaskTitle(t.state), t.project)
    val mode = codeTaskMode(t.mode)?.let { stringResource(it) }
    val sub = listOfNotNull(t.task.takeIf { it.isNotBlank() }, mode).joinToString(" · ")
    val warn = t.state in setOf("failed", "denied", "expired", "cancelled")
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.iconTile))
            .border(1.dp, c.s2, RoundedCornerShape(Radii.iconTile))
            .padding(horizontal = 12.dp, vertical = 8.dp)
            .semantics(mergeDescendants = true) { contentDescription = head },
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(if (warn) Icons.Rounded.WarningAmber else Icons.Rounded.Code, null, Modifier.size(18.dp),
                tint = if (warn) c.amber else c.t2)
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(head, style = BrainType.bodySmall, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                if (sub.isNotBlank()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        val open = onOpen?.takeIf { t.canOpen }
        if (open != null || t.url.isNotEmpty()) {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                open?.let { o ->
                    BrainButton(stringResource(Res.string.code_task_open), onClick = { o(t.session) }, filled = false,
                        icon = Icons.Rounded.Code, height = 34.dp)
                }
                if (t.url.isNotEmpty()) {
                    BrainButton(stringResource(Res.string.code_task_open_pr), onClick = { runCatching { uri.openUri(t.url) } },
                        filled = false, icon = Icons.AutoMirrored.Rounded.ArrowForward, height = 34.dp)
                }
            }
        }
    }
}

/** The card's title for a state (SPEC §144). */
fun codeTaskTitle(state: String): StringResource = when (state) {
    "approval" -> Res.string.code_task_approval
    "running" -> Res.string.code_task_running
    "done" -> Res.string.code_task_done
    "denied" -> Res.string.code_task_denied
    "expired" -> Res.string.code_task_expired
    "cancelled" -> Res.string.code_task_cancelled
    else -> Res.string.code_task_failed
}

fun codeTaskMode(mode: String): StringResource? = when (mode) {
    "classic" -> Res.string.code_task_mode_classic
    "plan" -> Res.string.code_task_mode_plan
    "semi_auto" -> Res.string.code_task_mode_semi_auto
    else -> null
}

@Composable
fun AttachmentChip(a: HistoryAttachment, onOpen: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    val openCd = if (onOpen != null) stringResource(Res.string.attachment_open_cd, a.name) else null
    // SPEC §313: with a stored copy the chip is a button; without one it stays exactly as before
    val tap = if (onOpen != null) Modifier.clickable(role = androidx.compose.ui.semantics.Role.Button, onClickLabel = openCd, onClick = onOpen)
        .semantics { contentDescription = openCd.orEmpty() } else Modifier
    Row(
        Modifier.height(32.dp).clip(CircleShape).background(c.s2).then(tap).padding(horizontal = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(if (a.kind == "image" || a.mime?.startsWith("image/") == true) Icons.Rounded.Image else Icons.Rounded.AttachFile,
            null, Modifier.size(15.dp), tint = c.t2)
        Spacer(Modifier.width(6.dp))
        Text(a.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 180.dp))
    }
}

/** Before the first word: the server's status line, else what is going on (SPEC §123), with three soft dots. */
@Composable
private fun Typing(status: String) {
    val t = rememberInfiniteTransition(label = "typing")
    val c = BrainTheme.colors
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(vertical = 2.dp)) {
        Text(status, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5), color = c.t3,
            maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
        Spacer(Modifier.width(Space.sm))
        repeat(3) { i ->
            val a by t.animateFloat(0.25f, 1f, infiniteRepeatable(tween(520, delayMillis = i * 160), RepeatMode.Reverse), label = "dot$i")
            Box(Modifier.padding(horizontal = 2.dp).size(5.dp).alpha(a).clip(CircleShape).background(c.t3))
        }
    }
}

/** [v] with one decimal and the separator of the language, like `"%.1f".format(v)` (SPEC 513). */
internal fun oneDecimal(v: Double, comma: Boolean): String {
    val tenths = kotlin.math.round(v * 10).toLong()
    return (tenths / 10).toString() + (if (comma) "," else ".") + (tenths % 10)
}
