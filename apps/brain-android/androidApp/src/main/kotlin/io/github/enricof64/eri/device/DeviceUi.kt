// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.device

import android.content.Context
import io.github.enricof64.eri.R
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.ui.theme.BrainTheme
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
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material3.AssistChip
import androidx.compose.material3.AssistChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.location.LocationSharePrefs
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
import io.github.enricof64.eri.shared.assist.ExecutedAction
import io.github.enricof64.eri.shared.device.ConfirmEdits
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.assist.device.PlacesStore
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.serialization.json.JsonObject

// Pezzi di UI del Device Agent (P2) riusati dall'overlay dell'Assist e dalla chat:
// corpo della scheda di conferma (con il testo dell'SMS modificabile), chip
// «Consenti …» per un permesso mancante, scheda delle impostazioni.

/**
 * Agganci forniti da chi ospita l'overlay (BrainAssistSession): lì i permessi
 * si chiedono con startAssistantActivity e le modifiche vanno alla sessione
 * voce. Senza fornitore valgono i default (startActivity, nessuna modifica).
 */
class DeviceUiHooks(
    val requestPermission: (DevicePermission) -> Unit,
    val editPendingAction: ((JsonObject) -> Unit)? = null,
)

val LocalDeviceUiHooks = compositionLocalOf<DeviceUiHooks?> { null }

private fun Context.defaultRequest(p: DevicePermission, reopenAssist: Boolean) {
    runCatching { startActivity(DevicePermissions.requestIntent(this, p, reopenAssist)) }
}

/**
 * Il contenuto della scheda di conferma: il testo (già con nome e numero
 * risolti dal telefono) e, per gli strumenti che lo prevedono, il campo da
 * correggere prima di eseguire (oggi il testo dell'SMS).
 */
@Composable
fun ConfirmBody(action: DeviceAction, onEdit: ((JsonObject) -> Unit)? = LocalDeviceUiHooks.current?.editPendingAction) {
    val ctx = LocalContext.current
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    Column {
        Text(
            action.confirmText ?: stringResource(R.string.devui_confirm_default, assistant, action.name),
            style = MaterialTheme.typography.bodyLarge,
        )
        val editable = ConfirmEdits.editableValue(action)
        if (editable != null) {
            Spacer(Modifier.height(Space.sm))
            if (onEdit != null) {
                var text by remember(action.id) { mutableStateOf(editable) }
                OutlinedTextField(
                    value = text,
                    onValueChange = { text = it; onEdit(ConfirmEdits.withEdit(action, it)) },
                    label = { Text(stringResource(R.string.devui_text)) },
                    minLines = 2,
                    modifier = Modifier.fillMaxWidth(),
                )
            } else {
                Text("«$editable»", style = MaterialTheme.typography.bodyMedium)
            }
        }
    }
}

/** Il permesso che manca dopo un'azione fallita, se c'è e se non è stato concesso nel frattempo. */
@Composable
fun missingPermissionOf(action: ExecutedAction?): DevicePermission? {
    val p = action?.takeIf { !it.ok }?.let { DeviceErrors.missingPermission(it.detail) } ?: return null
    val ctx = LocalContext.current
    var granted by remember(p) { mutableStateOf(DevicePermissions.granted(ctx, p)) }
    // Si ricontrolla al ritorno dalla schermata del permesso o dalle impostazioni.
    LifecycleResumeEffect(p) {
        granted = DevicePermissions.granted(ctx, p)
        onPauseOrDispose { }
    }
    return p.takeIf { !granted }
}

/** Chip «Consenti …» sotto la risposta di ERI quando uno strumento non ha il permesso. */
@Composable
fun PermissionChip(permission: DevicePermission, reopenAssist: Boolean = false, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val hooks = LocalDeviceUiHooks.current
    AssistChip(
        onClick = { hooks?.requestPermission?.invoke(permission) ?: ctx.defaultRequest(permission, reopenAssist) },
        label = { Text("Consenti: ${permission.label}") },
        leadingIcon = { Icon(Icons.Rounded.Lock, null, Modifier.size(AssistChipDefaults.IconSize), tint = BrainTheme.colors.t2) },
        modifier = modifier,
    )
}

/** Il chip, se l'azione è fallita per un permesso mancante. */
@Composable
fun PermissionChipFor(action: ExecutedAction?, modifier: Modifier = Modifier) {
    missingPermissionOf(action)?.let { PermissionChip(it, modifier = modifier) }
}

/**
 * Impostazioni di «ERI sul telefono» (nella scheda dei profili): luoghi con
 * nome per `navigate` e i due accessi speciali che non hanno un dialog.
 */
@Composable
fun PhoneToolsSettingsCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val store = remember { PlacesStore(ctx) }
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    var places by remember { mutableStateOf(store.all()) }
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Place, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(stringResource(R.string.devui_title, assistant), style = MaterialTheme.typography.titleSmall)
                    Text(
                        stringResource(R.string.devui_places_sub),
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            Spacer(Modifier.height(Space.md))
            places.forEach { (key, address) ->
                OutlinedTextField(
                    value = address,
                    onValueChange = { v -> places = places + (key to v); store.save(places) },
                    label = { Text(key.replaceFirstChar { it.uppercase() }) },
                    placeholder = { Text(stringResource(R.string.devui_address)) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth().padding(bottom = Space.sm),
                )
            }
            Spacer(Modifier.height(Space.sm))
            LocationShareRow(refresh)
            listOf(DevicePermission.NOTIFICATIONS, DevicePermission.DND).forEach { p ->
                val granted = remember(refresh) { DevicePermissions.granted(ctx, p) }
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.SpaceBetween) {
                    Text(
                        if (granted) stringResource(R.string.devui_active, p.label) else p.label,
                        style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f),
                    )
                    if (!granted) OutlinedButton(onClick = { ctx.defaultRequest(p, reopenAssist = false) }) { Text(stringResource(R.string.devui_enable)) }
                }
            }
        }
    }
}

/**
 * SPEC §40: «Condividi la posizione con ERI quando serve», for the active
 * profile (default on), and the Android permission behind it.
 */
@Composable
private fun LocationShareRow(refresh: Int) {
    val ctx = LocalContext.current
    val prefs = remember { LocationSharePrefs(ctx) }
    val assistant = remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
    val profiles by ctx.container.profiles.state.collectAsStateWithLifecycle()
    val profileId = profiles.active?.id
    var on by remember(profileId) { mutableStateOf(prefs.enabled(profileId)) }
    val granted = remember(refresh) { DevicePermissions.granted(ctx, DevicePermission.LOCATION) }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(R.string.devui_share_title, assistant), style = MaterialTheme.typography.bodyMedium)
            Text(
                when {
                    !on -> stringResource(R.string.devui_share_off)
                    granted -> stringResource(R.string.devui_share_granted, assistant)
                    else -> stringResource(R.string.devui_share_ask)
                },
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Switch(checked = on, onCheckedChange = { v -> on = v; prefs.setEnabled(profileId, v) })
    }
    if (on && !granted) {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            OutlinedButton(onClick = { ctx.defaultRequest(DevicePermission.LOCATION, reopenAssist = false) }) { Text("Consenti") }
        }
    }
    Spacer(Modifier.height(Space.sm))
}
