// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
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
import androidx.core.content.edit
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.messaggi.data.sms.PhoneSmsSyncWork
import io.github.enricof64.eri.messaggi.data.sms.SmsLocalNotifications
import io.github.enricof64.eri.messaggi.domain.LaunchTarget
import io.github.enricof64.eri.messaggi.ui.MessaggiApp
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

class MainActivity : ComponentActivity() {
    // No custom rationale screen (P3 punch list point 4): this is a personal app for the owner
    // only, the system prompt is enough, and the whole point of AndroidContactNameResolver is
    // that the app works fine — just with un-matched bridge names — if this is ever denied.
    // On a grant, warm the resolver's cache right away (off the sync loop's lock — see
    // MessaggiContainer.preloadContacts) instead of waiting for the first message that needs it.
    //
    // READ_PHONE_STATE rides along with it (Obj 2): it is what `NativeSmsSims` needs just to
    // LIST the active SIMs and tell which one is Italian — read-only and as low-stakes as
    // READ_CONTACTS, so it is requested the same way, upfront. SEND_SMS itself is NOT requested
    // here: that one is a real "send a text message" grant, asked for lazily the first time
    // the owner actually confirms a destination on the native-SMS chip (see `MessaggiApp`'s
    // `ComposerHost`) — asking for it before the composer even opens would be asking before
    // there is anything to explain it with.
    //
    // POST_NOTIFICATIONS also rides along (push notifications module): that module's own
    // AndroidManifest comment explicitly left the runtime prompt to "another change's routing
    // work" — this is it. Only exists from Android 13 (`AppNotifications.canNotify` already
    // guards the read side the same way); a push still registers and arrives without the grant,
    // `AppNotifications` just skips showing it.
    private val requestStartupPermissions = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { granted ->
        if (granted[Manifest.permission.READ_CONTACTS] == true) applicationContext.messaggiContainer.preloadContacts()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        val startupPermissions = buildList {
            add(Manifest.permission.READ_CONTACTS)
            add(Manifest.permission.READ_PHONE_STATE)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) add(Manifest.permission.POST_NOTIFICATIONS)
        }
        val missing = startupPermissions.filter { checkSelfPermission(it) != PackageManager.PERMISSION_GRANTED }
        if (missing.isNotEmpty()) {
            requestStartupPermissions.launch(missing.toTypedArray())
        }
        if (checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED) {
            applicationContext.messaggiContainer.preloadContacts()
        }
        // Only on a genuinely fresh start (never on a config-change/process-death recreation):
        // after process death Android hands this `onCreate` the SAME original intent again, and
        // re-running a `room_id`/`compose_number` request then would re-open a room that is
        // already open, or — far worse for `compose_number` — fire a second, redundant
        // `start-chat` the first run may have already sent (see MessaggiViewModel). A genuinely
        // new launch into an already-running task instead arrives via onNewIntent below
        // (launchMode="singleTop" in the manifest), never back through here.
        if (savedInstanceState == null) consumeLaunchIntent(intent)
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    Root(applicationContext.messaggiContainer)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        consumeLaunchIntent(intent)
    }

    /** Reads [LaunchTarget.EXTRA_ROOM_ID] (a notification tap — a different PR owns producing
     * it) / [LaunchTarget.EXTRA_COMPOSE_NUMBER] (`app-phone`'s "ERI Messaggi" row, Obj 4) and
     * hands the result to [io.github.enricof64.eri.messaggi.MessaggiContainer.pendingLaunch] for
     * `MessaggiApp` to act on once signed in. Extras are stripped right away so a later
     * `getIntent()` read (there is none today, but a future one would otherwise silently replay
     * this) can never see them again. */
    private fun consumeLaunchIntent(intent: Intent) {
        val target = LaunchTarget.from(
            intent.getStringExtra(LaunchTarget.EXTRA_ROOM_ID),
            intent.getStringExtra(LaunchTarget.EXTRA_COMPOSE_NUMBER),
        ) ?: return
        intent.removeExtra(LaunchTarget.EXTRA_ROOM_ID)
        intent.removeExtra(LaunchTarget.EXTRA_COMPOSE_NUMBER)
        applicationContext.messaggiContainer.pendingLaunch.value = target
    }

    // The sync loop runs only while the app is visible (SPEC for this phase: no
    // push, no background sync — see MatrixSyncEngine).
    override fun onStart() {
        super.onStart()
        applicationContext.messaggiContainer.engine.start()
        // «Read SMS from this phone»: catch-up read + re-check of the permission (it can be revoked
        // from system settings at any time) — a no-op while the switch is off.
        applicationContext.messaggiContainer.localSms.reevaluate()
        SmsLocalNotifications.sync(applicationContext)
        applicationContext.messaggiContainer.phoneSmsSyncCoordinator.start()
        PhoneSmsSyncWork.sync(applicationContext)
    }

    override fun onStop() {
        applicationContext.messaggiContainer.engine.stop()
        applicationContext.messaggiContainer.localSms.pause()
        super.onStop()
    }
}

/**
 * Roadmap item 4 («Collega ERI»): the app's TWO separate identities, same split as app-phone's
 * own `Root`/`PhoneApp`. [MessaggiApp] below owns the Matrix identity (sign-in, chat list,
 * conversations) and keeps working with no ERI profile at all — it is this function's job only to
 * gate the SKIPPABLE first-run «Collega ERI» splash in front of it, exactly like `phone_onboarding`
 * does for `app-phone`: a fresh install sees it once, «indietro» skips it for good (the flag is
 * per-install, not per-sign-in — signing out of Matrix or linking/unlinking ERI later never brings
 * it back), and [MessaggiApp]'s own Impostazioni screen is the ongoing way back in.
 */
@Composable
private fun Root(app: MessaggiContainer) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val ctx = LocalContext.current
    val firstRun = remember { ctx.getSharedPreferences("messaggi_onboarding", android.content.Context.MODE_PRIVATE) }
    var connecting by remember { mutableStateOf(profiles.active == null && !firstRun.getBoolean("skipped", false)) }
    fun skip() { connecting = false; firstRun.edit { putBoolean("skipped", true) } }
    // A profile just got linked (first run, or the "Collega ERI" row in Impostazioni below):
    // close the onboarding screen on its own, same as app-phone.
    LaunchedEffect(profiles.active?.id) { if (profiles.active != null) connecting = false }
    if (connecting && profiles.active == null) {
        BackHandler { skip() }
        EriOnboarding(app) { skip() }
        return
    }
    MessaggiApp(app, onConnectEri = { connecting = true })
}

/** Optional: ERI Messaggi works without it (Matrix sign-in, handled entirely inside
 * [MessaggiApp], is the app's real identity) — same flow as ERI Telefono/Note/Task (token / QR
 * paste, plus the "Usa il profilo di ERI Brain" shortcut when one is already signed in on this
 * device; no «Accedi con <provider>» here, matching app-phone's own reference integration, which
 * also omits `oidcApp`). */
@Composable
private fun EriOnboarding(app: MessaggiContainer, onBack: () -> Unit) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val vm = viewModel(key = "eri_onboarding") { OnboardingViewModel(app.repository) }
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
        firstProfileSubtitle = stringResource(Res.string.eri_onboarding_subtitle),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        extraAction = if (canImport) {
            {
                OutlinedButton(onClick = { importProfile.launch(Unit) }, shape = MaterialTheme.shapes.medium,
                    modifier = Modifier.fillMaxWidth().height(50.dp)) { Text(stringResource(Res.string.use_second_brain_profile)) }
            }
        } else null,
    )
}
