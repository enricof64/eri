// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import io.github.enricof64.eri.files.FilesError
import io.github.enricof64.eri.files.ShareSettingsController
import io.github.enricof64.eri.files.ShareSettingsForm
import io.github.enricof64.eri.files.ShareSettingsView
import io.github.enricof64.eri.filesui.resources.*
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource

/**
 * Public-link settings for the administrator of the server (`GET`/`PATCH /v1/share-links/settings`): default and longest life, size
 * and count limits (empty = no limit), what happens to a file too big to scan, and the virus scan (it can be turned on here, never
 * off). The screen is only reached when the server answered the read; a change takes effect without a restart.
 */
@Composable
internal fun ShareSettingsScreen(env: FilesEnv, onClose: () -> Unit) {
    val scope = rememberCoroutineScope()
    val ctl = remember(env) { ShareSettingsController(env.backend) }
    var view by remember { mutableStateOf<ShareSettingsView?>(null) }
    var loadFailure by remember { mutableStateOf<FilesError?>(null) }
    var reload by remember { mutableStateOf(0) }
    LaunchedEffect(ctl, reload) {
        loadFailure = null
        when (val r = ctl.load()) {
            is ShareSettingsController.Loaded.Ready -> view = r.view
            is ShareSettingsController.Loaded.Failed -> loadFailure = r.error
            ShareSettingsController.Loaded.NotAvailable -> loadFailure = FilesError.Forbidden()
        }
    }
    Dialog(onClose, FullScreen) {
        Surface(Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().screenInsets()) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClose) { Icon(Icons.AutoMirrored.Filled.ArrowBack, stringResource(Res.string.back)) }
                    Text(stringResource(Res.string.linkset_title), style = MaterialTheme.typography.titleMedium, modifier = Modifier.weight(1f).semantics { heading() })
                }
                val v = view
                when {
                    loadFailure != null -> Column(Modifier.fillMaxWidth().padding(24.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        ErrorLine(shareErrorText(loadFailure!!))
                        OutlinedButton({ reload++ }) { Text(stringResource(Res.string.retry)) }
                    }
                    v == null -> LinearProgressIndicator(Modifier.fillMaxWidth())
                    else -> SettingsForm(v, ctl, onSaved = { view = it }, scope = scope)
                }
            }
        }
    }
}

private fun digits(s: String) = s.filter { it.isDigit() }.take(9)

@Composable
private fun androidx.compose.foundation.layout.ColumnScope.SettingsForm(view: ShareSettingsView, ctl: ShareSettingsController, onSaved: (ShareSettingsView) -> Unit, scope: kotlinx.coroutines.CoroutineScope) {
    val e = view.effective
    val ceilingDays = view.ceilings.maxDays.coerceAtLeast(1)
    var maxDays by remember(view) { mutableStateOf(e.maxDays.toFloat()) }
    var defaultDays by remember(view) { mutableStateOf(e.defaultDays.toFloat()) }
    var maxMb by remember(view) { mutableStateOf(e.maxMb.takeIf { it > 0 }?.toString().orEmpty()) }
    var quotaMb by remember(view) { mutableStateOf(e.quotaMb.takeIf { it > 0 }?.toString().orEmpty()) }
    var maxActive by remember(view) { mutableStateOf(e.maxActive.takeIf { it > 0 }?.toString().orEmpty()) }
    var block by remember(view) { mutableStateOf(e.overLimit == "block") }
    var scan by remember(view) { mutableStateOf(e.scan) }
    var busy by remember { mutableStateOf(false) }
    var failure by remember { mutableStateOf<FilesError?>(null) }
    var invalid by remember { mutableStateOf(false) }
    var saved by remember { mutableStateOf(false) }
    val maxN = maxDays.toInt().coerceIn(1, ceilingDays)
    val defN = defaultDays.toInt().coerceIn(1, maxN)
    if (busy) LinearProgressIndicator(Modifier.fillMaxWidth())
    Column(Modifier.fillMaxWidth().weight(1f).verticalScroll(rememberScrollState()).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text(stringResource(Res.string.linkset_note), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        DaysSlider(stringResource(Res.string.linkset_default_days, defN), defN, ceilingDays) { defaultDays = it.toFloat(); saved = false }
        DaysSlider(stringResource(Res.string.linkset_max_days, maxN), maxN, ceilingDays) {
            maxDays = it.toFloat(); if (defaultDays > it) defaultDays = it.toFloat(); saved = false
        }
        NumberField(maxMb, stringResource(Res.string.linkset_max_mb), stringResource(Res.string.linkset_none_hint)) { maxMb = digits(it); saved = false }
        NumberField(quotaMb, stringResource(Res.string.linkset_quota_mb), stringResource(Res.string.linkset_none_hint)) { quotaMb = digits(it); saved = false }
        NumberField(maxActive, stringResource(Res.string.linkset_max_active), stringResource(Res.string.linkset_none_hint)) { maxActive = digits(it); saved = false }
        SwitchRow(stringResource(Res.string.linkset_block), block, true) { block = it; saved = false }
        Text(stringResource(if (block) Res.string.linkset_block_on else Res.string.linkset_block_off), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        // only ever switched on from here: with the scan already on the switch stays on and says why
        SwitchRow(stringResource(Res.string.linkset_scan), scan, !e.scan) { scan = it; saved = false }
        Text(stringResource(if (e.scan) Res.string.linkset_scan_locked else Res.string.linkset_scan_off_hint), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        if (invalid) ErrorLine(stringResource(Res.string.linkset_invalid))
        failure?.let { ErrorLine(shareErrorText(it)) }
        if (saved) Text(stringResource(Res.string.linkset_saved), style = MaterialTheme.typography.labelLarge, modifier = Modifier.semantics { liveRegion = LiveRegionMode.Polite })
        Button({
            val form = ShareSettingsForm(defN.coerceAtMost(maxN), maxN, maxMb.toLongOrNull(), quotaMb.toLongOrNull(), maxActive.toLongOrNull(), if (block) "block" else "allow_unscanned", scan)
            busy = true; failure = null; invalid = false; saved = false
            scope.launch {
                when (val r = ctl.save(view, form)) {
                    is ShareSettingsController.Saved.Done -> { saved = true; onSaved(r.view) }
                    is ShareSettingsController.Saved.Invalid -> invalid = true
                    is ShareSettingsController.Saved.Failed -> failure = r.error
                }
                busy = false
            }
        }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text(stringResource(Res.string.linkset_save)) }
    }
}

@Composable
private fun DaysSlider(label: String, value: Int, ceiling: Int, onChange: (Int) -> Unit) {
    Text(label, style = MaterialTheme.typography.titleSmall)
    if (ceiling > 1) Slider(value.toFloat(), { onChange(it.toInt()) }, valueRange = 1f..ceiling.toFloat(), steps = (ceiling - 2).coerceAtLeast(0),
        modifier = Modifier.semantics { contentDescription = label; stateDescription = value.toString() })
}

@Composable
private fun NumberField(value: String, label: String, hint: String, onChange: (String) -> Unit) {
    OutlinedTextField(value, onChange, singleLine = true, label = { Text(label) }, supportingText = { Text(hint) },
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number), modifier = Modifier.fillMaxWidth())
}

@Composable
private fun SwitchRow(label: String, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().toggleable(checked, enabled = enabled, role = Role.Switch, onValueChange = onChange), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f))
        Switch(checked, null, enabled = enabled)
    }
}
