package io.github.enricof64.eri.ui.today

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
import androidx.compose.material.icons.rounded.NotificationImportant
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.R
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.shared.needsyou.NeedsYouRules
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.sections.AppSection
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.*

/**
 * «Serve a te» (brain-assist SPEC §421): the one card of what is waiting for the person, at the top of Oggi. The rules
 * (when it is drawn, which rows, how many are left out) are the shared [NeedsYouRules], the same as on iOS.
 * A tap opens ERI, where approvals and questions are answered.
 */
@Composable
fun NeedsYouHomeCard(card: NeedsYou, onOpen: (NeedsYouItem) -> Unit) {
    if (!NeedsYouRules.shown(card)) return
    val c = BrainTheme.colors
    BrainCard {
        BrainCardHeader(stringResource(TodayRes.string.needs_you_title), Icons.Rounded.NotificationImportant) {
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
                        style = BrainType.bodySmall.copy(fontSize = 13.5.sp, fontWeight = FontWeight.Medium),
                        color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f),
                    )
                    Icon(Icons.Rounded.ChevronRight, null, tint = c.t3, modifier = Modifier.size(20.dp))
                }
            }
        }
        val more = NeedsYouRules.more(card)
        if (more > 0) {
            Spacer(Modifier.height(6.dp))
            Text(pluralStringResource(TodayRes.plurals.needs_you_more, more, more), style = BrainType.meta, color = c.t3)
        }
        if (NeedsYouRules.partial(card)) {
            Spacer(Modifier.height(6.dp))
            Text(stringResource(TodayRes.string.needs_you_partial), style = BrainType.meta, color = c.rose)
        }
    }
}

/** Where a row leads on Android: ERI (a conversation id is not routable from here yet, the chat opens). */
fun openNeedsYou(@Suppress("UNUSED_PARAMETER") item: NeedsYouItem) = openSection(AppSection.ERI)
