// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.LinkOff
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.R
import io.github.enricof64.eri.shared.model.BridgeStatus
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.messaggi.resources.*

/** Only a CONFIRMED `disconnected` raises the alarm: `null` (not fetched yet / no ERI profile /
 * network error / secondary profile) and `unknown` (bridge not configured, unreachable or
 * reconnecting) show nothing. A false alarm would train the owner to ignore the one banner that
 * matters (the SMS stopped arriving for days in November 2026 and nobody noticed). */
fun isBridgeDisconnected(status: BridgeStatus?): Boolean = status?.status == "disconnected"

/**
 * Non-dismissable banner shown under the Lista header (and a row in Settings) for as long as the
 * Google Messages bridge is unpaired: the only way to make it go away is to fix the link.
 */
@Composable
fun BridgeBanner(onRelink: () -> Unit, modifier: Modifier = Modifier, text: String = stringResource(Res.string.bridge_banner_text)) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.banner)
    Column(
        modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.rose, shape).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.Top) {
            Icon(Icons.Rounded.LinkOff, null, tint = c.rose, modifier = Modifier.size(20.dp))
            Text(
                text, color = c.t1,
                style = BrainType.body.copy(fontWeight = FontWeight.Medium),
            )
        }
        BrainButton(stringResource(Res.string.bridge_relink), onRelink)
    }
}

/**
 * What "Ricollega" does until the in-app flow ships: say plainly how to re-link, instead of a
 * button that does nothing.
 */
@Composable
fun BridgeRelinkInfoDialog(onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close_cd)) } },
        title = { Text(stringResource(Res.string.bridge_relink)) },
        text = { Text(stringResource(Res.string.bridge_relink_not_yet)) },
    )
}

@Preview(name = "Ponte scollegato — dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun BridgeBannerDarkPreview() {
    BrainTheme(ThemeMode.DARK) { BridgeBanner(onRelink = {}, modifier = Modifier.padding(16.dp)) }
}

@Preview(name = "Ponte scollegato — light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun BridgeBannerLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { BridgeBanner(onRelink = {}, modifier = Modifier.padding(16.dp)) }
}
