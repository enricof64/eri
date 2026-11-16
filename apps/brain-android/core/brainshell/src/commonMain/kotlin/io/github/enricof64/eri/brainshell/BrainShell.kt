package io.github.enricof64.eri.brainshell

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.ime
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.rounded.WbSunny
import androidx.compose.material3.Icon
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.shell_about_title
import io.github.enricof64.eri.brainshell.resources.shell_about_version
import io.github.enricof64.eri.brainshell.resources.shell_add_profile
import io.github.enricof64.eri.brainshell.resources.shell_app_name
import io.github.enricof64.eri.brainshell.resources.shell_link_invalid
import io.github.enricof64.eri.brainshell.resources.shell_logout_body
import io.github.enricof64.eri.brainshell.resources.shell_onboarding_subtitle
import io.github.enricof64.eri.brainshell.resources.shell_qr_camera_denied
import io.github.enricof64.eri.brainshell.resources.shell_qr_invalid
import io.github.enricof64.eri.brainshell.resources.shell_settings_title
import io.github.enricof64.eri.brainshell.resources.shell_tab_chat
import io.github.enricof64.eri.brainshell.resources.shell_tab_settings
import io.github.enricof64.eri.brainshell.resources.shell_tab_today
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatRoot
import io.github.enricof64.eri.chatui.ChatVoiceHook
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.rememberChatController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.profile.AccountManager
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.LogoutHooks
import io.github.enricof64.eri.today.RepositoryTodayBackend
import io.github.enricof64.eri.today.TodayController
import io.github.enricof64.eri.today.TodayScreen
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountSection
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.account.WithTokenBanner
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.jetbrains.compose.resources.stringResource

/** What the platform side gives the shell (everything the common code cannot create itself). */
class BrainShellEnv(
    val repository: BrainRepository,
    val accounts: AccountManager,
    val hello: () -> ClientMessage.Hello,
    /** The app version shown in Settings. */
    val appVersion: String,
    /** The iOS voice path; null = no microphone button in the chat. */
    val voice: ChatVoiceHook? = null,
    val logoutHooks: LogoutHooks = NoLocalDataLogoutHooks,
    /** DEBUG SEAM: another chat backend (the scripted fixture). */
    val chatBackend: (BrainRepository) -> ChatBackend = { RepositoryChatBackend(it) },
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
)

/**
 * ERI Brain on iOS (SPEC §230): no profile = pairing; otherwise the tabs Oggi / ERI (the chat of :core:chatui) /
 * Impostazioni. Links arrive through [router] (`.onOpenURL` → [ShellRouter.onLink]).
 */
@Composable
fun BrainShell(env: BrainShellEnv, router: ShellRouter) {
    BrainTheme(ThemeMode.SYSTEM) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val state by router.state.collectAsState()
        val toast = rememberToaster()
        val linkInvalid = stringResource(Res.string.shell_link_invalid)
        LaunchedEffect(state.linkProblem) {
            state.linkProblem?.let { toast("$linkInvalid: $it"); router.linkProblemShown() }
        }
        val active = profiles.active
        if (active == null || state.addingProfile) {
            Pairing(env, router, firstProfile = active == null)
        } else {
            // a new profile = new controllers (the chat and the day belong to one server)
            key(active.id) { Main(env, router, active.displayName ?: active.name) }
        }
    }
}

@Composable
private fun Pairing(env: BrainShellEnv, router: ShellRouter, firstProfile: Boolean) {
    // the multiplatform `viewModel()` of Compose is not published for iOS under androidx.*: the shell owns these two for its lifetime
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    val state by router.state.collectAsState()
    val toast = rememberToaster()
    val qrInvalid = stringResource(Res.string.shell_qr_invalid)
    val cameraDenied = stringResource(Res.string.shell_qr_camera_denied)
    val scan = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> router.inviteFromQr(p.invite)
                is InviteParse.Invalid -> toast("$qrInvalid: ${p.reason}")
            }
            QrScanResult.CameraDenied -> toast(cameraDenied)
            QrScanResult.Cancelled -> Unit
        }
    }
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
        OnboardingScreen(
            vm = vm,
            isFirstProfile = firstProfile,
            onDone = router::addProfileFinished,
            onBack = if (firstProfile) null else router::addProfileFinished,
            onScanQr = scan,
            invite = state.invite,
            firstProfileTitle = stringResource(Res.string.shell_app_name),
            firstProfileSubtitle = stringResource(Res.string.shell_onboarding_subtitle),
            defaultServerUrl = "",
            oidcApp = "brain",
        )
    }
}

@Composable
private fun Main(env: BrainShellEnv, router: ShellRouter, displayName: String) {
    val state by router.state.collectAsState()
    val scope = rememberCoroutineScope()
    val chat = rememberChatController(remember { env.chatBackend(env.repository) }, env.hello, env.voice)
    val today = remember { TodayController(RepositoryTodayBackend(env.repository), scope) }
    val account = remember(env) { AccountViewModel(env.accounts, env.logoutHooks) }

    // one-shot requests of the router (a link, the brief) become calls on the chat controller
    LaunchedEffect(state.openConversation, state.newChat) {
        val id = state.openConversation
        when {
            id != null -> { chat.open(id); router.chatRequestHandled() }
            state.newChat -> { chat.newChat(); router.chatRequestHandled() }
        }
    }

    AccountDialogs(account, secondBrainPackage = null, logoutBody = stringResource(Res.string.shell_logout_body))
    WithTokenBanner(account) {
        Column(Modifier.fillMaxSize()) {
            val bottomOnly = WindowInsets.safeDrawing.only(WindowInsetsSides.Bottom)
            Box(Modifier.weight(1f).consumeWindowInsets(bottomOnly)) {
                when (state.tab) {
                    ShellTab.TODAY -> Box(Modifier.windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))) {
                        TodayScreen(today, displayName, onOpenConversation = router::openConversation)
                    }
                    ShellTab.CHAT -> ChatRoot(chat)
                    ShellTab.SETTINGS -> Settings(env, router, account)
                }
            }
            // the keyboard owns the bottom of the screen while the person types in the chat
            val imeVisible = WindowInsets.ime.getBottom(LocalDensity.current) > 0
            if (!imeVisible) {
                NavigationBar(windowInsets = bottomOnly) {
                    val items = listOf(
                        Triple(ShellTab.TODAY, Icons.Rounded.WbSunny, Res.string.shell_tab_today),
                        Triple(ShellTab.CHAT, Icons.Rounded.AutoAwesome, Res.string.shell_tab_chat),
                        Triple(ShellTab.SETTINGS, Icons.Rounded.Settings, Res.string.shell_tab_settings),
                    )
                    items.forEach { (tab, icon, label) ->
                        NavigationBarItem(
                            selected = state.tab == tab,
                            onClick = { router.select(tab) },
                            icon = { Icon(icon, null) },
                            label = { Text(stringResource(label)) },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun Settings(env: BrainShellEnv, router: ShellRouter, account: AccountViewModel) {
    val c = BrainTheme.colors
    Column(
        Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
            .verticalScroll(rememberScrollState()).padding(horizontal = Space.margin, vertical = Space.lg),
    ) {
        Text(stringResource(Res.string.shell_settings_title), style = BrainType.screenTitle, color = c.t1, modifier = Modifier.padding(bottom = Space.lg))
        AccountSection(account, online = true)
        Spacer(Modifier.height(Space.md))
        OutlinedButton(onClick = router::startAddProfile, modifier = Modifier.fillMaxWidth()) {
            Text(stringResource(Res.string.shell_add_profile))
        }
        Spacer(Modifier.height(Space.xl))
        Overline(stringResource(Res.string.shell_about_title))
        Spacer(Modifier.height(Space.xs))
        Text(stringResource(Res.string.shell_about_version, env.appVersion), style = BrainType.bodySmall, color = c.t3)
    }
}
