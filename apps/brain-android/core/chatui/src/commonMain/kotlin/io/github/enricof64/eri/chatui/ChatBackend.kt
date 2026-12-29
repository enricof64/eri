// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationCreate
import io.github.enricof64.eri.shared.history.ConversationPatch
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.mail.MailCardApi
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.AssistTransport
import io.github.enricof64.eri.shared.net.ConversationQuery

/**
 * What the chat screen needs from the server: the list, one conversation, a new conversation and the
 * Assist socket. An interface so the controller is tested (and the iOS app run for screenshots) with a fake.
 */
interface ChatBackend {
    /** The person's chats, newest first. */
    suspend fun conversations(): List<HistoryConversation>

    /** The chats matching [query] (server-side search on the real backend; a plain title filter by default). */
    suspend fun search(query: String): List<HistoryConversation> =
        conversations().filter { it.title.contains(query, ignoreCase = true) || it.preview.contains(query, ignoreCase = true) }

    /** The newest page of a conversation's active branch. */
    suspend fun page(id: String): ConversationPage

    /** An empty chat to send the first message into. */
    suspend fun create(): HistoryConversation

    /** Opens the Assist WebSocket with [hello] (the chat sends `client = "chat"`). */
    suspend fun connect(hello: ClientMessage.Hello): AssistTransport

    /** Rename, pin or archive a conversation (`PATCH /v1/history/conversations/{id}`); returns the stored one. */
    suspend fun patch(id: String, patch: ConversationPatch): HistoryConversation = throw IllegalStateException("this backend cannot edit chats")
    /** SPEC §16.10: the person looked at [id] as of [ts] (the server keeps one cursor for all their devices). */
    suspend fun markSeen(id: String, ts: Double) {}

    /** Deletes a conversation for good. */
    suspend fun delete(id: String): Unit = throw IllegalStateException("this backend cannot delete chats")

    /** A new answer to the last question as a sibling of the current one (`POST …/regenerate`); the caller reloads the page. */
    suspend fun regenerate(id: String): Unit = throw IllegalStateException("this backend cannot regenerate")

    /** «Needs you» (brain-assist SPEC §421): the person's one card; null = this backend or server does not offer it. */
    suspend fun needsYou(lang: String? = null): io.github.enricof64.eri.shared.needsyou.NeedsYou? = null

    /** The chat models the person may use (`GET /v1/models/registry?use=chat`); empty = no picker. */
    suspend fun chatModels(): io.github.enricof64.eri.shared.history.CodeModelList = io.github.enricof64.eri.shared.history.CodeModelList()

    /** SPEC §712: is «Generate image» offered to the person, and with which models (`GET /v1/app/image-models`); nothing = not offered. */
    suspend fun imageModels(): io.github.enricof64.eri.shared.history.ImageModelOffer = io.github.enricof64.eri.shared.history.ImageModelOffer()

    /** The person's chat defaults (default model, thinking, level) for a NEW chat; the defaults of an older server. */
    suspend fun chatPrefs(): io.github.enricof64.eri.shared.history.ChatPrefs = io.github.enricof64.eri.shared.history.ChatPrefs()

    /** The name the person gave their assistant (`/v1/me`); null = this backend (or an older server) has none, so Settings shows no field. */
    suspend fun assistantName(): io.github.enricof64.eri.shared.model.AssistantNameInfo? = null

    /** Saves the name (null = back to the default); returns what is stored now. 422 comes back as a [io.github.enricof64.eri.shared.net.BrainApiException]. */
    suspend fun setAssistantName(name: String?): io.github.enricof64.eri.shared.model.AssistantNameInfo? = null

    /** What the assistant used per day, model or agent (`GET /v1/usage`, SPEC §1007); null = this backend or server has no such page. */
    suspend fun usage(days: Int, group: String, scope: String): io.github.enricof64.eri.shared.history.UsageReport? = null

    /** What a conversation cost on paid models (`GET /v1/models/paid/usage?ref=`). */
    suspend fun paidUsage(conversationId: String): io.github.enricof64.eri.shared.history.PaidUsage = io.github.enricof64.eri.shared.history.PaidUsage()

    /** «Condense now» (`POST …/condense`): the older turns become a summary; the answer carries the new context. */
    suspend fun condense(id: String): io.github.enricof64.eri.shared.history.CondenseResult = throw IllegalStateException("this backend cannot condense")

    /** [regenerate] with the model and thinking the composer shows. */
    suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?) = regenerate(id)
    /** Dictation: the server's speech-to-text for a WAV (`POST /v1/app/transcribe`); [lang] null = the server's default. */
    suspend fun transcribe(wav: ByteArray, lang: String?): String = throw IllegalStateException("this backend cannot transcribe")

    /** The sub-folders of [path] (or a search by [query]) in [owner]'s Nextcloud or the server folders ([provider]), for «Link folder». */
    suspend fun folders(owner: String?, path: String?, query: String?, provider: String?): io.github.enricof64.eri.shared.history.FolderListing =
        throw IllegalStateException("this backend cannot browse folders")

    /** The email composer card's calls (SPEC §281); the real backend uses the active profile, never a work space. */
    suspend fun mailCards(): MailCardApi = throw IllegalStateException("this backend has no mail cards")

    /** The secure setup card calls (brain-assist SPEC §838); the real backend uses the active profile, never a work space. */
    suspend fun secretCards(): io.github.enricof64.eri.shared.secretcard.SecretCardApi = throw IllegalStateException("this backend has no secret cards")

    /** The list shows the All / Chat / Voice / Code filter row; false (the default) = the list is the chats only, as before. */
    val supportsFilters: Boolean get() = false

    /** The chats of one filter; a backend without filters ignores it. */
    suspend fun conversations(filter: ChatListFilter): List<HistoryConversation> = conversations()

    /** The search inside one filter; a backend without filters ignores it. */
    suspend fun search(query: String, filter: ChatListFilter): List<HistoryConversation> = search(query)

    /** The chats of [view] (the segment, whose chats, one extra category), narrowed by [q] when not blank; the plain view is the calls above. */
    suspend fun conversations(q: String?, view: ChatListView): List<HistoryConversation> =
        if (q.isNullOrBlank()) conversations(view.filter) else search(q, view.filter)

    /** Older messages of a conversation's active branch, before [beforeSeq] (`GET …/messages`); SPEC §390. */
    suspend fun older(id: String, beforeSeq: Int?): io.github.enricof64.eri.shared.history.MessagePage = throw IllegalStateException("this backend has no older pages")

    /** «Continue as a chat» on a read-only assistant chat (`POST …/promote`): the new conversation. */
    suspend fun promote(id: String, request: io.github.enricof64.eri.shared.history.PromoteRequest): HistoryConversation = throw IllegalStateException("this backend cannot promote")

    /** The agents the person can switch to inside a chat; empty = no picker. */
    suspend fun agents(): List<io.github.enricof64.eri.shared.history.ChatAgent> = panel?.agents().orEmpty()

    /** The server calls of the side panel's pages (projects, agents, scheduled, Studio); null = this backend has no panel. */
    val panel: io.github.enricof64.eri.chatui.panel.PanelBackend? get() = null

    /** The artifacts API of this profile (SPEC §18); null = this backend has none (ERI Brain's Chat tab, which keeps no artifact UI). */
    val artifacts: io.github.enricof64.eri.chatui.artifacts.ArtifactSource? get() = null

    /** In-chat approval cards (SPEC §26.3, §312): shown only when true (ERI Chat on iOS); ERI Brain's chat tab has its own approvals flow. */
    val supportsApprovals: Boolean get() = false

    /** The pending approval cards of a conversation (`GET /v1/history/conversations/{id}/approvals`), for a chat opened without events. */
    suspend fun pendingApprovals(conversationId: String): List<io.github.enricof64.eri.shared.model.ApprovalCard> = emptyList()

    /** «Approve» / «Deny» on one card (`POST /v1/app/approvals/{id}`); [remember] = «allow … for this session» (SPEC §157.3). */
    suspend fun decideApproval(id: String, decision: String, nonce: String, remember: Boolean = false): io.github.enricof64.eri.shared.model.ApprovalRequest =
        throw IllegalStateException("this backend cannot decide approvals")

    /** The picture of an approval card (ERI's browser, the element to click outlined; SPEC §157.3); null = none. */
    suspend fun approvalImage(id: String): ByteArray? = null

    /** A group decided in one call (`POST /v1/app/approvals/batch`, SPEC §312.2). */
    suspend fun decideBatch(request: io.github.enricof64.eri.shared.model.BatchRequest): io.github.enricof64.eri.shared.model.BatchResponse =
        throw IllegalStateException("this backend cannot decide approvals")

    /** Edit, reply and the «1/2» branch switcher under the messages (SPEC §381): ERI Chat on iOS; ERI Brain's Chat tab keeps its plain bubbles. */
    val supportsMessageActions: Boolean get() = false

    /** Makes the branch through [messageId] the active one (`POST …/branch`) and returns the new page. */
    suspend fun switchBranch(id: String, messageId: String): ConversationPage = throw IllegalStateException("this backend has no branches")

    /** The active branch of a chat as Markdown (`GET …/export?format=markdown`), to the share sheet. */
    suspend fun exportMarkdown(id: String): String = throw IllegalStateException("this backend cannot export chats")

    /** The person's «Not right» report on an answer and its diagnosis (`GET …/messages/{id}/feedback`); null = none yet. */
    suspend fun feedback(id: String, messageId: String): io.github.enricof64.eri.shared.history.ChatFeedback? = throw IllegalStateException("this backend has no feedback")

    /** «Not right» on an answer, with an optional note (`POST …/messages/{id}/feedback`): the server queues the diagnosis. */
    suspend fun sendFeedback(id: String, messageId: String, note: String): io.github.enricof64.eri.shared.history.ChatFeedback? = throw IllegalStateException("this backend has no feedback")

    /** SPEC §313: the absolute signed URL that opens stored attachment [id] (5 min); never log or keep it. */
    suspend fun attachmentUrl(id: String): String = throw IllegalStateException("this backend has no stored attachments")

    /** SPEC §313: the bytes of a stored attachment (thumb or original), authenticated. */
    suspend fun attachmentBytes(id: String, thumb: Boolean): ByteArray = throw IllegalStateException("this backend has no stored attachments")

    /** A second opinion from another API model, which joins the chat (`POST …/second-opinion`); the caller reloads the page. */
    suspend fun secondOpinion(id: String, model: String, question: String = ""): io.github.enricof64.eri.shared.history.SecondOpinionResult = throw IllegalStateException("this backend has no second opinion")

    /** A new conversation with a project and/or a custom agent (the first message of a project chat); defaults to a plain [create]. */
    suspend fun create(body: ConversationCreate): HistoryConversation = create()

    /**
     * ERI Chat's list menu offers «Archived», «Trash» and «Settings» (SPEC §74, §312): true on the real iOS Chat backend.
     * False (the default, ERI Brain's Chat tab) = none of the three, and no «Move to project» either.
     */
    val supportsLibrary: Boolean get() = false

    /** The archived chats (`GET /v1/history/conversations?archived=true`), newest first. */
    suspend fun archivedConversations(): List<HistoryConversation> = throw IllegalStateException("this backend has no archive")

    /** The trash (`GET /v1/history/trash`): chats deleted in the last days, before the daily purge. */
    suspend fun trash(): io.github.enricof64.eri.shared.history.ChatTrashPage = throw IllegalStateException("this backend has no trash")

    /** Puts a trashed chat back in the list. */
    suspend fun restoreFromTrash(id: String): HistoryConversation = throw IllegalStateException("this backend has no trash")

    /** Deletes one trashed chat for good. */
    suspend fun purgeFromTrash(id: String): Unit = throw IllegalStateException("this backend has no trash")

    /** Deletes every trashed chat for good. */
    suspend fun emptyTrash(): Unit = throw IllegalStateException("this backend has no trash")

    /**
     * Saves the person's chat defaults (`PUT /v1/app/chat/prefs`): only the fields set in [prefs] change, `""` clears a
     * string one. Never spending caps or model access: those are admin-only, on the web.
     */
    suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs): io.github.enricof64.eri.shared.history.ChatPrefs =
        throw IllegalStateException("this backend cannot save chat preferences")

    /** The projects a chat can be moved to (the side panel's list); empty = no «Move to project». */
    suspend fun projects(): List<io.github.enricof64.eri.shared.history.HistoryProject> = panel?.projects().orEmpty()

    /** Timer cards (SPEC §33) with «Cancel»: ERI Chat on iOS; ERI Brain's Chat tab draws none. */
    val supportsTimers: Boolean get() = false

    /** `POST /v1/timers/{id}/cancel` (or another [action]); the timer as the server has it now. */
    suspend fun timerAction(id: String, action: String): io.github.enricof64.eri.shared.history.ChatTimer = throw IllegalStateException("this backend has no timers")

    /** The cited Brain document opens in a sheet, with its original PDF when there is one (SPEC §153.3, §156, §400): ERI Chat on iOS. */
    val supportsSources: Boolean get() = false

    /** A cited Brain document: title and chunks (`GET /v1/app/document?doc_id=`). */
    suspend fun document(docId: String, userId: String?): io.github.enricof64.eri.shared.history.BrainDocument = throw IllegalStateException("this backend has no documents")

    /** The original file of a cited document, from the document's `file_url`. */
    suspend fun documentFile(fileUrl: String): ByteArray = throw IllegalStateException("this backend has no documents")

    /** The address of the web app of this profile, for «more settings on the web»; null = not known. */
    suspend fun webUrl(): String? = panel?.webUrl()

    /**
     * Work spaces (SPEC §404): the space of the open chat rides on its requests, the list shows every space, a work project
     * starts shared or private chats. Null (the default: ERI Brain's Chat tab, and iOS without a space store) = personal only, as before.
     */
    val spaces: io.github.enricof64.eri.chatui.spaces.ChatSpacesBackend? get() = null
}

/** The real backend: the active profile of [repository]. */
class RepositoryChatBackend(
    val repository: BrainRepository,
    /** Show the All / Chat / Voice / Code filter (ERI Chat on iOS); false = the chats only (ERI Brain's Chat tab). */
    private val filters: Boolean = false,
    /**
     * The chat's full set of actions without the rest of ERI Chat's chrome (SPEC §403): edit, branches, quote, «Not right», export,
     * approvals in the chat, archive and trash. ERI Brain's Chat tab turns it on; the filter row, the side panel and the artifacts
     * stay with [filters].
     */
    private val fullActions: Boolean = filters,
    /**
     * The «Needs you» card on top of the list. ERI Chat shows it; ERI Brain's Chat tab sits beside Today, which already shows it,
     * so Brain passes false even though it now has the rest of ERI Chat's chrome (SPEC 456).
     */
    private val needsYouCard: Boolean = filters,
) : ChatBackend {
    override val supportsFilters: Boolean get() = filters

    override suspend fun needsYou(lang: String?): io.github.enricof64.eri.shared.needsyou.NeedsYou? =
        if (needsYouCard) repository.needsYou().get(lang) else null

    override val panel: io.github.enricof64.eri.chatui.panel.PanelBackend? =
        if (filters) io.github.enricof64.eri.chatui.panel.RepositoryPanelBackend(repository) else null

    override val artifacts: io.github.enricof64.eri.chatui.artifacts.ArtifactSource? =
        if (filters) io.github.enricof64.eri.chatui.artifacts.ApiArtifactSource(repository) else null

    override suspend fun conversations(filter: ChatListFilter): List<HistoryConversation> =
        if (!filters) conversations() else repository.history().conversations(filter.query(null)).results

    override suspend fun search(query: String, filter: ChatListFilter): List<HistoryConversation> =
        if (!filters) search(query) else repository.history().conversations(filter.query(query)).results

    override suspend fun create(body: ConversationCreate): HistoryConversation = repository.history().createConversation(body)

    override suspend fun older(id: String, beforeSeq: Int?) = repository.history().messages(id, beforeSeq)

    override suspend fun promote(id: String, request: io.github.enricof64.eri.shared.history.PromoteRequest) =
        repository.history().promote(id, request).conversation ?: throw IllegalStateException("the server created no conversation")

    override val spaces: io.github.enricof64.eri.chatui.spaces.ChatSpacesBackend? =
        if (filters && repository.spaces != null) io.github.enricof64.eri.chatui.spaces.RepositorySpacesBackend(repository) else null

    /** The cross-space list (no space header) when the person has a work space; a search or a narrowed view stays in their own space. */
    override suspend fun conversations(q: String?, view: ChatListView): List<HistoryConversation> {
        val sp = spaces ?: return conversationsInOwnSpace(q, view)
        sp.enter(null)
        val query = view.query(q)
        val across = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.acrossSpaces(sp.workSpaces().isNotEmpty(), q, view)
        val rows = repository.history().conversations(if (across) query.copy(everywhere = true) else query).results
        return io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.visible(rows)
    }

    private suspend fun conversationsInOwnSpace(q: String?, view: ChatListView): List<HistoryConversation> =
        if (!filters || view.isPlain) super.conversations(q, view) else repository.history().conversations(view.query(q)).results

    override val supportsApprovals: Boolean get() = fullActions

    override val supportsMessageActions: Boolean get() = fullActions

    override val supportsTimers: Boolean get() = filters

    override val supportsSources: Boolean get() = filters

    override suspend fun document(docId: String, userId: String?) = repository.history().document(docId, userId)

    override suspend fun documentFile(fileUrl: String) = repository.history().documentFile(fileUrl)

    override suspend fun timerAction(id: String, action: String) = repository.history().timerAction(id, action)

    override suspend fun switchBranch(id: String, messageId: String) = repository.history().switchBranch(id, messageId)

    override suspend fun exportMarkdown(id: String) = repository.history().exportMarkdown(id)

    override suspend fun feedback(id: String, messageId: String) = repository.history().feedback(id, messageId).feedback

    override suspend fun sendFeedback(id: String, messageId: String, note: String) = repository.history().sendFeedback(id, messageId, note).feedback

    override suspend fun attachmentBytes(id: String, thumb: Boolean) = repository.history().attachmentBytes(id, thumb)

    override suspend fun attachmentUrl(id: String): String { val h = repository.history(); return h.baseUrl + h.attachmentLink(id).url }

    override suspend fun secondOpinion(id: String, model: String, question: String) = repository.history().secondOpinion(id, model, question)

    override suspend fun pendingApprovals(conversationId: String) = repository.history().pendingApprovals(conversationId)

    override suspend fun decideApproval(id: String, decision: String, nonce: String, remember: Boolean) = repository.sections().decideApproval(id, decision, nonce, remember)

    override suspend fun approvalImage(id: String): ByteArray? = repository.sections().approvalImage(id)

    override suspend fun decideBatch(request: io.github.enricof64.eri.shared.model.BatchRequest) = repository.sections().decideBatch(request)

    override suspend fun conversations(): List<HistoryConversation> =
        repository.history().conversations(ConversationQuery(categories = setOf(ChatCategory.CHAT), limit = 50)).results

    override suspend fun search(query: String): List<HistoryConversation> =
        repository.history().conversations(ConversationQuery(categories = setOf(ChatCategory.CHAT), q = query, limit = 50)).results

    override suspend fun page(id: String): ConversationPage = repository.history().conversation(id)

    override suspend fun create(): HistoryConversation = repository.history().createConversation(ConversationCreate())

    // SPEC §404: a chat of a work space connects in that space (`hello.space_id`); the Brain tab and a personal chat do not
    override suspend fun connect(hello: ClientMessage.Hello): AssistTransport = repository.assistSocket(inSpace = spaces != null).connect(hello)

    override suspend fun patch(id: String, patch: ConversationPatch): HistoryConversation = repository.history().patchConversation(id, patch)

    override suspend fun markSeen(id: String, ts: Double) { repository.history().markSeen(id, ts) }

    override suspend fun delete(id: String) { repository.history().deleteConversation(id) }

    override suspend fun regenerate(id: String) { repository.history().regenerate(id) }

    override suspend fun mailCards(): MailCardApi = repository.mailCards()

    override suspend fun secretCards(): io.github.enricof64.eri.shared.secretcard.SecretCardApi = repository.secretCards()

    override val supportsLibrary: Boolean get() = fullActions

    override suspend fun archivedConversations(): List<HistoryConversation> =
        repository.history().conversations(ConversationQuery(archived = true, limit = 100)).results

    // the settings page's «more on the web» link also exists without the side panel (ERI Brain's Chat tab)
    override suspend fun webUrl(): String? = panel?.webUrl() ?: repository.profiles.state.value.active?.serverUrl

    override suspend fun trash() = repository.history().trash()

    override suspend fun restoreFromTrash(id: String) = repository.history().restoreFromTrash(id)

    override suspend fun purgeFromTrash(id: String) = repository.history().purgeFromTrash(id)

    override suspend fun emptyTrash() = repository.history().emptyTrash()

    override suspend fun setChatPrefs(prefs: io.github.enricof64.eri.shared.history.ChatPrefs) = repository.history().setChatPrefs(prefs)

    override suspend fun chatModels() = repository.code().registry("chat")

    override suspend fun imageModels() = repository.code().imageModels()

    override suspend fun chatPrefs() = repository.history().chatPrefs()

    // the repository caches the name in the profile, so every screen (and the next start) follows at once
    override suspend fun assistantName(): io.github.enricof64.eri.shared.model.AssistantNameInfo? {
        val id = repository.profiles.state.value.active?.id ?: return null
        val me = repository.api().me()
        val name = repository.applyMe(id, me) ?: return null
        return io.github.enricof64.eri.shared.model.AssistantNameInfo(name, me.assistantNameSource)
    }

    override suspend fun setAssistantName(name: String?): io.github.enricof64.eri.shared.model.AssistantNameInfo? {
        val now = repository.setAssistantName(name) ?: return null
        return io.github.enricof64.eri.shared.model.AssistantNameInfo(now, repository.profiles.state.value.active?.assistantNameSource)
    }

    override suspend fun paidUsage(conversationId: String) = repository.code().paidUsage(conversationId)

    override suspend fun usage(days: Int, group: String, scope: String) = repository.code().usage(days, group, scope)

    override suspend fun condense(id: String) = repository.history().condense(id)

    override suspend fun regenerate(id: String, model: String?, thinking: Boolean?, reasoningLevel: String?) {
        repository.history().regenerate(id, model, thinking, reasoningLevel)
    }
    override suspend fun transcribe(wav: ByteArray, lang: String?): String = repository.transcribe().transcribe(wav, lang)

    override suspend fun folders(owner: String?, path: String?, query: String?, provider: String?) =
        repository.projectFolders().folders(owner, path, query, provider)
}

/**
 * The voice path of the chat: another module implements it (iOS voice mode). The composer shows the
 * microphone button only when a hook is given; [start] is called with the open conversation (null = a new chat).
 */
interface ChatVoiceHook {
    fun start(conversationId: String?)

    /**
     * [start] for the chat that is open (SPEC 725): [turnOptions] is read at every spoken turn (the chat's model and «Reason» choice), and
     * [onVoice] gets the running session's state and events, so the host can put its turns in the chat. A hook that does not know it ignores both.
     */
    fun start(
        conversationId: String?,
        turnOptions: (() -> io.github.enricof64.eri.shared.assist.voice.TurnOptions)?,
        onVoice: (
            state: kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceState>,
            events: kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>?,
        ) -> Unit,
    ) = start(conversationId)

    /**
     * The voice of a temporary chat (SPEC §713.8): the hook opens an `ephemeral` hello that takes up [sessionId], and does NOT start unless the
     * server confirms `ephemeral: true` ([io.github.enricof64.eri.chat.voice.connectTemporaryVoice]). A hook that does not know it does nothing.
     */
    fun startTemporary(
        sessionId: String,
        turnOptions: () -> io.github.enricof64.eri.shared.assist.voice.TurnOptions,
        onVoice: (
            state: kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceState>,
            events: kotlinx.coroutines.flow.Flow<io.github.enricof64.eri.shared.assist.voice.VoiceEvent>?,
        ) -> Unit,
    ) = Unit

    /**
     * Ends the voice conversation that is open, if any. The host calls it when it goes away (the profile was switched or signed
     * out), so one account's microphone and socket never carry on under another. A hook that has nothing to end ignores it.
     */
    fun end() = Unit
}
