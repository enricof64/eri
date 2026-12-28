// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.MailText
import io.github.enricof64.eri.mail.SenderCard
import io.github.enricof64.eri.mail.SenderCards
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource

/** What the person's own address book says about the sender of an open message, in one short line (nothing when it cannot say). */
@Composable
internal fun SenderCardLine(senders: SenderCards, address: String, own: Set<String>) {
    val colors = BrainTheme.colors
    val key = SenderCards.key(address)
    LaunchedEffect(key) { senders.ensure(address, own) }
    val card: SenderCard = senders.cards.collectAsState().value[key] ?: return
    val known = card.known ?: return
    if (!known) {
        Text(stringResource(Res.string.sender_unknown), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = 2.dp))
        return
    }
    val c = card.contact ?: return
    val last = stringResource(Res.string.sender_last, c.lastInteraction)
    val notes = stringResource(Res.string.sender_notes, c.notes)
    val facts = listOf(listOf(c.job, c.company).filter { it.isNotBlank() }.joinToString(", "), if (c.lastInteraction.isNotBlank()) last else "", if (c.notes > 0) notes else "").filter { it.isNotBlank() }
    Column(Modifier.padding(top = 2.dp)) {
        Text(MailText.clean(c.name.ifBlank { card.address }), style = BrainType.label, color = colors.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (facts.isNotEmpty()) Text(facts.joinToString(" · "), style = BrainType.meta, color = colors.t3, maxLines = 2, overflow = TextOverflow.Ellipsis)
    }
}
