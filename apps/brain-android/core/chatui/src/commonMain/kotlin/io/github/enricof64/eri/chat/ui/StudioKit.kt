// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

// The small pieces of the agent screens (glyph, icon button, page bar, loading, colours), moved from :app-chat so the Agent
// Studio and the editor (StudioUi.kt, AgentsUi.kt) are shared Compose: same package, so :app-chat uses them unchanged.

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.automirrored.rounded.TrendingUp
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.CalendarMonth
import androidx.compose.material.icons.rounded.Favorite
import androidx.compose.material.icons.rounded.Movie
import androidx.compose.material.icons.rounded.Restaurant
import androidx.compose.material.icons.rounded.SmartToy
import androidx.compose.material.icons.rounded.Style
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.agents.AgentDot
import io.github.enricof64.eri.chat.agents.AgentKind
import io.github.enricof64.eri.chat.agents.AgentLook
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_back
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.components.OrbStyle
import io.github.enricof64.eri.ui.theme.BrainPalette
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

fun agentIcon(kind: AgentKind): ImageVector = when (kind) {
    AgentKind.ERI -> Icons.Rounded.AutoAwesome
    AgentKind.AGENDA -> Icons.Rounded.CalendarMonth
    AgentKind.CHEF -> Icons.Rounded.Restaurant
    AgentKind.FINANCE -> Icons.AutoMirrored.Rounded.TrendingUp
    AgentKind.HEALTH -> Icons.Rounded.Favorite
    AgentKind.MEDIA -> Icons.Rounded.Movie
    AgentKind.TAROT -> Icons.Rounded.Style
    AgentKind.CUSTOM -> Icons.Rounded.SmartToy
}

fun BrainPalette.dot(d: AgentDot): Color = when (d) {
    AgentDot.AMBER -> amber
    AgentDot.AQUA -> aqua
    AgentDot.LILAC -> lilac
    AgentDot.ROSE -> rose
    AgentDot.T2 -> t2
}

/**
 * An agent's glyph: the orb for the assistant ([agent] null), else an s2 tile
 * (radius ≈ size/3) with its Material icon and, for the family's agents, a
 * colour dot bottom-right ringed with [ring] (the surface underneath).
 */
@Composable
fun AgentGlyph(
    agent: ChatAgent?,
    modifier: Modifier = Modifier,
    size: Dp = 40.dp,
    orbMode: OrbMode = OrbMode.IDLE,
    ring: Color = BrainTheme.colors.s1,
) {
    val c = BrainTheme.colors
    val kind = AgentLook.kind(agent)
    if (kind == AgentKind.ERI) {
        EriOrb(modifier, size = size, mode = orbMode, style = OrbStyle(core = 0.6f, halo = false))
        return
    }
    Box(modifier.size(size)) {
        Box(
            Modifier.size(size).clip(RoundedCornerShape(size * 0.325f)).background(c.s2),
            contentAlignment = Alignment.Center,
        ) {
            // the web shows the agent's own emoji: so does the app (the Material icon is the ripiego)
            val emoji = agent?.emoji?.trim()?.takeIf { it.isNotEmpty() }
            if (emoji != null) Text(emoji, fontSize = (size.value * 0.5f).sp, maxLines = 1)
            else Icon(agentIcon(kind), null, tint = c.t1, modifier = Modifier.size(size * 0.52f))
        }
        AgentLook.dot(kind)?.let { d ->
            val dot = (size * 0.25f).coerceAtLeast(8.dp)
            Box(
                Modifier.align(Alignment.BottomEnd).offset(2.dp, 2.dp).size(dot).clip(CircleShape)
                    .background(ring).padding(2.dp).clip(CircleShape).background(c.dot(d)),
            )
        }
    }
}


/** A round icon button of the chat (top bar 44, composer 36): transparent, t1 icon; [outline] adds the `line2` ring. */
@Composable
fun ChatIconButton(
    icon: ImageVector,
    description: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    size: Dp = 44.dp,
    iconSize: Dp = 22.dp,
    outline: Boolean = false,
    enabled: Boolean = true,
    tint: Color = BrainTheme.colors.t1,
) {
    val c = BrainTheme.colors
    Box(
        modifier.size(size).clip(CircleShape)
            .then(if (outline) Modifier.border(1.dp, c.line2, CircleShape) else Modifier)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { contentDescription = description },
        contentAlignment = Alignment.Center,
    ) { Icon(icon, null, tint = if (enabled) tint else c.t3.copy(alpha = 0.6f), modifier = Modifier.size(iconSize)) }
}


/**
 * Top of a page of the drawer (redesign v1): a 52 dp row with ← and the
 * page's action, then the large title (30/600) and a line of [subtitle] (t2).
 * [large] false = a compact bar with the title in the row (a Code session).
 */
@Composable
fun PageTopBar(
    title: String,
    onBack: () -> Unit,
    subtitle: String? = null,
    large: Boolean = true,
    action: (@Composable () -> Unit)? = null,
) {
    val c = io.github.enricof64.eri.ui.theme.BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        Row(Modifier.fillMaxWidth().height(52.dp).padding(horizontal = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            ChatIconButton(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.chat_back), onBack)
            if (large) Spacer(Modifier.weight(1f))
            else Text(title, style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle.copy(fontSize = BrainFontSize.s16), color = c.t1, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f).padding(start = Space.xs))
            action?.invoke()
        }
        if (large) Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 2.dp, bottom = 16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(title, style = io.github.enricof64.eri.ui.theme.BrainType.screenTitle, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
            subtitle?.let { Text(it, style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5, lineHeight = 19.6.sp), color = c.t2) }
        }
    }
}


/** The agent's glyph (redesign v1): Material icon on s2 + its colour dot (the family's agents), neutral for the user's own. */
@Composable
fun AgentTile(a: ChatAgent, size: androidx.compose.ui.unit.Dp = 40.dp) {
    AgentGlyph(a, size = size)
}

fun parseColor(hex: String?): Color? {
    val h = hex?.trim()?.removePrefix("#") ?: return null
    if (h.length != 6) return null
    return h.toLongOrNull(16)?.let { Color(0xFF000000 or it) }
}


@Composable
fun Loading() {
    Box(Modifier.fillMaxWidth().padding(Space.lg), contentAlignment = Alignment.Center) {
        CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp, color = BrainTheme.colors.t2)
    }
}

