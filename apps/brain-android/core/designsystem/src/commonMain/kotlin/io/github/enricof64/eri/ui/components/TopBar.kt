// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.Text
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Dur
import io.github.enricof64.eri.ui.theme.Space

/**
 * Marks a title or a section overline as a heading, so TalkBack's heading navigation can jump between them.
 * [BrainTopBar] already applies it to its title; use this on section titles inside a screen.
 */
fun Modifier.asHeading(): Modifier = semantics { heading() }

/** Title style of a pushed screen (thread, settings, detail): Geist 600 20/26. Root screens keep [BrainType.screenTitle]. */
val BrainTopBarTitle: TextStyle = BrainType.screenTitle.copy(fontSize = 20.sp, lineHeight = 26.sp, letterSpacing = (-0.3).sp, fontWeight = FontWeight.SemiBold)

/**
 * The one back control: an arrow icon button (never a text button) with a minimum 48 dp target. [label] is the spoken
 * description ("Back"), passed in because this module carries no string resources.
 */
@Composable
fun BrainBackButton(onClick: () -> Unit, label: String, modifier: Modifier = Modifier) {
    IconButton(onClick = onClick, modifier = modifier) { Icon(Icons.AutoMirrored.Rounded.ArrowBack, label, tint = BrainTheme.colors.t1) }
}

/**
 * Frame of every top bar: an optional Back arrow, the [center] slot (weighted) and the [actions] (at most two icons plus an overflow
 * by convention). At least 64 dp high. Use [BrainTopBar] when the middle is a plain title; use this when it is a field (search).
 */
@Composable
fun BrainTopBarFrame(
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    backLabel: String = "",
    actions: @Composable RowScope.() -> Unit = {},
    center: @Composable RowScope.() -> Unit,
) {
    Row(
        modifier.fillMaxWidth().heightIn(min = 64.dp).padding(start = Space.xs, end = Space.xs),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (onBack != null) BrainBackButton(onBack, backLabel)
        center()
        actions()
    }
}

/**
 * The shared top bar. A pushed screen passes [onBack] and gets the arrow plus a [BrainTopBarTitle] heading; a root screen leaves
 * [onBack] null (and may put its drawer or avatar in [leading] / [actions]) and gets the larger screen title. The title is a heading
 * for TalkBack; [subtitle] is the optional second line (meta style).
 */
@Composable
fun BrainTopBar(
    title: String,
    modifier: Modifier = Modifier,
    onBack: (() -> Unit)? = null,
    backLabel: String = "",
    subtitle: String? = null,
    leading: (@Composable () -> Unit)? = null,
    collapsed: Boolean = false,
    actions: @Composable RowScope.() -> Unit = {},
) {
    val c = BrainTheme.colors
    // a root screen whose list has scrolled under the bar: the big title shrinks to the pushed-screen size and a hairline fades in
    val line by animateFloatAsState(if (collapsed) 1f else 0f, tween(BrainMotion.ms(Dur.FAST, rememberReduceMotion())), label = "topBarLine")
    val lineColor = c.line
    val bar = modifier.drawBehind { if (line > 0f) drawLine(lineColor.copy(alpha = line), Offset(0f, size.height - 0.5f), Offset(size.width, size.height - 0.5f), strokeWidth = 1f) }
    BrainTopBarFrame(bar, onBack, backLabel, actions) {
        leading?.invoke()
        Column(Modifier.weight(1f).padding(start = if (onBack == null && leading == null) Space.margin - Space.xs else Space.xs, end = Space.xs)) {
            Text(
                title, style = if (onBack == null && !collapsed) BrainType.screenTitle else BrainTopBarTitle, color = c.t1,
                maxLines = if (onBack == null) 1 else 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.asHeading(),
            )
            if (subtitle != null) Text(subtitle, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}

/** One entry of [BrainAccountMenu]. */
class AccountMenuItem(val label: String, val onClick: () -> Unit)

/** One or two capital letters for the avatar; "?" when the name has none. */
fun accountInitials(name: String): String =
    name.trim().split(Regex("\\s+")).filter { it.isNotEmpty() }.take(2).mapNotNull { w -> w.firstOrNull { it.isLetterOrDigit() } }
        .joinToString("").uppercase().ifEmpty { "?" }

/**
 * The account avatar at the top right of a root screen, with the same menu in every app: who is signed in, then [items]
 * (Settings, About, Sign out or Leave demo). [menuLabel] is the spoken name of the button. The app owns what each item does
 * (a sign-out confirmation, for instance).
 */
@Composable
fun BrainAccountMenu(name: String, detail: String, menuLabel: String, items: List<AccountMenuItem>, modifier: Modifier = Modifier) {
    var open by remember { mutableStateOf(false) }
    val c = BrainTheme.colors
    Box(modifier) {
        Box(
            Modifier.minimumInteractiveComponentSize().size(40.dp).clip(CircleShape).background(c.t3.copy(alpha = 0.25f))
                .clickable(role = Role.Button, onClickLabel = menuLabel) { open = true }.semantics { contentDescription = menuLabel },
            contentAlignment = Alignment.Center,
        ) { Text(accountInitials(name), style = BrainType.label, color = c.t1) }
        DropdownMenu(open, { open = false }) {
            Column(Modifier.padding(horizontal = 16.dp, vertical = 8.dp)) {
                Text(name, style = BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                if (detail.isNotBlank()) Text(detail, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            HorizontalDivider()
            for (item in items) DropdownMenuItem({ Text(item.label) }, { open = false; item.onClick() })
        }
    }
}
