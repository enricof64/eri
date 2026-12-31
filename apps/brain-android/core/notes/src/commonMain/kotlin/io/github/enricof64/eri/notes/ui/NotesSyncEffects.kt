// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import io.github.enricof64.eri.notes.resources.Res
import io.github.enricof64.eri.notes.resources.conflicts_made
import io.github.enricof64.eri.shared.net.ServerReachability
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.pluralStringResource

/** «N notes changed in two places»: the count of conflict copies one sync made, and when (so the same count twice still shows). */
internal data class ConflictNotice(val count: Int, val at: Long)

/**
 * Keeps the notes in step with the server without the person doing anything (Android: `NotesHome`'s
 * `LifecycleStartEffect` and `LaunchedEffect(online)`; iOS only synced once at launch and after her own edits):
 *  - at launch and every time the app comes back to the foreground, pull what changed elsewhere and push what waits;
 *  - when the server is reachable again after a failure, sync (while it is not, ask the rule to re-evaluate its back-off);
 *  - when a sync made conflict copies, tell her once through [onConflicts].
 */
@Composable
internal fun NotesSyncEffects(env: NotesEnv, onConflicts: (ConflictNotice) -> Unit) {
    val sync = env.sync ?: return
    // a sync already running is never cancelled mid-write (the engine's own lock queues the next one)
    LifecycleResumeEffect(sync) {
        env.scope.launch { sync.refresh(); sync.syncNow(); env.reminders?.reconcile() }
        onPauseOrDispose { }
    }
    env.reachability?.let { reach ->
        LaunchedEffect(reach, sync) { watchServer(reach, SERVER_POLL_MS) { sync.syncNow() } }
    }
    LaunchedEffect(sync) {
        sync.conflictsMade.collect { ids -> onConflicts(ConflictNotice(ids.size, env.clock())) }
    }
}

/** How often an offline phone asks the reachability rule whether its back-off is over. */
internal const val SERVER_POLL_MS = 15_000L

/**
 * While the server is unreachable, re-evaluates [reach] every [pollMs] (its back-off ends by itself, nothing else tells it);
 * the moment it is reachable again after having been down, runs [syncNow]. Does nothing while it was never down: the
 * foreground effect already synced.
 */
internal suspend fun watchServer(reach: ServerReachability, pollMs: Long, syncNow: suspend () -> Unit) {
    var wasDown = false
    reach.onlineFlow.collectLatest { online ->
        if (online) {
            if (wasDown) { wasDown = false; syncNow() }
        } else {
            wasDown = true
            while (true) {
                delay(pollMs)
                reach.publish()
            }
        }
    }
}

/** The conflict notice at the bottom of the screen; a tap or 6 seconds dismisses it. */
@Composable
internal fun ConflictNoticeBar(notice: ConflictNotice, modifier: Modifier = Modifier, onDismiss: () -> Unit) {
    LaunchedEffect(notice) { delay(6_000); onDismiss() }
    val c = BrainTheme.colors
    Text(
        pluralStringResource(Res.plurals.conflicts_made, notice.count, notice.count),
        style = BrainType.bodySmall, color = c.bg,
        modifier = modifier.navigationBarsPadding().padding(start = 16.dp, end = 16.dp, bottom = 96.dp)
            .clip(RoundedCornerShape(Radii.row)).background(c.t1).clickable(onClick = onDismiss).padding(horizontal = 16.dp, vertical = 12.dp),
    )
}
