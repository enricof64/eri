// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.messaggi.resources.*
import io.github.enricof64.eri.shared.model.BridgeInfo
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.stringResource

/**
 * «Linked accounts» in Settings (SPEC §721): one row per bridge the server lets the app link (Instagram today) with its state
 * (linked / expired / not linked), the account's own name when the bridge knows it, and the one action that makes sense:
 * link, link again, unlink (after a confirmation). Nothing is shown when the server offers no such bridge.
 */
@Composable
fun LinkedAccountsCard(bridges: BridgesUi, modifier: Modifier = Modifier) {
    val items = bridges.manageable
    if (items.isEmpty()) return
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.banner)
    var confirm by remember { mutableStateOf<BridgeInfo?>(null) }
    Column(
        modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        Text(stringResource(Res.string.bridges_accounts_title), style = BrainType.meta, color = c.t3)
        items.forEach { b ->
            val expired = isBridgeExpired(b)
            val linked = b.status == "connected" || expired
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Icon(Icons.Rounded.PhotoCamera, null, tint = c.t2, modifier = Modifier.size(20.dp))
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text(b.name.ifBlank { b.id }, style = BrainType.cardTitle.copy(fontWeight = FontWeight.Medium), color = c.t1)
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            DataDot(if (expired) c.rose else if (b.status == "connected") c.aqua else c.t3)
                            Text(
                                bridgeStatusLine(b), style = BrainType.meta, color = c.t3, maxLines = 2, overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                    if (b.status != "connected") {
                        BrainButton(stringResource(if (linked) Res.string.bridge_relogin else Res.string.bridge_connect), { bridges.onLogin(b.id) })
                    }
                    if (linked && b.canLogout) BrainButton(stringResource(Res.string.bridge_logout), { confirm = b }, filled = false)
                }
            }
        }
    }
    confirm?.let { b ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(stringResource(Res.string.bridge_logout_title)) },
            text = { Text(stringResource(Res.string.bridge_logout_text)) },
            confirmButton = { TextButton(onClick = { confirm = null; bridges.onLogout(b.id) }) { Text(stringResource(Res.string.bridge_logout)) } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

@Composable
private fun bridgeStatusLine(b: BridgeInfo): String {
    val state = stringResource(
        when (b.status) {
            "connected" -> Res.string.bridge_status_connected
            "expired" -> Res.string.bridge_status_expired
            "not_linked" -> Res.string.bridge_status_not_linked
            else -> Res.string.bridge_status_unknown
        },
    )
    return if (b.account.isNotBlank() && b.status != "not_linked") "$state · ${b.account}" else state
}
