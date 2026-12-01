// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.agents_share_as_is
import io.github.enricof64.eri.chatui.resources.agents_share_confirm_text
import io.github.enricof64.eri.chatui.resources.agents_share_confirm_title
import io.github.enricof64.eri.chatui.resources.agents_share_not_members
import io.github.enricof64.eri.chatui.resources.agents_share_people
import io.github.enricof64.eri.chatui.resources.agents_share_people_none
import io.github.enricof64.eri.chatui.resources.agents_share_report_held
import io.github.enricof64.eri.chatui.resources.agents_share_report_household
import io.github.enricof64.eri.chatui.resources.agents_share_report_not_members
import io.github.enricof64.eri.chatui.resources.agents_share_report_refused
import io.github.enricof64.eri.chatui.resources.agents_share_report_title
import io.github.enricof64.eri.chatui.resources.agents_share_s_admin
import io.github.enricof64.eri.chatui.resources.agents_share_s_auto
import io.github.enricof64.eri.chatui.resources.agents_share_s_confirmed
import io.github.enricof64.eri.chatui.resources.agents_share_s_household
import io.github.enricof64.eri.chatui.resources.agents_share_s_shared
import io.github.enricof64.eri.chatui.resources.agents_share_services
import io.github.enricof64.eri.chatui.resources.agents_share_undo
import io.github.enricof64.eri.chatui.resources.cancel
import io.github.enricof64.eri.chatui.resources.close

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedCard
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import org.jetbrains.compose.resources.stringResource
import androidx.compose.ui.text.font.FontFamily
import io.github.enricof64.eri.chat.agents.AgentForm
import io.github.enricof64.eri.shared.history.AgentPublish
import io.github.enricof64.eri.shared.history.ShareIssueKind
import io.github.enricof64.eri.shared.history.SharePlan
import io.github.enricof64.eri.ui.theme.Space

/**
 * SPEC §447: the sharing part of the agent editor, shown to administrators only (the plan answers 403
 * to everybody else and the editor then does not call this). With «only chosen people» the persons
 * to tick; for both published audiences the state of each service the agent uses.
 */
@Composable
internal fun AgentShareSection(f: AgentForm, plan: SharePlan, onChange: (AgentForm) -> Unit) {
    var confirming by remember { mutableStateOf<String?>(null) }
    Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        if (f.visibility == AgentForm.PEOPLE) {
            Label(Res.string.agents_share_people)
            plan.people.forEach { person ->
                val on = person.id in f.sharedWith
                Row(
                    Modifier.fillMaxWidth().clickable { onChange(f.copy(sharedWith = if (on) f.sharedWith - person.id else f.sharedWith + person.id)) },
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(checked = on, onCheckedChange = { onChange(f.copy(sharedWith = if (it) f.sharedWith + person.id else f.sharedWith - person.id)) })
                    Text(person.name.ifBlank { person.id }, style = MaterialTheme.typography.bodyMedium)
                }
            }
            if (f.sharedWith.isEmpty()) {
                Text(stringResource(Res.string.agents_share_people_none), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.error)
            }
            if (plan.plan.notMembers.isNotEmpty()) {
                Text(stringResource(Res.string.agents_share_not_members, plan.plan.notMembers.joinToString(", ")),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
        if (plan.plan.servers.isNotEmpty()) {
            Label(Res.string.agents_share_services)
            plan.plan.servers.forEach { s ->
                OutlinedCard(Modifier.fillMaxWidth()) {
                    Column(Modifier.padding(horizontal = Space.md, vertical = Space.sm)) {
                        Text(s.slug, style = MaterialTheme.typography.titleSmall, fontFamily = FontFamily.Monospace)
                        val confirmed = s.slug in f.shareHousehold
                        if (s.state == "household_unmarked" && confirmed) {
                            Text(stringResource(Res.string.agents_share_s_confirmed), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                            TextButton(onClick = { onChange(f.copy(shareHousehold = f.shareHousehold - s.slug)) }) {
                                Text(stringResource(Res.string.agents_share_undo))
                            }
                        } else if (s.state == "household_unmarked") {
                            TextButton(onClick = { confirming = s.slug }) { Text(stringResource(Res.string.agents_share_as_is)) }
                        } else {
                            val label = when (s.state) {
                                "per_person" -> Res.string.agents_share_s_auto
                                "household" -> Res.string.agents_share_s_household
                                "admin_only" -> Res.string.agents_share_s_admin
                                else -> Res.string.agents_share_s_shared
                            }
                            Text(stringResource(label), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant)
                        }
                    }
                }
            }
        }
    }
    confirming?.let { slug ->
        AlertDialog(
            onDismissRequest = { confirming = null },
            title = { Text(stringResource(Res.string.agents_share_confirm_title, slug)) },
            text = { Text(stringResource(Res.string.agents_share_confirm_text)) },
            confirmButton = { TextButton(onClick = {
                confirming = null
                onChange(f.copy(shareHousehold = f.shareHousehold + slug))
            }) { Text(stringResource(Res.string.agents_share_as_is)) } },
            dismissButton = { TextButton(onClick = { confirming = null }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

/** After a save: what did not happen (refused, held, not_members, household_pending). */
@Composable
fun AgentShareReport(publish: AgentPublish, onDismiss: () -> Unit) {
    val lines = publish.issues().map { i ->
        val res = when (i.kind) {
            ShareIssueKind.REFUSED -> Res.string.agents_share_report_refused
            ShareIssueKind.HELD -> Res.string.agents_share_report_held
            ShareIssueKind.NOT_MEMBERS -> Res.string.agents_share_report_not_members
            ShareIssueKind.HOUSEHOLD_PENDING -> Res.string.agents_share_report_household
        }
        stringResource(res, i.items.joinToString(", "))
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.agents_share_report_title)) },
        text = { Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) { lines.forEach { Text(it) } } },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close)) } },
    )
}
