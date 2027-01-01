// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.files.EditSession
import io.github.enricof64.eri.files.EditorLoad
import io.github.enricof64.eri.filesui.resources.Res
import io.github.enricof64.eri.filesui.resources.office_browser_again
import io.github.enricof64.eri.filesui.resources.office_browser_text
import io.github.enricof64.eri.filesui.resources.office_browser_title
import org.jetbrains.compose.resources.stringResource

/**
 * The editor screen's body on the Mac: the editor itself is in the browser ([OfficeBrowserSession]); this panel says so, offers to open
 * it again, and relays the screen's renewed tokens and save requests to the page. One session per screen, closed with it.
 */
@Composable
internal fun BrowserEditorPanel(
    load: EditorLoad, texts: BrowserEditorTexts, renewed: EditSession?, renewCount: Int, saveTick: Int,
    onLoaded: () -> Unit, onFailed: () -> Unit, browse: (String) -> Boolean, modifier: Modifier,
) {
    val session = remember(load) { OfficeBrowserSession(load, texts) }
    var address by remember(session) { mutableStateOf<String?>(null) }
    val loaded = rememberUpdatedState(onLoaded)
    val failed = rememberUpdatedState(onFailed)
    DisposableEffect(session) { onDispose { session.close() } }
    LaunchedEffect(session) {
        val url = session.start()
        if (url != null && browse(url)) { address = url; loaded.value() } else failed.value()
    }
    LaunchedEffect(renewCount) { if (renewed != null && renewCount > 0) session.token(renewed) }
    LaunchedEffect(saveTick) { if (saveTick > 0) session.save() }
    Column(modifier.fillMaxSize().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp), horizontalAlignment = Alignment.Start) {
        Text(stringResource(Res.string.office_browser_title), style = MaterialTheme.typography.titleMedium)
        Text(stringResource(Res.string.office_browser_text), style = MaterialTheme.typography.bodyMedium)
        address?.let { a -> Button({ browse(a) }) { Text(stringResource(Res.string.office_browser_again)) } }
    }
}
