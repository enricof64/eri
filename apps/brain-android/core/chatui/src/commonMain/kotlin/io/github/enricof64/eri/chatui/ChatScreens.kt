package io.github.enricof64.eri.chatui

import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.GraphicEq
import androidx.compose.material.icons.rounded.ContentCopy
import androidx.compose.material.icons.automirrored.rounded.VolumeUp
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import io.github.enricof64.eri.chatui.resources.chat_copy_answer
import io.github.enricof64.eri.chatui.resources.chat_read_aloud
import io.github.enricof64.eri.chatui.resources.chat_read_aloud_stop
import kotlinx.coroutines.delay
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.IosShare
import androidx.compose.material.icons.rounded.ThumbDown
import io.github.enricof64.eri.chatui.extras.FeedbackDialog
import io.github.enricof64.eri.chatui.extras.AssistantAskCard
import androidx.compose.material3.IconButton
import androidx.compose.ui.text.input.ImeAction
import io.github.enricof64.eri.chatui.resources.chat_search_clear
import io.github.enricof64.eri.chatui.resources.chat_search_empty
import io.github.enricof64.eri.chatui.resources.chat_search_hint
import androidx.compose.animation.AnimatedContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material.icons.rounded.Mic
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.Icon
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import kotlinx.coroutines.launch
import io.github.enricof64.eri.chatui.approval.approvalItems
import io.github.enricof64.eri.chatui.offline.pendingItems
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardCapitalization
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.conversation.Waiting
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.ui.components.BrainOutlineIconButton
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * Builds the [ChatController] of a chat screen: strings come from the localised resources, the controller lives as
 * long as the composition and closes its socket when it leaves.
 */
@Composable
fun rememberChatController(
    backend: ChatBackend,
    hello: () -> ClientMessage.Hello,
    voice: ChatVoiceHook? = null,
    /** Where the composer's per-chat model and reasoning choice is kept; null = no model picker, thinking selector, Deep Search or ring. */
    composerPrefs: io.github.enricof64.eri.chatui.composer.ComposerPrefs? = null,
    /** The language of the email card's texts: `it` for Italian, English otherwise. */
    mailLang: String = hello().lang,
    /** The platform's microphone (and pickers) for the composer; null = none. */
    tools: io.github.enricof64.eri.chatui.composer.ComposerTools? = null,
    /** The unlock in front of an approve in the chat (Face ID / passcode on iOS); null = «Deny» only. */
    approvalGate: io.github.enricof64.eri.chatui.code.ApprovalGate? = null,
    /** The offline queue and copy of the active profile (SPEC §392); null = none (ERI Brain's Chat tab). */
    offlineStores: io.github.enricof64.eri.chatui.offline.OfflineStores? = null,
    /** Last-seen times for the list's «unread» dots (the device's storage on iOS); null = kept in memory only. */
    seenStore: ChatSeenStore? = null,
    /** The phone's timer and location for the server's `device_action` (SPEC §400); null = none declared. */
    deviceTools: io.github.enricof64.eri.chatui.phone.ChatDeviceTools? = null,
    /** Where focus mode is remembered (the device's storage on iOS); null = memory only. */
    focusStore: io.github.enricof64.eri.chatui.focus.FocusStore? = null,
    /** Where the list's agent filter is remembered (SPEC §432; the device's storage on iOS); null = memory only. */
    agentFilterStore: io.github.enricof64.eri.shared.history.AgentFilterStore? = null,
): ChatController {
    val scope = rememberCoroutineScope()
    val errs = rememberChatErrorTexts()
    val lost = stringResource(Res.string.chat_connection_lost)
    val failed = stringResource(Res.string.chat_reconnect_failed)
    val replyNotFound = stringResource(Res.string.chat_reply_not_found)
    val controller = remember(backend) {
        ChatController(
            backend = backend,
            scope = scope,
            hello = hello,
            // Never the exception's own text (English, technical, sometimes the server's): a short localised sentence by kind.
            describe = { e -> errs.text(e) },
            describeWhat = { e, at -> errs.text(e, at) },
            describeFrame = { code -> errs.frame(code) },
            connectionLost = lost,
            reconnectFailed = failed,
            replyNotFound = replyNotFound,
            seenStore = seenStore ?: MemoryChatSeenStore(),
            focusStore = focusStore,
            agentFilterStore = agentFilterStore ?: io.github.enricof64.eri.shared.history.MemoryAgentFilterStore(),
            voice = voice,
            composerPrefs = composerPrefs,
            tools = tools,
            approvalGate = approvalGate,
            deviceTools = deviceTools,
            offline = offlineStores?.let { o ->
                io.github.enricof64.eri.chatui.offline.OfflineModel(backend, io.github.enricof64.eri.chatui.offline.PendingStore(o.kv, o.profileId), o.cache, scope, hello)
            },
            mailCards = io.github.enricof64.eri.chatui.mailcard.MailCardRegistry(
                api = { backend.mailCards() },
                now = { kotlin.time.Clock.System.now().toEpochMilliseconds() },
                strings = io.github.enricof64.eri.chatui.mailcard.MailCardStrings.forLanguage(mailLang),
            ),
        )
    }
    DisposableEffect(controller) { onDispose { controller.close() } }
    return controller
}

/** Which short, localised sentence a failure gets. Pure, so it is tested without the resources. */
object ChatErrors {
    fun describe(e: Throwable, auth: String, offline: String, server: String, generic: String): String {
        val api = e as? BrainApiException ?: return generic
        return when {
            api.isAuth -> auth
            api.isNetwork -> offline
            api.status >= 500 -> server
            else -> generic
        }
    }
}

/** ERI Chat: the list of chats, and a conversation over it. The one screen Android and iOS share. */
@Composable
fun ChatRoot(
    controller: ChatController,
    modifier: Modifier = Modifier,
    panel: ChatPanelHost? = null,
    /** What the platform adds to the Settings page (the account card); only used when the backend has the list menu. */
    settings: io.github.enricof64.eri.chatui.more.ChatSettingsHost? = null,
    /** DEBUG SEAM: open this page of the list menu at start. */
    startPage: io.github.enricof64.eri.chatui.more.ChatPage? = null,
) {
    val state by controller.state.collectAsState()
    var page by remember { mutableStateOf(startPage.takeIf { controller.more != null }) }
    LaunchedEffect(controller) { controller.refreshList() }
    // SPEC §392: back in front = send what waits, look again at an offline copy (only where the host has the offline queue)
    val front = io.github.enricof64.eri.chatui.code.rememberAppInFront()
    var wasFront by remember { mutableStateOf(front) }
    LaunchedEffect(front) { if (front && !wasFront) controller.onForeground(); wasFront = front }
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.mailcard.LocalMailCards provides controller.mailCards) {
        Surface(modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
            Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
                AnimatedContent(targetState = state.open, label = "chat-screen") { open ->
                    when {
                        open -> ConversationScreen(controller, state)
                        panel != null && panel.pageOpen -> panel.Page()
                        page != null -> io.github.enricof64.eri.chatui.more.ChatMorePage(page!!, controller, settings, onClose = { page = null })
                        else -> ChatListScreen(controller, state.list, panel, onPage = { page = it })
                    }
                }
            }
        }
    }
}

// ── list ─────────────────────────────────────────────────────────────────────

@Composable
fun ChatListScreen(
    controller: ChatController,
    list: ChatListState,
    panel: ChatPanelHost? = null,
    /** Opens a page of the list menu (archive, trash, settings); null = no menu. */
    onPage: ((io.github.enricof64.eri.chatui.more.ChatPage) -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize()) {
        Row(
            Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.md),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            EriOrb(size = 32.dp, style = OrbStyle.TopBar, animate = false)
            Spacer(Modifier.size(Space.md))
            Text(stringResource(Res.string.chat_title), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.weight(1f))
            BrainOutlineIconButton(Icons.Rounded.Add, stringResource(Res.string.chat_new), onClick = controller::newChat)
            if (onPage != null && controller.more != null) {
                var menu by remember { mutableStateOf(false) }
                Spacer(Modifier.size(Space.sm))
                Box {
                    BrainOutlineIconButton(Icons.Rounded.MoreVert, stringResource(Res.string.more_menu), onClick = { menu = true })
                    androidx.compose.material3.DropdownMenu(menu, { menu = false }) {
                        androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.more_archived)) }, onClick = { menu = false; onPage(io.github.enricof64.eri.chatui.more.ChatPage.ARCHIVED) })
                        androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.more_trash)) }, onClick = { menu = false; onPage(io.github.enricof64.eri.chatui.more.ChatPage.TRASH) })
                        androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.more_settings)) }, onClick = { menu = false; onPage(io.github.enricof64.eri.chatui.more.ChatPage.SETTINGS) })
                    }
                }
            }
        }
        panel?.Tiles()
        // SPEC 437: a needs-you row that lives only on the web opens it in the browser
        controller.webRequest.collectAsState().value?.let { url ->
            val uri = androidx.compose.ui.platform.LocalUriHandler.current
            androidx.compose.runtime.LaunchedEffect(url) { runCatching { uri.openUri(url) }; controller.consumeWebRequest() }
        }
        // SPEC §421: what is waiting for the person, above the list; nothing at all when empty or not offered
        controller.needsYou.collectAsState().value?.takeIf { io.github.enricof64.eri.shared.needsyou.NeedsYouRules.shown(it) }?.let { n ->
            Box(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)) {
                io.github.enricof64.eri.today.NeedsYouCard(n, controller::openNeedsYou)
            }
        }
        if (list.fromCache) io.github.enricof64.eri.chatui.offline.OfflineBanner(stringResource(Res.string.offline_banner_list))
        io.github.enricof64.eri.chatui.offline.PendingListSection(controller.offlinePending.collectAsState().value, rememberChatErrorTexts(), controller)
        if (list.loaded || list.query.isNotEmpty()) SearchField(list.query, controller::search)
        if (controller.supportsFilters) {
            // SPEC 437: «Agents» is a fifth segment (any agent), not a menu; its chips narrow to one agent
            androidx.compose.runtime.LaunchedEffect(Unit) { controller.loadAgents() }
            val roster = controller.agents.collectAsState().value
            val agentsOn = io.github.enricof64.eri.shared.history.AgentsSegment.active(list.agents)
            ChatListFilterBar(if (list.category == null && !agentsOn) list.filter else null, controller::setFilter,
                agentsOn = agentsOn,
                onAgents = if (io.github.enricof64.eri.shared.history.AgentsSegment.offered(roster, list.agents)) controller::selectAgentsSegment else null)
            AgentChipsRow(roster, list.agents, controller::tapAgentChip, rosterFailed = controller.agentsFailed.collectAsState().value)
            // SPEC §404: «All spaces · Personal · Acme» over the one list, only for a person with a work space
            io.github.enricof64.eri.chatui.spaces.SpaceFilterRow(controller)
            var moreFilters by remember { mutableStateOf(false) }
            ChatListMoreFilters(controller, list, moreFilters, onToggle = { moreFilters = !moreFilters })
        }
        list.actionError?.let { msg ->
            Text(msg, style = BrainType.bodySmall, color = c.rose,
                modifier = Modifier.fillMaxWidth().clickable(onClick = controller::dismissActionError).padding(horizontal = Space.gutter, vertical = Space.xs))
        }
        when {
            list.loaded && list.items.isEmpty() && list.agents.isNotEmpty() && !list.searching -> Box(Modifier.fillMaxWidth().padding(Space.xl), contentAlignment = Alignment.Center) {
                Text(agentFilterEmptyText(controller.agents.collectAsState().value, list.agents, list.query).orEmpty(), style = BrainType.bodySmall, color = c.t3)
            }
            list.loaded && list.items.isEmpty() && list.query.isNotBlank() && !list.searching -> Box(Modifier.fillMaxWidth().padding(Space.xl), contentAlignment = Alignment.Center) {
                Text(stringResource(Res.string.chat_search_empty), style = BrainType.bodySmall, color = c.t3)
            }
            list.error != null && list.items.isEmpty() -> ErrorState(
                title = stringResource(if (list.offline) Res.string.chat_offline_title else Res.string.chat_error_title),
                message = list.error?.takeIf { it.isNotBlank() } ?: stringResource(Res.string.chat_offline_body),
                actionLabel = stringResource(Res.string.chat_retry),
                onAction = controller::refreshList,
                modifier = Modifier.padding(top = Space.xxl),
            )
            !list.loaded -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                EriOrb(size = 96.dp, mode = OrbMode.THINKING)
            }
            list.items.isEmpty() -> EmptyList(controller)
            else -> {
                val seen by controller.seen.collectAsState()
                val spaceChoice = controller.spaces?.selected?.collectAsState()?.value
                val rows = remember(list.items, spaceChoice) { if (spaceChoice == null) list.items else list.items.filter { io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.matches(it, spaceChoice) } }
                val sections = remember(rows, list.query) { ChatListSections.of(rows, searching = list.query.isNotBlank()) }
                LazyColumn(Modifier.fillMaxSize()) {
                    // SPEC §390: «Pinned» then «Recent» once something is pinned (a plain list needs no headings)
                    if (sections.titled) item("pinned-head") { ChatListSectionLabel(stringResource(Res.string.list_section_pinned)) }
                    items(sections.pinned, key = { it.id }) { cv -> ConversationRow(cv, controller, controller.isUnread(cv, seen), onClick = { controller.openRow(cv) }) }
                    if (sections.titled && sections.recent.isNotEmpty()) item("recent-head") { ChatListSectionLabel(stringResource(Res.string.list_section_recent)) }
                    items(sections.recent, key = { it.id }) { cv -> ConversationRow(cv, controller, controller.isUnread(cv, seen), onClick = { controller.openRow(cv) }) }
                }
            }
        }
    }
}

@Composable
private fun SearchField(query: String, onQuery: (String) -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs)
            .clip(RoundedCornerShape(14.dp)).background(c.s2).padding(horizontal = Space.md, vertical = Space.sm),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Rounded.Search, null, Modifier.size(18.dp), tint = c.t3)
        Spacer(Modifier.size(Space.sm))
        Box(Modifier.weight(1f)) {
            if (query.isEmpty()) Text(stringResource(Res.string.chat_search_hint), style = BrainType.body, color = c.t3)
            BasicTextField(
                value = query, onValueChange = onQuery, singleLine = true,
                textStyle = BrainType.body.copy(color = c.t1),
                cursorBrush = SolidColor(c.t1),
                keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        if (query.isNotEmpty()) {
            IconButton(onClick = { onQuery("") }, Modifier.size(24.dp)) {
                Icon(Icons.Rounded.Close, stringResource(Res.string.chat_search_clear), Modifier.size(16.dp), tint = c.t3)
            }
        }
    }
}

@Composable
private fun EmptyList(controller: ChatController) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        EriOrb(size = 180.dp, style = OrbStyle.Hero)
        Spacer(Modifier.height(Space.lg))
        Text(stringResource(Res.string.chat_empty_title), style = BrainType.cardTitle, color = c.t1)
        Spacer(Modifier.height(Space.xs))
        Text(stringResource(Res.string.chat_empty_body), style = BrainType.bodySmall, color = c.t3)
        Spacer(Modifier.height(Space.lg))
        TextButton(onClick = controller::newChat) { Text(stringResource(Res.string.chat_new), color = c.t1) }
    }
}

@Composable
private fun ConversationRow(cv: HistoryConversation, controller: ChatController, unread: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    var menu by remember { mutableStateOf(false) }
    var renaming by remember { mutableStateOf(false) }
    var deleting by remember { mutableStateOf(false) }
    var moving by remember { mutableStateOf(false) }
    Row(Modifier.fillMaxWidth().clickable(onClick = onClick).padding(start = Space.gutter, top = Space.md, bottom = Space.md, end = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (cv.pinned) {
                    Icon(Icons.Rounded.PushPin, stringResource(Res.string.chat_pinned), Modifier.size(14.dp), tint = c.t3)
                    Spacer(Modifier.size(Space.xs))
                }
                if (cv.shared) {
                    Icon(Icons.Rounded.Groups, stringResource(Res.string.list_shared), Modifier.size(14.dp), tint = c.t3)
                    Spacer(Modifier.size(Space.xs))
                }
                if (io.github.enricof64.eri.shared.history.AgentFilter.isAgentChat(cv)) {
                    Icon(Icons.Rounded.SmartToy, stringResource(Res.string.list_agent_chat), Modifier.size(14.dp), tint = c.t3)
                    Spacer(Modifier.size(Space.xs))
                }
                Text(cv.title.ifBlank { stringResource(Res.string.chat_untitled) }, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                if (cv.running || unread) {
                    Spacer(Modifier.size(Space.sm))
                    ChatRowDot(cv.running, unread)
                }
            }
            val age = relativeAge(cv.updatedAt)
            val sharedBy = if (cv.shared) stringResource(Res.string.list_shared_by, cv.owner.orEmpty()) else null
            val meta = listOfNotNull(age, sharedBy).joinToString(" · ")
            if (meta.isNotEmpty()) Text(meta, style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = 2.dp))
            io.github.enricof64.eri.chatui.spaces.SpaceChatMarker(cv, controller)
            val sub = cv.preview.ifBlank { cv.summary }
            if (sub.isNotBlank()) Text(sub, style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 2.dp))
        }
        Box {
            IconButton(onClick = { menu = true }, Modifier.size(40.dp)) {
                Icon(Icons.Rounded.MoreVert, stringResource(Res.string.chat_more), Modifier.size(20.dp), tint = c.t3)
            }
            androidx.compose.material3.DropdownMenu(menu, { menu = false }) {
                androidx.compose.material3.DropdownMenuItem(
                    text = { Text(stringResource(if (cv.pinned) Res.string.chat_unpin else Res.string.chat_pin)) },
                    onClick = { menu = false; controller.pin(cv) })
                androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.chat_rename)) }, onClick = { menu = false; renaming = true })
                // SPEC §312.6: only where the list has the library (ERI Chat on iOS); not for a Code session or a chat the person cannot edit
                // a chat does not change space: a work chat has no «Move to project» (SPEC §404.2)
                if (controller.more != null && !cv.readOnly && cv.effectiveCategory != io.github.enricof64.eri.shared.history.ChatCategory.CODE &&
                    io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(cv) == null) {
                    androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.move_to_project)) }, onClick = { menu = false; moving = true })
                }
                androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.chat_archive)) }, onClick = { menu = false; controller.archive(cv) })
                androidx.compose.material3.DropdownMenuItem(text = { Text(stringResource(Res.string.chat_delete), color = c.rose) }, onClick = { menu = false; deleting = true })
            }
        }
    }
    Box(Modifier.fillMaxWidth().padding(horizontal = Space.gutter).height(1.dp).background(c.line))
    if (moving) io.github.enricof64.eri.chatui.more.MoveToProjectDialog(controller, cv, onDismiss = { moving = false })
    if (renaming) {
        var title by remember { mutableStateOf(cv.title) }
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { renaming = false },
            title = { Text(stringResource(Res.string.chat_rename)) },
            text = { androidx.compose.material3.OutlinedTextField(title, { title = it }, singleLine = true) },
            confirmButton = { TextButton(onClick = { renaming = false; controller.rename(cv, title) }, enabled = title.isNotBlank()) { Text(stringResource(Res.string.chat_save)) } },
            dismissButton = { TextButton(onClick = { renaming = false }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
    if (deleting) {
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { deleting = false },
            title = { Text(stringResource(Res.string.chat_delete_title)) },
            text = { Text(stringResource(Res.string.chat_delete_body)) },
            confirmButton = { TextButton(onClick = { deleting = false; controller.delete(cv) }) { Text(stringResource(Res.string.chat_delete), color = c.rose) } },
            dismissButton = { TextButton(onClick = { deleting = false }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}

// ── conversation ─────────────────────────────────────────────────────────────

@Composable
fun ConversationScreen(controller: ChatController, screen: ChatScreenState) {
    val s = screen.conversation
    val c = BrainTheme.colors
    ReadAloudStopOnLeave()
    // a tap on a quote that could not be found even after paging back (another branch, or removed)
    var notShown by remember { mutableStateOf(false) }
    LaunchedEffect(notShown) { if (notShown) { delay(6000); notShown = false } }
    val waiting = controller.pendingHere(controller.offlinePending.collectAsState().value, s)
    // SPEC §404.4: focus mode keeps only the conversation and the message field (and the way back and out)
    val focusOn = controller.focus?.on?.collectAsState()?.value == true
    Column(Modifier.fillMaxSize()) {
        if (focusOn) io.github.enricof64.eri.chatui.focus.FocusBar(controller, onBack = controller::back)
        else ConversationHeader(s, onBack = controller::back, subtitle = { ConversationSubtitle(controller, s) }, trailing = {
            io.github.enricof64.eri.chatui.extras.ExportChatButton(controller, s)
            io.github.enricof64.eri.chatui.focus.FocusToggleButton(controller)
        })
        if (s.offlineCopy && controller.offline != null) io.github.enricof64.eri.chatui.offline.OfflineBanner(stringResource(Res.string.offline_banner_chat))
        if (!focusOn && s.conversation == null && screen.newIn != null) Text(
            screen.newIn, style = BrainType.meta, color = c.t3,
            modifier = Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs),
        )
        Box(Modifier.weight(1f).fillMaxWidth()) {
            when {
                s.error != null && s.messages.isEmpty() -> ErrorState(
                    title = stringResource(if (screen.openOffline) Res.string.chat_offline_title else Res.string.chat_error_title),
                    message = s.error?.takeIf { it.isNotBlank() } ?: stringResource(Res.string.chat_offline_body),
                    actionLabel = stringResource(Res.string.chat_retry),
                    onAction = controller::reload,
                    modifier = Modifier.padding(top = Space.xxl),
                )
                s.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 96.dp, mode = OrbMode.THINKING) }
                s.messages.isEmpty() && waiting.isEmpty() -> Column(Modifier.fillMaxSize(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
                    EriOrb(size = 200.dp, style = OrbStyle.Hero)
                    Spacer(Modifier.height(Space.lg))
                    Text(stringResource(Res.string.chat_greeting), style = BrainType.display, color = c.t1)
                }
                else -> MessageList(controller, s, waiting) { notShown = true }
            }
        }
        // a failure with messages on screen (a branch switch, a regenerate) has no error page: one line above the composer
        s.error?.takeIf { it.isNotBlank() && s.messages.isNotEmpty() }?.let { NoticeLine(it, onDismiss = controller::dismissError) }
        if (notShown) NoticeLine(stringResource(Res.string.chat_reply_not_shown), onDismiss = { notShown = false })
        io.github.enricof64.eri.chatui.approval.ApprovalNoticeLine(controller, remember { io.github.enricof64.eri.chatui.approval.ApprovalStrings.forLanguage(controller.language) })
        ReadOnlyBar(controller, s)
        if (!focusOn) io.github.enricof64.eri.chatui.composer.ComposerControls(controller, s)
        Composer(controller, s, screen.handBack)
    }
}

@Composable
private fun ConversationHeader(s: ConversationState, onBack: () -> Unit, subtitle: @Composable () -> Unit = {}, trailing: @Composable () -> Unit = {}) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm), verticalAlignment = Alignment.CenterVertically) {
        BrainOutlineIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), onClick = onBack)
        Spacer(Modifier.size(Space.md))
        Column(Modifier.weight(1f)) {
            Text(
                s.conversation?.title?.ifBlank { null } ?: stringResource(Res.string.chat_untitled),
                style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
            subtitle()
        }
        trailing()
        // ERI's orb: thinking while a turn runs, idle otherwise
        EriOrb(size = 36.dp, mode = if (ConversationReducer.running(s)) OrbMode.THINKING else OrbMode.IDLE, style = OrbStyle.TopBar)
    }
}

@Composable
private fun MessageList(controller: ChatController, s: ConversationState, waiting: List<io.github.enricof64.eri.chatui.offline.PendingMessage>, onNotShown: () -> Unit) {
    val errs = rememberChatErrorTexts()
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.chat_copy_code),
        copied = stringResource(Res.string.chat_copied),
        code = stringResource(Res.string.chat_code),
    )
    // newest at the bottom: a reversed list stays anchored there while the last answer grows
    // SPEC §312: the approval cards sit under the newest message (first in a reversed list); none on a backend without them
    val approvals by controller.approvals.collectAsState()
    // SPEC §393: the note for the model that repeats an approval's outcome is not drawn (its card shows it)
    val shown = remember(s.messages, approvals.cards) { io.github.enricof64.eri.chat.conversation.ApprovalNotes.visible(s.messages, approvals.cards) }
    val rows = remember(shown) { shown.asReversed() }
    val approvalNow by io.github.enricof64.eri.chatui.approval.rememberApprovalNow(approvals.cards.isNotEmpty())
    val approvalRows = remember(approvals, approvalNow) { approvals.rows(approvalNow).asReversed() }
    val lang = controller.language
    val approvalStrings = remember { io.github.enricof64.eri.chatui.approval.ApprovalStrings.forLanguage(lang) }
    val animations by controller.animations.collectAsState()
    // SPEC §381: edit, reply and the branch switcher; null on a host without them (ERI Brain's Chat tab)
    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    var highlightId by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()
    val actions = if (controller.messageActions) MessageActionsUi(controller, highlightId) { id ->
        // SPEC §390: an older quote is paged in first, then scrolled to
        scope.launch {
            when (val w = controller.revealQuote(id)) {
                is io.github.enricof64.eri.chat.conversation.ReplyQuote.Where.Found -> {
                    // the list is reversed and the approval cards come first; read the messages again, paging may have added some
                    val all = controller.state.value.conversation.messages
                    val vis = io.github.enricof64.eri.chat.conversation.ApprovalNotes.visible(all, approvals.cards)
                    val at = io.github.enricof64.eri.chat.conversation.ApprovalNotes.shiftedIndex(all, vis, w.index)
                    listState.animateScrollToItem(waiting.size + approvalRows.size + (vis.size - 1 - at))
                    highlightId = id; delay(HIGHLIGHT_MS); if (highlightId == id) highlightId = null
                }
                else -> onNotShown()
            }
        }
    } else null
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.approval.LocalChatAnimations provides animations) {
    LazyColumn(Modifier.fillMaxSize(), state = listState, reverseLayout = true, contentPadding = androidx.compose.foundation.layout.PaddingValues(vertical = Space.md)) {
        pendingItems(waiting, errs, controller)
        approvalItems(approvals, approvalRows, controller, approvalStrings, approvalNow)
        items(rows, key = { it.listKey }) { m ->
            when (m.role) {
                // SPEC §312.4: the outcome of an approval is a compact row (also a batch, from the history)
                Role.USER, Role.ASSISTANT -> if (m.outcomes.isNotEmpty()) io.github.enricof64.eri.chatui.approval.ApprovalOutcomeView(m.outcomes,
                    remember { io.github.enricof64.eri.chatui.approval.OutcomeStrings.forLanguage(lang) },
                    Modifier.padding(horizontal = Space.gutter, vertical = Space.xs),
                    progressStrings = remember { io.github.enricof64.eri.chatui.approval.ProgressStrings.forLanguage(lang) }) else MessageRow(m, s, actions) {
                    if (m.role == Role.USER) UserBubble(m, s, actions) else AssistantMessage(m, s, labels, lang, actions, onRetry = controller::retry,
                        // «Regenerate» only under the newest answer of a chat the person can write in
                        onRegenerate = if (m.id == s.messages.lastOrNull()?.id && s.canSend && !ConversationReducer.running(s) && !m.local) ({ controller.regenerate(m) }) else null)
                }
            }
        }
        // SPEC §390: the top of the loaded part; older pages come in as it scrolls into view (hosts with message actions only)
        if (controller.messageActions && s.hasMore && !s.offlineCopy) item("older") { OlderMessagesRow(s.loadingOlder, s.nextBeforeSeq, onLoad = controller::loadOlder) }
    }
    }
}

/** A row of the list: with message actions, swipe right to reply and a flash when a quote led here. */
@Composable
private fun MessageRow(m: UiMessage, s: ConversationState, actions: MessageActionsUi?, content: @Composable () -> Unit) {
    if (actions == null) { content(); return }
    val flash = actions.highlightId == m.id
    val replyable = ReplyQuote.canReply(s, m, editing = actions.controller.drafts.editing.value != null)
    ReplySwipe(enabled = replyable, onReply = { actions.controller.startReply(m) },
        modifier = Modifier.fillMaxWidth().background(if (flash) BrainTheme.colors.s2.copy(alpha = 0.6f) else androidx.compose.ui.graphics.Color.Transparent)) { content() }
}

@Composable
private fun UserBubble(m: UiMessage, s: ConversationState, actions: MessageActionsUi?) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        m.attachments.forEach { io.github.enricof64.eri.chatui.composer.SentAttachmentChip(it) }
        if (m.text.isNotBlank() || m.replyTo != null) Column(
            Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(20.dp)).background(c.s2).padding(horizontal = 14.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            m.replyTo?.let { q -> ReplyQuoteBlock(q, actions?.onOpenQuote) }
            if (m.text.isNotBlank()) Text(m.text, style = BrainType.body, color = c.t1)
        }
        if (actions != null) UserMessageActions(m, actions, s)
    }
}

@Composable
private fun AssistantMessage(m: UiMessage, s: ConversationState, labels: ChatMarkdownLabels, lang: String, actions: MessageActionsUi?, onRetry: () -> Unit, onRegenerate: (() -> Unit)?) {
    val c = BrainTheme.colors
    var feedbackFor by remember { mutableStateOf<String?>(null) }
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.sm)) {
        EriOrb(size = 28.dp, style = OrbStyle.Avatar, animate = m.streaming, mode = if (m.streaming) OrbMode.THINKING else OrbMode.IDLE)
        Spacer(Modifier.size(Space.md))
        Column(Modifier.weight(1f)) {
            m.replyTo?.let { q -> ReplyQuoteBlock(q, actions?.onOpenQuote, Modifier.padding(bottom = Space.xs)) }
            // SPEC §312.5: ONE «Thinking» toggle, ONE «N steps» row (live), the interim text inline, then the final answer
            val timeline = remember(m.steps) { io.github.enricof64.eri.chat.conversation.TurnTimeline.of(m.steps, m.totalMs) }
            if (m.steps.isNotEmpty()) io.github.enricof64.eri.chatui.approval.TurnTimelineView(
                timeline, remember { io.github.enricof64.eri.chatui.approval.TimelineStrings.forLanguage(lang) }, labels,
                stateKey = "steps-" + (m.turnId ?: m.id), live = m.streaming, totalMs = m.totalMs,
                turnStartedAt = if (m.streaming) s.turnStartedAt else 0, modifier = Modifier.padding(bottom = Space.xs),
                progressStrings = remember { io.github.enricof64.eri.chatui.approval.ProgressStrings.forLanguage(lang) })
            when {
                m.isError -> Text(m.text, style = BrainType.body, color = c.rose)
                m.text.isBlank() && m.streaming && timeline.work == null && timeline.texts.isEmpty() -> Text(waitingLabel(m, s), style = BrainType.bodySmall, color = c.t3)
                m.text.isBlank() && m.streaming -> Unit
                else -> ChatMarkdown(m.text, labels, citations = remember(m.sources) { m.sources.map { it.n }.toSet() })
            }
            // SPEC §281: the email ERI prepared; the person's tap on Send is the only way it leaves
            m.mailCard?.let { ref -> io.github.enricof64.eri.chatui.mailcard.MailCardSlotView(ref, Modifier.padding(top = Space.sm)) }
            // SPEC §18: the artifacts of this answer (a chip each, a `ui` card inline); only the host that provides the slot draws them
            io.github.enricof64.eri.chatui.artifacts.LocalArtifactCards.current?.Cards(m, Modifier.padding(top = Space.sm))
            // SPEC §33, §400: the timers ERI started (a card each, with «Cancel» in a chat the person can write in)
            if (actions != null && actions.controller.timersEnabled) m.timers.forEach { t ->
                io.github.enricof64.eri.chatui.phone.TimerCard(t, if (s.conversation?.readOnly == true || s.offlineCopy) null else actions.controller::cancelTimer, Modifier.padding(top = Space.sm))
            }
            // SPEC §22, §391: the questions ERI asked, as tappable chips (the last message of a chat the person can write in)
            if (actions != null) m.ask?.let { ask -> AssistantAskCard(ask, m, s, actions.controller, Modifier.padding(top = Space.sm)) }
            if (!m.streaming && !m.isError) SourcesRow(m.sources, Modifier.padding(top = Space.sm))
            if (m.streaming && s.reattaching) Text(stringResource(Res.string.chat_reattaching), style = BrainType.meta, color = c.t3, modifier = Modifier.padding(top = Space.xs))
            if (!m.streaming && !m.isError && m.text.isNotBlank()) AnswerActions(m.id, m.text, onRegenerate = onRegenerate, lead = if (actions != null) ({ AssistantExtraActions(m, actions, s) }) else null,
                onFeedback = if (actions != null && actions.controller.canReport(m)) ({ feedbackFor = m.id }) else null)
            feedbackFor?.let { mid -> FeedbackDialog(load = { done -> actions?.controller?.loadFeedback(mid, done) }, send = { note, done -> actions?.controller?.sendFeedback(mid, note, done) }, onDismiss = { feedbackFor = null }) }
            if (m.connectionLost) TextButton(onClick = onRetry) { Text(stringResource(Res.string.chat_retry), color = c.t1) }
        }
    }
}

/** The actions under a finished answer, as on Android: Copy, Regenerate (newest answer only), Share. */
@Composable
private fun AnswerActions(id: String, text: String, onRegenerate: (() -> Unit)?, lead: (@Composable () -> Unit)? = null, onFeedback: (() -> Unit)? = null) {
    val c = BrainTheme.colors
    val clipboard = LocalClipboardManager.current
    val share = rememberShareText()
    val readAloud = rememberReadAloud()
    var copied by remember(text) { mutableStateOf(false) }
    LaunchedEffect(copied) { if (copied) { delay(1500); copied = false } }
    Row(Modifier.padding(top = Space.xs), verticalAlignment = Alignment.CenterVertically) {
        lead?.invoke()
        IconButton(onClick = { clipboard.setText(AnnotatedString(text)); copied = true }, Modifier.size(32.dp)) {
            Icon(if (copied) Icons.Rounded.Check else Icons.Rounded.ContentCopy, stringResource(Res.string.chat_copy_answer), Modifier.size(18.dp), tint = c.t3)
        }
        if (onRegenerate != null) IconButton(onClick = onRegenerate, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.Refresh, stringResource(Res.string.chat_regenerate), Modifier.size(18.dp), tint = c.t3)
        }
        readAloud?.let { r ->
            val reading = r.playing.collectAsState().value == id
            IconButton(onClick = { r.toggle(id, text) }, Modifier.size(32.dp)) {
                Icon(if (reading) Icons.Rounded.Stop else Icons.AutoMirrored.Rounded.VolumeUp, stringResource(if (reading) Res.string.chat_read_aloud_stop else Res.string.chat_read_aloud), Modifier.size(18.dp), tint = c.t3)
            }
        }
        IconButton(onClick = { share(text) }, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.IosShare, stringResource(Res.string.chat_share), Modifier.size(18.dp), tint = c.t3)
        }
        // SPEC §152, §391: «Not right» → note + the server's diagnosis
        if (onFeedback != null) IconButton(onClick = onFeedback, Modifier.size(32.dp)) {
            Icon(Icons.Rounded.ThumbDown, stringResource(Res.string.feedback_action), Modifier.size(18.dp), tint = c.t3)
        }
        if (copied) Text(stringResource(Res.string.chat_copied), style = BrainType.meta, color = c.t3)
    }
}

@Composable
private fun waitingLabel(m: UiMessage, s: ConversationState): String {
    s.status?.takeIf { it.isNotBlank() }?.let { return it }
    return stringResource(
        when (StepTimeline.waiting(m.steps, m.reasoning)) {
            Waiting.THINKING -> Res.string.chat_thinking
            Waiting.WORKING -> Res.string.chat_working
            Waiting.WRITING -> Res.string.chat_writing
        },
    )
}

// ── composer ─────────────────────────────────────────────────────────────────

@Composable
private fun Composer(controller: ChatController, s: ConversationState, handBack: String?) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf("") }
    LaunchedEffect(handBack) {
        if (handBack != null) { text = handBack; controller.handBackConsumed() }
    }
    val running = ConversationReducer.running(s)
    // online = the server can answer this chat now (files, dictation and voice need it); canSend also holds for the offline copy, where a message waits in the queue
    val online = s.canSend && !s.loading
    val canSend = (s.canSend || controller.canQueue(s)) && !s.loading
    val attachments by controller.attachments.collectAsState()
    val sendNow = { if (controller.send(text)) text = "" }
    // SPEC §381: the question being edited (its text goes into the field) or the message being replied to
    val editing by controller.drafts.editing.collectAsState()
    val reply by controller.drafts.reply.collectAsState()
    LaunchedEffect(editing?.id) { editing?.let { text = it.text } }
    // dictation: the recognised text goes INTO the field, never sent by itself
    val dictation = controller.dictation
    LaunchedEffect(dictation) { dictation?.texts?.collect { said -> text = io.github.enricof64.eri.chatui.composer.ComposerDictation.insert(text, said) } }
    Column {
    if (editing != null) EditBanner(onCancel = { controller.drafts.cancelEdit(); text = "" }, modifier = Modifier.padding(horizontal = Space.md))
    reply?.let { ReplyChip(it.quote, ReplyQuote.isWhatsApp(s.conversation), onCancel = controller.drafts::cancelReply, modifier = Modifier.padding(horizontal = Space.md, vertical = Space.xs)) }
    if (dictation != null) io.github.enricof64.eri.chatui.composer.DictationStatus(dictation)
    val tools = controller.tools
    if (tools != null) {
        io.github.enricof64.eri.chatui.composer.AttachmentNoticeLine(controller)
        io.github.enricof64.eri.chatui.composer.AttachmentChips(attachments, controller::removeAttachment)
        val pendingFolders by controller.newChatFolders.collectAsState()
        val linked = s.conversation?.knowledgeFolders ?: pendingFolders
        io.github.enricof64.eri.chatui.composer.LinkedFolderChips(linked) { f -> controller.setFolders(linked.filterNot { it == f }) }
        io.github.enricof64.eri.chatui.composer.FolderPickerSheet(controller.folderLink)
    }
    Row(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm), verticalAlignment = Alignment.Bottom) {
        if (tools != null && (tools.canPickPhotos || tools.canTakePhoto || tools.canPickFiles) && online) {
            io.github.enricof64.eri.chatui.composer.AttachButton(controller, tools, enabled = !running && attachments.size < io.github.enricof64.eri.chat.data.AttachmentRules.MAX_FILES)
            Spacer(Modifier.size(Space.sm))
        }
        Box(
            Modifier.weight(1f).clip(RoundedCornerShape(24.dp)).background(c.s2).border(BorderStroke(1.dp, c.line), RoundedCornerShape(24.dp))
                .padding(horizontal = 16.dp, vertical = 11.dp),
        ) {
            if (!canSend) {
                Text(stringResource(Res.string.chat_read_only), style = BrainType.body, color = c.t3)
            } else {
                if (text.isEmpty()) Text(stringResource(if (online) Res.string.chat_composer_hint else Res.string.offline_composer_hint), style = BrainType.body, color = c.t3)
                BasicTextField(
                    value = text, onValueChange = { text = it },
                    textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), maxLines = 6,
                    keyboardOptions = KeyboardOptions(capitalization = KeyboardCapitalization.Sentences),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        if (dictation != null && online && !running) {
            Spacer(Modifier.size(Space.sm))
            io.github.enricof64.eri.chatui.composer.DictationMicButton(dictation)
        }
        val voice = controller.voice
        if (voice != null && !running && text.isBlank() && attachments.isEmpty() && online) {
            Spacer(Modifier.size(Space.sm))
            // with a dictation mic next to it, the voice conversation wears the waveform so the two are told apart
            RoundButton(if (dictation != null) Icons.Rounded.GraphicEq else Icons.Rounded.Mic, stringResource(Res.string.chat_voice), filled = false) { voice.start(s.conversation?.id) }
        } else if (running) {
            Spacer(Modifier.size(Space.sm))
            RoundButton(Icons.Rounded.Stop, stringResource(Res.string.chat_stop), filled = true, onClick = controller::stop)
        } else if (canSend) {
            Spacer(Modifier.size(Space.sm))
            RoundButton(Icons.Rounded.ArrowUpward, stringResource(Res.string.chat_send), filled = true, enabled = text.isNotBlank() || attachments.isNotEmpty(), onClick = sendNow)
        }
    }
    }
}

@Composable
private fun RoundButton(icon: androidx.compose.ui.graphics.vector.ImageVector, description: String, filled: Boolean, enabled: Boolean = true, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val bg = if (filled) c.t1 else c.s2
    Box(
        Modifier.size(44.dp).clip(CircleShape).background(if (enabled) bg else c.s3)
            .then(if (filled) Modifier else Modifier.border(BorderStroke(1.dp, c.line), CircleShape))
            .clickable(enabled = enabled, onClick = onClick).semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (filled && enabled) c.bg else c.t2, modifier = Modifier.size(22.dp)) }
}

/** Shown instead of the chat when there is no profile yet (the onboarding screen replaces this). */
@Composable
fun NoProfileScreen(modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Surface(modifier.fillMaxSize(), color = c.bg) {
        Column(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
            EriOrb(size = 160.dp, style = OrbStyle.Hero)
            Spacer(Modifier.height(Space.lg))
            Text(stringResource(Res.string.chat_no_profile_title), style = BrainType.cardTitle, color = c.t1)
            Spacer(Modifier.height(Space.xs))
            Text(stringResource(Res.string.chat_no_profile_body), style = BrainType.bodySmall, color = c.t3)
        }
    }
}
