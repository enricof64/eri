// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.agenda

import android.Manifest
import android.content.ContentUris
import android.content.Context
import android.content.pm.PackageManager
import android.provider.CalendarContract
import androidx.core.content.ContextCompat
import io.github.enricof64.eri.shared.agenda.PhoneEvent
import java.time.Instant
import java.time.ZoneId
import java.time.ZoneOffset

/** A calendar synced on the phone (Exchange, Google, Samsung…). */
data class DeviceCalendar(val id: String, val name: String, val account: String)

/**
 * Reading the phone's calendars (CalendarContract). Only what the brief
 * needs: title, start, end, all-day, location, calendar name. Descriptions,
 * attendees and links are never read.
 */
object PhoneCalendars {
    fun canRead(context: Context): Boolean =
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) == PackageManager.PERMISSION_GRANTED

    fun list(context: Context): List<DeviceCalendar> {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED) {
            return emptyList()
        }
        val out = mutableListOf<DeviceCalendar>()
        context.contentResolver.query(
            CalendarContract.Calendars.CONTENT_URI,
            arrayOf(CalendarContract.Calendars._ID, CalendarContract.Calendars.CALENDAR_DISPLAY_NAME, CalendarContract.Calendars.ACCOUNT_NAME),
            "${CalendarContract.Calendars.VISIBLE} = 1", null, "${CalendarContract.Calendars.ACCOUNT_NAME}, ${CalendarContract.Calendars.CALENDAR_DISPLAY_NAME}",
        )?.use { c ->
            while (c.moveToNext()) out += DeviceCalendar(c.getLong(0).toString(), c.getString(1) ?: "Calendario", c.getString(2) ?: "")
        }
        return out
    }

    /** Events (instances, recurrences expanded) in [fromMs, toMs), with their calendar id. */
    fun events(context: Context, fromMs: Long, toMs: Long): List<Pair<String, PhoneEvent>> {
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALENDAR) != PackageManager.PERMISSION_GRANTED) {
            return emptyList()
        }
        val zone = runCatching { ZoneId.systemDefault() }.getOrDefault(ZoneId.of("Europe/Paris"))
        val uri = CalendarContract.Instances.CONTENT_URI.buildUpon().also {
            ContentUris.appendId(it, fromMs); ContentUris.appendId(it, toMs)
        }.build()
        val out = mutableListOf<Pair<String, PhoneEvent>>()
        context.contentResolver.query(
            uri,
            arrayOf(
                CalendarContract.Instances.CALENDAR_ID, CalendarContract.Instances.TITLE, CalendarContract.Instances.BEGIN,
                CalendarContract.Instances.END, CalendarContract.Instances.ALL_DAY, CalendarContract.Instances.EVENT_LOCATION,
                CalendarContract.Instances.CALENDAR_DISPLAY_NAME,
            ),
            "${CalendarContract.Instances.VISIBLE} = 1", null, "${CalendarContract.Instances.BEGIN} ASC",
        )?.use { c ->
            while (c.moveToNext()) {
                val allDay = c.getInt(4) == 1
                // all-day events are stored at UTC midnight: only the date counts
                fun fmt(ms: Long) = if (allDay) Instant.ofEpochMilli(ms).atZone(ZoneOffset.UTC).toLocalDate().toString()
                else Instant.ofEpochMilli(ms).atZone(zone).toOffsetDateTime().toString()
                out += c.getLong(0).toString() to PhoneEvent(
                    title = (c.getString(1) ?: "").ifBlank { "(senza titolo)" }.take(160),
                    start = fmt(c.getLong(2)),
                    end = fmt(c.getLong(3)),
                    allDay = allDay,
                    location = c.getString(5)?.takeIf { it.isNotBlank() }?.take(120),
                    calendar = c.getString(6)?.take(60),
                )
            }
        }
        return out
    }
}
