package io.github.enricof64.eri.ui.work

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.container
import io.github.enricof64.eri.core.onboarding.generated.resources.Res as CoreRes
import io.github.enricof64.eri.core.onboarding.generated.resources.maps_close
import io.github.enricof64.eri.ui.maps.CodeMapsPane
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/**
 * «Mappe» of a work project in ERI Brain (SPEC §188.5): the pane shared with ERI Chat
 * (state, Genera/Aggiorna, «solo locale»), the map full screen in the locked WebView of
 * the architecture tab (data/blob only, no network, no storage).
 */
@Composable
fun ProjectMapsTab(spaceId: String, pid: String) {
    val app = LocalContext.current.container
    CodeMapsPane(app.profiles, app.http, spaceId, pid) { page, title, close ->
        Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            BackHandler { close() }
            Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = close) { Icon(Icons.Rounded.Close, org.jetbrains.compose.resources.stringResource(CoreRes.string.maps_close), tint = BrainTheme.colors.t1) }
                    Text(title, style = BrainType.bodySmall, color = BrainTheme.colors.t1)
                }
                ArchitectureWebView(page, key = System.identityHashCode(page), modifier = Modifier.fillMaxSize())
            }
        }
    }
}
