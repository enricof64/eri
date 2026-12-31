// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.profile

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
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.LifecycleResumeEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.assist.voice.hasMicPermission
import io.github.enricof64.eri.assist.voice.offline.PackStatus
import io.github.enricof64.eri.assist.voice.offline.VoiceSelfTest
import io.github.enricof64.eri.assist.voice.offline.WakeStopReason
import io.github.enricof64.eri.assist.voice.offline.WakeWordConfig
import io.github.enricof64.eri.assist.voice.offline.WakeWordLiveness
import io.github.enricof64.eri.assist.voice.offline.WakeWordStatus
import io.github.enricof64.eri.shared.profile.assistantName
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.assist.voice.offline.WakeWordService
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.assist.voice.offline.VoiceLang
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePack
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePacks
import io.github.enricof64.eri.shared.assist.voice.offline.VoicePreference
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.launch

private fun mb(bytes: Long) = "${(bytes + 524_288) / 1_048_576} MB"

/**
 * P4b «Voce offline» nel foglio dei profili (SPEC §4.C): modalità
 * (automatica / privata), lingua, pacchetti da scaricare con dimensioni e
 * spazio libero, solo Wi-Fi, parola di attivazione, e le prove (voce, trascrizione).
 */
@Composable
fun OfflineVoiceCard(modifier: Modifier = Modifier) {
    val ctx = LocalContext.current
    val voice = ctx.container.offlineVoice
    val settings by voice.settings.collectAsStateWithLifecycle()
    val packs by voice.packs.collectAsStateWithLifecycle()
    val wake by WakeWordStatus.state.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    var refresh by remember { mutableIntStateOf(0) }
    var testResult by remember { mutableStateOf<String?>(null) }
    var testing by remember { mutableStateOf(false) }
    LifecycleResumeEffect(Unit) { voice.refresh(); WakeWordStatus.restore(ctx); refresh++; onPauseOrDispose { } }
    val free = remember(refresh, packs) { voice.freeBytes() }
    val installed = VoicePacks.ALL.filter { packs[it.id] == PackStatus.Installed }

    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.CloudOff, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text("Voce offline", style = MaterialTheme.typography.titleSmall)
                    val langs = VoiceLang.entries.filter { l -> installed.any { it.kind == VoicePack.Kind.TTS && l in it.langs } }
                    val stt = installed.any { it.kind == VoicePack.Kind.STT }
                    Text(
                        when {
                            !stt -> "Senza rete ERI non ti sente: scarica la trascrizione (una volta, ~490 MB)."
                            langs.isEmpty() -> "Trascrizione pronta; voce di sistema finché non scarichi una voce."
                            else -> "Pronta senza rete: ${langs.joinToString(" · ") { it.code.uppercase() }}. L'audio resta sul telefono."
                        },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }

            Spacer(Modifier.height(Space.md))
            Text("Modalità", style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                FilterChip(
                    selected = settings.preference == VoicePreference.AUTO,
                    onClick = { voice.update { it.copy(preference = VoicePreference.AUTO) } },
                    label = { Text("Automatica") },
                )
                FilterChip(
                    selected = settings.preference == VoicePreference.PRIVATE,
                    onClick = { voice.update { it.copy(preference = VoicePreference.PRIVATE) } },
                    label = { Text("Privata") },
                )
            }
            Text(
                if (settings.preference == VoicePreference.PRIVATE) {
                    "Tutto sul telefono anche con la rete: niente ERI Brain, risposte solo locali."
                } else {
                    "Server quando c'è; senza rete o con rete lenta passa al telefono e te lo dice."
                },
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            Spacer(Modifier.height(Space.md))
            Text("Lingua della voce", style = MaterialTheme.typography.labelLarge)
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                FilterChip(selected = settings.lang == null, onClick = { voice.update { it.copy(lang = null) } }, label = { Text("Telefono") })
                VoiceLang.entries.forEach { l ->
                    FilterChip(selected = settings.lang == l, onClick = { voice.update { it.copy(lang = l) } }, label = { Text(l.code.uppercase()) })
                }
            }
            Text(
                "Si risponde nella lingua della domanda quando si riconosce; altrimenti in questa.",
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            Spacer(Modifier.height(Space.md))
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("Solo Wi-Fi", style = MaterialTheme.typography.bodyMedium)
                    Text("Spazio libero: ${mb(free)}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
                Switch(checked = settings.wifiOnly, onCheckedChange = { v -> voice.update { it.copy(wifiOnly = v) } })
            }

            VoicePacks.ALL.forEach { p -> PackRow(p, packs[p.id] ?: PackStatus.Missing, onDownload = { android.util.Log.i("BrainVoice", "UI: scarica premuto per ${p.id}"); voice.download(p) }, onCancel = { voice.cancel(p) }, onDelete = { voice.delete(p) }) }

            Spacer(Modifier.height(Space.md))
            val kwsReady = packs[VoicePacks.KWS_WAKE_WORD.id] == PackStatus.Installed
            val wakeWord = voice.wakeWordSpec().label
            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                Column(Modifier.weight(1f)) {
                    Text("“$wakeWord” per chiamare ERI", style = MaterialTheme.typography.bodyMedium)
                    Text(
                        when {
                            !kwsReady -> "Scarica prima il pacchetto della parola di attivazione (18 MB)."
                            !ctx.hasMicPermission() -> "Serve il permesso del microfono (concedilo parlando una volta con ERI)."
                            else -> "Microfono sempre aperto, con notifica fissa; tutto resta sul telefono. Consuma batteria."
                        },
                        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Switch(
                    checked = settings.wakeWord,
                    enabled = kwsReady && ctx.hasMicPermission(),
                    onCheckedChange = { v ->
                        voice.update { it.copy(wakeWord = v) }
                        if (v) {
                            WakeWordService.start(ctx, explicit = true)
                        } else {
                            // The person's own choice: forget any recorded problem and its notification.
                            WakeWordService.stop(ctx)
                            WakeWordStatus.setReason(ctx, WakeStopReason.NONE)
                            WakeWordLiveness.cancelAlert(ctx)
                        }
                    },
                )
            }
            if (settings.wakeWord && !wake.running && wake.reason != WakeStopReason.NONE) {
                // ON but not listening: say why and offer the fix. The setting is never switched off for the person.
                Text(
                    stringResource(WakeWordLiveness.reasonText(wake.reason)),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error,
                )
                if (!wake.reason.needsPrerequisite) {
                    val name = remember(refresh) { runCatching { ctx.container.profiles.assistantName() }.getOrDefault("ERI") }
                    OutlinedButton(onClick = { WakeWordService.start(ctx, explicit = true) }) {
                        Text(
                            if (wake.reason == WakeStopReason.PROBE_GUARD) stringResource(io.github.enricof64.eri.R.string.wake_try_again)
                            else stringResource(io.github.enricof64.eri.R.string.wake_reactivate, name),
                        )
                    }
                }
            }
            if (settings.wakeWord) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(io.github.enricof64.eri.R.string.wake_saver_title), style = MaterialTheme.typography.bodyMedium)
                        Text(
                            stringResource(io.github.enricof64.eri.R.string.wake_saver_text),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(checked = settings.batterySaver, onCheckedChange = { v ->
                        voice.update { it.copy(batterySaver = v) }
                        WakeWordService.start(ctx, explicit = true) // the listener picks the mode up when it restarts
                    })
                }
            }
            if (settings.wakeWord) {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(stringResource(io.github.enricof64.eri.R.string.wake_pocket_title), style = MaterialTheme.typography.bodyMedium)
                        Text(
                            stringResource(io.github.enricof64.eri.R.string.wake_pocket_text),
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    // The running service reads this setting live: no restart needed.
                    Switch(checked = settings.pocketPause, onCheckedChange = { v -> voice.update { it.copy(pocketPause = v) } })
                }
            }
            if (settings.wakeWord) {
                // User-initiated only: nothing is requested until the person taps.
                val ignoring = remember(refresh) { WakeWordLiveness.isIgnoringBatteryOptimizations(ctx) }
                Text(
                    stringResource(if (ignoring) io.github.enricof64.eri.R.string.wake_battery_done else io.github.enricof64.eri.R.string.wake_battery_text),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (!ignoring) {
                    OutlinedButton(onClick = {
                        runCatching { ctx.startActivity(WakeWordLiveness.batteryOptimizationIntent(ctx)) }
                            .onFailure {
                                runCatching { ctx.startActivity(android.content.Intent(android.provider.Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)) }
                            }
                    }) { Text(stringResource(io.github.enricof64.eri.R.string.wake_battery_button)) }
                }
            }
            if (!WakeWordConfig.fixedByBuild) {
                Spacer(Modifier.height(Space.sm))
                Text("Parola di attivazione", style = MaterialTheme.typography.labelLarge)
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    VoicePacks.WAKE_WORDS.forEach { w ->
                        FilterChip(
                            selected = settings.wakePhrase == w.id,
                            onClick = {
                                if (settings.wakePhrase != w.id) {
                                    voice.update { it.copy(wakePhrase = w.id) }
                                    // il servizio ricostruisce lo spotter al frame dopo; ripartire aggiorna la notifica
                                    if (settings.wakeWord) WakeWordService.start(ctx)
                                }
                            },
                            label = { Text(w.label) },
                        )
                    }
                }
                Text(
                    androidx.compose.ui.res.stringResource(io.github.enricof64.eri.R.string.wake_builtin_note, WakeWordConfig.spec(settings.wakePhrase).label),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(Modifier.height(Space.sm))
                CustomWakeWordSection(kwsReady = kwsReady, wakeServiceOn = settings.wakeWord)
            }

            Spacer(Modifier.height(Space.md))
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                OutlinedButton(enabled = !testing, onClick = {
                    testing = true
                    scope.launch {
                        testResult = runCatching { VoiceSelfTest.speak(voice, voice.voiceLang()) }.getOrElse { "Errore: ${it.message}" }
                        testing = false
                    }
                }) { Text("Prova la voce") }
                if (VoiceSelfTest.testWav(ctx) != null) {
                    OutlinedButton(enabled = !testing, onClick = {
                        testing = true
                        testResult = "Trascrivo…"
                        scope.launch {
                            testResult = runCatching { VoiceSelfTest.transcribe(ctx, voice) }.getOrElse { "Errore: ${it.message}" }
                            testing = false
                        }
                    }) { Text("Prova la trascrizione") }
                }
            }
            testResult?.let { Text(it, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(top = Space.sm)) }
        }
    }
}

@Composable
private fun PackRow(p: VoicePack, status: PackStatus, onDownload: () -> Unit, onCancel: () -> Unit, onDelete: () -> Unit) {
    Column(Modifier.fillMaxWidth().padding(top = Space.md)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(p.title, style = MaterialTheme.typography.bodyMedium)
                Text(
                    "${mb(p.archiveBytes)} da scaricare, ${mb(p.installedBytes)} installato · ${p.license}",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.width(Space.sm))
            when (status) {
                PackStatus.Installed -> TextButton(onClick = onDelete) { Text("Elimina") }
                is PackStatus.Downloading, is PackStatus.Waiting, PackStatus.Verifying, is PackStatus.Extracting -> TextButton(onClick = onCancel) { Text("Pausa") }
                else -> OutlinedButton(onClick = onDownload) { Text(if (status is PackStatus.Failed) "Riprova" else "Scarica") }
            }
        }
        when (status) {
            is PackStatus.Downloading -> {
                LinearProgressIndicator(progress = { status.fraction }, modifier = Modifier.fillMaxWidth().padding(top = Space.xs))
                Text("${mb(status.doneBytes)} di ${mb(p.archiveBytes)} · continua anche fuori dall'app (notifica)", style = MaterialTheme.typography.bodySmall)
            }
            is PackStatus.Waiting -> {
                LinearProgressIndicator(progress = { status.fraction }, modifier = Modifier.fillMaxWidth().padding(top = Space.xs))
                Text("${mb(status.doneBytes)} di ${mb(p.archiveBytes)} · ${status.message}", style = MaterialTheme.typography.bodySmall)
            }
            PackStatus.Verifying -> Text("Verifico l'impronta SHA-256…", style = MaterialTheme.typography.bodySmall)
            is PackStatus.Extracting -> {
                LinearProgressIndicator(progress = { (status.bytes.toFloat() / p.installedBytes).coerceIn(0f, 1f) }, modifier = Modifier.fillMaxWidth().padding(top = Space.xs))
                Text("Scompatto… ${mb(status.bytes)}", style = MaterialTheme.typography.bodySmall)
            }
            is PackStatus.Failed -> Text("Errore: ${status.message}", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
            else -> Unit
        }
    }
}
