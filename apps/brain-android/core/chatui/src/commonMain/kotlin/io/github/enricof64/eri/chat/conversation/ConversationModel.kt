// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.chat.UniqueKeys
import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.history.CondenseResult
import io.github.enricof64.eri.shared.history.ChatTimers
import io.github.enricof64.eri.chat.offline.ChatRoute
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.shared.history.Citation
import io.github.enricof64.eri.shared.history.AskRequest
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ChatSource
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryAttachment
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.history.MessagePage
import io.github.enricof64.eri.shared.history.MessageSiblings
import io.github.enricof64.eri.shared.history.TurnStatus
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.PaidTurn
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.ToolTiming
import io.github.enricof64.eri.shared.model.WsProtocol

/** This device's clock, in ms (the shared code has no `System`). */
internal fun nowMs(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()

enum class Role { USER, ASSISTANT }

/** A message as the screen shows it: from the archive, or still being written. */
data class UiMessage(
    /** Server id; `local-…` until the turn is stored and the page reloaded. */
    val id: String,
    val role: Role,
    val text: String,
    val parentId: String? = null,
    val siblings: MessageSiblings? = null,
    /** Tool names (archive) … */
    val tools: List<String> = emptyList(),
    /** … and, for a turn of this session, their timings (source, results, ms). */
    val toolTimings: List<ToolTiming> = emptyList(),
    val attachments: List<HistoryAttachment> = emptyList(),
    val model: String? = null,
    val createdAt: Double = 0.0,
    /** `background_task` reports and other non-chat kinds. */
    val kind: String = "message",
    /** Assistant text still arriving (`text_delta`). */
    val streaming: Boolean = false,
    val isError: Boolean = false,
    /** WS turn id of a message of this session. */
    val turnId: String? = null,
    /** Artifacts of this answer (SPEC §18): from the archive, or live from the `artifact` event. */
    val artifacts: List<ArtifactRef> = emptyList(),
    /** Project files this answer used (SPEC §21.4). */
    val citations: List<Citation> = emptyList(),
    /** Question card that ended this answer (SPEC §22): answered with the next turn. */
    val ask: AskRequest? = null,
    /** Step timeline (SPEC §23): from the archive, or live from the `step` events. */
    val steps: List<ChatStep> = emptyList(),
    /** Answered on the phone without the server (SPEC §16.9). */
    val offline: Boolean = false,
    /** SPEC §123: this turn was sent with reasoning on (the waiting line says so). */
    val reasoning: Boolean = false,
    /** Answered by a paid API model in this session (`timings.paid`, P3): its estimated cost. */
    val paid: PaidTurn? = null,
    /**
     * The app could not reconnect to this answer (SPEC §16.8): it may well be
     * finished on the server, so the bubble offers «Retry» (reconnect / reload),
     * never «send again», which would ask the question twice.
     */
    val connectionLost: Boolean = false,
    /** A user message sent with the «Deep Search» toggle on (SPEC §29.1). */
    val deepResearch: Boolean = false,
    /** A user message sent in the composer's image mode (SPEC §712). */
    val imageMode: Boolean = false,
    /** In-chat timers of this answer (SPEC §33): from the archive, `done`, or live `timer` events. */
    val timers: List<ChatTimer> = emptyList(),
    /** Numbered sources of the answer (SPEC §37.1): `[n]` chips and the «Fonti» row. From the archive or `done`. */
    val sources: List<ChatSource> = emptyList(),
    /** Its place in the conversation (archive); 0 for a bubble of this session not reloaded yet. */
    val seq: Int = 0,
    /** SPEC §153.1: the job a `background_result` entry stands for (its `event.title`). */
    val eventTitle: String? = null,
    /** SPEC §312.4: the compact outcome row(s) of an `approval_outcome` entry (one, or a batch settled together). */
    val outcomes: List<io.github.enricof64.eri.shared.model.OutcomeRow> = emptyList(),
    /** SPEC §393: an `approval_outcome` entry: the approvals it settles; a `mcp_approval` note: its own approval ([approvalId]). */
    val outcomeApprovalIds: List<String> = emptyList(),
    val approvalId: String? = null,
    /** SPEC §153.2: the turn's own length (`timings.total`, ms), for «N passaggi · 2m 10s». */
    val totalMs: Double? = null,
    /** SPEC §263: the email composer card of this answer; null = none (or a malformed ref, dropped). */
    val mailCard: io.github.enricof64.eri.shared.mail.MailCardRef? = null,
    /** SPEC §838: the secure setup card of this answer (id, nonce, kind); the person types the key into it, never into the chat. */
    val secretCard: io.github.enricof64.eri.shared.secretcard.SecretCardWire? = null,
    /** SPEC §350: the earlier message this one answers (from the archive, or the quote the user just chose). */
    val replyTo: io.github.enricof64.eri.shared.history.ReplyRef? = null,
    /** The writer's name of a user message when the server stored it (couple group); "" = none. */
    val senderName: String = "",
    /** SPEC §915: the chat board a stored `board` entry stands for (its `event.board_id`); null = not a board. */
    val boardId: String? = null,
) {
    val local: Boolean get() = id.startsWith(LOCAL_PREFIX)

    /**
     * Its key in the message LazyColumn: a bubble of a turn followed live is
     * keyed by its turn (its id changes from `local-…` to the server's at
     * `done`, and the row must not jump), an archived one by its id.
     */
    val listKey: String get() = turnId?.let { t -> "$role-$t" } ?: id

    /** SPEC §153.1: «[Lavoro in background finito]», written by the server: a system chip, not a bubble. */
    val backgroundResult: Boolean get() = role == Role.USER && kind == KIND_BACKGROUND_RESULT

    companion object {
        const val LOCAL_PREFIX = "local-"
        const val KIND_BACKGROUND_RESULT = "background_result"
        /** SPEC §915: the entry the server writes when a chat board starts (`event.board_id` = its task). */
        const val KIND_BOARD = "board"
    }
}

data class ConversationState(
    /** null = a new chat not yet sent. */
    val conversation: HistoryConversation? = null,
    /** New chat started inside a project. */
    val newChatProjectId: String? = null,
    /**
     * Custom agent picked for the new chat (SPEC §17); null = the plain
     * assistant; [AGENT_NONE] = the plain assistant picked explicitly in a
     * project that has a default agent.
     */
    val newChatAgentId: String? = null,
    /** Default agent of the new chat's project: picking the plain assistant then sends [AGENT_NONE]. */
    val newChatProjectAgentId: String? = null,
    /** Folders linked to the new chat before its first message (SPEC §21.11); sent when it is created. */
    val newChatFolders: List<io.github.enricof64.eri.shared.history.KnowledgeFolder> = emptyList(),
    val messages: List<UiMessage> = emptyList(),
    /** Older messages exist on the server (`before_seq` paging). */
    val hasMore: Boolean = false,
    val nextBeforeSeq: Int? = null,
    val loading: Boolean = false,
    val loadingOlder: Boolean = false,
    /** A turn (or a regeneration) is running. */
    val busy: Boolean = false,
    /** Turn id of the turn in flight, to cancel it. */
    val turnId: String? = null,
    /** Last `status` line of the server ("searching memories…"). */
    val status: String? = null,
    /**
     * The socket closed while the answer was being written (app in background,
     * network): the server keeps answering (SPEC §16.8) and the app is
     * reconnecting to it — shown as "ERI is still answering…", not as an error.
     */
    val reattaching: Boolean = false,
    /**
     * Turn whose connection could not be restored after a few tries: its bubble
     * shows the error with «Retry» ([ConversationReducer.retrying]). Cleared by
     * any reload of the conversation.
     */
    val lostTurnId: String? = null,
    /** Shown from the offline copy: nothing can be sent (unless the phone's model answers, [offlineRoute]). */
    val offlineCopy: Boolean = false,
    /**
     * The server is not reachable (SPEC §16.9): where turns go instead —
     * [ChatRoute.LOCAL] (the phone's model) or why they cannot. null = online.
     */
    val offlineRoute: ChatRoute? = null,
    /** «Sul telefono» is picked in the model selector: turns go to the phone's model, online or not. */
    val phonePick: Boolean = false,
    val error: String? = null,
    /** How full this chat's context is (SPEC §34.4): the composer's ring; null = unknown (hidden). */
    val context: ChatContext? = null,
    /** The divider «Conversazione condensata» goes right after this message (SPEC §34.3); null = none. */
    val condensedAfterId: String? = null,
    /** «Condensa ora» is running. */
    val condensing: Boolean = false,
    /** SPEC §153.2: the latest `status` came after the latest step (it says more than the step). */
    val statusFresh: Boolean = false,
    /** SPEC §153.2: when the running turn started (this phone's clock, ms); 0 = none. */
    val turnStartedAt: Long = 0,
) {
    /** Turns go to the phone's model: offline, or picked in the selector. */
    val local: Boolean get() = offlineRoute == ChatRoute.LOCAL || phonePick

    /** Turns can be sent here: a chat, not read-only, not the offline copy (unless answered locally). */
    val canSend: Boolean
        get() = (!offlineCopy || local) && conversation?.readOnly != true &&
            (conversation == null || conversation.effectiveCategory in CONTINUABLE)

    /** The agent of this conversation, or the one picked for the new chat. */
    val agentId: String?
        get() = if (conversation != null) conversation.agentId else newChatAgentId?.takeIf { it != AGENT_NONE }

    /** An assistant/API conversation whose turns can be moved into a real chat (SPEC §16.5). */
    val canPromote: Boolean
        get() = !offlineCopy && conversation != null && !conversation.readOnly &&
            conversation.effectiveCategory.let { it == ChatCategory.ASSISTANT || it == ChatCategory.API }

    companion object {
        /** Categories whose conversations continue here: chats, and chats imported from another tool. */
        val CONTINUABLE = setOf(ChatCategory.CHAT, ChatCategory.IMPORTED)

        /** `agent_id` meaning "the plain assistant, not the project's default agent". */
        const val AGENT_NONE = "none"
    }
}

/**
 * The conversation as a pure reducer over pages of the archive and the Assist
 * WebSocket messages (SPEC §1.3, §16): unit-tested without network or Android.
 */
object ConversationReducer {

    fun fromArchive(m: HistoryMessage): UiMessage = UiMessage(
        id = m.id,
        role = if (m.isUser) Role.USER else Role.ASSISTANT,
        text = m.content,
        parentId = m.parentId,
        siblings = m.siblings?.takeIf { it.size > 1 },
        tools = m.tools,
        attachments = m.attachments,
        model = m.model,
        createdAt = m.createdAt,
        kind = m.kind,
        artifacts = ConversationArtifacts.latestOnly(m.artifacts),
        citations = m.citations,
        ask = m.ask?.takeIf { it.questions.isNotEmpty() },
        steps = m.steps,
        offline = m.offline,
        deepResearch = m.isUser && m.mode == ClientMessage.Text.MODE_DEEP_RESEARCH,
        imageMode = m.isUser && m.mode == ClientMessage.Text.MODE_IMAGE,
        timers = m.timers,
        sources = m.sources,
        seq = m.seq,
        eventTitle = (m.event?.get("title") as? JsonPrimitive)?.contentOrNull?.trim()?.takeIf { it.isNotEmpty() },
        boardId = if (m.kind == UiMessage.KIND_BOARD) (m.event?.get("board_id") as? JsonPrimitive)?.contentOrNull?.takeIf { it.isNotBlank() } else null,
        totalMs = (m.timings?.get("total") as? JsonPrimitive)?.doubleOrNull,
        mailCard = m.mailCard?.takeIf { it.valid },
        secretCard = m.secretCard?.takeIf { it.valid && it.drawable },
        replyTo = m.replyTo?.takeIf { it.excerpt.isNotBlank() },
        senderName = if (m.isUser) ((m.sender as? kotlinx.serialization.json.JsonObject)?.get("name") as? JsonPrimitive)?.contentOrNull?.trim().orEmpty() else "",
        outcomes = if (m.kind == "approval_outcome") io.github.enricof64.eri.shared.model.ApprovalOutcomes.events(m.approvals, m.event)
            .mapIndexed { i, e -> io.github.enricof64.eri.shared.model.ApprovalOutcomes.row(e, "${m.id}-$i") } else emptyList(),
        outcomeApprovalIds = if (m.kind == "approval_outcome") io.github.enricof64.eri.shared.model.ApprovalOutcomes.events(m.approvals, m.event)
            .mapNotNull { (it["approval_id"] as? JsonPrimitive)?.contentOrNull } else emptyList(),
        approvalId = m.approvalId,
    )

    /** The newest seq shown (SPEC §153.1): `GET …/turn`'s `last_seq` above it = something new to show. */
    fun shownSeq(state: ConversationState): Int = state.messages.maxOfOrNull { it.seq } ?: 0

    /** A freshly loaded conversation: its active branch replaces whatever was shown. */
    fun loaded(state: ConversationState, page: ConversationPage, offline: Boolean = false): ConversationState {
        // The server's context (SPEC §34) wins; an older server sends none: keep what this chat knew.
        val sameChat = state.conversation?.id == page.conversation.id
        val pageContext = page.context
        val context = pageContext ?: state.context.takeIf { sameChat }
        val condensedAfter = if (pageContext != null) pageContext.uptoId else state.condensedAfterId.takeIf { sameChat }
        // Tool timings and paid costs of this session survive the reload (the archive keeps neither).
        val timings = state.messages.filter { it.toolTimings.isNotEmpty() }.associate { it.id to it.toolTimings }
        val paid = state.messages.mapNotNull { m -> m.paid?.let { m.id to it } }.toMap()
        return state.copy(
            conversation = page.conversation,
            newChatProjectId = null,
            messages = page.messages.uniqueById("loaded").map {
                fromArchive(it).let { u -> timings[u.id]?.let { t -> u.copy(toolTimings = t) } ?: u }
                    .let { u -> paid[u.id]?.let { p -> u.copy(paid = p) } ?: u }
            },
            hasMore = page.hasMore,
            nextBeforeSeq = page.nextBeforeSeq,
            loading = false,
            loadingOlder = false,
            offlineCopy = offline,
            lostTurnId = null,
            error = null,
            context = context,
            condensedAfterId = condensedAfter,
        )
    }

    /**
     * SPEC §153.1: the page reloaded while a turn streams here (the entry a
     * server turn answers, «[Lavoro in background finito]», just arrived): the
     * stored branch replaces the shown one, the bubbles of the running turn stay
     * at its end.
     */
    fun loadedKeepingLive(state: ConversationState, page: ConversationPage): ConversationState {
        val turn = state.turnId
        val live = if (state.busy && turn != null) state.messages.filter { it.turnId == turn && it.local } else emptyList()
        val next = loaded(state, page)
        val known = next.messages.mapTo(HashSet()) { it.id }
        return next.copy(messages = (next.messages + live.filter { it.id !in known }).uniqueKeys("loadedKeepingLive"))
    }

    /** An older page, put in front (duplicates dropped). */
    fun older(state: ConversationState, page: MessagePage): ConversationState {
        val known = state.messages.mapTo(HashSet()) { it.id }
        val add = page.messages.uniqueById("older").filter { it.id !in known }.map(::fromArchive)
        return state.copy(
            messages = (add + state.messages).uniqueKeys("older"),
            hasMore = page.hasMore,
            nextBeforeSeq = page.nextBeforeSeq,
            loadingOlder = false,
        )
    }

    /**
     * The user sends [text]. With [editOf] (a user message being edited) the
     * branch is cut before it: the new question replaces it and what followed.
     */
    fun userTurn(
        state: ConversationState,
        turnId: String,
        text: String,
        attachments: List<HistoryAttachment> = emptyList(),
        editOf: String? = null,
        deepResearch: Boolean = false,
        imageMode: Boolean = false,
        reasoning: Boolean = false,
        nowMs: Long = nowMs(),
        /** SPEC §350: the quote the bubble shows until the reload brings the stored one. */
        replyTo: io.github.enricof64.eri.shared.history.ReplyRef? = null,
    ): ConversationState {
        val base = if (editOf != null) {
            val i = state.messages.indexOfFirst { it.id == editOf }
            if (i >= 0) state.messages.take(i) else state.messages
        } else state.messages
        val parent = if (editOf != null) state.messages.firstOrNull { it.id == editOf }?.parentId else base.lastOrNull()?.id
        return state.copy(
            messages = base +
                UiMessage("${UiMessage.LOCAL_PREFIX}u-$turnId", Role.USER, text, parentId = parent, attachments = attachments, turnId = turnId,
                    deepResearch = deepResearch, imageMode = imageMode, replyTo = replyTo) +
                UiMessage("${UiMessage.LOCAL_PREFIX}a-$turnId", Role.ASSISTANT, "", streaming = true, turnId = turnId, reasoning = reasoning),
            busy = true,
            turnId = turnId,
            status = null,
            statusFresh = false,
            turnStartedAt = nowMs,
            lostTurnId = null,
            error = null,
        )
    }

    fun onServer(state: ConversationState, message: ServerMessage): ConversationState = when (message) {
        is ServerMessage.Status -> if (message.turnId == null || message.turnId == state.turnId) {
            state.copy(status = message.text, statusFresh = message.text.isNotBlank())
        } else state
        is ServerMessage.TextDelta -> state.updateTurn(message.turnId) { it.copy(text = it.text + message.delta) }
        is ServerMessage.TextDone -> state.updateTurn(message.turnId) { it.copy(text = message.text.ifEmpty { it.text }) }
        is ServerMessage.Step -> {
            val turn = message.turnId ?: state.turnId
            if (turn == null) state else state.updateTurn(turn) { m ->
                // An interim text leaves the bubble for the timeline (not when replayed on attach).
                val text = if (message.step.kind == ChatStep.TEXT && !message.replay) "" else m.text
                m.copy(steps = StepTimeline.apply(m.steps, message.step), text = text)
            }.copy(statusFresh = false)
        }
        is ServerMessage.ReasoningDelta -> {
            val turn = message.turnId ?: state.turnId
            if (turn == null) state else state.updateTurn(turn) { m ->
                m.copy(steps = StepTimeline.appendReasoning(m.steps, message.id, message.delta))
            }
        }
        is ServerMessage.TimerUpdated -> {
            val turn = message.turnId ?: state.turnId
            if (turn == null) state else state.updateTurn(turn) { it.copy(timers = ChatTimers.merge(it.timers, listOf(message.timer))) }
        }
        is ServerMessage.ArtifactStored -> {
            val turn = message.turnId ?: state.turnId
            if (turn == null) state else state.updateTurn(turn) { it.copy(artifacts = ConversationArtifacts.merge(it.artifacts, listOf(message.artifact))) }
        }
        is ServerMessage.Done -> state.updateTurn(message.turnId) { m ->
            m.copy(
                streaming = false,
                id = message.messageId ?: m.id,
                toolTimings = message.timings?.tools.orEmpty(),
                model = message.timings?.model ?: m.model,
                artifacts = ConversationArtifacts.merge(m.artifacts, message.artifacts),
                citations = message.citations.ifEmpty { m.citations },
                ask = message.ask?.takeIf { it.questions.isNotEmpty() } ?: m.ask,
                paid = message.timings?.paid ?: m.paid,
                timers = ChatTimers.merge(m.timers, message.timers),
                sources = message.sources.ifEmpty { m.sources },
                mailCard = message.mailCard?.takeIf { it.valid } ?: m.mailCard,
                secretCard = message.secretCard?.takeIf { it.valid && it.drawable } ?: m.secretCard,
            )
        }.let { s -> s.withoutStaleCopy(message.messageId, message.turnId) }
            .let { if (message.turnId == state.turnId) it.copy(busy = false, turnId = null, status = null, reattaching = false) else it }
            .let { s -> message.context?.takeIf { s.isThisChat(message.conversationId) }?.let { c -> s.copy(context = c) } ?: s }
        is ServerMessage.ContextCondensed -> condensedLive(state, message)
        // SPEC §76.5: a live Deep Research of the chat on screen streams like our own
        // turn (steps, status, report; «Stop» cancels it) when no turn of ours runs.
        // SPEC §153.1: so does the continuation the server starts after a background job or an approval.
        is ServerMessage.TurnStarted -> if (TurnStatus.isServerTurn(message.turnId) && !state.busy &&
            state.conversation?.id == message.conversationId
        ) {
            attached(state, TurnStatus(message.conversationId, TurnStatus.STREAMING, message.turnId))
        } else state
        // SPEC §217: a restarting server (or the 1012 close the transport turns into the same message)
        // is not a failure of the turn: it stays on screen as «reconnecting» and the client reattaches
        is ServerMessage.Error -> if (WsProtocol.isRestart(message.code)) {
            detached(state)
        } else if (message.turnId == null || message.turnId == state.turnId) {
            fail(state, message.turnId, message.message.ifBlank { message.code })
        } else state
        else -> state
    }

    /** A turn failed (server error, network): its bubble shows why, sending is possible again. */
    fun fail(state: ConversationState, turnId: String?, reason: String): ConversationState {
        val target = turnId ?: state.turnId
        val updated = if (target != null) {
            state.updateTurn(target) { m -> m.copy(text = m.text.ifBlank { reason }, streaming = false, isError = m.text.isBlank()) }
        } else {
            state.copy(messages = state.messages.map { m ->
                if (m.streaming) m.copy(text = m.text.ifBlank { reason }, streaming = false, isError = m.text.isBlank()) else m
            })
        }
        return updated.copy(busy = false, turnId = null, status = null, reattaching = false)
    }

    /** A bubble still drawn as running while no turn of this chat is tracked (busy off, or a REST turn without id). */
    fun stale(state: ConversationState): Boolean =
        (!state.busy || state.turnId == null) && state.messages.any { it.streaming }

    /** What the composer shows: a running turn (busy, or any bubble still drawn as running) gets «Stop». */
    fun running(state: ConversationState): Boolean = state.busy || state.messages.any { it.streaming }

    /** The socket closed mid-turn: the turn goes on on the server, the app re-attaches (SPEC §16.8). */
    fun detached(state: ConversationState): ConversationState =
        if (state.busy && state.turnId != null) state.copy(reattaching = true, status = null) else state

    /**
     * A turn still running on the server (`turn_state` / `GET …/turn` with
     * `streaming`): its bubbles show what was written so far and the stream of
     * [TurnStatus.turnId] continues. Bubbles are added when the conversation
     * was opened from scratch (deep link, app restarted).
     */
    fun attached(state: ConversationState, st: TurnStatus, stillReconnecting: Boolean = false,
                 nowMs: Long = nowMs()): ConversationState {
        val turn = st.turnId ?: return state
        var messages = state.messages
        // our own turn under another id (should not happen): adopt the server's
        val ours = state.turnId
        if (ours != null && ours != turn) {
            messages = messages.map { if (it.turnId == ours) it.copy(turnId = turn) else it }
        }
        // a turn the server started answers an entry already in the history (SPEC §153.1): no bubble for it
        if (!st.serverTurn && messages.none { it.turnId == turn && it.role == Role.USER } && st.userText.isNotBlank()) {
            messages = messages + UiMessage("${UiMessage.LOCAL_PREFIX}u-$turn", Role.USER, st.userText, turnId = turn)
        }
        messages = if (messages.none { it.turnId == turn && it.role == Role.ASSISTANT }) {
            messages + UiMessage("${UiMessage.LOCAL_PREFIX}a-$turn", Role.ASSISTANT, st.text, streaming = true, turnId = turn)
        } else {
            messages.map {
                if (it.turnId == turn && it.role == Role.ASSISTANT) {
                    it.copy(text = if (st.text.length >= it.text.length) st.text else it.text, streaming = true, isError = false)
                } else it
            }
        }
        return state.copy(
            // adopting the server's turn id may make two bubbles of one turn
            messages = messages.uniqueKeys("attached"),
            busy = true,
            turnId = turn,
            status = st.statusText.ifBlank { null },
            statusFresh = st.statusText.isNotBlank(),
            turnStartedAt = when {
                st.ageMs > 0 -> nowMs - st.ageMs
                state.turnId == turn && state.turnStartedAt > 0 -> state.turnStartedAt
                else -> nowMs
            },
            reattaching = stillReconnecting,
            lostTurnId = null,
            error = null,
        )
    }

    /**
     * Reconnecting to the turn in flight failed several times while the app was
     * in the foreground and online: the bubble says so and offers «Retry»
     * ([retrying]). The turn id is kept so that retry can re-attach to it.
     */
    fun connectionLost(state: ConversationState, reason: String): ConversationState {
        val turn = state.turnId ?: return state.copy(reattaching = false)
        return fail(state, turn, reason)
            .updateTurn(turn) { it.copy(connectionLost = true) }
            .copy(lostTurnId = turn)
    }

    /** «Retry» on a lost connection: the turn is shown as running again while the app re-attaches. */
    fun retrying(state: ConversationState): ConversationState {
        val turn = state.lostTurnId ?: return state
        return state.updateTurn(turn) { m ->
            m.copy(text = if (m.isError) "" else m.text, isError = false, streaming = true, connectionLost = false)
        }.copy(busy = true, turnId = turn, status = null, reattaching = true, lostTurnId = null)
    }

    /**
     * A message the server never stored is sent again (SPEC §16.8.1): its
     * bubbles come back at the end of the reloaded branch (or stay, if still
     * shown) and the answer is written again from scratch.
     */
    fun resending(state: ConversationState, turnId: String, text: String): ConversationState {
        val base = if (state.messages.any { it.turnId == turnId && it.role == Role.USER }) state else userTurn(state, turnId, text)
        val messages = if (base.messages.any { it.turnId == turnId && it.role == Role.ASSISTANT }) {
            base.messages.map {
                if (it.turnId == turnId && it.role == Role.ASSISTANT) {
                    it.copy(text = "", streaming = true, isError = false, connectionLost = false)
                } else it
            }
        } else {
            base.messages + UiMessage("${UiMessage.LOCAL_PREFIX}a-$turnId", Role.ASSISTANT, "", streaming = true, turnId = turnId)
        }
        return base.copy(messages = messages, busy = true, turnId = turnId, status = null, reattaching = false,
            lostTurnId = null, error = null)
    }

    /** The socket closed: a turn in flight failed with [reason]; otherwise nothing changes. */
    fun disconnected(state: ConversationState, reason: String): ConversationState =
        if (state.busy && state.turnId != null) fail(state, state.turnId, reason) else state

    /** "Regenerate": the answer being replaced shows a placeholder until the page reloads. */
    fun regenerating(state: ConversationState, assistantId: String): ConversationState = state.copy(
        messages = state.messages.map { if (it.id == assistantId) it.copy(text = "", streaming = true, isError = false, toolTimings = emptyList(), steps = emptyList(), sources = emptyList()) else it },
        busy = true,
        error = null,
    )

    /** Parent to send with an edited user message: its own parent, or `root` for the first question. */
    fun editParent(message: UiMessage): String = message.parentId ?: ROOT

    /** The in-chat voice mode: the whole answer so far of a spoken turn (the session gives text, not deltas). */
    fun voiceAnswer(state: ConversationState, turnId: String, text: String): ConversationState =
        state.updateTurn(turnId) { it.copy(text = text) }

    /** A timer changed (e.g. «Annulla»): every message showing it gets the new state. */
    fun timerChanged(state: ConversationState, timer: ChatTimer): ConversationState =
        state.copy(messages = state.messages.map { m ->
            if (m.timers.any { it.id == timer.id }) m.copy(timers = ChatTimers.merge(m.timers, listOf(timer))) else m
        })

    /**
     * `context_condensed` (SPEC §34.2): the divider goes before the question of
     * the turn that condensed, i.e. after the message just above it. The reload
     * after the turn replaces it with the server's `upto_id` (one divider only).
     */
    fun condensedLive(state: ConversationState, event: ServerMessage.ContextCondensed): ConversationState {
        if (!state.isThisChat(event.conversationId)) return state
        val turn = event.turnId ?: state.turnId ?: return state
        val i = state.messages.indexOfFirst { it.turnId == turn }
        val anchor = when {
            i > 0 -> state.messages[i - 1].id
            i < 0 -> state.messages.lastOrNull()?.id
            else -> null
        } ?: return state
        return state.copy(condensedAfterId = anchor)
    }

    /** «Condensa ora» answered: the ring and the divider follow the server. */
    fun condensedNow(state: ConversationState, result: CondenseResult): ConversationState = state.copy(
        context = result.context ?: state.context,
        condensedAfterId = result.context?.uptoId ?: state.messages.lastOrNull { !it.local }?.id ?: state.condensedAfterId,
        condensing = false,
    )

    const val ROOT = "root"

    /** Turn ids of the server-run Deep Research (SPEC §76.5). */
    const val RESEARCH_TURN_PREFIX = "research-"

    /** An event of [conversationId] (null = unsaid) belongs to the chat on screen. */
    private fun ConversationState.isThisChat(conversationId: String?): Boolean =
        conversationId == null || conversation == null || conversation.id == conversationId

    /**
     * `done` gave the live bubble of [turnId] its stored id: a copy of that
     * message already shown from the archive (a reload raced the end of the
     * turn) is the same message, so it goes (upsert, not a second bubble).
     */
    private fun ConversationState.withoutStaleCopy(messageId: String?, turnId: String): ConversationState {
        if (messageId == null || messages.none { it.id == messageId && it.turnId != turnId }) return this
        return copy(messages = messages.filterNot { it.id == messageId && it.turnId != turnId })
    }

    /** A page of the archive lists each message once (the newest copy wins). */
    private fun List<HistoryMessage>.uniqueById(where: String): List<HistoryMessage> =
        UniqueKeys.unique(this, "conversation.$where") { it.id }

    /** One bubble per list key ([UiMessage.listKey]): a repeated key would crash the LazyColumn. */
    private fun List<UiMessage>.uniqueKeys(where: String): List<UiMessage> =
        UniqueKeys.unique(this, "conversation.$where", UiMessage::listKey)

    private fun ConversationState.updateTurn(turnId: String, change: (UiMessage) -> UiMessage): ConversationState =
        copy(messages = messages.map { if (it.turnId == turnId && it.role == Role.ASSISTANT) change(it) else it })
}

/** Artifact refs on a message: one card per artifact, showing its newest version. */
object ConversationArtifacts {
    /** Adds [incoming] to [current]: a newer version of a known artifact replaces it in place, new ones are appended. */
    fun merge(current: List<ArtifactRef>, incoming: List<ArtifactRef>): List<ArtifactRef> {
        val out = current.toMutableList()
        for (r in incoming) {
            val i = out.indexOfFirst { it.id == r.id }
            when {
                i < 0 -> out += r
                r.version >= out[i].version -> out[i] = r.copy(conversationId = r.conversationId ?: out[i].conversationId)
            }
        }
        return out
    }

    /** An answer that updated the same artifact twice lists both versions: keep the newest, in first-seen order. */
    fun latestOnly(refs: List<ArtifactRef>): List<ArtifactRef> = merge(emptyList(), refs)
}
