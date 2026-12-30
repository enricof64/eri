// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.iosfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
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
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.PhoneColumnMaxWidth
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screens. */
class FilesAppEnv(
    val repository: BrainRepository,
    /** The screens' environment for a profile; null when its files server address cannot be worked out. */
    val envFor: (Profile) -> FilesEnv?,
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
)

/** The words of the shell around the shared screens (the screens themselves are Compose resources, en + it). */
class FilesAppTexts(
    val title: String, val subtitle: String, val useDemo: String, val notConfigured: String,
) {
    companion object {
        val English = FilesAppTexts(
            "ERI Files", "Your files on your own server: browse, search and read them from this phone.",
            "Try the demo with invented files", "This profile has no files server address. Add one in the profile, or try the demo.",
        )
        val Italian = FilesAppTexts(
            "ERI Files", "I tuoi file sul tuo server: sfoglia, cerca e leggi dal telefono.",
            "Prova la demo con file inventati", "Questo profilo non ha l'indirizzo del server dei file. Aggiungilo nel profilo o prova la demo.",
        )
        fun forLanguage(code: String) = if (code.startsWith("it")) Italian else English
    }
}

/** ERI Files on iOS: the shared screens (:core:filesui) on the active profile, or the demo. */
@Composable
fun FilesIosApp(env: FilesAppEnv) {
    BrainTheme(ThemeMode.SYSTEM, maxContentWidth = PhoneColumnMaxWidth) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        var demo by remember { mutableStateOf(env.devDemo) }
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing)) {
            when {
                demo -> FilesRoot(remember { env.demoEnv { demo = false } }, env.devOpen)
                active == null -> Pairing(env) { demo = true }
                FilesEndpoint.resolve(active) == null -> Message(env.text.notConfigured, env.text.useDemo) { demo = true }
                else -> {
                    val filesEnv = remember(active.id, active.serverUrl, active.filesUrl) { env.envFor(active)!! }
                    io.github.enricof64.eri.filesui.IncomingSharesGate(env.shares, filesEnv) { FilesRoot(filesEnv, env.devOpen) }
                }
            }
        }
    }
}

/** First run: the shared onboarding of the other apps (server address and token, QR, sign-in), then the files. */
@Composable
private fun Pairing(env: FilesAppEnv, tryDemo: () -> Unit) {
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
        vm = vm, isFirstProfile = true, onDone = {}, onBack = null, onScanQr = scan, invite = invite,
        firstProfileTitle = env.text.title, firstProfileSubtitle = env.text.subtitle,
        defaultServerUrl = "",
        extraAction = { OutlinedButton(tryDemo, Modifier.padding(top = 8.dp)) { Text(env.text.useDemo) } },
    )
}

@Composable
private fun Message(text: String, demoLabel: String, tryDemo: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text(text, style = MaterialTheme.typography.bodyLarge)
        Button(tryDemo, Modifier.padding(top = 16.dp)) { Text(demoLabel) }
    }
}
