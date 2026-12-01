// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.places

import android.Manifest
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
import androidx.compose.material.icons.rounded.Place
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.R
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.places.ContextPlace
import io.github.enricof64.eri.shared.places.ContextPrefs
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

private val KIND_IT = linkedMapOf("home" to "Casa", "work" to "Lavoro", "shop" to "Negozio", "other" to "Altro")

/**
 * Profili → «Luoghi e tempi» (SPEC brain-assist §176): the same settings as
 * the web «Impostazioni → ERI proattivo» (same API), plus this phone's switch
 * and the «Sempre» location permission, asked here with its explanation.
 */
@Composable
fun PlacesSettingsCard(activeProfileId: String?, modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val s = remember { PlacesSettings.get(ctx) }
    val rev by s.changes.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    var refresh by remember { mutableIntStateOf(0) }
    LifecycleResumeEffect(Unit) { refresh++; onPauseOrDispose { } }
    var prefs by remember { mutableStateOf<ContextPrefs?>(null) }
    var error by remember { mutableStateOf<String?>(null) }
    var rationale by remember { mutableStateOf(false) }
    var askAlways by remember { mutableStateOf(false) }
    var adding by remember { mutableStateOf(false) }

    suspend fun <T> server(block: suspend (io.github.enricof64.eri.shared.places.PlacesApi) -> T): T? {
        val p = s.profileId?.let { PlacesCore.profile(ctx) } ?: ctx.container.profiles.state.value.active
        val token = p?.let { ctx.container.profiles.token(it.id) } ?: return null
        return try {
            block(io.github.enricof64.eri.shared.places.PlacesApi(p.serverUrl, token, ctx.container.http)).also { error = null }
        } catch (e: BrainApiException) {
            error = e.message
            null
        }
    }

    LaunchedEffect(activeProfileId, refresh) { prefs = server { it.context() } ?: prefs }

    fun turnOn() {
        s.profileId = s.profileId ?: activeProfileId
        s.enabled = true
        scope.launch {
            prefs = server { it.setSwitches(mapOf("place_triggers" to true)) } ?: prefs
            PlacesCore.sync(ctx)
            PlacesCore.ensure(ctx)
        }
    }

    val askBackground = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok || PlacesCore.hasBackground(ctx)) turnOn() else refresh++
    }
    val askFine = rememberLauncherForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) {
        if (PlacesCore.hasFine(ctx)) askAlways = true else refresh++
    }

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Place, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text("Luoghi e tempi", style = MaterialTheme.typography.titleSmall)
                    Text(
                        "Quando partire per gli appuntamenti; la spesa quando entri in un negozio; cosa c'è quando arrivi a casa.",
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
            if (rev < 0) return@Column
            val p = prefs
            if (p == null) {
                Note(error?.let { "Server non raggiungibile: $it" } ?: "Carico…")
                return@Column
            }
            fun set(k: String, v: Any) = scope.launch { prefs = server { it.setSwitches(mapOf(k to v)) } ?: prefs }
            Toggle("Quando partire", "Avviso con il tragitto calcolato dal navigatore del server e «Portami lì»", p.leaveAlerts) { set("leave_alerts", it) }
            if (p.leaveAlerts) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text("Margine: ${p.leaveMarginMin} min", style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
                    OutlinedButton(onClick = { set("leave_margin_min", (p.leaveMarginMin - 5).coerceAtLeast(0)) }) { Text("−5") }
                    Spacer(Modifier.width(Space.sm))
                    OutlinedButton(onClick = { set("leave_margin_min", (p.leaveMarginMin + 5).coerceAtMost(60)) }) { Text("+5") }
                }
                if (!p.routerConfigured) Note("Il navigatore locale non è configurato sul server: niente tragitti.")
            }
            Toggle("Controlla i miei luoghi", "Su questo telefono, a bassissimo consumo. Al server va solo «entrato/uscito», mai la posizione",
                s.enabled && p.placeTriggers) { on ->
                if (on) {
                    if (PlacesCore.hasFine(ctx) && PlacesCore.hasBackground(ctx)) turnOn() else rationale = true
                } else {
                    s.enabled = false
                    PlacesCore.ensure(ctx)
                    set("place_triggers", false)
                }
            }
            if (s.enabled && p.placeTriggers) {
                val perms = remember(refresh) { PlacesCore.hasFine(ctx) && PlacesCore.hasBackground(ctx) }
                if (!perms) Status("Serve la posizione «Consenti sempre»", "Concedi" to { rationale = true })
                Toggle("Spesa nei negozi", "Entrando in un negozio segnato: la lista della spesa", p.shopReminders) { set("shop_reminders", it) }
                Toggle("Arrivo a casa", "Pacchi in consegna, chi sta tornando, cose da fare a casa (solo se c'è qualcosa)", p.homeSummary) { set("home_summary", it) }
                Toggle("Avvisa chi è a casa", "Uscendo dal lavoro, chi è a casa vede che stai tornando", p.announceReturn) { set("announce_return", it) }
                Note("Oggi: ${s.sentToday} ingressi/uscite inviati · ${s.fences.fences.size} luoghi controllati" +
                    (s.lastError?.let { " · $it" } ?: ""))
            }
            Text("I tuoi luoghi", style = MaterialTheme.typography.bodyMedium)
            if (!p.homeConfigured) Note("Casa non è impostata: è il punto di partenza quando il telefono non dice dove sei.")
            p.places.forEach { pl ->
                Status("${KIND_IT[pl.kind] ?: pl.kind}: ${pl.name}" + (pl.address.takeIf { it.isNotBlank() }?.let { " — $it" } ?: ""),
                    "Togli" to { scope.launch { prefs = server { it.savePlaces(p.places - pl) } ?: prefs; PlacesCore.syncSoon(ctx) } })
            }
            OutlinedButton(onClick = { adding = true }) { Text("Aggiungi un luogo") }
            error?.let { Note(it) }
        }
    }

    if (rationale) {
        AlertDialog(
            onDismissRequest = { rationale = false },
            title = { Text("Posizione per i tuoi luoghi") },
            text = {
                Text(
                    "Per accorgersi che entri in un negozio o arrivi a casa, l'app usa la posizione anche quando non è aperta: " +
                        "soprattutto quella che il telefono ha già per altre app, più una lettura a basso consumo ogni 10 minuti " +
                        "solo se ti stai muovendo. Niente GPS continuo, niente servizi Google.\n\n" +
                        "La posizione resta sul telefono: al tuo server arriva solo «entrato/uscito da Casa». " +
                        "Nella prossima schermata scegli «Consenti sempre».",
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    rationale = false
                    if (PlacesCore.hasFine(ctx)) askAlways = true
                    else askFine.launch(arrayOf(Manifest.permission.ACCESS_FINE_LOCATION, Manifest.permission.ACCESS_COARSE_LOCATION))
                }) { Text("Continua") }
            },
            dismissButton = { TextButton(onClick = { rationale = false }) { Text("Non ora") } },
        )
    }

    if (askAlways) {
        AlertDialog(
            onDismissRequest = { askAlways = false },
            title = { Text(stringResource(Res.string.places_always_title)) },
            text = { Text(stringResource(Res.string.places_always_body, stringResource(R.string.app_name))) },
            confirmButton = {
                TextButton(onClick = {
                    askAlways = false
                    askBackground.launch(Manifest.permission.ACCESS_BACKGROUND_LOCATION)
                }) { Text("Apri") }
            },
            dismissButton = { TextButton(onClick = { askAlways = false }) { Text("Non ora") } },
        )
    }

    if (adding) {
        var name by remember { mutableStateOf("") }
        var address by remember { mutableStateOf("") }
        var kind by remember { mutableStateOf("shop") }
        AlertDialog(
            onDismissRequest = { adding = false },
            title = { Text("Nuovo luogo") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    OutlinedTextField(name, { name = it.take(60) }, label = { Text("Nome") }, singleLine = true)
                    OutlinedTextField(address, { address = it.take(200) }, label = { Text("Indirizzo") }, singleLine = true)
                    Row(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                        KIND_IT.forEach { (k, label) -> FilterChip(kind == k, { kind = k }, label = { Text(label) }) }
                    }
                }
            },
            confirmButton = {
                TextButton(enabled = name.isNotBlank() && address.isNotBlank(), onClick = {
                    adding = false
                    val cur = prefs?.places.orEmpty()
                    scope.launch {
                        prefs = server { it.savePlaces(cur + ContextPlace(name = name.trim(), kind = kind, address = address.trim())) } ?: prefs
                        PlacesCore.syncSoon(ctx)
                    }
                }) { Text("Salva") }
            },
            dismissButton = { TextButton(onClick = { adding = false }) { Text("Annulla") } },
        )
    }
}

@Composable
private fun Toggle(title: String, subtitle: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.bodyMedium)
            Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Switch(checked = checked, onCheckedChange = onChange)
    }
}

@Composable
private fun Status(text: String, action: Pair<String, () -> Unit>?) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.weight(1f))
        action?.let { (label, onClick) -> OutlinedButton(onClick = onClick) { Text(label) } }
    }
}

@Composable
private fun Note(text: String) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
}
