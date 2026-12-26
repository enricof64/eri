// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import java.text.DateFormat
import java.util.Date
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** What the screen shows: the list, or the one sentence that says why there is none. Pure state, so a test drives it without a window. */
class NoticesModel(private val source: FilingNoticeSource, private val texts: NoticeTexts) {
    var rows by mutableStateOf<List<FilingNotice>>(emptyList()); private set
    var message by mutableStateOf<String?>(null); private set
    var note by mutableStateOf<String?>(null); private set

    suspend fun refresh() {
        when (val r = source.notices()) {
            is NoticeResult.Ok -> { rows = r.notices; message = if (r.notices.isEmpty()) texts.empty else null }
            NoticeResult.Off -> { rows = emptyList(); message = texts.off }
            NoticeResult.NotAllowed -> { rows = emptyList(); message = texts.needsEriToken }
            is NoticeResult.Unreachable -> message = texts.unreachable // the last list stays: a dropped network is not an empty one
        }
    }

    /** One tap, no confirmation (undo is itself undoable by filing again). The sentence of the answer goes to [note]. */
    suspend fun undo(id: String) {
        note = when (source.undo(id)) {
            UndoResult.Done -> texts.undone
            UndoResult.MovedByPerson -> texts.movedByYou
            UndoResult.NotUndoable -> texts.notUndoable
            is UndoResult.Failed -> texts.undoFailed
        }
        refresh()
    }
}

/** "Filed for you": what the filing assistant moved, with undo (E12). */
@Composable
fun NoticesScreen(source: FilingNoticeSource, texts: MacTexts) {
    val t = texts.notices
    val model = remember(source) { NoticesModel(source, t) }
    val scope = rememberCoroutineScope()
    LaunchedEffect(model) { while (true) { model.refresh(); delay(15_000) } }
    Column(Modifier.fillMaxSize().padding(24.dp)) {
        Text(t.title, style = MaterialTheme.typography.headlineSmall)
        Text(t.intro, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(vertical = 8.dp))
        OutlinedButton({ scope.launch { model.refresh() } }) { Text(t.refresh) }
        model.note?.let { Text(it, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 8.dp)) }
        model.message?.let { Text(it, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.padding(top = 12.dp)) }
        LazyColumn(Modifier.padding(top = 12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            items(model.rows, key = { it.id }) { n ->
                Card(Modifier.fillMaxWidth()) {
                    Row(Modifier.padding(12.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Text(NoticeLine.text(n, t), style = MaterialTheme.typography.bodyMedium)
                            val whenText = if (n.ts > 0) DateFormat.getDateTimeInstance(DateFormat.MEDIUM, DateFormat.SHORT).format(Date(n.ts * 1000)) else ""
                            Text(listOf(whenText, t.state[n.state] ?: n.state).filter { it.isNotEmpty() }.joinToString("  -  "), style = MaterialTheme.typography.bodySmall)
                        }
                        if (n.undoable) TextButton({ scope.launch { model.undo(n.id) } }) { Text(t.undo) }
                    }
                }
            }
        }
    }
}
