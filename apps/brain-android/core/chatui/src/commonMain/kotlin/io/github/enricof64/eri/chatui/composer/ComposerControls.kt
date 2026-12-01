// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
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
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_busy
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_failed
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_nothing
import io.github.enricof64.eri.chatui.resources.chat_ctx_err_read_only
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.StringResource

internal fun condenseFailureText(f: CondenseFailure): StringResource = when (f) {
    CondenseFailure.NOTHING -> Res.string.chat_ctx_err_nothing
    CondenseFailure.BUSY -> Res.string.chat_ctx_err_busy
    CondenseFailure.READ_ONLY -> Res.string.chat_ctx_err_read_only
    CondenseFailure.FAILED -> Res.string.chat_ctx_err_failed
}

/** A pill like the Android composer's chips: filled when on, outlined otherwise. */
@Composable
internal fun Chip(
    label: String,
    selected: Boolean,
    onClick: () -> Unit,
    description: String,
    modifier: Modifier = Modifier,
    enabled: Boolean = true,
    icon: ImageVector? = null,
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    val fg = when { selected -> c.bg; enabled -> c.t1; else -> c.t3 }
    Row(
        modifier.height(34.dp).clip(CircleShape).background(if (selected) c.t1 else Color.Transparent)
            .border(BorderStroke(1.dp, if (selected) c.t1 else c.line2), CircleShape)
            .clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .semantics { this.selected = selected; contentDescription = description }
            .padding(start = if (icon != null) 10.dp else 14.dp, end = if (trailing != null) 8.dp else 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(5.dp),
    ) {
        if (icon != null) Icon(icon, null, tint = fg, modifier = Modifier.size(17.dp))
        Text(label, style = BrainType.label.copy(fontSize = 12.5.sp), color = fg, maxLines = 1, overflow = TextOverflow.Ellipsis)
        trailing?.invoke()
    }
}

/** The model's own name without a trailing « - local» / « - API» (the coloured tag says it). */
internal fun plainModelName(m: CodeModelInfo): String =
    m.label.ifBlank { m.id }.replace(Regex("""\s[-–·]\s*(locale|local|api|telefono|phone|server)$""", RegexOption.IGNORE_CASE), "")
