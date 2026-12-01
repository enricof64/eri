// SPDX-License-Identifier: AGPL-3.0-only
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
    screens: WorkScreens = WorkScreens(),
    orb: @Composable (onTap: () -> Unit) -> Unit,
) {
    val app = env.services
    val spaces = rememberSpaces(app)
    CompositionLocalProvider(LocalWorkHost provides env.host) {
        WorkShell(
            app, SpaceRules.workSpaces(spaces), profile, onProfileClick, ticketRequest ?: env.devTicket?.let { WorkTicketRequest(it) }, projectRequest ?: devProject(env.devProject),
            sectionContent = section, screens = screens, initialTab = devTab(env.devTab), orb = orb,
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

/** `pr_x` or `pr_x:file` → the request; a tab that does not exist = the project's first page. */
internal fun devProject(spec: String?): WorkProjectRequest? {
    val id = spec?.substringBefore(':')?.takeIf { it.isNotBlank() } ?: return null
    val tab = spec.substringAfter(':', "").let { n -> ProjectTab.entries.firstOrNull { it.name.equals(n, ignoreCase = true) } } ?: ProjectTab.PANORAMICA
    return WorkProjectRequest(id, tab = tab)
}

/**
 * «Altro» of the Lavoro lens with the personal screens drawn by the shared code (SPEC 681.9): the grid of sections, the space's
 * «Memorie» and «Diario» (a backend that names the space, [RepositorySectionsBackend] with `space`), and its members and settings
 * (Sistema → Spazi opened on the space). [onSettings] is the grid's Settings tile. Android has its own in `androidWorkScreens`.
 */
fun sharedWorkScreens(
    app: BrainServices,
    today: () -> String,
    recorder: io.github.enricof64.eri.brainshell.sections.JournalRecorder?,
    onSettings: () -> Unit,
): WorkScreens = WorkScreens(
    more = { onPick ->
        io.github.enricof64.eri.brainshell.nav.AltroGrid(
            sections = io.github.enricof64.eri.brainshell.sections.IOS_SECTIONS.keys, unread = 0, onPick = onPick, onSettings = onSettings,
        )
    },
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
 * A work link names [target] (a space id, or null): the lens goes on when it is a space of the person's (the list is read again
 * once when the id is unknown), stays as it is for a personal or no space. False = a space the person does not have (SPEC §131,
 * the rule of Android's `MainActivity.openInLens`: [io.github.enricof64.eri.shared.spaces.WorkLens.forLink]).
 */
suspend fun openWorkLink(app: BrainServices, profileId: String, target: String?): Boolean {
    if (target != null && app.spaces.snapshot(profileId).spaces.none { it.id == target }) runCatching { app.repository.refreshSpaces() }
    val snap = app.spaces.snapshot(profileId)
    return when (io.github.enricof64.eri.shared.spaces.WorkLens.forLink(target, snap)) {
        io.github.enricof64.eri.shared.spaces.WorkLens.Link.UNAVAILABLE -> false
        io.github.enricof64.eri.shared.spaces.WorkLens.Link.ON -> { app.workLens.set(profileId, true); true }
        io.github.enricof64.eri.shared.spaces.WorkLens.Link.KEEP -> {
            if (io.github.enricof64.eri.shared.spaces.WorkLens.available(snap)) app.workLens.set(profileId, true)
            true
        }
    }
}
