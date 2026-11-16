package io.github.enricof64.eri.tasks.domain

import java.text.Normalizer
import java.time.ZonedDateTime
import kotlin.time.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toJavaLocalDate

/** What the quick-add line means. [uncertain] = words left that look like a date: ask the server. */
data class QuickAdd(
    val title: String,
    val due: Due? = null,
    val listName: String? = null,
    val labels: List<String> = emptyList(),
    val priority: Int = 0,
    val rrule: String? = null,
    /** Minutes before the due time; null = none asked (a time alone gets an alarm at that time). */
    val reminderMin: Int? = null,
    val uncertain: Boolean = false,
)

/**
 * Natural-language quick add, on the phone, offline, Italian and English
 * (SPEC §36.5): «pagare bolletta venerdì alle 18 #casa !alta ogni mese».
 *
 * - `#parola`: a list if the person has one by that name (accents and case
 *   ignored, `_` = space), else a label; `@parola`: a label.
 * - `!alta|!high|!3|!!!|!` or the word «urgente» = high, `!media|!medium|!2|!!`, `!bassa|!low|!1`.
 * - days: oggi/today, stasera/tonight, domani/tomorrow, dopodomani, weekdays
 *   («venerdì», «venerdì prossimo», «next friday»), «tra 3 giorni»,
 *   «fra una settimana», «in 2 weeks», «il 15», «15/10», «15/10/2027»,
 *   «15 ottobre», «oct 15», «fine mese», «settimana prossima», «weekend».
 * - times: «alle 18», «alle 18:30», «ore 9», «18.30», «6pm», «at 18:00»,
 *   «mezzogiorno», «mattina» (9), «pomeriggio» (15), «sera» (20); a time
 *   alone means today, or tomorrow if it has passed.
 * - repeat: «ogni giorno/settimana/mese/anno», «ogni 2 settimane», «ogni
 *   lunedì e giovedì», «nei giorni feriali», «every day/week/…», «daily».
 * - reminder: «avvisami 30 min prima», «remind me 1 hour before».
 *
 * Pure and deterministic ([now] is given): tested in QuickAddParserTest. The parsing itself lives in `:core:tasks`
 * (`NaturalQuickAdd`, shared with iOS); this object only maps its result onto the Android `Due` type.
 */
object QuickAddParser {
    fun fold(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFKD)
        .replace(Regex("\\p{M}+"), "").lowercase().replace('_', ' ').trim()

    fun parse(input: String, now: ZonedDateTime, lists: List<String> = emptyList()): QuickAdd {
        val p = NaturalQuickAdd.parse(input, Instant.fromEpochMilliseconds(now.toInstant().toEpochMilli()), TimeZone.of(now.zone.id), lists)
        val due: Due? = p.due?.let { d ->
            val day = d.date.toJavaLocalDate()
            d.time?.let { t -> Due.At(day.atTime(t.hour, t.minute, t.second).atZone(now.zone)) } ?: Due.Day(day)
        }
        return QuickAdd(
            title = p.title, due = due, listName = p.listName, labels = p.labels, priority = p.priority,
            rrule = p.rrule, reminderMin = p.reminderMin, uncertain = p.uncertain,
        )
    }
}
