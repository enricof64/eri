// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import io.github.enricof64.eri.files.AddressProblem
import io.github.enricof64.eri.files.ConnectionResult
import io.github.enricof64.eri.files.FilesTokenSignIn
import kotlinx.coroutines.launch
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.FilesEndpoint
import io.github.enricof64.eri.filesui.FilesConnect
import io.github.enricof64.eri.filesui.FilesEnv
import io.github.enricof64.eri.filesui.FilesRoot
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.platform.rememberToaster
import io.github.enricof64.eri.ui.theme.BrainStoredTheme
import io.github.enricof64.eri.ui.theme.PhoneColumnMaxWidth

/** What the platform side gives the shared screens. */
class FilesAppEnv(
    val repository: BrainRepository,
    /** The screens' environment for a profile; null when its files server address cannot be worked out. */
    val envFor: (Profile, onAddProfile: () -> Unit) -> FilesEnv?,
    /** "Paste a token" (a self-hosted server or a service account): checks the address and token, then stores a Files-only profile. */
    val connect: FilesConnect? = null,
    /** Invented files for a first look: nothing is stored or sent. */
    val demoEnv: (exitDemo: () -> Unit) -> FilesEnv,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** DEBUG SEAM: start in the demo. */
    val devDemo: Boolean = false,
    /** DEBUG SEAM: "space/Folder/file.pdf" opens that file, "space/Folder" that folder. */
    val devOpen: String? = null,
    val text: FilesAppTexts = FilesAppTexts.English,
    /** Files other apps shared to ERI Files (the share extension's inbox); null = none (no App Group in this build). */
    val shares: io.github.enricof64.eri.filesui.SharedFilesSource? = null,
    /** True once a tapped link (a notification of an offered share, `eri-files://invitations`) asks for the invitations inbox; see [invitationLinkSeen]. */
    val invitationLink: kotlinx.coroutines.flow.StateFlow<Boolean> = kotlinx.coroutines.flow.MutableStateFlow(false),
    /** The screen took the link: it is cleared, so a later switch of profile does not open the inbox again. */
    val invitationLinkSeen: () -> Unit = {},
    /** Where the theme choice (System / Light / Dark) is kept on this device; null = no picker, the app follows the system. */
    val themeStorage: io.github.enricof64.eri.ui.theme.ThemeStorage? = null,
)

/** The words of the shell around the shared screens (the screens themselves are Compose resources, en + it). */
class FilesAppTexts(
    val title: String, val subtitle: String, val useDemo: String, val notConfigured: String,
    val pasteOpen: String, val pasteHint: String, val pasteTitle: String, val pasteIntro: String, val pasteAddress: String, val pasteToken: String,
    val pasteSave: String, val back: String, val badToken: String, val badAddress: String, val httpLan: String, val httpBlocked: String,
    val rejected: String, val unreachable: String, val wrongHost: String, val serverError: String,
) {
    companion object {
        val English = FilesAppTexts(
            "ERI Files", "Your files on your own server: browse, search and read them from this phone.",
            "Try the demo with invented files", "This profile has no files server address. Add one in the profile, or paste a token.",
            "Paste an ERI Files token", "For a self-hosted server or a service account.", "ERI Files token",
            "For a self-hosted server or a service account. Ask the owner of the server for the address and an ERI Files token (it starts with erif_). The token goes only to that server.",
            "Server address", "Token (erif_…)", "Test and sign in", "Back",
            "This is not an ERI Files token. It starts with erif_ and has only letters and digits.", "This is not a server address.",
            "Plain http is allowed only on your own network or VPN. Use https.", "This server needs https: this app does not send plain http. Use the server's https address.",
            "The server did not accept this token.", "The server did not answer.", "This address is not an ERI Files server.", "The server answered with an error.",
        )
        val Italian = FilesAppTexts(
            "ERI Files", "I tuoi file sul tuo server: sfoglia, cerca e leggi dal telefono.",
            "Prova la demo con file inventati", "Questo profilo non ha l'indirizzo del server dei file. Aggiungilo nel profilo o incolla un token.",
            "Incolla un token di ERI Files", "Per un server in self-hosting o un account di servizio.", "Token di ERI Files",
            "Per un server in proprio o un account di servizio. Chiedi a chi gestisce il server l'indirizzo e un token di ERI Files (inizia con erif_). Il token va solo a quel server.",
            "Indirizzo del server", "Token (erif_…)", "Prova ed entra", "Indietro",
            "Questo non è un token di ERI Files. Inizia con erif_ e ha solo lettere e cifre.", "Questo non è un indirizzo di server.",
            "http semplice è ammesso solo sulla tua rete o VPN. Usa https.", "Questo server richiede https: l'app non invia http semplice. Usa l'indirizzo https del server.",
            "Il server non ha accettato questo token.", "Il server non ha risposto.", "Questo indirizzo non è un server ERI Files.", "Il server ha risposto con un errore.",
        )
        fun forLanguage(code: String) = if (code.startsWith("it")) Italian else English
    }
}

/** ERI Files on iOS: the shared screens (:core:filesui) on the active profile, or the demo. */
@Composable
fun FilesIosApp(env: FilesAppEnv) {
    BrainStoredTheme(env.themeStorage, maxContentWidth = PhoneColumnMaxWidth) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainStoredTheme
        var demo by remember { mutableStateOf(env.devDemo) }
        var adding by remember { mutableStateOf(false) }
        var pasting by remember { mutableStateOf(false) }
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        // a new active profile (signed in, switched to, or pasted) ends the demo and the add-a-profile screens
        var seen by remember { mutableStateOf(active?.id) }
        LaunchedEffect(active?.id) { if (active?.id != seen) { seen = active?.id; if (active != null) { demo = false; adding = false; pasting = false } } }
        Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
            when {
                demo -> FilesRoot(remember { env.demoEnv { demo = false } }, env.devOpen)
                pasting && env.connect != null -> PasteToken(env.connect, env.text) { pasting = false }
                active == null -> Pairing(env, tryDemo = { demo = true }, paste = { pasting = true })
                FilesEndpoint.resolve(active) == null -> Message(env.text, tryDemo = { demo = true }, paste = if (env.connect != null) ({ pasting = true }) else null)
                adding -> Pairing(env, tryDemo = null, paste = { pasting = true }, back = { adding = false }, firstProfile = false)
                else -> {
                    val filesEnv = remember(active.id, active.serverUrl, active.filesUrl) { env.envFor(active) { adding = true }!! }
                    // the inbox opens once per link, for the profile that is active when it is seen
                    val link by env.invitationLink.collectAsState()
                    var inbox by remember(active.id) { mutableStateOf(false) }
                    LaunchedEffect(link) { if (link) { inbox = true; env.invitationLinkSeen() } }
                    io.github.enricof64.eri.filesui.IncomingSharesGate(env.shares, filesEnv) { FilesRoot(filesEnv, env.devOpen, openInvitations = inbox) }
                }
            }
        }
    }
}

/** First run, or adding a profile: the shared onboarding of the other apps (server address and token, QR, sign-in), then the files. */
@Composable
private fun Pairing(env: FilesAppEnv, tryDemo: (() -> Unit)?, paste: () -> Unit, back: (() -> Unit)? = null, firstProfile: Boolean = true) {
    val vm = remember(env) { OnboardingViewModel(env.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val toast = rememberToaster()
    val scan = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> toast(p.reason)
            }
            QrScanResult.CameraDenied -> toast("Camera")
            QrScanResult.Cancelled -> Unit
        }
    }
    OnboardingScreen(
        vm = vm, isFirstProfile = firstProfile, onDone = { invite = null }, onBack = back, onScanQr = scan, invite = invite,
        firstProfileTitle = env.text.title, firstProfileSubtitle = env.text.subtitle,
        defaultServerUrl = "",
        extraAction = {
            Column(Modifier.padding(top = 8.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (env.connect != null) {
                    OutlinedButton(paste, Modifier.fillMaxWidth()) { Text(env.text.pasteOpen) }
                    Text(env.text.pasteHint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                if (tryDemo != null) OutlinedButton(tryDemo, Modifier.fillMaxWidth()) { Text(env.text.useDemo) }
            }
        },
    )
}

/** "Paste an ERI Files token": saved only after the server at the address has answered it with its list of spaces. */
@Composable
private fun PasteToken(connect: FilesConnect, text: FilesAppTexts, back: () -> Unit) {
    var address by remember { mutableStateOf("") }
    var token by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var result by remember { mutableStateOf<FilesTokenSignIn.Result?>(null) }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(text.pasteTitle, style = MaterialTheme.typography.titleLarge)
        Text(text.pasteIntro, style = MaterialTheme.typography.bodyMedium)
        OutlinedTextField(address, { address = it; result = null }, singleLine = true, label = { Text(text.pasteAddress) }, modifier = Modifier.fillMaxWidth(), keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Uri))
        OutlinedTextField(token, { token = it; result = null }, singleLine = true, label = { Text(text.pasteToken) }, visualTransformation = PasswordVisualTransformation(), modifier = Modifier.fillMaxWidth())
        if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
        result?.let { r ->
            val line = when (r) {
                is FilesTokenSignIn.Result.Ok -> null
                is FilesTokenSignIn.Result.BadToken -> text.badToken
                is FilesTokenSignIn.Result.BadAddress -> if (r.problem == AddressProblem.PLAIN_HTTP_OUTSIDE_LAN) text.httpLan else text.badAddress
                is FilesTokenSignIn.Result.Refused -> when (r.why) {
                    ConnectionResult.TokenRejected -> text.rejected
                    ConnectionResult.Unreachable -> text.unreachable
                    ConnectionResult.PlainHttpBlocked -> text.httpBlocked
                    ConnectionResult.WrongHost -> text.wrongHost
                    else -> text.serverError
                }
            }
            line?.let { Text(it, color = MaterialTheme.colorScheme.error) }
        }
        Button(onClick = {
            scope.launch {
                busy = true
                val r = connect.check(address, token)
                result = r
                busy = false
                if (r is FilesTokenSignIn.Result.Ok) connect.connect(r.url, token.trim())
            }
        }, enabled = !busy && address.isNotBlank() && token.isNotBlank()) { Text(text.pasteSave) }
        OutlinedButton(back) { Text(text.back) }
    }
}

@Composable
private fun Message(text: FilesAppTexts, tryDemo: () -> Unit, paste: (() -> Unit)?) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text(text.notConfigured, style = MaterialTheme.typography.bodyLarge)
        if (paste != null) Button(paste, Modifier.padding(top = 16.dp).fillMaxWidth()) { Text(text.pasteOpen) }
        OutlinedButton(tryDemo, Modifier.padding(top = 8.dp).fillMaxWidth()) { Text(text.useDemo) }
    }
}
