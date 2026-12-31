// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.offline

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.offline_age_days
import io.github.enricof64.eri.brainshell.resources.offline_age_hours
import io.github.enricof64.eri.brainshell.resources.offline_age_minutes
import io.github.enricof64.eri.brainshell.resources.offline_age_now
import io.github.enricof64.eri.brainshell.resources.offline_banner
import io.github.enricof64.eri.brainshell.resources.offline_banner_old
import io.github.enricof64.eri.brainshell.resources.offline_status_failed_other
import io.github.enricof64.eri.brainshell.resources.offline_status_failed_unreachable
import io.github.enricof64.eri.brainshell.resources.offline_status_never
import io.github.enricof64.eri.brainshell.resources.offline_status_title
import io.github.enricof64.eri.brainshell.resources.offline_status_truncated
import io.github.enricof64.eri.brainshell.resources.offline_status_update
import io.github.enricof64.eri.brainshell.resources.offline_status_updated
import io.github.enricof64.eri.brainshell.resources.offline_status_updating
import io.github.enricof64.eri.core.sync.offline.PackStatus
import io.github.enricof64.eri.core.sync.offline.PullFailure
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** How a duration reads in the banner: the unit and the count. Pure, tested. */
enum class AgeUnit { NOW, MINUTES, HOURS, DAYS }

data class AgeText(val unit: AgeUnit, val count: Int) {
    companion object {
        fun of(ageMs: Long): AgeText {
            val min = ageMs.coerceAtLeast(0) / 60_000
            return when {
                min < 1 -> AgeText(AgeUnit.NOW, 0)
                min < 60 -> AgeText(AgeUnit.MINUTES, min.toInt())
                min < 60 * 48 -> AgeText(AgeUnit.HOURS, (min / 60).toInt())
                else -> AgeText(AgeUnit.DAYS, (min / (60 * 24)).toInt())
            }
        }
    }
}

@Composable
private fun AgeText.text(): String = when (unit) {
    AgeUnit.NOW -> stringResource(Res.string.offline_age_now)
    AgeUnit.MINUTES -> stringResource(Res.string.offline_age_minutes, count)
    AgeUnit.HOURS -> stringResource(Res.string.offline_age_hours, count)
    AgeUnit.DAYS -> stringResource(Res.string.offline_age_days, count)
}

/**
 * The staleness banner: shown while a screen displays the copy on the phone instead of the server's answer. One line over the
 * content, never a screen of its own; it goes away by itself when the server answers again.
 */
@Composable
fun OfflineBanner(host: OfflinePackHost, modifier: Modifier = Modifier) {
    val notice by host.notice.collectAsState()
    val n = notice ?: return
    val c = BrainTheme.colors
    val age = AgeText.of(n.ageMs).text()
    Surface(
        color = c.amberContainer,
        shape = RoundedCornerShape(Radii.row),
        modifier = modifier.windowInsetsPadding(WindowInsets.safeDrawing).padding(horizontal = 12.dp, vertical = 6.dp).fillMaxWidth(),
    ) {
        Text(
            if (n.veryOld) stringResource(Res.string.offline_banner_old, age) else stringResource(Res.string.offline_banner, age),
            style = BrainType.bodySmall,
            color = c.amberDeep,
            modifier = Modifier.padding(horizontal = 14.dp, vertical = 8.dp),
        )
    }
}

/** The one status row in Settings: when the copy was updated, why it was not, and «Update now». */
@Composable
fun OfflinePackStatusCard(host: OfflinePackHost, profileId: String) {
    val c = BrainTheme.colors
    val sync = host.syncFor(profileId)
    val status: PackStatus by sync.status.collectAsState()
    val scope = rememberCoroutineScope()
    androidx.compose.runtime.LaunchedEffect(sync) { sync.stored() }   // fills the status after a restart
    val last = status.lastSyncAtMs
    BrainCard {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.weight(1f)) {
                Text(stringResource(Res.string.offline_status_title), style = BrainType.cardTitle, color = c.t1)
                Text(
                    when {
                        status.syncing -> stringResource(Res.string.offline_status_updating)
                        last == null -> stringResource(Res.string.offline_status_never)
                        else -> stringResource(Res.string.offline_status_updated, AgeText.of(host.nowMs() - last).text())
                    },
                    style = BrainType.bodySmall, color = c.t2,
                )
                when (status.lastFailure) {
                    null -> Unit
                    PullFailure.OFFLINE -> Text(stringResource(Res.string.offline_status_failed_unreachable), style = BrainType.bodySmall, color = c.t3)
                    else -> Text(stringResource(Res.string.offline_status_failed_other), style = BrainType.bodySmall, color = c.t3)
                }
                if (status.truncated) Text(stringResource(Res.string.offline_status_truncated), style = BrainType.bodySmall, color = c.t3)
            }
            TextButton(enabled = !status.syncing, onClick = { scope.launch { sync.refresh() } }) { Text(stringResource(Res.string.offline_status_update)) }
        }
    }
}
