// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Menu
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.data.WorkTasks
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * «Work: assigned to me» (SPEC §71.2, §79; Android's `WorkListScreen`): read-only, next to the personal lists. A tap hands the
 * `brain://work/…` link of the ticket to the system, which opens ERI Brain; nothing here is edited or copied into a personal
 * list. [error] is already a sentence (what failed, the probable cause, one action), drawn in [errorColor].
 */
@Composable
fun WorkListScreen(work: WorkTasks?, error: String?, onMenu: () -> Unit, errorColor: Color = BrainTheme.colors.rose) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 6.dp, end = 16.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onMenu) { Icon(Icons.Rounded.Menu, stringResource(Res.string.menu), tint = c.t1) }
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.work_list_title), style = BrainType.screenTitle.copy(fontSize = BrainType.screenTitle.fontSize * 0.8f), color = c.t1)
                Text(stringResource(Res.string.work_list_subtitle), style = BrainType.meta, color = c.t3)
            }
        }
        val items = work?.items?.let(WorkTaskRules::sorted).orEmpty()
        LazyColumn(contentPadding = PaddingValues(horizontal = 14.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            when {
                error != null -> item { Text(error, style = BrainType.bodySmall, color = errorColor, modifier = Modifier.padding(8.dp)) }
                work == null -> item { Text(stringResource(Res.string.work_list_loading), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(8.dp)) }
                items.isEmpty() -> item { Text(stringResource(Res.string.work_list_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(8.dp)) }
                else -> items(items, key = { it.id.ifBlank { it.key } }) { t ->
                    val link = WorkTaskRules.safeLink(t)
                    val cd = stringResource(Res.string.work_list_open_cd, t.key, t.title)
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(RoundedCornerShape(Radii.row))
                            .clickable(enabled = link != null, role = Role.Button) { link?.let { runCatching { uri.openUri(it) } } }
                            .semantics { contentDescription = cd }
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        // the Work tint (lilac): this row is a work ticket, not a personal task
                        Box(Modifier.size(8.dp).clip(CircleShape).background(c.lilac))
                        Column(Modifier.weight(1f)) {
                            Text(t.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(WorkTaskRules.meta(t), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            // SPEC §434: who the ticket was handed to; a row with no record is drawn as before
                            WorkTaskRules.chip(t)?.let { HandoffChip(it, Modifier.padding(top = 4.dp)) }
                        }
                        t.due?.take(10)?.let { d -> Text(d, style = BrainType.mono, color = if (t.dueSoon) c.rose else c.t3) }
                    }
                }
            }
        }
    }
}
