// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

// Small pieces of the ERI Code screens that the settings-like pages share (radio row, section label, error box).

/** The 20 dp radio of the redesign: 1.5 dp ring (t1 picked, t3 not), 10 dp t1 dot. */
@Composable
fun Radio(selected: Boolean) {
    val c = BrainTheme.colors
    Box(Modifier.size(20.dp).clip(CircleShape).border(1.5.dp, if (selected) c.t1 else c.t3, CircleShape), contentAlignment = Alignment.Center) {
        if (selected) Box(Modifier.size(10.dp).clip(CircleShape).background(c.t1))
    }
}

@Composable
fun Section(title: String) {
    io.github.enricof64.eri.ui.components.Overline(title, Modifier.padding(start = 4.dp, top = 18.dp, bottom = 6.dp))
}

@Composable
fun ChoiceRow(selected: Boolean, title: String, detail: String, mono: Boolean = false, enabled: Boolean = true,
                      paid: Boolean = false, loc: io.github.enricof64.eri.shared.history.ModelLocation? = null, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium)
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onClick)
            .padding(vertical = Space.xs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Box(Modifier.size(40.dp), contentAlignment = Alignment.Center) { Radio(selected) }
        Spacer(Modifier.width(Space.xs))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(title, style = if (mono) io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s14, lineHeight = 18.sp) else io.github.enricof64.eri.ui.theme.BrainType.body,
                    color = if (enabled) MaterialTheme.colorScheme.onSurface else MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.weight(1f, fill = false))
                if (loc != null) {
                    // a model row: where it runs, as the coloured tag of the pickers (SPEC §197)
                    Spacer(Modifier.width(Space.sm))
                    ModelTag(loc)
                } else if (paid) {
                    Spacer(Modifier.width(Space.sm))
                    PaidBadge()
                }
            }
            if (detail.isNotBlank()) Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
fun ErrorBox(text: String) {
    Text(text, style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall, color = BrainTheme.colors.rose,
        modifier = Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.field)).background(BrainTheme.colors.s2).padding(14.dp))
}
