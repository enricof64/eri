// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.assist.device

import android.Manifest
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CalendarContract
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.shared.device.DefinedTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.IsoDateTime
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.device.string
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.addJsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.long
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonArray
import java.time.Duration
import java.time.Instant
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

// Calendario del TELEFONO (CalendarContract): ciò che il Samsung sincronizza
// (Google, Samsung, DAVx5…). Il calendario del Second Brain resta lo strumento
// server `calendar_list`. Shared by Second Brain and ERI Chat in the car (SPEC §172).

/** Da campi ISO (shared) a istante, col fuso del testo o Europe/Paris. */
fun IsoDateTime.toZoned(): ZonedDateTime {
    val zone = runCatching { ZoneId.of(zoneOr()) }.getOrElse { ZoneId.of(IsoDateTime.DEFAULT_ZONE) }
    val local = LocalDateTime.of(year, month, day, hour, minute, second)
    return offsetMinutes?.let { local.atOffset(ZoneOffset.ofTotalSeconds(it * 60)).atZoneSameInstant(zone) } ?: local.atZone(zone)
}

private val DAY_FMT = DateTimeFormatter.ofPattern("EEE d MMM", Locale.ITALIAN)
private val TIME_FMT = DateTimeFormatter.ofPattern("HH:mm", Locale.ITALIAN)

// I controlli dei permessi sono scritti dentro ogni metodo che tocca CalendarContract
// (e non in un aiuto condiviso): lint (MissingPermission) li riconosce solo lì.
private const val GRANTED = PackageManager.PERMISSION_GRANTED

/**
 * [calendarIds]: the calendars to read (empty = every visible one). Second
 * Brain passes the ones ticked in ERI Agenda's settings; ERI Chat reads all.
 */
class CalendarEventsTool(
    private val context: Context,
    private val calendarIds: () -> List<Long> = { emptyList() },
) : DefinedTool(PhoneTools.CALENDAR_EVENTS) {
    override suspend fun execute(args: JsonObject): DeviceToolResult = withContext(Dispatchers.IO) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != GRANTED) {
            return@withContext DeviceErrors.permissionRequired(DevicePermission.CALENDAR)
        }
        val fromText = args.string("from"); val toText = args.string("to")
        val from = fromText?.let { IsoDateTime.parse(it) ?: return@withContext DeviceErrors.invalid("from non è ISO-8601: $it") }
        val to = toText?.let { IsoDateTime.parse(it) ?: return@withContext DeviceErrors.invalid("to non è ISO-8601: $it") }
        val begin = from?.toZoned()?.toInstant() ?: Instant.now()
        // «to» solo data = fino alla fine di quel giorno.
        val end = to?.let { if (it.dateOnly) it.toZoned().plusDays(1).toInstant() else it.toZoned().toInstant() }
            ?: begin.plus(Duration.ofHours(24))
        if (!end.isAfter(begin)) return@withContext DeviceErrors.invalid("to deve venire dopo from")
        val zone = ZoneId.of(IsoDateTime.DEFAULT_ZONE).let { runCatching { ZoneId.systemDefault() }.getOrDefault(it) }

        val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().also {
            ContentUris.appendId(it, begin.toEpochMilli()); ContentUris.appendId(it, end.toEpochMilli())
        }.build()
        // ERI Agenda (Second Brain): with calendars ticked in its settings, only those are read.
        val ticked = calendarIds()
        val where = "${CalendarContract.Instances.VISIBLE} = 1" +
            if (ticked.isEmpty()) "" else " AND ${CalendarContract.Instances.CALENDAR_ID} IN (${ticked.joinToString(",") { "?" }})"
        val whereArgs = ticked.map { it.toString() }.toTypedArray().takeIf { it.isNotEmpty() }
        val events = buildJsonObject {
            putJsonArray("events") {
                context.contentResolver.query(
                    uri,
                    arrayOf(
                        CalendarContract.Instances.TITLE, CalendarContract.Instances.BEGIN, CalendarContract.Instances.END,
                        CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.EVENT_LOCATION,
                        CalendarContract.Instances.CALENDAR_DISPLAY_NAME,
                    ),
                    where, whereArgs, "${CalendarContract.Instances.BEGIN} ASC",
                )?.use { c ->
                    var n = 0
                    while (c.moveToNext() && n < MAX_EVENTS) {
                        n++
                        val allDay = c.getInt(3) == 1
                        // Gli eventi «tutto il giorno» sono salvati in UTC: si mostra solo la data.
                        fun fmt(ms: Long) = if (allDay) Instant.ofEpochMilli(ms).atZone(ZoneOffset.UTC).toLocalDate().toString()
                        else Instant.ofEpochMilli(ms).atZone(zone).toOffsetDateTime().toString()
                        addJsonObject {
                            put("title", c.getString(0) ?: "(senza titolo)")
                            put("start", fmt(c.getLong(1)))
                            put("end", fmt(c.getLong(2)))
                            if (allDay) put("all_day", true)
                            c.getString(4)?.takeIf { it.isNotBlank() }?.let { put("location", it) }
                            c.getString(5)?.let { put("calendar", it) }
                        }
                    }
                }
            }
        }
        DeviceToolResult.ok(events)
    }

    private companion object { const val MAX_EVENTS = 30 }
}

class CalendarCreateTool(private val context: Context) : DefinedTool(PhoneTools.CALENDAR_CREATE) {
    private data class Target(val id: Long, val name: String)

    /** Il calendario in cui scrivere: il principale tra quelli visibili e scrivibili. */
    private fun target(): Target? {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != GRANTED) return null
        return context.contentResolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            arrayOf(CalendarContract.Calendars._ID, CalendarContract.Calendars.CALENDAR_DISPLAY_NAME, CalendarContract.Calendars.IS_PRIMARY),
            "${CalendarContract.Calendars.VISIBLE} = 1 AND ${CalendarContract.Calendars.CALENDAR_ACCESS_LEVEL} >= ?",
            arrayOf(CalendarContract.Calendars.CAL_ACCESS_CONTRIBUTOR.toString()),
            null,
        )?.use { c ->
            val all = mutableListOf<Triple<Long, String, Boolean>>()
            while (c.moveToNext()) all += Triple(c.getLong(0), c.getString(1) ?: "Calendario", c.getInt(2) == 1)
            (all.firstOrNull { it.third } ?: all.firstOrNull())?.let { Target(it.first, it.second) }
        }
    }

    override suspend fun prepare(args: JsonObject): Prepared = withContext(Dispatchers.IO) {
        val title = args.string("title")?.trim()?.takeIf { it.isNotEmpty() }
            ?: return@withContext Prepared.Done(DeviceErrors.invalid("title mancante"))
        val start = IsoDateTime.parse(args.string("start"))
            ?: return@withContext Prepared.Done(DeviceErrors.invalid("start mancante o non ISO-8601"))
        val endText = args.string("end")
        val end = endText?.let {
            IsoDateTime.parse(it) ?: return@withContext Prepared.Done(DeviceErrors.invalid("end non è ISO-8601: $it"))
        }
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != GRANTED ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.WRITE_CALENDAR) != GRANTED
        ) return@withContext Prepared.Done(DeviceErrors.permissionRequired(DevicePermission.CALENDAR))
        val cal = target() ?: return@withContext Prepared.Done(
            DeviceErrors.result(DeviceErrors.UNAVAILABLE, "nessun calendario scrivibile sul telefono"),
        )
        val allDay = start.dateOnly && (end == null || end.dateOnly)
        val startMs: Long; val endMs: Long; val tz: String; val whenText: String
        if (allDay) {
            // Tutto il giorno: CalendarContract vuole mezzanotte UTC e fuso UTC.
            val d0 = LocalDate.of(start.year, start.month, start.day)
            val d1 = end?.let { LocalDate.of(it.year, it.month, it.day).plusDays(1) } ?: d0.plusDays(1)
            startMs = d0.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
            endMs = d1.atStartOfDay(ZoneOffset.UTC).toInstant().toEpochMilli()
            tz = "UTC"
            whenText = d0.format(DAY_FMT) + (if (d1.minusDays(1) != d0) " – " + d1.minusDays(1).format(DAY_FMT) else "") + ", tutto il giorno"
        } else {
            val s = start.toZoned()
            val e = end?.toZoned() ?: s.plusHours(1)
            if (!e.isAfter(s)) return@withContext Prepared.Done(DeviceErrors.invalid("end deve venire dopo start"))
            startMs = s.toInstant().toEpochMilli(); endMs = e.toInstant().toEpochMilli(); tz = s.zone.id
            whenText = s.format(DAY_FMT) + ", " + s.format(TIME_FMT) + "–" +
                (if (e.toLocalDate() != s.toLocalDate()) e.format(DAY_FMT) + " " else "") + e.format(TIME_FMT)
        }
        val place = args.string("location")?.takeIf { it.isNotBlank() }?.let { " · $it" } ?: ""
        Prepared.Ready(
            JsonObject(
                args + mapOf(
                    "start_ms" to JsonPrimitive(startMs), "end_ms" to JsonPrimitive(endMs), "all_day" to JsonPrimitive(allDay),
                    "tz" to JsonPrimitive(tz), "calendar_id" to JsonPrimitive(cal.id), "title" to JsonPrimitive(title),
                ),
            ),
            "Aggiungo «$title» al calendario «${cal.name}»: $whenText$place",
        )
    }

    override suspend fun execute(args: JsonObject): DeviceToolResult = withContext(Dispatchers.IO) {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.WRITE_CALENDAR) != GRANTED) {
            return@withContext DeviceErrors.permissionRequired(DevicePermission.CALENDAR)
        }
        val calId = (args["calendar_id"] as? JsonPrimitive)?.long ?: return@withContext DeviceErrors.invalid("calendario non risolto")
        val values = ContentValues().apply {
            put(CalendarContract.Events.CALENDAR_ID, calId)
            put(CalendarContract.Events.TITLE, args.string("title"))
            put(CalendarContract.Events.DTSTART, (args["start_ms"] as JsonPrimitive).long)
            put(CalendarContract.Events.DTEND, (args["end_ms"] as JsonPrimitive).long)
            put(CalendarContract.Events.EVENT_TIMEZONE, args.string("tz") ?: IsoDateTime.DEFAULT_ZONE)
            put(CalendarContract.Events.ALL_DAY, if (args.string("all_day") == "true") 1 else 0)
            args.string("location")?.let { put(CalendarContract.Events.EVENT_LOCATION, it) }
            args.string("notes")?.let { put(CalendarContract.Events.DESCRIPTION, it) }
        }
        val uri = context.contentResolver.insert(CalendarContract.Events.CONTENT_URI, values)
            ?: return@withContext DeviceErrors.result(DeviceErrors.UNAVAILABLE, "il calendario non ha accettato l'evento")
        DeviceToolResult.ok(buildJsonObject {
            put("status", "creato")
            put("id", ContentUris.parseId(uri))
            put("title", args.string("title") ?: "")
        })
    }
}
