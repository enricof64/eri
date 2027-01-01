// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.net.Uri
import android.provider.DocumentsContract
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.progressBarRangeInfo
import androidx.compose.ui.semantics.ProgressBarRangeInfo
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.files.BrowseController
import io.github.enricof64.eri.files.BrowseNav
import io.github.enricof64.eri.files.Entry
import io.github.enricof64.eri.files.FavouriteFolder
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.archive.ops.Clip
import io.github.enricof64.eri.archive.ops.IncomingScan
import io.github.enricof64.eri.filesui.AndroidIncomingFiles
import io.github.enricof64.eri.archive.ops.ClipMode
import io.github.enricof64.eri.archive.ops.ClipSource
import io.github.enricof64.eri.archive.ops.LocalOps
import io.github.enricof64.eri.archive.ops.Paste
import io.github.enricof64.eri.archive.ops.PasteKind
import io.github.enricof64.eri.archive.ops.PastePlan
import io.github.enricof64.eri.archive.ops.PasteTarget
import io.github.enricof64.eri.files.EnqueueResult
import io.github.enricof64.eri.files.OpIds
import io.github.enricof64.eri.files.WriteController
import io.github.enricof64.eri.files.WriteResult
import io.github.enricof64.eri.files.FilesAction
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.archive.upload.UploadWork
import io.github.enricof64.eri.files.FilesLoad
import io.github.enricof64.eri.files.FilesOffline
import io.github.enricof64.eri.files.LinkTarget
import io.github.enricof64.eri.files.SearchReducer
import io.github.enricof64.eri.files.SearchSource
import io.github.enricof64.eri.files.SearchState
import io.github.enricof64.eri.files.SharedFolder
import io.github.enricof64.eri.files.Space
import io.github.enricof64.eri.files.SpaceChoice
import io.github.enricof64.eri.files.SpaceGroup
import io.github.enricof64.eri.files.SpaceRole
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.text.DateFormat
import java.util.Date

/** What the first level shows: the spaces, the favourites and the folders others shared, or why not. */
private sealed interface HomeLoad {
    data object Loading : HomeLoad
    data class Ready(val spaces: List<SpaceChoice>, val favourites: List<FavouriteFolder>, val shared: List<SharedFolder>, val offline: FilesOffline?) : HomeLoad
    data class Failed(val problem: ErifRules.Problem) : HomeLoad
}

/** A transfer in progress: [progress] is 0..1. */
private class Transfer(val name: String, val saving: Boolean, val progress: Float)

/**
 * The ERI Files place (spec 1000, A2): spaces, folders and files with this app's own list, a breadcrumb, sort, search by name, open
 * (downloaded to the app's cache, then handed to a viewer), save to the phone and keep on the phone, with progress; and the write side of A2b:
 * upload (the queue of `:core:files`, which goes on in the background), files sent from another app, and the transfer list.
 * Everything that talks to the server is the Files client of `:core:files`.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun ErifScreen(
    app: ArchiveContainer, back: () -> Unit, account: () -> Unit, transfers: () -> Unit,
    /** Files sent from another app, copied to private storage and waiting for a folder; [dropIncoming] forgets them. */
    incoming: List<IncomingFile> = emptyList(), dropIncoming: () -> Unit = {},
) {
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val profile = profiles.active
    val session = remember(profile) { profile?.let(app::erifSession) }
    if (profile == null || session == null) {
        BackHandler(onBack = back)
        Column(Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.eri_files_title), style = MaterialTheme.typography.headlineSmall)
            Text(stringResource(if (profile == null) R.string.eri_files_not_connected else R.string.eri_files_no_server), style = MaterialTheme.typography.bodyLarge)
            Button(account, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_connect)) }
            OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
        }
        return
    }
    val controller = remember(session) { BrowseController(session.repo, session.pins) { System.currentTimeMillis() } }
    // opened copies past their time (default 7 days since the last use) are cleared at start and about once a day
    io.github.enricof64.eri.filesui.PeriodicLocalSweep(session.host)
    val state by controller.state.collectAsStateWithLifecycle()
    var saved by rememberSaveable(profile.id) { mutableStateOf("") }
    var ready by remember(session) { mutableStateOf(false) }
    var home by remember(session) { mutableStateOf<HomeLoad>(HomeLoad.Loading) }
    var sort by rememberSaveable { mutableStateOf(SortBy.NAME) }
    var hidden by rememberSaveable { mutableStateOf(false) }
    var searching by rememberSaveable { mutableStateOf(false) }
    var query by rememberSaveable { mutableStateOf("") }
    var search by remember { mutableStateOf<SearchState>(SearchState.Idle(0)) }
    var transfer by remember { mutableStateOf<Transfer?>(null) }
    var job by remember { mutableStateOf<Job?>(null) }
    var notice by remember { mutableStateOf<String?>(null) }
    var pendingSave by remember { mutableStateOf<Pair<String, FileItem>?>(null) }
    val crumbs = state.crumbs
    val space = crumbs.lastOrNull()?.space
    // what the person may do HERE: the capabilities of the server and the role in this space, one gate (nothing is shown that would fail)
    val spaceList = (home as? HomeLoad.Ready)?.spaces.orEmpty().mapNotNull { it.space }
    val role = ErifWrite.roleAt(crumbs.lastOrNull(), spaceList)
    val mayUpload = crumbs.isNotEmpty() && ErifWrite.may(FilesAction.UPLOAD, session.backend.capabilities, role)
    val openJobs by session.uploads.jobs.collectAsStateWithLifecycle()
    val finishedUploads by session.uploads.finished.collectAsStateWithLifecycle()

    // read once here: a lookup through LocalContext inside a callback is what lint refuses
    val problemTexts = ErifRules.Problem.entries.associateWith { stringResource(problemRes(it)) }
    val textStopped = stringResource(R.string.erif_stopped)
    val textSaved = stringResource(R.string.erif_saved)
    val textOther = stringResource(R.string.erif_p_other)
    val textQueued = stringResource(R.string.erif_queued)
    val textNameTaken = stringResource(R.string.erif_name_taken)
    val textKept = stringResource(R.string.erif_kept_now)
    val textTooLarge = stringResource(R.string.scan_too_large)
    val textCareful = stringResource(R.string.scan_careful)
    val clip by app.clipboard.collectAsStateWithLifecycle()
    var selecting by remember { mutableStateOf(false) }
    var picked by remember { mutableStateOf(setOf<String>()) }
    var summary by remember { mutableStateOf<OpSummary?>(null) }
    var deleting by remember { mutableStateOf<List<Entry>?>(null) }
    var renaming by remember { mutableStateOf<Entry?>(null) }
    var newFolder by remember { mutableStateOf(false) }
    val caps = session.backend.capabilities
    val mayMove = crumbs.isNotEmpty() && ErifWrite.may(FilesAction.MOVE, caps, role)
    val mayRename = crumbs.isNotEmpty() && ErifWrite.may(FilesAction.RENAME, caps, role)
    val mayDelete = crumbs.isNotEmpty() && ErifWrite.may(FilesAction.TRASH_ITEM, caps, role)
    val mayMkdir = crumbs.isNotEmpty() && ErifWrite.may(FilesAction.CREATE_FOLDER, caps, role)
    fun problemText(e: FilesError): String = problemTexts.getValue(ErifRules.problem(e))

    suspend fun loadHome() {
        home = HomeLoad.Loading
        val spaces = when (val r = session.repo.spaces()) {
            is FilesLoad.Failed -> { home = HomeLoad.Failed(ErifRules.problem(r.error)); return }
            is FilesLoad.Ready -> r
        }
        controller.linkSpaces = spaces.data.filter { it.kind.lowercase() == "projects" }.map { it.name }.toSet()
        val favs = session.repo.favourites().orEmpty()
        val shared = (session.repo.shared() as? FilesLoad.Ready)?.data.orEmpty()
        home = HomeLoad.Ready(ErifRules.spaceRows(spaces.data), favs, shared, spaces.offline)
    }

    LaunchedEffect(session) {
        // the folder stack of before a rotation, or the first level
        val before = BrowseNav.decode(profile.id, saved)
        loadHome()
        if (before.isNotEmpty()) controller.restore(before)
        ready = true
    }
    LaunchedEffect(crumbs, ready) { if (ready) saved = BrowseNav.encode(profile.id, crumbs) }
    // a file that has just been uploaded shows in the folder without a pull
    LaunchedEffect(finishedUploads) { if (ready && finishedUploads > 0 && crumbs.isNotEmpty()) controller.refresh() }

    LaunchedEffect(query, searching, space) {
        if (!searching) return@LaunchedEffect
        val index = withContext(Dispatchers.IO) { session.repo.localIndex() }
        if (query.isBlank()) { search = SearchState.Idle(index.size); return@LaunchedEffect }
        val local = index.search(query, space)
        search = SearchReducer.reduce(query, local, null, index.size)
        delay(300)
        search = SearchReducer.reduce(query, local, session.repo.search(query, space), index.size)
    }

    fun stopTransfer() { job?.cancel() }

    fun leaveSelect() { selecting = false; picked = emptySet() }
    fun writer(sp: String) = WriteController(session.backend, sp, { OpIds.newId() }, { System.currentTimeMillis() / 1000 })
    fun writeSummary(r: List<WriteResult>) {
        val bad = r.count { it !is WriteResult.Done }
        summary = OpSummary(r.size - bad, bad, if (bad > 0) LocalOps.Why.DENIED else null)
        scope.launch { controller.refresh() }
    }

    val siblings = state.entries.map { it.item.name }

    /** The scan of what is about to be queued (spec 1000.7): too large is left out; a program or a script goes on, and is never opened here. Returns the files and the sentence to add. */
    fun screened(files: List<IncomingFile>): Pair<List<IncomingFile>, String> {
        var big = 0
        var careful = 0
        val ok = files.filter { f ->
            val head = if (f.ref.startsWith(AndroidIncomingFiles.FILE_PREFIX)) app.incoming.read(f.ref, 0, IncomingScan.HEAD) else ByteArray(0)
            when (IncomingScan.check(f.name, f.size, head)) {
                IncomingScan.Verdict.TooLarge -> { big++; app.incoming.discard(f.ref); false }
                is IncomingScan.Verdict.Careful -> { careful++; true }
                IncomingScan.Verdict.Ok -> true
            }
        }
        return ok to listOfNotNull(textTooLarge.takeIf { big > 0 }, textCareful.takeIf { careful > 0 }).joinToString(" ")
    }
    /** Puts files at the folder on screen in the upload queue (resumable, it goes on with the app closed). */
    fun upload(files: List<IncomingFile>) {
        val c = crumbs.lastOrNull() ?: return
        notice = null
        var taken = false
        var n = 0
        val (checked, extra) = screened(files)
        for (f in checked) {
            when (session.uploads.enqueue(c.space, c.path, f.name, f.size, f.ref, siblings)) {
                is EnqueueResult.Queued -> n++
                else -> taken = true
            }
        }
        if (n > 0) UploadWork.kick(ctx, profile.id)
        notice = listOf(if (taken) textNameTaken else textQueued, extra).filter { it.isNotEmpty() }.joinToString(" ")
    }

    /** Files sent from another app: a name that is taken is not refused, it gets a number (`report (2).pdf`). */
    fun putIncoming() {
        val c = crumbs.lastOrNull() ?: return
        val (checked, extra) = screened(incoming)
        val n = session.uploads.enqueueIncoming(c.space, c.path, checked, siblings)
        if (n > 0) UploadWork.kick(ctx, profile.id)
        notice = listOf(textQueued, extra).filter { it.isNotEmpty() }.joinToString(" ")
        dropIncoming()
    }

    val pick = if (mayUpload) session.host.rememberFilePicker { picked ->
        upload(picked.map { IncomingFile(it.name, it.size, it.ref) })
    } else null

    /** A file kept on the phone: the pin is the person's word, the copy is fetched now so it is there offline. Unpinning lets the cache clean it. */
    fun toggleKeep(sp: String, e: Entry) {
        controller.togglePin(e, sp)
        if (e.item.id in controller.state.value.pinned) {
            if (transfer != null) return
            job = scope.launch {
                transfer = Transfer(e.item.name, saving = true, progress = 0f)
                try {
                    withContext(Dispatchers.IO) { session.host.fetch(session.backend, sp, e.item) { p -> transfer = Transfer(e.item.name, true, p) } }
                    notice = textKept
                } catch (x: CancellationException) {
                    notice = textStopped
                } catch (x: FilesError) {
                    notice = problemText(x)
                } catch (x: java.io.IOException) {
                    notice = textOther
                } finally { transfer = null }
            }
        } else session.host.forget(sp, e.item.id)
    }

    fun openFile(sp: String, item: FileItem) {
        if (transfer != null) return
        notice = null
        job = scope.launch {
            transfer = Transfer(item.name, saving = false, progress = 0f)
            try {
                val file = withContext(Dispatchers.IO) { fetchToCache(session.backend, sp, item, ctx.cacheDir) { p -> transfer = Transfer(item.name, false, p) } }
                viewFile(ctx, file)
            } catch (e: CancellationException) {
                notice = textStopped
            } catch (e: FilesError) {
                notice = problemText(e)
            } finally {
                transfer = null
            }
        }
    }

    fun saveTo(sp: String, item: FileItem, uri: Uri) {
        if (transfer != null) return
        notice = null
        job = scope.launch {
            transfer = Transfer(item.name, saving = true, progress = 0f)
            var done = false
            try {
                withContext(Dispatchers.IO) {
                    val out = ctx.contentResolver.openOutputStream(uri, "w") ?: throw FilesError.Unreachable("no place to write")
                    out.use { ErifRules.download(session.backend, sp, item, it) { p -> transfer = Transfer(item.name, true, p) } }
                }
                done = true
                notice = textSaved
            } catch (e: CancellationException) {
                notice = textStopped
            } catch (e: FilesError) {
                notice = problemText(e)
            } catch (e: java.io.IOException) {
                notice = textOther
            } finally {
                transfer = null
                // a half-written file is worse than none
                if (!done) withContext(kotlinx.coroutines.NonCancellable + Dispatchers.IO) { runCatching { DocumentsContract.deleteDocument(ctx.contentResolver, uri) } }
            }
        }
    }

    val createDoc = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("*/*")) { uri ->
        val p = pendingSave
        pendingSave = null
        if (uri != null && p != null) saveTo(p.first, p.second, uri)
    }
    fun askSave(sp: String, item: FileItem) { pendingSave = sp to item; createDoc.launch(item.name) }

    val chosen = state.entries.filter { it.item.id in picked }
    fun clipOf(mode: ClipMode) {
        val sp = space ?: return
        app.clipboard.value = Clip(mode, ClipSource.Erif(profile.id, sp, chosen))
        leaveSelect(); summary = null
    }
    val here = crumbs.lastOrNull()
    val pasteTarget = here?.let { PasteTarget.Erif(profile.id, it.space, role, caps, inSharedFolder = it.shared != null) }
    val plan = clip?.let { c -> pasteTarget?.let { Paste.plan(c, it) } }
    fun pasteHere() {
        val c = clip ?: return
        val h = here ?: return
        val p = plan ?: return
        scope.launch {
            summary = null
            when (val src = c.source) {
                is ClipSource.Phone -> if (p.kind == PasteKind.UPLOAD) summary = PasteRunner.upload(ctx, app, session, src, h.space, h.path, siblings, p.originalsStay)
                is ClipSource.Erif -> if (p.kind == PasteKind.ERIF_MOVE) { summary = PasteRunner.erifMove(session, src, h.path, siblings); app.clipboard.value = null }
            }
            controller.refresh()
        }
    }

    BackHandler {
        when {
            selecting -> leaveSelect()
            transfer != null -> stopTransfer()
            searching -> { searching = false; query = "" }
            crumbs.size > 1 -> scope.launch { controller.back() }
            crumbs.isNotEmpty() -> controller.closeAll()
            else -> back()
        }
    }

    Column(Modifier.fillMaxSize().safeDrawingPadding().padding(horizontal = 16.dp, vertical = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            crumbs.lastOrNull()?.title ?: stringResource(R.string.eri_files_title),
            style = MaterialTheme.typography.titleLarge,
            modifier = Modifier.semantics { heading() },
        )
        if (crumbs.size > 1) Breadcrumb(crumbs.map { it.title }) { n -> scope.launch { controller.restore(crumbs.take(n)) } }
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton({
                when {
                    crumbs.size > 1 -> scope.launch { controller.back() }
                    crumbs.isNotEmpty() -> controller.closeAll()
                    else -> back()
                }
            }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(if (crumbs.isEmpty()) R.string.connect_back else R.string.folder_up)) }
            OutlinedButton({ searching = !searching; query = "" }, Modifier.heightIn(min = BigTarget)) {
                Text(stringResource(if (searching) R.string.erif_search_close else R.string.erif_search))
            }
            if (crumbs.isNotEmpty()) {
                OutlinedButton({ sort = if (sort == SortBy.NAME) SortBy.DATE else SortBy.NAME }, Modifier.heightIn(min = BigTarget)) {
                    Text(stringResource(if (sort == SortBy.NAME) R.string.sort_by_date else R.string.sort_by_name))
                }
                OutlinedButton({ hidden = !hidden }, Modifier.heightIn(min = BigTarget)) {
                    Text(stringResource(if (hidden) R.string.hidden_hide else R.string.hidden_show))
                }
            }
            if (crumbs.isNotEmpty() && !selecting) OutlinedButton({ selecting = true; picked = emptySet() }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_select)) }
            if (mayMkdir && !selecting) OutlinedButton({ newFolder = true }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.ops_new_folder)) }
            if (pick != null) Button(pick, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_upload)) }
            OutlinedButton(transfers, Modifier.heightIn(min = BigTarget)) {
                val n = ErifWrite.open(openJobs)
                Text(if (n > 0) pluralStringResource(R.plurals.erif_transfers_n, n, n) else stringResource(R.string.transfers_title))
            }
            OutlinedButton(account, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_account)) }
        }
        if (incoming.isNotEmpty()) IncomingBar(
            incoming, here = mayUpload,
            put = ::putIncoming,
            drop = { incoming.forEach { app.incoming.discard(it.ref) }; dropIncoming() },
        )
        if (searching) {
            OutlinedTextField(
                query, { query = it }, singleLine = true, label = { Text(stringResource(R.string.erif_search)) },
                modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
            )
        }
        notice?.let { Text(it, style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary) }
        summary?.let { Text(summaryText(it), style = MaterialTheme.typography.bodyLarge, color = MaterialTheme.colorScheme.primary) }
        if (crumbs.isNotEmpty()) clip?.let { c -> PasteBar(c.count, c.mode == ClipMode.MOVE, plan ?: PastePlan(PasteKind.NOT_SUPPORTED), ::pasteHere) { app.clipboard.value = null } }
        if (selecting) SelectBar(
            picked.size,
            onCopy = { clipOf(ClipMode.COPY) },
            onMove = if (mayMove) ({ clipOf(ClipMode.MOVE) }) else null,
            onShare = null,
            onDelete = if (mayDelete) ({ deleting = chosen }) else null,
            onRename = if (mayRename && picked.size == 1) ({ renaming = chosen.firstOrNull() }) else null,
            onAll = { picked = ErifRules.arrange(state.entries, sort, hidden).map { it.item.id }.toSet() },
            onCancel = ::leaveSelect,
        )
        transfer?.let { TransferCard(it, ::stopTransfer) }
        val offline = if (searching) null else if (crumbs.isEmpty()) (home as? HomeLoad.Ready)?.offline else state.offline
        offline?.let { OfflineNote(R.string.erif_offline, it) }
        val open: (Entry) -> Unit = { e ->
            if (selecting && !searching) {
                picked = if (e.item.id in picked) picked - e.item.id else picked + e.item.id
            } else if (e.item.isDir) {
                if (searching) { searching = false; query = ""; scope.launch { controller.openTarget(LinkTarget(e.item.space ?: space.orEmpty(), e.item.id, e.item.name)) } }
                else scope.launch { controller.open(e) }
            } else openFile(e.item.space ?: space.orEmpty(), e.item)
        }
        when {
            searching -> SearchList(search, state.pinned, open, { e -> askSave(e.item.space ?: space.orEmpty(), e.item) }) { e -> toggleKeep(e.item.space ?: space.orEmpty(), e) }
            crumbs.isEmpty() -> HomeList(
                home,
                openSpace = { sp -> scope.launch { controller.openSpace(sp) } },
                openFav = { f -> f.target?.let { t -> scope.launch { controller.openTarget(t) } } },
                openShared = { s -> scope.launch { controller.openShared(s) } },
                retry = { scope.launch { loadHome() } },
            )
            else -> FolderList(state, sort, hidden, if (selecting) picked else null, open, { e -> askSave(space.orEmpty(), e.item) }, { e -> toggleKeep(space.orEmpty(), e) }, more = { scope.launch { controller.more() } }, retry = { scope.launch { controller.refresh() } })
        }
    }
    deleting?.let { es ->
        DeleteDialog(es.map { it.item.name }, kind = DeleteKind.ERIF, ok = {
            deleting = null
            val sp = space ?: return@DeleteDialog
            scope.launch { val w = writer(sp); writeSummary(es.map { w.delete(it.item, it.path) }); leaveSelect() }
        }, cancel = { deleting = null })
    }
    renaming?.let { e ->
        NameDialog(R.string.ops_rename, e.item.name, ok = { n ->
            renaming = null
            val c = crumbs.lastOrNull() ?: return@NameDialog
            scope.launch { writeSummary(listOf(writer(c.space).rename(e.item, c.path, n, siblings))); leaveSelect() }
        }, cancel = { renaming = null })
    }
    if (newFolder) NameDialog(R.string.ops_new_folder, "", ok = { n ->
        newFolder = false
        val c = crumbs.lastOrNull() ?: return@NameDialog
        scope.launch { writeSummary(listOf(writer(c.space).mkdir(c.path, n, siblings))) }
    }, cancel = { newFolder = false })
}

private fun problemRes(p: ErifRules.Problem): Int = when (p) {
    ErifRules.Problem.SIGN_IN -> R.string.erif_p_sign_in
    ErifRules.Problem.DENIED -> R.string.erif_p_denied
    ErifRules.Problem.NOT_FOUND -> R.string.erif_p_not_found
    ErifRules.Problem.NO_CONNECTION -> R.string.erif_p_no_connection
    ErifRules.Problem.BUSY -> R.string.erif_p_busy
    ErifRules.Problem.TOO_LARGE -> R.string.erif_p_too_large
    ErifRules.Problem.OTHER -> R.string.erif_p_other
}

/** To the app's cache (never into Download: that folder is sent to the server). A copy already there with the right size is reused. */
private suspend fun fetchToCache(backend: io.github.enricof64.eri.files.FilesBackend, space: String, item: FileItem, cache: File, onProgress: (Float) -> Unit): File {
    val dir = File(cache, "server-downloads").apply { mkdirs() }
    val target = File(dir, ErifRules.cacheName(item))
    if (target.isFile && target.length() == item.size) { onProgress(1f); return target }
    val tmp = File(dir, target.name + ".part")
    try {
        tmp.outputStream().use { ErifRules.download(backend, space, item, it, onProgress) }
        if (!tmp.renameTo(target)) throw java.io.IOException("rename")
    } catch (e: Throwable) {
        tmp.delete()
        throw e
    }
    return target
}

@Composable
private fun OfflineNote(res: Int, o: FilesOffline) {
    val (unit, n) = ErifRules.age(o.ageMs)
    val age = pluralStringResource(
        when (unit) {
            ErifRules.AgeUnit.MINUTES -> R.plurals.erif_age_minutes
            ErifRules.AgeUnit.HOURS -> R.plurals.erif_age_hours
            ErifRules.AgeUnit.DAYS -> R.plurals.erif_age_days
        },
        n, n,
    )
    Text(stringResource(res, age), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
}

/** The folders above, each a button that goes there; wraps at large font sizes. */
@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Breadcrumb(titles: List<String>, go: (Int) -> Unit) {
    val desc = stringResource(R.string.erif_path)
    FlowRow(Modifier.semantics { contentDescription = desc }, horizontalArrangement = Arrangement.spacedBy(4.dp)) {
        titles.forEachIndexed { i, t ->
            TextButton({ go(i + 1) }, Modifier.heightIn(min = BigTarget), enabled = i < titles.lastIndex) { Text(if (i < titles.lastIndex) "$t /" else t) }
        }
    }
}

@Composable
private fun TransferCard(t: Transfer, stop: () -> Unit) {
    val percent = (t.progress * 100).toInt().coerceIn(0, 100)
    val pct = stringResource(R.string.erif_percent, percent)
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(stringResource(if (t.saving) R.string.erif_saving else R.string.erif_opening, t.name), style = MaterialTheme.typography.bodyLarge)
        LinearProgressIndicator(
            progress = { t.progress },
            modifier = Modifier.fillMaxWidth().semantics { contentDescription = pct; progressBarRangeInfo = ProgressBarRangeInfo(t.progress, 0f..1f) },
        )
        OutlinedButton(stop, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_stop)) }
    }
}

@Composable
private fun Message(text: String, retry: (() -> Unit)? = null) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(text, style = MaterialTheme.typography.bodyLarge)
        if (retry != null) OutlinedButton(retry, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_retry)) }
    }
}

@Composable
private fun HomeList(home: HomeLoad, openSpace: (Space) -> Unit, openFav: (FavouriteFolder) -> Unit, openShared: (SharedFolder) -> Unit, retry: () -> Unit) {
    when (home) {
        HomeLoad.Loading -> Text(stringResource(R.string.erif_loading), style = MaterialTheme.typography.bodyLarge)
        is HomeLoad.Failed -> Message(stringResource(problemRes(home.problem)), retry)
        is HomeLoad.Ready -> {
            val groups = ErifRules.groupsInOrder(home.spaces)
            if (groups.isEmpty() && home.favourites.isEmpty() && home.shared.isEmpty()) { Message(stringResource(R.string.erif_no_spaces), retry); return }
            LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                for ((g, rows) in groups) {
                    item(key = "h-$g") { Header(stringResource(groupTitle(g))) }
                    items(rows, key = { "s-" + it.key }) { r ->
                        val note = if (r.space?.spaceRole == SpaceRole.READ) stringResource(R.string.erif_read_only) else null
                        PlainRow(r.title, note) { r.space?.let(openSpace) }
                    }
                }
                if (home.favourites.isNotEmpty()) {
                    item(key = "h-fav") { Header(stringResource(R.string.erif_favourites)) }
                    items(home.favourites, key = { "f-" + it.id }) { f ->
                        val ok = f.available
                        PlainRow(f.label, if (ok) null else stringResource(R.string.erif_not_available), enabled = ok) { openFav(f) }
                    }
                }
                if (home.shared.isNotEmpty()) {
                    item(key = "h-shared") { Header(stringResource(R.string.erif_shared)) }
                    items(home.shared, key = { "x-" + it.space + "/" + it.item }) { s ->
                        PlainRow(s.name, if (s.spaceRole == SpaceRole.READ) stringResource(R.string.erif_read_only) else null) { openShared(s) }
                    }
                }
            }
        }
    }
}

private fun groupTitle(g: SpaceGroup): Int = when (g) {
    SpaceGroup.FAMILY -> R.string.erif_spaces_family
    SpaceGroup.PROJECTS -> R.string.erif_spaces_projects
    else -> R.string.erif_spaces_mine
}

@Composable
private fun Header(text: String) =
    Text(text, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = 12.dp).semantics { heading() })

@Composable
private fun PlainRow(title: String, note: String?, enabled: Boolean = true, onClick: () -> Unit) {
    // the kind is a word ("Folder:"), not only an icon
    Column(
        Modifier.fillMaxWidth().heightIn(min = BigTarget).clickable(enabled = enabled, role = androidx.compose.ui.semantics.Role.Button, onClick = onClick).padding(vertical = 8.dp),
        verticalArrangement = Arrangement.Center,
    ) {
        Text(stringResource(R.string.kind_folder) + ": " + title, style = MaterialTheme.typography.titleMedium)
        if (note != null) Text(note, style = MaterialTheme.typography.bodyMedium)
    }
}

@Composable
private fun FolderList(
    state: io.github.enricof64.eri.files.BrowseState, sort: SortBy, hidden: Boolean, picked: Set<String>?, open: (Entry) -> Unit, save: (Entry) -> Unit, keep: (Entry) -> Unit,
    more: () -> Unit, retry: () -> Unit,
) {
    val rows = remember(state.entries, sort, hidden) { ErifRules.arrange(state.entries, sort, hidden) }
    val err = state.error
    when {
        err != null && state.entries.isEmpty() -> Message(stringResource(problemRes(ErifRules.problem(err))), retry)
        state.loading && state.entries.isEmpty() -> Text(stringResource(R.string.erif_loading), style = MaterialTheme.typography.bodyLarge)
        rows.isEmpty() && state.next == null -> Text(stringResource(R.string.folder_empty), style = MaterialTheme.typography.bodyLarge)
        else -> LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            items(rows, key = { it.item.id }) { e -> EntryRow(e, kept = e.item.id in state.pinned, showPath = false, open, save, keep, mark = picked?.let { e.item.id in it }) }
            if (state.next != null) item(key = "more") {
                OutlinedButton(more, Modifier.fillMaxWidth().heightIn(min = BigTarget), enabled = !state.loading && !state.refreshing) { Text(stringResource(if (state.loading) R.string.erif_loading else R.string.erif_more)) }
            }
            if (err != null) item(key = "err") { Message(stringResource(problemRes(ErifRules.problem(err))), retry) }
        }
    }
}

@Composable
private fun SearchList(s: SearchState, pinned: Set<String>, open: (Entry) -> Unit, save: (Entry) -> Unit, keep: (Entry) -> Unit) {
    when (s) {
        is SearchState.Idle -> Text(stringResource(R.string.erif_search_idle), style = MaterialTheme.typography.bodyLarge)
        is SearchState.Searching -> {
            Text(stringResource(R.string.erif_search_searching), style = MaterialTheme.typography.bodyLarge)
            ResultRows(s.local, pinned, open, save, keep)
        }
        is SearchState.Empty -> Text(stringResource(if (s.online) R.string.erif_search_none else R.string.erif_search_none_offline), style = MaterialTheme.typography.bodyLarge)
        is SearchState.Failed -> Text(stringResource(problemRes(ErifRules.problem(s.error))), style = MaterialTheme.typography.bodyLarge)
        is SearchState.Results -> Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            when (s.source) {
                SearchSource.THIS_PHONE -> Text(stringResource(R.string.erif_search_from_phone), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error)
                SearchSource.SAVED_ANSWER -> s.offline?.let { OfflineNote(R.string.erif_search_saved, it) }
                SearchSource.SERVER -> Unit
            }
            ResultRows(s.items, pinned, open, save, keep)
        }
    }
}

@Composable
private fun ResultRows(items: List<Entry>, pinned: Set<String>, open: (Entry) -> Unit, save: (Entry) -> Unit, keep: (Entry) -> Unit) {
    LazyColumn(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        items(items, key = { (it.item.space ?: "") + "/" + it.item.id }) { e -> EntryRow(e, kept = e.item.id in pinned, showPath = true, open, save, keep) }
    }
}

@Composable
private fun EntryRow(e: Entry, kept: Boolean, showPath: Boolean, open: (Entry) -> Unit, save: (Entry) -> Unit, keep: (Entry) -> Unit, mark: Boolean? = null) {
    val item = e.item
    val date = remember(item.mtime) { if (item.mtime > 0) DateFormat.getDateInstance(DateFormat.MEDIUM).format(Date(item.mtime * 1000)) else "" }
    val kind = stringResource(R.string.kind_folder)
    Column(Modifier.fillMaxWidth()) {
        Column(
            Modifier.fillMaxWidth().heightIn(min = BigTarget).clickable(role = androidx.compose.ui.semantics.Role.Button) { open(e) }.padding(vertical = 8.dp),
            verticalArrangement = Arrangement.Center,
        ) {
            // the selection is a word, not only a colour or a tick
            val sel = if (mark == null) "" else stringResource(if (mark) R.string.ops_marked else R.string.ops_not_marked) + " "
            Text(sel + (if (item.isDir) "$kind: " else "") + item.name, style = MaterialTheme.typography.titleMedium)
            if (!item.isDir) Text(listOf(StorageRules.size(item.size), date).filter { it.isNotEmpty() }.joinToString(" - "), style = MaterialTheme.typography.bodyMedium)
            if (showPath) Text(e.path, style = MaterialTheme.typography.bodySmall)
            if (kept) Text(stringResource(R.string.erif_kept), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.primary)
        }
        if (!item.isDir && mark == null) FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            TextButton({ save(e) }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_save)) }
            TextButton({ keep(e) }, Modifier.heightIn(min = BigTarget)) { Text(stringResource(if (kept) R.string.erif_unkeep else R.string.erif_keep)) }
        }
    }
}

/** Files sent from another app wait here for the person to open the folder they belong in (nothing is given a default place). */
@Composable
private fun IncomingBar(files: List<IncomingFile>, here: Boolean, put: () -> Unit, drop: () -> Unit) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(pluralStringResource(R.plurals.erif_incoming, files.size, files.size), style = MaterialTheme.typography.titleMedium)
        Text(stringResource(if (here) R.string.erif_incoming_here else R.string.erif_incoming_open), style = MaterialTheme.typography.bodyMedium)
        FlowRow(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (here) Button(put, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_incoming_put)) }
            OutlinedButton(drop, Modifier.heightIn(min = BigTarget)) { Text(stringResource(R.string.erif_incoming_drop)) }
        }
    }
}
