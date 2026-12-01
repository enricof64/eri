// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

/** One entry of the space switcher (SPEC §56): the apps map their spaces to this. */
data class SpaceOption(val id: String, val name: String, val work: Boolean, val colorHex: String? = null)

/** The tint of a space: its own colour, else the palette's Work (lilac) / Personal (amber). */
@Composable
fun spaceTint(option: SpaceOption?): Color {
    val c = BrainTheme.colors
    val own = option?.colorHex?.let(::parseHexColor)
    return own ?: if (option?.work == true) c.work else c.personal
}

private fun parseHexColor(hex: String): Color? {
    val h = hex.trim().removePrefix("#")
    if (h.length != 6 || !h.all { it.isDigit() || it.lowercaseChar() in 'a'..'f' }) return null
    return Color(0xFF000000 or h.toLong(16))
}

/**
 * «Personale ▾» / «Lavoro ▾» (design §7.1): a pill with the active space's dot,
 * tinted border in a work space, and a menu of the person's spaces. The apps
 * show it only when [io.github.enricof64.eri.shared.spaces.SpaceRules.switcherVisible].
 */
@Composable
fun SpaceSwitcher(
    options: List<SpaceOption>,
    activeId: String?,
    onSelect: (SpaceOption) -> Unit,
    /** Accessibility label, e.g. «Spazio: Lavoro». */
    description: String,
    modifier: Modifier = Modifier,
) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val active = options.firstOrNull { it.id == activeId } ?: options.firstOrNull { !it.work }
    val tint = spaceTint(active)
    val work = active?.work == true
    Box(modifier) {
        Row(
            Modifier.height(30.dp).clip(CircleShape)
                .background(if (work) tint.copy(alpha = 0.16f) else Color.Transparent)
                .border(1.dp, if (work) tint else c.line2, CircleShape)
                .clickable(role = Role.Button) { open = true }
                .semantics { contentDescription = description }
                .padding(start = 10.dp, end = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            DataDot(tint, size = 8.dp)
            Text(active?.name.orEmpty(), style = BrainType.label, color = c.t1, maxLines = 1)
            Icon(Icons.Rounded.ExpandMore, null, tint = c.t2, modifier = Modifier.size(16.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { o ->
                DropdownMenuItem(
                    text = { Text(o.name, style = BrainType.body) },
                    leadingIcon = { DataDot(spaceTint(o), size = 10.dp) },
                    trailingIcon = if (o.id == active?.id) { { Icon(Icons.Rounded.Check, null, tint = c.t1) } } else null,
                    onClick = { open = false; if (o.id != active?.id) onSelect(o) },
                )
            }
        }
    }
}
