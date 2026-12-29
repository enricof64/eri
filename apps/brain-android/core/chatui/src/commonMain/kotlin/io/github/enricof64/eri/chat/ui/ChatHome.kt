// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.chat.conversation.ensureBoard
import io.github.enricof64.eri.chat.conversation.startBoard
import io.github.enricof64.eri.chat.conversation.stopBoard
import io.github.enricof64.eri.chat.conversation.stopBoardCard
import io.github.enricof64.eri.ui.components.HideKeyboardWhenDrawerOpens
import io.github.enricof64.eri.chatui.artifacts.InlineCards
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.Surface
import androidx.compose.material3.VerticalDivider
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.graphics.luminance
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.DisposableEffect
import io.github.enricof64.eri.chatui.offline.pendingTailItems
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.artifacts.ArtifactLibraryViewModel
import io.github.enricof64.eri.shared.history.ArtifactRef
import io.github.enricof64.eri.chat.artifacts.ArtifactViewerActions
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerModel
import io.github.enricof64.eri.chat.agents.AgentsViewModel
import io.github.enricof64.eri.chat.automation.McpViewModel
import io.github.enricof64.eri.chat.automation.SchedulesViewModel
import io.github.enricof64.eri.chat.conversation.ConversationEvent
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.history.HistoryViewModel
import io.github.enricof64.eri.chat.projects.WorkProjectModel
import io.github.enricof64.eri.chat.projects.ProjectFoldersEvent
import io.github.enricof64.eri.chat.projects.ProjectFoldersState
import io.github.enricof64.eri.chat.projects.ProjectFoldersViewModel
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.history.hasNextcloud
import io.github.enricof64.eri.shared.history.FolderScope
import io.github.enricof64.eri.shared.history.chatFolders
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.chat.conversation.answerPhoneRequest

private enum class SettingsPage { SCHEDULES, PROJECTS, ARTIFACTS, CODE, ACCOUNT, AGENTS, STUDIO, TRASH, ROSTER, PROPOSALS, CREWS, SAFETY, NOW }

/** Whose folders the open picker edits (SPEC §21.7, §21.11). */
private sealed interface FolderPick {
    data class Project(val project: HistoryProject) : FolderPick
    data object Chat : FolderPick
}

private sealed interface Dialog {
    data class Rename(val conversation: HistoryConversation, val fromPane: Boolean) : Dialog
    data class Move(val conversation: HistoryConversation, val fromPane: Boolean) : Dialog
    data class Delete(val conversation: HistoryConversation, val fromPane: Boolean) : Dialog
    data class Project(val existing: HistoryProject?) : Dialog
    data class DeleteProject(val project: HistoryProject) : Dialog
    data object PushPrompt : Dialog
}

/** No queue: nothing waits (so the screen collects one flow either way). */
private val NoWaiting: StateFlow<List<io.github.enricof64.eri.chatui.offline.PendingMessage>> =
    kotlinx.coroutines.flow.MutableStateFlow(emptyList())

/**
 * The chat app: side panel (projects, categories, search…) and the open
 * conversation. Under 600 dp the panel is a drawer; from 600 dp (foldable inner
 * screen, tablets) the two panes sit side by side.
 *
 * An open artifact (SPEC §18.4) covers the screen on phones; on wide windows it
 * is a pane to the right of the conversation (the history panel then becomes a
 * drawer unless the window is very wide), and it opens by itself when a turn
 * stores one.
 */
@Composable
fun ChatHome(
    platform: ChatHomePlatform,
    history: HistoryViewModel,
    conversation: ConversationViewModel,
    artifacts: ArtifactViewerModel,
    agents: AgentsViewModel,
    appName: String,
    assistantName: String,
    sharedAccounts: List<String>,
    openRequests: StateFlow<String?>,
    onOpenRequestHandled: () -> Unit,
    mcp: McpViewModel? = null,
    schedules: SchedulesViewModel? = null,
    /** Project folders (SPEC §21); null = the feature is not offered. */
    projectFolders: ProjectFoldersViewModel? = null,
    /** The memories of a project, read and edited from its page; null = the Memory row is not offered. */
    projectMemory: ProjectMemorySource? = null,
    /** The «Wiki · N» row of a project page (SPEC §809.3); null = not offered. */
    projectHub: ProjectHubSource? = null,
    projectTasks: io.github.enricof64.eri.tasks.ui.ProjectTasksRemote? = null,
    /** Shared chat folders (SPEC §805): the host of the share sheet, the chip and the invitations; null = not offered. */
    projectSharing: ProjectSharing? = null,
    library: ArtifactLibraryViewModel? = null,
    /** The user, for the avatar of the side panel. */
    userName: String = "",
    /** The user's display name only (no id / profile label fallback): it greets in the empty chat; null = no name. */
    userDisplayName: String? = null,
    /** The family's shared server-reachability rule (SPEC §16.9); null = the platform's network state only. */
    reachability: io.github.enricof64.eri.shared.net.ServerReachability? = null,
    /** Text for a new chat's composer, from another app (`brain://chat` + EXTRA_TEXT, e.g. ERI Note). */
    draftRequests: StateFlow<String?>? = null,
    onDraftRequestHandled: () -> Unit = {},
    /** A new chat from the share sheet, a widget or a shortcut (agent, attachments, voice). */
    chatRequests: StateFlow<io.github.enricof64.eri.chat.share.ChatRequest?>? = null,
    onChatRequestHandled: () -> Unit = {},
    /** ERI Code (SPEC §25); null = not offered. */
    code: io.github.enricof64.eri.chat.code.CodeViewModel? = null,
    /** A Code session to open (`brain://code/<id>`, the end-of-run notification). */
    codeRequests: StateFlow<String?>? = null,
    onCodeRequestHandled: () -> Unit = {},
    /** SPEC §832: the Projects area asked for by a link (`brain://projects/invites`, an invitation notification); null = never. */
    projectsRequests: StateFlow<io.github.enricof64.eri.shared.nav.BrainRoute.Projects?>? = null,
    /** brain-assist SPEC §854: a link to the Crew page or to one run (the push of a human gate). */
    crewsRequests: StateFlow<io.github.enricof64.eri.shared.nav.BrainRoute.Crews?>? = null,
    onCrewsRequestHandled: () -> Unit = {},
    onProjectsRequestHandled: () -> Unit = {},
    /** The «Impostazioni» page (Account, Chat, Collegamenti…, see ChatSettingsPage); null = no entry. */
    /** [onOpenSafety] (null = the server has no Safety page) opens the Safety page: the profile has a row for it. */
    settingsPage: (@Composable (onClose: () -> Unit, onOpenSafety: (() -> Unit)?, modifier: Modifier) -> Unit)? = null,
    /** The Agent Studio (SPEC §17.7); null = not offered. */
    studio: io.github.enricof64.eri.chat.studio.StudioViewModel? = null,
    /** The person's spaces and the active one (SPEC §56); null or not [ChatSpaces.visible] = as before. */
    spaces: ChatSpaces? = null,
    /** The person using the app (`/v1/me` user id): «Non va» only on their own chats (SPEC §152). */
    personId: String? = null,
    /** The agent roster with live status and the agents' home chats (SPEC §425); null = not offered. */
    roster: io.github.enricof64.eri.chat.agents.RosterViewModel? = null,
    crews: io.github.enricof64.eri.chat.agents.CrewsViewModel? = null,
    safety: io.github.enricof64.eri.chat.agents.SafetyViewModel? = null,
    /** The «Serve a te» card above the list (SPEC §421); null = not offered. */
    needsYou: io.github.enricof64.eri.chat.agents.NeedsYouViewModel? = null,
    /** «Who is doing what» (the Agents hub's Now tab); null = the app does not offer it. */
    activity: io.github.enricof64.eri.chat.agents.ActivityViewModel? = null,
    /** The proposals of the agents waiting for the person (SPEC §423); null = not offered. */
    proposals: io.github.enricof64.eri.chatui.proposals.ProposalsSource? = null,
    /** The messages written without a connection, kept and sent when the server answers (SPEC §767, as on iOS); null = a message that cannot go is handed back. */
    queue: io.github.enricof64.eri.chatui.offline.ChatQueue? = null,
) {
    val host = currentCodeHost()
    val showToast = rememberToast()
    val hs by history.state.collectLifecycle()
    val moveScope = rememberCoroutineScope()
    val currentConversation by rememberUpdatedState(conversation)
    val currentSpaces by rememberUpdatedState(spaces)
    val moveFlow = remember(history) {
        io.github.enricof64.eri.chat.history.ProjectMoveFlow(
            moveScope,
            audience = { sid -> currentSpaces?.otherMembers?.invoke(sid) },
            perform = { cv, pid ->
                val sp = currentSpaces
                val own = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(cv)
                if (sp != null && sp.differs(own)) sp.onSelect(own)     // the request acts in the chat's space
                if (currentConversation.state.value.conversation?.id == cv.id) currentConversation.moveToProjectNow(pid)
                else history.moveNow(cv, pid)
            },
            projectName = { it?.name },
            onError = { history.reportError(it) },
            onMoved = { before, after ->
                val to = io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(after)
                if (to != io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(before) &&
                    currentConversation.state.value.conversation?.id == after.id) currentSpaces?.openIn?.invoke(to, after.id)
            },
        )
    }
    MoveConfirmDialog(moveFlow) { sid -> currentSpaces?.nameOf(sid) ?: "" }
    MovedSnackbar(moveFlow)
    // SPEC §713 (plan B3): a temporary chat is a view model of its own, shown by this same screen. `normal` is the person's chat
    // (the drawer and everything that opens, creates or switches chats act on it); `conversation` is what the pane shows.
    val normal = conversation
    val temporaryVm by normal.temporaryVm.collectLifecycle()
    @Suppress("NAME_SHADOWING") val conversation = temporaryVm ?: normal
    val cs by conversation.state.collectLifecycle()
    // SPEC §767: the queue's waiting messages: the open chat's under its messages, all of them over the list (never in a temporary chat)
    val waitingAll by (queue?.model?.pending ?: NoWaiting).collectLifecycle()
    val waitingHere = if (queue != null && temporaryVm == null) queue.pendingHere(waitingAll, cs) else emptyList()
    val queueErrs = io.github.enricof64.eri.chatui.rememberChatErrorTexts()
    DisposableEffect(queue, history) {
        queue?.refreshList = { history.refresh() }
        onDispose { queue?.refreshList = null }
    }
    val attachments by conversation.attachments.collectLifecycle()
    val attachmentLoads by conversation.attachmentLoads.collectLifecycle()
    val editing by conversation.editing.collectLifecycle()
    val replyDraft by conversation.replyTo.collectLifecycle()
    val replyHighlight by conversation.highlight.collectLifecycle()
    val draft by conversation.draft.collectLifecycle()
    val draftRequest = draftRequests?.collectLifecycle()?.value
    val reasoning by conversation.reasoning.collectLifecycle()
    val deepSearch by conversation.deepSearch.collectLifecycle()
    val imageMode by conversation.imageMode.collectLifecycle()
    val modelChoice by conversation.modelChoice.collectLifecycle()
    val inlineApprovals by conversation.approvals.collectLifecycle()
    val boardsUi by conversation.boards.collectLifecycle()
    val showThinking by conversation.showThinking.collectLifecycle()
    val animations by conversation.animations.collectLifecycle()
    val thinkingUi by conversation.thinkingUi.collectLifecycle()
    val sourcePreview by conversation.sourcePreview.collectLifecycle()
    val pdfView by conversation.pdfView.collectLifecycle()
    val ags by agents.state.collectLifecycle()
    val openRequest by openRequests.collectLifecycle()
    val viewer by artifacts.state.collectLifecycle()
    // updated by the layout below: whether an artifact can open next to the chat
    var wide by remember { mutableStateOf(false) }
    val wideNow by rememberUpdatedState(wide)
    val online = reachability?.onlineFlow?.collectLifecycle()?.value ?: platform.rememberOnline()
    val readAloud = platform.rememberReadAloud()
    val reading = readAloud?.playing?.collectLifecycle()?.value
    val drawer = rememberDrawerState(DrawerValue.Closed)
    HideKeyboardWhenDrawerOpens(drawer)
    // SPEC §78.5: focus mode, remembered per orientation (portrait and landscape of an open foldable)
    val focus = platform.rememberChatFocus()
    var focusOffered by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()
    var dialog by remember { mutableStateOf<Dialog?>(null) }
    fun endTemporary() { normal.closeTemporaryChat() }
    val normalCs by normal.state.collectLifecycle()
    var confirmEndTemporary by remember { mutableStateOf(false) }
    // what to do once the person confirms ending the temporary chat (open a new chat, ...); null = nothing more
    var afterEndTemporary by remember { mutableStateOf<(() -> Unit)?>(null) }
    val tempStatus = temporaryVm?.temporaryStatus?.collectLifecycle()?.value
    // a temporary chat with messages (and not already over) cannot be recovered: every way out asks first
    fun temporaryAtStake() = temporaryVm != null && cs.messages.isNotEmpty() && tempStatus?.over != true && tempStatus?.errorCode == null
    // with messages on screen, ending asks first: it disappears and cannot be recovered
    fun leaveTemporary() { if (temporaryAtStake()) confirmEndTemporary = true else endTemporary() }
    fun guardTemporary(proceed: () -> Unit) {
        if (temporaryAtStake()) { afterEndTemporary = proceed; confirmEndTemporary = true } else proceed()
    }
    // opening another chat, or picking an agent / project for a new one, leaves the temporary one: it asks first.
    // The first composition is not a change (nothing to ask then).
    val normalChatKey = Triple(normalCs.conversation?.id, normalCs.newChatProjectId, normalCs.newChatAgentId)
    var seenChatKey by remember { mutableStateOf(normalChatKey) }
    LaunchedEffect(normalChatKey) {
        if (normalChatKey != seenChatKey) {
            seenChatKey = normalChatKey
            if (temporaryVm != null) leaveTemporary()
        }
    }
    var settings by remember { mutableStateOf<SettingsPage?>(null) }
    // SPEC §425: the roster page, and the agent whose home page is open inside it
    var rosterAgent by remember { mutableStateOf<String?>(null) }
    val rs = roster?.state?.collectLifecycle()?.value
    // SPEC §423: the proposals page (all agents, or the one whose home page the person came from); Approve after the device unlock
    var proposalsAgent by remember { mutableStateOf<String?>(null) }
    val unlockSubtitle = stringResource(Res.string.approval_unlock_subtitle, assistantLabel())
    val gateFactory = rememberApprovalGateFactory()
    val proposalsModel = remember(proposals, gateFactory) {
        proposals?.let { io.github.enricof64.eri.chatui.proposals.ProposalsModel(it, scope, gateFactory(unlockSubtitle)) }
    }
    val needsYouCard = needsYou?.card?.collectLifecycle()?.value
    val activityState = activity?.state?.collectLifecycle()?.value
    LifecycleResumedEffect { needsYou?.refresh() }
    val sts = studio?.state?.collectLifecycle()?.value
    // An artifact picked on the Artifacts page: opened once its conversation is on screen.
    var pendingArtifact by remember { mutableStateOf<ArtifactRef?>(null) }
    // The project chosen in the project dialog's "Default agent" field (SPEC §17).
    var dialogAgent by remember { mutableStateOf<String?>(null) }
    val copiedText = stringResource(Res.string.copied)
    val attachmentGone = stringResource(Res.string.attachment_gone)
    val pfs = projectFolders?.state?.collectLifecycle()?.value
    val uriHandler = LocalUriHandler.current
    val savedFileText = stringResource(Res.string.pf_saved)
    var folderPick by remember { mutableStateOf<FolderPick?>(null) }
    val reindexStartedText = stringResource(Res.string.pf_reindex_started)
    // Push notifications: banner and first-time prompt (2026-10-25)
    val pushEnabled = platform.pushEnabled()
    val active = platform.activeProfile()
    LifecycleStartedEffect(Unit, onStart = { platform.pushRefresh() }, onStop = {})
    LaunchedEffect(active?.id) {
        val profileId = active?.id ?: return@LaunchedEffect
        if (platform.pushFirstTimePrompt(profileId)) dialog = Dialog.PushPrompt
    }

    fun toast(text: String) = showToast(text, false)
    // SPEC §832: invitations waiting for an answer count on the Projects tile; a tap on an invitation notification lands on them
    LaunchedEffect(projectSharing) { projectSharing?.start() }
    val invitationGoneText = stringResource(Res.string.shared_invitation_gone)
    val crewsRequest = crewsRequests?.collectLifecycle()?.value
    LaunchedEffect(crewsRequest) {
        val r = crewsRequest ?: return@LaunchedEffect
        if (crews != null) {
            if (r.crewId != null && r.job != null) crews.openRun(r.crewId!!, r.job!!) else crews.back()
            settings = SettingsPage.CREWS
        }
        onCrewsRequestHandled()
    }
    val projectsRequest = projectsRequests?.collectLifecycle()?.value
    LaunchedEffect(projectsRequest) {
        val r = projectsRequest ?: return@LaunchedEffect
        settings = SettingsPage.PROJECTS
        drawer.close()
        val folder = r.folderId
        val mine = folder != null && hs.projects.any { it.id == folder }
        if (mine && !r.invites) history.setProject(folder)
        else if (folder != null && !mine) {
            // not a member (yet): the invitation is on the list when it is still waiting; otherwise say so, no error
            if (projectSharing?.pendingFor(folder) != true) toast(invitationGoneText)
        }
        onProjectsRequestHandled()
    }
    // SPEC §98, 834: a work project's «Apri in ERI Brain» (Progetti; else the dashboard)
    val notLinkedText = stringResource(Res.string.work_project_not_linked)
    val brainMissingText = stringResource(Res.string.work_project_brain_missing)
    hs.convert?.let { c ->
        ConvertDialog(c, history::setConvertTarget, history::setConvertShare, history::confirmConvert, history::cancelConvert)
    }
    hs.merge?.let { m ->
        MergeDialog(m, history::setMergeTarget, history::setMergeShare, history::confirmMerge, history::cancelMerge)
    }

    // The in-chat voice mode (hands-free, like the Assist pill): one per conversation view model.
    val voiceChat = remember(conversation, platform) { platform.voiceChat(conversation) }
    val voiceUi by voiceChat.state.collectLifecycle()
    // the full-screen voice mode (redesign v1) opens with the voice chat; ▾ / «chat» go back to the chat (compact bar)
    var voiceExpanded by remember { mutableStateOf(false) }
    LaunchedEffect(voiceUi == null) { voiceExpanded = voiceUi != null }
    val voiceFailed = stringResource(Res.string.voice_chat_failed)
    DisposableEffect(voiceChat) { onDispose { voiceChat.end() } }
    // it ends when the screen is left (background, screen off) …
    LifecycleStartedEffect(voiceChat, onStart = {}, onStop = { voiceChat.end() })
    // … or when another chat is opened (not when the voice chat itself creates this one)
    var voiceChatId by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(cs.conversation?.id) {
        val id = cs.conversation?.id
        if (voiceChatId != null && id != voiceChatId) voiceChat.end()
        voiceChatId = id
    }
    // … or when there is no network for it
    LaunchedEffect(online) { if (!online) voiceChat.end() }

    // Another app hands over a text (ERI Note: «ask about this note»): a new chat with it in the composer.
    LaunchedEffect(draftRequest) {
        val text = draftRequest ?: return@LaunchedEffect
        normal.newChatWithDraft(text)
        drawer.close()
        onDraftRequestHandled()
    }
    // Share sheet, widget, shortcut: a new chat with an agent, attachments, maybe the voice mode.
    val chatRequest = chatRequests?.collectLifecycle()?.value
    val micDeniedText = stringResource(Res.string.mic_denied)
    val attachFailedText = stringResource(Res.string.chat_attach_failed)
    val withMic = platform.rememberWithMic(onDenied = { toast(micDeniedText) })
    // SPEC §165: a share always lands in the personal space; one try to move there first
    var shareMoveTried by remember { mutableStateOf(false) }
    LaunchedEffect(chatRequest, spaces?.active?.id, shareMoveTried) {
        val r = chatRequest ?: return@LaunchedEffect
        val inWork = r.share != null && spaces?.active != null
        if (inWork && !shareMoveTried) {
            spaces?.onSelect?.invoke(null)
            shareMoveTried = true
            return@LaunchedEffect
        }
        shareMoveTried = false
        onChatRequestHandled()
        settings = null
        // still in a work space (the move failed): nothing leaves without the person's tap
        val sendNow = r.send && !inWork
        if (r.conversationId != null && !inWork) conversation.continueWith(r.conversationId, r.text, r.attachments, sendNow, r.share)
        else normal.newChatWith(r.agentId, r.text, r.attachments, sendNow = sendNow, share = r.share)
        drawer.close()
        if (r.voice && online) withMic { voiceChat.start(scope) { e -> toast(voiceFailed.fill(e)) } }
    }
    // Code is owner only: the server says whether to show it (403 → hidden).
    val codeState = code?.state?.collectLifecycle()?.value
    LaunchedEffect(code) { code?.probe() }
    val codeOffered = code != null && codeState?.access != io.github.enricof64.eri.chat.code.CodeAccess.FORBIDDEN
    val codeRequest = codeRequests?.collectLifecycle()?.value
    LaunchedEffect(codeRequest) {
        val id = codeRequest ?: return@LaunchedEffect
        if (code != null) {
            if (id.startsWith(io.github.enricof64.eri.chat.NEW_SESSION_PREFIX)) {
                settings = SettingsPage.CODE
                code.newSessionFor(id.removePrefix(io.github.enricof64.eri.chat.NEW_SESSION_PREFIX))
            } else code.open(id)        // it opens in the chat's pane (below)
        }
        drawer.close()
        onCodeRequestHandled()
    }
    // SPEC §91: ONE conversation view. A Code conversation opens in the chat's own
    // pane whatever the entry point (Recenti, the Code section, a notification, a
    // deep link): the chat's messages and composer with Code's extras plugged in.
    val codeSid = io.github.enricof64.eri.chat.code.CodeChat.sessionOf(cs.conversation)
    // another chat, or a new one (not the moment a conversation is loading)
    val leftCode = cs.conversation?.let { codeSid == null } ?: !cs.loading
    var codeTried by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(codeSid, leftCode, code) {
        val vm = code ?: return@LaunchedEffect
        when {
            codeSid != null -> if (vm.state.value.open?.session?.id != codeSid && codeTried != codeSid) {
                codeTried = codeSid
                vm.open(codeSid)
            }
            leftCode -> { codeTried = null; vm.closeSession() }
        }
    }
    val openCode = codeState?.open
    val codeOpenPage = codeState?.page == io.github.enricof64.eri.chat.code.CodePage.SESSION
    // a session opened from the Code section or a notification: its conversation comes into the pane
    LaunchedEffect(codeOpenPage, openCode?.session?.id, openCode?.session?.conversationId) {
        val o = openCode ?: return@LaunchedEffect
        if (!codeOpenPage) return@LaunchedEffect
        if (settings == SettingsPage.CODE) settings = null
        codeTried = o.session.id
        val cid = o.session.conversationId
        if (cid != null && cs.conversation?.id != cid) normal.open(cid)
        drawer.close()
    }
    val showCode = code != null && codeOffered && (codeSid != null ||
        (openCode != null && codeOpenPage && (cs.conversation == null || openCode.session.conversationId == null)))
    val codeTexts = codeNoticeTexts()
    LaunchedEffect(code) { code?.notices?.collect { n -> toast(codeTexts(n)) } }
    var codeDelete by remember { mutableStateOf<HistoryConversation?>(null) }
    // SPEC §152: the answer whose «Non va» dialog is open
    var feedbackFor by remember { mutableStateOf<String?>(null) }
    // Deep link (brain://chat/<id>) or notification tap.
    LaunchedEffect(openRequest) {
        val id = openRequest ?: return@LaunchedEffect
        normal.open(id, refresh = true)
        drawer.close()
        onOpenRequestHandled()
    }
    LaunchedEffect(Unit) {
        conversation.events.collect { e ->
            when (e) {
                is ConversationEvent.Share -> platform.shareText(e.title, e.text)
                is ConversationEvent.Notice -> toast(e.text)
                // an OpenUI card is drawn inside its message: it does not open the viewer by itself
                is ConversationEvent.ArtifactStored ->
                    artifacts.onStored(e.artifact, autoOpen = wideNow && !InlineCards.isInline(e.artifact))
                is ConversationEvent.OpenUrl -> runCatching { uriHandler.openUri(e.url) }
            }
        }
    }
    LaunchedEffect(Unit) { history.notices.collect { toast(it) } }
    // a picked file the phone could not read (its chip shows the error and the X): say so once
    LaunchedEffect(conversation) { conversation.onAttachmentReadFailed = { toast(attachFailedText) } }
    LaunchedEffect(projectFolders) {
        projectFolders?.events?.collect { e ->
            when (e) {
                is ProjectFoldersEvent.Saved -> toast(savedFileText.fill(e.folder.trimEnd('/'), e.filename))
                ProjectFoldersEvent.ReindexStarted -> toast(reindexStartedText)
                is ProjectFoldersEvent.Failed -> toast(e.message)
            }
        }
    }
    // Opening the panel shows what changed meanwhile (new answers, unread dots).
    LaunchedEffect(drawer.isOpen) { if (drawer.isOpen) { history.refresh(); needsYou?.refresh() } }
    // Another conversation: the artifact of the previous one is closed.
    LaunchedEffect(cs.conversation?.id) {
        artifacts.conversationChanged(cs.conversation?.id)
        val p = pendingArtifact
        if (p != null && p.conversationId == cs.conversation?.id) {
            pendingArtifact = null
            artifacts.open(p)
        }
    }
    // What is on screen is seen: no "unread" dot for it (also when it changes while open).
    LaunchedEffect(cs.conversation?.id, cs.conversation?.updatedAt) {
        cs.conversation?.let { history.markSeen(it.id, it.updatedAt) }
    }
    val dark = MaterialTheme.colorScheme.background.luminance() < 0.5f
    LaunchedEffect(dark) { artifacts.setTheme(dark) }
    host.BackHandler(enabled = viewer.open) { artifacts.close() }
    val crashedText = stringResource(Res.string.artifact_preview_crashed)
    val actionAsked = stringResource(Res.string.artifact_action_asked)
    val actionWaiting = stringResource(Res.string.artifact_action_waiting)
    val actionFailed = stringResource(Res.string.artifact_action_failed)
    val actionText = { status: String ->
        when (status) {
            "created" -> actionAsked
            "duplicate" -> actionWaiting
            else -> actionFailed
        }
    }
    // SPEC §145: «Manda a ERI Code» — the new-session form on the chat's project, with the artifact
    val toCodeTask = platform.artifactToCodeTask()
    val sendToCode: (() -> Unit)? = if (code != null && codeOffered) ({
        viewer.ref?.let { ref ->
            val projectId = io.github.enricof64.eri.chat.code.ArtifactToCode.brainProject(cs.conversation, hs.projects)
            val task = io.github.enricof64.eri.chat.code.ArtifactToCode.task(toCodeTask, viewer.title, ref.id)
            artifacts.close()
            settings = SettingsPage.CODE
            code.newSessionFromArtifact(projectId, task, ref.id, viewer.title)
            scope.launch { drawer.close() }
        }
        Unit
    }) else null
    val viewerActions = ArtifactViewerActions(
        onClose = artifacts::close,
        onVersion = artifacts::selectVersion,
        onMode = artifacts::setMode,
        onOpenOther = artifacts::openOther,
        onRetry = artifacts::retry,
        onPreviewCrashed = { artifacts.previewCrashed(crashedText) },
        fileBytes = artifacts::fileBytes,
        onSendToCode = sendToCode,
        share = artifacts.share,
        // #354: a follow-up tapped in an OpenUI card is sent as if typed
        onCardMessage = { m ->
            when (m) {
                is io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel.Message.FollowUp ->
                    if (conversation.send(m.text) && !wide) artifacts.close()
                // never run here: the server makes it an approval (Approva/Nega)
                is io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel.Message.Action -> scope.launch {
                    toast(actionText(artifacts.cardAction(m)))
                }
            }
        },
    )
    // #354: the same messages from a card drawn inside an answer, bound to THAT card
    val onInlineCard by rememberUpdatedState { ref: io.github.enricof64.eri.shared.history.ArtifactRef, m: io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel.Message ->
        when (m) {
            is io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel.Message.FollowUp -> { conversation.send(m.text); Unit }
            is io.github.enricof64.eri.chatui.artifacts.ArtifactCardChannel.Message.Action -> {
                scope.launch { toast(actionText(artifacts.cardAction(ref, m))) }
                Unit
            }
        }
    }
    val inlineCards = remember(artifacts, platform) { platform.inlineCards(artifacts) { ref, m -> onInlineCard(ref, m) } }
    LaunchedEffect(Unit) { agents.notices.collect { toast(it) } }
    LaunchedEffect(studio) { studio?.notices?.collect { toast(it) } }
    LaunchedEffect(roster) { roster?.notices?.collect { toast(it) } }
    // SPEC §432: an agent that is gone (deleted, archived, another profile's) leaves the list's agent filter
    LaunchedEffect(ags.agents, ags.loaded) { if (ags.loaded) history.dropGoneAgents(ags.agents.mapTo(HashSet()) { it.id }) }
    // Back online: reload what was shown from the offline copy.
    LaunchedEffect(online) {
        if (online) {
            if (hs.offline || hs.error != null) history.refresh()
            if (ags.error != null) agents.refresh()
            if (ags.catalogue == null) agents.loadCatalogue(quiet = true)
        }
        // offline: the phone's model answers (or we say how to get it); online: queued turns go up
        conversation.onConnectivity(online)
        // a server that failed is retried after its back-off even if the network never changes
        if (!online && reachability != null) {
            while (true) {
                kotlinx.coroutines.delay(15_000)
                reachability.publish()
            }
        }
    }

    val project = hs.projects.firstOrNull { it.id == (cs.conversation?.projectId ?: cs.newChatProjectId) }
    // the chat's own folders, and with its project's (SPEC §21.11)
    val ownFolders = cs.conversation?.knowledgeFolders ?: cs.newChatFolders
    val folders = chatFolders(project, ownFolders)
    val chatTitle = cs.conversation?.title?.ifBlank { null } ?: appName
    val agent = cs.agentId?.let { id -> ags.agents.firstOrNull { it.id == id } }
    val agentNameOf: (String?) -> String? = { id -> id?.let { i -> ags.agents.firstOrNull { it.id == i }?.name?.ifBlank { null } } }
    var agentPicker by remember { mutableStateOf(false) }
    // «Riprendi l'ultima chat» of the agent gallery (SPEC §17.6): the person's choice, on the server (§182.5)
    val prefsRev by platform.prefsRevision.collectLifecycle()
    var galleryResume by remember(prefsRev) { mutableStateOf(platform.galleryResume()) }

    val attachmentImages = remember(conversation) { AttachmentImageLoader(local = { conversation.sentPreview(it) }) { id, thumb -> conversation.attachmentBytes(id, thumb) } }
    // a temporary chat (plan B4): what needs a stored message, a timer, an agent or the archive is not offered
    val tmp = temporaryVm != null
    val messageActions = MessageActions(
        animations = animations,
        onCopy = { m -> host.copyText(assistantName, m.text); toast(copiedText) },
        // SPEC §313: a signed link, opened by the system; «no longer available» when it fails
        imageLoader = if (!cs.offlineCopy) attachmentImages else null,
        onOpenAttachment = if (!cs.offlineCopy) { a: io.github.enricof64.eri.shared.history.HistoryAttachment ->
            if (platform.pdfPlatform != null && io.github.enricof64.eri.chat.conversation.PdfAttachments.isPdf(a) && a.available) {
                // a PDF opens in the app (same viewer as a cited document), not in the browser
                conversation.openAttachmentPdf(a)
            } else scope.launch {
                io.github.enricof64.eri.chat.conversation.openStoredAttachment(a, link = { conversation.attachmentUrl(it) },
                    open = { uriHandler.openUri(it) }, unavailable = { toast(attachmentGone) })
            }
        } else null,
        onShare = { m -> platform.shareText(cs.conversation?.title ?: appName, m.text) },
        onEdit = if (cs.canSend) { m: UiMessage -> conversation.startEdit(m) } else null,
        // SPEC §350: no «Rispondi» in a read-only chat (canSend is false there)
        onReply = if (cs.canSend && !tmp) { m: UiMessage -> conversation.startReply(m) } else null,
        onRegenerate = if (cs.canSend) { m: UiMessage -> conversation.regenerate(m) } else null,
        onReadAloud = readAloud?.let { r -> { m: UiMessage -> r.toggle(m.id, m.text) } },
        readingId = reading,
        onSwitchBranch = if (!cs.offlineCopy) { id: String -> conversation.switchBranch(id) } else null,
        onPromote = if (cs.canPromote) { m: UiMessage ->
            // the turn = the question that produced this answer
            conversation.promote(if (m.role == Role.ASSISTANT) m.parentId else m.id)
        } else null,
        onOpenArtifact = { ref -> artifacts.open(ref.copy(conversationId = ref.conversationId ?: cs.conversation?.id)) },
        openArtifactId = viewer.ref?.id,
        inlineCards = inlineCards,
        onReconnect = if (cs.lostTurnId != null) { _: UiMessage -> conversation.retryConnection() } else null,
        onCancelTimer = if (cs.conversation?.readOnly != true && !cs.offlineCopy && !tmp) { t -> conversation.cancelTimer(t) } else null,
        // SPEC §37: a source opens in the browser or, a Brain document, in the app; reasoning shown per the user's choice
        onSource = conversation::openSource,
        showThinking = showThinking,
        onCitation = { c ->
            val link = c.link
            when {
                link != null -> runCatching { uriHandler.openUri(link) }
                projectFolders != null && cs.conversation != null ->
                    projectFolders.preview(FolderScope.conversation(cs.conversation!!.id), c.path, c.provider)
                project != null && projectFolders != null -> projectFolders.preview(project.id, c.path, c.provider)
                else -> toast(c.path)
            }
        },
        onSaveToProject = if (projectFolders != null && folders.map { it.folder }.hasNextcloud() && !cs.offlineCopy) { m: UiMessage ->
            cs.conversation?.id?.let { cid -> projectFolders.prepareSave(cid, m.id) }
        } else null,
        // SPEC §144: «Apri sessione» on the card of an ERI Code session started from this chat
        onOpenCodeSession = code?.let { vm -> { id: String -> vm.open(id) } },
        onFeedback = if (!cs.offlineCopy && io.github.enricof64.eri.shared.history.ChatFeedbacks.canReport(cs.conversation, personId)) {
            m: UiMessage -> feedbackFor = m.id
        } else null,
    )

    // SPEC §78: no switcher. A new chat is personal; inside a work project it is that
    // project's (shared or private); a chat of another space opens in its space.
    var workStart by remember { mutableStateOf<HistoryProject?>(null) }
    val acrossSpaces = spaces?.hasWork == true
    fun spaceOf(p: HistoryProject?): String? = p?.spaceId ?: p?.space?.id
    val spaceLabels = acrossSpaces && ChatSpaces.labelsShown(hs.projects.map { spaceOf(it) })
    fun newChatNow(pid: String?) {
        endTemporary()
        val folder = pid?.let { id -> hs.projects.firstOrNull { it.id == id } }
        val sp = spaces
        if (sp != null && acrossSpaces) {
            val fSpace = spaceOf(folder)
            val route = ChatSpaces.newChatRoute(sp.active?.id, fSpace, folder?.brainProjectId != null, folder != null)
            when (route) {
                ChatSpaces.NewChatRoute.WORK_PROJECT -> { workStart = folder; return }
                ChatSpaces.NewChatRoute.PERSONAL -> {
                    if (folder == null) sp.openIn(null, null) else sp.openProjectIn(null, folder.id)
                    settings = null; scope.launch { drawer.close() }; return
                }
                ChatSpaces.NewChatRoute.HERE -> {}
            }
        }
        normal.newChat(pid, folder?.defaultAgentId)
        settings = null
        scope.launch { drawer.close() }
    }
    fun newChatIn(pid: String?) = guardTemporary { newChatNow(pid) }
    // SPEC 635: the builder, the Studio's dialogs and what the gallery and the Studio do are the shared AgentStudio
    val agentStudio = rememberAgentStudio(
        agents, studio, sharedAccounts, ::toast,
        AgentStudioHooks(
            onChat = { a ->
                newChatIn(null)
                normal.selectAgent(a.id)
                agents.markUsed(a)
            },
            // a new agent made from an empty chat (not from the gallery) is picked for it
            onSaved = { existing, saved -> if (existing == null && cs.conversation == null) normal.selectAgent(saved.id) },
            onDeleted = { a -> if (cs.conversation == null && cs.newChatAgentId == a.id) normal.selectAgent(null) },
        ),
    )
    workStart?.let { folder ->
        val sp = spaces
        val sid = spaceOf(folder)
        val bp = folder.brainProjectId
        if (sp != null && sid != null && bp != null) WorkChatVisibilityDialog(
            projectName = folder.name, spaceName = sp.nameOf(sid), showSpace = spaceLabels,
            onStart = { private ->
                workStart = null
                sp.startIn(sid, bp, private)
                settings = null
                scope.launch { drawer.close() }
            },
            onDismiss = { workStart = null },
        ) else workStart = null
    }
    // a folder of another space asked from «Progetti»: after the move, show it here
    LaunchedEffect(spaces?.pendingFolder, hs.projects) {
        val id = spaces?.pendingFolder ?: return@LaunchedEffect
        if (hs.projects.none { it.id == id }) return@LaunchedEffect
        history.setProject(id)
        settings = SettingsPage.PROJECTS
        spaces?.onPendingFolderHandled()
    }
    // SPEC §145: the first message of a session sent from an artifact, in its composer once it is open
    val codeDraft = code?.drafts?.collectLifecycle()?.value
    LaunchedEffect(codeDraft, cs.conversation?.id) {
        val (cid, text) = codeDraft ?: return@LaunchedEffect
        if (cs.conversation?.id != cid) return@LaunchedEffect
        conversation.setDraft(text)
        code?.draftHandled()
    }
    // a draft handed over with a new work chat: in the composer once that chat is open
    LaunchedEffect(spaces?.pendingDraft, cs.conversation?.id) {
        val (cid, text) = spaces?.pendingDraft ?: return@LaunchedEffect
        if (cs.conversation?.id != cid) return@LaunchedEffect
        conversation.setDraft(text)
        spaces?.onPendingDraftHandled()
    }
    val spaceOpenedFirstText = stringResource(Res.string.space_opened_first)
    /** A row's action on a chat of another space: open it there first (its requests go to its space). */
    fun inItsSpace(c: HistoryConversation, act: () -> Unit) {
        val sp = spaces
        if (sp != null && acrossSpaces && sp.differs(c.spaceId)) {
            sp.openIn(c.spaceId, c.id); settings = null; scope.launch { drawer.close() }
            toast(spaceOpenedFirstText)
        } else act()
    }
    // the work projects of each space (to start a project's first chat from «Progetti»)
    var bareWork by remember { mutableStateOf<Map<String, List<Pair<String, String>>>>(emptyMap()) }
    LaunchedEffect(acrossSpaces, settings == SettingsPage.PROJECTS) {
        val sp = spaces ?: return@LaunchedEffect
        if (!acrossSpaces || settings != SettingsPage.PROJECTS) return@LaunchedEffect
        bareWork = sp.workSpaces.associate { w ->
            w.id to runCatching { sp.projects(w.id) }.getOrDefault(emptyList()).filter { it.status != "archived" }.map { it.id to it.name.ifBlank { it.id } }
        }
    }
    val spaceBar: (@Composable () -> Unit)? = null

    // SPEC §421 / §436: a tap on a row of the card goes where DrawerRouting says; never a silent no-op
    val needsYouWeb = WebLinks.of(sts?.integrations?.webBase, "/chat.html")
    val needsYouUnavailable = stringResource(Res.string.needs_you_unavailable)
    val needsYouApproval = stringResource(Res.string.needs_you_approval_elsewhere)
    // the web address comes with the integrations list, which the studio only fetched when opened: ask for it
    // as soon as the card has something to open (otherwise `webBase` stays null and every web fallback is a dead end)
    LaunchedEffect(studio, needsYouCard != null) { if (needsYouCard != null) studio?.loadIntegrations() }
    val needsYouSlot: (@Composable () -> Unit)? = needsYouCard?.takeIf { io.github.enricof64.eri.shared.needsyou.NeedsYouRules.shown(it) }?.let { card ->
        {
            io.github.enricof64.eri.today.NeedsYouCard(card, collapsible = true, onOpen = { item ->
                val caps = NeedsYouCapabilities(proposals = proposalsModel != null, schedules = schedules != null, roster = roster != null)
                when (val d = DrawerRouting.route(item.action, caps, webAvailable = needsYouWeb != null)) {
                    is NeedsYouDestination.Conversation -> { normal.open(d.id); settings = null }
                    is NeedsYouDestination.Page -> when (d.page) {
                        DrawerPage.PROPOSALS -> { proposalsAgent = null; settings = SettingsPage.PROPOSALS }
                        DrawerPage.SCHEDULES -> settings = SettingsPage.SCHEDULES
                        DrawerPage.ROSTER -> settings = SettingsPage.ROSTER
                    }
                    NeedsYouDestination.Web -> needsYouWeb?.let { host.openHttps(it) }
                    NeedsYouDestination.Unavailable -> toast(needsYouUnavailable)
                    NeedsYouDestination.ApprovalElsewhere -> toast(needsYouApproval)
                }
                scope.launch { drawer.close() }
            })
        }
    }
    val waitingSlot: (@Composable () -> Unit)? = if (queue != null && waitingAll.isNotEmpty()) {
        { io.github.enricof64.eri.chatui.offline.PendingListSection(waitingAll, queueErrs, queue) }
    } else null
    val historyActions = HistoryPaneActions(
        onNewChat = { pid -> newChatIn(pid) },
        onOpen = { c ->
            val sp = spaces
            if (sp != null && acrossSpaces && sp.differs(c.spaceId)) sp.openIn(c.spaceId, c.id) else normal.open(c.id, hint = c)
            settings = null; scope.launch { drawer.close() }
        },
        onCategory = { c -> history.selectSegment(c, emptySet()) },
        onAgentsTab = { history.selectSegment(null, DrawerAgentsTab.allIds(ags.agents)) },
        onAgentChip = { id -> history.setAgents(DrawerAgentsTab.afterChip(hs.filter.agents, DrawerAgentsTab.allIds(ags.agents), id)) },
        onScope = history::setScope,
        onArchived = history::setArchived,
        onProject = history::setProject,
        onQuery = history::setQuery,
        onLoadMore = history::loadMore,
        onRetry = history::refresh,
        onEditProject = { p -> dialog = Dialog.Project(p) },
        onDeleteProject = { p -> dialog = Dialog.DeleteProject(p) },
        onRename = { c -> inItsSpace(c) { dialog = Dialog.Rename(c, fromPane = false) } },
        onPin = { c, on -> inItsSpace(c) { history.setPinned(c, on) } },
        onArchive = { c, on -> inItsSpace(c) { history.setArchived(c, on) } },
        onMove = { c -> inItsSpace(c) { dialog = Dialog.Move(c, fromPane = false) } },
        onDelete = { c -> inItsSpace(c) { dialog = Dialog.Delete(c, fromPane = false) } },
        onAgents = { settings = SettingsPage.AGENTS; scope.launch { drawer.close() } },
        // SPEC §854: Crew in the drawer, only when the catalogue says crews are on (never inferred)
        onCrews = if (crews != null && ags.autonomy?.crews == true) { { crews.back(); settings = SettingsPage.CREWS; scope.launch { drawer.close() } } } else null,
        onSafety = safety?.let { { settings = SettingsPage.SAFETY; scope.launch { drawer.close() } } },
        onOpenStudio = studio?.let { { agentStudio.tab = io.github.enricof64.eri.chat.studio.StudioTab.AGENTS; settings = SettingsPage.STUDIO; scope.launch { drawer.close() } } },
        onOpenSchedules = { settings = SettingsPage.SCHEDULES; scope.launch { drawer.close() } },
        onOpenTrash = { settings = SettingsPage.TRASH; scope.launch { drawer.close() } },
        onProjectFiles = projectFolders?.let { vm -> { p: HistoryProject -> vm.openFiles(p); scope.launch { drawer.close() } } },
        onOpenProjects = { settings = SettingsPage.PROJECTS; scope.launch { drawer.close() } },
        pendingInvitations = projectSharing?.invitations?.size ?: 0,
        onOpenArtifacts = { settings = SettingsPage.ARTIFACTS; scope.launch { drawer.close() } },
        onOpenCode = if (codeOffered) { { settings = SettingsPage.CODE; scope.launch { drawer.close() } } } else null,
        onOpenAccount = settingsPage?.let { { settings = SettingsPage.ACCOUNT; scope.launch { drawer.close() } } },
    )

    /** A Code conversation (SPEC §91): the same [ConversationPane], fed by the Code session. */
    @Composable
    fun CodePane(vm: io.github.enricof64.eri.chat.code.CodeViewModel, compact: Boolean, modifier: Modifier) {
        val o = codeState?.open?.takeIf { codeSid == null || it.session.id == codeSid }
        val pending by vm.pendingFiles.collectLifecycle()
        val attachLimit = stringResource(Res.string.code_attach_limit)
        val codeName = stringResource(Res.string.code_chat_name)
        val reopen: () -> Unit = { (o?.session?.id ?: codeSid)?.let { id -> codeTried = id; vm.open(id) } }
        ConversationPane(
            model = ConversationPaneModel(
                io.github.enricof64.eri.chat.code.CodeChat.chatState(cs, o),
                attachments = pending.map { f ->
                    io.github.enricof64.eri.chat.data.PendingAttachment(f.name, f.uri ?: "", f.name,
                        if (f.image) "image/*" else "application/octet-stream", f.bytes.size.toLong())
                },
                editing = null, reasoning = false, reasoningModel = null, assistantName = codeName, online = online, project = project,
                userDisplayName = userDisplayName,
                space = if (spaceLabels) spaces?.activeOption else null,
                extras = platform.codeExtras(o, vm, onOpenCode = { settings = SettingsPage.CODE }, onRetry = reopen),
            ),
            actions = ConversationPaneActions(
                onMenu = if (compact) { { scope.launch { drawer.open() } } } else null,
                onFocus = if (!compact && focusOffered) { { focus.toggle() } } else null,
                focused = focus.on,
                onSend = { t -> if (o?.busy == null) vm.send(t) else false },
                onStop = vm::abort,
                onLoadOlder = {},
                onRetry = { conversation.reload(); reopen() },
                onAttach = { list -> list.forEach { a -> platform.pickCodeAttachment(vm, a.uri, attachLimit) { toast(it) } } },
                onRemoveAttachment = vm::removePendingFile,
                onCancelEdit = {},
                onRename = { cs.conversation?.let { dialog = Dialog.Rename(it, fromPane = true) } },
                onPin = conversation::setPinned,
                onArchive = conversation::setArchived,
                onMove = {},
                onExport = conversation::export,
                onDelete = { cs.conversation?.let { codeDelete = it } },
                onPromoteAll = {},
                onNotice = ::toast,
                message = MessageActions(
                    onCopy = messageActions.onCopy,
                    onShare = messageActions.onShare,
                    onEdit = null,
                    onRegenerate = null,
                    onReadAloud = messageActions.onReadAloud,
                    onSwitchBranch = null,
                    onPromote = null,
                    showThinking = showThinking,
                    // SPEC §137: a file the agent shared → Downloads, then the Downloads view (APK) or the file
                    onDownloadShared = { f -> platform.downloadCodeShared(vm, f) { toast(it) } },
                ),
                onManageAgents = { settings = SettingsPage.CODE },
            ),
            modifier = modifier,
        )
        // SPEC §27.10: the `!` bypass's answer — a dialog, not a chat-turn bubble (a toast
        // truncates to a couple of lines and auto-dismisses before `[exit N] … stdout: …`
        // could ever be read; see OpenSession.directExecOutput's own doc comment).
        o?.directExecOutput?.let { out -> DirectExecResultDialog(out, onDismiss = vm::dismissDirectExecOutput) }
    }

    @Composable
    fun Pane(compact: Boolean, modifier: Modifier = Modifier) {
        val vm = code
        if (showCode && vm != null) { CodePane(vm, compact, modifier); return }
        temporaryVm?.let { t ->
            val status by t.temporaryStatus.collectLifecycle()
            if (status.over || status.errorCode != null) {
                io.github.enricof64.eri.chat.temporary.TemporaryEndedPane(
                    status, onClose = { endTemporary() }, onNew = { normal.startTemporaryVm() }, modifier = modifier)
                return
            }
        }
        androidx.compose.foundation.layout.Column(modifier) {
            if (!pushEnabled && active != null) {
                platform.PushOffBanner(onEnable = { platform.pushRefresh() }, modifier = Modifier.fillMaxWidth())
            }
            ConversationPane(
            model = ConversationPaneModel(cs, attachments, editing, reasoning, conversation.reasoningModel, assistantName, online, project,
                attachmentLoads = attachmentLoads,
                agents = ags.agents, agent = agent, folders = folders, draft = draft, modelChoice = modelChoice,
                approvals = inlineApprovals,
                boards = boardsUi,
                deepSearch = deepSearch,
                imageMode = imageMode,
                showThinking = showThinking,
                userDisplayName = userDisplayName,
                space = if (spaceLabels) spaces?.activeOption else null,
                voiceChat = voiceUi,
                voiceChatOffered = io.github.enricof64.eri.chat.voice.ComposerVoice.voiceChatOffered(
                    online = online, localRoute = cs.local, canSend = cs.canSend && !cs.busy, editing = editing != null,
                    paidPending = modelChoice.let { conversation.needsPaidConfirmation() }),
                deepSearchOffered = true,
                thinking = thinkingUi,
                reply = replyDraft?.quote?.takeIf { replyDraft?.conversationId == cs.conversation?.id },
                highlightId = replyHighlight,
                slots = if (temporaryVm != null) ConversationSlots(temporary = true, banner = {
                    io.github.enricof64.eri.chat.temporary.TemporaryBanner(onEnd = { leaveTemporary() })
                }) else if (queue != null && waitingHere.isNotEmpty()) ConversationSlots(
                    tailVisible = true, listTail = { pendingTailItems(waitingHere, queueErrs, queue) }) else null,
                queuesOffline = queue != null && temporaryVm == null,
            ),
            actions = ConversationPaneActions(
                onTemporaryChat = if (temporaryVm == null) ({ normal.startTemporaryVm() }) else null,
                onCancelReply = conversation::cancelReply,
                onRevealQuoted = { id, found, missing -> conversation.revealQuoted(id, found, missing) },
                onMenu = if (compact && temporaryVm == null) { { scope.launch { drawer.open() } } } else null,
                onBack = if (temporaryVm != null) ({ leaveTemporary() }) else null,
                // SPEC §78.5: focus mode on wide windows (open foldable, either orientation)
                onFocus = if (!compact && focusOffered) { { focus.toggle() } } else null,
                focused = focus.on,
                onSend = conversation::send,
                onStop = conversation::stop,
                onLoadOlder = conversation::loadOlder,
                onRetry = { conversation.reload(); history.refresh() },
                onReasoningOption = conversation::setReasoningOption,
                onStyle = conversation::setStyle,
                onDeepSearch = conversation::setDeepSearch,
                onImageMode = conversation::setImageMode,
                onImageModel = conversation::selectImageModel,
                onCondense = conversation::condenseNow,
                onShowThinking = conversation::setShowThinking,
                onSelectModel = conversation::selectModel,
                onTogglePin = conversation::togglePin,
                onSecondOpinion = { id, q -> conversation.askSecondOpinion(id, question = q) },
                onConfirmPaid = conversation::confirmPaid,
                onDismissPaid = conversation::dismissPaid,
                onAttach = conversation::addAttachments,
                onRemoveAttachment = conversation::removeAttachment,
                onCancelEdit = conversation::cancelEdit,
                onRename = { cs.conversation?.let { dialog = Dialog.Rename(it, fromPane = true) } },
                onPin = conversation::setPinned,
                onArchive = conversation::setArchived,
                onMove = { cs.conversation?.let { dialog = Dialog.Move(it, fromPane = true) } },
                onExport = conversation::export,
                onDelete = { cs.conversation?.let { dialog = Dialog.Delete(it, fromPane = true) } },
                onPromoteAll = {
                    val firstUser = cs.messages.firstOrNull { it.role == Role.USER && !it.local }
                    val last = cs.messages.lastOrNull { !it.local }
                    conversation.promote(firstUser?.id, last?.id)
                },
                onNotice = ::toast,
                message = messageActions,
                onPickAgent = conversation::selectAgent,
                onManageAgents = { agentPicker = true },
                onStarter = { t -> if (online) conversation.send(t) },
                onPickModel = { id -> conversation.selectAgent(id) },
                onAnswerAsk = { ask, draft -> if (online) conversation.answerAsk(ask, draft) },
                onDraftConsumed = conversation::draftConsumed,
                onLinkFolder = projectFolders?.takeIf { !tmp }?.let { vm -> {
                    if (online) {
                        folderPick = FolderPick.Chat
                        vm.openPicker(cs.conversation?.owner ?: project?.owner, ownFolders)
                    }
                } },
                onUnlinkFolder = { f -> conversation.setFolders(ownFolders.filterNot { it.provider == f.provider && it.path == f.path }) },
                onChatFiles = projectFolders?.let { vm -> {
                    cs.conversation?.let { c -> vm.openFiles(FolderScope.conversation(c.id), chatTitle) }
                } },
                onDecideApproval = { id, approve, remember -> conversation.decideApproval(id, approve, remember) },
                // SPEC §915: the chat board card
                board = BoardActions(onStopAll = { conversation.stopBoard(it) }, onStart = { conversation.startBoard(it) },
                    onStopCard = { b, c -> conversation.stopBoardCard(b, c) }),
                onNeedBoard = { conversation.ensureBoard(it) },
                loadApprovalImage = { id -> conversation.approvalImage(id) },
                groupApprovals = GroupApprovalActions(
                    onToggle = conversation::toggleGroupItem, onSelectAll = conversation::selectAllGroup,
                    onApprove = { g, ids -> conversation.decideGroup(g, approve = true, ids = ids) },
                    onDenyAll = { g -> conversation.decideGroup(g, approve = false) },
                    onDenyItem = { g, id -> conversation.decideGroup(g, approve = false, only = id) },
                    onDismiss = conversation::dismissGroup,
                ),
                voice = VoiceChatActions(
                    onStart = { voiceChat.start(scope) { e -> toast(voiceFailed.fill(e)) } },
                    onExpand = { voiceExpanded = true },
                    onMic = voiceChat::tapMic,
                    onMute = voiceChat::toggleMute,
                    onStop = voiceChat::stopAnswer,
                    onEnd = voiceChat::end,
                    outputLevel = voiceChat::outputLevel,
                ),
            ),
            modifier = Modifier.weight(1f),
        )
        }
    }

    // Settings pages take the whole screen; back returns to the chat.
    val chromeAll = Modifier.statusBarsPadding().navigationBarsPadding().imePadding()
    sourcePreview?.let { p ->
        SourcePreviewDialog(p, onOpenLink = { link -> runCatching { uriHandler.openUri(link) } }, onDismiss = conversation::closeSourcePreview,
            onOpenPdf = conversation::openPdf)
    }
    pdfView?.let { v -> platform.PdfViewerDialog(v, onDismiss = conversation::closePdf) }
    if (projectFolders != null) {
        pfs?.preview?.let { p -> FilePreviewDialog(p, onDismiss = projectFolders::closePreview) }
        pfs?.save?.let { sv ->
            SaveToProjectDialog(sv, onFilename = projectFolders::setSaveFilename, onConfirm = projectFolders::confirmSave,
                onDismiss = projectFolders::cancelSave)
        }
    }
    val files = pfs?.files
    if (files != null && projectFolders != null) {
        ProjectFilesScreen(files, ProjectFilesActions(
            onBack = projectFolders::closeFiles,
            onFolder = projectFolders::openFolder,
            onOpen = { e -> if (e.isDir) projectFolders.openPath(e.path) else projectFolders.preview(files.scope, e.path) },
            onUp = projectFolders::up,
            onRetry = { projectFolders.retryFiles(); projectFolders.refreshReindex() },
            onReindex = projectFolders::startReindex,
        ), modifier = chromeAll, back = { h -> host.BackHandler(true, h) })
        return
    }
    // Leaving the Projects page (also by opening a chat from it) drops its project filter.
    LaunchedEffect(settings) {
        if (settings != SettingsPage.PROJECTS && history.state.value.filter.projectId != null) history.setProject(null)
    }
    val closePage: () -> Unit = {
        if (settings == SettingsPage.PROJECTS) history.setProject(null)
        rosterAgent = null
        proposalsAgent = null
        settings = null
    }
    host.BackHandler(enabled = settings != null && !viewer.open) {
        if (settings == SettingsPage.PROJECTS && hs.filter.projectId != null) history.setProject(null)
        else if (settings == SettingsPage.ROSTER && rosterAgent != null) rosterAgent = null
        else if (settings == SettingsPage.PROPOSALS && proposalsAgent != null) settings = SettingsPage.ROSTER
        else closePage()
    }

    @Composable
    fun PageBody(modifier: Modifier): Boolean {
        when (settings) {
            SettingsPage.SCHEDULES -> if (schedules != null) SchedulesScreen(schedules, onClose = closePage,
                onOpenChat = { id -> settings = null; normal.open(id) }, onNotice = ::toast, modifier = modifier) else return false
            SettingsPage.PROJECTS -> {
              // the artifacts of the project's chats: the library, kept to those chats on the page (the list is the whole library)
              val libItems = library?.let { lib ->
                  androidx.compose.runtime.LaunchedEffect(lib) { lib.refresh() }
                  lib.state.collectLifecycle().value.items
              }
              ProjectsPage(
                hs, ags.agents, assistantName, cs.conversation?.id,
                ProjectsPageActions(
                    onDelete = { p -> dialog = Dialog.DeleteProject(p) },
                    onPin = { p, on -> history.setProjectPinned(p, on) },
                    sharing = projectSharing?.also { it.onChanged = { history.refresh() } },
                    myUserId = personId.orEmpty(),
                    onSaveInstructions = { p, text -> history.setProjectInstructions(p, text) },
                    onPickAgent = { p, id -> history.setProjectDefaultAgent(p, id) },
                    memory = projectMemory,
                    hub = projectHub,
                    tasks = projectTasks,
                    libraryArtifacts = libItems,
                    onOpenArtifact = { a ->
                        val ref = ArtifactLibraryViewModel.refOf(a)
                        settings = null
                        if (cs.conversation?.id == a.conversationId) artifacts.open(ref)
                        else { pendingArtifact = ref; a.conversationId?.let { normal.open(it) } }
                    },
                    onClose = closePage,
                    onSelect = { id ->
                        val p = id?.let { pid -> hs.projects.firstOrNull { it.id == pid } }
                        val sp = spaces
                        if (p != null && sp != null && acrossSpaces && sp.differs(spaceOf(p))) sp.openProjectIn(spaceOf(p), p.id)
                        else history.setProject(id)
                    },
                    onNewChat = { p -> newChatIn(p.id) },
                    // «+» always makes a plain project (a chat folder); the Work space of a project is opened from the project itself
                    onEdit = { p -> dialog = Dialog.Project(p) },
                    // SPEC §95.10/§130: one merged list, so a personal Brain project also gets its label («Personale»)
                    spaceName = if (spaceLabels) { p -> spaces?.nameOf(spaceOf(p)) } else null,
                    personalName = spaces?.personalName,
                    workSpaces = spaces?.workSpaces.orEmpty().map { it.id to it.name },
                    workProjectsWithoutChats = bareWork,
                    onStartWorkProject = { sid, pid, name ->
                        workStart = HistoryProject(id = "new-$pid", name = name, spaceId = sid, brainProjectId = pid)
                    },
                    conversation = historyActions,
                    onFiles = projectFolders?.let { vm -> { p: HistoryProject -> vm.openFiles(p) } },
                    folders = projectFolders?.let { vm ->
                        ProjectFolderPanelActions(
                            panel = pfs?.panel,
                            onShow = { p, i -> vm.loadPanel(FolderScope.project(p.id), i) },
                            onLink = { p -> folderPick = FolderPick.Project(p); vm.openPicker(p.owner, p.knowledgeFolders) },
                            onRemove = { p, f -> history.setProjectFolders(p, p.knowledgeFolders.filterNot { it == f }) },
                            onEntry = { p, i, e ->
                                if (e.isDir) vm.openFiles(p, i, e.path)
                                else vm.preview(FolderScope.project(p.id), e.path, p.knowledgeFolders.getOrNull(i)?.provider)
                            },
                            onAll = { p, i -> vm.openFiles(p, i) },
                        )
                    },
                    onOpenInWork = { p ->
                        val ref = WorkProjectModel.workRef(p)
                        if (ref == null) toast(notLinkedText)
                        else {
                            val (sid, pid) = ref
                            val uri = io.github.enricof64.eri.shared.work.WorkProjectRules.workProjectUri(sid, pid)
                            val webUrl = active?.serverUrl?.let { io.github.enricof64.eri.shared.work.WorkProjectRules.webUrl(it, sid, pid) }
                            if (!platform.openWorkProject(uri, webUrl)) toast(brainMissingText)
                        }
                    },
                    onConvert = spaces?.let { sp ->
                        WorkProjectModel.convertTargets(sp.workSpaces).takeIf { it.isNotEmpty() }?.let { targets ->
                            { p: HistoryProject -> history.startConvert(p, targets) }
                        }
                    },
                    onMerge = spaces?.let { sp ->
                        val adminSpaces = WorkProjectModel.convertTargets(sp.workSpaces)
                        WorkProjectModel.mergeTargets(hs.projects, adminSpaces).takeIf { it.isNotEmpty() }?.let { targets ->
                            { p: HistoryProject -> history.startMerge(p, targets) }
                        }
                    },
                ),
                modifier = modifier,
              )
            }
            SettingsPage.ARTIFACTS -> if (library != null) {
                val ls by library.state.collectLifecycle()
                ArtifactsPage(ls, onClose = closePage, onRefresh = library::refresh, onMore = library::loadMore, onOpen = { a ->
                    val ref = ArtifactLibraryViewModel.refOf(a)
                    settings = null
                    if (cs.conversation?.id == a.conversationId) artifacts.open(ref)
                    else { pendingArtifact = ref; a.conversationId?.let { normal.open(it) } }
                }, modifier = modifier)
            } else return false
            SettingsPage.CODE -> if (code != null) CodePage(code, onClose = closePage, modifier = modifier,
                onOpenSession = { s -> settings = null; code.open(s.id, s) },
                onOpenWorkProject = { sid, pid -> spaces?.startCodeIn?.invoke(sid, pid) }) else return false
            SettingsPage.TRASH -> {
                val ts by history.trash.collectLifecycle()
                TrashPage(ts, TrashActions(onClose = closePage, onLoad = history::loadTrash, onRestore = history::restore,
                    onPurge = history::purge, onEmpty = history::emptyTrash), modifier = modifier)
            }
            SettingsPage.CREWS -> if (crews != null) {
                val cs by crews.state.collectLifecycle()
                CrewsScreen(cs, CrewsActions(onClose = closePage, onRetry = crews::refresh, onOpen = { c -> crews.open(c.id) }, onBack = crews::back,
                    onConfirm = crews::confirm, onRun = crews::start, onDecide = crews::decide, onMessage = crews::message), modifier = modifier)
            } else return false
            SettingsPage.SAFETY -> if (safety != null) {
                val ss by safety.state.collectLifecycle()
                SafetyScreen(ss, SafetyActions(onClose = closePage, onRetry = safety::refresh, onRelaxed = safety::setRelaxed, onTool = safety::setTool,
                    onSaveHosts = { text -> safety.saveHosts(text) {} }, onAutonomy = safety::setAutonomy, onGate = safety::setGateDefault), modifier = modifier)
            } else return false
            SettingsPage.ROSTER -> if (roster != null && rs != null) {
                val open = rs.find(rosterAgent)
                if (open == null) RosterScreen(rs, RosterActions(onClose = closePage, onRetry = roster::refresh, onOpen = { e -> rosterAgent = e.id }), modifier = modifier)
                else AgentHomeScreen(open, AgentHomeActions(
                    onBack = { rosterAgent = null },
                    onOpenHome = { e -> roster.openHome(e) { id -> rosterAgent = null; settings = null; normal.open(id) } },
                    // SPEC §423: only when the catalogue says the inbox is on (never inferred)
                    onProposals = if (proposalsModel != null && ags.autonomy?.proposalsInbox == true) { { e -> proposalsAgent = e.id; settings = SettingsPage.PROPOSALS } } else null,
                    onEditOnWeb = WebLinks.of(sts?.integrations?.webBase, "/chat.html")?.let { link -> { host.openHttps(link) } },
                ), modifier = modifier)
            } else return false
            SettingsPage.NOW -> if (activity != null && activityState != null) AgentsNow(
                activityState,
                AgentsNowActions(
                    onClose = closePage, onRefresh = activity::refresh,
                    onOpen = { r ->
                        // each row leads to the page that already shows it; consultations and mail agents have none here
                        when (r.kind) {
                            "agent" -> { rosterAgent = r.id; settings = SettingsPage.ROSTER }
                            "crew" -> { crews?.back(); if (crews != null) settings = SettingsPage.CREWS }
                            "code" -> settings = SettingsPage.CODE
                            else -> {}
                        }
                    },
                ),
                modifier = modifier,
            ) else return false
            SettingsPage.PROPOSALS -> if (proposalsModel != null) ProposalsScreen(
                proposalsModel, proposalsAgent, onShowAll = { proposalsAgent = null },
                onClose = { if (proposalsAgent != null) { settings = SettingsPage.ROSTER } else closePage() }, modifier = modifier,
            ) else return false
            SettingsPage.AGENTS -> AgentGalleryPage(
                ags, assistantName, currentId = cs.agentId, resume = galleryResume,
                actions = AgentGalleryActions(
                    onClose = closePage,
                    onPick = { a ->
                        when (val pick = io.github.enricof64.eri.chat.agents.AgentGallery.pick(a, galleryResume)) {
                            is io.github.enricof64.eri.chat.agents.GalleryPick.Resume -> { settings = null; normal.open(pick.conversationId) }
                            is io.github.enricof64.eri.chat.agents.GalleryPick.NewChat -> {
                                newChatIn(null)
                                normal.selectAgent(pick.agentId)
                                a?.let { agents.markUsed(it) }
                            }
                        }
                    },
                    onNew = { agentStudio.edit(null) },
                    onAction = agentStudio::galleryAction,
                    onRetry = { agents.refresh(); if (roster != null) agents.loadCatalogue() },
                    onResume = { on -> galleryResume = on; platform.setGalleryResume(on) },
                    // SPEC §425: only when the server says it has the roster on (never inferred)
                    onRoster = if (roster != null && ags.autonomy?.roster == true) { { settings = SettingsPage.ROSTER } } else null,
                    // brain-assist SPEC §854: only when the catalogue says crews are on (never inferred)
                    onCrews = if (crews != null && ags.autonomy?.crews == true) { { crews.back(); settings = SettingsPage.CREWS } } else null,
                    onProposals = if (proposalsModel != null && ags.autonomy?.proposalsInbox == true) { { proposalsAgent = null; settings = SettingsPage.PROPOSALS } } else null,
                ),
                modifier = modifier,
                hub = true,
            )
            SettingsPage.STUDIO -> if (studio != null && sts != null) {
                val studioActions = agentStudio.studioActions(onClose = closePage)
                StudioPage(
                    tab = agentStudio.tab, agents = ags, studio = sts,
                    sources = mcp?.let { m ->
                        {
                            McpScreen(
                                m, onClose = studioActions.onClose, onNotice = studioActions.onNotice, embedded = true,
                                agents = ags.agents, onMakeAgent = studioActions.onMakeAgent, integrations = sts.integrations,
                                lang = studioLang(), back = { h -> host.BackHandler(true, h) },
                            )
                        }
                    },
                    skills = { platform.StudioSkills() },
                    actions = studioActions,
                    modifier = modifier,
                )
            } else return false
            SettingsPage.ACCOUNT -> if (settingsPage != null) settingsPage(closePage, safety?.let { { settings = SettingsPage.SAFETY } }, modifier) else return false
            null -> return false
        }
        return true
    }

    /** The tab of the Agents hub the open page belongs to; null = not an Agents page (the proposals of ONE agent belong to the roster). */
    fun hubTab(): AgentsHubTab? = when (settings) {
        SettingsPage.AGENTS -> AgentsHubTab.MINE
        SettingsPage.NOW -> AgentsHubTab.NOW
        SettingsPage.CREWS -> AgentsHubTab.CREW
        SettingsPage.PROPOSALS -> if (proposalsAgent == null) AgentsHubTab.PROPOSALS else null
        SettingsPage.STUDIO -> AgentsHubTab.CREATE
        else -> null
    }

    /**
     * A page of the side panel (projects, artifacts, code, scheduled tasks, MCP); false = none open.
     * The Agents pages (the list, Crew, Proposals, Studio) get the hub's tab strip on top: the pages themselves are unchanged.
     */
    @Composable
    fun Page(modifier: Modifier): Boolean {
        val tab = hubTab()
        if (tab == null) return PageBody(modifier)
        val available = when (tab) {
            AgentsHubTab.CREW -> crews != null
            AgentsHubTab.PROPOSALS -> proposalsModel != null
            AgentsHubTab.CREATE -> studio != null && sts != null
            AgentsHubTab.MINE -> true
            AgentsHubTab.NOW -> activity != null
        }
        if (!available) return false
        Column(modifier.then(Modifier.background(io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg))) {
            AgentsHubTabs(
                AgentsHub.tabs(
                    tab, crewsOn = ags.autonomy?.crews == true, crewsAvailable = crews != null, createAvailable = studio != null && sts != null,
                    proposalsOn = ags.autonomy?.proposalsInbox == true, proposalsAvailable = proposalsModel != null,
                    nowAvailable = activity != null && activityState?.activity != null,
                ),
                tab,
            ) { t ->
                when (t) {
                    AgentsHubTab.MINE -> settings = SettingsPage.AGENTS
                    AgentsHubTab.NOW -> settings = SettingsPage.NOW
                    AgentsHubTab.CREW -> { crews?.back(); settings = SettingsPage.CREWS }
                    AgentsHubTab.PROPOSALS -> { proposalsAgent = null; settings = SettingsPage.PROPOSALS }
                    AgentsHubTab.CREATE -> { agentStudio.tab = io.github.enricof64.eri.chat.studio.StudioTab.AGENTS; settings = SettingsPage.STUDIO }
                }
            }
            Box(Modifier.weight(1f)) { PageBody(Modifier.fillMaxSize()) }
        }
        return true
    }

    BoxWithConstraints(Modifier.fillMaxSize()) {
        val expanded = AgentsHubLayout.isWide(maxWidth.value)
        SideEffect { wide = expanded }
        val sideViewer = expanded && viewer.open
        // With an artifact open, the history panel stays only if all three fit.
        val historyPanel = expanded && (!viewer.open || maxWidth >= 1200.dp)
        val panelWidth = if (maxWidth >= 900.dp) 340.dp else 300.dp
        SideEffect { focusOffered = historyPanel }
        val chrome = Modifier.statusBarsPadding().navigationBarsPadding().imePadding()

        @Composable
        fun ChatAndViewer(compact: Boolean, modifier: Modifier) {
            if (sideViewer) {
                Row(modifier.fillMaxSize()) {
                    Pane(compact = compact, modifier = Modifier.weight(1f).fillMaxHeight())
                    VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                    io.github.enricof64.eri.chat.artifacts.ArtifactViewer(platform.artifactViewer, viewer, viewerActions, Modifier.weight(1f).fillMaxHeight())
                }
            } else {
                Pane(compact = compact, modifier = modifier)
            }
        }

        if (historyPanel && focus.on && settings == null) {
            // focus mode: only the conversation (the list comes back from the top bar)
            Box(Modifier.fillMaxSize().then(chrome)) { ChatAndViewer(compact = false, modifier = Modifier.fillMaxSize()) }
        } else if (historyPanel) {
            Row(Modifier.fillMaxSize().then(chrome)) {
                HistoryPane(hs, cs.conversation?.id, appName, sharedAccounts.isNotEmpty(), historyActions, Modifier.width(panelWidth).fillMaxHeight(),
                    userName = userName, agentName = agentNameOf, agents = ags.agents.takeIf { ags.loaded }, agentsFailed = ags.error != null, orbMode = chatOrbMode(cs), orbLink = chatOrbLink(cs, online), spaceBar = spaceBar, showSpace = spaceLabels, needsYou = needsYouSlot, waiting = waitingSlot,
                    crewStudioSafetyInAgents = !expanded)
                VerticalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                // a page of the panel takes the conversation's place
                if (!Page(Modifier.weight(1f).fillMaxHeight())) ChatAndViewer(compact = false, modifier = Modifier.fillMaxHeight())
            }
        } else {
            ModalNavigationDrawer(
                drawerState = drawer,
                gesturesEnabled = DrawerGestures.enabled(sideViewer, drawer.isOpen || drawer.isAnimationRunning),
                drawerContent = {
                    ModalDrawerSheet(drawerContainerColor = io.github.enricof64.eri.ui.theme.BrainTheme.colors.bg, drawerShape = androidx.compose.foundation.shape.RoundedCornerShape(0.dp),
                        modifier = Modifier.width(300.dp)) {
                        HistoryPane(hs, cs.conversation?.id, appName, sharedAccounts.isNotEmpty(), historyActions, Modifier.statusBarsPadding().navigationBarsPadding(),
                            userName = userName, agentName = agentNameOf, agents = ags.agents.takeIf { ags.loaded }, agentsFailed = ags.error != null, orbMode = chatOrbMode(cs), orbLink = chatOrbLink(cs, online), spaceBar = spaceBar, showSpace = spaceLabels, needsYou = needsYouSlot, waiting = waitingSlot,
                            crewStudioSafetyInAgents = !expanded)
                    }
                },
            ) {
                ChatAndViewer(compact = true, modifier = chrome)
            }
            // Phone: a page of the panel covers the chat; back returns to it.
            if (settings != null) Surface(color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxSize()) { Page(chrome) }
            // Phone: the viewer covers the whole screen.
            if (viewer.open && !expanded) {
                Surface(color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxSize()) {
                    io.github.enricof64.eri.chat.artifacts.ArtifactViewer(platform.artifactViewer, viewer, viewerActions, chrome)
                }
            }
        }
        // The full-screen voice mode covers everything (phones and wide windows).
        val v = voiceUi
        if (v != null && voiceExpanded) {
            io.github.enricof64.eri.chat.voice.VoiceModeScreen(
                ui = v,
                agentName = agent?.name?.ifBlank { null } ?: assistantName,
                outputLevel = voiceChat::outputLevel,
                onMinimize = { voiceExpanded = false },
                onMic = voiceChat::tapMic,
                onMute = voiceChat::toggleMute,
                onEnd = voiceChat::end,
                onSpeaker = voiceChat::toggleSpeaker,
            )
        }
    }

    // The picker of the project page's «Collega cartella» or of a chat's «Collega cartella…».
    val pick = folderPick
    val pickerState = pfs?.picker
    if (pick != null && projectFolders != null && pickerState != null) {
        FolderPickerDialog(
            pickerState,
            onBrowse = projectFolders::pickerBrowse,
            onUp = projectFolders::pickerUp,
            onSearch = projectFolders::pickerSearch,
            onChoose = { path -> projectFolders.pickerChoose(path) },
            onRemove = projectFolders::pickerRemove,
            onDone = {
                val chosen = projectFolders.closePicker()
                when (pick) {
                    is FolderPick.Project -> history.setProjectFolders(pick.project, chosen)
                    FolderPick.Chat -> conversation.setFolders(chosen)
                }
                folderPick = null
            },
            onCancel = { projectFolders.closePicker(); folderPick = null },
            onProvider = projectFolders::pickerProvider,
            title = if (pick == FolderPick.Chat) stringResource(Res.string.pf_chat_picker_title) else null,
        )
    }

    temporaryVm?.let { t ->
        val phoneAsk by t.phoneRequest.collectLifecycle()
        phoneAsk?.let { r -> io.github.enricof64.eri.chat.temporary.TemporaryPhoneDialog(r) { allow -> t.answerPhoneRequest(allow) } }
    }
    if (confirmEndTemporary) ConfirmDialog(
        stringResource(Res.string.temp_chat_confirm_title), stringResource(Res.string.temp_chat_confirm_body),
        stringResource(Res.string.temp_chat_confirm_end),
        onDismiss = { confirmEndTemporary = false; afterEndTemporary = null },
        onConfirm = { endTemporary(); confirmEndTemporary = false; afterEndTemporary?.invoke(); afterEndTemporary = null })
    when (val d = dialog) {
        is Dialog.Rename -> RenameDialog(d.conversation.title, onDismiss = { dialog = null }) { t ->
            if (d.fromPane) conversation.rename(t) else history.rename(d.conversation, t)
        }
        is Dialog.Move -> {
            var all by remember(d) { mutableStateOf<List<HistoryProject>?>(null) }
            LaunchedEffect(d) { all = runCatching { history.everyProjects() }.getOrElse { hs.projects } }
            val loading = stringResource(Res.string.settings_loading)
            MoveDialog(
                all.orEmpty().filter { !it.archived }, d.conversation.projectId, onDismiss = { dialog = null },
                status = if (all == null) loading else null,
                canTakeOut = d.conversation.projectId != null || d.conversation.origin != null,
                spaceName = { sid -> spaces?.nameOf(sid) },
            ) { pid -> moveFlow.request(d.conversation, all.orEmpty().firstOrNull { it.id == pid }) }
        }
        is Dialog.Delete -> ConfirmDialog(
            title = stringResource(Res.string.delete_conversation_title),
            text = stringResource(if (d.conversation.shared) Res.string.delete_shared_conversation_text else Res.string.delete_conversation_text, d.conversation.title),
            confirm = stringResource(Res.string.delete),
            onDismiss = { dialog = null },
        ) { if (d.fromPane) conversation.delete() else history.delete(d.conversation) }
        is Dialog.Project -> ProjectDialog(
            d.existing, sharedAccounts, onDismiss = { dialog = null },
            folderField = projectFolders?.let { vm -> { owner, folders, setFolders -> ProjectFoldersEditor(vm, pfs, owner, folders, setFolders) } },
            onSave = { n, desc, instr, icon, color, owner, folders ->
                history.saveProject(d.existing, n, desc, instr, icon, color, owner, folders, dialogAgent)
            },
            agents = ags.agents, assistantName = assistantName, onDefaultAgent = { dialogAgent = it },
        )
        is Dialog.DeleteProject -> ConfirmDialog(
            title = stringResource(Res.string.delete_project),
            text = stringResource(Res.string.delete_project_text, d.project.name),
            confirm = stringResource(Res.string.delete),
            onDismiss = { dialog = null },
        ) { history.deleteProject(d.project) }
        Dialog.PushPrompt -> platform.PushPromptDialog(onDismiss = { dialog = null }, onEnable = {
            dialog = null
            platform.pushRefresh()
        })
        null -> Unit
    }

    agentStudio.Dialogs()

    if (agentPicker) {
        AgentPickerSheet(
            st = ags,
            assistantName = assistantName,
            currentId = cs.agentId,
            onPick = { a ->
                agentPicker = false
                newChatIn(null)
                normal.selectAgent(a?.id)
                a?.let { agents.markUsed(it) }
            },
            onManage = studio?.let { { agentPicker = false; agentStudio.tab = io.github.enricof64.eri.chat.studio.StudioTab.AGENTS; settings = SettingsPage.STUDIO } },
            onDismiss = { agentPicker = false },
            onRetry = { agents.refresh() },
        )
    }

    feedbackFor?.let { mid ->
        FeedbackDialog(
            load = { done -> conversation.loadFeedback(mid, done) },
            send = { note, done -> conversation.sendFeedback(mid, note, done) },
            onNotice = ::toast,
            onDismiss = { feedbackFor = null },
        )
    }
    codeDelete?.let { conv ->
        // a Code conversation: the session (and its workspace) goes, and the chat to the bin
        ConfirmDialog(
            title = stringResource(Res.string.code_delete),
            text = stringResource(Res.string.code_delete_text),
            confirm = stringResource(Res.string.delete),
            onDismiss = { codeDelete = null },
        ) {
            if (codeState?.open != null) code?.delete()
            if (cs.conversation?.id == conv.id) conversation.delete() else history.delete(conv)
        }
    }

    agentStudio.FileDialogs(platform)
}

/** «Cartella Nextcloud» in the project dialog: shown only when the owner's account has the provider. */
@Composable
private fun ProjectFoldersEditor(
    vm: ProjectFoldersViewModel,
    st: ProjectFoldersState?,
    owner: String?,
    folders: List<KnowledgeFolder>,
    setFolders: (List<KnowledgeFolder>) -> Unit,
) {
    // always shown (also for a new project): the picker says how to connect a missing source
    ProjectFolderField(folders, onAdd = { vm.openPicker(owner, folders) }, onRemove = { f -> setFolders(folders - f) })
    st?.picker?.let { p ->
        FolderPickerDialog(
            p,
            onBrowse = vm::pickerBrowse,
            onUp = vm::pickerUp,
            onSearch = vm::pickerSearch,
            onChoose = { path -> vm.pickerChoose(path) },
            onRemove = vm::pickerRemove,
            onDone = { setFolders(vm.closePicker()) },
            onCancel = { vm.closePicker() },
            onProvider = vm::pickerProvider,
        )
    }
}
