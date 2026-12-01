// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.foundation.layout.Row
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.rememberShareText
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.cancel
import io.github.enricof64.eri.chatui.resources.close
import io.github.enricof64.eri.chatui.resources.studio_exp_hint
import io.github.enricof64.eri.chatui.resources.studio_exp_share
import io.github.enricof64.eri.chatui.resources.studio_exp_title
import io.github.enricof64.eri.chatui.resources.studio_imp_hint
import io.github.enricof64.eri.chatui.resources.studio_imp_paste
import io.github.enricof64.eri.chatui.resources.studio_imp_title
import io.github.enricof64.eri.chatui.resources.studio_import
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// The Studio's export and import on iOS (shared code): the export goes out through the system share sheet (Save to Files,
// AirDrop, Messages…), the import is pasted text. Android has the file-picker versions (StudioFilesUi.kt in :app-chat).

/** An exported agent: read it and hand it to the share sheet. */
@Composable
fun StudioShareExportDialog(agentName: String, fileName: String, text: String, onDismiss: () -> Unit) {
    val share = rememberShareText()
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.studio_exp_title, agentName)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.studio_exp_hint, fileName), style = MaterialTheme.typography.bodySmall)
                Text(text, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, maxLines = 12,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.heightIn(max = 220.dp))
                TextButton(onClick = { share(text) }) { Text(stringResource(Res.string.studio_exp_share)) }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close)) } },
    )
}

/** Import an agent: paste its JSON (read once, sent once, always private). */
@Composable
fun StudioPasteImportDialog(busy: Boolean, onDismiss: () -> Unit, onImport: (String) -> Unit) {
    var text by remember { mutableStateOf("") }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.studio_imp_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.studio_imp_hint), style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(text, { text = it }, minLines = 4, maxLines = 10,
                    label = { Text(stringResource(Res.string.studio_imp_paste)) },
                    textStyle = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                    modifier = Modifier.fillMaxWidth())
            }
        },
        confirmButton = {
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (busy) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                TextButton(onClick = { onImport(text) }, enabled = text.isNotBlank() && !busy) { Text(stringResource(Res.string.studio_import)) }
            }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}
