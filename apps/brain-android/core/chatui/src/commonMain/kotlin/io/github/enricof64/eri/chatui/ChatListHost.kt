package io.github.enricof64.eri.chatui

import androidx.compose.material3.AlertDialog
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.clickable
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chat.history.HistoryFilter
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.chat.ui.HistoryPane
import io.github.enricof64.eri.chat.ui.HistoryPaneActions
import io.github.enricof64.eri.chatui.more.ChatPage
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_cancel
import io.github.enricof64.eri.chatui.resources.chat_delete
import io.github.enricof64.eri.chatui.resources.chat_delete_body
import io.github.enricof64.eri.chatui.resources.chat_delete_title
import io.github.enricof64.eri.chatui.resources.chat_offline_body
import io.github.enricof64.eri.chatui.resources.chat_title
import io.github.enricof64.eri.chatui.resources.chat_rename
import io.github.enricof64.eri.chatui.resources.chat_save
import io.github.enricof64.eri.chatui.resources.offline_banner_list
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The chat list of ERI Chat on iOS (SPEC 613): Android's [HistoryPane] over the state of [ChatController]. What only iOS has
 * (the panel tiles, the offline banner and the messages waiting, the space filter, the «needs you» card, the rename, delete
 * and move dialogs, the pages Archive / Trash / Settings) is handed to the pane as slots and callbacks.
 */
@Composable
fun ChatListScreen(
    controller: ChatController,
    list: ChatListState,
    panel: ChatPanelHost? = null,
    /** Opens a page of the list menu (archive, trash, settings); null = no menu. */
    onPage: ((ChatPage) -> Unit)? = null,
) {
    val seen by controller.seen.collectAsState()
    val roster by controller.agents.collectAsState()
    val rosterFailed by controller.agentsFailed.collectAsState()
    val needsYou by controller.needsYou.collectAsState()
    val pending by controller.offlinePending.collectAsState()
    val spaceChoice = controller.spaces?.selected?.collectAsState()?.value
    var renaming by remember { mutableStateOf<HistoryConversation?>(null) }
    var deleting by remember { mutableStateOf<HistoryConversation?>(null) }
    var moving by remember { mutableStateOf<HistoryConversation?>(null) }
    val errs = rememberChatErrorTexts()

    if (controller.supportsFilters) LaunchedEffect(controller) { controller.loadAgents() }
    // SPEC 437: a needs-you row that lives only on the web opens it in the browser
    controller.webRequest.collectAsState().value?.let { url ->
        val uri = androidx.compose.ui.platform.LocalUriHandler.current
        LaunchedEffect(url) { runCatching { uri.openUri(url) }; controller.consumeWebRequest() }
    }

    val rows = remember(list.items, spaceChoice) {
        if (spaceChoice == null) list.items else list.items.filter { io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.matches(it, spaceChoice) }
    }
    val sections = remember(rows, list.query) { ChatListSections.of(rows, searching = list.query.isNotBlank()) }
    val offlineBody = stringResource(Res.string.chat_offline_body)
    val state = HistoryState(
        filter = HistoryFilter(category = list.category ?: list.filter.category, scope = list.scope, query = list.query, agents = list.agents),
        pinned = sections.pinned,
        items = sections.recent,
        loading = !list.loaded && list.error == null,
        error = if (list.error != null && list.items.isEmpty()) list.error?.takeIf { it.isNotBlank() } ?: offlineBody else null,
        seen = seen,
        seenBaseline = controller.unreadBaseline,
    )
    val agentNames = remember(roster) { roster.orEmpty().associate { it.id to it.name.ifBlank { it.id } } }
    val library = controller.more != null && onPage != null
    val actions = HistoryPaneActions(
        onNewChat = { controller.newChat() },
        onOpen = controller::openRow,
        onCategory = { c ->
            when (c) {
                null -> controller.setFilter(ChatListFilter.ALL)
                ChatCategory.CHAT -> controller.setFilter(ChatListFilter.CHAT)
                ChatCategory.ASSISTANT -> controller.setFilter(ChatListFilter.VOICE)
                ChatCategory.CODE -> controller.setFilter(ChatListFilter.CODE)
                else -> controller.setCategory(c)
            }
        },
        onAgentsTab = controller::selectAgentsSegment,
        onAgentChip = controller::tapAgentChip,
        onScope = controller::setScope,
        onArchived = { on -> if (on && library) onPage?.invoke(ChatPage.ARCHIVED) },
        onProject = {},
        onQuery = controller::search,
        onLoadMore = {},
        onRetry = controller::refreshList,
        onEditProject = {},
        onDeleteProject = {},
        onRename = { renaming = it },
        onPin = { cv, _ -> controller.pin(cv) },
        onArchive = { cv, _ -> controller.archive(cv) },
        onMove = { moving = it },
        onDelete = { deleting = it },
        onOpenSchedules = null,
        onOpenTrash = if (library) ({ onPage?.invoke(ChatPage.TRASH) }) else null,
        onOpenCode = null,
        onOpenAccount = if (library) ({ onPage?.invoke(ChatPage.SETTINGS) }) else null,
    )
    HistoryPane(
        state = state, selectedId = null, appName = stringResource(Res.string.chat_title), showScope = controller.supportsFilters, actions = actions,
        agentName = { id -> id?.let { agentNames[it] } },
        agents = if (controller.supportsFilters) roster else null, agentsFailed = rosterFailed,
        orbMode = if (list.loaded) io.github.enricof64.eri.ui.components.OrbMode.IDLE else io.github.enricof64.eri.ui.components.OrbMode.THINKING,
        spaceBar = if (controller.spaces?.workSpaces?.value?.isNotEmpty() == true) ({ io.github.enricof64.eri.chatui.spaces.SpaceFilterRow(controller) }) else null,
        needsYou = needsYou?.takeIf { io.github.enricof64.eri.shared.needsyou.NeedsYouRules.shown(it) }?.let { n ->
            { io.github.enricof64.eri.today.NeedsYouCard(n, controller::openNeedsYou) }
        },
        tiles = panel?.let { p -> { p.Tiles() } } ?: {},
        listHead = if (list.fromCache || pending.isNotEmpty() || list.actionError != null) ({
            Column {
                if (list.fromCache) io.github.enricof64.eri.chatui.offline.OfflineBanner(stringResource(Res.string.offline_banner_list))
                io.github.enricof64.eri.chatui.offline.PendingListSection(pending, errs, controller)
                list.actionError?.let { msg ->
                    Text(msg, style = BrainType.bodySmall, color = BrainTheme.colors.rose,
                        modifier = Modifier.fillMaxWidth().clickable(onClick = controller::dismissActionError).padding(horizontal = Space.gutter, vertical = Space.xs))
                }
            }
        }) else null,
        // SPEC §312.6: only where the list has the library; not for a Code session; a work chat does not change space (SPEC §404.2)
        canMove = { cv ->
            controller.more != null && !cv.readOnly && cv.effectiveCategory != ChatCategory.CODE &&
                io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.spaceOf(cv) == null
        },
        anonymousAvatar = true,
    )
    moving?.let { cv -> io.github.enricof64.eri.chatui.more.MoveToProjectDialog(controller, cv, onDismiss = { moving = null }) }
    renaming?.let { cv ->
        var title by remember(cv.id) { mutableStateOf(cv.title) }
        AlertDialog(
            onDismissRequest = { renaming = null },
            title = { Text(stringResource(Res.string.chat_rename)) },
            text = { OutlinedTextField(title, { title = it }, singleLine = true) },
            confirmButton = { TextButton(onClick = { renaming = null; controller.rename(cv, title) }, enabled = title.isNotBlank()) { Text(stringResource(Res.string.chat_save)) } },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
    deleting?.let { cv ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text(stringResource(Res.string.chat_delete_title)) },
            text = { Text(stringResource(Res.string.chat_delete_body)) },
            confirmButton = { TextButton(onClick = { deleting = null; controller.delete(cv) }) { Text(stringResource(Res.string.chat_delete), color = BrainTheme.colors.rose) } },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text(stringResource(Res.string.chat_cancel)) } },
        )
    }
}
