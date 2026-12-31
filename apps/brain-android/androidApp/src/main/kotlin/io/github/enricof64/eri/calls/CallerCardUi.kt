// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.calls

import androidx.compose.animation.animateContentSize
import androidx.compose.ui.res.stringResource
import io.github.enricof64.eri.R
import io.github.enricof64.eri.ui.theme.BrainTheme
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallMade
import androidx.compose.material.icons.automirrored.rounded.CallReceived
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.PersonAdd
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.calls.CallDirection
import io.github.enricof64.eri.ui.components.Avatar
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.today.ItFormat

private fun initials(name: String?): String =
    name?.split(' ')?.filter { it.isNotBlank() && it[0].isLetter() }?.take(2)?.joinToString("") { it.first().uppercase() }?.ifBlank { null } ?: "?"

private fun clean(html: String?): String = html.orEmpty().replace(Regex("<[^>]+>"), "").trim()

/**
 * La pillola del chiamante: chiusa = una riga (nome, relazione, «l'ultima volta»);
 * toccata = tutto quello che il Brain sa (note, attività, task, promemoria).
 * Vetro scuro semitrasparente come la pillola dell'Assist.
 */
@Composable
fun CallerCardContent(
    s: CardState,
    maxHeightPx: Int,
    onToggle: () -> Unit,
    onClose: () -> Unit,
    onStartCreate: () -> Unit,
    onCancelCreate: () -> Unit,
    onCreate: (String, String) -> Unit,
    onOpenApp: () -> Unit,
) {
    val shape = RoundedCornerShape(if (s.expanded) 28.dp else 34.dp)
    val maxH = with(LocalDensity.current) { maxHeightPx.toDp() }
    val c = s.info?.contact
    Column(
        Modifier
            .padding(horizontal = Space.md)
            .widthIn(max = 560.dp)
            .fillMaxWidth()
            .clip(shape)
            .background(BrainTheme.colors.s1.copy(alpha = 0.90f))
            .border(1.dp, Color.White.copy(alpha = 0.10f), shape)
            .animateContentSize()
            .clickable(onClick = onToggle)
            .padding(horizontal = Space.lg, vertical = Space.md),
    ) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Avatar(initials(s.name), size = 40.dp, highlighted = s.known)
            Spacer(Modifier.width(Space.md))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Icon(
                        if (s.direction == CallDirection.IN) Icons.AutoMirrored.Rounded.CallReceived else Icons.AutoMirrored.Rounded.CallMade,
                        null, tint = BrainTheme.colors.aqua, modifier = Modifier.size(14.dp),
                    )
                    Spacer(Modifier.width(Space.xs))
                    Text(s.name ?: s.shownNumber, style = MaterialTheme.typography.titleMedium, color = BrainTheme.colors.t1,
                        maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                val sub = listOfNotNull(
                    s.relation ?: if (!s.known && !s.loading) stringResource(R.string.caller_not_in_contacts) else null,
                    if (s.known) s.shownNumber else null,
                ).joinToString(" · ")
                if (sub.isNotBlank()) Text(sub, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
                c?.lastTalk?.text?.takeIf { !s.expanded && it.isNotBlank() }?.let {
                    Text(stringResource(R.string.caller_last_time_inline, it), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.amber, maxLines = 2, overflow = TextOverflow.Ellipsis)
                }
            }
            if (s.loading) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp, color = BrainTheme.colors.t3)
            IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, stringResource(R.string.caller_close), tint = BrainTheme.colors.t2) }
        }
        s.message?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.aqua, modifier = Modifier.padding(top = Space.xs)) }
        if (s.expanded) {
            Column(
                Modifier.heightIn(max = maxH).verticalScroll(rememberScrollState()).padding(top = Space.sm),
                verticalArrangement = Arrangement.spacedBy(Space.sm),
            ) {
                if (s.offline) Hint(stringResource(R.string.caller_offline_hint))
                if (c != null) KnownDetails(s) else UnknownDetails(s, onStartCreate, onCancelCreate, onCreate)
                if (s.info?.candidates.orEmpty().size > 1) {
                    Block(stringResource(R.string.caller_same_number)) { s.info?.candidates?.forEach { Line(it.name) } }
                }
                TextButton(onClick = onOpenApp) { Text(stringResource(R.string.caller_open_brain)) }
            }
        }
    }
}

@Composable
private fun KnownDetails(s: CardState) {
    val c = s.info?.contact ?: return
    c.lastTalk?.takeIf { !it.text.isNullOrBlank() }?.let { lt ->
        Block(stringResource(R.string.caller_last_time) + (lt.date?.let { " · " + ItFormat.relativeDay(it) } ?: "")) { Line(lt.text.orEmpty()) }
    }
    val bday = c.birthdayInDays
    if (c.birthday != null) {
        val whenTxt = when (bday) { null -> ""; 0 -> " — " + stringResource(R.string.caller_bday_today); 1 -> " — " + stringResource(R.string.caller_bday_tomorrow); else -> " — " + stringResource(R.string.caller_bday_in_days, bday) }
        Block(stringResource(R.string.caller_birthday)) { Line(c.birthday.orEmpty().take(10) + (c.age?.let { " · " + stringResource(R.string.caller_age_years, it) } ?: "") + whenTxt) }
    }
    listOfNotNull(c.description, listOfNotNull(c.job, c.company).joinToString(" · ").ifBlank { null })
        .takeIf { it.isNotEmpty() }?.let { info -> Block(stringResource(R.string.caller_who)) { info.forEach { Line(it) } } }
    if (c.tags.isNotEmpty()) Line(c.tags.joinToString(" · "), BrainTheme.colors.lilac)
    if (c.openTasks.isNotEmpty()) Block(stringResource(R.string.caller_open_tasks)) {
        c.openTasks.forEach { t -> Line("• " + t.title + (t.dueDate?.let { " (" + ItFormat.relativeDay(it) + ")" } ?: "")) }
    }
    if (c.reminders.isNotEmpty()) Block(stringResource(R.string.caller_reminders)) {
        c.reminders.forEach { r -> Line("• " + r.title.orEmpty() + (r.nextExpectedDate?.let { " — " + ItFormat.relativeDay(it) } ?: "")) }
    }
    if (c.notes.isNotEmpty()) Block(stringResource(R.string.caller_notes, c.notes.size)) {
        c.notes.forEach { n -> Line(clean(n.body) + (n.createdAt?.let { "  · " + ItFormat.relativeDay(it) } ?: "")) }
    }
    if (c.activities.isNotEmpty()) Block(stringResource(R.string.caller_interactions, c.activities.size)) {
        c.activities.forEach { a ->
            Line(listOfNotNull(a.happenedAt?.take(10)?.let { ItFormat.relativeDay(it) }, a.summary, a.description?.let(::clean)?.ifBlank { null })
                .joinToString(" — "))
        }
    }
}

@Composable
private fun UnknownDetails(s: CardState, onStartCreate: () -> Unit, onCancelCreate: () -> Unit, onCreate: (String, String) -> Unit) {
    val hits = s.info?.hits.orEmpty()
    if (hits.isNotEmpty()) Block(stringResource(R.string.caller_in_documents)) {
        hits.forEach { h -> Line(listOfNotNull(h.title, h.snippet).joinToString(" — ")) }
    } else if (!s.loading && !s.offline) Hint(stringResource(R.string.caller_number_unknown))
    if (!s.creating) {
        TextButton(onClick = onStartCreate) {
            Icon(Icons.Rounded.PersonAdd, null); Spacer(Modifier.width(Space.sm)); Text(stringResource(R.string.caller_create_contact))
        }
    } else {
        var first by remember { mutableStateOf("") }
        var last by remember { mutableStateOf("") }
        OutlinedTextField(first, { first = it.take(60) }, singleLine = true, label = { Text(stringResource(R.string.caller_first_name)) }, modifier = Modifier.fillMaxWidth())
        OutlinedTextField(last, { last = it.take(60) }, singleLine = true, label = { Text(stringResource(R.string.caller_last_name)) }, modifier = Modifier.fillMaxWidth())
        Row {
            TextButton(onClick = onCancelCreate) { Text(stringResource(R.string.overlay_cancel)) }
            TextButton(onClick = { onCreate(first, last) }, enabled = first.isNotBlank() && !s.busy) { Text(stringResource(if (s.busy) R.string.caller_creating else R.string.caller_save_contact)) }
        }
    }
}

@Composable
private fun Block(title: String, content: @Composable () -> Unit) {
    Column {
        Text(title, style = MaterialTheme.typography.labelMedium, color = BrainTheme.colors.t3, fontWeight = FontWeight.SemiBold)
        content()
    }
}

@Composable
private fun Line(text: String, color: Color = BrainTheme.colors.t1) {
    if (text.isBlank()) return
    Text(text, style = MaterialTheme.typography.bodyMedium, color = color)
}

@Composable
private fun Hint(text: String) {
    Text(text, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t3)
}
