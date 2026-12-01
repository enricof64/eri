// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.components.reducedMotion
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.messaggi.resources.*
import org.jetbrains.compose.resources.stringResource

/**
 * The frame of every card that comes from ERI in this app (SPEC §706): a soft tint made of the orb's own colours
 * (aqua, lilac, amber from [BrainTheme]) over the surface, a thin border in the same gradient, and a header with the
 * small orb and the word «ERI», so a suggestion is told apart from the ordinary white cards of the screen at a
 * glance. Text keeps the normal ink (`t1`/`t2`) on a tint of at most ~14 %: contrast stays at the level of the plain
 * surface in light and dark. [trailing] sits at the end of the header (the close button of the cards that have one).
 * Nothing animates unless [animateOrb] is set AND the system has not asked for reduced motion.
 */
@Composable
internal fun EriCard(
    modifier: Modifier = Modifier,
    animateOrb: Boolean = false,
    trailing: (@Composable RowScope.() -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    val cd = stringResource(Res.string.eri_suggestion_cd)
    val tint = Brush.linearGradient(listOf(c.aqua.copy(alpha = 0.10f), c.lilac.copy(alpha = 0.13f), c.amber.copy(alpha = 0.09f)))
    val edge = Brush.linearGradient(listOf(c.aqua.copy(alpha = 0.55f), c.lilac.copy(alpha = 0.55f), c.amber.copy(alpha = 0.45f)))
    Column(
        modifier.fillMaxWidth().clip(shape).background(c.s1).background(tint).border(1.dp, edge, shape)
            .semantics { contentDescription = cd }
            .padding(horizontal = 14.dp, vertical = 10.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            EriOrb(size = 22.dp, style = OrbStyle.Avatar, animate = animateOrb && !reducedMotion())
            Text(
                stringResource(Res.string.eri_card_label), style = BrainType.meta.copy(fontWeight = FontWeight.SemiBold, letterSpacing = 0.8.sp),
                color = c.t2, modifier = Modifier.weight(1f),
            )
            trailing?.invoke(this)
        }
        content()
    }
}

/** The main action of an ERI card: a filled tonal button (lilac tint, normal ink), the secondary one stays a text button. */
@Composable
internal fun EriCardPrimaryButton(label: String, enabled: Boolean = true, onClick: () -> Unit) {
    val c = BrainTheme.colors
    FilledTonalButton(
        onClick = onClick, enabled = enabled,
        colors = ButtonDefaults.filledTonalButtonColors(containerColor = c.lilac.copy(alpha = 0.24f), contentColor = c.t1),
        contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 16.dp, vertical = 6.dp),
    ) { Text(label) }
}

@androidx.compose.runtime.Composable
private fun EriCardPreviewContent() {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().background(c.bg).padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        EriCard {
            Text("Sovrapposto con Cena da Marco, 19:30-21:00 (domani alle 20:00).", style = BrainType.body, color = c.t1)
            Text("“Ci vediamo domani alle 20?”", style = BrainType.meta, color = c.t3)
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                EriCardPrimaryButton("Aggiungi all'agenda") {}
                androidx.compose.material3.TextButton(onClick = {}) { Text("Ignora") }
            }
        }
        EriCard(animateOrb = false) { Text("Due chat aspettano una tua risposta.", style = BrainType.bodySmall, color = c.t1) }
    }
}

@androidx.compose.ui.tooling.preview.Preview(name = "Card ERI — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@androidx.compose.runtime.Composable
private fun EriCardDarkPreview() { BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.DARK) { EriCardPreviewContent() } }

@androidx.compose.ui.tooling.preview.Preview(name = "Card ERI — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@androidx.compose.runtime.Composable
private fun EriCardLightPreview() { BrainTheme(io.github.enricof64.eri.ui.theme.ThemeMode.LIGHT) { EriCardPreviewContent() } }
