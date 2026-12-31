// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.notes.eri.EriState
import io.github.enricof64.eri.notes.resources.*
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.MarkdownText
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/** The ERI popup's buttons (the common twin of Android's `NoteEriActions`). */
class NoteEriActions(
    val summarize: () -> Unit = {},
    val tasks: () -> Unit = {},
    val remember: () -> Unit = {},
    val toggleTask: (Int) -> Unit = {},
    val createTasks: () -> Unit = {},
    val addSummary: () -> Unit = {},
    val retry: () -> Unit = {},
    val close: () -> Unit = {},
)

/** «Ask ERI» above the format pill: radius 22, s1, line2 border (same layout as Android's `EriPopup`). */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun NoteEriPopup(
    s: EriState,
    orbMode: OrbMode,
    assistantName: String,
    enabled: Boolean,
    a: NoteEriActions,
    onAskChat: (() -> Unit)?,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(
        modifier.fillMaxWidth().shadow(24.dp, shape, ambientColor = Color.Black.copy(alpha = 0.3f), spotColor = Color.Black.copy(alpha = 0.55f))
            .clip(shape).background(c.s1).border(1.dp, c.line2, shape)
            .heightIn(max = 380.dp).verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            EriOrb(size = 26.dp, mode = orbMode, style = OrbStyle.Avatar)
            Text(assistantName, style = BrainType.cardTitle.copy(fontSize = BrainFontSize.s14), color = c.t1, modifier = Modifier.weight(1f))
            Box(Modifier.size(30.dp).clip(CircleShape).clickable(role = Role.Button, onClick = a.close), contentAlignment = Alignment.Center) {
                Icon(Icons.Rounded.Close, stringResource(Res.string.close), tint = c.t3, modifier = Modifier.size(18.dp))
            }
        }
        val body = BrainType.bodySmall.copy(fontSize = BrainFontSize.s14, lineHeight = 21.sp)
        if (!enabled) {
            Text(stringResource(Res.string.eri_disabled, assistantLabel()), style = body, color = c.t2)
            if (onAskChat != null) BrainChip(stringResource(Res.string.eri_open_chat), selected = false, onClick = onAskChat)
            return@Column
        }
        val f = s.failure
        // MarkdownText sets no colour of its own: without this the summary is black on the dark background
        CompositionLocalProvider(LocalContentColor provides c.t1) {
            when {
                f != null -> {
                    Text(if (f.offline) stringResource(Res.string.eri_offline, assistantLabel()) else stringResource(Res.string.eri_failed, f.message, assistantLabel()), style = body, color = c.t2)
                    BrainChip(stringResource(Res.string.eri_retry), selected = false, onClick = a.retry)
                }
                s.busy -> Text(stringResource(when (s.step) {
                    EriState.Step.BRIEF -> if (s.brief == null) Res.string.eri_reading else Res.string.eri_working
                    EriState.Step.SUMMARY -> Res.string.eri_summarizing
                    EriState.Step.TASKS -> if (s.tasks.isEmpty()) Res.string.eri_finding_tasks else Res.string.eri_creating_tasks
                }), style = body, color = c.t3)
                s.step == EriState.Step.SUMMARY && s.summary != null -> MarkdownText(s.summary)
                s.step == EriState.Step.TASKS -> {
                    if (s.tasks.isNotEmpty()) {
                        Text(stringResource(if (s.tasksFromChecklist) Res.string.eri_tasks_from_checklist else Res.string.eri_tasks_proposed, assistantLabel()),
                            style = BrainType.meta, color = c.t3)
                        s.tasks.forEachIndexed { i, t ->
                            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.chip)).clickable { a.toggleTask(i) }.padding(vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                                CheckBox20(i in s.picked, enabled = true, onToggle = { a.toggleTask(i) })
                                Text(t, style = body, color = c.t1)
                            }
                        }
                    }
                }
                s.brief != null -> Text(s.brief, style = body, color = c.t1)
            }
        }
        s.done?.let { d ->
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                Icon(Icons.Rounded.CheckCircle, null, tint = c.t2, modifier = Modifier.size(16.dp))
                Text(when (d) {
                    is EriState.Done.TasksCreated -> pluralStringResource(Res.plurals.eri_tasks_created, d.count, d.count)
                    EriState.Done.Remembered -> stringResource(Res.string.eri_remembered)
                    EriState.Done.SummaryAdded -> stringResource(Res.string.eri_summary_added)
                    EriState.Done.NoTasks -> stringResource(Res.string.eri_no_tasks)
                }, style = BrainType.meta.copy(fontSize = BrainFontSize.s13), color = c.t2)
            }
        }
        if (f == null && !s.busy) {
            FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (s.step == EriState.Step.TASKS && s.picked.isNotEmpty()) {
                    BrainButton(pluralStringResource(Res.plurals.eri_create_n_tasks, s.picked.size, s.picked.size), onClick = a.createTasks, height = 32.dp)
                }
                if (s.step == EriState.Step.SUMMARY && s.summary != null && s.done != EriState.Done.SummaryAdded) {
                    BrainButton(stringResource(Res.string.eri_add_summary), onClick = a.addSummary, height = 32.dp)
                }
                if (s.step != EriState.Step.SUMMARY) BrainChip(stringResource(Res.string.eri_summarize), selected = false, onClick = a.summarize)
                if (s.step != EriState.Step.TASKS) BrainChip(stringResource(Res.string.eri_create_task), selected = false, onClick = a.tasks)
                if (s.done != EriState.Done.Remembered) BrainChip(stringResource(Res.string.eri_remember), selected = false, onClick = a.remember)
            }
        }
    }
}
