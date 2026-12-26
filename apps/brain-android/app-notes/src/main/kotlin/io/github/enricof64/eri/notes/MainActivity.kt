// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes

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
import androidx.compose.runtime.CompositionLocalProvider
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
import io.github.enricof64.eri.notes.sync.SyncScheduler
import io.github.enricof64.eri.notes.ui.LocalNoteScale
import io.github.enricof64.eri.notes.ui.NoteTextSize
import io.github.enricof64.eri.notes.ui.AndroidNotes
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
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

class MainActivity : ComponentActivity() {
    /** Text shared from another app, waiting to become a new note. */
    private val shareRequests = MutableStateFlow<String?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) handle(intent)
        setContent {
            BrainAppTheme {
                // «Dimensione testo» (Settings): the notes' own text, cards and editor
                val size by NotesPrefs.textSize(this).collectAsStateWithLifecycle()
                CompositionLocalProvider(LocalNoteScale provides (size ?: NoteTextSize.NORMAL).scale) {
                    Surface(color = BrainTheme.colors.bg) {
                        NotesApp(notesContainer, shareRequests) { shareRequests.value = null }
                    }
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        // SPEC brain-assist §182: the settings changed on the web reach this phone
        notesContainer.appSettings.syncInBackground()
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent?) {
        // Back from «Accedi con <provider>»: the onboarding finishes it (SPEC §94.6).
        if (io.github.enricof64.eri.ui.oidc.OidcRedirects.offer(intent?.dataString)) return
        if (intent == null) return
        // SPEC §809.5: `brain://wiki/<page id>` opens the Wiki section on that page (ids only; the server checks access)
        io.github.enricof64.eri.notes.ui.wikiPageIdOfLink(intent.dataString.orEmpty())?.let {
            io.github.enricof64.eri.notes.ui.NotesWikiLink.pageId = it
            return
        }
        // SPEC §185: the home widget («+», a row) and a notification's tap
        val request = when {
            intent.action == ACTION_NEW_NOTE -> NoteRequest.New
            intent.getStringExtra(EXTRA_NOTE) != null -> NoteRequest.Local(intent.getStringExtra(EXTRA_NOTE)!!)
            else -> io.github.enricof64.eri.notes.push.NoteLink.parse(intent.dataString)?.remoteId?.let { NoteRequest.Remote(it) }
        }
        if (request != null) {
            // the notification of another profile: switch to it first
            val pid = intent.getStringExtra(EXTRA_PROFILE)
            val st = notesContainer.profiles.state.value
            if (pid != null && st.active?.id != pid && st.profiles.any { it.id == pid }) {
                notesContainer.scope.launch { notesContainer.profiles.setActive(pid); NoteRequests.offer(request) }
            } else NoteRequests.offer(request)
            return
        }
        if (intent.action != Intent.ACTION_SEND) return
        sharedText(intent)?.let { shareRequests.value = it }
    }

    companion object {
        const val EXTRA_NOTE = "io.github.enricof64.eri.notes.NOTE"
        const val EXTRA_PROFILE = "io.github.enricof64.eri.notes.PROFILE"
        const val ACTION_NEW_NOTE = "io.github.enricof64.eri.notes.NEW_NOTE"

        fun newNoteIntent(context: android.content.Context): Intent =
            Intent(context, MainActivity::class.java).setAction(ACTION_NEW_NOTE)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)

        fun openNoteIntent(context: android.content.Context, localId: String): Intent =
            Intent(context, MainActivity::class.java).putExtra(EXTRA_NOTE, localId)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)

        /** Subject (if any) as a heading, then the text. Null when nothing usable was shared. */
        fun sharedText(intent: Intent): String? {
            val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()?.trim().orEmpty()
            val subject = intent.getStringExtra(Intent.EXTRA_SUBJECT)?.trim().orEmpty()
            return when {
                text.isEmpty() && subject.isEmpty() -> null
                subject.isEmpty() || text.startsWith(subject) -> text
                text.isEmpty() -> subject
                else -> "# $subject\n\n$text"
            }
        }
    }
}

@Composable
private fun NotesApp(app: NotesContainer, shareRequests: MutableStateFlow<String?>, onShareHandled: () -> Unit) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val active = profiles.active
    // One account view model for the app: the settings section and the 401 banner open the same dialogs.
    val account = viewModel(key = "account") { AccountViewModel(app.accounts, app.logoutHooks) }
    AccountDialogs(account, BuildConfig.SECOND_BRAIN_PACKAGE, stringResource(R.string.logout_body))
    if (active == null) {
        ProfileOnboarding(app)
        return
    }
    val ctx = LocalContext.current
    // Logging out of the last profile stops the background sync; a new profile starts it again.
    LaunchedEffect(active.id) { SyncScheduler.schedulePeriodic(ctx.applicationContext) }
    // The assistant's name: the server decides (`/v1/me` → assistant_name), the app only falls back.
    val fallbackName = BuildConfig.ASSISTANT_NAME.ifBlank { stringResource(R.string.assistant_fallback_name) }
    val assistantName = io.github.enricof64.eri.shared.model.AssistantNames.resolve(null, active.assistantName, fallbackName)
    // cached in the profile, so the name is there at the next start; per person, decided by the server
    // back from the background: the name may have been changed on another device or on the web
    val resumes = androidx.compose.runtime.remember { androidx.compose.runtime.mutableIntStateOf(0) }
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { resumes.intValue++ }
    LaunchedEffect(active.id, resumes.intValue) { app.repository.refreshAssistantName(active.id) }
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.ui.theme.LocalAssistantName provides assistantName) {
    AndroidNotes(
        app = app,
        profile = active,
        account = account,
        assistantName = assistantName,
        shareRequests = shareRequests,
        onShareHandled = onShareHandled,
    )
    }
}

/** Onboarding from core:onboarding, plus "use the Second Brain profile" when that app can share it. */
@Composable
private fun ProfileOnboarding(app: NotesContainer) {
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
        vm = vm,
        isFirstProfile = true,
        onDone = { invite = null },
        onBack = null,
        onScanQr = scanQr,
        invite = invite,
        firstProfileTitle = stringResource(R.string.app_name),
        firstProfileSubtitle = stringResource(R.string.onboarding_subtitle),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        oidcApp = "notes",
        extraAction = if (canImport) {
            {
                OutlinedButton(
                    onClick = { importProfile.launch(Unit) },
                    shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(50.dp),
                ) { Text(stringResource(R.string.use_second_brain_profile)) }
            }
        } else null,
    )
}
