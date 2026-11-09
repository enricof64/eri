package io.github.enricof64.eri.chat.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.chat.artifacts.ArtifactWebView
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.core.onboarding.R as CoreR
import io.github.enricof64.eri.ui.maps.CodeMapsPane as SharedCodeMapsPane
import io.github.enricof64.eri.ui.theme.BrainTheme

/**
 * «Mappe» of a work project in ERI Chat (SPEC §181, §185): the shared pane (:core:onboarding,
 * also in ERI Brain, §188.5) with the map shown full screen in the artifacts' locked WebView.
 */
@Composable
fun CodeMapsPane(spaceId: String, projectId: String, modifier: Modifier = Modifier) {
    val app = LocalContext.current.chatContainer
    SharedCodeMapsPane(app.profiles, app.http, spaceId, projectId, modifier) { page, close ->
        Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
            BackHandler { close() }
            Column(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
                PageTopBar(stringResource(CoreR.string.maps_floorplan), close)
                Box(Modifier.fillMaxSize()) {
                    ArtifactWebView(
                        html = page,
                        documentKey = System.identityHashCode(page),
                        background = MaterialTheme.colorScheme.surface,
                        onRendererGone = close,
                        modifier = Modifier.fillMaxSize(),
                    )
                }
            }
        }
    }
}
