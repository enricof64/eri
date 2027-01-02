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
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import kotlinx.coroutines.launch
import io.github.enricof64.eri.shared.profile.Profile
import androidx.compose.material3.Button
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.TextButton
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.ui.Alignment
import io.github.enricof64.eri.ui.components.BrainAction
import io.github.enricof64.eri.ui.components.BrainEmptyState
import io.github.enricof64.eri.ui.theme.BrainType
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
    /** "Open folder" on the send screen: the destination as `space/folder/...`, opened once in the browser. */
    private var openAt by mutableStateOf<String?>(null)

    private val askNotifications = registerForActivityResult(ActivityResultContracts.RequestPermission()) { /* the upload still runs without the notification */ }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        share = intent.takeIf { it?.action == Intent.ACTION_SEND || it?.action == Intent.ACTION_SEND_MULTIPLE }
        invitations = isInvitationLink(intent)
        // Android 13+: without it the upload progress is not shown (the upload itself does not need it). Asked once when the app is opened, not again after a rotation or a process restore.
        if (savedInstanceState == null && Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            askNotifications.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        setContent {
            BrainAppTheme {
                Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { FilesApp(filesContainer, share, invitations, openAt, { share = null; finish() }) { path -> openAt = path; share = null; setIntent(Intent(this, MainActivity::class.java)) } }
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

/** What the app shows first. A pure function of what is known, so that "no profile is never demo" is a tested rule and not a habit of the `when`. */
internal enum class Start { SEND, DEMO, SIGN_IN, CONNECT, FILES }

internal object FilesStart {
    /**
     * Demo is something a person CHOOSES ([demo]); it is never what a missing or unusable profile falls back to. No profile = the sign-in
     * screen, a profile whose files server cannot be worked out = the connect screen (token and address), neither of which traps the person in the demo.
     */
    fun route(hasShare: Boolean, demo: Boolean, active: Profile?): Start = when {
        hasShare -> Start.SEND
        demo -> Start.DEMO
        active == null -> Start.SIGN_IN
        FilesEndpoint.resolve(active) == null -> Start.CONNECT
        else -> Start.FILES
    }
}

@Composable
private fun FilesApp(app: FilesContainer, share: Intent?, invitations: Boolean, openAt: String?, onShareDone: () -> Unit, onOpenDestination: (String) -> Unit) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    // the demo is chosen on the sign-in screen and left from its banner or the menu; it is not stored, and a new profile ends it
    var demo by rememberSaveable { mutableStateOf(false) }
    var adding by rememberSaveable { mutableStateOf(false) }
    var connecting by rememberSaveable { mutableStateOf(false) }
    val active = profiles.active
    val scope = rememberCoroutineScope()
    val seen = remember { mutableStateOf(active?.id) }
    LaunchedEffect(active?.id) {
        if (active?.id != seen.value) { seen.value = active?.id; if (active != null) { demo = false; adding = false; connecting = false } }
    }
    when (FilesStart.route(share != null, demo, active)) {
        // files sent from another app: copy them first, then choose where they go (needs a profile; the demo has no uploads)
        Start.SEND -> SendTo(app, share!!, active, onShareDone, onOpenDestination)
        Start.DEMO -> FilesRoot(remember { app.demoEnv { demo = false } })
        Start.SIGN_IN -> Onboarding(app, firstProfile = true, back = null, tryDemo = { demo = true }, done = {})
        Start.CONNECT -> if (connecting) PasteTokenScreen(app) { connecting = false } else {
            var askOut by rememberSaveable { mutableStateOf(false) }
            Message(stringResource(R.string.not_configured), { connecting = true }, { demo = true }, { askOut = true })
            // nothing is dropped before the person has seen how many files are not uploaded yet
            if (askOut) active?.let { a ->
                io.github.enricof64.eri.filesui.SignOutConfirm(remember(a.id) { app.pendingUploads(a.id) }, { askOut = false; scope.launch { app.signOut(a.id) } }) { askOut = false }
            }
        }
        Start.FILES -> if (adding) Onboarding(app, firstProfile = false, back = { adding = false }, tryDemo = null, done = { adding = false })
            else FilesRoot(remember(active!!.id, active.serverUrl, active.filesUrl) { app.envFor(active) { adding = true }!! }, openAt = openAt, openInvitations = invitations)
    }
}

@Composable
private fun SendTo(app: FilesContainer, intent: Intent, active: io.github.enricof64.eri.shared.profile.Profile?, onDone: () -> Unit, onOpen: (String) -> Unit) {
    val env = remember(active?.id, active?.serverUrl, active?.filesUrl) { active?.let { app.envFor(it) } }
    if (env == null) {
        Column(Modifier.fillMaxSize().safeDrawingPadding(), verticalArrangement = Arrangement.Center) {
            BrainEmptyState(Icons.Rounded.Folder, stringResource(R.string.share_sign_in), primary = BrainAction(stringResource(R.string.share_close), onDone))
        }
        return
    }
    // saved with the screen: a rotation does not copy everything a second time (the copies live in private storage, the list is only their names)
    var saved by rememberSaveable(intent) { mutableStateOf<String?>(null) }
    val ctx = LocalContext.current
    // read in composition (lint: no resource lookups through LocalContext inside effects); the count is filled in below
    val someFailed = stringResource(R.string.share_some_failed, 0)
    LaunchedEffect(intent) {
        if (saved == null) {
            val batch = app.incoming.receiveBatch(intent)
            saved = IncomingSaved.encode(batch.files)
            if (batch.failed > 0) Toast.makeText(ctx, someFailed.replaceFirst("0", batch.failed.toString()), Toast.LENGTH_LONG).show()
        }
    }
    // the last normal destination is kept per profile; «Remove animations» also stops the progress animation
    val prefs = remember { ctx.getSharedPreferences("files_share", android.content.Context.MODE_PRIVATE) }
    val lastKey = "last-" + (active?.id ?: "")
    val last = remember(lastKey) { io.github.enricof64.eri.files.DestinationCodec.decode(prefs.getString(lastKey, null)) }
    val calm = remember { runCatching { android.provider.Settings.Global.getFloat(ctx.contentResolver, android.provider.Settings.Global.ANIMATOR_DURATION_SCALE, 1f) == 0f }.getOrDefault(false) }
    saved?.let { s ->
        ShareToFilesScreen(
            env, IncomingSaved.decode(s),
            lastDestination = last,
            rememberDestination = { d -> prefs.edit().putString(lastKey, io.github.enricof64.eri.files.DestinationCodec.encode(d)).apply() },
            openFolder = { d -> onOpen((listOf(d.space) + io.github.enricof64.eri.files.FilePath.split(d.path)).joinToString("/")) },
            reduceMotion = calm,
            onFinished = onDone,
        )
    }
}

@Composable
private fun Onboarding(app: FilesContainer, firstProfile: Boolean, back: (() -> Unit)?, tryDemo: (() -> Unit)?, done: () -> Unit) {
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
        isFirstProfile = firstProfile,
        onDone = { invite = null; done() },
        onBack = back,
        onScanQr = {},
        invite = invite,
        firstProfileTitle = stringResource(R.string.shell_title),
        firstProfileSubtitle = stringResource(R.string.shell_body),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        compact = true,
        // way 3, first on the screen so that it needs no scrolling: look around with invented files
        headerAction = if (tryDemo != null) ({
            Button(tryDemo, Modifier.fillMaxWidth()) { Text(stringResource(R.string.use_demo)) }
        }) else null,
        // the other ways in, each with a line that says who it is for; the form above is the ERI server with its own token
        extraAction = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                HorizontalDivider()
                Text(stringResource(R.string.other_ways), style = BrainType.cardTitle, color = BrainTheme.colors.t1, modifier = Modifier.padding(top = 8.dp))
                if (canImport) {
                    OutlinedButton({ importProfile.launch(Unit) }, Modifier.fillMaxWidth()) { Text(stringResource(R.string.use_eri_profile)) }
                    Text(stringResource(R.string.use_eri_profile_hint), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
                }
                OutlinedButton({ paste = true }, Modifier.fillMaxWidth()) { Text(stringResource(R.string.paste_open)) }
                Text(stringResource(R.string.paste_open_hint), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
            }
        },
    )
}

/** A profile whose files server cannot be worked out: connect with a token, sign out of it, or look at the demo. Never only the demo. */
@Composable
private fun Message(text: String, connect: () -> Unit, tryDemo: () -> Unit, signOut: () -> Unit) {
    Column(Modifier.fillMaxSize().safeDrawingPadding(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        BrainEmptyState(
            Icons.Rounded.Folder, text,
            primary = BrainAction(stringResource(R.string.paste_open), connect),
            secondary = BrainAction(stringResource(R.string.files_sign_out), signOut),
        )
        TextButton(tryDemo) { Text(stringResource(R.string.use_demo)) }
    }
}

/** The files of a share as text, so that they survive a rotation (saved instance state holds strings). */
internal object IncomingSaved {
    fun encode(files: List<IncomingFile>): String = org.json.JSONArray().also { a ->
        files.forEach { f -> a.put(org.json.JSONObject().put("n", f.name).put("s", f.size).put("r", f.ref)) }
    }.toString()

    fun decode(text: String): List<IncomingFile> = runCatching {
        val a = org.json.JSONArray(text)
        (0 until a.length()).map { i -> a.getJSONObject(i).let { IncomingFile(it.getString("n"), it.getLong("s"), it.getString("r")) } }
    }.getOrDefault(emptyList())
}
