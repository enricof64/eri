// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.auto

import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawingPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.ui.OnboardingViewModel
import io.github.enricof64.eri.ui.onboarding.OnboardingScreen
import io.github.enricof64.eri.ui.onboarding.QrScanResult
import io.github.enricof64.eri.ui.onboarding.rememberQrScanner
import io.github.enricof64.eri.ui.theme.BrainAppTheme
import kotlinx.coroutines.launch

/**
 * The phone side of ERI Auto: sign in (token or QR code), grant the permissions once, see
 * whether Android Auto will list the app. The conversation itself happens in the car.
 */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            BrainAppTheme {
                Surface(color = MaterialTheme.colorScheme.background) {
                    AutoApp(autoContainer)
                }
            }
        }
    }
}

@Composable
private fun AutoApp(app: AutoContainer) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    val active = profiles.active
    if (active == null) {
        ProfileOnboarding(app)
        return
    }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().safeDrawingPadding().verticalScroll(rememberScrollState()).padding(16.dp)) {
        Text(stringResource(R.string.app_name), style = MaterialTheme.typography.headlineMedium)
        AutoSetupSection(serverUrl = active.serverUrl, onSignOut = { scope.launch { app.accounts.logout(active.id) } })
    }
}

/** Onboarding from core:onboarding: the token or the QR code (no «sign in with a provider» here). */
@Composable
private fun ProfileOnboarding(app: AutoContainer) {
    val ctx = LocalContext.current
    val localRes = LocalResources.current
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    var invite by remember { mutableStateOf<ProfileInvite?>(null) }
    val cameraDenied = stringResource(R.string.qr_camera_denied)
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
        oidcApp = null,
    )
}
