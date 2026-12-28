// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import io.github.enricof64.eri.shared.profile.assistantName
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
import androidx.compose.foundation.layout.padding
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.edit
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.phone.ui.PhoneApp
import io.github.enricof64.eri.phone.ui.PhoneViewModel
import io.github.enricof64.eri.phone.ui.Tab
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import kotlinx.coroutines.flow.MutableStateFlow
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

class MainActivity : ComponentActivity() {
    /** A number from a `tel:` link or another app's «Componi» (ACTION_DIAL): pre-filled, never dialled by itself. */
    private val dial = MutableStateFlow<String?>(null)
    /** A tab to open (the missed-calls notification → Recenti; «Aggiungi chiamata» → Tastiera). */
    private val tab = MutableStateFlow<Tab?>(null)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (savedInstanceState == null) handle(intent)
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    // G1: the container failed (safe mode) — say so, calls still work through Telecom
                    val c = phoneContainerOrNull
                    if (c == null) SafeStart() else Root(c, dial, tab)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handle(intent)
    }

    private fun handle(intent: Intent?) {
        intent ?: return
        when (intent.action) {
            // the missed-call notification's «Richiama»: the person asked for this call
            ACTION_CALL_BACK -> intent.getStringExtra(EXTRA_NUMBER)?.let { n ->
                val c = phoneContainerOrNull?.calls ?: return
                c.execute(c.plan(n, io.github.enricof64.eri.phone.domain.CallChannel.CELLULAR))
                // calling back is dealing with the missed calls: badge and notification go
                phoneContainerOrNull?.provider?.missedSeenAt = System.currentTimeMillis()
                io.github.enricof64.eri.phone.incall.CallNotifications.cancelMissed(this)
            }
            ACTION_RECENTS -> {
                tab.value = Tab.RECENTS
                if (intent.getBooleanExtra(EXTRA_MISSED_ONLY, false)) io.github.enricof64.eri.phone.ui.RecentsFilterRequest.missedOnly.value = true
            }
            ACTION_ADD_CALL -> tab.value = Tab.KEYPAD
        }
        if (intent.action == Intent.ACTION_DIAL || intent.action == Intent.ACTION_VIEW) {
            intent.data?.takeIf { it.scheme == "tel" }?.schemeSpecificPart?.let { dial.value = it }
        }
    }

    companion object {
        const val ACTION_RECENTS = "io.github.enricof64.eri.phone.RECENTS"
        const val ACTION_ADD_CALL = "io.github.enricof64.eri.phone.ADD_CALL"
        const val ACTION_CALL_BACK = "io.github.enricof64.eri.phone.CALL_BACK"
        const val EXTRA_MISSED_ONLY = "io.github.enricof64.eri.phone.MISSED_ONLY"
        const val EXTRA_NUMBER = "io.github.enricof64.eri.phone.NUMBER"
    }
}

@Composable
private fun SafeStart() {
    val ctx = LocalContext.current
    androidx.compose.foundation.layout.Column(Modifier.padding(24.dp), verticalArrangement = androidx.compose.foundation.layout.Arrangement.spacedBy(12.dp)) {
        Text(stringResource(R.string.safe_title), style = MaterialTheme.typography.titleLarge)
        Text(stringResource(Res.string.safe_start_body) + "\n\n" + (io.github.enricof64.eri.phone.incall.SafeMode.containerError?.toString() ?: ""))
        OutlinedButton(onClick = { runCatching { ctx.startActivity(io.github.enricof64.eri.phone.data.RoleGate.manageDefaultsIntent()) } }) {
            Text(stringResource(R.string.role_back))
        }
    }
}

@Composable
private fun Root(app: PhoneContainer, dial: MutableStateFlow<String?>, tab: MutableStateFlow<Tab?>) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val vm = viewModel(key = "phone") { PhoneViewModel(app) }
    val request by dial.collectAsStateWithLifecycle()
    val tabRequest by tab.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    // §189.29: like ERI Chat / Note / Task, the first launch opens the onboarding with «Usa il
    // profilo di ERI Brain»; «indietro» skips it once (the phone works without a profile) and the
    // ERI page keeps «Collega ERI».
    val firstRun = remember { ctx.getSharedPreferences("phone_onboarding", android.content.Context.MODE_PRIVATE) }
    var connecting by remember { mutableStateOf(profiles.active == null && !firstRun.getBoolean("skipped", false)) }
    fun skip() { connecting = false; firstRun.edit { putBoolean("skipped", true) } }
    LaunchedEffect(profiles.active?.id) { if (profiles.active != null) { connecting = false; vm.reload() } }
    if (connecting && profiles.active == null) {
        BackHandler { skip() }
        Onboarding(app) { skip() }
        return
    }
    // every label that means the assistant follows its configured name (refreshed from /v1/me, see PhoneApp)
    val assistant = remember(profiles) { io.github.enricof64.eri.phone.domain.AssistantFavourite.displayName(app.profiles.assistantName()) }
    androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.phone.ui.LocalAssistantName provides assistant) {
        PhoneApp(app, vm, request, onDialHandled = { dial.value = null }, onConnect = { connecting = true },
            tabRequest = tabRequest, onTabHandled = { tab.value = null })
    }
}

/** Optional: the dialer works without it. Same flow as ERI Task (token / QR / ERI Brain's profile). */
@Composable
private fun Onboarding(app: PhoneContainer, onBack: () -> Unit) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val notShared = stringResource(Res.string.second_brain_profile_not_shared)
    val cameraDenied = stringResource(Res.string.qr_camera_denied)
    val importProfile = rememberLauncherForActivityResult(ImportSharedProfile(BuildConfig.SECOND_BRAIN_PACKAGE)) { shared ->
        if (shared != null) invite = shared else Toast.makeText(ctx, notShared, Toast.LENGTH_SHORT).show()
    }
    val canImport = remember { ProfileSharePlatform.canShare(ctx, BuildConfig.SECOND_BRAIN_PACKAGE) }
    val scanQr = rememberQrScanner { r ->
        when (r) {
            is QrScanResult.Read -> when (val p = r.parse) {
                is InviteParse.Ok -> invite = p.invite
                is InviteParse.Invalid -> Toast.makeText(ctx, res.getString(R.string.qr_invalid, p.reason), Toast.LENGTH_LONG).show()
            }
            QrScanResult.CameraDenied -> Toast.makeText(ctx, cameraDenied, Toast.LENGTH_LONG).show()
            QrScanResult.Cancelled -> Unit
        }
    }
    OnboardingScreen(
        vm = vm, isFirstProfile = true, onDone = { invite = null }, onBack = onBack, onScanQr = scanQr, invite = invite,
        firstProfileTitle = stringResource(R.string.app_name),
        firstProfileSubtitle = stringResource(Res.string.onboarding_subtitle),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        extraAction = if (canImport) {
            {
                OutlinedButton(onClick = { importProfile.launch(Unit) }, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(50.dp)) { Text(stringResource(Res.string.use_second_brain_profile)) }
            }
        } else null,
    )
}
