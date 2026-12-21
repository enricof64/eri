// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files.app

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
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
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            BrainAppTheme {
                Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { FilesApp(filesContainer) }
            }
        }
    }
}

@Composable
private fun FilesApp(app: FilesContainer) {
    val profiles by app.profiles.state.collectAsStateWithLifecycle()
    var demo by remember { mutableStateOf(false) }
    val active = profiles.active
    when {
        demo -> FilesRoot(remember { app.demoEnv() })
        active == null -> Onboarding(app) { demo = true }
        FilesEndpoint.resolve(active) == null -> Message(stringResource(R.string.not_configured)) { demo = true }
        else -> FilesRoot(remember(active.id, active.serverUrl, active.filesUrl) { app.envFor(active)!! })
    }
}

@Composable
private fun Onboarding(app: FilesContainer, tryDemo: () -> Unit) {
    val vm = viewModel(key = "onboarding") { OnboardingViewModel(app.repository) }
    OnboardingScreen(
        vm = vm,
        isFirstProfile = true,
        onDone = {},
        onBack = null,
        onScanQr = {},
        firstProfileTitle = stringResource(R.string.shell_title),
        firstProfileSubtitle = stringResource(R.string.shell_body),
        defaultServerUrl = BuildConfig.DEFAULT_SERVER_URL,
        extraAction = { OutlinedButton(tryDemo, Modifier.padding(top = 8.dp)) { Text(stringResource(R.string.use_demo)) } },
    )
}

@Composable
private fun Message(text: String, tryDemo: () -> Unit) {
    Column(Modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.Center) {
        Text(text, style = MaterialTheme.typography.bodyLarge)
        Button(tryDemo, Modifier.padding(top = 16.dp)) { Text(stringResource(R.string.use_demo)) }
    }
}
