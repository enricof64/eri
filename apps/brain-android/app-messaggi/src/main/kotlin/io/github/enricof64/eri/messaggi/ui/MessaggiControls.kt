// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.ui

import android.view.HapticFeedbackConstants
import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ArrowUpward
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalView
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.tooling.preview.Preview
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.ThemeMode

/**
 * The pill chip of this app (chat-list account filters, composer «Invia con»): the same look as the shared
 * `BrainChip` (inactive = outline `line2` + `t2`, active = filled `t1` + `bg` text, animated) plus what the
 * shared one cannot carry — an optional [leading] badge and a mono unread [count]. The visible pill is
 * 32 dp ([compact]: 28 dp) but the touch target is at least 48 dp ([minimumInteractiveComponentSize], the
 * same mechanism Material's own chips use), with a haptic tick on selection. The shared `BrainChip` is left
 * untouched on purpose: ERI Chat/Brain and the iOS parity shots depend on its exact size.
 */
@Composable
internal fun MessaggiChip(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    count: Int = 0,
    compact: Boolean = false,
    leading: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val bg by animateColorAsState(if (selected) c.t1 else Color.Transparent, tween(180), label = "messaggiChipBg")
    val fg = if (selected) c.bg else c.t2
    val view = LocalView.current
    Box(modifier.minimumInteractiveComponentSize(), contentAlignment = Alignment.Center) {
        Row(
            Modifier.height(if (compact) 28.dp else 32.dp).clip(CircleShape).background(bg)
                .border(1.dp, if (selected) c.t1 else c.line2, CircleShape)
                .clickable(role = Role.Checkbox) {
                    view.performHapticFeedback(HapticFeedbackConstants.CONTEXT_CLICK)
                    onClick()
                }
                .semantics { this.selected = selected }
                .padding(horizontal = if (compact) 9.dp else 11.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            leading?.invoke()
            Text(label, style = BrainType.label, color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (count > 0) Text(if (count > 99) "99+" else count.toString(), style = BrainType.mono.copy(fontSize = 11.sp), color = fg)
        }
    }
}

/**
 * The round primary action of the composer (send / record): 48 dp, filled `t1`, and a visibly dimmed fill
 * when [enabled] is false (before, a disabled send button looked exactly like an enabled one).
 */
@Composable
internal fun ComposerCircleButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    content: @Composable () -> Unit,
) {
    val c = BrainTheme.colors
    IconButton(
        onClick = onClick, enabled = enabled,
        modifier = modifier.size(48.dp).clip(CircleShape).background(if (enabled) c.t1 else c.t1.copy(alpha = 0.28f)),
        content = content,
    )
}

@Composable
private fun ControlsPreview() {
    val c = BrainTheme.colors
    Column(Modifier.background(c.bg).padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            MessaggiChip("Non lette", selected = true, onClick = {}, count = 3)
            MessaggiChip("WA FR", selected = false, onClick = {}, count = 12)
            MessaggiChip("SMS/RCS", selected = false, onClick = {})
        }
        Row(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text("INVIA CON", color = c.t3, style = BrainType.meta)
            MessaggiChip("WhatsApp", selected = true, onClick = {}, compact = true)
            MessaggiChip("SMS", selected = false, onClick = {}, compact = true)
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            ComposerCircleButton(onClick = {}) { Icon(Icons.Rounded.ArrowUpward, contentDescription = null, tint = c.bg) }
            ComposerCircleButton(onClick = {}, enabled = false) { Icon(Icons.Rounded.ArrowUpward, contentDescription = null, tint = c.bg) }
        }
    }
}

@Preview(name = "Controls - dark", showBackground = true, backgroundColor = 0xFF0C0D0F)
@Composable
private fun ControlsDarkPreview() {
    BrainTheme(ThemeMode.DARK) { ControlsPreview() }
}

@Preview(name = "Controls - light", showBackground = true, backgroundColor = 0xFFF7F7F5)
@Composable
private fun ControlsLightPreview() {
    BrainTheme(ThemeMode.LIGHT) { ControlsPreview() }
}
