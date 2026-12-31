// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.RadioButton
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.messaggi.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import org.jetbrains.compose.resources.stringResource

/** Settings: «App for map links» — ask every time (default) or always one app; picking «Ask every time» resets the choice. */
@Composable
fun MapsAppSettingsCard() {
    val context = LocalContext.current
    val prefs = remember(context) { MapsAppPrefs(context) }
    var saved by remember { mutableStateOf(prefs.chosenPackage?.takeIf { isPackageInstalled(context, it) }) }
    androidx.compose.runtime.LaunchedEffect(Unit) { if (saved == null && prefs.chosenPackage != null) prefs.chosenPackage = null } // chosen app uninstalled -> back to asking
    var picking by remember { mutableStateOf(false) }
    val askLabel = stringResource(Res.string.maps_app_ask)
    val currentLabel = saved?.let { pkg -> runCatching { context.packageManager.getApplicationInfo(pkg, 0).loadLabel(context.packageManager).toString() }.getOrNull() } ?: askLabel
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(
        Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp).fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)
            .clickable { picking = true }.padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(stringResource(Res.string.maps_app_title), style = BrainType.body, color = c.t1)
        Text(currentLabel, style = BrainType.body, color = c.t2)
        Text(stringResource(Res.string.maps_app_hint), style = BrainType.meta, color = c.t3)
    }
    if (picking) {
        val candidates = remember { mapsSettingsCandidates(context) }
        AlertDialog(
            onDismissRequest = { picking = false },
            title = { Text(stringResource(Res.string.maps_app_title)) },
            text = {
                Column {
                    @Composable
                    fun option(pkg: String?, label: String, icon: MapsCandidate?) {
                        Row(
                            Modifier.fillMaxWidth().selectable(selected = saved == pkg, role = Role.RadioButton, onClick = {
                                prefs.chosenPackage = pkg; saved = pkg; picking = false
                            }).padding(vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            RadioButton(selected = saved == pkg, onClick = null)
                            if (icon != null) MapsAppIcon(icon)
                            Text(label, modifier = Modifier.weight(1f))
                        }
                    }
                    option(null, askLabel, null)
                    for (cand in candidates) option(cand.packageName, cand.label, cand)
                    if (candidates.isEmpty()) Text(stringResource(Res.string.maps_app_none_found), style = BrainType.meta, color = c.t3)
                }
            },
            confirmButton = {},
            dismissButton = { TextButton({ picking = false }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}
