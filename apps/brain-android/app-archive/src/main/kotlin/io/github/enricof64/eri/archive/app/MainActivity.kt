// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

import android.content.Intent
import android.os.Bundle
import androidx.lifecycle.lifecycleScope
import io.github.enricof64.eri.files.IncomingFile
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.archive.BuildConfig
import io.github.enricof64.eri.archive.R
import io.github.enricof64.eri.files.AddressProblem
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FilesTokenSignIn
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import io.github.enricof64.eri.ui.theme.BrainTheme
import kotlinx.coroutines.launch

/** ERI Archive, skeleton: the home screen (storage volumes, ERI Files) and the screen that connects to ERI Files. */
class MainActivity : ComponentActivity() {
    /** Files other apps sent here, copied to private storage and waiting for the person to choose a folder. */
    private val incoming = mutableStateOf<List<IncomingFile>>(emptyList())

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        // a rotation hands the same intent again: only a fresh launch takes the files
        if (savedInstanceState == null) receive(intent)
        setContent {
            BrainAppTheme {
                Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    ArchiveApp(archiveContainer, incoming.value, dropIncoming = { incoming.value = emptyList() })
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        receive(intent)
    }

    private fun receive(intent: Intent?) {
        if (intent == null || (intent.action != Intent.ACTION_SEND && intent.action != Intent.ACTION_SEND_MULTIPLE)) return
        lifecycleScope.launch { incoming.value = incoming.value + archiveContainer.incoming.receive(intent) }
    }
}

private enum class Screen { HOME, CONNECT, EXPLAIN, FOLDER, SYNC_SETUP, NOTICES, DOWNLOADS, TRASH, ERIFILES, TRANSFERS, ADD_PLACE, REMOTE, CONFLICTS, MASS_DELETE }

/** Touch targets of the whole app: 56 dp at least (spec 1000.2). */
internal val BigTarget = 56.dp

@Composable
private fun ArchiveApp(app: ArchiveContainer, incoming: List<IncomingFile>, dropIncoming: () -> Unit) {
    var screen by rememberSaveable { mutableStateOf(Screen.HOME) }
    // files sent from another app: the person chooses the folder in ERI Files
    androidx.compose.runtime.LaunchedEffect(incoming.size) { if (incoming.isNotEmpty()) screen = Screen.ERIFILES }
    // the volume being browsed and the folder in it (a path relative to the volume), kept across rotation
    var rootId by rememberSaveable { mutableStateOf("") }
    var path by rememberSaveable { mutableStateOf("") }
    // the file server being browsed
    var placeId by rememberSaveable { mutableStateOf("") }
    when (screen) {
        Screen.HOME -> Home(app, conflicts = { screen = Screen.CONFLICTS }, massReview = { screen = Screen.MASS_DELETE }, addPlace = { screen = Screen.ADD_PLACE }, openPlace = { id -> placeId = id; path = ""; screen = Screen.REMOTE }, connect = { screen = Screen.CONNECT }, erifiles = { screen = Screen.ERIFILES }, syncSetup = { screen = Screen.SYNC_SETUP }, notices = { screen = Screen.NOTICES }, downloads = { screen = Screen.DOWNLOADS }, trash = { screen = Screen.TRASH }, open = { id ->
            rootId = id
            path = ""
            screen = if (app.roots.accessMode() == AccessMode.ALL_FILES) Screen.FOLDER else Screen.EXPLAIN
        })
        Screen.CONNECT -> Connect(app) { screen = Screen.HOME }
        Screen.ERIFILES -> ErifScreen(app, back = { screen = Screen.HOME }, account = { screen = Screen.CONNECT }, transfers = { screen = Screen.TRANSFERS }, incoming = incoming, dropIncoming = dropIncoming)
        Screen.TRANSFERS -> TransfersScreen(app) { screen = Screen.ERIFILES }
        Screen.CONFLICTS -> ConflictsScreen(app) { screen = Screen.HOME }
        Screen.MASS_DELETE -> MassDeleteScreen(app) { screen = Screen.HOME }
        Screen.ADD_PLACE -> AddPlaceScreen(app, back = { screen = Screen.HOME }, eriFiles = { screen = Screen.CONNECT }, added = { id -> placeId = id; path = ""; screen = Screen.REMOTE })
        Screen.REMOTE -> RemoteScreen(app, placeId, path, go = { path = it }, back = { screen = Screen.HOME }, remove = { screen = Screen.HOME })
        Screen.SYNC_SETUP -> SyncSetup(app) { screen = Screen.HOME }
        Screen.DOWNLOADS -> DownloadsScreen(app) { screen = Screen.HOME }
        Screen.TRASH -> TrashScreen(app.trash) { screen = Screen.HOME }
        Screen.NOTICES -> NoticesScreen(app) { screen = Screen.HOME }
        Screen.EXPLAIN -> PermissionExplainer(back = { screen = Screen.HOME }, granted = { screen = Screen.FOLDER })
        Screen.FOLDER -> FolderScreen(app, rootId, path, go = { path = it }, home = { screen = Screen.HOME })
    }
}

@Composable
private fun Home(app: ArchiveContainer, conflicts: () -> Unit, massReview: () -> Unit, addPlace: () -> Unit, openPlace: (String) -> Unit, connect: () -> Unit, erifiles: () -> Unit, syncSetup: () -> Unit, notices: () -> Unit, downloads: () -> Unit, trash: () -> Unit, open: (String) -> Unit) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val roots = remember { app.roots.roots() }
    val access = remember { app.roots.accessMode() }
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.home_title), style = MaterialTheme.typography.headlineMedium, modifier = Modifier.semantics { heading() })
        Text(stringResource(R.string.home_places), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
        roots.forEach { r ->
            PlaceCard(
                title = when (r.kind) {
                    RootKind.PHONE -> stringResource(R.string.place_phone)
                    RootKind.SD_CARD -> stringResource(R.string.place_sd)
                    RootKind.USB -> stringResource(R.string.place_usb)
                    RootKind.OTHER -> r.description ?: stringResource(R.string.place_other, 1)
                },
                detail = if (r.ready) stringResource(R.string.place_free, StorageRules.size(r.freeBytes), StorageRules.size(r.totalBytes)) else stringResource(R.string.place_not_ready),
                onClick = if (r.ready) ({ open(r.id) }) else null,
            )
        }
        val filesDetail = when (val s = FilesPlace.state(profiles.active)) {
            FilesPlaceState.NotConnected -> stringResource(R.string.eri_files_not_connected)
            FilesPlaceState.NoServer -> stringResource(R.string.eri_files_no_server)
            is FilesPlaceState.Connected -> stringResource(R.string.eri_files_connected, s.host)
        }
        PlaceCard(stringResource(R.string.eri_files_title), filesDetail, if (FilesPlace.state(profiles.active) is FilesPlaceState.Connected) erifiles else connect)
        // the file servers the person added, then the way to add another
        val saved = remember(profiles) { app.places.list() }
        saved.forEach { p -> PlaceCard(p.name, p.address.removePrefix("https://").removePrefix("http://").trimEnd('/'), { openPlace(p.id) }) }
        PlaceCard(stringResource(R.string.add_title), stringResource(R.string.add_card), addPlace)
        SyncCard(app, syncSetup, downloads, conflicts, massReview)
        PlaceCard(stringResource(R.string.notices_title), stringResource(R.string.notices_card), notices)
        PlaceCard(stringResource(R.string.trash_title), stringResource(R.string.trash_card), trash)
        Text(
            stringResource(if (access == AccessMode.ALL_FILES) R.string.access_all else R.string.access_limited),
            style = MaterialTheme.typography.bodyMedium,
        )
    }
}

@Composable
private fun PlaceCard(title: String, detail: String, onClick: (() -> Unit)?) {
    Card(Modifier.fillMaxWidth().heightIn(min = BigTarget).let { if (onClick != null) it.clickable(role = androidx.compose.ui.semantics.Role.Button, onClick = onClick) else it }) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Text(detail, style = MaterialTheme.typography.bodyMedium)
        }
    }
}

/** The ERI Files connection: the shared sign-in, or a pasted `erif_` token. A connected profile shows who and offers to disconnect. */
@Composable
private fun Connect(app: ArchiveContainer, back: () -> Unit) {
    val ctx = LocalContext.current
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    var paste by rememberSaveable { mutableStateOf(false) }
    val notShared = stringResource(R.string.eri_profile_not_shared)
    val importProfile = rememberLauncherForActivityResult(ImportSharedProfile(BuildConfig.SECOND_BRAIN_PACKAGE)) { shared ->
        if (shared != null) invite = shared else Toast.makeText(ctx, notShared, Toast.LENGTH_SHORT).show()
    }
    val canImport = remember { ProfileSharePlatform.canShare(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    val active = profiles.active
    if (paste) {
        PasteToken(app) { paste = false }
        return
    }
    if (active != null) {
        Column(Modifier.fillMaxSize().safeDrawingPadding().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text(stringResource(R.string.connect_title), style = MaterialTheme.typography.titleLarge)
            val detail = when (val s = FilesPlace.state(active)) {
                FilesPlaceState.NotConnected, FilesPlaceState.NoServer -> stringResource(R.string.eri_files_no_server)
                is FilesPlaceState.Connected -> stringResource(R.string.eri_files_connected, s.host)
            }
            Text(detail, style = MaterialTheme.typography.bodyLarge)
            Button(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_done)) }
            var askOut by rememberSaveable { mutableStateOf(false) }
            OutlinedButton({ askOut = true }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_sign_out)) }
            // nothing is dropped before the person has seen how many files are not uploaded yet
            if (askOut) io.github.enricof64.eri.filesui.SignOutConfirm(remember(active.id) { app.pendingUploads(active.id) }, { askOut = false; scope.launch { app.signOut(active.id) } }) { askOut = false }
            OutlinedButton({ paste = true }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.paste_open)) }
        }
        return
    }
    OnboardingScreen(
        vm = vm,
        isFirstProfile = true,
        onDone = { invite = null; back() },
        onBack = back,
        onScanQr = {},
        invite = invite,
        firstProfileTitle = stringResource(R.string.connect_title),
        firstProfileSubtitle = stringResource(R.string.connect_intro),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        extraAction = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.padding(top = 8.dp)) {
                if (canImport) OutlinedButton({ importProfile.launch(Unit) }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.use_eri_profile)) }
                OutlinedButton({ paste = true }, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.paste_open)) }
            }
        },
    )
}

/** "Paste an ERI Files token": saved only after the server at the address has answered it with its list of spaces. */
@Composable
private fun PasteToken(app: ArchiveContainer, back: () -> Unit) {
    val signIn = remember { FilesTokenSignIn(app.http) }
    var address by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<FilesTokenSignIn.Result?>(null) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.paste_open), style = MaterialTheme.typography.titleLarge)
        Text(stringResource(R.string.paste_intro), style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(address, { address = it; result = null }, singleLine = true, label = { Text(stringResource(R.string.paste_address)) }, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(token, { token = it; result = null }, singleLine = true, label = { Text(stringResource(R.string.paste_token)) }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        result?.let { r ->
            val text = when (r) {
                is FilesTokenSignIn.Result.Ok -> null
                is FilesTokenSignIn.Result.BadToken -> stringResource(R.string.paste_bad_token)
                is FilesTokenSignIn.Result.BadAddress -> stringResource(if (r.problem == AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) R.string.paste_http_lan else R.string.paste_bad_address)
                is FilesTokenSignIn.Result.Refused -> stringResource(
                    when (r.why) {
                        ConnectionResult.TokenRejected -> R.string.paste_rejected
                        ConnectionResult.Unreachable -> R.string.paste_unreachable
                        ConnectionResult.WrongHost -> R.string.paste_wrong_host
                        else -> R.string.paste_error
                    },
                )
            }
            text?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
        Button(
            onClick = {
                scope.launch {
                    busy = true
                    val r = signIn.check(address, token)
                    result = r
                    busy = false
                    if (r is FilesTokenSignIn.Result.Ok) { app.addFilesTokenProfile(r.url, token.trim()); back() }
                }
            },
            enabled = !busy && address.isNotBlank() && token.isNotBlank(),
            modifier = Modifier.fillMaxWidth().heightIn(min = BigTarget),
        ) { Text(stringResource(R.string.paste_save)) }
        OutlinedButton(back, Modifier.fillMaxWidth().heightIn(min = BigTarget)) { Text(stringResource(R.string.connect_back)) }
    }
}
