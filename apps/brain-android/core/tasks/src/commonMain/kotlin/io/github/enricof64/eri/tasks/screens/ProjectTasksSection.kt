// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.screens

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Checkbox
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.project_tasks_add
import io.github.enricof64.eri.tasks.resources.project_tasks_add_hint
import io.github.enricof64.eri.tasks.resources.project_tasks_empty
import io.github.enricof64.eri.tasks.resources.project_tasks_error
import io.github.enricof64.eri.tasks.resources.project_tasks_personal
import io.github.enricof64.eri.tasks.resources.project_tasks_retry
import io.github.enricof64.eri.tasks.resources.project_tasks_title
import io.github.enricof64.eri.tasks.ui.ProjectTasks
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The «Tasks» section of a project: my open tasks filed under it, one tap to tick one off, and a field to file a new one
 * here. A plain column, so any page (Chat project page, Work project home, ERI Task) can put it inside its own scroll.
 * The tasks stay personal even in a shared work project: the line under the title says so.
 */
@Composable
fun ProjectTasksSection(model: ProjectTasks, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val ui by model.ui.collectAsState()
    LaunchedEffect(model) { model.load() }
    var draft by remember(model) { mutableStateOf("") }
    val failed = ui.error != null
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Text(stringResource(Res.string.project_tasks_title, ui.items.size), style = BrainType.cardTitle, color = c.t1)
        Text(stringResource(Res.string.project_tasks_personal), style = BrainType.meta, color = c.t3)
        ui.items.forEach { t ->
            Row(Modifier.fillMaxWidth().heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                Checkbox(checked = false, onCheckedChange = { model.complete(t) })
                Column(Modifier.weight(1f)) {
                    Text(t.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    t.due?.let { Text(it.take(10), style = BrainType.meta, color = c.t3) }
                }
            }
        }
        if (ui.loaded && ui.items.isEmpty() && !failed) Text(stringResource(Res.string.project_tasks_empty), style = BrainType.bodySmall, color = c.t2)
        if (failed) Row(verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.project_tasks_error), Modifier.weight(1f), style = BrainType.bodySmall, color = c.rose)
            TextButton(onClick = { model.load() }) { Text(stringResource(Res.string.project_tasks_retry)) }
        }
        Row(Modifier.fillMaxWidth().padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedTextField(
                value = draft, onValueChange = { draft = it }, singleLine = true, modifier = Modifier.weight(1f),
                placeholder = { Text(stringResource(Res.string.project_tasks_add_hint)) },
            )
            TextButton(enabled = draft.isNotBlank() && !ui.adding, onClick = { model.add(draft); draft = "" }) {
                Text(stringResource(Res.string.project_tasks_add))
            }
        }
    }
}
