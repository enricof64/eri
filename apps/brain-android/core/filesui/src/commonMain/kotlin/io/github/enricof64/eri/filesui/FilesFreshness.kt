// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.material3.RadioButton
import androidx.compose.ui.Alignment
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.BrowseState
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/** What the small line under the folder name says about the list on screen. */
internal object Freshness {
    enum class Kind { REFRESHING, UPDATED }

    /** [ageMs] is how old the list is (for the cached list being refreshed, and for an "updated N ago" line). */
    data class Line(val kind: Kind, val ageMs: Long)

    /**
     * The line to show, or null for none. While the server is asked again behind a cached list: "Updating…". Once a live answer is a
     * minute old or more: "Updated N min ago" (a fresh answer says nothing: a line on every screen would only be noise). A list
     * served because the server cannot be reached has its own banner, so no line here.
     */
    fun of(s: BrowseState, now: Long): Line? {
        val at = s.updatedAtMs
        return when {
            s.offline != null -> null
            s.refreshing -> Line(Kind.REFRESHING, s.stale?.ageMs ?: 0)
            at != null && now - at >= 60_000 -> Line(Kind.UPDATED, now - at)
            else -> null
        }
    }
}

@Composable
internal fun FreshnessLine(state: BrowseState, nowMs: () -> Long) {
    var tick by remember { mutableStateOf(nowMs()) }
    // the age moves while the screen stays open
    LaunchedEffect(state.updatedAtMs) { while (true) { tick = nowMs(); delay(30_000) } }
    val line = Freshness.of(state, tick) ?: return
    Column(Modifier.fillMaxWidth()) {
        if (line.kind == Freshness.Kind.REFRESHING) LinearProgressIndicator(Modifier.fillMaxWidth().height(2.dp))
        val text = when (line.kind) {
            Freshness.Kind.REFRESHING -> stringResource(Res.string.files_refreshing)
            Freshness.Kind.UPDATED -> stringResource(Res.string.files_updated_ago, ageText(line.ageMs))
        }
        Text(text, Modifier.padding(horizontal = 16.dp, vertical = 2.dp), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
    }
}

@Composable
internal fun ageText(ms: Long): String {
    val a = FilesFormat.age(ms)
    return when (a.unit) {
        FilesFormat.Unit.NOW -> stringResource(Res.string.age_now)
        FilesFormat.Unit.MINUTES -> stringResource(Res.string.age_minutes, a.n)
        FilesFormat.Unit.HOURS -> stringResource(Res.string.age_hours, a.n)
        FilesFormat.Unit.DAYS -> stringResource(Res.string.age_days, a.n)
    }
}

/**
 * Clears the local copies that are past their time when the screen opens, then about every 24 hours while it stays open
 * ([LocalFileHost.sweepExpired]). Never throws: a failed pass is tried again at the next one.
 */
@Composable
fun PeriodicLocalSweep(local: LocalFileHost) {
    LaunchedEffect(local) {
        while (true) {
            try { local.sweepExpired() } catch (e: kotlinx.coroutines.CancellationException) { throw e } catch (_: Exception) { }
            delay(SWEEP_EVERY_MS)
        }
    }
}

internal const val SWEEP_EVERY_MS = 24L * 60 * 60 * 1000

/** "Keep opened files for": the choices of [io.github.enricof64.eri.files.KeepDays] as radio rows. [changed] runs after a new choice is saved. */
@Composable
internal fun KeepSettingCard(keep: io.github.enricof64.eri.files.KeepDays, changed: () -> Unit, modifier: Modifier = Modifier) {
    var days by remember(keep) { mutableStateOf(keep.days) }
    Column(modifier.fillMaxWidth().selectableGroup()) {
        Text(stringResource(Res.string.keep_title), style = MaterialTheme.typography.titleSmall, modifier = Modifier.semantics { heading() })
        Text(stringResource(Res.string.keep_blurb), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        for (d in io.github.enricof64.eri.files.KeepDays.CHOICES) {
            val label = stringResource(keepLabel(d))
            Row(
                Modifier.fillMaxWidth().heightIn(min = 48.dp).selectable(selected = days == d, role = Role.RadioButton, onClick = {
                    if (days != d) { days = d; keep.days = d; changed() }
                }),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                RadioButton(selected = days == d, onClick = null)
                Text(label, Modifier.padding(start = 12.dp))
            }
        }
    }
}

internal fun keepLabel(days: Int): org.jetbrains.compose.resources.StringResource = when (days) {
    1 -> Res.string.keep_1d
    7 -> Res.string.keep_7d
    30 -> Res.string.keep_30d
    else -> Res.string.keep_always
}
