// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.InboxState
import io.github.enricof64.eri.mail.MailController
import io.github.enricof64.eri.mail.SearchState
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** Search across every mailbox on the server (newest first); with no network, a scan of the saved mail. */
@Composable
internal fun SearchScreen(env: MailAppEnv, s: SearchState, inbox: InboxState, c: MailController, onBack: () -> Unit) {
    val colors = BrainTheme.colors
    var q by rememberSaveable { mutableStateOf(s.query) }
    // the server rate-limits search (30 a minute): wait for a pause in the typing
    var everywhere by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(q, everywhere) { if (q.isNotBlank()) { delay(350); c.runSearch(q.trim(), everywhere) } else c.clearSearch() }
    Column(Modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = Space.xs, end = Space.margin, top = Space.sm), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
            IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.action_back), tint = colors.t1) }
            BrainSearchField(q, { q = it }, stringResource(Res.string.search_hint), Modifier.weight(1f))
        }
        androidx.compose.foundation.layout.Row(Modifier.padding(horizontal = Space.margin), horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
            io.github.enricof64.eri.ui.components.BrainChip(stringResource(Res.string.search_scope_here), selected = !everywhere, onClick = { everywhere = false })
            io.github.enricof64.eri.ui.components.BrainChip(stringResource(Res.string.search_scope_all), selected = everywhere, onClick = { everywhere = true })
        }
        if (s.offline) Banner(stringResource(Res.string.search_offline), colors.amber)
        if (s.skipped.isNotEmpty()) Banner(stringResource(Res.string.search_skipped, s.skipped.joinToString(", ") { it.id }), colors.amber)
        when {
            q.isBlank() -> Text(stringResource(Res.string.search_tip), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(Space.margin))
            s.loading && s.items.isEmpty() -> Box(Modifier.fillMaxWidth().padding(Space.xl), contentAlignment = Alignment.Center) { CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(24.dp)) }
            s.items.isEmpty() -> Text(stringResource(Res.string.search_empty), style = BrainType.bodySmall, color = colors.t3, modifier = Modifier.padding(Space.margin))
            else -> LazyColumn(Modifier.fillMaxSize()) {
                items(s.items, key = { it.key }) { item -> ConversationRow(item, env, showAccount = inbox.persons.size > 1, writable = false, onOpen = { c.open(item) }, onStar = null) }
                if (s.nextCursor != null) item { TextButton(onClick = c::moreSearch, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.action_load_more), color = colors.t2) } }
            }
        }
    }
}
