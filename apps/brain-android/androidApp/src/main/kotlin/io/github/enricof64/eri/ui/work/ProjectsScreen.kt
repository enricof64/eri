// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.work

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.brainshell.spaces.rememberSpaces
import io.github.enricof64.eri.brainshell.work.LocalWorkHost
import io.github.enricof64.eri.brainshell.work.WorkProjectRequest
import io.github.enricof64.eri.brainshell.work.WorkShell
import io.github.enricof64.eri.brainshell.work.WorkTicketRequest
import io.github.enricof64.eri.brainshell.work.WorkViewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.spaces.SpaceRules
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.yield

/**
 * A ticket or a project asked from outside (a deep link, a notification, ERI Task): the section of Progetti acts on it once
 * and clears it, so reopening the section later does not reopen what was closed.
 */
object ProjectsRequests {
    val ticket = MutableStateFlow<WorkTicketRequest?>(null)
    val project = MutableStateFlow<WorkProjectRequest?>(null)
}

/** Progetti (SPEC 834): a normal section of «Altro» (it was the body of the «Lavoro» shell, with its own bar and icon). */
@Composable
fun ProjectsScreen() {
    val context = LocalContext.current
    val app = context.container
    val spaces = rememberSpaces(app)
    val ticket by ProjectsRequests.ticket.collectAsState()
    val project by ProjectsRequests.project.collectAsState()
    LaunchedEffect(ticket, project) {
        if (ticket == null && project == null) return@LaunchedEffect
        yield()   // the shell below has read the request in its own effect
        ProjectsRequests.ticket.value = null
        ProjectsRequests.project.value = null
    }
    val host = remember(context, app) { AndroidWorkHost(context, app) }
    CompositionLocalProvider(LocalWorkHost provides host) {
        WorkShell(
            app, SpaceRules.workSpaces(spaces), ticket, project,
            screens = androidWorkScreens(app),
            viewModelFor = { id -> androidx.lifecycle.viewmodel.compose.viewModel(key = "work-$id") { WorkViewModel(app, id) } },
        )
    }
}
