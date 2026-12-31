// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.MessaggiContainer
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.ui.components.BrainSwitch
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.layout.fillMaxWidth
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Settings: «Show WhatsApp statuses» (off by default): the WhatsApp Status room is hidden and silent unless on. */
@Composable
fun StatusSettingsCard(app: MessaggiContainer) {
    var enabled by remember { mutableStateOf(app.statusPrefs.showWhatsAppStatus) }
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(
        Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
            Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                Text(stringResource(Res.string.show_wa_status_title), style = BrainType.body, color = c.t1)
                Text(stringResource(Res.string.show_wa_status_hint), style = BrainType.meta, color = c.t3)
            }
            BrainSwitch(enabled, { enabled = it; app.statusPrefs.showWhatsAppStatus = it })
        }
    }
}
