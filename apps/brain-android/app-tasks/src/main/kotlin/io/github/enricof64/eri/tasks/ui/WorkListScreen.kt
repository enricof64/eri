package io.github.enricof64.eri.tasks.ui

import android.content.Context
import android.content.Intent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import io.github.enricof64.eri.tasks.BuildConfig
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.HandoffStatus
import io.github.enricof64.eri.tasks.data.WorkHandoff
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.data.WorkTasks
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * «Lavoro: assegnati a me» (SPEC §71.2, §79): read-only, next to the personal
 * lists. A tap opens the ticket in the Second Brain app (its Lavoro shell);
 * nothing here is edited, completed or copied into a personal list.
 */
@Composable
fun WorkListScreen(work: WorkTasks?, error: String?, onMenu: () -> Unit) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding()) {
        Row(Modifier.fillMaxWidth().padding(start = 6.dp, end = 16.dp, top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = onMenu) { Icon(Icons.Rounded.Menu, stringResource(R.string.menu), tint = c.t1) }
            Column(Modifier.weight(1f)) {
                Text(stringResource(R.string.work_list_title), style = BrainType.screenTitle.copy(fontSize = BrainType.screenTitle.fontSize * 0.8f), color = c.t1)
                Text(stringResource(R.string.work_list_subtitle), style = BrainType.meta, color = c.t3)
            }
        }
        val items = work?.items?.let(WorkTaskRules::sorted).orEmpty()
        LazyColumn(contentPadding = PaddingValues(horizontal = 14.dp, vertical = 10.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            when {
                error != null -> item { Text(error, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(8.dp)) }
                work == null -> item { Text(stringResource(R.string.work_list_loading), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(8.dp)) }
                items.isEmpty() -> item { Text(stringResource(R.string.work_list_empty), style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(8.dp)) }
                else -> items(items, key = { it.id.ifBlank { it.key } }) { t ->
                    val link = WorkTaskRules.safeLink(t)
                    val cd = stringResource(R.string.work_list_open_cd, t.key, t.title)
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(RoundedCornerShape(14.dp))
                            .clickable(enabled = link != null, role = Role.Button) { link?.let { openInSecondBrain(ctx, it) } }
                            .semantics { contentDescription = cd }
                            .padding(horizontal = 10.dp, vertical = 8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(12.dp),
                    ) {
                        // the Lavoro tint (lilac): this row is a work ticket, not a personal task
                        androidx.compose.foundation.layout.Box(Modifier.size(8.dp).clip(CircleShape).background(c.lilac))
                        Column(Modifier.weight(1f)) {
                            Text(t.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                            Text(WorkTaskRules.meta(t), style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                            // SPEC §433: who the ticket was handed to; a row with no record is drawn as before
                            WorkTaskRules.chip(t)?.let { HandoffChip(it, Modifier.padding(top = 4.dp)) }
                        }
                        t.due?.take(10)?.let { d ->
                            Text(d, style = BrainType.mono, color = if (t.dueSoon) c.rose else c.t3)
                        }
                    }
                }
            }
        }
    }
}

/** The ticket opens in Second Brain only (explicit package): no other app can catch the link. */
private fun openInSecondBrain(ctx: Context, link: String) {
    runCatching {
        ctx.startActivity(Intent(Intent.ACTION_VIEW, link.toUri()).setPackage(BuildConfig.SECOND_BRAIN_PACKAGE)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }
}

/** SPEC §433: «Ada · working»; a tap opens that agent's board on the web (the server's link, exact shape only). */
@Composable
private fun HandoffChip(h: WorkHandoff, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val link = WorkTaskRules.boardLink(h)
    val who = h.name?.takeIf { it.isNotBlank() } ?: stringResource(R.string.work_handoff_agent_unknown)
    val st = WorkTaskRules.handoffStatus(h)
    val status = stringResource(when (st) {
        HandoffStatus.Queued -> R.string.work_handoff_status_queued
        HandoffStatus.Running -> R.string.work_handoff_status_running
        HandoffStatus.Blocked -> R.string.work_handoff_status_blocked
        HandoffStatus.Done -> R.string.work_handoff_status_done
        HandoffStatus.Failed -> R.string.work_handoff_status_failed
    })
    val cd = stringResource(if (link != null) R.string.work_handoff_cd else R.string.work_handoff_cd_nolink, who, status)
    val tone = when (st) { HandoffStatus.Blocked, HandoffStatus.Failed -> c.rose; HandoffStatus.Running -> c.lilac; else -> c.t2 }
    Text(
        stringResource(R.string.work_handoff_chip, who, status),
        style = BrainType.meta, color = tone, maxLines = 1, overflow = TextOverflow.Ellipsis,
        modifier = modifier.clip(RoundedCornerShape(10.dp)).background(c.s1)
            .then(if (link != null) Modifier.clickable(role = Role.Button) {
                runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, link.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }
            } else Modifier)
            .semantics { contentDescription = cd }
            .heightIn(min = 24.dp).padding(horizontal = 8.dp, vertical = 3.dp),
    )
}
