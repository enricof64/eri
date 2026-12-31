// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.ui.semantics.Role
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.plus
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * Oggi in Lavoro (mockup «Oggi»): ERI's work brief, «Assegnati a me» with due
 * dates, what waits for a review (PRs and CI from the «Codice» section when
 * the space has a forge connection), agent comments held for a person, and
 * the work agenda (ticket due dates; hidden when there is none).
 */
@Composable
fun WorkToday(
    vm: WorkViewModel, ui: WorkUi, space: Space, onTicket: (String) -> Unit, onEri: () -> Unit, onProject: (String) -> Unit,
    /** SPEC §131: the view model of the space an item (held comment id) lives in; [vm] with one space. */
    vmFor: (String) -> WorkViewModel = { vm },
    /** Every work space at once (the lens with two or more). */
    allSpaces: Boolean = false,
) {
    val c = BrainTheme.colors
    val tint = workTint(space)
    val work = ui.myWork.data
    val only = space.id.takeUnless { allSpaces }
    val mine = work?.let { WorkRules.assignedToMe(it, only) }.orEmpty()
    val review = work?.let { WorkRules.inReview(it, only) }.orEmpty()
    val projectsById = ui.projects.data.orEmpty().associateBy { it.id }
    // PRs to review and red CI, from the projects' «Codice» (only where a forge is linked)
    val pulls = ui.code.flatMap { (pid, code) -> code.forge?.pulls.orEmpty().filter { !it.draft }.map { pid to it } }.take(5)
    val redCi = ui.code.filter { (_, code) -> WorkRules.ciState(code.forge) == "failed" }.keys.toList()
    val today = workToday()
    val dueSoon = mine.filter {
        WorkRules.due(it.due, today.toString(), today.plus(1, DateTimeUnit.DAY).toString(), today.plus(3, DateTimeUnit.DAY).toString()) in
            setOf(WorkRules.Due.OVERDUE, WorkRules.Due.TODAY, WorkRules.Due.TOMORROW, WorkRules.Due.SOON)
    }
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 8.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        // ERI's brief: a summary of the data on screen, the full answer one tap away
        item {
            Column(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.card)).background(tint.copy(alpha = 0.10f))
                    .border(1.dp, tint.copy(alpha = 0.25f), RoundedCornerShape(Radii.card)).padding(horizontal = 18.dp, vertical = 16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Overline(stringResource(Res.string.work_brief_label), color = tint)
                when {
                    work == null && ui.myWork.loading -> SkeletonLine(0.8f)
                    work == null -> Text(stringResource(Res.string.work_brief_unavailable), style = BrainType.body, color = c.t1)
                    else -> {
                        val parts = buildList {
                            add(pluralStringResource(Res.plurals.work_brief_assigned, mine.size, mine.size))
                            if (dueSoon.isNotEmpty()) add(pluralStringResource(Res.plurals.work_brief_due, dueSoon.size, dueSoon.size))
                            if (pulls.isNotEmpty()) add(pluralStringResource(Res.plurals.work_brief_prs, pulls.size, pulls.size))
                            redCi.firstOrNull()?.let { pid -> add(stringResource(Res.string.work_brief_ci_red, projectsById[pid]?.name ?: "")) }
                        }
                        Text(parts.joinToString(" "), style = BrainType.body, color = c.t1)
                    }
                }
                BrainButton(stringResource(Res.string.work_ask_eri, assistantLabel()), onEri, filled = false, height = 44.dp)
            }
        }
        item {
            LabeledCard(stringResource(Res.string.work_assigned_to_me)) {
                when {
                    work == null && ui.myWork.error != null -> Text(describeWorkError(ui.myWork.error), style = BrainType.bodySmall, color = c.t2)
                    work == null -> { SkeletonLine(0.9f); SkeletonLine(0.7f) }
                    mine.isEmpty() -> Text(stringResource(Res.string.work_assigned_none), style = BrainType.bodySmall, color = c.t2)
                    else -> mine.take(8).forEach { t ->
                        TicketRow(t, "${t.key} · ${statusName(t.status, t.statusCategory)}") { onTicket(t.id.ifBlank { t.key }) }
                    }
                }
            }
        }
        if (pulls.isNotEmpty() || redCi.isNotEmpty() || review.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_to_review)) {
                val host = LocalWorkHost.current
                pulls.forEach { (pid, pr) ->
                    LinkRow(
                        title = "PR #${pr.number} · ${pr.title}",
                        meta = listOfNotNull(projectsById[pid]?.name, pr.author).joinToString(" · "),
                        dot = c.lilac,
                    ) { host.openWeb(pr.url) }
                }
                redCi.forEach { pid ->
                    val run = ui.code[pid]?.forge?.ci?.firstOrNull()
                    LinkRow(
                        title = stringResource(Res.string.work_ci_failed, projectsById[pid]?.name ?: ""),
                        meta = listOfNotNull(run?.branch, run?.name).joinToString(" · "),
                        dot = c.rose,
                    ) { onProject(pid) }
                }
                review.forEach { t -> TicketRow(t, "${t.key} · ${stringResource(Res.string.work_in_review)}") { onTicket(t.id.ifBlank { t.key }) } }
            }
        }
        if (ui.held.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_held_label)) {
                Text(stringResource(Res.string.work_held_hint), style = BrainType.meta, color = c.t3)
                Spacer(Modifier.height(6.dp))
                val done = stringResource(Res.string.work_held_published)
                ui.held.take(5).forEach { h ->
                    Row(Modifier.fillMaxWidth().padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Column(Modifier.weight(1f)) {
                            Text(h.key ?: h.ticketId.orEmpty(), style = BrainType.body, color = c.t1)
                            Text(h.author.orEmpty(), style = BrainType.meta, color = c.t3)
                        }
                        BrainButton(stringResource(Res.string.work_held_publish), { vmFor(h.commentId).publish(h.commentId, done) }, filled = false, height = 44.dp)
                    }
                }
            }
        }
        if (dueSoon.isNotEmpty()) item {
            LabeledCard(stringResource(Res.string.work_agenda)) {
                dueSoon.forEach { t ->
                    val due = dueLabel(t.due)
                    Row(Modifier.fillMaxWidth().padding(vertical = 6.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(due?.first.orEmpty(), style = BrainType.mono, color = due?.second ?: c.t3, modifier = Modifier.padding(end = 4.dp))
                        Text(stringResource(Res.string.work_agenda_due, t.key), style = BrainType.bodySmall, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
                Text(stringResource(Res.string.work_agenda_hint), style = BrainType.meta, color = c.t3)
            }
        }
    }
}

/** A row that opens something outside (a PR, a CI run): dot, title, meta. */
@Composable
fun LinkRow(title: String, meta: String, dot: androidx.compose.ui.graphics.Color, onClick: () -> Unit) {
    val c = BrainTheme.colors
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp).clip(RoundedCornerShape(Radii.iconTile)).clickable(role = Role.Button, onClick = onClick).padding(vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        DataDot(dot, size = 8.dp)
        Column(Modifier.weight(1f)) {
            Text(title, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (meta.isNotBlank()) Text(meta, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
