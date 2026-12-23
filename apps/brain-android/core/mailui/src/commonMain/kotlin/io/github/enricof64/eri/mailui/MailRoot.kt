// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.mail.MailNotice
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

enum class MailScreen { INBOX, SEARCH, SETTINGS }

/** The mail screens of one session: inbox, the open conversation, search and settings, with the undo snackbar. */
@Composable
fun MailRoot(env: MailAppEnv, session: MailSession, onLeave: () -> Unit, initialScreen: MailScreen = MailScreen.INBOX) {
    val c = session.controller
    LaunchedEffect(session) { c.start() }
    LaunchedEffect(session, env) { env.refreshSignal.collect { c.refresh() } }
    val inbox by c.inbox.collectAsState()
    val thread by c.thread.collectAsState()
    val search by c.search.collectAsState()
    val notice by c.notice.collectAsState()
    var screen by rememberSaveable { mutableStateOf(initialScreen) }
    env.backHandler(thread != null || screen != MailScreen.INBOX) {
        if (thread != null) c.close() else { c.clearSearch(); screen = MailScreen.INBOX }
    }

    val snack = remember { SnackbarHostState() }
    val texts = NoticeTexts(
        archived = stringResource(Res.string.done_archive), unarchived = stringResource(Res.string.done_unarchive),
        starred = stringResource(Res.string.done_star), unstarred = stringResource(Res.string.done_unstar),
        read = stringResource(Res.string.done_read), unread = stringResource(Res.string.done_unread), snoozed = stringResource(Res.string.done_snoozed),
        noWrite = stringResource(Res.string.no_write_hint),
        refused = stringResource(Res.string.refused_changes, (notice as? MailNotice.Refused)?.count ?: 0),
        undo = stringResource(Res.string.action_undo),
    )
    LaunchedEffect(notice) {
        val n = notice ?: return@LaunchedEffect
        val undoable = n is MailNotice.Done || n is MailNotice.Snoozed
        val r = snack.showSnackbar(texts.of(n), actionLabel = if (undoable) texts.undo else null, duration = SnackbarDuration.Short)
        if (r == SnackbarResult.ActionPerformed) c.undo(n) else c.dismissNotice()
    }

    Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg).windowInsetsPadding(WindowInsets.safeDrawing)) {
        Column(Modifier.fillMaxSize()) {
            if (session.demo) Text(stringResource(Res.string.demo_banner), style = BrainType.meta, color = BrainTheme.colors.amber, modifier = Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs))
            val t = thread
            when {
                t != null -> ThreadScreen(env, t, inbox, c)
                screen == MailScreen.SEARCH -> SearchScreen(env, search, inbox, c, onBack = { c.clearSearch(); screen = MailScreen.INBOX })
                screen == MailScreen.SETTINGS -> SettingsScreen(env, session, inbox, c, onBack = { screen = MailScreen.INBOX }, onLeave = onLeave)
                else -> InboxScreen(env, inbox, c, onSearch = { screen = MailScreen.SEARCH }, onSettings = { screen = MailScreen.SETTINGS })
            }
        }
        SnackbarHost(snack, Modifier.align(Alignment.BottomCenter))
    }
}

internal class NoticeTexts(
    val archived: String, val unarchived: String, val starred: String, val unstarred: String, val read: String, val unread: String,
    val snoozed: String, val noWrite: String, val refused: String, val undo: String,
) {
    fun of(n: MailNotice): String = when (n) {
        is MailNotice.Done -> when (n.op) {
            MailOp.ARCHIVE -> archived; MailOp.UNARCHIVE -> unarchived; MailOp.STAR -> starred; MailOp.UNSTAR -> unstarred; MailOp.READ -> read; MailOp.UNREAD -> unread
        }
        is MailNotice.Snoozed -> snoozed
        MailNotice.NoWrite -> noWrite
        is MailNotice.Refused -> refused
    }
}
