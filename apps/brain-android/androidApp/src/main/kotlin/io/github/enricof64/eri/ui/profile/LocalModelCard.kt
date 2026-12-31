// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

import android.widget.Toast
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalResources
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.local.LocalModelCatalog
import io.github.enricof64.eri.shared.assist.local.LocalModelOption
import io.github.enricof64.eri.shared.assist.offline.ModelFileState
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

private fun gb(bytes: Long) = "%.1f GB".format(bytes / 1_000_000_000.0)

/**
 * P4 «Locale»: scheda «Modello sul telefono» nel foglio dei profili. Scelta del
 * modello (Gemma 4 E2B/E4B), avviso di licenza PRIMA del download, spazio
 * libero, download con ripresa (solo Wi-Fi di default), verifica SHA-256,
 * cancellazione; interruttori per usarlo e per la modalità privata.
 */
@Composable
fun LocalModelCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val res = LocalResources.current
    val manager = ctx.container.localModels
    val ui by manager.state.collectAsStateWithLifecycle()
    var licenseFor by remember { mutableStateOf<LocalModelOption?>(null) }
    var free by remember { mutableStateOf(0L) }
    LaunchedEffect(ui.downloading, ui.files) { free = manager.freeBytes() }
    LaunchedEffect(Unit) { manager.refresh() }

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Memory, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.lmodel_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        stringResource(R.string.lmodel_sub),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.height(Space.md))
            for (o in LocalModelCatalog.ALL) {
                val st = ui.stateOf(o)
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
                    RadioButton(selected = ui.selectedId == o.file.id, onClick = { manager.select(o.file.id) })
                    Column(Modifier.weight(1f)) {
                        Text("${o.title} · ${gb(o.file.sizeBytes)}", style = MaterialTheme.typography.bodyMedium)
                        Text(o.summary, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                        Text(describe(st), style = MaterialTheme.typography.labelSmall, color = colorOf(st))
                    }
                }
                when (st) {
                    is ModelFileState.Downloading -> LinearProgressIndicator(progress = { st.fraction }, modifier = Modifier.fillMaxWidth().padding(vertical = Space.sm))
                    is ModelFileState.Waiting -> LinearProgressIndicator(progress = { (st.bytes.toDouble() / st.total).toFloat() }, modifier = Modifier.fillMaxWidth().padding(vertical = Space.sm))
                    is ModelFileState.Partial -> LinearProgressIndicator(progress = { (st.bytes.toDouble() / st.total).toFloat() }, modifier = Modifier.fillMaxWidth().padding(vertical = Space.sm))
                    else -> Unit
                }
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(start = 48.dp, bottom = Space.sm)) {
                    val busy = ui.downloading == o.file.id
                    when {
                        busy -> OutlinedButton(onClick = { manager.cancel() }) { Text(stringResource(R.string.lmodel_pause)) }
                        st is ModelFileState.Ready -> {
                            OutlinedButton(onClick = {
                                manager.verify(o) { ok ->
                                    android.os.Handler(android.os.Looper.getMainLooper()).post {
                                        Toast.makeText(ctx, res.getString(if (ok) R.string.lmodel_sha_ok else R.string.lmodel_sha_bad), Toast.LENGTH_SHORT).show()
                                    }
                                }
                            }) { Text(stringResource(R.string.lmodel_verify)) }
                            TextButton(onClick = { manager.delete(o) }) { Text(stringResource(R.string.lmodel_delete)) }
                        }
                        else -> {
                            val label = if (st is ModelFileState.Partial || (st is ModelFileState.Failed && st.resumeFrom > 0)) stringResource(R.string.lmodel_resume) else stringResource(R.string.lmodel_download)
                            OutlinedButton(
                                enabled = ui.downloading == null,
                                onClick = {
                                    android.util.Log.i("BrainLocal", "UI: «$label» premuto per ${o.file.id}")
                                    if (o.file.id in ui.accepted) manager.download(o) else licenseFor = o
                                },
                            ) { Text(label) }
                            if (st is ModelFileState.Partial || st is ModelFileState.Failed) TextButton(onClick = { manager.delete(o) }) { Text(stringResource(R.string.lmodel_delete)) }
                        }
                    }
                }
            }
            Text(
                stringResource(R.string.lmodel_free, gb(free)),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            Spacer(Modifier.height(Space.sm))
            SettingSwitch(stringResource(R.string.lmodel_wifi_only), ui.wifiOnly, manager::setWifiOnly)
            SettingSwitch(stringResource(R.string.lmodel_use), ui.enabled, manager::setEnabled)
            SettingSwitch(
                stringResource(R.string.lmodel_private), ui.privateMode, manager::setPrivateMode,
                enabled = manager.readyPath() != null || ui.privateMode,
            )
            manager.model.backend?.let { b ->
                Text(
                    stringResource(R.string.lmodel_last_use, b, manager.model.lastLoadMs ?: "—", manager.model.lastGenerateMs ?: "—"),
                    style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }

    licenseFor?.let { o ->
        AlertDialog(
            onDismissRequest = { licenseFor = null },
            title = { Text(stringResource(R.string.lmodel_license_title, o.title)) },
            text = {
                Column {
                    Text(LocalModelCatalog.licenseNotice(o))
                    Spacer(Modifier.height(Space.sm))
                    Text(stringResource(R.string.lmodel_source, o.sourceUrl), style = MaterialTheme.typography.bodySmall)
                    Text(stringResource(R.string.lmodel_ram, o.ramHintMb), style = MaterialTheme.typography.bodySmall)
                }
            },
            confirmButton = {
                TextButton(onClick = {
                    android.util.Log.i("BrainLocal", "UI: licenza accettata, scarico ${o.file.id}")
                    // Il download parte nello scope dell'app (DownloadCenter), non in quello del dialogo che si chiude qui.
                    manager.acceptLicense(o.file.id); manager.download(o); licenseFor = null
                }) { Text(stringResource(R.string.lmodel_accept)) }
            },
            dismissButton = { TextButton(onClick = { licenseFor = null }) { Text(stringResource(R.string.lmodel_cancel)) } },
        )
    }
}

@Composable
private fun SettingSwitch(label: String, checked: Boolean, onChange: (Boolean) -> Unit, enabled: Boolean = true) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth()) {
        Text(label, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

@Composable
private fun describe(st: ModelFileState): String = when (st) {
    ModelFileState.Absent -> stringResource(R.string.lmodel_st_absent)
    is ModelFileState.Partial -> stringResource(R.string.lmodel_st_partial, gb(st.bytes), gb(st.total))
    is ModelFileState.Downloading -> stringResource(R.string.lmodel_st_downloading, (st.fraction * 100).toInt(), gb(st.bytes), gb(st.total))
    is ModelFileState.Waiting -> stringResource(R.string.lmodel_st_waiting, gb(st.bytes), gb(st.total), st.message)
    ModelFileState.Verifying -> stringResource(R.string.lmodel_st_verifying)
    is ModelFileState.Ready -> stringResource(R.string.lmodel_st_ready)
    is ModelFileState.Failed -> stringResource(R.string.lmodel_st_failed, st.message)
}

@Composable
private fun colorOf(st: ModelFileState) = when (st) {
    is ModelFileState.Ready -> BrainTheme.colors.aqua
    is ModelFileState.Failed -> BrainTheme.colors.rose
    else -> MaterialTheme.colorScheme.onSurfaceVariant
}
