package io.github.enricof64.eri.ui.today

import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.OffsetDateTime
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.Locale

/** Formattazioni in italiano, tolleranti verso le stringhe ISO del backend. */
object ItFormat {
    private val it = Locale.ITALIAN
    private val longDate = DateTimeFormatter.ofPattern("EEEE d MMMM", it)
    private val shortDate = DateTimeFormatter.ofPattern("d MMM", it)
    private val hm = DateTimeFormatter.ofPattern("HH:mm", it)

    fun greeting(now: LocalTime = LocalTime.now()): String = when (now.hour) {
        in 5..11 -> "Buongiorno"
        in 12..17 -> "Buon pomeriggio"
        in 18..22 -> "Buonasera"
        else -> "Buonanotte"
    }

    fun longDate(iso: String?): String {
        val d = iso?.let { runCatching { LocalDate.parse(it.take(10)) }.getOrNull() } ?: LocalDate.now()
        return d.format(longDate).replaceFirstChar { c -> c.titlecase(it) }
    }

    fun parseDateTime(iso: String): LocalDateTime? {
        if (iso.isBlank()) return null
        return runCatching { OffsetDateTime.parse(iso).atZoneSameInstant(ZoneId.systemDefault()).toLocalDateTime() }.getOrNull()
            ?: runCatching { LocalDateTime.parse(iso) }.getOrNull()
            ?: runCatching { LocalDate.parse(iso.take(10)).atStartOfDay() }.getOrNull()
    }

    fun time(iso: String): String = parseDateTime(iso)?.format(hm) ?: ""

    /** "oggi", "domani", "tra 3 giorni", "ieri", "2 giorni fa", altrimenti la data. */
    fun relativeDay(iso: String?, today: LocalDate = LocalDate.now()): String {
        val d = iso?.let { runCatching { LocalDate.parse(it.take(10)) }.getOrNull() } ?: return ""
        val diff = ChronoUnit.DAYS.between(today, d)
        return when {
            diff == 0L -> "oggi"
            diff == 1L -> "domani"
            diff == -1L -> "ieri"
            diff in 2..6 -> "tra $diff giorni"
            diff in -6..-2 -> "${-diff} giorni fa"
            else -> d.format(shortDate)
        }
    }

    private val dmy = DateTimeFormatter.ofPattern("d MMM yyyy", it)

    /** «19 lug 2026»: per assi dei grafici e date lontane. */
    fun dateShort(iso: String?): String =
        iso?.let { runCatching { LocalDate.parse(it.take(10)).format(dmy) }.getOrNull() } ?: ""

    fun isToday(iso: String): Boolean = parseDateTime(iso)?.toLocalDate() == LocalDate.now()
}
