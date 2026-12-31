// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Settings: «Colori delle chat» (SPEC §411) — a list of presets with a live preview of the one picked. */
@Composable
fun ChatColorsSettingsCard(app: MessaggiContainer) {
    ChatColorsCard(selected = app.chatColorPrefs.preset, onSelect = { app.chatColorPrefs.preset = it })
}

@Composable
internal fun ChatColorsCard(selected: ChatColorPreset, onSelect: (ChatColorPreset) -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(
        Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Text(stringResource(Res.string.chat_colors_title), style = BrainType.body, color = c.t1)
        Text(stringResource(Res.string.chat_colors_hint), style = BrainType.meta, color = c.t3)
        ChatColorsPreview(selected)
        for (preset in ChatColorPresets.all) {
            Row(
                Modifier.fillMaxWidth().selectable(selected = preset.id == selected.id, role = Role.RadioButton, onClick = { onSelect(preset) }),
                verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                RadioButton(selected = preset.id == selected.id, onClick = null, modifier = Modifier.padding(vertical = 12.dp))
                Text(stringResource(preset.nameRes), style = BrainType.body, color = c.t1, modifier = Modifier.weight(1f))
                // The tones of the preset, as small dots.
                val tones = if (preset.tones.isEmpty()) listOf(null) else preset.tones.take(6)
                for (tone in tones) {
                    Box(Modifier.size(14.dp).clip(CircleShape).background(tone?.bg(c.isDark) ?: c.t1).border(1.dp, c.line, CircleShape))
                }
            }
        }
    }
}

/** Two sample bubbles in the chosen preset: one incoming, one outgoing (first tone for the per-chat preset). */
@Composable
private fun ChatColorsPreview(preset: ChatColorPreset) {
    val c = BrainTheme.colors
    val tone = preset.tones.firstOrNull()
    Column(Modifier.fillMaxWidth().padding(vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            stringResource(Res.string.chat_colors_preview_in), style = BrainType.bodySmall, color = c.t1,
            modifier = Modifier.clip(RoundedCornerShape(Radii.banner, Radii.banner, Radii.banner, Radii.bubbleTail)).background(c.s2).padding(horizontal = 12.dp, vertical = 8.dp),
        )
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            Text(
                stringResource(Res.string.chat_colors_preview_out), style = BrainType.bodySmall, color = tone?.fg(c.isDark) ?: c.bg,
                modifier = Modifier.clip(RoundedCornerShape(Radii.banner, Radii.banner, Radii.bubbleTail, Radii.banner)).background(tone?.bg(c.isDark) ?: c.t1).padding(horizontal = 12.dp, vertical = 8.dp),
            )
        }
    }
}

@Preview(name = "Chat colors — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun ChatColorsCardLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ChatColorsCard(ChatColorPresets.PASTEL, {}) }
}

@Preview(name = "Chat colors — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun ChatColorsCardDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ChatColorsCard(ChatColorPresets.LEAF, {}) }
}
