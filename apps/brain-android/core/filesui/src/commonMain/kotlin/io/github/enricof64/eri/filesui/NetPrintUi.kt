// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Print
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.devices.DeviceError
import io.github.enricof64.eri.devices.DeviceKind
import io.github.enricof64.eri.devices.IppClient
import io.github.enricof64.eri.devices.NetDevice
import io.github.enricof64.eri.files.FileItem
import io.github.enricof64.eri.files.FileKinds
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.PreviewKind
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** Whether the Print action is offered for [item]: a PDF or an image, and a way to print on this host (system dialog or a saved printer). */
internal fun canPrintFile(env: FilesEnv, item: FileItem): Boolean {
    val k = FileKinds.of(item.name)
    if (k != PreviewKind.PDF && k != PreviewKind.IMAGE) return false
    return env.local.canPrint || env.devices?.saved?.of(DeviceKind.PRINTER)?.isNotEmpty() == true
}

/**
 * Print [item]: the local copy is fetched first, then the person picks the system dialog (the usual way: it finds printers, paper and
 * options itself) or a saved printer (a straight IPP job, only when the printer says it takes the file type).
 */
@Composable
internal fun PrintDialog(env: FilesEnv, space: String, item: FileItem, close: () -> Unit) {
    val scope = rememberCoroutineScope()
    var handle by remember { mutableStateOf<String?>(null) }
    var failed by remember { mutableStateOf(false) }
    var sentTo by remember { mutableStateOf<String?>(null) }
    var error by remember { mutableStateOf<Throwable?>(null) }
    var busy by remember { mutableStateOf(false) }
    val kind = FileKinds.of(item.name)
    val printers = remember { env.devices?.saved?.of(DeviceKind.PRINTER).orEmpty() }
    val systemPrint = env.local.rememberSystemPrint()
    LaunchedEffect(item.id, item.etag) {
        try { handle = env.local.fetch(env.backend, space, item) {} } catch (e: CancellationException) { throw e } catch (e: Exception) { failed = true }
    }
    fun direct(p: NetDevice) {
        val h = handle ?: return
        val mime = if (kind == PreviewKind.PDF) "application/pdf" else if (FileKinds.extension(item.name).let { it == "jpg" || it == "jpeg" }) "image/jpeg" else null
        val bytes = env.local.readLocal(h, 25 shl 20)
        if (mime == null || bytes == null || (p.formats.isNotEmpty() && mime !in p.formats)) { error = DeviceError.NotSupported("this file type"); return }
        busy = true; error = null
        scope.launch {
            try { IppClient(env.devices!!.client(), p).print(bytes, mime, item.name); sentTo = p.name }
            catch (e: CancellationException) { throw e } catch (e: DeviceError) { error = e }
            busy = false
        }
    }
    AlertDialog(
        onDismissRequest = close,
        title = { Text(stringResource(Res.string.netprint_title)) },
        text = {
            Column {
                if (handle == null && !failed) { LinearProgressIndicator(); Text(stringResource(Res.string.netprint_preparing), Modifier.padding(top = 8.dp)) }
                if (failed) Text(stringResource(Res.string.netprint_failed), color = MaterialTheme.colorScheme.error)
                val h = handle
                if (h != null) {
                    if (systemPrint != null) ListItem(
                        headlineContent = { Text(stringResource(Res.string.netprint_system)) }, supportingContent = { Text(stringResource(Res.string.netprint_system_hint)) },
                        leadingContent = { Icon(Icons.Rounded.Print, null) },
                        modifier = Modifier.clickable { if (systemPrint?.invoke(h, item.name, kind) == true) close() else failed = true },
                    )
                    for (p in printers) ListItem(
                        headlineContent = { Text(stringResource(Res.string.netprint_saved, p.name)) }, supportingContent = { Text(stringResource(Res.string.netprint_saved_hint)) },
                        leadingContent = { Icon(Icons.Rounded.Print, null) },
                        modifier = Modifier.clickable(enabled = !busy) { direct(p) },
                    )
                    if (printers.isEmpty() && systemPrint == null) Text(stringResource(Res.string.netprint_no_printers))
                }
                if (busy) LinearProgressIndicator(Modifier.padding(top = 8.dp))
                sentTo?.let { Text(stringResource(Res.string.netprint_sent, it), Modifier.padding(top = 8.dp), color = MaterialTheme.colorScheme.primary) }
                error?.let { Text(deviceErrorText(it), Modifier.padding(top = 8.dp), color = MaterialTheme.colorScheme.error) }
            }
        },
        confirmButton = { TextButton(close) { Text(stringResource(Res.string.netdev_close)) } },
    )
}
