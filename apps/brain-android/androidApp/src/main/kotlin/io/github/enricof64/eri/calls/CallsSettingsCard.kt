// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.calls

import android.Manifest
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.theme.BrainTheme
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.DocumentsContract
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.net.toUri
import androidx.compose.material.icons.rounded.Info
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.BuildConfig
import io.github.enricof64.eri.container
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

private val PHONE_PERMS = arrayOf(Manifest.permission.READ_PHONE_STATE, Manifest.permission.READ_CALL_LOG)

fun Context.hasPhonePerms(): Boolean = PHONE_PERMS.all { ContextCompat.checkSelfPermission(this, it) == PackageManager.PERMISSION_GRANTED }

/** La cartella di ShizuCallRecorder come punto di partenza del selettore. */
private val INITIAL_TREE: Uri = DocumentsContract.buildDocumentUri("com.android.externalstorage.documents", "primary:CallRecording")

private enum class Pending { CARD, IMPORT }

/**
 * Profili → «Chiamate» (P7): scheda chiamante, import delle registrazioni,
 * solo Wi-Fi, rubrica sincronizzata. Ogni permesso si chiede qui, al momento
 * di accendere la funzione, dopo una riga di spiegazione.
 */
@Composable
fun CallsSettingsCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val s = remember { CallSettings.get(ctx) }
    val rev by s.changes.collectAsStateWithLifecycle()
    val profiles by ctx.container.profiles.state.collectAsStateWithLifecycle()
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    val scope = rememberCoroutineScope()
    var rationale by remember { mutableStateOf<Pending?>(null) }
    var legal by remember { mutableStateOf(false) }
    var askOverlay by remember { mutableStateOf(false) }
    var syncing by remember { mutableStateOf(false) }
    // ERI Phone è il dialer predefinito: scheda e import sono già suoi (CallHandoff).
    // Letto a ogni ricomposizione dopo un resume (refresh), non in cima: può cambiare
    // mentre le impostazioni restano aperte (l'utente va a cambiare dialer e torna).
    val eriTelefonoHandles = remember(refresh) { CallHandoff.eriTelefonoHandlesCalls(ctx) }

    fun bindProfile() { if (s.profileId == null) s.profileId = profiles.active?.id }

    val pickFolder = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri ->
        if (uri != null) {
            runCatching { ctx.contentResolver.takePersistableUriPermission(uri, Intent.FLAG_GRANT_READ_URI_PERMISSION) }
            s.treeUri = uri.toString()
            s.importEnabled = true
            bindProfile()
            CallsWork.ensure(ctx)
            CallsWork.scanSoon(ctx)
        }
    }

    fun enable(p: Pending) {
        when (p) {
            Pending.CARD -> {
                s.cardEnabled = true; bindProfile(); CallsWork.ensure(ctx)
                if (CallsCore.indexStale(ctx)) scope.launch { CallsCore.syncIndex(ctx) }
                if (!Settings.canDrawOverlays(ctx)) askOverlay = true
            }
            Pending.IMPORT -> if (!s.legalAck) legal = true
                else if (s.treeUri == null) pickFolder.launch(INITIAL_TREE)
                else { s.importEnabled = true; bindProfile(); CallsWork.ensure(ctx); CallsWork.scanSoon(ctx) }
        }
    }

    var afterPerms by remember { mutableStateOf<Pending?>(null) }
    val askPerms = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { res ->
        val p = afterPerms ?: return@rememberLauncherForActivityResult
        afterPerms = null
        // READ_PHONE_STATE è indispensabile (senza, nessun broadcast); il registro chiamate no.
        if (res[Manifest.permission.READ_PHONE_STATE] == true || ctx.hasPhonePerms()) enable(p) else refresh++
    }

    fun request(p: Pending) {
        if (ctx.hasPhonePerms()) enable(p) else rationale = p
    }

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Call, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.calls_set_title), style = MaterialTheme.typography.titleSmall)
                    Text(
                        stringResource(R.string.calls_set_subtitle),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            // ricomposizione a ogni modifica delle impostazioni (le proprietà leggono le prefs)
            if (rev < 0) return@Column
            if (eriTelefonoHandles) {
                Surface(
                    shape = MaterialTheme.shapes.large,
                    color = MaterialTheme.colorScheme.secondaryContainer,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column {
                        Row(Modifier.padding(Space.md), verticalAlignment = Alignment.CenterVertically) {
                            Icon(Icons.Rounded.Info, null, tint = MaterialTheme.colorScheme.onSecondaryContainer, modifier = Modifier.size(24.dp))
                            Spacer(Modifier.width(Space.md))
                            Column(Modifier.weight(1f)) {
                                Text(
                                    stringResource(R.string.calls_set_phone_handles_title), style = MaterialTheme.typography.bodyMedium,
                                    color = MaterialTheme.colorScheme.onSecondaryContainer,
                                )
                                Text(
                                    stringResource(R.string.calls_set_phone_handles_body),
                                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSecondaryContainer,
                                )
                            }
                        }
                        EriTelefonoLink.intent(ctx, BuildConfig.PHONE_PACKAGE)?.let { intent ->
                            Row(Modifier.padding(start = Space.md, end = Space.md, bottom = Space.md), horizontalArrangement = Arrangement.End) {
                                TextButton(onClick = { ctx.startActivity(intent) }) { Text(stringResource(R.string.calls_set_open_phone)) }
                            }
                        }
                    }
                }
            }
            Toggle(
                stringResource(R.string.calls_set_card_title), stringResource(R.string.calls_set_card_sub), s.cardEnabled,
                enabled = !eriTelefonoHandles,
            ) { on ->
                if (on) request(Pending.CARD) else { s.cardEnabled = false; CallerCard.hide(ctx); CallsWork.ensure(ctx) }
            }
            if (s.cardEnabled) {
                // Mentre ERI Phone è il dialer predefinito la scheda non si mostra mai
                // (CallHandoff): il permesso overlay e la notifica di ripiego non c'entrano.
                if (!eriTelefonoHandles) {
                    val overlay = remember(refresh) { Settings.canDrawOverlays(ctx) }
                    Status(
                        if (overlay) stringResource(R.string.calls_set_overlay_yes)
                        else stringResource(R.string.calls_set_overlay_no),
                        if (overlay) null else (stringResource(R.string.calls_set_allow) to { askOverlay = true }),
                    )
                }
                // I permessi del telefono servono anche all'import: non gated su eriTelefonoHandles.
                val perms = remember(refresh) { ctx.hasPhonePerms() }
                if (!perms) Status(stringResource(R.string.calls_set_perms_missing), stringResource(R.string.calls_set_grant) to { rationale = Pending.CARD })
            }
            // NON gated su eriTelefonoHandles: ShizuCallRecorder (quello di cui importa questo
            // toggle) registra per conto suo, a prescindere da quale app sia il dialer predefinito.
            Toggle(stringResource(R.string.calls_set_import_title), stringResource(R.string.calls_set_import_sub), s.importEnabled) { on ->
                if (on) request(Pending.IMPORT) else { s.importEnabled = false; CallsWork.ensure(ctx) }
            }
            if (s.importEnabled || s.treeUri != null) {
                val chosenLabel = stringResource(R.string.calls_set_folder_chosen)
                val folder = s.treeUri?.let { Uri.decode(it).substringAfterLast(':').ifBlank { chosenLabel } } ?: stringResource(R.string.calls_set_folder_none)
                Status(stringResource(R.string.calls_set_folder, folder), stringResource(R.string.calls_set_change) to { pickFolder.launch(INITIAL_TREE) })
                Toggle(stringResource(R.string.calls_set_wifi_title), stringResource(R.string.calls_set_wifi_sub), s.wifiOnly) { s.wifiOnly = it }
                s.lastScanResult?.let { Status(it, null) }
            }
            if (s.cardEnabled || s.importEnabled) {
                val synced = s.indexSyncedAt.takeIf { it > 0 }?.let { SimpleDateFormat("d MMM HH:mm" /* i18n-ok: date pattern */, androidx.compose.ui.text.intl.Locale.current.platformLocale).format(Date(it)) }
                Status(
                    (if (synced != null) stringResource(R.string.calls_set_book_synced, s.indexSize, synced) else stringResource(R.string.calls_set_book_never)) +
                        (s.indexError?.let { " · $it" } ?: ""),
                    (if (syncing) "…" else stringResource(R.string.calls_set_sync)) to {
                        if (!syncing) { syncing = true; scope.launch { CallsCore.syncIndex(ctx); syncing = false } }
                    },
                )
                // Same rule as CallsCore.profile: the bound one, or the sole profile if never bound.
                val bound = if (s.profileId != null) profiles.profiles.firstOrNull { it.id == s.profileId }
                else profiles.profiles.singleOrNull()
                if (bound != null) Status(stringResource(R.string.calls_set_profile, bound.name), null)
                else Status(stringResource(R.string.calls_set_no_profile), null)
            }
        }
    }

    rationale?.let { p ->
        AlertDialog(
            onDismissRequest = { rationale = null },
            title = { Text(stringResource(R.string.calls_set_state_title)) },
            text = {
                Text(stringResource(R.string.calls_set_state_body))
            },
            confirmButton = {
                TextButton(onClick = {
                    rationale = null
                    afterPerms = p
                    val extra = if (Build.VERSION.SDK_INT >= 33) arrayOf(Manifest.permission.POST_NOTIFICATIONS) else emptyArray()
                    askPerms.launch(PHONE_PERMS + extra)
                }) { Text(stringResource(R.string.calls_set_continue)) }
            },
            dismissButton = { TextButton(onClick = { rationale = null }) { Text(stringResource(R.string.calls_set_not_now)) } },
        )
    }

    if (askOverlay) {
        AlertDialog(
            onDismissRequest = { askOverlay = false },
            title = { Text(stringResource(R.string.calls_set_overlay_title)) },
            text = { Text(stringResource(R.string.calls_set_overlay_body)) },
            confirmButton = {
                TextButton(onClick = {
                    askOverlay = false
                    runCatching {
                        ctx.startActivity(Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, "package:${ctx.packageName}".toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                    }
                }) { Text(stringResource(R.string.calls_set_open_settings)) }
            },
            dismissButton = { TextButton(onClick = { askOverlay = false }) { Text(stringResource(R.string.calls_set_use_notification)) } },
        )
    }

    if (legal) {
        AlertDialog(
            onDismissRequest = { legal = false },
            title = { Text(stringResource(R.string.calls_set_legal_title)) },
            text = {
                Text(stringResource(R.string.calls_set_legal_body))
            },
            confirmButton = {
                TextButton(onClick = {
                    legal = false
                    s.legalAck = true
                    enable(Pending.IMPORT)
                }) { Text(stringResource(R.string.calls_set_understood)) }
            },
            dismissButton = { TextButton(onClick = { legal = false }) { Text(stringResource(R.string.calls_set_cancel)) } },
        )
    }
}

@Composable
private fun Toggle(title: String, subtitle: String, checked: Boolean, enabled: Boolean = true, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium, color = if (enabled) Color.Unspecified else MaterialTheme.colorScheme.onSurfaceVariant)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked = checked, onCheckedChange = onChange, enabled = enabled)
    }
}

@Composable
private fun Status(text: String, action: Pair<String, () -> Unit>?) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
        action?.let { (label, onClick) -> OutlinedButton(onClick = onClick) { Text(label) } }
    }
}
