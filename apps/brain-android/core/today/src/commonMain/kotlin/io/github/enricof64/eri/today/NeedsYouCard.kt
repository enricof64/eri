// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.today

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.NotificationImportant
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.foundation.border
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.shared.needsyou.NeedsYouRules
import io.github.enricof64.eri.today.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * The card at the top of Today: [onOpen] gets the tapped row. Composes nothing when [NeedsYouRules.shown] is false.
 * [collapsible] (the Android chat drawer, where space is short): one ~44 dp row «Serve a te · N ›» that expands in place
 * on a tap (the state lives as long as the composable); Today keeps the full card.
 */
@Composable
fun NeedsYouCard(card: NeedsYou, onOpen: (NeedsYouItem) -> Unit, collapsible: Boolean = false) {
    if (!NeedsYouRules.shown(card)) return
    if (collapsible) { CollapsibleNeedsYou(card, onOpen); return }
    val c = BrainTheme.colors
    BrainCard {
        BrainCardHeader(stringResource(Res.string.today_needs_you_title), Icons.Rounded.NotificationImportant) {
            Text(card.count.toString(), style = BrainType.mono, color = c.t1, maxLines = 1)
        }
        Spacer(Modifier.height(12.dp))
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            NeedsYouRules.rows(card).forEach { item ->
                Row(
                    Modifier.fillMaxWidth().clickable { onOpen(item) }.padding(vertical = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Box(Modifier.padding(top = 7.dp).size(6.dp).background(if (NeedsYouRules.warning(item)) c.rose else c.amber, CircleShape))
                    Text(
                        item.title,
                        style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5, fontWeight = FontWeight.Medium),
                        color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
                    )
                    Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
                }
            }
        }
        val more = NeedsYouRules.more(card)
        if (more > 0) {
            Spacer(Modifier.height(6.dp))
            Text(pluralStringResource(Res.plurals.today_needs_you_more, more, more), style = BrainType.meta, color = c.t3)
        }
        if (NeedsYouRules.partial(card)) {
            Spacer(Modifier.height(6.dp))
            Text(stringResource(Res.string.today_needs_you_partial), style = BrainType.meta, color = c.rose)
        }
    }
}

@Composable
private fun CollapsibleNeedsYou(card: NeedsYou, onOpen: (NeedsYouItem) -> Unit) {
    val c = BrainTheme.colors
    var expanded by remember { mutableStateOf(false) }
    val warning = NeedsYouRules.anyWarning(card)
    val title = stringResource(Res.string.today_needs_you_title)
    val shape = RoundedCornerShape(Radii.row)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s2).border(BorderStroke(1.dp, c.line), shape)) {
        Row(
            Modifier.fillMaxWidth().heightIn(min = 44.dp)
                .clickable(role = Role.Button) { expanded = !expanded }
                .padding(horizontal = 12.dp),
            verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(Icons.Rounded.NotificationImportant, null, tint = c.t2, modifier = Modifier.size(18.dp))
            Text(title, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5, fontWeight = FontWeight.Medium), color = c.t1, maxLines = 1, modifier = Modifier.weight(1f))
            if (warning && !expanded) Box(Modifier.size(7.dp).background(c.rose, CircleShape))
            Text(card.count.toString(), style = BrainType.mono, color = c.t1, maxLines = 1)
            Icon(Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(20.dp).rotate(if (expanded) 180f else 0f))
        }
        if (expanded) {
            Column(Modifier.padding(start = 12.dp, end = 12.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                NeedsYouRules.rows(card).forEach { item ->
                    Row(
                        Modifier.fillMaxWidth().clickable { onOpen(item) }.padding(vertical = 6.dp),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        Box(Modifier.padding(top = 7.dp).size(6.dp).background(if (NeedsYouRules.warning(item)) c.rose else c.amber, CircleShape))
                        Text(
                            item.title,
                            style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13_5, fontWeight = FontWeight.Medium),
                            color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
                        )
                        Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
                    }
                }
                val more = NeedsYouRules.more(card)
                if (more > 0) Text(pluralStringResource(Res.plurals.today_needs_you_more, more, more), style = BrainType.meta, color = c.t3)
                if (NeedsYouRules.partial(card)) Text(stringResource(Res.string.today_needs_you_partial), style = BrainType.meta, color = c.rose)
            }
        }
    }
}
