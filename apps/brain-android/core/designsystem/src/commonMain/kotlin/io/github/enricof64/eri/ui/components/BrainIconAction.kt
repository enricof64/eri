// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Icon
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.TouchTarget

/**
 * A glyph-only action with a guaranteed 48 dp hit box ([TouchTarget.min]).
 *
 * The glyph stays small ([iconSize]); only the touch area is large. [contentDescription] is a
 * required, non-null parameter on purpose: an icon with no name is unusable with a screen reader,
 * so there is no way to call this without one. The icon itself is decorative (its description is
 * merged into the button's semantics, so it is read once).
 */
@Composable
fun BrainIconAction(
    icon: ImageVector,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    iconSize: Dp = 20.dp,
    tint: Color = BrainTheme.colors.t2,
    enabled: Boolean = true,
) {
    Box(
        modifier
            .size(TouchTarget.min)
            .clip(CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { this.contentDescription = contentDescription },
        contentAlignment = Alignment.Center,
    ) {
        Icon(icon, contentDescription = null, modifier = Modifier.size(iconSize), tint = if (enabled) tint else BrainTheme.colors.t3)
    }
}
