// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.domain

import kotlinx.datetime.DateTimeUnit
import kotlinx.datetime.DayOfWeek
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.number
import kotlinx.datetime.plus
import kotlinx.datetime.toLocalDateTime
import kotlin.time.Instant

/**
 * What the quick-add line means ([ParsedQuickAdd.uncertain] = words left that look like a date: ask the server).
 * The common twin of the Android app's `QuickAdd` (SPEC §36.5), on kotlinx-datetime so iOS can use it.
 */
data class ParsedQuickAdd(
    val title: String,
    val due: DueValue? = null,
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
 * Pure and deterministic ([now] is given): tested in QuickAddParserTest.
 */

object NaturalQuickAdd {
    private const val L = "(?<![\\p{L}\\d])"
    private const val R = "(?![\\p{L}\\d])"
    private val OPT = setOf(RegexOption.IGNORE_CASE)
    /** «entro venerdì», «per domani», «by friday»: the preposition goes with the date. */
    private const val P = "(?:entro\\s+|per\\s+|by\\s+|on\\s+)?"

    private val WEEKDAYS: List<Pair<DayOfWeek, String>> = listOf(
        DayOfWeek.MONDAY to "luned[iì]|lun|monday",
        DayOfWeek.TUESDAY to "marted[iì]|tuesday|tue|tues",
        DayOfWeek.WEDNESDAY to "mercoled[iì]|mer|wednesday|wed",
        DayOfWeek.THURSDAY to "gioved[iì]|gio|thursday|thu|thurs",
        DayOfWeek.FRIDAY to "venerd[iì]|ven|friday|fri",
        DayOfWeek.SATURDAY to "sabato|sab|saturday",
        DayOfWeek.SUNDAY to "domenica|dom|sunday",
    )
    private val RRULE_DAY = mapOf(DayOfWeek.MONDAY to "MO", DayOfWeek.TUESDAY to "TU", DayOfWeek.WEDNESDAY to "WE",
        DayOfWeek.THURSDAY to "TH", DayOfWeek.FRIDAY to "FR", DayOfWeek.SATURDAY to "SA", DayOfWeek.SUNDAY to "SU")
    private val MONTHS: List<String> = listOf(
        "gennaio|gen|january|jan", "febbraio|feb|february", "marzo|mar|march", "aprile|apr|april",
        "maggio|mag|may", "giugno|giu|june|jun", "luglio|lug|july|jul", "agosto|ago|august|aug",
        "settembre|set|sett|september|sep|sept", "ottobre|ott|october|oct", "novembre|nov|november",
        "dicembre|dic|december|dec",
    )
    private val ALL_WEEKDAYS = WEEKDAYS.joinToString("|") { it.second }
    private val ALL_MONTHS = MONTHS.joinToString("|")
    private val NUMBER_WORDS = mapOf("un" to 1, "uno" to 1, "una" to 1, "a" to 1, "an" to 1, "one" to 1, "due" to 2, "two" to 2,
        "tre" to 3, "three" to 3, "quattro" to 4, "four" to 4, "cinque" to 5, "five" to 5, "sei" to 6, "six" to 6,
        "sette" to 7, "seven" to 7, "dieci" to 10, "ten" to 10)
    private const val NUM = "(\\d{1,3}|un|uno|una|an?|one|due|two|tre|three|quattro|four|cinque|five|sei|six|sette|seven|dieci|ten)"

    private const val ACCENTS = "àáâãäåèéêëìíîïòóôõöùúûüýÿñç"
    private const val PLAIN = "aaaaaaeeeeiiiiooooouuuuyync"

    /** Case, accents and `_` ignored (list names match «Lavoro» to «lavoro» and «Caffè» to «caffe»). Latin accents only. */
    fun fold(s: String): String = buildString(s.length) {
        for (ch in s.lowercase()) { val i = ACCENTS.indexOf(ch); append(if (i >= 0) PLAIN[i] else if (ch == '_') ' ' else ch) }
    }.trim()

    private fun LocalDate.addDays(n: Int): LocalDate = plus(n, DateTimeUnit.DAY)

    /** The next [wd] strictly after [d]. */
    private fun nextWeekday(d: LocalDate, wd: DayOfWeek): LocalDate {
        val diff = (wd.ordinal - d.dayOfWeek.ordinal + 7) % 7
        return d.addDays(if (diff == 0) 7 else diff)
    }

    private fun num(s: String): Int = s.toIntOrNull() ?: NUMBER_WORDS[s.lowercase()] ?: 1

    private class Work(var text: String) {
        fun take(re: Regex): MatchResult? {
            val m = re.find(text) ?: return null
            text = text.removeRange(m.range).let { it.substring(0, m.range.first).trimEnd() + " " + it.substring(m.range.first).trimStart() }
            return m
        }
    }

    fun parse(input: String, now: Instant, zone: TimeZone, lists: List<String> = emptyList()): ParsedQuickAdd {
        val w = Work(" $input ")
        val nowLocal = now.toLocalDateTime(zone)
        val today = nowLocal.date
        var date: LocalDate? = null
        var time: LocalTime? = null
        var rrule: String? = null
        var priority = 0
        var listName: String? = null
        val labels = ArrayList<String>()
        var reminder: Int? = null

        // ── priority ────────────────────────────────────────────────────────
        // a bare «!» and the word «urgente» flag the task (redesign v1: the rose checkbox = high)
        w.take(Regex("$L(!alta|!high|!urgente|!urgent|!3|!!!|(?<!!)!(?!!))$R", OPT))?.let { priority = 3 }
            ?: w.take(Regex("$L(!media|!medium|!normale|!2|!!)$R", OPT))?.let { priority = 2 }
            ?: w.take(Regex("$L(!bassa|!low|!1)$R", OPT))?.let { priority = 1 }
        if (priority == 0) w.take(Regex("$L(?:urgente|urgentissimo|urgent)$R", OPT))?.let { priority = 3 }

        // ── #list / #label / @label ─────────────────────────────────────────
        while (true) {
            val m = w.take(Regex("(?<![\\p{L}\\d])([#@])([\\p{L}\\d_][\\p{L}\\d_\\-/]*)")) ?: break
            val word = m.groupValues[2]
            val hit = if (m.groupValues[1] == "#") lists.firstOrNull { fold(it) == fold(word) } else null
            if (hit != null && listName == null) listName = hit
            else if (labels.none { fold(it) == fold(word) }) labels += word.replace('_', ' ')
        }

        // ── reminder ────────────────────────────────────────────────────────
        w.take(Regex("$L(?:avvisami|ricordamelo|ricordami|promemoria|remind me|alert me)\\s+$NUM\\s*(min(?:uti|uto|utes?|s)?|ore|ora|h|hours?|giorni|giorno|days?)\\s+(?:prima|before)$R", OPT))?.let { m ->
            val n = num(m.groupValues[1])
            val u = m.groupValues[2].lowercase()
            reminder = when {
                u.startsWith("min") -> n
                u.startsWith("or") || u.startsWith("h") -> n * 60
                else -> n * 1440
            }
        }

        // ── repeat ──────────────────────────────────────────────────────────
        w.take(Regex("$L(?:ogni|tutti i|tutte le|every)\\s+((?:$ALL_WEEKDAYS)(?:\\s*(?:,|e|and)\\s*(?:$ALL_WEEKDAYS))*)$R", OPT))?.let { m ->
            val days = Regex("$L($ALL_WEEKDAYS)$R", OPT).findAll(m.groupValues[1]).mapNotNull { d -> weekdayOf(d.value) }.toList()
            if (days.isNotEmpty()) rrule = "FREQ=WEEKLY;BYDAY=" + days.distinct().sorted().joinToString(",") { RRULE_DAY.getValue(it) }
        }
        if (rrule == null) w.take(Regex("$L(?:nei giorni feriali|giorni feriali|ogni giorno feriale|every weekday|weekdays)$R", OPT))?.let {
            rrule = "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
        }
        if (rrule == null) w.take(Regex("$L(?:ogni|every)\\s+$NUM?\\s*(giorni|giorno|days?|settimane|settimana|weeks?|mesi|mese|months?|anni|anno|years?)$R", OPT))?.let { m ->
            val n = if (m.groupValues[1].isBlank()) 1 else num(m.groupValues[1])
            val freq = freqOf(m.groupValues[2])
            rrule = "FREQ=$freq" + if (n > 1) ";INTERVAL=$n" else ""
        }
        if (rrule == null) w.take(Regex("$L(?:tutti i giorni|ogni di|daily|quotidiano)$R", OPT))?.let { rrule = "FREQ=DAILY" }
        if (rrule == null) w.take(Regex("$L(?:settimanale|weekly)$R", OPT))?.let { rrule = "FREQ=WEEKLY" }
        if (rrule == null) w.take(Regex("$L(?:mensile|monthly|tutti i mesi)$R", OPT))?.let { rrule = "FREQ=MONTHLY" }
        if (rrule == null) w.take(Regex("$L(?:annuale|yearly|annually|tutti gli anni)$R", OPT))?.let { rrule = "FREQ=YEARLY" }

        // ── time ────────────────────────────────────────────────────────────
        w.take(Regex("$L(?:alle|all'|ore|at|h)\\s*(\\d{1,2})(?:[:.](\\d{2}))?\\s*(am|pm|di sera|di mattina|del pomeriggio)?$R", OPT))?.let { m ->
            time = clock(m.groupValues[1].toInt(), m.groupValues[2], m.groupValues[3])
        } ?: w.take(Regex("$L(\\d{1,2}):(\\d{2})\\s*(am|pm)?$R", OPT))?.let { m ->
            time = clock(m.groupValues[1].toInt(), m.groupValues[2], m.groupValues[3])
        } ?: w.take(Regex("$L(\\d{1,2})\\s*(am|pm)$R", OPT))?.let { m ->
            time = clock(m.groupValues[1].toInt(), "", m.groupValues[2])
        } ?: w.take(Regex("$L(?:a\\s+)?(?:mezzogiorno|noon|midday)$R", OPT))?.let { time = LocalTime(12, 0) }

        // ── day ─────────────────────────────────────────────────────────────
        w.take(Regex("$L$P(?:stasera|stanotte|tonight)$R", OPT))?.let { date = today; if (time == null) time = LocalTime(20, 0) }
        if (date == null) w.take(Regex("$L$P(?:dopodomani|day after tomorrow)$R", OPT))?.let { date = today.addDays(2) }
        if (date == null) w.take(Regex("$L$P(?:domani|tomorrow|tmr)$R", OPT))?.let { date = today.addDays(1) }
        if (date == null) w.take(Regex("$L$P(?:oggi|today|tdy)$R", OPT))?.let { date = today }
        if (date == null) w.take(Regex("$L(?:tra|fra|in|entro)\\s+$NUM\\s+(giorni|giorno|days?|settimane|settimana|weeks?|mesi|mese|months?|anni|anno|years?)$R", OPT))?.let { m ->
            val n = num(m.groupValues[1]).toLong()
            date = when (freqOf(m.groupValues[2])) {
                "DAILY" -> today.addDays(n.toInt())
                "WEEKLY" -> today.addDays(7 * n.toInt())
                "MONTHLY" -> today.plus(n.toInt(), DateTimeUnit.MONTH)
                else -> today.plus(n.toInt(), DateTimeUnit.YEAR)
            }
        }
        if (date == null) w.take(Regex("$L(?:settimana prossima|la prossima settimana|next week)$R", OPT))?.let {
            date = nextWeekday(today, DayOfWeek.MONDAY)
        }
        if (date == null) w.take(Regex("$L(?:mese prossimo|il prossimo mese|next month)$R", OPT))?.let {
            date = today.plus(1, DateTimeUnit.MONTH).let { LocalDate(it.year, it.month.number, 1) }
        }
        if (date == null) w.take(Regex("$L(?:a\\s+|entro\\s+)?(?:fine mese|end of (?:the )?month)$R", OPT))?.let {
            date = LocalDate(today.year, today.month.number, Dues.daysIn(today))
        }
        if (date == null) w.take(Regex("$L(?:questo |this |nel |il |on the |at the )?(?:weekend|fine settimana)$R", OPT))?.let {
            date = if (today.dayOfWeek == DayOfWeek.SATURDAY) today else nextWeekday(today, DayOfWeek.SATURDAY)
        }
        if (date == null) w.take(Regex("$L(\\d{1,2})[/.-](\\d{1,2})(?:[/.-](\\d{2,4}))?$R"))?.let { m ->
            date = dayMonth(today, m.groupValues[1].toInt(), m.groupValues[2].toInt(), m.groupValues[3])
        }
        if (date == null) w.take(Regex("$L(?:il |on |the )?(\\d{1,2})(?:st|nd|rd|th)?\\s+(?:di\\s+|of\\s+)?($ALL_MONTHS)(?:\\s+(\\d{4}))?$R", OPT))?.let { m ->
            date = dayMonth(today, m.groupValues[1].toInt(), monthOf(m.groupValues[2]), m.groupValues[3])
        }
        if (date == null) w.take(Regex("$L($ALL_MONTHS)\\s+(\\d{1,2})(?:st|nd|rd|th)?(?:,?\\s+(\\d{4}))?$R", OPT))?.let { m ->
            date = dayMonth(today, m.groupValues[2].toInt(), monthOf(m.groupValues[1]), m.groupValues[3])
        }
        if (date == null) w.take(Regex("$L(?:il|on the)\\s+(\\d{1,2})$R", OPT))?.let { m ->
            val d = m.groupValues[1].toInt()
            if (d in 1..31) {
                var c = LocalDate(today.year, today.month.number, minOf(d, Dues.daysIn(today)))
                if (c < today) c = today.plus(1, DateTimeUnit.MONTH).let { LocalDate(it.year, it.month.number, minOf(d, Dues.daysIn(it))) }
                date = c
            }
        }
        if (date == null) w.take(Regex("$L$P(?:(?:il |la |next |this )?(?:prossim[oa] )?)($ALL_WEEKDAYS)(?:\\s+prossim[oa])?$R", OPT))?.let { m ->
            val wd = weekdayOf(m.groupValues[1])!!
            date = if (today.dayOfWeek == wd) today.addDays(7) else nextWeekday(today, wd)
        }
        // parts of the day without a number
        if (time == null) {
            w.take(Regex("$L(?:di |in )?(?:mattina|stamattina|morning)$R", OPT))?.let { time = LocalTime(9, 0); if (date == null && it.value.contains("stamattina", true)) date = today }
                ?: w.take(Regex("$L(?:di |nel )?(?:pomeriggio|afternoon)$R", OPT))?.let { time = LocalTime(15, 0) }
                ?: w.take(Regex("$L(?:di |in the )?(?:sera|evening)$R", OPT))?.let { time = LocalTime(20, 0) }
        }

        // a recurring rule with weekdays and no date starts at the first of those days
        if (date == null && rrule?.contains("BYDAY=") == true) {
            val first = rrule!!.substringAfter("BYDAY=").split(',').mapNotNull { code -> RRULE_DAY.entries.firstOrNull { it.value == code }?.key }
            date = first.map { wd -> if (today.dayOfWeek == wd) today else nextWeekday(today, wd) }.minOrNull()
        } else if (date == null && rrule != null) {
            date = today                                   // a series starts today
        }
        if (date == null && time != null) {
            date = if (LocalTime(nowLocal.hour, nowLocal.minute) < time) today else today.addDays(1)
        }
        val due: DueValue? = date?.let { d -> DueValue(d, time, zone) }
        if (reminder == null && due?.time != null) reminder = 0

        val title = w.text.replace(Regex("\\s+"), " ").trim().trim(',', ';', '-').trim()
        val uncertain = Regex("$L(?:$ALL_MONTHS|$ALL_WEEKDAYS|prossim[oa]|settimana|mese|giorno|week|month|alle|entro|dopo|before|after|prima)$R", OPT)
            .containsMatchIn(title) && title.split(' ').size > 1
        return ParsedQuickAdd(
            title = title.replaceFirstChar { it.titlecase() }.ifBlank { input.trim() },
            due = due, listName = listName, labels = labels, priority = priority, rrule = rrule,
            reminderMin = reminder, uncertain = uncertain,
        )
    }

    private fun clock(h: Int, mm: String, suffix: String): LocalTime? {
        var hour = h
        val s = suffix.lowercase()
        if ((s == "pm" || s == "di sera" || s == "del pomeriggio") && hour < 12) hour += 12
        if (s == "am" && hour == 12) hour = 0
        val minute = mm.toIntOrNull() ?: 0
        return if (hour in 0..23 && minute in 0..59) LocalTime(hour, minute) else null
    }

    private fun weekdayOf(word: String): DayOfWeek? {
        val f = word.lowercase()
        return WEEKDAYS.firstOrNull { (_, re) -> Regex("^(?:$re)$", OPT).matches(f) }?.first
    }

    private fun monthOf(word: String): Int =
        MONTHS.indexOfFirst { Regex("^(?:$it)$", OPT).matches(word) } + 1

    private fun freqOf(unit: String): String {
        val u = fold(unit)
        return when {
            u.startsWith("giorn") || u.startsWith("day") -> "DAILY"
            u.startsWith("settiman") || u.startsWith("week") -> "WEEKLY"
            u.startsWith("mes") || u.startsWith("month") -> "MONTHLY"
            else -> "YEARLY"
        }
    }

    /** Day/month (year optional): this year, or next year if already passed. */
    private fun dayMonth(today: LocalDate, d: Int, m: Int, y: String): LocalDate? {
        if (m !in 1..12) return null
        val year = y.toIntOrNull()?.let { if (it < 100) 2000 + it else it }
        return runCatching {
            if (year != null) LocalDate(year, m, d)
            else LocalDate(today.year, m, d).let { if (it < today) it.plus(1, DateTimeUnit.YEAR) else it }
        }.getOrNull()
    }
}
