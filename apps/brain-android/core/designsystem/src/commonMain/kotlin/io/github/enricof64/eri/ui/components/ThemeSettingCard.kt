// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Contrast
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.LocalThemeController
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.ThemeMode

/**
 * The shared theme row of the settings screens (Files, Mail, Finance, Message): System / Light / Dark.
 * It reads and writes the one setting through [LocalThemeController]; where the host provides none it draws nothing.
 * [options] are the labels of [ThemeMode.SYSTEM], LIGHT, DARK (the app passes its localized strings).
 */
@Composable
fun BrainThemeSettingCard(title: String, subtitle: String, options: List<String>, modifier: Modifier = Modifier) {
    val controller = LocalThemeController.current ?: return
    val c = BrainTheme.colors
    BrainCard(modifier) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.lg)) {
            Icon(Icons.Rounded.Contrast, null, tint = c.t2, modifier = Modifier.size(28.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = BrainType.cardTitle, color = c.t1)
                Text(subtitle, style = BrainType.bodySmall, color = c.t2)
            }
        }
        Spacer(Modifier.height(Space.md))
        BrainSegmented(options, controller.mode.ordinal, { controller.onChange(ThemeMode.entries[it]) })
    }
}
