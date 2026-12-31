// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.HandoffStatus
import io.github.enricof64.eri.tasks.data.WorkHandoff
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * The hand-off chip of a Work row (SPEC §434): «Ada · working». Tapping it opens that agent's board on the web (the
 * link is the server's, in the exact shape [WorkTaskRules.boardLink] accepts); without a link it is a plain label.
 */
@Composable
internal fun HandoffChip(h: WorkHandoff, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    val link = WorkTaskRules.boardLink(h)
    val who = h.name?.takeIf { it.isNotBlank() } ?: stringResource(Res.string.work_handoff_agent_unknown)
    val status = stringResource(when (WorkTaskRules.handoffStatus(h)) {
        HandoffStatus.Queued -> Res.string.work_handoff_status_queued
        HandoffStatus.Running -> Res.string.work_handoff_status_running
        HandoffStatus.Blocked -> Res.string.work_handoff_status_blocked
        HandoffStatus.Done -> Res.string.work_handoff_status_done
        HandoffStatus.Failed -> Res.string.work_handoff_status_failed
    })
    val cd = stringResource(if (link != null) Res.string.work_handoff_cd else Res.string.work_handoff_cd_nolink, who, status)
    val tone = when (WorkTaskRules.handoffStatus(h)) {
        HandoffStatus.Blocked, HandoffStatus.Failed -> c.rose
        HandoffStatus.Running -> c.lilac
        else -> c.t2
    }
    Text(
        stringResource(Res.string.work_handoff_chip, who, status),
        style = BrainType.meta, color = tone, maxLines = 1, overflow = TextOverflow.Ellipsis,
        modifier = modifier.clip(RoundedCornerShape(Radii.chip)).background(c.s1)
            .then(if (link != null) Modifier.clickable(role = Role.Button) { runCatching { uri.openUri(link) } } else Modifier)
            .semantics { contentDescription = cd }
            .heightIn(min = 24.dp).padding(horizontal = 8.dp, vertical = 3.dp),
    )
}
