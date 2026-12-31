// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.KeyboardArrowDown
import androidx.compose.material.icons.rounded.KeyboardArrowUp
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.ChatModels
import io.github.enricof64.eri.chat.conversation.ModelPins
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.CodeModelList
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/**
 * SPEC §73.3, Settings → Modelli: the cloud models pinned to the top of the picker, in order (up / down, star to unpin), and the other
 * cloud models with a star to pin them. Shared by ERI Chat on Android and iOS. [onChange] gets the whole new list, which the
 * caller saves per person on the server. Nothing is drawn when the server lists no cloud model.
 */
@Composable
fun ModelPinsSection(models: CodeModelList?, pins: List<String>?, onChange: (List<String>) -> Unit, modifier: Modifier = Modifier) {
    val list = models?.results.orEmpty()
    val cloud = ModelPins.cloud(list)
    if (cloud.isEmpty()) return
    val c = BrainTheme.colors
    val pinned = ModelPins.effective(list, pins).mapNotNull { id -> cloud.firstOrNull { it.id == id } }
    val others = cloud.filter { it !in pinned }
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(stringResource(Res.string.settings_pins_title), style = BrainType.body, color = c.t1)
        Text(stringResource(Res.string.settings_pins_body), style = BrainType.bodySmall, color = c.t3)
        val shape = RoundedCornerShape(Radii.iconTile)
        Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)) {
            if (pinned.isEmpty()) Text(stringResource(Res.string.settings_pins_none), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(14.dp))
            pinned.forEachIndexed { i, m ->
                PinRow(m.label.ifBlank { m.id }, pinned = true, divider = i > 0,
                    onStar = { onChange(ModelPins.toggle(list, pins, m.id)) },
                    onUp = if (i > 0) ({ onChange(ModelPins.move(list, pins, m.id, -1)) }) else null,
                    onDown = if (i < pinned.size - 1) ({ onChange(ModelPins.move(list, pins, m.id, 1)) }) else null)
            }
        }
        if (others.isNotEmpty()) {
            Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape)) {
                others.forEachIndexed { i, m ->
                    PinRow(m.label.ifBlank { m.id }, pinned = false, divider = i > 0, onStar = { onChange(ModelPins.toggle(list, pins, m.id)) }, onUp = null, onDown = null)
                }
            }
        }
    }
}

@Composable
private fun PinRow(name: String, pinned: Boolean, divider: Boolean, onStar: () -> Unit, onUp: (() -> Unit)?, onDown: (() -> Unit)?) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth()) {
        if (divider) Box(Modifier.fillMaxWidth().size(1.dp).background(c.line))
        Row(Modifier.fillMaxWidth().heightIn(min = 48.dp).padding(start = 14.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(name, style = BrainType.body.copy(fontWeight = FontWeight.SemiBold), color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (pinned) {
                MiniButton(Icons.Rounded.KeyboardArrowUp, stringResource(Res.string.settings_pins_up, name), onUp)
                MiniButton(Icons.Rounded.KeyboardArrowDown, stringResource(Res.string.settings_pins_down, name), onDown)
            }
            MiniButton(if (pinned) Icons.Rounded.Star else Icons.Rounded.StarBorder,
                stringResource(if (pinned) Res.string.picker_unpin else Res.string.picker_pin, name), onStar, strong = pinned)
        }
    }
}

@Composable
private fun MiniButton(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String, onClick: (() -> Unit)?, strong: Boolean = true) {
    val c = BrainTheme.colors
    Box(Modifier.size(40.dp).clip(CircleShape).clickable(enabled = onClick != null, role = Role.Button, onClick = { onClick?.invoke() })
        .semantics { contentDescription = label }, contentAlignment = Alignment.Center) {
        Icon(icon, null, Modifier.size(20.dp), tint = if (onClick == null) c.line else if (strong) c.t1 else c.t3)
    }
}
