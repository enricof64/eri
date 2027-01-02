// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.asPaddingValues
import androidx.compose.foundation.layout.navigationBars
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.animation.ExperimentalSharedTransitionApi
import androidx.compose.animation.SharedTransitionLayout
import androidx.compose.material3.VerticalDivider
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.key
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.grid.GridItemSpan
import androidx.compose.foundation.lazy.grid.rememberLazyGridState
import androidx.compose.foundation.lazy.grid.items as gridItems
import androidx.compose.material.icons.rounded.GridView
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material.icons.rounded.ViewList
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.runtime.saveable.rememberSaveable
import io.github.enricof64.eri.files.BrowseNav
import io.github.enricof64.eri.files.runCatchingCancellable
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import androidx.compose.foundation.pager.HorizontalPager
import androidx.compose.foundation.pager.rememberPagerState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.DocumentScanner
import androidx.compose.material.icons.rounded.Print
import androidx.compose.material.icons.rounded.Share
import androidx.compose.material.icons.rounded.Scanner
import androidx.compose.material.icons.rounded.UploadFile
import androidx.compose.material.icons.rounded.NoteAdd
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.Visibility
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Link
import androidx.compose.material.icons.rounded.MoreVert
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.PushPin
import androidx.compose.material.icons.rounded.People
import androidx.compose.material.icons.outlined.PushPin
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FloatingActionButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.files.BrowseController
import io.github.enricof64.eri.files.FolderLinks
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.EnqueueResult
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.FilePath
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.Capability
import io.github.enricof64.eri.files.FilesGate
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.UploadState
import io.github.enricof64.eri.files.TrashController
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesOffline
import io.github.enricof64.eri.files.OfficePdf
import io.github.enricof64.eri.files.PreviewContent
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.files.PreviewLoader
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SharedFolder
import io.github.enricof64.eri.files.SharedFolders
import io.github.enricof64.eri.files.SpaceRole
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.ui.components.BrainAction
import io.github.enricof64.eri.ui.components.BrainIconAction
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainPushVisibility
import io.github.enricof64.eri.ui.components.BrainTabBar
import io.github.enricof64.eri.ui.components.BrainTopBar
import io.github.enricof64.eri.ui.components.NavSlot
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.material.icons.outlined.Folder
import androidx.compose.material.icons.outlined.People
import androidx.compose.material.icons.outlined.Search
import androidx.compose.foundation.shape.CircleShape
import io.github.enricof64.eri.ui.components.BrainBanner
import io.github.enricof64.eri.ui.components.BrainEmptyState
import io.github.enricof64.eri.ui.components.BrainErrorKind
import io.github.enricof64.eri.ui.components.BrainErrorState
import io.github.enricof64.eri.ui.components.BrainLoading
import io.github.enricof64.eri.ui.components.BrainTone
import io.github.enricof64.eri.ui.components.brainAnimateItem
import io.github.enricof64.eri.ui.components.FileBrowserBackHandler
import io.github.enricof64.eri.ui.components.MarkdownText
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** A file opened for viewing, with the files of its folder it can swipe through. */
data class PreviewRequest(val space: String, val files: List<Entry>, val index: Int)

/** How many rows before the end of the list the next page is asked for. */
private const val PAGING_LOOKAHEAD = 5
/** How long "Undo" stays on screen after a file goes to the trash. */
private const val UNDO_WINDOW_MS = 5_000L

private enum class Tab { FILES, SEARCH, SHARED }

/** ERI Files: File · Cerca · Condivisi (boards 1, 3, 4 of the F5 plan). "Add" is not a tab: it is the "+" of a folder, shown to a person who may write there (S2). */
@OptIn(ExperimentalSharedTransitionApi::class)
@Composable
fun FilesRoot(env: FilesEnv, openAt: String? = null, openInvitations: Boolean = false) {
    UploadPump(env)
    // a tapped invitation notification opens the inbox on the Shared tab
    // the tab, the open folder and the search text survive a rotation and the death of the process (saved as plain text and numbers)
    var tabIndex by rememberSaveable { mutableStateOf(if (openInvitations) Tab.SHARED.ordinal else Tab.FILES.ordinal) }
    val tab = Tab.entries[tabIndex.coerceIn(0, Tab.entries.size - 1)]
    fun selectTab(t: Tab) { tabIndex = t.ordinal }
    var inbox by remember(env, openInvitations) { mutableStateOf(openInvitations) }
    // goes up each time the invitations inbox closes: "Shared" asks the server again, so an accepted offer shows at once
    var sharedEpoch by remember { mutableStateOf(0) }
    var devices by remember(env) { mutableStateOf(false) }
    var preview by remember { mutableStateOf<PreviewRequest?>(null) }
    // reset with the environment: a saved address rebuilds it, and the screens close by themselves
    var server by remember(env) { mutableStateOf(false) }
    var settings by remember(env) { mutableStateOf(false) }
    var about by remember(env) { mutableStateOf(false) }
    var links by remember(env) { mutableStateOf(false) }
    var netDevices by remember(env) { mutableStateOf(false) }
    val ctl = remember(env) { BrowseController(env.repo, env.pins, env.nowMs) }
    // local copies past their time are cleared when the screen opens and about once a day while it stays open
    PeriodicLocalSweep(env.local)
    // the folder stack: restored once into the new controller, then kept up to date; the key keeps one profile's stack from opening in another
    var savedStack by rememberSaveable { mutableStateOf("") }
    val navKey = "${env.demo}|${env.account?.name}|${env.account?.detail}"
    // not keyed by env: false again after a rotation or process death (a new composition), true while the same one switches profile
    var restoreDone by remember { mutableStateOf(false) }
    LaunchedEffect(ctl) {
        if (!restoreDone) { restoreDone = true; ctl.restore(BrowseNav.decode(navKey, savedStack)) }
        ctl.state.map { it.crumbs }.distinctUntilChanged().collect { savedStack = BrowseNav.encode(navKey, it) }
    }
    // DEBUG SEAM (a host passes it only from a debug launch argument): "space/Folder/file.pdf" opens that file, "space/Folder" that folder
    LaunchedEffect(openAt) { if (openAt != null) openDevPath(env, ctl, openAt) { preview = it } }
    OfficeHost(env) {
    BoxWithConstraints(Modifier.fillMaxSize()) {
    // from 840 dp the list and the preview sit side by side (the Shared tab stays full width: it has no preview)
    val pane = FilesGridLogic.isWide(maxWidth.value.toInt()) && tab != Tab.SHARED
    // the picture of the tapped file travels between the list and the preview; the id says which one is open
    SharedTransitionLayout(Modifier.fillMaxSize()) {
    // side by side the list stays in view, so nothing travels
    val paneNow by rememberUpdatedState(pane)
    val share = remember(this) { PreviewShare(this) { if (paneNow) null else preview?.let { it.files.getOrNull(it.index)?.item?.id } } }
    CompositionLocalProvider(LocalPreviewShare provides share) {
    Box(Modifier.fillMaxSize()) {
        Scaffold(
            containerColor = MaterialTheme.colorScheme.background,
            bottomBar = {
                BrainTabBar(
                    listOf(
                        NavSlot(stringResource(Res.string.tab_files), Icons.Outlined.Folder, Icons.Rounded.Folder),
                        NavSlot(stringResource(Res.string.tab_search), Icons.Outlined.Search, Icons.Rounded.Search),
                        NavSlot(stringResource(Res.string.tab_shared), Icons.Outlined.People, Icons.Rounded.People),
                    ),
                    tab.ordinal, { selectTab(Tab.entries[it]) },
                    bottomInset = WindowInsets.navigationBars.asPaddingValues().calculateBottomPadding(),
                )
            },
        ) { pad ->
            Column(Modifier.padding(pad).fillMaxSize()) {
                if (env.demo) Banner(stringResource(Res.string.demo_banner), env.onExitDemo?.let { stringResource(Res.string.exit_demo) to it })
                val tabContent: @Composable () -> Unit = {
                    when (tab) {
                        Tab.FILES -> FilesTab(env, ctl, { server = true }, { selectTab(Tab.SHARED) }, { settings = true }, { about = true }) { preview = it }
                        Tab.SEARCH -> SearchTab(env, { e -> selectTab(Tab.FILES); ctl.pendingFolder = io.github.enricof64.eri.files.Crumb(e.item.space.orEmpty(), e.item.id, e.path, e.item.name) }) { preview = it }
                        Tab.SHARED -> SharedTab(env, sharedEpoch, { space -> selectTab(Tab.FILES); ctl.pendingSpace = space }, { inbox = true }, { devices = true }) { f -> selectTab(Tab.FILES); ctl.pendingShared = f }
                    }
                }
                if (pane) Row(Modifier.fillMaxSize()) {
                    Box(Modifier.weight(0.4f).fillMaxHeight()) { tabContent() }
                    VerticalDivider(color = BrainTheme.colors.line)
                    Box(Modifier.weight(0.6f).fillMaxHeight()) {
                        val open = preview
                        // a new file starts a fresh pager; with none open the pane says what it is for
                        if (open != null) key(open) { PreviewScreen(env, open, embedded = true) { preview = null } }
                        else BrainEmptyState(Icons.Rounded.Description, stringResource(Res.string.pane_empty_title), body = stringResource(Res.string.pane_empty_body), modifier = Modifier.align(Alignment.Center))
                    }
                } else tabContent()
            }
        }
        // the screens that cover the tabs arrive with the shared push motion (a fade when the system asks for reduced motion); the last
        // preview request is kept while it leaves, so the screen does not go blank before it has slid away
        var lastPreview by remember { mutableStateOf<PreviewRequest?>(null) }
        preview?.let { lastPreview = it }
        BrainPushVisibility(preview != null && !pane) { (preview ?: lastPreview)?.let { PreviewScreen(env, it) { preview = null } } }
        BrainPushVisibility(settings) { FilesSettingsScreen(env, { server = true }, { devices = true }, { inbox = true }, { links = true }, { about = true }, { netDevices = true }) { settings = false } }
        BrainPushVisibility(server) { FilesServerScreen(env) { server = false } }
        BrainPushVisibility(links) { MyLinksScreen(env) { links = false } }
        if (about) AboutDialog(env) { about = false }
        BrainPushVisibility(inbox) { InvitationsScreen(env) { inbox = false; sharedEpoch++ } }
        BrainPushVisibility(devices) { DevicesScreen(env) { devices = false } }
        env.devices?.let { de -> BrainPushVisibility(netDevices) { NetDevicesScreen(de) { netDevices = false } } }
    }
    }
    }
    }
    }
}

/** Walks [path] from the spaces list, folder by folder, and opens the last part as a file when it is one. Silent when a part is missing. */
private suspend fun openDevPath(env: FilesEnv, ctl: BrowseController, path: String, open: (PreviewRequest) -> Unit) {
    val parts = path.trim('/').split('/').filter { it.isNotEmpty() }
    val space = (env.repo.spaces() as? FilesLoad.Ready)?.data?.firstOrNull { it.name == parts.firstOrNull() } ?: return
    ctl.openSpace(space)
    for ((i, name) in parts.drop(1).withIndex()) {
        val entries = ctl.state.value.entries
        val e = entries.firstOrNull { it.item.name == name } ?: return
        if (e.item.isDir) ctl.open(e)
        else if (i == parts.size - 2) open(PreviewRequest(space.name, entries.filter { !it.item.isDir }, entries.filter { !it.item.isDir }.indexOf(e)))
    }
}

@Composable
internal fun Banner(text: String, action: Pair<String, () -> Unit>? = null, dismiss: Pair<String, () -> Unit>? = null, tone: BrainTone = BrainTone.Info) {
    BrainBanner(
        tone, text, Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
        action = action?.let { BrainAction(it.first, it.second) }, dismiss = dismiss?.let { BrainAction(it.first, it.second) },
    )
}

@Composable
internal fun offlineText(o: FilesOffline): String {
    val a = FilesFormat.age(o.ageMs)
    val age = when (a.unit) {
        FilesFormat.Unit.NOW -> stringResource(Res.string.age_now)
        FilesFormat.Unit.MINUTES -> stringResource(Res.string.age_minutes, a.n)
        FilesFormat.Unit.HOURS -> stringResource(Res.string.age_hours, a.n)
        FilesFormat.Unit.DAYS -> stringResource(Res.string.age_days, a.n)
    }
    return stringResource(Res.string.offline_banner, age)
}

@Composable
internal fun ErrorBox(e: FilesError, onRetry: (() -> Unit)?) {
    BrainErrorState(
        kind = BrainErrorKind.Server,
        title = stringResource(errorTextResource(e)),
        retry = if (onRetry != null && e.retry != io.github.enricof64.eri.files.Retry.NEVER) BrainAction(stringResource(Res.string.retry), onRetry) else null,
        details = e.code, detailsLabel = stringResource(Res.string.error_details),
    )
}

// ---------------------------------------------------------------------------------------------- board 1: browse

/** Asks for the next page of a folder while [nearEnd] says the end is close, one request at a time; again if a page left the end in view. */
@Composable
private fun AutoPaging(ctl: BrowseController, state: io.github.enricof64.eri.files.BrowseState, nearEnd: () -> Boolean) {
    LaunchedEffect(ctl) {
        snapshotFlow { nearEnd() }.distinctUntilChanged().collect { near ->
            val s = ctl.state.value
            if (near && s.next != null && !s.loading && !s.refreshing) ctl.more()
        }
    }
    LaunchedEffect(state.next, state.loading, state.refreshing, state.entries.size) {
        if (state.next != null && !state.loading && !state.refreshing && nearEnd()) ctl.more()
    }
}

@Composable
private fun FilesTab(env: FilesEnv, ctl: BrowseController, openServer: () -> Unit, openShared: () -> Unit, openSettings: () -> Unit, openAbout: () -> Unit, open: (PreviewRequest) -> Unit) {
    val scope = rememberCoroutineScope()
    val state by ctl.state.collectAsState()
    // the last cached list is shown at once while the server is asked again: no blank screen when the app opens
    var spaces by remember(env) { mutableStateOf<FilesLoad<List<Space>>?>(env.repo.cachedSpaces()?.let { FilesLoad.Ready(it) }) }
    var reload by remember { mutableStateOf(0) }
    LaunchedEffect(env, reload) {
        val fresh = env.repo.spaces()
        // a failed reload keeps the list already known: the roles (and the "+") must not vanish because of one bad moment
        if (fresh !is FilesLoad.Failed || spaces !is FilesLoad.Ready) spaces = fresh
    }
    // a pinned file that changed on the server, or whose download failed, is fetched again (only from a live listing: offline there is nothing to fetch from)
    LaunchedEffect(state.entries, state.offline, state.refreshing) {
        val c = ctl.current ?: return@LaunchedEffect
        // a cached list still being refreshed is not a live listing either
        if (state.offline == null && !state.refreshing && state.entries.isNotEmpty()) refreshPinnedCopies(env.pins, env.local, env.backend, c.space, state.entries, env.nowMs)
    }
    // the capabilities the server states by itself (folder sharing) are asked once per screen; until it answers the action stays hidden
    var capsRev by remember { mutableStateOf(0) }
    LaunchedEffect(env) { env.backend.refreshCapabilities(); capsRev++ }
    // SPEC 1012: links are asked for only inside the folders of a Projects space, and only when the server has them
    LaunchedEffect(spaces, capsRev) {
        val on = Capability.FOLDER_LINKS in env.backend.capabilities
        ctl.linkSpaces = if (on) (spaces as? FilesLoad.Ready)?.data.orEmpty().filter { it.kind == FolderLinks.PROJECTS_KIND }.map { it.name }.toSet() else emptySet()
    }
    val pending = ctl.pendingSpace
    LaunchedEffect(pending, spaces) {
        val s = (spaces as? FilesLoad.Ready)?.data?.firstOrNull { it.name == pending } ?: return@LaunchedEffect
        ctl.pendingSpace = null
        ctl.openSpace(s)
    }
    // a folder another person shared: it is opened as a root of its own, by its id (the tab asked for it)
    val pendingShared = ctl.pendingShared
    LaunchedEffect(pendingShared) { pendingShared?.let { ctl.pendingShared = null; ctl.openShared(it) } }
    // a folder found by the search: opened as a place of its own (the tab asked for it)
    val pendingFolder = ctl.pendingFolder
    LaunchedEffect(pendingFolder) { pendingFolder?.let { ctl.pendingFolder = null; ctl.openFolder(it) } }
    FileBrowserBackHandler(enabled = state.crumbs.isNotEmpty()) { scope.launch { if (!ctl.back()) ctl.closeAll() } }

    // "My public links" needs the capability and no role: the list spans the spaces the person manages
    val linksOn = remember(env, capsRev) { Capability.EXTERNAL_LINKS in env.backend.capabilities }
    var linksOpen by remember { mutableStateOf(false) }
    var sortOpen by remember { mutableStateOf(false) }
    var rootTrash by remember { mutableStateOf<String?>(null) }
    var rootTrashPick by remember { mutableStateOf(false) }
    val trashSpaces = ((spaces as? FilesLoad.Ready)?.data.orEmpty()).filter { !it.folderOnly && FilesGate.allowed(FilesAction.RESTORE_TRASH, env.backend.capabilities, FilesGate.roleOf(it)) }
    var sortReload by remember { mutableStateOf(0) }
    if (state.crumbs.isEmpty()) {
        Box(Modifier.fillMaxSize()) {
            SpacesList(spaces, { reload++ }, openServer, openShared, {
                // the trash is per space: from here a person picks the space (straight in when only one has a trash they can restore from)
                if (trashSpaces.isNotEmpty()) BrainIconAction(Icons.Rounded.Delete, stringResource(Res.string.action_open_trash), { if (trashSpaces.size == 1) rootTrash = trashSpaces.first().name else rootTrashPick = true })
                ProfileButton(env, openSettings, openAbout)
            }, {
                SortEntry(env, sortReload) { sortOpen = true }
                FavouritesBar(env, capsRev) { f -> f.target?.let { t -> scope.launch { ctl.openTarget(t) } } }
                if (linksOn) TextButton({ linksOpen = true }, Modifier.padding(horizontal = 8.dp)) { Icon(Icons.Rounded.Link, null); Text(stringResource(Res.string.action_my_links), Modifier.padding(start = 8.dp)) }
            }) { s -> scope.launch { ctl.openSpace(s) } }
            // the "+" of the spaces list: scan, upload or a new folder, after asking which space
            (spaces as? FilesLoad.Ready)?.let { SpacesAddButton(env, it.data, Modifier.align(Alignment.BottomEnd)) }
        }
        if (linksOpen) MyLinksScreen(env) { linksOpen = false }
        if (sortOpen) SortScreen(env) { sortOpen = false; sortReload++ }
        if (rootTrashPick) TrashSpacePicker(trashSpaces.map { it.name }, { rootTrashPick = false }) { rootTrashPick = false; rootTrash = it }
        rootTrash?.let { name ->
            val sp = trashSpaces.firstOrNull { it.name == name }
            if (sp != null) TrashScreen(env, name, FilesGate.roleOf(sp), { rootTrash = null }) { }
        }
        return
    }
    val crumb = state.crumbs.last()
    // what this person may do HERE: the backend's capabilities and the role in this space (one gate, nothing is shown that would fail)
    val caps = remember(env, capsRev) { env.backend.capabilities }
    // inside a shared folder the app only reads: how a person who sees one folder addresses the PATH of a write is not documented yet
    val sharedRoot = crumb.shared
    val role = if (sharedRoot != null) SharedFolders.ROLE_IN_APP
        else (spaces as? FilesLoad.Ready)?.data?.firstOrNull { it.name == crumb.space }?.let { FilesGate.roleOf(it) } ?: SpaceRole.READ
    fun may(a: FilesAction) = FilesGate.allowed(a, caps, role)
    val writer = remember(env, crumb.space) { WriteController(env.backend, crumb.space, { OpIds.newId() }, { env.nowMs() / 1000 }, env.names) }
    var dialog by remember { mutableStateOf<WriteDialog?>(null) }
    var notice by remember { mutableStateOf<WriteNotice?>(null) }
    // a write error belongs to the folder and the action that raised it: it goes with a change of folder, and by itself after a few seconds
    val folderKey = NoticeRules.folderKey(crumb.space, crumb.path)
    var noticeFolder by remember { mutableStateOf(folderKey) }
    LaunchedEffect(notice) {
        val n = notice ?: return@LaunchedEffect
        noticeFolder = folderKey
        if (NoticeRules.autoClears(n)) { delay(NoticeRules.AUTO_CLEAR_MS); if (notice === n) notice = null }
    }
    LaunchedEffect(folderKey) { if (notice != null && !NoticeRules.belongsTo(noticeFolder, folderKey)) notice = null }
    var addMenu by remember { mutableStateOf(false) }
    var trashOpen by remember { mutableStateOf(false) }
    val siblings = state.entries.map { it.item.name }
    fun write(call: suspend () -> WriteResult) {
        scope.launch {
            when (val r = call()) {
                is WriteResult.Done -> { notice = null; ctl.refresh() }
                is WriteResult.Failed -> notice = WriteNotice.Failed(r.error)
                is WriteResult.Unknown -> { notice = lostAnswer(r.op); ctl.refresh() }
            }
        }
    }
    val uploads = env.uploads
    fun queueFiles(files: List<PickedFile>, skipped: Int = 0) {
        for (f in files) {
            val r = uploads?.enqueue(crumb.space, crumb.path, f.name, f.size, f.ref, siblings)
            if (r is EnqueueResult.Rejected) notice = WriteNotice.Failed(r.error())
            else if (r != null && notice?.let(NoticeRules::autoClears) == true) notice = null
        }
        if (skipped > 0 && notice == null) notice = WriteNotice.PhotosSkipped(skipped)
        env.kickUploads?.invoke()
    }
    val pick = if (uploads != null && may(FilesAction.UPLOAD)) env.local.rememberFilePicker { files -> queueFiles(files) } else null
    // "Upload photos": the system photo picker, into the same queue
    val photos = if (uploads != null && may(FilesAction.UPLOAD)) env.local.rememberPhotoPicker { files, skipped -> queueFiles(files, skipped) } else null
    // "Scan document": the platform's scanner hands back a PDF that goes through the same queue as an upload
    val scan = if (uploads != null && may(FilesAction.UPLOAD)) env.local.rememberDocumentScanner { f ->
        val r = uploads.enqueue(crumb.space, crumb.path, f.name, f.size, f.ref, siblings)
        if (r is EnqueueResult.Rejected) notice = WriteNotice.Failed(r.error())
        env.kickUploads?.invoke()
    } else null
    val netScan = if (uploads != null && may(FilesAction.UPLOAD)) rememberNetScanner(env) { f ->
        val r = uploads.enqueue(crumb.space, crumb.path, f.name, f.size, f.ref, siblings)
        if (r is EnqueueResult.Rejected) notice = WriteNotice.Failed(r.error())
        env.kickUploads?.invoke()
    } else null
    var sharing by remember { mutableStateOf(false) }
    var shareFailed by remember { mutableStateOf(false) }
    // the system share sheet sends the FILE itself: a local copy is made first (a cached one is reused)
    var lastShared by remember { mutableStateOf<FileItem?>(null) }
    fun shareFile(item: FileItem) {
        if (sharing) return // one preparation at a time: a second tap would only start the same download again
        lastShared = item
        sharing = true; shareFailed = false
        scope.launch {
            val h = runCatchingCancellable { env.local.fetch(env.backend, crumb.space, item) {} }.getOrNull()
            sharing = false
            if (h == null || handOff { env.local.share(h, item.name) } != null) shareFailed = true
        }
    }
    // editing office documents: Edit / View in a row's menu, "New document" in the "+"; the editor itself is OfficeHost's
    val office = LocalOfficeLauncher.current
    val officeNew = office != null && env.local.canEditOffice && may(FilesAction.NEW_OFFICE)
    var newOffice by remember { mutableStateOf<io.github.enricof64.eri.files.OfficeEditing.NewKind?>(null) }
    office?.closed?.value?.let { n -> LaunchedEffect(n) { if (n > 0) ctl.refresh() } }
    val canAdd = may(FilesAction.CREATE_FOLDER) || pick != null || photos != null || scan != null || officeNew
    // the demo has no upload queue: the entries are still listed so the menu looks like the real one, and say why they do nothing
    val demoOnly = env.demo && pick == null
    var demoNote by remember { mutableStateOf(false) }
    // saved with the screen (a rotation)
    val listState = rememberLazyListState()
    val haptics = rememberBrainHaptics()
    fun openEntry(e: Entry) {
        if (e.item.isDir) scope.launch { ctl.open(e) }
        else {
            val files = FileKinds.swipeSet(state.entries)
            open(PreviewRequest(crumb.space, files, files.indexOfFirst { it.item.id == e.item.id }.coerceAtLeast(0)))
        }
    }
    // "Moved to trash · Undo" for about five seconds, then "Restored · Open"; a folder still asks first (see WriteDialog.Trash)
    val snackbar = remember { SnackbarHostState() }
    val trashedText = stringResource(Res.string.trash_done)
    val undoText = stringResource(Res.string.trash_undo)
    val restoredText = stringResource(Res.string.trash_restored)
    val openText = stringResource(Res.string.trash_open_item)
    fun trashWithUndo(item: FileItem, path: String) {
        scope.launch {
            when (val r = writer.delete(item, path)) {
                is WriteResult.Failed -> { notice = WriteNotice.Failed(r.error); return@launch }
                is WriteResult.Unknown -> { notice = WriteNotice.Unknown(r.op); ctl.refresh(); return@launch }
                is WriteResult.Done -> { notice = null; ctl.refresh() }
            }
            // a newer snackbar replaces the one on screen; the timer ends this one
            val timer = launch { delay(UNDO_WINDOW_MS); snackbar.currentSnackbarData?.dismiss() }
            val answer = snackbar.showSnackbar(trashedText, undoText, duration = SnackbarDuration.Indefinite)
            timer.cancel()
            if (answer != SnackbarResult.ActionPerformed) return@launch
            val trash = TrashController(env.backend, crumb.space, writer)
            when (val u = trash.undoDelete(path)) {
                is WriteResult.Failed -> notice = WriteNotice.Failed(u.error)
                is WriteResult.Unknown -> notice = WriteNotice.Unknown(u.op)
                is WriteResult.Done -> {
                    ctl.refresh()
                    val back = ctl.state.value.entries.firstOrNull { it.item.id == item.id }
                    val timer2 = launch { delay(UNDO_WINDOW_MS); snackbar.currentSnackbarData?.dismiss() }
                    val a2 = snackbar.showSnackbar(restoredText, if (back != null) openText else null, duration = SnackbarDuration.Indefinite)
                    timer2.cancel()
                    if (a2 == SnackbarResult.ActionPerformed && back != null) openEntry(back)
                }
            }
        }
    }
    fun actionsFor(e: Entry) = EntryActions(
        onRename = if (may(FilesAction.RENAME)) ({ dialog = WriteDialog.Rename(e.item) }) else null,
        onMove = if (may(FilesAction.MOVE)) ({ dialog = WriteDialog.Move(e.item, e.path) }) else null,
        onShare = if (e.item.isDir && may(FilesAction.SHARE_FOLDER)) ({ dialog = WriteDialog.Share(e.item) }) else null,
        onShareLink = if (may(FilesAction.CREATE_EXTERNAL_LINK)) ({ dialog = WriteDialog.ShareLink(e.item) }) else null,
        onFavourite = if (e.item.isDir && may(FilesAction.FAVOURITE)) ({ scope.launch { runCatchingCancellable { env.repo.addFavourite(crumb.space, e.item.id) } } }) else null,
        onTrash = if (may(FilesAction.TRASH_ITEM)) ({ if (e.item.isDir) dialog = WriteDialog.Trash(e.item, e.path) else trashWithUndo(e.item, e.path) }) else null,
        onSystemShare = if (!e.item.isDir && env.local !== NoLocalFiles && may(FilesAction.OPEN)) ({ shareFile(e.item) }) else null,
        onInfo = { dialog = WriteDialog.Info(e) },
        officeMode = officeOffer(env, crumb.space, e.item, role, office),
        onOffice = { m -> office?.open?.invoke(OfficeRequest(crumb.space, e.item, m)) },
        onPin = if (e.item.isDir) null else ({
            haptics.confirm()
            ctl.togglePin(e, crumb.space)
            if (e.item.id in ctl.state.value.pinned) scope.launch { runCatchingCancellable { env.local.fetch(env.backend, crumb.space, e.item) {} } }
            else env.local.forget(crumb.space, e.item.id)
        }),
    )
    // list or grid: automatic (a folder that is mostly pictures opens as a grid), until the person picks one; kept with the screen
    var viewChoice by rememberSaveable { mutableStateOf(FilesGridLogic.CHOICE_AUTO) }
    val grid = FilesGridLogic.useGrid(viewChoice, state.entries)
    val gridState = rememberLazyGridState()
    // the next page is asked for by itself when the end comes within a few rows (no button to press); one request at a time
    AutoPaging(ctl, state) {
        if (grid) FilesGridLogic.nearEnd(gridState.layoutInfo.totalItemsCount, gridState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: -1, PAGING_LOOKAHEAD)
        else FilesGridLogic.nearEnd(listState.layoutInfo.totalItemsCount, listState.layoutInfo.visibleItemsInfo.lastOrNull()?.index ?: -1, PAGING_LOOKAHEAD)
    }
    Box(Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        BrainTopBar(
            crumb.title, onBack = { scope.launch { if (!ctl.back()) ctl.closeAll() } }, backLabel = stringResource(Res.string.back),
            subtitle = crumb.path.ifEmpty { null },
            actions = {
                if (FilesGridLogic.hasPictures(state.entries)) BrainIconAction(
                    if (grid) Icons.Rounded.ViewList else Icons.Rounded.GridView,
                    stringResource(if (grid) Res.string.view_list else Res.string.view_grid), { viewChoice = FilesGridLogic.toggled(grid) },
                )
                // the trash is for those who can restore from it: the entry point of a reader stays hidden
                if (may(FilesAction.RESTORE_TRASH)) BrainIconAction(Icons.Rounded.Delete, stringResource(Res.string.action_open_trash), { trashOpen = true })
                if (linksOn) BrainIconAction(Icons.Rounded.Link, stringResource(Res.string.action_my_links), { linksOpen = true })
            },
        )
        if (sharedRoot != null && sharedRoot.spaceRole == SpaceRole.WRITE) {
            Text(stringResource(Res.string.shared_root_note), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = BrainType.meta, color = BrainTheme.colors.t3)
        }
        AutoSettleWaiting(notice, { op -> writer.settle(op) }) { r ->
            when (r) {
                is WriteResult.Failed -> notice = WriteNotice.Failed(r.error)
                else -> notice = null
            }
            scope.launch { ctl.refresh() }
        }
        notice?.let { n -> WriteNoticeBox(n, { op -> write { writer.settle(op) } }) { notice = null } }
        if (uploads != null) {
            val jobs by uploads.jobs.collectAsState()
            UploadList(
                jobs.filter { it.space == crumb.space && FilePath.parent(it.request.path) == crumb.path && it.state != UploadState.CANCELLED && it.state != UploadState.DONE },
                { id -> scope.launch { uploads.cancel(id) } }, { id -> uploads.retry(id); env.kickUploads?.invoke() }, { id -> uploads.dismiss(id) },
                { id -> if (uploads.keepBoth(id, siblings)) env.kickUploads?.invoke() },
            )
        }
        state.offline?.let { Banner(offlineText(it), tone = BrainTone.Offline) }
        FreshnessLine(state, env.nowMs)
        state.error?.let { ErrorBox(it) { scope.launch { ctl.refresh() } } }
        if (state.loading && state.entries.isEmpty()) BrainLoading(stringResource(Res.string.loading_desc), rows = 5)
        if (!state.loading && state.error == null && state.entries.isEmpty()) {
            BrainEmptyState(
                icon = Icons.Rounded.FolderOpen,
                title = stringResource(Res.string.folder_empty),
                body = if (may(FilesAction.UPLOAD)) stringResource(Res.string.folder_empty_hint) else null,
            )
        }
        if (grid) EntryGrid(
            env, crumb.space, state.entries, state.pinned, gridState, ::actionsFor, ::openEntry,
            header = {
                gridItems(state.links, key = { "link-" + it.id }, span = { GridItemSpan(maxLineSpan) }) { l ->
                    LinkRow(l, { scope.launch { ctl.openLink(l) } }, if (state.linksWritable && may(FilesAction.ADD_LINK)) ({ scope.launch { ctl.removeLink(l)?.let { notice = WriteNotice.Failed(it) } } }) else null)
                }
            },
            footer = {
                if (state.next != null) fullWidthItem("more") {
                    if (state.error == null) BrainLoading(stringResource(Res.string.loading_desc), rows = 1)
                    else TextButton({ scope.launch { ctl.more() } }, Modifier.padding(8.dp)) { Text(stringResource(Res.string.load_more)) }
                }
            },
        ) else LazyColumn(Modifier.fillMaxSize(), listState, contentPadding = PaddingValues(bottom = 88.dp)) {
            // the links of a project folder, above its files: shortcuts to folders that live elsewhere (never part of the tree)
            items(state.links, key = { "link-" + it.id }) { l ->
                LinkRow(l, { scope.launch { ctl.openLink(l) } }, if (state.linksWritable && may(FilesAction.ADD_LINK)) ({ scope.launch { ctl.removeLink(l)?.let { notice = WriteNotice.Failed(it) } } }) else null)
            }
            items(state.entries, key = { it.item.id }) { e ->
                EntryRow(env, crumb.space, e, brainAnimateItem(), pinned = e.item.id in state.pinned, actionsFor(e)) { openEntry(e) }
            }
            // the more-rows skeleton while the next page comes in; if that failed, the button is the way to ask again
            if (state.next != null) item(key = "more") {
                if (state.error == null) BrainLoading(stringResource(Res.string.loading_desc), rows = 1)
                else TextButton({ scope.launch { ctl.more() } }, Modifier.padding(8.dp)) { Text(stringResource(Res.string.load_more)) }
            }
        }
    }
    if (canAdd) Box(Modifier.align(Alignment.BottomEnd).padding(16.dp)) {
        FloatingActionButton({ addMenu = true }, shape = CircleShape, containerColor = BrainTheme.colors.t1, contentColor = BrainTheme.colors.bg) { Icon(Icons.Rounded.Add, stringResource(Res.string.action_add)) }
        DropdownMenu(addMenu, { addMenu = false }) {
            if (pick != null) DropdownMenuItem({ Text(stringResource(Res.string.action_upload)) }, { addMenu = false; pick() }, leadingIcon = { Icon(Icons.Rounded.UploadFile, null) })
            if (photos != null) DropdownMenuItem({ Text(stringResource(Res.string.action_upload_photos)) }, { addMenu = false; photos() }, leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null) })
            if (demoOnly) DropdownMenuItem({ Text(stringResource(Res.string.action_upload)) }, { addMenu = false; demoNote = true }, leadingIcon = { Icon(Icons.Rounded.UploadFile, null) })
            if (demoOnly && scan == null) DropdownMenuItem({ Text(stringResource(Res.string.action_scan_document)) }, { addMenu = false; demoNote = true }, leadingIcon = { Icon(Icons.Rounded.DocumentScanner, null) })
            if (scan != null) DropdownMenuItem({ Text(stringResource(Res.string.action_scan_document)) }, { addMenu = false; scan() }, leadingIcon = { Icon(Icons.Rounded.DocumentScanner, null) })
            if (netScan != null) DropdownMenuItem({ Text(stringResource(Res.string.netscan_title)) }, { addMenu = false; netScan() }, leadingIcon = { Icon(Icons.Rounded.Scanner, null) })
            if ((pick != null || scan != null || netScan != null) && (may(FilesAction.CREATE_FOLDER) || officeNew)) HorizontalDivider()
            if (may(FilesAction.CREATE_FOLDER)) DropdownMenuItem({ Text(stringResource(Res.string.action_new_folder)) }, { addMenu = false; dialog = WriteDialog.NewFolder }, leadingIcon = { Icon(Icons.Rounded.CreateNewFolder, null) })
            if (pick != null && env.local.canStageText) DropdownMenuItem({ Text(stringResource(Res.string.action_new_text_file)) }, { addMenu = false; dialog = WriteDialog.NewTextFile }, leadingIcon = { Icon(Icons.Rounded.NoteAdd, null) })
            if (crumb.id != null && crumb.space in ctl.linkSpaces && may(FilesAction.ADD_LINK)) DropdownMenuItem({ Text(stringResource(Res.string.link_a_folder)) }, { addMenu = false; dialog = WriteDialog.LinkFolder }, leadingIcon = { Icon(Icons.Rounded.Link, null) })
            if (officeNew) for (k in io.github.enricof64.eri.files.OfficeEditing.NewKind.entries) DropdownMenuItem({ Text(stringResource(officeKindName(k))) }, { addMenu = false; newOffice = k }, leadingIcon = { Icon(Icons.Rounded.Description, null) })
        }
    }
    SnackbarHost(snackbar, Modifier.align(Alignment.BottomCenter).padding(bottom = 80.dp)) { d -> Snackbar(d, modifier = Modifier.padding(horizontal = 16.dp)) }
    if (demoNote) AlertDialog({ demoNote = false }, text = { Text(stringResource(Res.string.share_in_demo)) }, confirmButton = { TextButton({ demoNote = false }) { Text(stringResource(Res.string.dialog_ok)) } })
    if (sharing || shareFailed) Box(Modifier.align(Alignment.BottomCenter)) {
        if (sharing) Banner(stringResource(Res.string.share_preparing))
        else Banner(
            stringResource(Res.string.share_failed),
            lastShared?.let { stringResource(Res.string.retry) to { shareFile(it) } },
            stringResource(Res.string.dialog_ok) to { shareFailed = false },
        )
    }
    }
    when (val d = dialog) {
        null -> Unit
        WriteDialog.NewFolder -> NameDialog(stringResource(Res.string.action_new_folder), "", { dialog = null }) { name -> dialog = null; write { writer.mkdir(crumb.path, name, siblings) } }
        is WriteDialog.Rename -> NameDialog(stringResource(Res.string.action_rename), d.item.name, { dialog = null }) { name -> dialog = null; write { writer.rename(d.item, crumb.path, name, siblings) } }
        is WriteDialog.Move -> MoveDialog(env, crumb.space, d.item, d.path, (spaces as? FilesLoad.Ready)?.data.orEmpty(), { dialog = null }) { dest, names ->
            dialog = null
            write { writer.move(d.item, d.path, dest.path, names) }
        }
        WriteDialog.LinkFolder -> LinkFolderDialog(env, (spaces as? FilesLoad.Ready)?.data.orEmpty(), { dialog = null }) { dest, shared ->
            if (shared) dialog = WriteDialog.ConfirmSharedLink(dest)
            else { dialog = null; scope.launch { ctl.addLink(dest)?.let { notice = WriteNotice.Failed(it) } } }
        }
        is WriteDialog.ConfirmSharedLink -> ConfirmDialog(stringResource(Res.string.link_shared_confirm), stringResource(Res.string.link_shared_ok), { dialog = null }) {
            dialog = null; scope.launch { ctl.addLink(d.dest, allowShared = true)?.let { notice = WriteNotice.Failed(it) } }
        }
        is WriteDialog.Share -> FolderShareDialog(env, crumb.space, d.item) { dialog = null }
        is WriteDialog.ShareLink -> ShareLinkDialog(env, crumb.space, listOf(d.item)) { dialog = null }
        is WriteDialog.Info -> InfoSheet(env, crumb.space, d.entry, role) { dialog = null }
        WriteDialog.NewTextFile -> NameDialog(stringResource(Res.string.action_new_text_file), stringResource(Res.string.new_text_file_default), { dialog = null }) { name ->
            dialog = null
            val f = env.local.stageText(name, "\n")
            if (f != null && uploads != null) {
                val r = uploads.enqueue(crumb.space, crumb.path, f.name, f.size, f.ref, siblings)
                if (r is EnqueueResult.Rejected) notice = WriteNotice.Failed(r.error())
                env.kickUploads?.invoke()
            }
        }
        is WriteDialog.Trash -> ConfirmDialog(stringResource(Res.string.trash_confirm, d.item.name), stringResource(Res.string.action_trash), { dialog = null }) { dialog = null; trashWithUndo(d.item, d.path) }
    }
    newOffice?.let { k ->
        NewOfficeDialog(env, crumb.space, crumb.id, k, { newOffice = null }) { made ->
            newOffice = null
            scope.launch { ctl.refresh() }
            office?.open?.invoke(OfficeRequest(crumb.space, made, io.github.enricof64.eri.files.EditMode.EDIT))
        }
    }
    if (trashOpen) TrashScreen(env, crumb.space, role, { trashOpen = false }) { scope.launch { ctl.refresh() } }
    if (linksOpen) MyLinksScreen(env) { linksOpen = false }
    if (uploads != null) {
        val done by uploads.finished.collectAsState()
        LaunchedEffect(done) { if (done > 0) ctl.refresh() }
        // a job that is over leaves the queue (the worker does it too when it ends): rows never pile up
        val queue by uploads.jobs.collectAsState()
        LaunchedEffect(queue) { if (queue.any { it.terminal }) uploads.dismissFinished() }
    }
}

/**
 * Runs the upload queue for as long as ERI Files is on screen, wherever the file was queued (a folder, or the "+" of the spaces list).
 * With a platform worker (kickUploads) the queue runs in the background and this only wakes it; without one it drives the queue itself.
 * A restart puts what was in flight in the "ask the server first" state (once: start() is idempotent).
 */
@Composable
internal fun UploadPump(env: FilesEnv) {
    val uploads = env.uploads ?: return
    LaunchedEffect(uploads) {
        uploads.start()
        if (env.kickUploads != null) { if (uploads.hasPending()) env.kickUploads.invoke(); return@LaunchedEffect }
        uploads.pump()
    }
}

@Composable
private fun SpacesList(load: FilesLoad<List<Space>>?, retry: () -> Unit, openServer: () -> Unit, openShared: () -> Unit, profile: @Composable () -> Unit, belowHeader: @Composable () -> Unit, open: (Space) -> Unit) {
    Column(Modifier.fillMaxSize()) {
        // the title and the profile control are there in every state: also when the server cannot be reached, the way out is one tap away
        BrainTopBar(stringResource(Res.string.spaces_title), actions = { profile() })
        belowHeader()
        when (load) {
            null -> BrainLoading(stringResource(Res.string.loading_desc), rows = 4)
            is FilesLoad.Failed -> Column {
                ErrorBox(load.error, retry)
                // a 404 or an answer that is not the server's JSON is the signature of a wrong address: say so, and offer the setting
                if (load.error is FilesError.NotFound || load.error is FilesError.Decode) Text(stringResource(Res.string.wrong_host_hint), Modifier.padding(horizontal = 24.dp), color = MaterialTheme.colorScheme.onSurfaceVariant)
                TextButton(openServer, Modifier.padding(horizontal = 16.dp)) { Text(stringResource(Res.string.server_settings)) }
            }
            is FilesLoad.Ready -> Column {
                load.offline?.let { Banner(offlineText(it), tone = BrainTone.Offline) }
                if (load.data.none { !it.folderOnly }) {
                    // nothing to open here: say why, and where to go next
                    val onlyShared = load.data.isNotEmpty()
                    BrainEmptyState(
                        icon = Icons.Rounded.FolderOpen,
                        title = stringResource(if (onlyShared) Res.string.spaces_only_shared else Res.string.spaces_none),
                        body = stringResource(if (onlyShared) Res.string.spaces_only_shared_hint else Res.string.spaces_none_hint),
                        primary = if (onlyShared) BrainAction(stringResource(Res.string.tab_shared), openShared) else BrainAction(stringResource(Res.string.server_settings), openServer),
                    )
                }
                LazyColumn {
                    // a space seen only through shared folders has no root to open: its folders are in the Shared tab
                    items(load.data.filter { !it.folderOnly }, key = { it.name }) { s ->
                        BrainListRow(
                            s.name, brainAnimateItem(), meta = roleText(s.spaceRole),
                            leading = { Icon(Icons.Rounded.Folder, null, tint = BrainTheme.colors.t2) },
                            onClick = { open(s) },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun roleText(r: SpaceRole) = stringResource(when (r) { SpaceRole.OWNER -> Res.string.role_owner; SpaceRole.WRITE -> Res.string.role_write; SpaceRole.READ -> Res.string.role_read })

/** What a folder entry can do, as the folder's role and capabilities allow: a null action is not offered. One set serves the row and the grid tile. */
internal class EntryActions(
    val onRename: (() -> Unit)?, val onMove: (() -> Unit)?, val onShare: (() -> Unit)?, val onShareLink: (() -> Unit)?, val onFavourite: (() -> Unit)?,
    val onTrash: (() -> Unit)?, val onSystemShare: (() -> Unit)?, val onInfo: () -> Unit,
    val officeMode: io.github.enricof64.eri.files.EditMode?, val onOffice: (io.github.enricof64.eri.files.EditMode) -> Unit,
    /** Null for a folder (only files are kept offline). */
    val onPin: (() -> Unit)?,
)

/** The items of an entry's menu. [withPin] adds the offline switch (the grid has no pin button; the row has one). */
@Composable
internal fun EntryMenuItems(a: EntryActions, pinned: Boolean, withPin: Boolean, dismiss: () -> Unit) {
    val mode = a.officeMode
    if (mode != null) DropdownMenuItem({ Text(stringResource(if (mode == io.github.enricof64.eri.files.EditMode.EDIT) Res.string.office_edit else Res.string.office_view)) }, { dismiss(); a.onOffice(mode) })
    a.onSystemShare?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.action_share_system)) }, { dismiss(); f() }) }
    a.onShareLink?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.action_share_link)) }, { dismiss(); f() }) }
    a.onShare?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.action_share_folder)) }, { dismiss(); f() }) }
    a.onFavourite?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.favourite_add)) }, { dismiss(); f() }) }
    if (withPin) a.onPin?.let { f -> DropdownMenuItem({ Text(stringResource(if (pinned) Res.string.unpin else Res.string.pin)) }, { dismiss(); f() }) }
    DropdownMenuItem({ Text(stringResource(Res.string.action_info)) }, { dismiss(); a.onInfo() })
    a.onRename?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.action_rename)) }, { dismiss(); f() }) }
    a.onMove?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.action_move)) }, { dismiss(); f() }) }
    a.onTrash?.let { f -> DropdownMenuItem({ Text(stringResource(Res.string.action_trash)) }, { dismiss(); f() }) }
}

/**
 * One row of a folder (a Brain list row): a 40 dp thumbnail or kind icon, the name, size and date below. Every control is 48 dp or more.
 */
@Composable
private fun EntryRow(env: FilesEnv, space: String, e: Entry, modifier: Modifier, pinned: Boolean, actions: EntryActions, onClick: () -> Unit) {
    var menu by remember { mutableStateOf(false) }
    val sub = if (e.item.isDir) "" else fileSummary(e.item.size, e.item.mtime)
    BrainListRow(
        FilesFormat.shortName(e.item.name), modifier, meta = sub.ifEmpty { null }, metaMaxLines = 2, onClick = onClick,
        leading = { FileThumb(env, space, e.item) },
        trailing = {
            Row(verticalAlignment = Alignment.CenterVertically) {
                actions.onPin?.let { onPin ->
                    BrainIconAction(
                        if (pinned) Icons.Rounded.PushPin else Icons.Outlined.PushPin, stringResource(if (pinned) Res.string.unpin else Res.string.pin), onPin,
                        tint = if (pinned) BrainTheme.colors.t1 else BrainTheme.colors.t3,
                    )
                }
                Box {
                    BrainIconAction(Icons.Rounded.MoreVert, stringResource(Res.string.more_actions), { menu = true })
                    DropdownMenu(menu, { menu = false }) { EntryMenuItems(actions, pinned, withPin = false) { menu = false } }
                }
            }
        },
    )
}

// board 3 (search): SearchUi.kt

// ---------------------------------------------------------------------------------------------- shared

@Composable
private fun SharedTab(env: FilesEnv, epoch: Int, openSpace: (String) -> Unit, openInbox: () -> Unit, openDevices: () -> Unit, openFolder: (SharedFolder) -> Unit) {
    var reload by remember { mutableStateOf(0) }
    val spaces by produceState<FilesLoad<List<Space>>?>(null, env, reload, epoch) { value = null; value = env.repo.spaces() }
    when (val s = spaces) {
        null -> BrainLoading(stringResource(Res.string.loading_desc), rows = 4)
        is FilesLoad.Failed -> ErrorBox(s.error) { reload++ }
        is FilesLoad.Ready -> {
            val shared = s.data.filter { it.spaceRole != SpaceRole.OWNER && !it.folderOnly }
            Column {
                InvitationsDoors(env, epoch, openInbox, openDevices)
                Text(stringResource(Res.string.shared_note), Modifier.padding(16.dp), style = BrainType.meta, color = BrainTheme.colors.t3)
                if (shared.isEmpty()) Text(stringResource(Res.string.shared_empty), Modifier.padding(horizontal = 16.dp))
                LazyColumn {
                    items(shared, key = { it.name }) { sp ->
                        BrainListRow(
                            sp.name, brainAnimateItem(), meta = roleText(sp.spaceRole),
                            leading = { Icon(Icons.Rounded.People, null, tint = BrainTheme.colors.t2) },
                            onClick = { openSpace(sp.name) },
                        )
                    }
                    // folders shared one by one: drawn only when the server has the route
                    item { SharedFoldersSection(env, epoch, openFolder) }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------------------------- board 4: preview

private sealed interface PageState {
    data class Loading(val progress: Float?) : PageState
    data class Image(val bitmap: ImageBitmap) : PageState
    data class Text(val text: String, val markdown: Boolean, val truncated: Boolean) : PageState
    data class Office(val doc: OfficeDoc) : PageState
    data class Local(val kind: PreviewKind, val handle: String) : PageState
    /** No renderer here: the details card, with the actions. */
    data class Details(val kind: PreviewKind, val handle: String?) : PageState
    data class Failed(val error: FilesError) : PageState
    /** [inner] is drawn from the phone's own copy, with [notice] above it. */
    data class Noted(val notice: CopyNotice, val inner: PageState) : PageState
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun PreviewScreen(env: FilesEnv, req: PreviewRequest, embedded: Boolean = false, close: () -> Unit) {
    // embedded in the wide layout the folder keeps the Back key (it goes up a folder); the preview closes with its own arrow
    FileBrowserBackHandler(!embedded, close)
    val pager = rememberPagerState(req.index) { req.files.size }
    val current = req.files.getOrNull(pager.currentPage)?.item
    val scope = rememberCoroutineScope()
    var pinTick by remember { mutableStateOf(0) }
    val haptics = rememberBrainHaptics()
    var printing by remember { mutableStateOf<FileItem?>(null) }
    var menuOpen by remember { mutableStateOf(false) }
    var sharing by remember { mutableStateOf(false) }
    var shareFailed by remember { mutableStateOf(false) }
    val office = LocalOfficeLauncher.current
    val officeMode = if (current != null) officeOffer(env, req.space, current, roleInSpace(env, req.space), office) else null
    val pinned = remember(pinTick, current) { current != null && env.pins.all().any { it.space == req.space && it.itemId == current.id } }
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().then(if (embedded) Modifier else Modifier.screenInsets())) {
            val position = PreviewPosition.of(pager.currentPage, req.files.size)
            BrainTopBar(
                current?.name.orEmpty(), onBack = close, backLabel = stringResource(Res.string.back),
                subtitle = position?.let { pluralStringResource(Res.plurals.preview_position, it.second, it.first, it.second) },
                actions = {
                    // visible: Edit (office files) and Share; print and keep-offline live in the overflow menu, which also keeps Edit
                    // the primary action of an office file is the editor (or the viewer for a reader): visible, not only in the menu
                    if (current != null && officeMode != null) BrainIconAction(
                        if (officeMode == io.github.enricof64.eri.files.EditMode.EDIT) Icons.Rounded.Edit else Icons.Rounded.Visibility,
                        stringResource(if (officeMode == io.github.enricof64.eri.files.EditMode.EDIT) Res.string.office_edit else Res.string.office_view),
                        { close(); office?.open?.invoke(OfficeRequest(req.space, current, officeMode)) },
                    )
                    if (current != null && env.local !== NoLocalFiles) BrainIconAction(Icons.Rounded.Share, stringResource(Res.string.share), {
                        if (!sharing) {
                            sharing = true; shareFailed = false
                            scope.launch {
                                val h = runCatchingCancellable { env.local.fetch(env.backend, req.space, current) {} }.getOrNull()
                                sharing = false
                                if (h == null || handOff { env.local.share(h, current.name) } != null) shareFailed = true
                            }
                        }
                    })
                    val canPrint = current != null && canPrintFile(env, current)
                    if (current != null) Box {
                        BrainIconAction(Icons.Rounded.MoreVert, stringResource(Res.string.more_actions), { menuOpen = true })
                        DropdownMenu(menuOpen, { menuOpen = false }) {
                            // the preview closes first: it would show the old content after the editor
                            if (officeMode != null) DropdownMenuItem(
                                { Text(stringResource(if (officeMode == io.github.enricof64.eri.files.EditMode.EDIT) Res.string.office_edit else Res.string.office_view)) },
                                { menuOpen = false; close(); office?.open?.invoke(OfficeRequest(req.space, current, officeMode)) },
                            )
                            if (canPrint) DropdownMenuItem(
                                { Text(stringResource(Res.string.netprint_action)) },
                                { menuOpen = false; printing = current },
                                leadingIcon = { Icon(Icons.Rounded.Print, null) },
                            )
                            DropdownMenuItem(
                                { Text(stringResource(if (pinned) Res.string.unpin else Res.string.pin)) },
                                {
                                    menuOpen = false
                                    val e = req.files[pager.currentPage]
                                    val had = env.pins.all().any { it.space == req.space && it.itemId == current.id }
                                    if (had) { env.pins.remove(req.space, current.id); env.local.forget(req.space, current.id) }
                                    else {
                                        env.pins.put(io.github.enricof64.eri.files.Pin(req.space, current.id, e.path, current.etag, current.size, env.nowMs()))
                                        scope.launch { runCatchingCancellable { env.local.fetch(env.backend, req.space, current) {} } }
                                    }
                                    haptics.confirm()
                                    pinTick++
                                },
                                leadingIcon = { Icon(if (pinned) Icons.Rounded.PushPin else Icons.Outlined.PushPin, null) },
                            )
                        }
                    }
                },
            )
            if (sharing) Banner(stringResource(Res.string.share_preparing))
            if (shareFailed) Banner(stringResource(Res.string.share_failed), dismiss = stringResource(Res.string.upload_dismiss) to { shareFailed = false }, tone = BrainTone.Error)
            HorizontalPager(pager, Modifier.fillMaxSize(), beyondViewportPageCount = 0, key = { req.files[it].item.id }) { page ->
                val pageEntry = req.files[page]
                val pageMode = officeOffer(env, req.space, pageEntry.item, roleInSpace(env, req.space), office)
                PreviewPage(env, req.space, pageEntry, pageEntry.item.id.takeIf { it == req.files.getOrNull(req.index)?.item?.id }, if (pageMode == null) null else OfficeAction(pageMode) { close(); office?.open?.invoke(OfficeRequest(req.space, pageEntry.item, pageMode)) })
            }
        }
    }
    printing?.let { PrintDialog(env, req.space, it) { printing = null } }
}

@Composable
private fun PreviewPage(env: FilesEnv, space: String, entry: Entry, sharedId: String?, officeAction: OfficeAction?) {
    val item = entry.item
    var attempt by remember { mutableStateOf(0) }
    var progress by remember { mutableStateOf<Float?>(null) }
    // an office file first asks the server for the page-for-page PDF (spec 1015); the wait says so
    val preparing = FileKinds.of(item.name) == PreviewKind.OFFICE && env.local.canShow(PreviewKind.PDF) && env.local.canStagePreviewPdf
    val scope = rememberCoroutineScope()
    val state by produceState<PageState>(PageState.Loading(null), item.id, item.etag, attempt) {
        value = PageState.Loading(null)
        value = try {
            // the phone's own copy first when it is of the last known revision; the server second; any copy when the server is away
            OfflinePreview.resolve(
                env.local, space, item,
                remote = { serverPage(env, space, item, preparing) { progress = it } },
                show = { lp -> localPage(lp) },
                keep = { scope.launch { runCatchingCancellable { env.local.fetch(env.backend, space, item) {} } } },
            )
        } catch (e: kotlinx.coroutines.CancellationException) {
            throw e
        } catch (e: Exception) {
            // a FilesError, or what a full disk or the local index throws: a state with a retry, never a crash
            PageState.Failed(e.toFilesError())
        }
    }
    Box(Modifier.fillMaxSize()) { PageBody(env, space, entry, state, progress, preparing, sharedId, officeAction) { attempt++ } }
}

/** The page as the server (or the original on disk) answers it: the one path that asks the network. */
private suspend fun serverPage(env: FilesEnv, space: String, item: FileItem, preparing: Boolean, progress: (Float) -> Unit): PageState {
    val officePdf = if (preparing) officePdfPage(env, space, item) else null
    if (officePdf != null) return officePdf
    return when (val c = PreviewLoader.load(env.backend, space, item)) {
        is PreviewContent.ServerImage -> runCatching { PageState.Image(c.jpeg.decodeToImageBitmap()) }.getOrElse { localOrDetails(env, space, item, PreviewKind.IMAGE, progress) }
        is PreviewContent.Text -> PageState.Text(c.text, c.markdown, c.truncated)
        is PreviewContent.Office -> OfficeBlocks.parse(c.json).let { if (it.blocks.isEmpty()) PageState.Details(PreviewKind.OFFICE, null) else PageState.Office(it) }
        is PreviewContent.LocalFile -> localOrDetails(env, space, item, c.kind, progress)
        PreviewContent.Unknown -> PageState.Details(PreviewKind.UNKNOWN, null)
    }
}

/** A preview from the phone's own copy as a page, with the notice when there is something to say. */
private fun localPage(lp: LocalPreview): PageState {
    val page = when (lp) {
        is LocalPreview.Text -> PageState.Text(lp.text, lp.markdown, lp.truncated)
        is LocalPreview.Doc -> PageState.Office(lp.doc)
        is LocalPreview.File -> if (lp.kind == PreviewKind.PDF || lp.kind == PreviewKind.IMAGE) PageState.Local(lp.kind, lp.handle) else PageState.Details(lp.kind, lp.handle)
    }
    return if (lp.notice == CopyNotice.NONE) page else PageState.Noted(lp.notice, page)
}

@Composable
private fun PageBody(env: FilesEnv, space: String, entry: Entry, s: PageState, progress: Float?, preparing: Boolean, sharedId: String?, officeAction: OfficeAction?, retry: () -> Unit) {
    val item = entry.item
    when (s) {
        is PageState.Loading -> Box(Modifier.fillMaxSize()) { Column(Modifier.align(Alignment.Center).padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            val p = progress
            if (p != null) { LinearProgressIndicator(progress = { p }, Modifier.fillMaxWidth()); Text(stringResource(Res.string.preview_download, (p * 100).toInt())) }
            else { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(if (preparing) Res.string.office_preview_preparing else Res.string.preview_loading)) }
        } }
        is PageState.Image -> ZoomableImage(s.bitmap, item.name, if (sharedId != null) Modifier.sharedThumb(sharedId, preview = true) else Modifier)
        is PageState.Text -> Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp)) {
            if (s.truncated) Text(stringResource(Res.string.preview_truncated), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
            if (s.markdown) MarkdownText(s.text) else SelectionContainer { Text(s.text, style = BrainType.reading.copy(fontFamily = FontFamily.Monospace)) }
        }
        is PageState.Office -> OfficeView(s.doc, officeAction)
        is PageState.Local -> env.local.View(s.kind, s.handle, item.name, Modifier.fillMaxSize())
        is PageState.Details -> DetailsCard(env, space, entry, s.handle, if (s.kind == PreviewKind.OFFICE) officeAction else null)
        is PageState.Failed -> ErrorBox(s.error, retry)
        is PageState.Noted -> Column(Modifier.fillMaxSize()) {
            Banner(stringResource(if (s.notice == CopyNotice.MAYBE_OLD) Res.string.preview_saved_copy_old else Res.string.preview_saved_copy), tone = BrainTone.Offline)
            Box(Modifier.weight(1f).fillMaxWidth()) { PageBody(env, space, entry, s.inner, progress, preparing, sharedId, officeAction, retry) }
        }
    }
}

/**
 * The server's PDF of an office file, kept as a local file and drawn by the PDF viewer; null (the text preview then follows) when the server
 * has none, the platform cannot keep it, or the viewer cannot open it.
 */
private suspend fun officePdfPage(env: FilesEnv, space: String, item: FileItem): PageState? {
    val pdf = OfficePdf.load(env.backend, space, item) ?: return null
    val handle = withContext(Dispatchers.Default) { env.local.stagePreviewPdf(space, item, pdf) } ?: return null
    if (!withContext(Dispatchers.Default) { env.local.canRender(PreviewKind.PDF, handle) }) return null
    return PageState.Local(PreviewKind.PDF, handle)
}

/** The original on disk when the platform can draw this kind; otherwise the details card. A real failure (network) propagates. */
private suspend fun localOrDetails(env: FilesEnv, space: String, item: FileItem, kind: PreviewKind, progress: (Float) -> Unit): PageState {
    if (!env.local.canShow(kind)) return PageState.Details(kind, null)
    val handle = try { env.local.fetch(env.backend, space, item, progress) } catch (e: FilesError.Unsupported) { return PageState.Details(kind, null) }
    if (!withContext(Dispatchers.Default) { env.local.canRender(kind, handle) }) return PageState.Details(kind, handle)
    return PageState.Local(kind, handle)
}

@Composable
private fun DetailsCard(env: FilesEnv, space: String, entry: Entry, handle: String?, officeAction: OfficeAction? = null) {
    val item = entry.item
    var h by remember(item.id, item.etag) { mutableStateOf(handle) }
    var busy by remember(item.id, item.etag) { mutableStateOf(false) }
    var failed by remember(item.id, item.etag) { mutableStateOf(false) }
    // why the hand-off failed when it is more than "the copy could not be made": no app for this file
    var handOffError by remember(item.id, item.etag) { mutableStateOf<FilesError?>(null) }
    var lastAct by remember(item.id, item.etag) { mutableStateOf<((String) -> Unit)?>(null) }
    val scope = rememberCoroutineScope()
    fun withFile(act: (String) -> Unit) {
        if (busy) return // a repeated tap must not start the same download twice
        lastAct = act; busy = true; failed = false; handOffError = null
        scope.launch {
            val ok = h ?: runCatchingCancellable { env.local.fetch(env.backend, space, item) {} }.getOrNull()
            h = ok; busy = false
            if (ok == null) failed = true
            else handOff { act(ok) }?.let { handOffError = it; failed = true }
        }
    }
    Column(Modifier.fillMaxSize().padding(24.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.Center) {
        Icon(Icons.Rounded.Description, null, Modifier.size(96.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(item.name, style = BrainType.listTitle, color = BrainTheme.colors.t1, modifier = Modifier.padding(top = 16.dp))
        if (officeAction != null) {
            // an office file with nothing readable in it: the editor is the way to see it, so it is the one big button
            OfficeNote(officeAction, empty = true)
        } else {
            Text(stringResource(Res.string.preview_cannot), color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
            Text(stringResource(if (env.local !== NoLocalFiles) Res.string.preview_unknown_hint else Res.string.preview_unknown_hint_view), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Column(Modifier.padding(top = 24.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Detail(stringResource(Res.string.details_size), FilesFormat.size(item.size))
            dateText(item.mtime).takeIf { it.isNotEmpty() }?.let { Detail(stringResource(Res.string.details_modified), it) }
            Detail(stringResource(Res.string.details_path), entry.path)
        }
        // Secondary actions: need the original on disk. Offered only when the platform can hold local files.
        Row(Modifier.padding(top = 24.dp), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            if (env.local !== NoLocalFiles) {
                Button({ withFile { env.local.share(it, item.name) } }, enabled = !busy) { Text(stringResource(Res.string.share)) }
                OutlinedButton({ withFile { env.local.openWith(it, item.name) } }, enabled = !busy) { Text(stringResource(Res.string.open_with)) }
            }
        }
        if (busy) Row(Modifier.padding(top = 16.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            androidx.compose.material3.CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
            Text(stringResource(Res.string.share_preparing), style = MaterialTheme.typography.bodyMedium)
        }
        if (failed) Column(Modifier.padding(top = 16.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(handOffError?.let { stringResource(errorTextResource(it)) } ?: stringResource(Res.string.share_failed), color = MaterialTheme.colorScheme.error, style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center)
            // nothing on the phone opens this file: trying again would not change that
            if (handOffError !is FilesError.NoApp) OutlinedButton({ lastAct?.let { withFile(it) } }) { Text(stringResource(Res.string.retry)) }
        }
    }
}

@Composable
private fun Detail(k: String, v: String) {
    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(k, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(v, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun OfficeView(doc: OfficeDoc, action: OfficeAction?) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        // first thing on the page: what this is (text only) and the one thing to do next (open it in the editor)
        if (action != null) item { OfficeNote(action, empty = false) }
        if (doc.truncated) item { Text(stringResource(Res.string.preview_truncated), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant) }
        items(doc.blocks.size) { i ->
            when (val b = doc.blocks[i]) {
                is OfficeBlock.Heading -> Text(b.text, style = if (b.level <= 1) MaterialTheme.typography.headlineSmall else MaterialTheme.typography.titleMedium)
                is OfficeBlock.Para -> Text(b.text, style = MaterialTheme.typography.bodyMedium)
                is OfficeBlock.Item -> Text("•  " + b.text, style = MaterialTheme.typography.bodyMedium)
                is OfficeBlock.Slide -> Text("— ${b.n} —", style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                OfficeBlock.Image -> Text("▢", color = MaterialTheme.colorScheme.onSurfaceVariant)
                is OfficeBlock.Table -> Column(Modifier.horizontalScroll(rememberScrollState())) {
                    if (b.name.isNotEmpty()) Text(b.name, style = MaterialTheme.typography.titleSmall)
                    for (r in b.rows) Row { for (c in r) Text(c, Modifier.padding(end = 16.dp), style = MaterialTheme.typography.bodySmall) }
                }
            }
        }
    }
}

/** What the editor button of an office preview does, and whether it edits or only views. */
internal class OfficeAction(val mode: io.github.enricof64.eri.files.EditMode, val run: () -> Unit)

/**
 * The note on top of an office preview: the preview shows the text only (no layout, colours or images) and the editor shows the real
 * document, so "Edit" (or "View" for a reader) is the one filled button of the page.
 */
@Composable
internal fun OfficeNote(action: OfficeAction, empty: Boolean) {
    val edit = action.mode == io.github.enricof64.eri.files.EditMode.EDIT
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(if (empty) Res.string.office_preview_empty else Res.string.office_preview_note), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center)
        Button(action.run, Modifier.widthIn(min = 160.dp, max = 320.dp).fillMaxWidth().heightIn(min = 56.dp)) { Text(stringResource(if (edit) Res.string.office_edit else Res.string.office_view)) }
    }
}
