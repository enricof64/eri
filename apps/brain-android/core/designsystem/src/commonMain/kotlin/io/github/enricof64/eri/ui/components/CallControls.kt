// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.animateColorAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.CallEnd
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.TouchTarget

/** Pure sizing and semantics rules of the call controls, kept apart from the composables so they are unit-tested. */
object CallControlRules {
    /** Smallest side of any call control: the 48 dp touch target. */
    val minSide: Dp = TouchTarget.min

    /** The side actually used for a requested [requested] one: never below [minSide]. */
    fun side(requested: Dp): Dp = if (requested < minSide) minSide else requested

    /** A dimmed control is unavailable unless the caller explicitly keeps it active (e.g. a tap that explains why). */
    fun enabled(dim: Boolean, enabledOverride: Boolean? = null): Boolean = enabledOverride ?: !dim

    /** Toggles expose on/off to TalkBack (`Role.Switch`); plain actions are buttons. */
    fun role(isToggle: Boolean): Role = if (isToggle) Role.Switch else Role.Button
}

/**
 * A round in-call control with a visible caption. A toggle (Mute, Speaker, Hold, Record) reports its on/off state
 * to TalkBack; a plain action (Add, Merge, Swap, Close) is a button. A dimmed control is not clickable and is
 * announced as disabled unless [enabled] says otherwise. The accessible name is [label]; the visible caption is not read twice.
 */
@Composable
fun BrainToggleControl(
    icon: ImageVector,
    label: String,
    on: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    isToggle: Boolean = true,
    dim: Boolean = false,
    enabled: Boolean = CallControlRules.enabled(dim),
    tint: Color? = null,
    /** DESIGN.md §3: an active control may be a tonal chip of this colour instead of the inverted look. */
    activeTonal: Color? = null,
    /** The caption on screen, when it differs from [label] (a running timer); [label] stays the accessible name. */
    visibleLabel: String = label,
    side: Dp = 64.dp,
) {
    val c = BrainTheme.colors
    val targetBg = if (on) (activeTonal?.copy(alpha = 0.16f)?.compositeOver(c.s2) ?: c.t1) else c.s2
    val bg by animateColorAsState(targetBg, tween(180), label = "ctl")
    val fg = tint ?: (if (on) (activeTonal ?: c.bg) else if (dim) c.t3 else c.t1)
    val size = CallControlRules.side(side)
    val action = if (isToggle) Modifier.toggleable(value = on, enabled = enabled, role = Role.Switch, onValueChange = { onClick() })
    else Modifier.clickable(enabled = enabled, role = Role.Button, onClick = onClick)
    Column(
        modifier.then(action).semantics(mergeDescendants = true) { contentDescription = label },
        horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Box(Modifier.size(size).clip(CircleShape).background(bg), contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = fg, modifier = Modifier.size(26.dp))
        }
        Text(
            visibleLabel, style = BrainType.navLabel, color = if (on && activeTonal != null) activeTonal else if (dim) c.t3 else c.t2,
            modifier = Modifier.clearAndSetSemantics { },
        )
    }
}

/** What a call button does; sets its colour and icon. */
enum class CallButtonKind { End, Answer, Decline }

/**
 * The round call button: a filled tone circle with the icon in the background colour (readable in both themes),
 * a `Role.Button` and a 48 dp floor. End and Decline are rose, Answer is aqua.
 */
@Composable
fun BrainCallButton(
    kind: CallButtonKind,
    label: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    size: Dp = 76.dp,
) {
    val c = BrainTheme.colors
    val tone = if (kind == CallButtonKind.Answer) c.aqua else c.rose
    val side = CallControlRules.side(size)
    Box(
        modifier.size(side).clip(CircleShape).background(tone).clickable(role = Role.Button, onClick = onClick)
            .semantics { contentDescription = label },
        contentAlignment = Alignment.Center,
    ) {
        Icon(if (kind == CallButtonKind.Answer) Icons.Rounded.Call else Icons.Rounded.CallEnd, null, tint = c.bg, modifier = Modifier.size(side * 0.45f))
    }
}
