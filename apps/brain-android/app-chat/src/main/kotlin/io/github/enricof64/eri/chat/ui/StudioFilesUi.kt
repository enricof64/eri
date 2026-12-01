// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.net.Uri
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.studio.Studio
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

// Android side of the Studio's export and import (SPEC §17.7): the system file pickers and the share sheet. iOS has the
// paste / share versions in :core:chatui (StudioShareDialogs.kt). The page itself is StudioUi.kt in :core:chatui.

// ── export / import ─────────────────────────────────────────────────────────

/** An exported agent: share it, copy it, or save it as a file. */
@Composable
fun StudioExportDialog(agentName: String, fileName: String, text: String, onDismiss: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val saved = stringResource(Res.string.studio_exp_saved)
    val failed = stringResource(Res.string.studio_exp_save_failed)
    val copied = stringResource(Res.string.copied)
    val title = stringResource(Res.string.studio_exp_title, agentName)
    val save = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument("application/json")) { uri ->
        if (uri != null) scope.launch {
            val ok = writeText(context, uri, text)
            Toast.makeText(context, if (ok) saved else failed, Toast.LENGTH_SHORT).show()
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.studio_exp_hint, fileName), style = MaterialTheme.typography.bodySmall)
                Text(text, style = MaterialTheme.typography.bodySmall, fontFamily = FontFamily.Monospace, maxLines = 12,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.heightIn(max = 220.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                    TextButton(onClick = { shareText(context, fileName, text) }) { Text(stringResource(Res.string.studio_exp_share)) }
                    TextButton(onClick = { copyToClipboard(context, fileName, text); Toast.makeText(context, copied, Toast.LENGTH_SHORT).show() }) {
                        Text(stringResource(Res.string.studio_exp_copy))
                    }
                    TextButton(onClick = { save.launch(fileName) }) { Text(stringResource(Res.string.studio_exp_save)) }
                }
            }
        },
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close)) } },
    )
}

/** Import an agent: paste its JSON or pick the file (read here, sent once, always private). */
@Composable
fun StudioImportDialog(busy: Boolean, onDismiss: () -> Unit, onImport: (String) -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var text by remember { mutableStateOf("") }
    val tooBig = stringResource(Res.string.studio_imp_size)
    val readFailed = stringResource(Res.string.studio_imp_read_failed)
    val pick = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) scope.launch {
            when (val r = readText(context, uri, Studio.PRESET_MAX_BYTES)) {
                null -> Toast.makeText(context, readFailed, Toast.LENGTH_SHORT).show()
                ReadResult.TooBig -> Toast.makeText(context, tooBig, Toast.LENGTH_SHORT).show()
                is ReadResult.Text -> text = r.text
            }
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.studio_imp_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                Text(stringResource(Res.string.studio_imp_hint), style = MaterialTheme.typography.bodySmall)
                OutlinedButton(onClick = { pick.launch(arrayOf("application/json", "text/plain", "application/octet-stream")) }) {
                    Text(stringResource(Res.string.studio_imp_pick))
                }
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

private sealed interface ReadResult {
    data object TooBig : ReadResult
    data class Text(val text: String) : ReadResult
}

/** At most [max] bytes of a picked file as UTF-8; null when it cannot be read. */
private suspend fun readText(context: Context, uri: Uri, max: Int): ReadResult? = withContext(Dispatchers.IO) {
    runCatching {
        context.contentResolver.openInputStream(uri)?.use { input ->
            val buf = ByteArray(max + 1)
            var n = 0
            while (n < buf.size) {
                val r = input.read(buf, n, buf.size - n)
                if (r < 0) break
                n += r
            }
            if (n > max) ReadResult.TooBig else ReadResult.Text(buf.decodeToString(0, n))
        }
    }.getOrNull()
}

private suspend fun writeText(context: Context, uri: Uri, text: String): Boolean = withContext(Dispatchers.IO) {
    runCatching {
        context.contentResolver.openOutputStream(uri)?.use { it.write(text.toByteArray()) } != null
    }.getOrDefault(false)
}
