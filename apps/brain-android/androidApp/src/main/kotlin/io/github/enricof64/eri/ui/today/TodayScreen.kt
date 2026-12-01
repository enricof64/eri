// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.today

import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.inbox.Inbox
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.today.full.TodayFullScreen
import io.github.enricof64.eri.today.full.TodayLink
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav

/** Opens a section from the home (the same channel as the deep links). */
fun openSection(s: AppSection) = SectionNav.open(SectionNav.Request(s))

/** Where a row of «Serve a te» leads on Android: ERI (a conversation id is not routable from here yet, the chat opens). */
fun openNeedsYou(@Suppress("UNUSED_PARAMETER") item: NeedsYouItem) = openSection(AppSection.ERI)

private fun TodayLink.section(): AppSection = when (this) {
    TodayLink.CALENDAR -> AppSection.CALENDARIO
    TodayLink.TASKS -> AppSection.TASK
    TodayLink.NOTIFICATIONS -> AppSection.NOTIFICHE
    TodayLink.PEOPLE -> AppSection.CONTATTI
    TodayLink.FINANCE -> AppSection.FINANZA
    TodayLink.HEALTH -> AppSection.SALUTE
    TodayLink.JOURNAL -> AppSection.DIARIO
    TodayLink.LOCATION -> AppSection.MAPPA
}

/**
 * «Oggi» of ERI Brain: the screen is `:core:today`'s [TodayFullScreen]; this is the Android glue (the view model, the unread
 * count of the inbox, the toast of a task that did not update, the sections the cards lead to).
 */
@Composable
fun TodayScreen(
    vm: TodayViewModel, displayName: String?, modifier: Modifier = Modifier,
    /** A «Needs you» row was tapped: ERI (approvals and questions are answered there). */
    onOpenNeedsYou: (NeedsYouItem) -> Unit = ::openNeedsYou,
    topBar: @Composable () -> Unit = {},
) {
    val ui by vm.state.collectAsStateWithLifecycle()
    val extras by vm.extras.collectAsStateWithLifecycle()
    val done by vm.doneTasks.collectAsStateWithLifecycle()
    val unread by Inbox.unread.collectAsStateWithLifecycle()
    val taskError by vm.taskError.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val res = LocalResources.current
    LaunchedEffect(taskError) {
        taskError?.let { Toast.makeText(ctx, res.getString(R.string.today_task_not_updated, it), Toast.LENGTH_LONG).show(); vm.consumeTaskError() }
    }
    TodayFullScreen(
        ui, extras, unread, done, displayName, AndroidTodayFormats,
        onRefresh = vm::refresh, onToggleTask = vm::toggleTask, onOpen = { openSection(it.section()) }, onOpenNeedsYou = onOpenNeedsYou,
        modifier = modifier, topBar = topBar,
    )
}
