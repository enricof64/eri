// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.ComposeMode
import io.github.enricof64.eri.mail.MailNotice
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.MailSelection
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

enum class MailScreen { INBOX, SEARCH, SETTINGS }

/** From this width the drawer stays open beside the list, and a conversation opens in a reading pane next to it (a tablet or a foldable). */
private val WIDE = 840.dp

/**
 * The mail screens of one session: the drawer (accounts, folders, views, agent mailboxes), the list, the open conversation, the composer,
 * search and settings, with the undo snackbars. On a phone the drawer slides in over the list; on a wide window it is a side panel and the
 * conversation opens next to the list.
 */
@Composable
fun MailRoot(env: MailAppEnv, session: MailSession, onLeave: () -> Unit, initialScreen: MailScreen = MailScreen.INBOX) {
    val c = session.controller
    val scope0 = rememberCoroutineScope()
    val composer = session.compose
    LaunchedEffect(session) { c.start() }
    LaunchedEffect(session, env) { env.refreshSignal.collect { c.refresh() } }
    // the server's list of mailboxes is the truth: read on return to the front, then kept current from its event stream (a slow look as the
    // fallback); stopped while the app is in the background
    androidx.lifecycle.compose.LifecycleResumeEffect(session) {
        val follow = scope0.launch { c.followServer() }
        onPauseOrDispose { follow.cancel() }
    }
    val inbox by c.inbox.collectAsState()
    val thread by c.thread.collectAsState()
    val search by c.search.collectAsState()
    val notice by c.notice.collectAsState()
    val extras = session.extras
    val extrasState by extras.state.collectAsState()
    val extrasNotice by extras.notice.collectAsState()
    var managingSaved by remember { mutableStateOf<io.github.enricof64.eri.mail.SavedSearch?>(null) }
    // what the server has switched on (saved searches, templates) is read once it is known
    LaunchedEffect(session, inbox.features) { extras.load(inbox.features) }
    // every account's folders are read once, so the drawer can show unread counts and labels without opening each account
    LaunchedEffect(session, inbox.persons.map { it.id }) { inbox.persons.filter { it.id !in inbox.folders }.forEach { c.loadFolders(it.id) } }
    val compose by composer.state.collectAsState()
    val pending by composer.pending.collectAsState()
    var screen by rememberSaveable { mutableStateOf(initialScreen) }
    // a notification's link: this screen exists only after the lock opened and a profile is signed in, so the link waits for that
    LaunchedEffect(session) {
        MailLinkInbox.pending.collect { link ->
            if (link == null) return@collect
            val mailbox = link.mailbox
            val conversation = link.conversation
            if (mailbox != null && conversation != null && !session.demo) {
                c.openById(mailbox, conversation)
                screen = MailScreen.INBOX
            }
            MailLinkInbox.consume(link)
        }
    }
    val scope = rememberCoroutineScope()
    val drawer = rememberDrawerState(DrawerValue.Closed)
    var leaveCompose by remember { mutableStateOf(0) }       // a back press in the composer: the composer asks about unsaved changes
    env.backHandler(compose != null || thread != null || screen != MailScreen.INBOX || drawer.isOpen) {
        when {
            compose != null -> leaveCompose++
            drawer.isOpen -> scope.launch { drawer.close() }
            thread != null -> c.close()
            else -> { c.clearSearch(); screen = MailScreen.INBOX }
        }
    }

    val snack = remember { SnackbarHostState() }
    val texts = NoticeTexts(
        archived = stringResource(Res.string.done_archive), unarchived = stringResource(Res.string.done_unarchive),
        starred = stringResource(Res.string.done_star), unstarred = stringResource(Res.string.done_unstar),
        read = stringResource(Res.string.done_read), unread = stringResource(Res.string.done_unread), snoozed = stringResource(Res.string.done_snoozed),
        noWrite = stringResource(Res.string.no_write_hint),
        refused = stringResource(Res.string.refused_changes, (notice as? MailNotice.Refused)?.count ?: 0),
        undo = stringResource(Res.string.action_undo),
        trashed = stringResource(Res.string.done_trash), restored = stringResource(Res.string.done_restore), spam = stringResource(Res.string.done_spam), notSpam = stringResource(Res.string.done_not_spam),
        bulk = stringResource(Res.string.done_bulk, (notice as? MailNotice.Bulk)?.count ?: 0),
    )
    LaunchedEffect(notice) {
        val n = notice ?: return@LaunchedEffect
        val undoable = n is MailNotice.Done || n is MailNotice.Snoozed || n is MailNotice.Bulk
        val r = snack.showSnackbar(texts.of(n), actionLabel = if (undoable) texts.undo else null, duration = SnackbarDuration.Short)
        if (r == SnackbarResult.ActionPerformed) c.undo(n) else c.dismissNotice()
    }
    // a label change: the count and Undo (the server keeps the undo record), or why it was refused
    val noWriteText = stringResource(Res.string.no_write_hint)
    val scopeText = stringResource(Res.string.lbl_scope_needed)
    val undoText = stringResource(Res.string.action_undo)
    val added = (extrasNotice as? io.github.enricof64.eri.mail.ExtrasNotice.LabelChanged)
    val addedText = if (added == null) "" else stringResource(if (added.add) Res.string.lbl_added else Res.string.lbl_removed, added.label, added.count)
    val failCode = (extrasNotice as? io.github.enricof64.eri.mail.ExtrasNotice.Failed)?.code.orEmpty()
    val failText = stringResource(Res.string.lbl_failed, failCode)
    LaunchedEffect(extrasNotice) {
        val n = extrasNotice ?: return@LaunchedEffect
        when (n) {
            is io.github.enricof64.eri.mail.ExtrasNotice.LabelChanged -> {
                val r = snack.showSnackbar(addedText, actionLabel = if (n.undo.isNotEmpty()) undoText else null, duration = SnackbarDuration.Short)
                if (r == SnackbarResult.ActionPerformed) extras.undoLabel(n) else extras.dismissNotice()
            }
            is io.github.enricof64.eri.mail.ExtrasNotice.Failed -> {
                snack.showSnackbar(when (n.code) { "mail.scope_needed", "mail.needs_reauth" -> scopeText; "mail.write_off", "mail.write_disabled" -> noWriteText; else -> failText }, duration = SnackbarDuration.Short)
                extras.dismissNotice()
            }
        }
    }
    // a message inside its undo window: the snackbar stays until the window ends (the controller clears `pending`) or Undo is tapped
    val sentText = stringResource(Res.string.compose_sent)
    val undoSend = stringResource(Res.string.compose_undo)
    var undoWindow by remember { mutableStateOf<Pair<Long, Long>?>(null) }      // (deadline, total) of the send in its undo window: draws the ring
    LaunchedEffect(pending?.cardId) {
        val p = pending
        if (p == null) { undoWindow = null; snack.currentSnackbarData?.dismiss(); return@LaunchedEffect }
        undoWindow = p.deadlineMs to maxOf(p.deadlineMs - env.nowMs(), 1L)
        if (snack.showSnackbar(sentText, actionLabel = undoSend, duration = SnackbarDuration.Indefinite) == SnackbarResult.ActionPerformed) composer.undoSend()
    }

    val select: (MailSelection) -> Unit = { sel -> c.select(sel); c.close(); screen = MailScreen.INBOX; scope.launch { drawer.close() } }
    val startCompose: (String, ComposeMode, String?) -> Unit = { mailbox, mode, id -> composer.start(mailbox, mode, id, threadId = thread?.item?.let { it.threadId.ifBlank { it.cid } }.orEmpty()) }

    val widthDp = with(androidx.compose.ui.platform.LocalDensity.current) { androidx.compose.ui.platform.LocalWindowInfo.current.containerSize.width.toDp() }
    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg).windowInsetsPadding(WindowInsets.safeDrawing)) {
        val wide = widthDp >= WIDE
        val body: @Composable () -> Unit = {
            Box(Modifier.fillMaxSize()) {
                Column(Modifier.fillMaxSize()) {
                    if (session.demo) Text(stringResource(Res.string.demo_banner), style = BrainType.meta, color = BrainTheme.colors.amber, modifier = Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs))
                    val t = thread
                    when {
                        compose != null -> ComposeScreen(env, session, compose!!, inbox, leaveCompose)
                        screen == MailScreen.SEARCH -> if (t != null) ThreadScreen(env, session, t, inbox, c, startCompose) else SearchScreen(env, search, inbox, c, onBack = { c.clearSearch(); screen = MailScreen.INBOX }, extras = extras)
                        screen == MailScreen.SETTINGS -> SettingsScreen(env, session, inbox, c, onBack = { screen = MailScreen.INBOX }, onLeave = onLeave)
                        wide -> Row(Modifier.fillMaxSize()) {
                            Box(Modifier.weight(0.42f).fillMaxHeight()) {
                                InboxScreen(env, session, inbox, c, wide = true, onMenu = {}, onSearch = { screen = MailScreen.SEARCH }, onSettings = { screen = MailScreen.SETTINGS; c.close() }, onCompose = startCompose, extras = extras)
                            }
                            Box(Modifier.width(1.dp).fillMaxHeight().background(BrainTheme.colors.line))
                            Box(Modifier.weight(0.58f).fillMaxHeight()) {
                                if (t != null) ThreadScreen(env, session, t, inbox, c, startCompose, embedded = true)
                                else Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                                    Text(stringResource(Res.string.reading_pane_empty), style = BrainType.bodySmall, color = BrainTheme.colors.t3)
                                }
                            }
                        }
                        t != null -> ThreadScreen(env, session, t, inbox, c, startCompose)
                        else -> InboxScreen(env, session, inbox, c, wide = false, onMenu = { scope.launch { drawer.open() } }, onSearch = { screen = MailScreen.SEARCH }, onSettings = { screen = MailScreen.SETTINGS; c.close() }, onCompose = startCompose, extras = extras)
                    }
                }
                SnackbarHost(snack, Modifier.align(Alignment.BottomCenter)) { data -> UndoSnackbar(data, undoWindow, env.nowMs) }
            }
        }
        val openSaved: (io.github.enricof64.eri.mail.SavedSearch) -> Unit = { s -> c.runSearch(s.text, true); c.close(); screen = MailScreen.SEARCH; scope.launch { drawer.close() } }
        val drawerContent: @Composable (Modifier) -> Unit = { m ->
            MailDrawer(inbox, select, nowMs = env.nowMs, onSettings = { screen = MailScreen.SETTINGS; c.close(); scope.launch { drawer.close() } }, modifier = m,
                extras = extrasState, onSavedSearch = openSaved, onManageSaved = { managingSaved = it })
        }
        if (wide) Row(Modifier.fillMaxSize()) {
            drawerContent(Modifier.width(300.dp))
            Box(Modifier.width(1.dp).fillMaxHeight().background(BrainTheme.colors.line))
            Box(Modifier.weight(1f).fillMaxHeight()) { body() }
        } else ModalNavigationDrawer(
            drawerState = drawer, gesturesEnabled = thread == null && compose == null && screen == MailScreen.INBOX,
            drawerContent = { ModalDrawerSheet(drawerContainerColor = BrainTheme.colors.bg) { drawerContent(Modifier) } },
            content = body,
        )
    }
    managingSaved?.let { m -> SavedSearchDialog(m, onRename = { extras.renameSearch(m, it); managingSaved = null }, onDelete = { extras.deleteSearch(m); managingSaved = null }, onDismiss = { managingSaved = null }) }
}


internal class NoticeTexts(
    val archived: String, val unarchived: String, val starred: String, val unstarred: String, val read: String, val unread: String,
    val snoozed: String, val noWrite: String, val refused: String, val undo: String,
    val trashed: String, val restored: String, val spam: String, val notSpam: String, val bulk: String,
) {
    fun of(n: MailNotice): String = when (n) {
        is MailNotice.Done -> forOp(n.op)
        is MailNotice.Bulk -> bulk
        is MailNotice.Snoozed -> snoozed
        MailNotice.NoWrite -> noWrite
        is MailNotice.Refused -> refused
    }

    private fun forOp(op: MailOp) = when (op) {
        MailOp.ARCHIVE -> archived; MailOp.UNARCHIVE -> unarchived; MailOp.STAR -> starred; MailOp.UNSTAR -> unstarred; MailOp.READ -> read; MailOp.UNREAD -> unread
        MailOp.TRASH -> trashed; MailOp.RESTORE -> restored; MailOp.SPAM -> spam; MailOp.NOT_SPAM -> notSpam
    }
}
