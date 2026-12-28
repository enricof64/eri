// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Print
import androidx.compose.material.icons.filled.Scanner
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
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
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.devices.DeviceDiscovery
import io.github.enricof64.eri.devices.DeviceError
import io.github.enricof64.eri.devices.DeviceKind
import io.github.enricof64.eri.devices.DeviceProbe
import io.github.enricof64.eri.devices.Discovery
import io.github.enricof64.eri.devices.EsclClient
import io.github.enricof64.eri.devices.IppClient
import io.github.enricof64.eri.devices.NetDevice
import io.github.enricof64.eri.devices.SavedDevices
import io.github.enricof64.eri.filesui.resources.*
import io.ktor.client.HttpClient
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/** What the screens of network scanners and printers need: the saved list, the finder (null where the platform has none yet) and the HTTP client. */
class DevicesEnv(val saved: SavedDevices, val discovery: DeviceDiscovery?, val client: () -> HttpClient)

/** The plain sentence for a device failure, in the language of the app. */
@Composable
internal fun deviceErrorText(e: Throwable): String = when (e) {
    is DeviceError.NotLan -> stringResource(Res.string.netdev_err_not_lan)
    is DeviceError.Unreachable -> stringResource(Res.string.netdev_err_unreachable)
    is DeviceError.Timeout -> stringResource(Res.string.netdev_err_timeout)
    is DeviceError.Busy -> stringResource(Res.string.netdev_err_busy)
    is DeviceError.PaperJam -> stringResource(Res.string.netdev_err_jam)
    is DeviceError.FeederEmpty -> stringResource(Res.string.netdev_err_feeder_empty)
    is DeviceError.CoverOpen -> stringResource(Res.string.netdev_err_cover)
    is DeviceError.OutOfPaper -> stringResource(Res.string.netdev_err_out_of_paper)
    is DeviceError.Stopped -> stringResource(Res.string.netdev_err_stopped)
    is DeviceError.NeedsPassword -> stringResource(Res.string.netdev_err_password)
    is DeviceError.CertificateNotTrusted -> stringResource(Res.string.netdev_err_cert)
    is DeviceError.NotSupported -> stringResource(Res.string.netdev_err_unsupported)
    is DeviceError.Refused -> stringResource(Res.string.netdev_err_refused, e.status)
    else -> stringResource(Res.string.netdev_err_other)
}

@Composable
private fun kindName(k: DeviceKind) = stringResource(if (k == DeviceKind.SCANNER) Res.string.netdev_kind_scanner else Res.string.netdev_kind_printer)

/**
 * The saved scanners and printers, the ones found on the network now (tap to save), and "add by address" for networks where discovery
 * does not reach. Rename, forget and "check now" are in each row's menu.
 */
@Composable
internal fun NetDevicesScreen(d: DevicesEnv, handleBack: Boolean = true, close: () -> Unit) {
    io.github.enricof64.eri.ui.components.FileBrowserBackHandler(handleBack, close)
    val scope = rememberCoroutineScope()
    var saved by remember { mutableStateOf(d.saved.all()) }
    var found by remember { mutableStateOf<List<NetDevice>>(emptyList()) }
    var searching by remember { mutableStateOf(d.discovery != null) }
    var status by remember { mutableStateOf<String?>(null) }
    var failure by remember { mutableStateOf<Throwable?>(null) }
    var renaming by remember { mutableStateOf<NetDevice?>(null) }
    var forgetting by remember { mutableStateOf<NetDevice?>(null) }
    var adding by remember { mutableStateOf(false) }
    val finder = d.discovery
    if (finder != null) {
        LaunchedEffect(finder) {
            try { finder.browse().collect { s -> Discovery.toDevice(s)?.let { n -> found = Discovery.merge(found + n) } } }
            catch (e: CancellationException) { throw e } catch (e: Exception) { searching = false }
        }
        LaunchedEffect(finder) { delay(10_000); searching = false }
    }
    fun reload() { saved = d.saved.all() }
    fun check(x: NetDevice) {
        status = null; failure = null
        scope.launch {
            try {
                val c = d.client()
                if (x.kind == DeviceKind.SCANNER) EsclClient(c, x).capabilities() else IppClient(c, x).info()
                status = x.name
            } catch (e: CancellationException) { throw e } catch (e: DeviceError) { failure = e }
        }
    }
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.close)) }
                Text(stringResource(Res.string.netdev_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            }
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
                status?.let { Text(stringResource(Res.string.netdev_ok, it), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), color = MaterialTheme.colorScheme.primary) }
                failure?.let { Text(deviceErrorText(it), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), color = MaterialTheme.colorScheme.error) }
                Text(stringResource(Res.string.netdev_saved), Modifier.padding(horizontal = 16.dp, vertical = 8.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (saved.isEmpty()) Text(stringResource(Res.string.netdev_none_saved), Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodyMedium)
                for (x in saved) {
                    var menu by remember(x.id) { mutableStateOf(false) }
                    ListItem(
                        headlineContent = { Text(x.name) },
                        supportingContent = { Text(kindName(x.kind) + " · " + x.host) },
                        leadingContent = { Icon(if (x.kind == DeviceKind.SCANNER) Icons.Default.Scanner else Icons.Default.Print, null) },
                        trailingContent = {
                            IconButton({ menu = true }) { Icon(Icons.Default.MoreVert, null) }
                            DropdownMenu(menu, { menu = false }) {
                                DropdownMenuItem({ Text(stringResource(Res.string.netdev_check)) }, { menu = false; check(x) })
                                DropdownMenuItem({ Text(stringResource(Res.string.netdev_rename)) }, { menu = false; renaming = x })
                                DropdownMenuItem({ Text(stringResource(Res.string.netdev_forget)) }, { menu = false; forgetting = x })
                            }
                        },
                    )
                }
                HorizontalDivider(Modifier.padding(vertical = 8.dp))
                Text(stringResource(Res.string.netdev_found), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                if (finder == null) Text(stringResource(Res.string.netdev_none_found), Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodyMedium)
                else {
                    if (searching) { LinearProgressIndicator(Modifier.fillMaxWidth().padding(horizontal = 16.dp)); Text(stringResource(Res.string.netdev_searching), Modifier.padding(horizontal = 16.dp, vertical = 4.dp), style = MaterialTheme.typography.bodySmall) }
                    else if (found.isEmpty()) Text(stringResource(Res.string.netdev_none_found), Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodyMedium)
                    for (x in found) {
                        val isSaved = saved.any { it.sameDeviceAs(x) }
                        ListItem(
                            headlineContent = { Text(x.name) },
                            supportingContent = { Text(kindName(x.kind) + " · " + x.host) },
                            leadingContent = { Icon(if (x.kind == DeviceKind.SCANNER) Icons.Default.Scanner else Icons.Default.Print, null) },
                            trailingContent = { if (isSaved) Text(stringResource(Res.string.netdev_saved_mark), style = MaterialTheme.typography.labelMedium) else TextButton({ d.saved.save(x); reload() }) { Text(stringResource(Res.string.netdev_save)) } },
                        )
                    }
                }
                OutlinedButton({ adding = true }, Modifier.padding(16.dp)) { Text(stringResource(Res.string.netdev_add_address)) }
                Text(stringResource(Res.string.netdev_unsupported_hint), Modifier.padding(horizontal = 16.dp, vertical = 8.dp), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
    renaming?.let { x -> NameDialog(stringResource(Res.string.netdev_rename), x.name, { renaming = null }) { n -> d.saved.rename(x.id, n); renaming = null; reload() } }
    forgetting?.let { x -> ConfirmDialog(stringResource(Res.string.netdev_forget_confirm, x.name), stringResource(Res.string.netdev_forget), { forgetting = null }) { d.saved.forget(x.id); forgetting = null; reload() } }
    if (adding) AddByAddressDialog(d, { adding = false }) { adding = false; reload() }
}

@Composable
private fun AddByAddressDialog(d: DevicesEnv, dismiss: () -> Unit, added: () -> Unit) {
    var text by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var results by remember { mutableStateOf<List<NetDevice>?>(null) }
    var failure by remember { mutableStateOf<Throwable?>(null) }
    val scope = rememberCoroutineScope()
    AlertDialog(
        onDismissRequest = dismiss,
        title = { Text(stringResource(Res.string.netdev_add_address)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(text, { text = it; results = null; failure = null }, singleLine = true, label = { Text(stringResource(Res.string.netdev_address_label)) })
                Text(stringResource(Res.string.netdev_address_hint), style = MaterialTheme.typography.bodySmall)
                if (busy) { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.netdev_probing), style = MaterialTheme.typography.bodySmall) }
                failure?.let { Text(deviceErrorText(it), color = MaterialTheme.colorScheme.error) }
                results?.let { r ->
                    if (r.isEmpty()) Text(stringResource(Res.string.netdev_probe_none), color = MaterialTheme.colorScheme.error)
                    for (x in r) ListItem(
                        headlineContent = { Text(x.name) },
                        supportingContent = { Text(kindName(x.kind) + " · " + x.host) },
                        trailingContent = { TextButton({ d.saved.save(x); added() }) { Text(stringResource(Res.string.netdev_add)) } },
                        modifier = Modifier.clickable { d.saved.save(x); added() },
                    )
                }
            }
        },
        confirmButton = {
            TextButton({
                busy = true; failure = null; results = null
                scope.launch {
                    try { results = DeviceProbe(d.client()).probe(text) }
                    catch (e: CancellationException) { throw e } catch (e: DeviceError) { failure = e }
                    busy = false
                }
            }, enabled = text.isNotBlank() && !busy) { Text(stringResource(Res.string.netdev_probe)) }
        },
        dismissButton = { TextButton(dismiss) { Text(stringResource(Res.string.netdev_close)) } },
    )
}
