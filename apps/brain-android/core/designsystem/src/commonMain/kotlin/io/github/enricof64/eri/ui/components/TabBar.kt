// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii

/**
 * A plain bottom bar of equal slots (no centre orb), in the same glass look as [BrainNavBar]: 1 px top line, active slot t1 with the
 * filled icon, inactive t3. Every slot is at least 48 dp high and the label scale is capped like the other bar ([navLabelFontScale]).
 * [bottomInset] is the system navigation bar height the host adds below.
 */
@Composable
fun BrainTabBar(
    slots: List<NavSlot>,
    selected: Int,
    onSelect: (Int) -> Unit,
    modifier: Modifier = Modifier,
    bottomInset: androidx.compose.ui.unit.Dp = 0.dp,
) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxWidth().background(c.glass)) {
        HorizontalDivider(thickness = 1.dp, color = c.line)
        Row(Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            slots.forEachIndexed { i, s -> TabBarItem(s, i == selected, Modifier.weight(1f)) { onSelect(i) } }
        }
        androidx.compose.foundation.layout.Spacer(Modifier.size(bottomInset))
    }
}

@Composable
private fun TabBarItem(s: NavSlot, selected: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val fg = if (selected) c.t1 else c.t3
    Column(
        modifier.heightIn(min = 48.dp).clip(RoundedCornerShape(Radii.tile)).clickable(role = Role.Tab, onClick = onClick)
            .semantics { this.selected = selected }.padding(vertical = 6.dp),
        horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Icon(if (selected) s.selectedIcon else s.icon, null, tint = fg, modifier = Modifier.size(24.dp))
        val d = LocalDensity.current
        CompositionLocalProvider(LocalDensity provides Density(d.density, navLabelFontScale(d.fontScale))) {
            Text(s.label, style = BrainType.navLabel, color = fg, maxLines = 1, softWrap = false)
        }
    }
}
