// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.sections

import io.github.enricof64.eri.AppContainer
import android.net.Uri
import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.brainshell.sections.AgendaController
import io.github.enricof64.eri.brainshell.sections.AgendaHost
import io.github.enricof64.eri.brainshell.sections.AgendaScreen
import io.github.enricof64.eri.brainshell.sections.AgendaView
import io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.model.CalendarEvent
import java.time.LocalDate

/**
 * ERI Brain's Agenda is the shared screen of `:core:brainshell` (SPEC 550); what stays here is what only Android has: the
 * controller kept alive by a ViewModel, the profile switch, the tablet split, the back gesture and the `geo:` intent.
 */
class CalendarViewModel(app: BrainServices) : SectionViewModel(app) {
    val agenda = AgendaController(RepositorySectionsBackend(app.repository).let { b -> (app as? AppContainer)?.offlinePack?.let { io.github.enricof64.eri.brainshell.offline.OfflineSectionsBackend(b, it) } ?: b }, viewModelScope) { LocalDate.now().toString() }

    override fun onProfileChanged() = agenda.reset()

    /** Debug design gallery and the parity screenshots: fixed sample events, no server. */
    internal fun preview(events: List<CalendarEvent>, view: AgendaView) = agenda.preview(events, view)
    internal fun open(e: CalendarEvent?) = agenda.open(e)
}

@Composable
fun CalendarScreen() {
    val ctx = LocalContext.current
    val vm = viewModel { CalendarViewModel(ctx.container) }
    val host = remember(ctx) {
        AgendaHost(
            headerTop = 22.dp, headerBottom = 16.dp,
            splitAt = ListDetailBreakpoint,
            openMap = { place -> openLink(ctx, "geo:0,0?q=" + Uri.encode(place)) },
            back = { enabled, onBack -> BackHandler(enabled, onBack) },
        )
    }
    AgendaScreen(vm.agenda, host = host)
}
