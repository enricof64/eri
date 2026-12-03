// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import io.github.enricof64.eri.brainshell.spaces.rememberSpaces
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.BrainServices
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.ktor.client.HttpClient
import kotlinx.coroutines.CoroutineScope

/**
 * What ERI Brain on iOS gives the shell to draw Progetti (SPEC 681, 834): the [BrainServices] the shared work screens ask
 * for (Android's `AppContainer` is the other implementation) and the [host] for what only the platform can do.
 * Null in [io.github.enricof64.eri.brainshell.BrainShellEnv] = no Progetti section: the app is the shell as before.
 */
class WorkEnv(
    val services: BrainServices,
    val host: WorkHost = NoWorkHost,
    /** DEBUG SEAM: the tab Progetti opens on (`today`, `projects`, `tickets`, `more`) and a ticket to open at once. */
    val devTab: String? = null,
    val devTicket: String? = null,
    /** DEBUG SEAM: `<project id>` or `<project id>:<tab>` (tab = a [ProjectTab] name, any case) to open at once. */
    val devProject: String? = null,
    /** DEBUG SEAM: `<project id>:<project|private>:<draft>` starts that work chat at once; `devProfile` opens the profile page. */
    val devChat: String? = null,
    val devProfile: Boolean = false,
)

/**
 * The [BrainServices] of an app that builds its own objects (iOS' `MainViewController`): the same pieces as Android's
 * `AppContainer`, handed in instead of created, so [repository] is the one the rest of the app already uses
 * (it must have been built with [spaces]).
 */
class SharedBrainServices(
    override val profiles: ProfileStore,
    override val spaces: SpaceStore,
    override val http: HttpClient,
    override val repository: BrainRepository,
    override val sections: SectionsRepository,
    override val appScope: CoroutineScope,
) : BrainServices

/**
 * Progetti inside ERI Brain on iOS (SPEC 834): Panoramica · Progetti · Ticket · Gestione over every work space of the person,
 * a section of «Altro», not a separate shell.
 */
@Composable
fun ProjectsScreen(
    env: WorkEnv,
    ticketRequest: WorkTicketRequest? = null,
    projectRequest: WorkProjectRequest? = null,
    screens: WorkScreens = WorkScreens(),
) {
    val app = env.services
    val spaces = rememberSpaces(app)
    CompositionLocalProvider(LocalWorkHost provides env.host) {
        WorkShell(
            app, SpaceRules.workSpaces(spaces), ticketRequest ?: env.devTicket?.let { WorkTicketRequest(it) }, projectRequest ?: devProject(env.devProject),
            screens = screens, initialTab = devTab(env.devTab),
        )
    }
}

/** The tab named by the debug seam; anything else = Oggi. */
internal fun devTab(name: String?): WorkTab = when (name?.lowercase()) {
    "projects", "progetti" -> WorkTab.PROGETTI
    "tickets", "ticket" -> WorkTab.TICKET
    "more", "altro" -> WorkTab.ALTRO
    else -> WorkTab.OGGI
}

/** `pr_x` or `pr_x:file` → the request; a tab that does not exist = the project's first page. */
internal fun devProject(spec: String?): WorkProjectRequest? {
    val id = spec?.substringBefore(':')?.takeIf { it.isNotBlank() } ?: return null
    val tab = spec.substringAfter(':', "").let { n -> ProjectTab.entries.firstOrNull { it.name.equals(n, ignoreCase = true) } } ?: ProjectTab.PANORAMICA
    return WorkProjectRequest(id, tab = tab)
}

/**
 * «Gestione» of Progetti with the screens drawn by the shared code (SPEC 681.9): the space's «Memorie» and «Diario» (a backend
 * that names the space, [RepositorySectionsBackend] with `space`), and its members and settings (Sistema → Spazi opened on the
 * space). Android has its own in `androidWorkScreens`.
 */
fun sharedWorkScreens(
    app: BrainServices,
    today: () -> String,
    recorder: io.github.enricof64.eri.brainshell.sections.JournalRecorder?,
): WorkScreens = WorkScreens(
    memories = { space ->
        val scope = androidx.compose.runtime.rememberCoroutineScope()
        val loaders = androidx.compose.runtime.remember(space) {
            io.github.enricof64.eri.brainshell.sections.SectionLoaders(
                io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend(app.repository, space), scope, today,
            )
        }
        io.github.enricof64.eri.brainshell.sections.MemoriesScreen(loaders.memoryActions, imePadding = true)
    },
    journal = { space ->
        val scope = androidx.compose.runtime.rememberCoroutineScope()
        val loaders = androidx.compose.runtime.remember(space) {
            io.github.enricof64.eri.brainshell.sections.SectionLoaders(
                io.github.enricof64.eri.brainshell.sections.RepositorySectionsBackend(app.repository, space), scope, today,
            )
        }
        io.github.enricof64.eri.brainshell.sections.JournalScreen(loaders.journal, recorder = recorder, todayIso = loaders.todayIso)
    },
    members = { space ->
        val scope = androidx.compose.runtime.rememberCoroutineScope()
        val errors = rememberWorkErrorTexts()
        val controller = androidx.compose.runtime.remember(space) {
            io.github.enricof64.eri.brainshell.spaces.SpacesController(app, scope) { errors.of(it) }
        }
        androidx.compose.runtime.LaunchedEffect(space) { controller.open(space) }
        androidx.compose.runtime.DisposableEffect(space) { onDispose { controller.close() } }
        io.github.enricof64.eri.brainshell.spaces.SpacesScreen(controller)
    },
)

/**
 * A work link names [target] (a space id, or null): Progetti opens when it is a space of the person's (the list is read again
 * once when the id is unknown). False = a space the person does not have (SPEC §131, the rule of
 * [io.github.enricof64.eri.shared.spaces.ProjectsAccess.forLink]).
 */
suspend fun openWorkLink(app: BrainServices, profileId: String, target: String?): Boolean {
    if (target != null && app.spaces.snapshot(profileId).spaces.none { it.id == target }) runCatching { app.repository.refreshSpaces() }
    val snap = app.spaces.snapshot(profileId)
    return io.github.enricof64.eri.shared.spaces.ProjectsAccess.forLink(target, snap) == io.github.enricof64.eri.shared.spaces.ProjectsAccess.Link.OPEN
}
