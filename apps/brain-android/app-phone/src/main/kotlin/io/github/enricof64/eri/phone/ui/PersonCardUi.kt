// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.ui

import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.phone.domain.AgeUnit
import io.github.enricof64.eri.phone.domain.CardAges
import io.github.enricof64.eri.phone.domain.CardLast
import io.github.enricof64.eri.phone.domain.PersonCardView
import io.github.enricof64.eri.phone.resources.*
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

/**
 * The person card (roadmap C6) as the contact page and the in-call card draw it: the short summary, «the last time», and the
 * important information. What to show is decided by [io.github.enricof64.eri.phone.domain.PersonCards] (pure, unit-tested); this
 * file only draws it. Nothing here is invented: a block with nothing to say is not drawn.
 */

/** True while the phone is unlocked. Fails CLOSED (no KeyguardManager = locked): the rule of docs/dev/lock-screen-assist.md. */
@Composable
fun rememberUnlocked(): Boolean {
    val ctx = LocalContext.current
    var unlocked by remember { mutableStateOf(!deviceLocked(ctx)) }
    DisposableEffect(ctx) {
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(c: Context?, i: Intent?) { unlocked = !deviceLocked(ctx) }
        }
        val filter = IntentFilter().apply { addAction(Intent.ACTION_USER_PRESENT); addAction(Intent.ACTION_SCREEN_OFF) }
        ContextCompat.registerReceiver(ctx, receiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED)
        unlocked = !deviceLocked(ctx)
        onDispose { runCatching { ctx.unregisterReceiver(receiver) } }
    }
    return unlocked
}

private fun deviceLocked(ctx: Context): Boolean {
    val km = ctx.getSystemService(KeyguardManager::class.java) ?: return true
    return km.isKeyguardLocked || km.isDeviceLocked
}

@Composable
internal fun relationLabel(code: String): String = when (code) {
    "partner" -> stringResource(Res.string.card_rel_partner)
    "spouse" -> stringResource(Res.string.card_rel_spouse)
    "parent" -> stringResource(Res.string.card_rel_parent)
    "child" -> stringResource(Res.string.card_rel_child)
    "sibling" -> stringResource(Res.string.card_rel_sibling)
    "grandparent" -> stringResource(Res.string.card_rel_grandparent)
    "grandchild" -> stringResource(Res.string.card_rel_grandchild)
    "uncle_aunt" -> stringResource(Res.string.card_rel_uncle_aunt)
    "nibling" -> stringResource(Res.string.card_rel_nibling)
    "cousin" -> stringResource(Res.string.card_rel_cousin)
    "parent_in_law" -> stringResource(Res.string.card_rel_parent_in_law)
    "child_in_law" -> stringResource(Res.string.card_rel_child_in_law)
    "sibling_in_law" -> stringResource(Res.string.card_rel_sibling_in_law)
    "friend" -> stringResource(Res.string.card_rel_friend)
    "colleague" -> stringResource(Res.string.card_rel_colleague)
    "neighbour" -> stringResource(Res.string.card_rel_neighbour)
    "acquaintance" -> stringResource(Res.string.card_rel_acquaintance)
    else -> stringResource(Res.string.card_rel_other)
}

@Composable
private fun channelLabel(channel: String?): String = when (channel) {
    "call" -> stringResource(Res.string.card_ch_call)
    "message" -> stringResource(Res.string.card_ch_message)
    "mail" -> stringResource(Res.string.card_ch_mail)
    "meeting", "event" -> stringResource(Res.string.card_ch_meeting)
    else -> stringResource(Res.string.card_ch_other)
}

/** `2026-12-20` as the phone's medium date; what cannot be read is shown as it came. */
private fun prettyDate(iso: String): String = runCatching {
    LocalDate.parse(iso.take(10)).format(DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM))
}.getOrDefault(iso)

/** `03-14` → `14.03` (a birthday has no year to print, and a day/month order that every locale reads). */
private fun monthDay(md: String): String {
    val p = md.split('-')
    return if (p.size == 2) "${p[1]}.${p[0]}" else md
}

@Composable
private fun lastLine(l: CardLast): String {
    val head = prettyDate(l.date) + " · " + channelLabel(l.channel)
    return if (l.text.isNullOrBlank()) head else "$head — ${l.text}"
}

/** The age of a card shown from the saved copy (offline). */
@Composable
fun cardAgeText(savedAtMillis: Long): String {
    val a = CardAges.of(System.currentTimeMillis(), savedAtMillis)
    return when (a.unit) {
        AgeUnit.NOW -> stringResource(Res.string.card_age_now)
        AgeUnit.MINUTES -> pluralStringResource(Res.plurals.card_age_minutes, a.count, a.count)
        AgeUnit.HOURS -> pluralStringResource(Res.plurals.card_age_hours, a.count, a.count)
        AgeUnit.DAYS -> pluralStringResource(Res.plurals.card_age_days, a.count, a.count)
    }
}

/** The blocks of the card. [showSummary] false when the caller already printed the summary as its headline. */
@Composable
fun PersonCardBody(v: PersonCardView, showSummary: Boolean = true, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (showSummary) v.summary?.let { Text(it, style = BrainType.bodySmall, color = c.t1) }
        v.last?.let {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Overline(stringResource(Res.string.card_last_time))
                Text(lastLine(it), style = BrainType.bodySmall, color = c.t1)
            }
        }
        if (v.hasImportant) {
            Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                Overline(stringResource(Res.string.card_important))
                v.relations.forEach { Text(relationLabel(it.code), style = BrainType.bodySmall, color = c.t1) }
                v.birthdayMonthDay?.let { md ->
                    Text(stringResource(Res.string.card_birthday, monthDay(md)), style = BrainType.bodySmall, color = c.t1)
                }
                v.birthdayInDays?.takeIf { it in 0..14 }?.let {
                    Text(pluralStringResource(Res.plurals.brain_birthday, it, it), style = BrainType.meta, color = c.amber)
                }
            }
            if (v.commitments.isNotEmpty()) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Overline(stringResource(Res.string.card_commitments))
                    v.commitments.forEach { Text(it, style = BrainType.bodySmall, color = c.t1) }
                }
            }
            if (v.notes.isNotEmpty()) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Overline(stringResource(Res.string.card_notes))
                    v.notes.forEach { Text(it, style = BrainType.bodySmall, color = c.t1) }
                }
            }
        }
        if (v.withheld) Text(stringResource(Res.string.card_withheld), style = BrainType.meta, color = c.t3)
    }
}
