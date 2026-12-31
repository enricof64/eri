// SPDX-License-Identifier: MPL-2.0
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.profile.assistantSentenceName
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
    val assistant = assistantName()
    var open by remember { mutableStateOf(false) }
    Surface(
        color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large,
        modifier = modifier.fillMaxWidth().padding(horizontal = Space.lg),
    ) {
        Row(Modifier.padding(Space.lg), verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Psychology, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
            Spacer(Modifier.width(Space.lg))
            Column(Modifier.weight(1f)) {
                Text(stringResource(R.string.routing_card_title, assistant), style = MaterialTheme.typography.titleSmall)
                Text(
                    stringResource(R.string.routing_card_sub),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            Spacer(Modifier.width(Space.md))
            OutlinedButton(onClick = { open = true }) { Text(stringResource(R.string.routing_card_read)) }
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
    val assistant = assistantName()
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(color = MaterialTheme.colorScheme.surface, modifier = Modifier.fillMaxSize()) {
            Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()) {
                Row(Modifier.fillMaxWidth().padding(start = Space.xl, end = Space.sm, top = Space.sm), verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(R.string.routing_card_title, assistant), style = MaterialTheme.typography.titleLarge, modifier = Modifier.weight(1f))
                    IconButton(onClick = onDismiss) { Icon(Icons.Rounded.Close, stringResource(R.string.routing_close)) }
                }
                Column(
                    Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = Space.lg, vertical = Space.md),
                    verticalArrangement = Arrangement.spacedBy(Space.md),
                ) {
                    Body(stringResource(R.string.routing_intro, assistant))

                    Section(stringResource(R.string.routing_sec_levels))
                    RoutingHelp.levels.forEach { LevelCard(it) }

                    Section(stringResource(R.string.routing_sec_howto))
                    HelpCard {
                        Body(stringResource(R.string.routing_howto_words))
                        Phrases(RoutingHelp.phrasesEverywhere, BrainTheme.colors.lilac)
                        Spacer(Modifier.height(Space.sm))
                        Body(stringResource(R.string.routing_howto_chat_only))
                        Phrases(RoutingHelp.phrasesChatOnly, MaterialTheme.colorScheme.onSurfaceVariant)
                        Spacer(Modifier.height(Space.sm))
                        Body(stringResource(R.string.routing_howto_button))
                        Spacer(Modifier.height(Space.sm))
                        Body(stringResource(R.string.routing_howto_recognise, assistant))
                    }

                    Section(stringResource(R.string.routing_sec_never))
                    HelpCard {
                        Body(stringResource(R.string.routing_never_phone))
                        Phrases(RoutingHelp.neverThinks, BrainTheme.colors.aqua)
                        Spacer(Modifier.height(Space.sm))
                        Body(stringResource(Res.string.routing_help_spells))
                        Spacer(Modifier.height(Space.sm))
                        Body(stringResource(R.string.routing_never_home))
                    }

                    Section(stringResource(R.string.routing_sec_channels))
                    HelpCard {
                        RoutingHelp.notes.forEachIndexed { i, (title, text) ->
                            if (i > 0) HorizontalDivider(Modifier.padding(vertical = Space.sm), color = MaterialTheme.colorScheme.outlineVariant)
                            Text(title, style = MaterialTheme.typography.titleSmall)
                            Body(text)
                        }
                    }

                    Body(stringResource(R.string.routing_no_voice_always))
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
            Text(stringResource(R.string.routing_examples_offline), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        l.examples.forEach {
            Text("«$it»", style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun assistantName(): String {
    val ctx = LocalContext.current
    return remember { runCatching { ctx.container.profiles.assistantSentenceName() }.getOrDefault("ERI") }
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
