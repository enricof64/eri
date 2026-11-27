package io.github.enricof64.eri.brainshell.work

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.spaces.rememberSpaces
import io.github.enricof64.eri.brainshell.spaces.rememberWorkLens
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.ShellKind
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.github.enricof64.eri.shared.spaces.WorkLensStore
import io.ktor.client.HttpClient
import kotlinx.coroutines.CoroutineScope

/**
 * What ERI Brain on iOS gives the shell to draw the Lavoro lens (SPEC 681): the [BrainServices] the shared work screens ask
 * for (Android's `AppContainer` is the other implementation) and the [host] for what only the platform can do.
 * Null in [io.github.enricof64.eri.brainshell.BrainShellEnv] = no lens: the app is the personal shell, as before.
 */
class WorkEnv(
    val services: BrainServices,
    val host: WorkHost = NoWorkHost,
    /** DEBUG SEAM: the tab the lens opens on (`today`, `projects`, `tickets`, `eri`, `more`) and a ticket to open at once. */
    val devTab: String? = null,
    val devTicket: String? = null,
)

/**
 * The [BrainServices] of an app that builds its own objects (iOS' `MainViewController`): the same pieces as Android's
 * `AppContainer`, handed in instead of created, so [repository] is the one the rest of the app already uses
 * (it must have been built with [spaces]).
 */
class SharedBrainServices(
    override val profiles: ProfileStore,
    override val spaces: SpaceStore,
    override val workLens: WorkLensStore,
    override val http: HttpClient,
    override val repository: BrainRepository,
    override val sections: SectionsRepository,
    override val appScope: CoroutineScope,
) : BrainServices

/** Whether the Lavoro shell replaces the personal one: «Modalità Lavoro» on AND a work space (SPEC §131). */
@Composable
fun rememberWorkShellOn(app: BrainServices): Boolean {
    val spaces = rememberSpaces(app)
    val lens = rememberWorkLens(app, spaces)
    return ShellKind.of(spaces, lens) == ShellKind.WORK
}

/**
 * The Lavoro shell inside ERI Brain on iOS: Oggi · Progetti · ERI · Ticket · Altro over every work space of the person.
 * [orb] is the shell's orb; [section] draws a personal section opened from «Altro».
 */
@Composable
fun WorkLensScreen(
    env: WorkEnv,
    profile: Profile?,
    onProfileClick: () -> Unit,
    ticketRequest: WorkTicketRequest? = null,
    projectRequest: WorkProjectRequest? = null,
    section: @Composable (AppSection, Modifier) -> Unit = { _, _ -> },
    orb: @Composable (onTap: () -> Unit) -> Unit,
) {
    val app = env.services
    val spaces = rememberSpaces(app)
    CompositionLocalProvider(LocalWorkHost provides env.host) {
        WorkShell(
            app, SpaceRules.workSpaces(spaces), profile, onProfileClick, ticketRequest ?: env.devTicket?.let { WorkTicketRequest(it) }, projectRequest,
            sectionContent = section, initialTab = devTab(env.devTab), orb = orb,
        )
    }
}

/** The tab named by the debug seam; anything else = Oggi. */
internal fun devTab(name: String?): WorkTab = when (name?.lowercase()) {
    "projects", "progetti" -> WorkTab.PROGETTI
    "tickets", "ticket" -> WorkTab.TICKET
    "eri" -> WorkTab.ERI
    "more", "altro" -> WorkTab.ALTRO
    else -> WorkTab.OGGI
}
