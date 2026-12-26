// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.tasks.push.CheckinLink
import io.github.enricof64.eri.tasks.push.TaskLink
import io.github.enricof64.eri.tasks.push.TasksPushManager
import io.github.enricof64.eri.tasks.sync.SyncScheduler
import io.github.enricof64.eri.tasks.ui.TasksHome
import io.github.enricof64.eri.tasks.ui.TasksViewModel
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.account.AccountDialogs
import io.github.enricof64.eri.ui.account.AccountViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.launch
import java.util.Locale

class MainActivity : ComponentActivity() {
    /** A task to open (reminder notification, widget row). */
    private val openTask = MutableStateFlow<String?>(null)
    /** Text for the quick-add line (share-in, widget «+»). */
    private val quick = MutableStateFlow<String?>(null)
    /** A notification's `brain://tasks/list/<key>[/task/<uid>]` (shared lists, §36.9). */
    private val openLink = MutableStateFlow<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) handle(intent)
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    TasksApp(tasksContainer, openTask, quick, openLink)
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        // SPEC brain-assist §182: the theme changed on the web reaches this phone
        tasksContainer.appSettings.syncInBackground()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent?) {
        // Back from «Accedi con <provider>»: the onboarding finishes it (SPEC §94.6).
        if (io.github.enricof64.eri.ui.oidc.OidcRedirects.offer(intent?.dataString)) return
        intent ?: return
        intent.getStringExtra(EXTRA_TASK)?.let { openTask.value = it }
        if (intent.action == Intent.ACTION_VIEW) {
            intent.dataString?.takeIf { it.startsWith(TaskLink.ROOT) || CheckinLink.parse(it) != null }?.let { link ->
                // the notification of another profile: switch to it first
                val pid = intent.getStringExtra(EXTRA_PROFILE)
                val st = tasksContainer.profiles.state.value
                if (pid != null && st.active?.id != pid && st.profiles.any { it.id == pid }) {
                    tasksContainer.scope.launch {
                        tasksContainer.profiles.setActive(pid)
                        openLink.value = link
                    }
                } else openLink.value = link
            }
        }
        when (intent.action) {
            Intent.ACTION_SEND -> intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.trim()
                ?.takeIf { it.isNotEmpty() }?.let { quick.value = it.lines().first().take(300) }
            ACTION_QUICK_ADD -> quick.value = ""
        }
    }

    companion object {
        const val EXTRA_TASK = "io.github.enricof64.eri.tasks.TASK"
        const val EXTRA_PROFILE = "io.github.enricof64.eri.tasks.PROFILE"
        const val ACTION_QUICK_ADD = "io.github.enricof64.eri.tasks.QUICK_ADD"

        fun quickAddIntent(context: Context): Intent =
            Intent(context, MainActivity::class.java).setAction(ACTION_QUICK_ADD)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)

        fun openTaskIntent(context: Context, localId: String): Intent =
            Intent(context, MainActivity::class.java).putExtra(EXTRA_TASK, localId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
    }
}

@Composable
private fun TasksApp(app: TasksContainer, openTask: MutableStateFlow<String?>, quick: MutableStateFlow<String?>,
                     openLink: MutableStateFlow<String?>) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val active = profiles.active
    val account = viewModel(key = "account") { AccountViewModel(app.accounts, app.logoutHooks) }
    AccountDialogs(account, BuildConfig.SECOND_BRAIN_PACKAGE, stringResource(R.string.logout_body))
    if (active == null) {
        ProfileOnboarding(app)
        return
    }
    val ctx = LocalContext.current
    LaunchedEffect(active.id) {
        SyncScheduler.schedulePeriodic(ctx.applicationContext)
        app.afterChange()
        // a new profile gets its own push registration (no-op while notifications are off)
        TasksPushManager.registerAll(ctx.applicationContext)
    }
    val fallbackName = BuildConfig.ASSISTANT_NAME.ifBlank { stringResource(R.string.assistant_fallback_name) }
    val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, active.assistantName, fallbackName)
    // cached in the profile, so the name is there at the next start; per person, decided by the server
    // back from the background: the name may have been changed on another device or on the web
    val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
    LaunchedEffect(active.id, resumes.intValue) { app.repository.refreshAssistantName(active.id) }
    val tasks = remember(active.id) { app.tasksFor(active.id) }
    val vm = viewModel(key = "tasks-${active.id}") {
        TasksViewModel(tasks.store, tasks.actions, serverParse = { text, lists, labels ->
            if (!app.reachability.online()) null
            else app.api()?.parse(text, Locale.getDefault().language, java.time.OffsetDateTime.now().toString(), lists, labels)
        }, planner = {
            // «Piano di oggi» and «Spezza in passi» (SPEC §44) need the server's model
            val api = app.api()?.takeIf { app.reachability.online() } ?: throw BrainApiException(0, "network", "offline")
            api.plan(java.time.OffsetDateTime.now().toString(), Locale.getDefault().language)
        }, splitter = { t ->
            val api = app.api()?.takeIf { app.reachability.online() } ?: throw BrainApiException(0, "network", "offline")
            // a task already on the server is read there (its notes, its existing steps); else its text
            val onServer = t.remoteId != null && t.remoteListId != null && !t.dirty
            api.breakdown(if (onServer) t.remoteListId else null, if (onServer) t.remoteId else null,
                t.fields.title, t.fields.notes, Locale.getDefault().language).steps
        })
    }
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
    TasksHome(
        app = app, profile = active, vm = vm, account = account, assistantName = assistantName,
        openTask = openTask, onOpenTaskHandled = { openTask.value = null },
        openLink = openLink, onOpenLinkHandled = { openLink.value = null },
        quickRequests = quick, onQuickHandled = { quick.value = null },
    )
    }
}

/** Onboarding from core:onboarding, plus "use the Second Brain profile" when that app can share it. */
@Composable
private fun ProfileOnboarding(app: TasksContainer) {
    val ctx = LocalContext.current
    val localRes = LocalResources.current
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val notShared = stringResource(R.string.second_brain_profile_not_shared)
    val cameraDenied = stringResource(R.string.qr_camera_denied)
    val importProfile = rememberLauncherForActivityResult(ImportSharedProfile(BuildConfig.SECOND_BRAIN_PACKAGE)) { shared ->
        if (shared != null) invite = shared else Toast.makeText(ctx, notShared, Toast.LENGTH_SHORT).show()
    }
    val canImport = remember { ProfileSharePlatform.canShare(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    val scanQr = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> Toast.makeText(ctx, localRes.getString(R.string.qr_invalid, p.reason), Toast.LENGTH_LONG).show()
            }
            QrScanResult.CameraDenied -> Toast.makeText(ctx, cameraDenied, Toast.LENGTH_LONG).show()
            QrScanResult.Cancelled -> Unit
        }
    }
    OnboardingScreen(
        vm = vm, isFirstProfile = true, onDone = { invite = null }, onBack = null, onScanQr = scanQr, invite = invite,
        firstProfileTitle = stringResource(R.string.app_name),
        firstProfileSubtitle = stringResource(R.string.onboarding_subtitle),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        oidcApp = "tasks",
        extraAction = if (canImport) {
            {
                OutlinedButton(onClick = { importProfile.launch(Unit) }, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(50.dp)) { Text(stringResource(R.string.use_second_brain_profile)) }
            }
        } else null,
    )
}
