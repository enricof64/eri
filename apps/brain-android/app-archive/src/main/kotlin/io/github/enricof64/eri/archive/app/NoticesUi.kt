// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.archive.notices.Notice
import io.github.enricof64.eri.archive.notices.NoticesClient
import io.github.enricof64.eri.archive.notices.NoticesResult
import io.github.enricof64.eri.archive.notices.UndoResult
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date

/** «Moved by ERI»: what the filing assistant took out of Downloads, newest first, each with «Put it back». No file names (the log has none to list). */
@Composable
internal fun NoticesScreen(app: ArchiveContainer, back: () -> Unit) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    // the notice list talks to the ERI server (brain-assist) with the ERI token: a profile made only of a pasted Files token is not one
    val active = profiles.active?.takeIf { it.hasEriServer() } ?: profiles.profiles.firstOrNull { it.hasEriServer() }
    val scope = rememberCoroutineScope()
    var result by remember { mutableStateOf<NoticesResult?>(null) }
    var client by remember { mutableStateOf<NoticesClient?>(null) }
    var message by remember { mutableStateOf<Int?>(null) }
    var tick by remember { mutableStateOf(0) }
    BackHandler(onBack = back)
    LaunchedEffect(active?.id, tick) {
        val p = active ?: return@LaunchedEffect
        // the ERI token goes to the person's own ERI server only (the address of the profile), never to the files host
        val token = app.profiles.token(p.id).orEmpty()
        val c = NoticesClient(app.http, p.serverUrl, token)
        client = c
        result = c.list()
    }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.notices_title), style = MaterialTheme.typography.headlineSmall)
        Text(stringResource(R.string.notices_intro), style = MaterialTheme.typography.bodyLarge)
        message?.let { Text(stringResource(it), style = MaterialTheme.typography.bodyLarge) }
        when (val r = result) {
            null -> Text(stringResource(if (active == null) R.string.eri_files_not_connected else R.string.sync_loading))
            NoticesResult.NotAvailable -> Text(stringResource(R.string.notices_not_available), style = MaterialTheme.typography.bodyLarge)
            NoticesResult.Unauthorized -> Text(stringResource(R.string.notices_unauthorized), style = MaterialTheme.typography.bodyLarge)
            NoticesResult.Unreachable -> Text(stringResource(R.string.paste_unreachable), style = MaterialTheme.typography.bodyLarge)
            is NoticesResult.Ok ->
                if (r.notices.isEmpty()) Text(stringResource(R.string.notices_empty), style = MaterialTheme.typography.bodyLarge)
                else r.notices.forEach { n ->
                    NoticeCard(n) {
                        scope.launch {
                            message = when (client?.undo(n.id)) {
                                UndoResult.DONE -> R.string.notices_undone_ok
                                UndoResult.MOVED_BY_PERSON -> R.string.notices_moved_by_you
                                UndoResult.NOT_UNDOABLE, UndoResult.NOT_FOUND -> R.string.notices_not_undoable
                                UndoResult.UNREACHABLE -> R.string.paste_unreachable
                                else -> R.string.notices_undo_failed
                            }
                            tick++
                        }
                    }
                }
        }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}

private fun io.github.enricof64.eri.shared.profile.Profile.hasEriServer() = filesUrl.isNullOrBlank() || filesUrl != serverUrl

@Composable
private fun NoticeCard(n: Notice, undo: () -> Unit) {
    val date = remember(n.at) { DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(n.at * 1000)) }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                stringResource(
                    when (n.kind) {
                        Notice.Kind.RENAME -> R.string.notice_renamed
                        Notice.Kind.SAVE -> R.string.notice_saved
                        else -> R.string.notice_moved
                    },
                    n.space.ifEmpty { "-" },
                ),
                style = MaterialTheme.typography.titleMedium,
            )
            Text(date, style = MaterialTheme.typography.bodyMedium)
            // the state is a word, not only a button that appears or not
            when (n.state) {
                Notice.State.UNDONE -> Text(stringResource(R.string.notice_put_back), style = MaterialTheme.typography.bodyMedium)
                Notice.State.FAILED -> Text(stringResource(R.string.notice_failed), style = MaterialTheme.typography.bodyMedium)
                else -> Unit
            }
            if (n.canUndo) OutlinedButton(undo, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.notice_undo)) }
        }
    }
}
