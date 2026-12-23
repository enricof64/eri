// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.LaunchedEffect
import io.github.enricof64.eri.files.IncomingFile
import io.github.enricof64.eri.filesui.ShareToFilesScreen
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.runtime.Composable
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.ProfileInvite
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.files.BuildConfig
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.files.R
import io.github.enricof64.eri.filesui.FilesRoot
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme

/** ERI Files: sign in (token or code, the family's onboarding), then the browse, search and preview screens. A demo with invented files is one tap away. */
class MainActivity : ComponentActivity() {
    /** The share intent being handled (set again by a new one while the activity is open). */
    private var share by mutableStateOf<Intent?>(null)
    /** A tapped invitation (`brain://files/invitations`): the Shared tab opens on the inbox. */
    private var invitations by mutableStateOf(false)

    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { /* the upload still runs without the notification */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        share = intent.takeIf { it?.action == Intent.ACTION_SEND || it?.action == Intent.ACTION_SEND_MULTIPLE }
        invitations = isInvitationLink(intent)
        // Android 13+: without it the upload progress is not shown (the upload itself does not need it). Asked once the app is opened.
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        setContent {
            BrainAppTheme {
                Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { FilesApp(filesContainer, share, invitations) { share = null; finish() } }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (intent.action == Intent.ACTION_SEND || intent.action == Intent.ACTION_SEND_MULTIPLE) share = intent
        if (isInvitationLink(intent)) invitations = true
    }
}

private fun isInvitationLink(intent: Intent?): Boolean =
    intent?.action == Intent.ACTION_VIEW && io.github.enricof64.eri.shared.nav.BrainRoute.parse(intent.dataString) is io.github.enricof64.eri.shared.nav.BrainRoute.FilesInvitations

@Composable
private fun FilesApp(app: FilesContainer, share: Intent?, invitations: Boolean, onShareDone: () -> Unit) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    var demo by remember { mutableStateOf(false) }
    val active = profiles.active
    when {
        // files sent from another app: copy them first, then choose where they go (needs a profile; the demo has no uploads)
        share != null -> SendTo(app, share, active, onShareDone)
        demo -> FilesRoot(remember { app.demoEnv() })
        active == null -> Onboarding(app) { demo = true }
        FilesEndpoint.resolve(active) == null -> Message(stringResource(R.string.not_configured)) { demo = true }
        else -> FilesRoot(remember(active.id, active.serverUrl, active.filesUrl) { app.envFor(active)!! }, openInvitations = invitations)
    }
}

@Composable
private fun SendTo(app: FilesContainer, intent: Intent, active: io.github.enricof64.eri.shared.profile.Profile?, onDone: () -> Unit) {
    val env = remember(active?.id, active?.serverUrl, active?.filesUrl) { active?.let { app.envFor(it) } }
    if (env == null) {
        Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
            Text(stringResource(R.string.share_sign_in), style = MaterialTheme.typography.bodyLarge)
            Button(onDone, Modifier.padding(top = 16.dp)) { Text(stringResource(R.string.share_close)) }
        }
        return
    }
    var files by remember(intent) { mutableStateOf<List<IncomingFile>?>(null) }
    LaunchedEffect(intent) { files = app.incoming.receive(intent) }
    files?.let { ShareToFilesScreen(env, it, onDone) }
}

@Composable
private fun Onboarding(app: FilesContainer, tryDemo: () -> Unit) {
    val ctx = LocalContext.current
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    var paste by remember { mutableStateOf(false) }
    val notShared = stringResource(R.string.eri_profile_not_shared)
    // way 1: reuse the ERI access of this phone, the same-key share the other ERI apps use (ERI Brain asks the person before it hands anything over)
    val importProfile = rememberLauncherForActivityResult(ImportSharedProfile(BuildConfig.SECOND_BRAIN_PACKAGE)) { shared ->
        if (shared != null) invite = shared else Toast.makeText(ctx, notShared, Toast.LENGTH_SHORT).show()
    }
    val canImport = remember { ProfileSharePlatform.canShare(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    // way 2: paste a Files token (self-hosted, service account)
    if (paste) {
        PasteTokenScreen(app) { paste = false }
        return
    }
    OnboardingScreen(
        vm = vm,
        isFirstProfile = true,
        onDone = { invite = null },
        onBack = null,
        onScanQr = {},
        invite = invite,
        firstProfileTitle = stringResource(R.string.shell_title),
        firstProfileSubtitle = stringResource(R.string.shell_body),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        extraAction = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                if (canImport) OutlinedButton({ importProfile.launch(Unit) }, Modifier.fillMaxWidth()) { Text(stringResource(R.string.use_eri_profile)) }
                OutlinedButton({ paste = true }, Modifier.fillMaxWidth()) { Text(stringResource(R.string.paste_open)) }
                OutlinedButton(tryDemo, Modifier.fillMaxWidth()) { Text(stringResource(R.string.use_demo)) }
            }
        },
    )
}

@Composable
private fun Message(text: String, tryDemo: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text(text, style = MaterialTheme.typography.bodyLarge)
        Button(tryDemo, Modifier.padding(top = 16.dp)) { Text(stringResource(R.string.use_demo)) }
    }
}
