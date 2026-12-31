// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.clickable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Scanner
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.ListItem
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.devices.DeviceError
import io.github.enricof64.eri.devices.DeviceKind
import io.github.enricof64.eri.devices.EsclClient
import io.github.enricof64.eri.devices.Jpeg
import io.github.enricof64.eri.devices.NetDevice
import io.github.enricof64.eri.devices.ScanColor
import io.github.enricof64.eri.devices.ScanPaper
import io.github.enricof64.eri.devices.ScanSettings
import io.github.enricof64.eri.devices.ScanSource
import io.github.enricof64.eri.devices.ScannerCaps
import io.github.enricof64.eri.filesui.resources.*
import io.github.enricof64.eri.filesui.scan.PdfJpegPage
import io.github.enricof64.eri.filesui.scan.ScanPdf
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.decodeToImageBitmap
import org.jetbrains.compose.resources.stringResource

/**
 * "Scan from a scanner": a launcher for the Add menus, or null when this host has no network scanners or cannot stage a file. Opening it
 * shows the scanner flow over the current screen; the finished PDF reaches [onScanned] and goes through the same upload queue as any file.
 */
@Composable
internal fun rememberNetScanner(env: FilesEnv, onScanned: (PickedFile) -> Unit): (() -> Unit)? {
    var open by remember { mutableStateOf(false) }
    val d = env.devices
    if (d == null || !env.local.canStageBytes || env.uploads == null) return null
    if (open) NetScanScreen(env, d, { open = false }) { f -> open = false; onScanned(f) }
    return { open = true }
}

private class Page(val bytes: ByteArray, val width: Int, val height: Int, val preview: ImageBitmap?)

@Composable
internal fun NetScanScreen(env: FilesEnv, d: DevicesEnv, close: () -> Unit, done: (PickedFile) -> Unit) {
    var device by remember { mutableStateOf<NetDevice?>(null) }
    var manage by remember { mutableStateOf(false) }
    var tick by remember { mutableStateOf(0) }
    val pages = remember { mutableStateListOf<Page>() }
    var discard by remember { mutableStateOf(false) }
    fun leave() { if (pages.isEmpty()) close() else discard = true }
    // a full-screen dialog: it does not depend on where the Add menu sits; Back goes one step back, then closes
    Dialog({ if (manage) manage = false else if (device != null && pages.isEmpty()) device = null else leave() }, DialogProperties(usePlatformDefaultWidth = false)) {
    Box(Modifier.fillMaxSize()) {
    Surface(Modifier.fillMaxSize(), color = MaterialTheme.colorScheme.background) {
        Column(Modifier.fillMaxSize().screenInsets()) {
            Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                IconButton({ leave() }) { Icon(Icons.Rounded.Close, stringResource(Res.string.netscan_cancel)) }
                Text(stringResource(Res.string.netscan_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.semantics { heading() })
            }
            val dev = device
            if (dev == null) ChooseScanner(d, tick, { manage = true }) { device = it }
            else ScanSession(env, dev, d, pages, done)
        }
    }
    if (manage) NetDevicesScreen(d, handleBack = false) { manage = false; tick++ }
    }
    }
    if (discard) AlertDialog(
        onDismissRequest = { discard = false },
        title = { Text(stringResource(Res.string.netscan_discard_title)) },
        text = { Text(stringResource(Res.string.netscan_discard_text)) },
        confirmButton = { TextButton({ discard = false; close() }) { Text(stringResource(Res.string.netscan_discard)) } },
        dismissButton = { TextButton({ discard = false }) { Text(stringResource(Res.string.netscan_keep)) } },
    )
}

@Composable
private fun ChooseScanner(d: DevicesEnv, tick: Int, manage: () -> Unit, pick: (NetDevice) -> Unit) {
    // read again when the devices screen closes: a scanner may have been added there
    val list = remember(tick) { d.saved.of(DeviceKind.SCANNER) }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        Text(stringResource(Res.string.netscan_choose), Modifier.padding(16.dp), style = MaterialTheme.typography.titleSmall)
        if (list.isEmpty()) Text(stringResource(Res.string.netscan_none), Modifier.padding(horizontal = 16.dp), style = MaterialTheme.typography.bodyMedium)
        for (x in list) ListItem(
            headlineContent = { Text(x.name) }, supportingContent = { Text(x.host) },
            leadingContent = { Icon(Icons.Rounded.Scanner, null) },
            modifier = Modifier.clickable { pick(x) },
        )
        OutlinedButton(manage, Modifier.padding(16.dp)) { Text(stringResource(Res.string.netscan_manage)) }
    }
}

@Composable
private fun ScanSession(env: FilesEnv, dev: NetDevice, d: DevicesEnv, pages: MutableList<Page>, done: (PickedFile) -> Unit) {
    val scope = rememberCoroutineScope()
    var attempt by remember { mutableStateOf(0) }
    var caps by remember { mutableStateOf<ScannerCaps?>(null) }
    var failure by remember { mutableStateOf<Throwable?>(null) }
    var settings by remember { mutableStateOf(ScanSettings()) }
    var scanning by remember { mutableStateOf(false) }
    var job by remember { mutableStateOf<Job?>(null) }
    var naming by remember { mutableStateOf(false) }
    var saving by remember { mutableStateOf(false) }
    var formatProblem by remember { mutableStateOf(false) }
    val client = remember(dev) { EsclClient(d.client(), dev) }

    LaunchedEffect(dev, attempt) {
        failure = null; caps = null
        try {
            val c = client.capabilities()
            caps = c
            val s = c.sources.firstOrNull() ?: ScanSource.PLATEN
            val sc = c.caps(s)
            settings = ScanSettings(s, sc?.colors?.firstOrNull { it == ScanColor.COLOR } ?: sc?.colors?.firstOrNull() ?: ScanColor.COLOR, sc?.dpis?.let { l -> l.firstOrNull { it == 300 } ?: l.firstOrNull() } ?: 300)
        } catch (e: CancellationException) { throw e } catch (e: DeviceError) { failure = e }
    }

    fun startScan() {
        failure = null; formatProblem = false; scanning = true
        job = scope.launch {
            try {
                client.scan(settings, caps).collect { p ->
                    val size = if (p.mime == "image/jpeg") Jpeg.size(p.bytes) else null
                    if (size == null) { formatProblem = true; throw DeviceError.NotSupported("page format") }
                    val pv = runCatching { p.bytes.decodeToImageBitmap() }.getOrNull()
                    pages.add(Page(p.bytes, size.width, size.height, pv))
                }
            } catch (e: CancellationException) { throw e } catch (e: DeviceError) { failure = e }
            scanning = false
        }
    }

    val c = caps
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(dev.name, style = MaterialTheme.typography.titleMedium)
        failure?.let { e ->
            Text(if (formatProblem) stringResource(Res.string.netscan_format_error) else deviceErrorText(e), color = MaterialTheme.colorScheme.error)
            if (pages.isNotEmpty()) Text(stringResource(Res.string.netscan_kept), style = MaterialTheme.typography.bodySmall)
            if (c == null) OutlinedButton({ attempt++ }) { Text(stringResource(Res.string.netdev_check)) }
        }
        if (c == null && failure == null) { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.netscan_loading)) }
        if (c != null) {
            val sc = c.caps(settings.source)
            Text(stringResource(Res.string.netscan_source), style = MaterialTheme.typography.labelMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (s in c.sources) FilterChip(settings.source == s, {
                    val cc = c.caps(s)
                    settings = ScanSettings(s, if (cc != null && settings.color in cc.colors) settings.color else cc?.colors?.firstOrNull() ?: ScanColor.COLOR,
                        if (cc != null && settings.dpi in cc.dpis) settings.dpi else cc?.dpis?.firstOrNull { it == 300 } ?: cc?.dpis?.firstOrNull() ?: 300, settings.paper, settings.duplex && s == ScanSource.FEEDER && c.hasDuplex)
                }, { Text(stringResource(if (s == ScanSource.PLATEN) Res.string.netscan_source_platen else Res.string.netscan_source_feeder)) }, enabled = !scanning)
            }
            Text(stringResource(Res.string.netscan_color), style = MaterialTheme.typography.labelMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (k in (sc?.colors ?: emptyList())) FilterChip(settings.color == k, { settings = ScanSettings(settings.source, k, settings.dpi, settings.paper, settings.duplex) }, {
                    Text(stringResource(when (k) { ScanColor.COLOR -> Res.string.netscan_color_color; ScanColor.GRAY -> Res.string.netscan_color_gray; ScanColor.BLACK_WHITE -> Res.string.netscan_color_bw }))
                }, enabled = !scanning)
            }
            Text(stringResource(Res.string.netscan_dpi), style = MaterialTheme.typography.labelMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (r in (sc?.dpis ?: emptyList()).filter { it <= 600 }) FilterChip(settings.dpi == r, { settings = ScanSettings(settings.source, settings.color, r, settings.paper, settings.duplex) }, { Text(stringResource(Res.string.netscan_dpi_value, r)) }, enabled = !scanning)
            }
            Text(stringResource(Res.string.netscan_paper), style = MaterialTheme.typography.labelMedium)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (p in listOf(ScanPaper.A4, ScanPaper.LETTER, ScanPaper.FULL)) FilterChip(settings.paper == p, { settings = ScanSettings(settings.source, settings.color, settings.dpi, p, settings.duplex) }, {
                    Text(if (p == ScanPaper.FULL) stringResource(Res.string.netscan_paper_full) else p.name)
                }, enabled = !scanning)
            }
            if (settings.source == ScanSource.FEEDER && c.hasDuplex) Row(verticalAlignment = Alignment.CenterVertically) {
                Switch(settings.duplex, { settings = ScanSettings(settings.source, settings.color, settings.dpi, settings.paper, it) }, enabled = !scanning)
                Text(stringResource(Res.string.netscan_duplex), Modifier.padding(start = 8.dp))
            }
            if (scanning) { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.netscan_scanning)) }
            else Button({ startScan() }) { Text(stringResource(if (pages.isEmpty()) Res.string.netscan_start else Res.string.netscan_more)) }
        }
        if (pages.isNotEmpty()) {
            Text(stringResource(Res.string.netscan_pages, pages.size), style = MaterialTheme.typography.titleSmall)
            pages.forEachIndexed { i, p ->
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Box(Modifier.size(width = 72.dp, height = 96.dp)) { p.preview?.let { Image(it, null, Modifier.fillMaxSize(), contentScale = ContentScale.Fit) } }
                    Text(stringResource(Res.string.netscan_page_n, i + 1), Modifier.weight(1f))
                    IconButton({ pages.removeAt(i) }, enabled = !scanning) { Icon(Icons.Rounded.Close, stringResource(Res.string.netscan_remove_page)) }
                }
            }
            if (!scanning) Button({ naming = true }) { Text(stringResource(Res.string.netscan_finish)) }
        }
        if (saving) { LinearProgressIndicator(Modifier.fillMaxWidth()); Text(stringResource(Res.string.netscan_saving)) }
    }
    if (naming) {
        val today = remember { civilDate(env.nowMs()) }
        NameDialog(stringResource(Res.string.netscan_name_title), stringResource(Res.string.netscan_name_default, today), { naming = false }) { typed ->
            naming = false; saving = true
            val name = io.github.enricof64.eri.filesui.scan.ScanNames.fileName(typed, "Scan")
            val pdf = ScanPdf.build(pages.map { PdfJpegPage(it.bytes, it.width, it.height) })
            val staged = env.local.stageBytes(name, pdf)
            saving = false
            if (staged != null) done(staged) else failure = DeviceError.Protocol("could not stage the file")
        }
    }
}

/** `2026-12-28` from epoch milliseconds (UTC); the name of a scan only. */
internal fun civilDate(ms: Long): String {
    val z = ms.floorDiv(86_400_000L) + 719_468
    val era = z.floorDiv(146_097L)
    val doe = z - era * 146_097
    val yoe = (doe - doe / 1_460 + doe / 36_524 - doe / 146_096) / 365
    val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
    val mp = (5 * doy + 2) / 153
    val day = doy - (153 * mp + 2) / 5 + 1
    val month = if (mp < 10) mp + 3 else mp - 9
    val year = yoe + era * 400 + (if (month <= 2) 1 else 0)
    fun two(n: Long) = if (n < 10) "0$n" else "$n"
    return "$year-${two(month)}-${two(day)}"
}
