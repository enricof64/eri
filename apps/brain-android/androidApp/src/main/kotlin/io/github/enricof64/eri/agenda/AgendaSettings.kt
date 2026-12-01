// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.agenda

import android.content.Context
import android.content.SharedPreferences
import androidx.core.content.edit
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.agenda.AgendaPlan
import io.github.enricof64.eri.shared.net.AgendaApi
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileBinding
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/**
 * ERI Agenda on the phone (SharedPreferences: no secrets, no events).
 *
 * - [phoneUpload]: the person lets the app send the ticked calendars' events
 *   for the morning brief (also `phone_calendar` on the server);
 * - [calendarIds]: the phone calendars ticked (CalendarContract ids). They
 *   are also the ONLY calendars the `calendar_events` phone tool reads when
 *   the set is not empty;
 * - [time]/[days]: a copy of the brief's time and days (server prefs), so the
 *   upload can be scheduled without a network call;
 * - [profileId]: the profile the upload goes to (bound when it is turned on,
 *   never «the active one» by fallback — same rule as the calls).
 */
class AgendaSettings private constructor(context: Context) {
    private val prefs: SharedPreferences = context.applicationContext.getSharedPreferences("brain_agenda", Context.MODE_PRIVATE)
    private val _changes = MutableStateFlow(0L)
    val changes: StateFlow<Long> = _changes.asStateFlow()
    private fun bump() { _changes.value = _changes.value + 1 }

    var phoneUpload: Boolean
        get() = prefs.getBoolean("phone_upload", false)
        set(v) { prefs.edit { putBoolean("phone_upload", v) }; bump() }

    var calendarIds: Set<String>
        get() = prefs.getStringSet("calendar_ids", emptySet())?.toSet() ?: emptySet()
        set(v) { prefs.edit { putStringSet("calendar_ids", v.toSet()) }; bump() }

    var time: String
        get() = prefs.getString("time", null) ?: "08:30"
        set(v) { prefs.edit { putString("time", v) }; bump() }

    var days: List<Int>
        get() = prefs.getString("days", null)?.split(",")?.mapNotNull { it.toIntOrNull() } ?: AgendaPlan.ALL_DAYS
        set(v) { prefs.edit { putString("days", v.joinToString(",")) }; bump() }

    var profileId: String?
        get() = prefs.getString("profile_id", null)
        set(v) { prefs.edit { putString("profile_id", v) }; bump() }

    /** What the next upload is scheduled for («time|days»): rescheduled only when it changes. */
    var scheduledKey: String?
        get() = prefs.getString("scheduled_key", null)
        set(v) { prefs.edit { putString("scheduled_key", v) } }

    var lastUploadAt: Long
        get() = prefs.getLong("last_upload", 0L)
        set(v) { prefs.edit { putLong("last_upload", v) }; bump() }

    /** Readable outcome of the last run («3 eventi inviati», «permesso mancante»…). */
    var lastUploadResult: String?
        get() = prefs.getString("last_upload_result", null)
        set(v) { prefs.edit { putString("last_upload_result", v) }; bump() }

    companion object {
        @Volatile private var instance: AgendaSettings? = null
        fun get(context: Context): AgendaSettings =
            instance ?: synchronized(this) { instance ?: AgendaSettings(context).also { instance = it } }

        /** The bound profile, or the sole profile of the phone; null with several and none bound. */
        fun profile(context: Context): Profile? {
            val st = context.container.profiles.state.value
            return ProfileBinding.ownerOf(st, get(context).profileId)
        }

        suspend fun api(context: Context, p: Profile? = profile(context)): AgendaApi? {
            p ?: return null
            val token = context.container.profiles.token(p.id) ?: return null
            return AgendaApi(p.serverUrl, token, context.container.http)
        }
    }
}
