// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.profile

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.R
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import io.github.enricof64.eri.shared.assist.local.RoutingHelp
import io.github.enricof64.eri.shared.assist.local.Tier
import io.github.enricof64.eri.ui.components.Pill
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/**
 * «Come ragiona ERI»: quando risponde senza ragionamento, quando ragiona e
 * con che parole chiederlo. Tutto il contenuto viene da [RoutingHelp], cioè
 * dalle stesse costanti del router: la guida non può dire cose false.
 */
@Composable
fun RoutingHelpCard(modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Row(Modifier.padding(Space.lg), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Psychology, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
            Spacer(Modifier.width(Space.lg))
            Column(Modifier.weight(1f)) {
                Text("Come ragiona ERI", style = MaterialTheme.typography.titleSmall)
                Text(
                    "Di solito risponde veloce, senza ragionare. Di' «pensaci bene» per farla ragionare.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.width(Space.md))
            OutlinedButton(onClick = { open = true }) { Text("Leggi") }
        }
    }
    if (open) RoutingHelpScreen { open = false }
}

@androidx.compose.runtime.Composable @androidx.compose.runtime.ReadOnlyComposable
private fun tierColor(t: Tier): Color = when (t) {
    Tier.RULES -> BrainTheme.colors.aqua
    Tier.LOCAL_MODEL -> BrainTheme.colors.aqua
    Tier.CLOUD -> BrainTheme.colors.amber
    Tier.CLOUD_THINKING -> BrainTheme.colors.lilac
}

@Composable
private fun RoutingHelpScreen(onDismiss: () -> Unit) {
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
                Row(Modifier.fillMaxWidth().padding(start = Space.xl, end = Space.sm, top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    Text("Come ragiona ERI", style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
                    IconButton(onClick = onDismiss) { Icon(Icons.Rounded.Close, "Chiudi") }
                }
                Column(
                    Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = Space.lg, vertical = Space.md),
                    verticalArrangement = Arrangement.spacedBy(Space.md),
                ) {
                    Body("ERI sceglie da sola il livello più basso che basta. Il ragionamento è il più lento: lo usa solo se glielo chiedi.")

                    Section("I quattro livelli")
                    RoutingHelp.levels.forEach { LevelCard(it) }

                    Section("Come farla ragionare")
                    HelpCard {
                        Body("Basta una di queste parole nella frase, in qualunque punto. Funzionano ovunque: voce, pillola dell'Assist, chat e WhatsApp.")
                        Phrases(RoutingHelp.phrasesEverywhere, BrainTheme.colors.lilac)
                        Spacer(Modifier.height(Space.sm))
                        Body("Solo nella chat scritta (anche in francese e inglese):")
                        Phrases(RoutingHelp.phrasesChatOnly, MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.height(Space.sm))
                        Body("Nella chat c'è anche il tasto «Ragiona» (nell'Assist accanto a «Nuova», in ERI Chat sopra il campo di testo): vale per tutti i messaggi finché resta acceso. In ERI Chat vale anche per gli agenti ed è ricordato per ogni conversazione.")
                        Spacer(Modifier.height(Space.sm))
                        Body("Come lo riconosci: sotto la risposta compare la pillola «L3 ragiona» (nell'Assist «voce in X s · L3»), la firma diventa «ERI · ragionato».")
                    }

                    Section("Non ragiona mai")
                    HelpCard {
                        Body("I comandi del telefono li esegue una regola, senza modello, anche se chiedi di ragionare o il tasto «Ragiona» è acceso:")
                        Phrases(RoutingHelp.neverThinks, BrainTheme.colors.aqua)
                        Spacer(Modifier.height(Space.sm))
                        Body(stringResource(Res.string.routing_help_spells))
                        Spacer(Modifier.height(Space.sm))
                        Body("Luci, termostato e casa passano dal cloud veloce (livello 2): niente ragionamento, a meno che tu non lo chieda.")
                    }

                    Section("Canali e modalità")
                    HelpCard {
                        RoutingHelp.notes.forEachIndexed { i, (title, text) ->
                            if (i > 0) HorizontalDivider(Modifier.padding(vertical = Space.sm), color = MaterialTheme.colorScheme.outlineVariant)
                            Text(title, style = MaterialTheme.typography.titleSmall)
                            Body(text)
                        }
                    }

                    Body("«Ragiona sempre» per la voce non c'è ancora: il server non accetta la scelta del modello nei turni a voce.")
                    Spacer(Modifier.height(Space.lg))
                }
            }
        }
    }
}

@Composable
private fun LevelCard(l: RoutingHelp.Level) {
    HelpCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Pill("L${l.tier.level} ${l.tier.label}", color = tierColor(l.tier))
            Spacer(Modifier.width(Space.sm))
            Text(l.title, style = MaterialTheme.typography.titleSmall, modifier = Modifier.weight(1f))
            Text(l.latency, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.height(Space.xs))
        Text(l.engine, style = MaterialTheme.typography.labelMedium, color = tierColor(l.tier))
        Body(l.whenUsed)
        Spacer(Modifier.height(Space.xs))
        if (l.examplesWithoutServer) {
            Text("Esempi, quando il server non c'è:", style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        l.examples.forEach {
            Text("«$it»", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun HelpCard(content: @Composable () -> Unit) {
    Surface(color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large, modifier = Modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.lg)) { content() }
    }
}

@Composable
private fun Section(text: String) {
    Text(text, style = MaterialTheme.typography.titleMedium, modifier = Modifier.padding(top = Space.sm, start = Space.xs))
}

@Composable
private fun Body(text: String) {
    Text(text, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
}

@Composable
private fun Phrases(items: List<String>, color: Color) {
    FlowRow(
        horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp),
        modifier = Modifier.padding(top = Space.sm),
    ) {
        items.forEach { Pill(it, color = color) }
    }
}
