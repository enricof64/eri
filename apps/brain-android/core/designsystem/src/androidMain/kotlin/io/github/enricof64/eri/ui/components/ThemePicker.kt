// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Contrast
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.ThemeMode
import io.github.enricof64.eri.ui.theme.ThemeSettings

/**
 * Settings card «Tema»: system / light / dark ([ThemeSettings], per app).
 * [options] are the labels of [ThemeMode.SYSTEM], LIGHT, DARK.
 */
@Composable
fun BrainThemePicker(
    modifier: Modifier = Modifier,
    title: String = "Tema",
    subtitle: String = "Chiaro, scuro o come il telefono.",
    options: List<String> = listOf("Sistema", "Chiaro", "Scuro"),
) {
    val ctx = LocalContext.current
    val mode by ThemeSettings.mode(ctx).collectAsStateWithLifecycle()
    val current = mode ?: ThemeMode.SYSTEM
    Surface(color = MaterialTheme.colorScheme.surfaceContainer, shape = MaterialTheme.shapes.large, modifier = modifier.fillMaxWidth()) {
        Column(Modifier.padding(Space.lg)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Contrast, null, tint = BrainTheme.colors.t2, modifier = Modifier.size(28.dp))
                Spacer(Modifier.width(Space.lg))
                Column(Modifier.weight(1f)) {
                    Text(title, style = MaterialTheme.typography.titleSmall)
                    Text(subtitle, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            Spacer(Modifier.height(Space.md))
            BrainSegmented(options, current.ordinal, onSelect = { ThemeSettings.set(ctx, ThemeMode.entries[it]) })
        }
    }
}
