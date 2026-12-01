// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.Restaurant
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.Style
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.TextUnit
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.agents.AgentDot
import io.github.enricof64.eri.chat.agents.AgentKind
import io.github.enricof64.eri.chat.agents.AgentLook
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType

// ERI Chat redesign v1: the pieces of the chat built on core/designsystem
// (agent glyphs, the chat's chips, icon actions). Monochrome; colour only from
// the orb and the agents' data dots.

/** The Material icon of an agent kind (the old emojis are gone from the UI). */
/**
 * The chat's pill chip (composer tools, suggestions, reply choices): outline
 * `line2` + t1 text; [selected] = filled t1 with bg text. [enabled] false
 * (a locked choice) fades it.
 */
@Composable
fun ChatChip(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    icon: ImageVector? = null,
    height: Dp = 36.dp,
    fontSize: TextUnit = 13.sp,
    enabled: Boolean = true,
    description: String? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val bg by animateColorAsState(if (selected) c.t1 else Color.Transparent, tween(200), label = "chatChipBg")
    val fg = when {
        selected -> c.bg
        enabled -> c.t1
        else -> c.t3
    }
    Row(
        modifier.height(height).clip(CircleShape).background(bg)
            .border(1.dp, if (selected) c.t1 else c.line2, CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics {
                this.selected = selected
                if (description != null) contentDescription = description
            }
            .padding(start = if (icon != null) 10.dp else 14.dp, end = if (trailing != null) 8.dp else if (icon != null) 12.dp else 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) Icon(icon, null, tint = fg, modifier = Modifier.size(17.dp))
        Text(label, style = BrainType.label.copy(fontSize = fontSize), color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
        trailing?.invoke()
    }
}

/** The small t3 actions under a message (copy, edit, read aloud, share…): 17–18 dp icons, 6 dp padding. */
@Composable
fun MessageAction(icon: ImageVector, label: String, onClick: () -> Unit, iconSize: Dp = 18.dp) {
    val c = BrainTheme.colors
    Box(
        Modifier.size(iconSize + 18.dp).clip(CircleShape).clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = c.t3, modifier = Modifier.size(iconSize)) }
}
