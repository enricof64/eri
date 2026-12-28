// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import android.graphics.Color
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.scaleIn
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.push.PushManager
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.section
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.AssistViewModel
import io.github.enricof64.eri.ui.TabRequest
import io.github.enricof64.eri.ui.HomeScreen
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.profile.ProfileSheet
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.Motion
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch

/** Un deep link da eseguire; `nonce` perché due link uguali di fila contano due volte. */
private data class PendingNav(
    val route: BrainRoute,
    val nonce: Long = System.nanoTime(),
    val space: String? = null,
    /** La notifica dell'archivio da cui arriva il link (tocco nel cassetto o nelle Notifiche). */
    val notificationId: String? = null,
)

class MainActivity : ComponentActivity() {
    /** Deep link `brain://…` arrivati da notifiche, QR o altre app (SPEC §4.A). */
    private val pendingNav = MutableStateFlow<PendingNav?>(null)

    private fun takeIntent(intent: Intent?) {
        // Back from «Accedi con <provider>»: the onboarding finishes it (SPEC §94.6).
        if (io.github.enricof64.eri.ui.oidc.OidcRedirects.offer(intent?.dataString)) return
        val fromNotification = intent?.getStringExtra(io.github.enricof64.eri.inbox.Inbox.EXTRA_NOTIFICATION_ID)
        BrainRoute.parse(intent?.dataString)?.let {
            // SPEC §54.6: `?space=` — the space of the link's target (SPEC §131: never a remembered one)
            pendingNav.value = PendingNav(it, space = io.github.enricof64.eri.shared.spaces.SpaceRules.spaceOfLink(intent?.dataString),
                notificationId = fromNotification)
        }
        // Tocco su una notifica del cassetto: nell'archivio diventa letta.
        fromNotification?.let { id ->
            intent.removeExtra(io.github.enricof64.eri.inbox.Inbox.EXTRA_NOTIFICATION_ID)
            io.github.enricof64.eri.inbox.Inbox.markReadFromNotification(container, id)
        }
    }

    override fun onStart() {
        super.onStart()
        io.github.enricof64.eri.push.BrainFocus.activityStarted(true)
    }

    override fun onStop() {
        io.github.enricof64.eri.push.BrainFocus.activityStarted(false)
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        // Badge delle notifiche: al ritorno in primo piano (una push può essere
        // arrivata ad app chiusa, o letta da un altro dispositivo).
        io.github.enricof64.eri.inbox.Inbox.refreshAsync(container)
        // SPEC brain-assist §182: the settings changed on the web reach this phone
        container.appSettings.syncInBackground()
        // The widget's Briefing: the app opening is a cheap moment to catch up (SPEC §177).
        io.github.enricof64.eri.news.BriefingWork.onAppOpen(this)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        takeIntent(intent)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        // Barre di sistema: icone chiare finché il tema non è noto; poi BrainAppTheme
        // le allinea (chiare sul tema scuro, scure sul chiaro).
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
        )
        super.onCreate(savedInstanceState)
        val app = container
        if (savedInstanceState == null) takeIntent(intent)
        PushManager.registerAll(applicationContext)
        // P4b: la parola di attivazione riparte con l'app in primo piano (Android 14 non lo lascia partire dal background).
        // Checks first (records why it was not alive, e.g. killed), then restarts; a crash-guard pause waits for an explicit tap.
        io.github.enricof64.eri.assist.voice.offline.WakeWordLiveness.check(this, "launch", tryStart = true)
        setContent {
            // Tema (redesign v1): sistema / chiaro / scuro, scelto nelle impostazioni; barre di sistema allineate.
            // The assistant's name is per person (`/v1/me`), cached in the profile and refreshed at session bootstrap.
            val profilesForName by app.profiles.state.collectAsStateWithLifecycle()
            val nameProfile = profilesForName.active
            // back from the background: the name may have been changed on another device or on the web
            val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
            androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
            LaunchedEffect(nameProfile?.id, resumes.intValue) { nameProfile?.id?.let { app.repository.refreshAssistantName(it) } }
            val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, nameProfile?.assistantName, "ERI")
            androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
            BrainAppTheme {
                Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
                    val profiles by app.profiles.state.collectAsStateWithLifecycle()
                    var adding by rememberSaveable { mutableStateOf(false) }
                    var sheet by rememberSaveable { mutableStateOf(false) }
                    val scope = rememberCoroutineScope()

                    val todayVm = viewModel { TodayViewModel(app, onWeather = app.weatherCache::saveFromServer) }
                    val assistVm = viewModel { AssistViewModel(app, applicationContext) }

                    val showOnboarding = profiles.profiles.isEmpty() || adding
                    var tabRequest by remember { mutableStateOf<TabRequest?>(null) }
                    var workTicket by remember { mutableStateOf<io.github.enricof64.eri.brainshell.work.WorkTicketRequest?>(null) }
                    var workProject by remember { mutableStateOf<io.github.enricof64.eri.brainshell.work.WorkProjectRequest?>(null) }
                    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
                    // A `brain://add-profile` link can be fired by any page or app: it asks for a yes first.
                    var inviteFromLink by remember { mutableStateOf(false) }
                    val nav by pendingNav.collectAsStateWithLifecycle()

                    fun toast(text: String) = Toast.makeText(this@MainActivity, text, Toast.LENGTH_LONG).show()
                    fun acceptInvite(parse: InviteParse, fromLink: Boolean = false) {
                        when (parse) {
                            is InviteParse.Ok -> { inviteFromLink = fromLink; invite = parse.invite; adding = true; sheet = false }
                            is InviteParse.Invalid -> toast(parse.reason)
                        }
                    }

                    LaunchedEffect(nav) {
                        val n = nav ?: return@LaunchedEffect
                        val pid = profiles.active?.id
                        /**
                         * SPEC §131, 834: a work ticket or project opens in Progetti, in ITS space ([target]); no space is
                         * remembered. False = refused (a space the person does not have, or no work space) or no profile.
                         */
                        suspend fun openInProjects(target: String?): Boolean {
                            if (pid == null) return false
                            if (target != null && app.spaces.snapshot(pid).spaces.none { it.id == target }) runCatching { app.repository.refreshSpaces() }
                            val snap = app.spaces.snapshot(pid)
                            return when (io.github.enricof64.eri.shared.spaces.ProjectsAccess.forLink(target, snap)) {
                                io.github.enricof64.eri.shared.spaces.ProjectsAccess.Link.UNAVAILABLE -> { toast(getString(R.string.space_unavailable)); false }
                                io.github.enricof64.eri.shared.spaces.ProjectsAccess.Link.OPEN -> true
                            }
                        }
                        when (val r = n.route) {
                            BrainRoute.Today -> { sheet = false; tabRequest = TabRequest(0, n.nonce) }
                            is BrainRoute.Eri -> { sheet = false; tabRequest = TabRequest(1, n.nonce) }
                            BrainRoute.Profiles -> if (profiles.profiles.isNotEmpty()) sheet = true
                            // P7: chiamate e scheda di un numero
                            is BrainRoute.Calls -> { sheet = false; io.github.enricof64.eri.brainshell.nav.SectionNav.openCall(r.id) }
                            is BrainRoute.Caller -> {
                                sheet = false
                                val hit = io.github.enricof64.eri.calls.CallsCore.index(this@MainActivity).lookup(r.number).firstOrNull()
                                if (hit != null && hit.contactId.isNotBlank()) io.github.enricof64.eri.brainshell.nav.SectionNav.openContact(hit.contactId, hit.name)
                                else io.github.enricof64.eri.brainshell.nav.SectionNav.openCall(null)
                            }
                            // the person page of one person (a mention in a chat or in the Brain): Contatti, on that person's page
                            is BrainRoute.Person -> { sheet = false; io.github.enricof64.eri.brainshell.nav.SectionNav.openPerson(r.id, null) }
                            is BrainRoute.Notifications -> {
                                sheet = false
                                io.github.enricof64.eri.brainshell.nav.SectionNav.open(
                                    io.github.enricof64.eri.brainshell.nav.SectionNav.Request(io.github.enricof64.eri.brainshell.nav.AppSection.NOTIFICHE, notificationId = r.id),
                                )
                            }
                            // P9 ops: richiesta di approvazione (dal link nell'archivio delle notifiche)
                            is BrainRoute.Approvals -> {
                                val id = r.id
                                if (id != null) startActivity(io.github.enricof64.eri.approvals.ApprovalsCore.detailIntent(this@MainActivity, id, profiles.active?.id))
                                else io.github.enricof64.eri.brainshell.nav.SectionNav.open(io.github.enricof64.eri.brainshell.nav.SectionNav.Request(io.github.enricof64.eri.brainshell.nav.AppSection.NOTIFICHE))
                            }
                            is BrainRoute.AddProfile -> acceptInvite(r.parse, fromLink = true)
                            // SPEC §77: a work ticket (notification, ERI Task) opens in Progetti, in its space
                            is BrainRoute.WorkTicket -> {
                                sheet = false
                                val target = r.spaceId ?: n.space?.takeIf(io.github.enricof64.eri.shared.spaces.SpaceRules::isWorkId)
                                if (openInProjects(target)) workTicket = io.github.enricof64.eri.brainshell.work.WorkTicketRequest(r.ticketId, target)
                            }
                            // A work project from a deep link opens in Progetti, in its space
                            is BrainRoute.WorkProject -> {
                                sheet = false
                                val target = r.spaceId ?: n.space?.takeIf(io.github.enricof64.eri.shared.spaces.SpaceRules::isWorkId)
                                if (openInProjects(target)) workProject = io.github.enricof64.eri.brainshell.work.WorkProjectRequest(r.projectId, target)
                            }
                            // SPEC §809.5: a project by its one id; the wiki/chat section opens the matching tab of the project page
                            is BrainRoute.Project -> {
                                sheet = false
                                val target = r.spaceId ?: n.space?.takeIf(io.github.enricof64.eri.shared.spaces.SpaceRules::isWorkId)
                                val tab = when (r.section) {
                                    "wiki" -> io.github.enricof64.eri.brainshell.work.ProjectTab.WIKI
                                    "chats" -> io.github.enricof64.eri.brainshell.work.ProjectTab.CHAT
                                    else -> io.github.enricof64.eri.brainshell.work.ProjectTab.PANORAMICA
                                }
                                if (openInProjects(target)) workProject = io.github.enricof64.eri.brainshell.work.WorkProjectRequest(r.projectId, target, tab = tab)
                            }
                            // ERI Code lives in the chat app («Code»): the end-of-run notification lands there
                            is BrainRoute.Code -> if (!io.github.enricof64.eri.chat.ChatHandoff.openCode(this@MainActivity, r.sessionId, n.space)) {
                                sheet = false
                                tabRequest = TabRequest(0, n.nonce)
                                toast(getString(R.string.code_needs_chat_app, getString(R.string.chat_app_name)))
                            }
                            // Le conversazioni (il briefing apre «ERI Agenda») vivono in ERI Chat. Senza
                            // l'app, una notifica si apre per intero nell'archivio invece che su «Oggi».
                            is BrainRoute.Chat -> if (!io.github.enricof64.eri.chat.ChatHandoff.open(this@MainActivity, r.conversationId)) {
                                sheet = false
                                if (n.notificationId != null) {
                                    io.github.enricof64.eri.brainshell.nav.SectionNav.open(
                                        io.github.enricof64.eri.brainshell.nav.SectionNav.Request(io.github.enricof64.eri.brainshell.nav.AppSection.NOTIFICHE, notificationId = n.notificationId),
                                    )
                                } else {
                                    tabRequest = TabRequest(0, n.nonce)
                                    toast(getString(R.string.chat_needs_chat_app, getString(R.string.chat_app_name)))
                                }
                            }
                            // SPEC §832: an invitation to a project (or an answer to one) is answered in ERI Chat's Projects area
                            is BrainRoute.Projects -> if (!io.github.enricof64.eri.chat.ChatHandoff.openProjects(this@MainActivity, r.folderId, r.invites)) {
                                sheet = false
                                if (n.notificationId != null) {
                                    io.github.enricof64.eri.brainshell.nav.SectionNav.open(
                                        io.github.enricof64.eri.brainshell.nav.SectionNav.Request(io.github.enricof64.eri.brainshell.nav.AppSection.NOTIFICHE, notificationId = n.notificationId),
                                    )
                                } else {
                                    tabRequest = TabRequest(0, n.nonce)
                                    toast(getString(R.string.chat_needs_chat_app, getString(R.string.chat_app_name)))
                                }
                            }
                            // New mail belongs to ERI Mail: its notification and its message open there. Without the app the link is never
                            // «unknown»: the person is told where mail lives.
                            is BrainRoute.Mail -> if (!io.github.enricof64.eri.mail.MailHandoff.open(this@MainActivity, r.link)) {
                                sheet = false
                                tabRequest = TabRequest(0, n.nonce)
                                toast(getString(R.string.mail_needs_mail_app))
                            }
                            // an offer of a share in ERI Files is answered there (its inbox), not here
                            is BrainRoute.FilesInvitations -> if (!io.github.enricof64.eri.files.FilesHandoff.open(this@MainActivity, r.id)) {
                                sheet = false
                                if (n.notificationId != null) {
                                    io.github.enricof64.eri.brainshell.nav.SectionNav.open(
                                        io.github.enricof64.eri.brainshell.nav.SectionNav.Request(io.github.enricof64.eri.brainshell.nav.AppSection.NOTIFICHE, notificationId = n.notificationId),
                                    )
                                } else {
                                    tabRequest = TabRequest(0, n.nonce)
                                }
                            }
                            // Check-in: le azioni sono sulla notifica, il tocco apre la giornata.
                            is BrainRoute.Checkin -> { sheet = false; tabRequest = TabRequest(0, n.nonce) }
                            else -> {
                                sheet = false
                                val sec = r.section
                                if (sec != null) {
                                    io.github.enricof64.eri.brainshell.nav.SectionNav.open(
                                        io.github.enricof64.eri.brainshell.nav.SectionNav.Request(io.github.enricof64.eri.brainshell.nav.AppSection.valueOf(sec.name)),
                                    )
                                } else {
                                    tabRequest = TabRequest(0, n.nonce)
                                    if (r is BrainRoute.Unknown) toast(getString(R.string.link_unknown))
                                }
                            }
                        }
                        pendingNav.value = null
                    }
                    // Profilo aggiunto, rinominato o tolto: le istanze UnifiedPush seguono.
                    LaunchedEffect(profiles.profiles.map { it.id to it.name }) { PushManager.registerAll(applicationContext) }
                    // Cambio di profilo: il badge delle notifiche è quello del nuovo.
                    LaunchedEffect(profiles.active?.id) { io.github.enricof64.eri.inbox.Inbox.refresh(app) }
                    // Token nuovo (onboarding, cambio token) o cambio di profilo: la
                    // registrazione push sul server deve usare il token di adesso.
                    LaunchedEffect(profiles.tokenRevision, profiles.active?.id) {
                        PushManager.syncAll(applicationContext, checkServer = true)
                    }

                    val scanQr = rememberQrScanner { r ->
                        when (r) {
                            is QrScanResult.Read -> acceptInvite(r.parse)
                            QrScanResult.CameraDenied -> toast(getString(R.string.qr_no_camera))
                            QrScanResult.Cancelled -> Unit
                        }
                    }
                    BackHandler(enabled = adding && profiles.profiles.isNotEmpty()) { adding = false }
                    // A sign-in redirect while the onboarding is closed (the app was restarted
                    // while the browser was open): reopen it, it finishes the sign-in.
                    val oidcRedirect by io.github.enricof64.eri.ui.oidc.OidcRedirects.pending.collectAsStateWithLifecycle()
                    LaunchedEffect(oidcRedirect) { if (oidcRedirect != null) adding = true }

                    AnimatedContent(
                        targetState = showOnboarding,
                        transitionSpec = { (fadeIn(Motion.enter()) + scaleIn(Motion.enter(), initialScale = 0.96f)) togetherWith fadeOut(Motion.exit()) },
                        label = "root",
                    ) { onboarding ->
                        if (onboarding) {
                            // Un ViewModel nuovo per ogni apertura: niente errori della volta prima.
                            val vm = viewModel(key = "onboarding-${profiles.profiles.size}") { OnboardingViewModel(app.repository) }
                            OnboardingScreen(
                                vm = vm,
                                isFirstProfile = profiles.profiles.isEmpty(),
                                onDone = { adding = false; invite = null },
                                onBack = if (profiles.profiles.isNotEmpty()) ({ adding = false; invite = null }) else null,
                                onScanQr = scanQr,
                                invite = invite,
                                confirmInvite = inviteFromLink,
                                firstProfileTitle = getString(R.string.first_profile_title),
                                firstProfileSubtitle = getString(R.string.first_profile_subtitle),
                                defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
                                oidcApp = "brain",
                            )
                        } else {
                            HomeScreen(
                                profile = profiles.active,
                                todayVm = todayVm,
                                assistVm = assistVm,
                                onProfileClick = { sheet = true },
                                tabRequest = tabRequest,
                                workTicket = workTicket,
                                workProject = workProject,
                            )
                        }
                    }

                    // SPEC 898: the pocket pack is pulled on start, on resume and when the profile changes; the banner says when a screen shows it
                    val offlinePack = app.offlinePack
                    if (offlinePack != null && !showOnboarding) {
                        val pid = profiles.active?.id
                        androidx.lifecycle.compose.LifecycleResumeEffect(pid) {
                            if (pid != null) scope.launch { offlinePack.syncFor(pid).refresh() }
                            onPauseOrDispose { }
                        }
                        io.github.enricof64.eri.brainshell.offline.OfflineBanner(offlinePack)
                    }

                    if (sheet && !showOnboarding) {
                        ProfileSheet(
                            state = profiles,
                            onDismiss = { sheet = false },
                            onSelect = { p -> scope.launch { app.profiles.setActive(p.id) }; sheet = false },
                            onRemove = { p ->
                                // Push, token, brain cache, caller index, offline queue, approval key.
                                app.appScope.launch { ProfileCleanup(applicationContext, app).remove(p) }
                            },
                            onAdd = { sheet = false; adding = true },
                            onRename = { p, name -> scope.launch { app.profiles.save(p.copy(name = name), null) } },
                        )
                    }
                }
            }
            }
        }
    }
}
