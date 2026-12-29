// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.Transient
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject

// Conversation history API v1 (`/v1/history/*`, SPEC §16). Every field the
// server may omit has a default: older servers (before categories and shared
// accounts, §16.5/§16.6) still decode, and newer fields are ignored.

/**
 * Where a conversation comes from (SPEC §16.5). The chat app shows [CHAT] by
 * default; the other tabs are read from the same archive.
 */
enum class ChatCategory(val wire: String) {
    CHAT("chat"),
    ASSISTANT("assistant"),
    WHATSAPP("whatsapp"),
    SECRETARY("secretary"),
    API("api"),

    /** Imported from another chat tool, e.g. Open WebUI (SPEC §17.5). */
    IMPORTED("imported"),

    /** ERI Code sessions (SPEC §25): channel `code`, the coding agent's work. */
    CODE("code");

    companion object {
        fun fromWire(s: String?): ChatCategory? = entries.firstOrNull { it.wire == s?.trim()?.lowercase() }

        /**
         * The category of a conversation from its channel, for servers that do
         * not send `category` yet (same rule as the server's migration 3).
         */
        fun fromChannel(channel: String?, secretary: Boolean = false): ChatCategory {
            val c = channel?.trim()?.lowercase().orEmpty()
            return when {
                secretary -> SECRETARY
                c == "whatsapp" -> WHATSAPP
                c == "api" -> API
                c == "code" -> CODE
                c in CHAT_CHANNELS -> CHAT
                else -> ASSISTANT
            }
        }

        private val CHAT_CHANNELS = setOf("app", "chat", "web", "import")
    }
}

/** Whose conversations to list (SPEC §16.6): mine, of a shared account I belong to, or both. */
enum class ConversationScope(val wire: String) { MINE("mine"), SHARED("shared"), ALL("all") }

@Serializable
data class HistoryInfo(
    @SerialName("api_version") val apiVersion: String? = null,
    @SerialName("retention_days") val retentionDays: Double? = null,
    @SerialName("auto_title") val autoTitle: Boolean? = null,
    /** SPEC §805: the server offers shared chat folders (`SHARED_FOLDERS`). */
    @SerialName("shared_folders") val sharedFolders: Boolean = false,
)

@Serializable
data class HistoryProject(
    val id: String,
    val name: String = "",
    val description: String = "",
    val instructions: String = "",
    val icon: String? = null,
    /** `#rrggbb` or null. */
    val color: String? = null,
    val kind: String = "user",
    val system: Boolean = false,
    val archived: Boolean = false,
    @SerialName("conversation_count") val conversationCount: Int? = null,
    val owner: String? = null,
    /** Belongs to a shared account the caller is a member of (§16.6). */
    val shared: Boolean = false,
    @SerialName("updated_at") val updatedAt: Double? = null,
    /** Linked folders (SPEC §21); empty on servers that predate them. */
    @SerialName("knowledge_folders") val knowledgeFolders: List<KnowledgeFolder> = emptyList(),
    /** Agent new chats of this project start with (SPEC §17); null = the plain assistant. */
    @SerialName("default_agent_id") val defaultAgentId: String? = null,
    /** Work space of the folder (SPEC §54.3); absent on personal folders. */
    @SerialName("space_id") val spaceId: String? = null,
    /** The first-class project this chat folder belongs to (SPEC §54.3). */
    @SerialName("brain_project_id") val brainProjectId: String? = null,
    /** Lists of every space (SPEC §78): the work space of the folder; absent on personal ones. */
    val space: SpaceRef? = null,
    /** SPEC §98: the chat folder of an ERI Work project — name, colour, archive and folders are the project's (read-only here). */
    val managed: Boolean = false,
    /** The caller's own pin (per user); absent on servers that predate it. */
    val pinned: Boolean = false,
    /** What the project's links add to the base (null = the server did not say: show everything). */
    val capabilities: ProjectCapabilities? = null,
)

/**
 * What a project can do beyond the BASE (chats, instructions, memory, files and wiki pages, sharing and members:
 * always present). The server derives these ONLY from the project's links (`project_capabilities`, one definition for
 * every client): a linked code base adds code, architecture and maps; a code base or a tracker adds tickets and the board.
 * Clients read the flags and never re-derive them. Null in a model = unknown (old server): offer everything.
 */
@Serializable
data class ProjectCapabilities(
    val code: Boolean = false,
    val architecture: Boolean = false,
    val maps: Boolean = false,
    val tickets: Boolean = false,
    val board: Boolean = false,
) {
    /** The ERI Work entry of a chat project page: only when there is something Work adds (a code base or a tracker). */
    val anyWork: Boolean get() = code || tickets
}

/** True when a capability is on, or unknown (null = an old server: nothing is hidden). */
fun ProjectCapabilities?.allows(pick: (ProjectCapabilities) -> Boolean): Boolean = this == null || pick(this)

/** The space (null = Personal) and project a moved chat came from. */
@Serializable
data class ConversationOrigin(
    @SerialName("space_id") val spaceId: String? = null,
    @SerialName("project_id") val projectId: String? = null,
)

/** A work space as the cross-space lists name it (SPEC §78). */
@Serializable
data class SpaceRef(val id: String, val name: String = "")

@Serializable
data class HistoryProjectList(val results: List<HistoryProject> = emptyList())

@Serializable
data class ProjectCreate(
    val name: String,
    val description: String? = null,
    val instructions: String? = null,
    val icon: String? = null,
    val color: String? = null,
    /** A shared account the user belongs to; null = the user. */
    val owner: String? = null,
    /** Linked folders (SPEC §21); null = not sent. */
    @SerialName("knowledge_folders") val knowledgeFolders: List<KnowledgeFolder>? = null,
    @SerialName("default_agent_id") val defaultAgentId: String? = null,
    /** In a work space every chat folder is a project's (SPEC §54.3); null = not sent. */
    @SerialName("brain_project_id") val brainProjectId: String? = null,
)

@Serializable
data class ProjectPatch(
    val name: String? = null,
    val description: String? = null,
    val instructions: String? = null,
    val icon: String? = null,
    val color: String? = null,
    val archived: Boolean? = null,
    /** The caller's own pin; null = unchanged. */
    val pinned: Boolean? = null,
    /** Linked folders (SPEC §21); null = unchanged, empty = unlink all. */
    @SerialName("knowledge_folders") val knowledgeFolders: List<KnowledgeFolder>? = null,
    /** null = unchanged, `""` = no default agent, else the agent id. */
    @SerialName("default_agent_id") val defaultAgentId: String? = null,
)

/** A search hit inside a conversation (`q=`): `snippet` is escaped HTML with `<mark>` around matches. */
@Serializable
data class ConversationMatch(
    @SerialName("message_id") val messageId: String? = null,
    val snippet: String? = null,
    val title: Boolean = false,
)

@Serializable
data class HistoryConversation(
    val id: String,
    val title: String = "",
    @SerialName("title_source") val titleSource: String? = null,
    @SerialName("project_id") val projectId: String? = null,
    val channel: String = "app",
    /** Missing on servers before §16.5: use [effectiveCategory]. */
    val category: String? = null,
    val pinned: Boolean = false,
    val archived: Boolean = false,
    @SerialName("read_only") val readOnly: Boolean = false,
    val model: String? = null,
    val summary: String = "",
    @SerialName("message_count") val messageCount: Int = 0,
    val preview: String = "",
    @SerialName("current_message_id") val currentMessageId: String? = null,
    @SerialName("created_at") val createdAt: Double = 0.0,
    @SerialName("updated_at") val updatedAt: Double = 0.0,
    /** SPEC §16.10: when the person last looked at it on ANY of their devices (server cursor); null = none, or an older server. */
    @SerialName("seen_at") val seenAt: Double? = null,
    @SerialName("deep_link") val deepLink: String? = null,
    val owner: String? = null,
    val shared: Boolean = false,
    /** One conversation per day of quick requests (§16.2). */
    val daily: Boolean = false,
    val match: ConversationMatch? = null,
    /** Secretary conversations: who wrote (name, id, chat), kept raw. */
    val contact: JsonElement? = null,
    /** Custom agent the conversation is bound to (SPEC §17); null = plain assistant. */
    @SerialName("agent_id") val agentId: String? = null,
    /** A turn of it is running on the server right now (SPEC §16.8). */
    val running: Boolean = false,
    /** Folders linked to this conversation only (SPEC §21.11); its project's come on top. */
    @SerialName("knowledge_folders") val knowledgeFolders: List<KnowledgeFolder> = emptyList(),
    /** ERI Code conversations: the session and project behind it (SPEC §16.5, §25). */
    val code: CodeLink? = null,
    // SPEC §54.2: only on work-space chats (personal rows never carry them)
    @SerialName("space_id") val spaceId: String? = null,
    /** The person who started it (the owner is the work scope). */
    val author: String? = null,
    /** `project` (shared with the project) | `private` (its author only). */
    val visibility: String? = null,
    /** A work chat filed in no project: the list shows a hint to file it. */
    @SerialName("needs_project") val needsProject: Boolean = false,
    @SerialName("can_manage") val canManage: Boolean? = null,
    /** The label of «Recenti»: the project's chat folder. */
    val project: ConversationProjectLabel? = null,
    /** Lists of every space (SPEC §78): the chat's work space, for its chip; absent on personal rows. */
    val space: SpaceRef? = null,
    /** Where the chat lived before it was moved to another space (the way back: «No project» returns it there); absent otherwise. */
    val origin: ConversationOrigin? = null,
    /**
     * SPEC §78.4: at least one turn sent with `input: voice`, whatever channel the chat started on: a spoken chat
     * (the pill, the voice chat) AND a typed chat where a message was only dictated. It filters «Voce» in Recents,
     * but says nothing about who the chat is with: an agent chat keeps its agent icon and shows this as a marker
     * (SPEC §443, `RowLead`).
     */
    val voice: Boolean = false,
    /** SPEC §842: this chat's own Style stop (-2..2); null = none chosen. */
    val style: Int? = null,
    /** SPEC §842: the stop a turn uses: [style], else the project's default; null = the model's own (stop 0). */
    @SerialName("style_effective") val styleEffective: Int? = null,
) {
    val effectiveCategory: ChatCategory
        get() = ChatCategory.fromWire(category) ?: ChatCategory.fromChannel(channel, secretary = contact != null)
}

/** The project label of a work chat (SPEC §54.2). */
@Serializable
data class ConversationProjectLabel(
    val id: String,
    val name: String = "",
    @SerialName("brain_project_id") val brainProjectId: String? = null,
)

/** The ERI Code session of a `code` conversation. */
@Serializable
data class CodeLink(
    @SerialName("session_id") val sessionId: String? = null,
    /** The repo as the session was started: a slug, `owner/repo` or a folder path. */
    val path: String = "",
    val mode: String = "",
) {
    /** The repo's name for a list row: the last part of [path] ("…/acme-care/" -> "acme-care"); null = none. */
    val project: String?
        get() = path.trim().trimEnd('/', '\\').substringAfterLast('/').substringAfterLast('\\').ifBlank { null }
}

@Serializable
data class ConversationListPage(
    val results: List<HistoryConversation> = emptyList(),
    /** `updated_at` cursor for the next page (`before=`); null = no more. */
    @SerialName("next_before") val nextBefore: Double? = null,
)

@Serializable
data class CategoryCounts(
    val counts: Map<String, Int> = emptyMap(),
    @SerialName("last_updated_at") val lastUpdatedAt: Map<String, Double?> = emptyMap(),
) {
    fun count(c: ChatCategory): Int? = counts[c.wire]
}

/** A message with alternatives (regenerated answers, edited questions): ids in order and this one's index. */
@Serializable
data class MessageSiblings(val ids: List<String> = emptyList(), val index: Int = 0) {
    val size: Int get() = ids.size
    val previous: String? get() = ids.getOrNull(index - 1)
    val next: String? get() = ids.getOrNull(index + 1)
    /** "2/3", 1-based. */
    val label: String get() = "${index + 1}/${ids.size}"
}

@Serializable
data class HistoryAttachment(
    val id: String? = null,
    val name: String = "",
    val mime: String? = null,
    val size: Long? = null,
    val kind: String? = null,
    /** SPEC §313.1: false = the server keeps no copy (old chat, over the cap): the chip stays plain, nothing opens. */
    val available: Boolean = false,
    /** SPEC §313.1: `variant=thumb` exists (raster images only). */
    val thumb: Boolean = false,
    val width: Int? = null,
    val height: Int? = null,
    /**
     * SPEC §666: only on a message just sent from this device (never on the wire): the key under which the picked
     * picture's bytes are still held in memory, so the bubble can show it before the server copy exists.
     */
    @Transient val localKey: String? = null,
)

/** SPEC §313.1 `POST /v1/history/attachments/{id}/link`: [url] is a path to prefix with the server base; a capability, never log or store it. */
@Serializable
data class AttachmentLink(
    val url: String = "",
    @kotlinx.serialization.SerialName("expires_at") val expiresAt: Double? = null,
)

/**
 * SPEC §350.2 `reply_to`: [id] the quoted message (absent for a quote WhatsApp sent, [external] = true: display only),
 * [role] `user|assistant`, [name] the writer's name when stored (else ""), [excerpt] ≤ 200 chars.
 */
@Serializable
data class ReplyRef(
    val id: String? = null,
    val role: String = "user",
    val name: String = "",
    val excerpt: String = "",
    val external: Boolean = false,
)

@Serializable
data class HistoryMessage(
    val id: String,
    @SerialName("parent_id") val parentId: String? = null,
    val seq: Int = 0,
    /** `user` | `assistant`. */
    val role: String = "assistant",
    val content: String = "",
    @SerialName("created_at") val createdAt: Double = 0.0,
    val channel: String? = null,
    val model: String? = null,
    /** WhatsApp/secretary sender: an object on the server, kept raw. */
    val sender: JsonElement? = null,
    /** Names of the tools used in this answer. */
    val tools: List<String> = emptyList(),
    val timings: JsonObject? = null,
    /** `text` | `voice`. */
    val input: String = "text",
    /** `message` | `background_task` | … */
    val kind: String = "message",
    val attachments: List<HistoryAttachment> = emptyList(),
    val siblings: MessageSiblings? = null,
    /** Artifacts created or updated by this answer (SPEC §18), one ref per version. */
    val artifacts: List<ArtifactRef> = emptyList(),
    /** Project files this answer used (SPEC §21.4). */
    val citations: List<Citation> = emptyList(),
    /** Question card that ended this answer (SPEC §22, `ask_user`). */
    val ask: AskRequest? = null,
    /** On a user message: the structured answer to a question card. */
    @SerialName("ask_answer") val askAnswer: AskAnswer? = null,
    /** On a user message: sent with a composer mode, e.g. `deep_research` (SPEC §29.1). */
    val mode: String? = null,
    /** Step timeline of an answer (SPEC §23): reasoning, tool calls, interim text, loop warnings. */
    val steps: List<ChatStep> = emptyList(),
    /** Answered on the phone while the server was unreachable, synced later (SPEC §16.9). */
    val offline: Boolean = false,
    /** In-chat timers of this answer (SPEC §33), with their live state. */
    val timers: List<ChatTimer> = emptyList(),
    /** Numbered sources the answer cites with `[n]` (SPEC §37.1); old messages have none. */
    val sources: List<ChatSource> = emptyList(),
    /** SPEC §26.5 / §151: the event a server-written entry stands for (a job's `title`, an approval…). */
    val event: JsonObject? = null,
    /** SPEC §312.4: every outcome of a debounced batch settled together (`approval_outcome`); empty = see [event]. */
    val approvals: List<JsonObject> = emptyList(),
    /** SPEC §393: on a `mcp_approval` note, the approval whose result it repeats (its outcome card shows the same). */
    @SerialName("approval_id") val approvalId: String? = null,
    /** SPEC §263: the email card of this answer (id + nonce); its state lives on the server. */
    @SerialName("mail_card") val mailCard: io.github.enricof64.eri.shared.mail.MailCardRef? = null,
    /** SPEC §838: the secure setup card of this answer (id, nonce, kind); its state lives on the server. */
    @SerialName("secret_card") val secretCard: io.github.enricof64.eri.shared.secretcard.SecretCardWire? = null,
    /** SPEC §350.2: the earlier message this one answers (a snapshot: it renders even when the original is elsewhere). */
    @SerialName("reply_to") val replyTo: ReplyRef? = null,
) {
    val isUser: Boolean get() = role == "user"
}

@Serializable
data class MessagePage(
    val messages: List<HistoryMessage> = emptyList(),
    @SerialName("has_more") val hasMore: Boolean = false,
    @SerialName("next_before_seq") val nextBeforeSeq: Int? = null,
)

/** `GET /v1/history/conversations/{id}` and the branch switch: the conversation and a page of its active branch. */
@Serializable
data class ConversationPage(
    val conversation: HistoryConversation,
    val messages: List<HistoryMessage> = emptyList(),
    @SerialName("has_more") val hasMore: Boolean = false,
    @SerialName("next_before_seq") val nextBeforeSeq: Int? = null,
    /** Context usage of the conversation (SPEC §34.4): the ring when a chat is reopened. */
    val context: ChatContext? = null,
)

@Serializable
data class ConversationCreate(
    val title: String? = null,
    @SerialName("project_id") val projectId: String? = null,
    val model: String? = null,
    val owner: String? = null,
    /** Custom agent of the new conversation (SPEC §17). */
    @SerialName("agent_id") val agentId: String? = null,
    /** Folders linked to the new conversation (SPEC §21.11); null = none. */
    @SerialName("knowledge_folders") val knowledgeFolders: List<KnowledgeFolder>? = null,
    /** Work spaces only (SPEC §54.2): `project` (default in a project) | `private`; null = not sent. */
    val visibility: String? = null,
    /** SPEC §842: the Style stop (-2..2) the chat starts at; null = the project's default. */
    val style: Int? = null,
)

/**
 * `PATCH` body. [projectId] needs to be able to say "no project" (JSON null),
 * so the client builds the body by hand: see `HistoryApi.patchConversation`.
 */
data class ConversationPatch(
    val title: String? = null,
    val pinned: Boolean? = null,
    val archived: Boolean? = null,
    val model: String? = null,
    /** Set to move the conversation; [ProjectTarget.None] = out of any project. */
    val project: ProjectTarget? = null,
    /** Set to change the agent; [AgentTarget.None] = the plain assistant. */
    val agent: AgentTarget? = null,
    /** Folders of this conversation (SPEC §21.11); null = unchanged, empty = unlink all. */
    val knowledgeFolders: List<KnowledgeFolder>? = null,
    /** SPEC §842: the Style stop (-2..2) of this chat; null = unchanged. */
    val style: Int? = null,
)

sealed interface AgentTarget {
    data object None : AgentTarget
    data class Use(val agentId: String) : AgentTarget
}

sealed interface ProjectTarget {
    data object None : ProjectTarget
    data class Into(val projectId: String) : ProjectTarget
}

@Serializable
data class BranchRequest(@SerialName("message_id") val messageId: String)

@Serializable
data class RegenerateRequest(
    val model: String? = null,
    /** Whether reasoning was requested; null = not sent. */
    val thinking: Boolean? = null,
    /** The reasoning level selected; null = not sent. */
    @SerialName("reasoning_level") val reasoningLevel: String? = null,
)

@Serializable
data class RegenerateResponse(
    val conversation: HistoryConversation? = null,
    val message: HistoryMessage? = null,
    val text: String = "",
)

@Serializable
data class PromoteRequest(
    @SerialName("message_id") val messageId: String? = null,
    @SerialName("through_message_id") val throughMessageId: String? = null,
)

@Serializable
data class PromoteResponse(val conversation: HistoryConversation? = null)

/**
 * Lifecycle of the last turn of a conversation (SPEC §16.8): a chat turn keeps
 * running on the server when the app closes. `streaming` = still running (with
 * the text written so far: re-attach over the WebSocket with `attach`);
 * `done` / `error` = finished, reload the conversation; `none` = no turn known.
 * Same shape as the WebSocket `turn_state` and `GET /v1/history/conversations/{id}/turn`.
 */
@Serializable
data class TurnStatus(
    @SerialName("conversation_id") val conversationId: String? = null,
    val status: String = NONE,
    @SerialName("turn_id") val turnId: String? = null,
    val text: String = "",
    @SerialName("status_text") val statusText: String = "",
    @SerialName("user_text") val userText: String = "",
    val error: String? = null,
    /** SPEC §153.1: the newest message's seq: above what the chat shows = reload it. */
    @SerialName("last_seq") val lastSeq: Int = 0,
    /** SPEC §153.1: background work whose result is still to come in this chat (0 = stop polling). */
    @SerialName("bg_pending") val bgPending: Int = 0,
    /** SPEC §153.2: how long the streaming turn has run, in ms (no clock comparison). */
    @SerialName("age_ms") val ageMs: Long = 0,
) {
    val streaming: Boolean get() = status == STREAMING

    /** SPEC §153.1: a turn the SERVER started here (Deep Research, a job's or an approval's continuation). */
    val serverTurn: Boolean get() = isServerTurn(turnId)

    companion object {
        const val STREAMING = "streaming"
        const val NONE = "none"

        /** Turn ids the server gives the turns it starts in a chat (SPEC §76.5, §151, §26.5). */
        val SERVER_TURN_PREFIXES = listOf("research-", "job-", "approval-")

        fun isServerTurn(turnId: String?): Boolean = turnId != null && SERVER_TURN_PREFIXES.any { turnId.startsWith(it) }
    }
}

// ── Question cards (SPEC §22, the `ask_user` server tool) ───────────────────

@Serializable
data class AskOption(val label: String = "", val description: String? = null)

@Serializable
data class AskQuestion(
    val title: String = "",
    val question: String = "",
    val options: List<AskOption> = emptyList(),
    /** A free-text "Other" answer is allowed. */
    @SerialName("allow_other") val allowOther: Boolean = true,
    /** Several options can be picked. */
    val multi: Boolean = false,
)

/** The questions of a card, stored on the assistant message and sent in `done.ask`. */
@Serializable
data class AskRequest(val id: String = "", val questions: List<AskQuestion> = emptyList())

@Serializable
data class AskAnswerItem(val title: String = "", val selected: List<String> = emptyList(), val other: String = "")

/** The user's answer, sent with the next `text` as `ask_answer`. */
@Serializable
data class AskAnswer(
    @SerialName("ask_id") val askId: String,
    val answers: List<AskAnswerItem> = emptyList(),
    val cancelled: Boolean = false,
)

/**
 * One step of an answer (SPEC §23). [kind] is `reasoning` | `tool` | `text` |
 * `loop_detected` (ERI Code also: `task` | `auto_approved` | `shared_file`; ERI Chat `code_task`); a step with a known [id] replaces the earlier one (a tool
 * goes `running` → `ok`/`error`). Tool results are never sent, only [results] counts.
 */
@Serializable
data class ChatStep(
    val id: String = "",
    val kind: String = "",
    /** Tool name (`tool`). */
    val name: String? = null,
    /** Arguments summary (`tool`). */
    val args: String? = null,
    /** `running` | `ok` | `error`. */
    val status: String? = null,
    val ms: Double? = null,
    val results: Int? = null,
    val error: String? = null,
    /** Reasoning text (`reasoning`) or interim answer (`text`). */
    val text: String? = null,
    /** Repeated tool and how many times (`loop_detected`). */
    val tool: String? = null,
    val count: Int? = null,
    /** `compaction`: `manual` | `threshold` | `overflow`. */
    val reason: String? = null,
    /** `tool` (SPEC §153.2): the tool's own words about this call, e.g. «parte 2/3». */
    val detail: String? = null,
    /** `compaction`: context tokens before / estimated after. */
    val before: Long? = null,
    val after: Long? = null,
    /** `compaction` error: `compact.already` | `compact.empty` | `compact.aborted` | `compact.failed` | … */
    @SerialName("error_code") val errorCode: String? = null,
    /** `auto_approved`: a provably read-only command, «auto (sola lettura)» (SPEC §27.8). */
    val readonly: Boolean? = null,
    /** `permission_mode`: the mode the person switched to (SPEC §25.17); `model`: the reasoning option (SPEC §125). */
    val mode: String? = null,
    /** `consult_agent` tool step (SPEC §117): the agent ERI asked. */
    val agent: String? = null,
    /** `consult_agent` tool step (SPEC §117): that agent's own tool calls. */
    val sub: List<ChatStep> = emptyList(),
    /** `consult_agent` tool step: the specialist's own reasoning text (bounded, for the consult card's panel). */
    val think: String? = null,
    /** `consult_agent` tool step: when the specialist started (epoch ms), for the elapsed time while it runs. */
    val at: Long? = null,
    /** `consult_agent` tool step (SPEC §154.12): the question the specialist asked back; the card waits for the person's answer. */
    val waiting: String? = null,
    /** `consult_agent` tool step (SPEC §154.12): this consult continues an open specialist session. */
    val resumed: Boolean? = null,
    /** `consult_agent` tool step: the first lines of the specialist's finished answer, for the card's preview. */
    @SerialName("answer_head") val answerHead: String? = null,
    /** `consult_agent` tool step: why this agent was asked: `keyword` | `model_choice` | `user_picked` (absent when unknown). */
    val why: String? = null,
    /** `shared_file` (SPEC §137): the ERI Code session the file belongs to. */
    val session: String? = null,
    /** `shared_file` (SPEC §137): the shared file's id (12 hex chars). */
    @SerialName("file_id") val fileId: String? = null,
    /** `shared_file` (SPEC §137): its size in bytes. */
    val size: Long? = null,
    /** `shared_file` (SPEC §137): its media type (an APK: `application/vnd.android.package-archive`). */
    val mime: String? = null,
    /** `shared_file` (SPEC §137): the agent's one-line note. */
    val note: String? = null,
    /** `net_access` (SPEC §138): `on` (internet allowed for the session) | `off` (revoked); `code_task` (§144): its state. */
    val state: String? = null,
    /** `code_task` (SPEC §144): the PR of the session (https). */
    val url: String? = null,
    /** `code_task` (SPEC §144): the chat task's id (12 hex chars). */
    @SerialName("task_id") val taskId: String? = null,
    /** `code_task` (SPEC §144): the space of the project (`ws_…`); empty = personal. */
    val space: String? = null,
    /** `text` (SPEC §312.5): `interim` = written before a tool call, shown inline as text; absent = unknown. */
    val phase: String? = null,
    /** `text` (SPEC §312.5): the index among the turn's interim texts. */
    val seg: Int? = null,
    /** `tool` (SPEC §312.5b): a declared `progress_list` the tool streams, raw (parsed by `ProgressList`). */
    val display: JsonObject? = null,
) {
    companion object {
        const val REASONING = "reasoning"
        const val TOOL = "tool"
        const val TEXT = "text"
        const val LOOP = "loop_detected"
        /** ERI Code Plan/Task mode: one plan task (`name` = task id, `text`, `status`). */
        const val TASK = "task"
        /** ERI Code Auto mode: an approval granted without the phone (`name` = tool, `args`, `text` = reason). */
        const val AUTO_APPROVED = "auto_approved"
        /** The agent condensed its context (`reason`, `status`, `before`/`after` or `error`): a divider in the transcript. */
        const val COMPACTION = "compaction"
        /** ERI Code: the person switched the permission mode (`mode`). */
        const val PERMISSION_MODE = "permission_mode"
        /** ERI Code (SPEC §125): the person changed the model (`name` = new id, `text` = its label, `mode` = reasoning option). */
        const val MODEL = "model"
        /** ERI Code (SPEC §137): the agent shared a file (`name`, `size`, `mime`, `session`, `file_id`, `note`): a «Scarica» card. */
        const val SHARED_FILE = "shared_file"
        /** ERI Code (SPEC §138): internet allowed for the session after a private read (`state` on), or revoked (off). */
        const val NET_ACCESS = "net_access"
        /**
         * ERI Chat (SPEC §144): an ERI Code session started from the chat (`name` = project, `text` = task,
         * `mode`, `state`, `session`, `url` = its PR): a card under the answer.
         */
        const val CODE_TASK = "code_task"
    }
}

// ── offline turns (SPEC §16.9) ──────────────────────────────────────────────

/** One message answered on the phone, as it is stored on the server. */
@Serializable
data class OfflineMessage(
    /** Client-side id: a retried sync stores it once. */
    @SerialName("client_id") val clientId: String,
    /** `user` | `assistant`. */
    val role: String,
    val content: String,
    /** Seconds since the epoch (UTC). */
    @SerialName("created_at") val createdAt: Double? = null,
    val model: String? = null,
)

@Serializable
data class OfflineTurnsRequest(val messages: List<OfflineMessage>)

@Serializable
data class OfflineTurnsResponse(
    val conversation: HistoryConversation? = null,
    val added: Int = 0,
    val skipped: Int = 0,
)

/** Answer of `POST /v1/history/conversations/{id}/seen` (SPEC §16.10). */
@Serializable
data class SeenAck(@SerialName("seen_at") val seenAt: Double = 0.0)

/**
 * SPEC §16.10: «unread» = updated more than [SLACK] s after the latest of this device's mark and the server's cursor.
 * A brand-new device's [baseline] applies ONLY when the server has no cursor: a server value always wins over it.
 */
object SeenRule {
    const val SLACK = 1.0

    fun isUnread(updatedAt: Double, local: Double?, server: Double?, baseline: Double): Boolean {
        val last = if (server != null) maxOf(local ?: 0.0, server) else (local ?: baseline)
        return updatedAt > last + SLACK
    }
}
