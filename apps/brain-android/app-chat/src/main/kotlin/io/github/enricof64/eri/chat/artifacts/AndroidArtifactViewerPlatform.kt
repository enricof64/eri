// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.artifacts

import android.content.Context
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.chatui.artifacts.ArtifactViewerState
import io.github.enricof64.eri.shared.history.ArtifactContent
import kotlinx.coroutines.launch
import java.text.DateFormat
import java.util.Date

/**
 * The Android side of the shared artifact viewer (SPEC 515): the «save as» document picker, the share chooser with the file,
 * the locked WebView and the date style. The code that used to sit inside `ArtifactViewer`.
 */
class AndroidArtifactViewerPlatform(private val context: Context) : ArtifactViewerPlatform {
    @Composable
    override fun rememberSave(fileBytes: suspend (ArtifactContent) -> ByteArray, onDone: (saved: Boolean) -> Unit): (ArtifactContent) -> Unit {
        val scope = rememberCoroutineScope()
        var pendingSave by remember { mutableStateOf<ArtifactContent?>(null) }
        val bytesOf by rememberUpdatedState(fileBytes)
        val done by rememberUpdatedState(onDone)
        val save = rememberLauncherForActivityResult(CreateArtifactDocument()) { uri ->
            val c = pendingSave
            pendingSave = null
            if (uri != null && c != null) scope.launch {
                val bytes = runCatching { bytesOf(c) }.getOrNull()
                val ok = bytes != null && ArtifactFiles.save(context, uri, bytes)
                done(ok)
            }
        }
        return { c -> pendingSave = c; save.launch(c) }
    }

    override suspend fun share(content: ArtifactContent, bytes: ByteArray, title: String) = ArtifactFiles.share(context, content, bytes, title)

    @Composable
    override fun Preview(state: ArtifactViewerState, html: String, actions: ArtifactViewerActions, modifier: Modifier) {
        ArtifactWebView(
            html = html,
            // a new WebView for every document (artifact, version, theme, type)
            documentKey = listOf(state.ref?.id, state.version, System.identityHashCode(html), state.type),
            background = MaterialTheme.colorScheme.surface,
            onRendererGone = actions.onPreviewCrashed,
            modifier = modifier,
            onCardMessage = actions.onCardMessage,
            artifactType = state.type,
            serverBaseUrl = state.serverBaseUrl,
        )
    }

    @Composable
    override fun rememberVersionDate(): (epochSeconds: Double) -> String {
        val fmt = remember { DateFormat.getDateTimeInstance(DateFormat.SHORT, DateFormat.SHORT) }
        return remember(fmt) { { t: Double -> fmt.format(Date((t * 1000).toLong())) } }
    }
}
