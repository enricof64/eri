// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.phone.R
import io.github.enricof64.eri.phone.data.PhoneProvider
import io.github.enricof64.eri.phone.domain.BriefText
import io.github.enricof64.eri.shared.model.CallerInfo
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainCardHeader
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.phone.resources.*

/**
 * SPEC §189.32: «Scheda contatto» from the call — the full page over the call screen (the call
 * goes on; back returns to it with keypad and controls as they were). What ERI's Brain knows
 * (brief, facts, notes, last interactions, tasks, reminders) and what the address book holds
 * (numbers, e-mail), all cleaned of tags and provenance; «Modifica» opens the contact's editor.
 */
@Composable
fun ContactDetailScreen(
    name: String,
    number: String,
    info: CallerInfo?,
    local: PhoneProvider.LocalDetails?,
    onBack: () -> Unit,
    onEdit: (() -> Unit)?,
    /** Notes left after calls with this number that are not in the Brain yet (waiting / processing), one line each. */
    noteLines: List<String> = emptyList(),
) {
    BackHandler(onBack = onBack)
    val c = BrainTheme.colors
    val ct = info?.contact
    Column(
        Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding()
            .verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.AutoMirrored.Rounded.ArrowBack, stringResource(Res.string.back_to_call), tint = c.t1,
                modifier = Modifier.size(44.dp).clip(CircleShape).clickable(onClick = onBack).padding(10.dp))
            Text(stringResource(Res.string.back_to_call), style = BrainType.label, color = c.t2, modifier = Modifier.weight(1f))
            if (onEdit != null) BrainButton(stringResource(Res.string.edit), onEdit, filled = false, icon = Icons.Rounded.Edit, height = 34.dp)
        }
        Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(6.dp)) {
            ContactAvatar(local?.name ?: name, 96.dp, photoUri = local?.photoUri, halo = true)
            Text(ct?.name?.takeIf { it.isNotBlank() } ?: local?.name ?: name, style = BrainType.screenTitle, color = c.t1,
                maxLines = 2, overflow = TextOverflow.Ellipsis)
            val sub = listOfNotNull(ct?.relation, ct?.job, ct?.company).filter { it.isNotBlank() }.joinToString(" · ")
            if (sub.isNotEmpty()) Text(sub, style = BrainType.meta, color = c.t3)
        }
        if (ct != null) {
            val lines = BriefText.lines(ct)
            if (lines.isNotEmpty()) BrainCard {
                BrainCardHeader(stringResource(Res.string.brain_card_title, assistantLabel()))
                Spacer(Modifier.height(6.dp))
                lines.forEach { Text(it, style = BrainType.bodySmall, color = c.t1) }
                ct.birthdayInDays?.takeIf { it in 0..30 }?.let {
                    Text(pluralStringResource(Res.plurals.brain_birthday, it, it), style = BrainType.meta, color = c.amber)
                }
            }
        }
        if (noteLines.isNotEmpty()) BrainCard {
            BrainCardHeader(stringResource(Res.string.contact_notes_title))
            Spacer(Modifier.height(6.dp))
            noteLines.forEach { Text(it, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(bottom = 4.dp)) }
        }
        val numbers = (local?.numbers ?: emptyList()).ifEmpty { listOf(number) }
        BrainCard {
            BrainCardHeader(stringResource(Res.string.contact_numbers))
            Spacer(Modifier.height(6.dp))
            numbers.forEach { Text(it, style = BrainType.mono, color = c.t1) }
            local?.emails?.forEach { Text(it, style = BrainType.bodySmall, color = c.t2) }
        }
        if (ct != null) {
            if (ct.openTasks.isNotEmpty()) BrainCard {
                BrainCardHeader(pluralStringResource(Res.plurals.open_tasks, ct.openTasks.size, ct.openTasks.size))
                Spacer(Modifier.height(6.dp))
                ct.openTasks.forEach { t ->
                    Text("• " + BriefText.firstSentence(t.title, 120) + (t.dueDate?.let { "  ·  $it" } ?: ""),
                        style = BrainType.bodySmall, color = c.t1)
                }
            }
            val facts = listOfNotNull(BriefText.clean(ct.description).takeIf { it.isNotEmpty() }) +
                ct.notes.mapNotNull { n -> BriefText.clean(n.body).takeIf { it.isNotEmpty() } }.take(5)
            if (facts.isNotEmpty()) BrainCard {
                BrainCardHeader(stringResource(Res.string.contact_facts, assistantLabel()))
                Spacer(Modifier.height(6.dp))
                facts.forEach { Text(it.take(400), style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(bottom = 6.dp)) }
            }
            val acts = ct.activities.mapNotNull { a ->
                val t = BriefText.firstSentence(listOfNotNull(a.summary, a.description).joinToString(". "), 140)
                if (t.isEmpty()) null else (a.happenedAt?.take(10)?.let { "$it  ·  " } ?: "") + t
            }.take(6)
            if (acts.isNotEmpty()) BrainCard {
                BrainCardHeader(stringResource(Res.string.contact_last_interactions))
                Spacer(Modifier.height(6.dp))
                acts.forEach { Text(it, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(bottom = 4.dp)) }
            }
            if (ct.reminders.isNotEmpty()) BrainCard {
                BrainCardHeader(stringResource(Res.string.contact_reminders))
                Spacer(Modifier.height(6.dp))
                ct.reminders.forEach { r -> Text(listOfNotNull(r.title, r.nextExpectedDate).joinToString(" · "), style = BrainType.bodySmall, color = c.t1) }
            }
            if (ct.tags.isNotEmpty()) {
                Overline(stringResource(Res.string.contact_tags))
                Text(ct.tags.joinToString("  ·  "), style = BrainType.meta, color = c.t2)
            }
        } else {
            Text(stringResource(Res.string.brain_not_connected), style = BrainType.meta, color = c.t3)
        }
        Spacer(Modifier.height(24.dp))
    }
}
