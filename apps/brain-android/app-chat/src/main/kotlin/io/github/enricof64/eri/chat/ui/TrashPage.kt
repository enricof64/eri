package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Delete
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.history.TrashState
import io.github.enricof64.eri.shared.history.TrashedConversation
import io.github.enricof64.eri.shared.history.daysLeft
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** What the «Cestino» page can do (SPEC §74). */
class TrashActions(
    val onClose: () -> Unit,
    val onLoad: () -> Unit,
    val onRestore: (TrashedConversation) -> Unit,
    val onPurge: (TrashedConversation) -> Unit,
    val onEmpty: () -> Unit,
)

/** «Recenti → Cestino»: the chats deleted in the last 30 days; restore, delete forever, empty. */
@Composable
fun TrashPage(state: TrashState, actions: TrashActions, modifier: Modifier = Modifier) {
    LaunchedEffect(Unit) { actions.onLoad() }
    var purging by remember { mutableStateOf<TrashedConversation?>(null) }
    var emptying by remember { mutableStateOf(false) }
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.trash_title), actions.onClose,
            subtitle = stringResource(Res.string.trash_sub, state.retentionDays),
            action = if (state.items.isNotEmpty()) {
                { TextButton(onClick = { emptying = true }) { Text(stringResource(Res.string.trash_empty_all), color = MaterialTheme.colorScheme.error) } }
            } else null)
        when {
            !state.loaded -> Loading()
            state.items.isEmpty() -> Column(Modifier.fillMaxWidth().padding(32.dp), horizontalAlignment = Alignment.CenterHorizontally) {
                Icon(Icons.Rounded.Delete, null, Modifier.size(40.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(12.dp))
                Text(stringResource(Res.string.trash_empty), style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            else -> {
                val now = System.currentTimeMillis() / 1000.0
                LazyColumn(contentPadding = PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    items(state.items, key = { it.id }) { item ->
                        val shape = RoundedCornerShape(16.dp)
                        Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(14.dp)) {
                            Text(item.title.ifBlank { stringResource(Res.string.untitled) }, style = BrainType.cardTitle, color = c.t1,
                                maxLines = 2, overflow = TextOverflow.Ellipsis)
                            daysLeft(item.purgeAfter, now)?.let { n ->
                                Text(pluralStringResource(Res.plurals.trash_days_left, n, n), style = BrainType.meta, color = c.t3)
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                                TextButton(onClick = { actions.onRestore(item) }) { Text(stringResource(Res.string.trash_restore)) }
                                TextButton(onClick = { purging = item }) {
                                    Text(stringResource(Res.string.trash_purge), color = MaterialTheme.colorScheme.error)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
    purging?.let { item ->
        ConfirmDialog(stringResource(Res.string.trash_purge), stringResource(Res.string.trash_purge_text, item.title),
            stringResource(Res.string.trash_purge), onDismiss = { purging = null }) { actions.onPurge(item) }
    }
    if (emptying) {
        ConfirmDialog(stringResource(Res.string.trash_empty_all), stringResource(Res.string.trash_empty_text),
            stringResource(Res.string.trash_empty_all), onDismiss = { emptying = false }) { actions.onEmpty() }
    }
}
