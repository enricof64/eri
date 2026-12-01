// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.device

import android.content.Context
import io.github.enricof64.eri.agenda.AgendaSettings
import io.github.enricof64.eri.assist.device.CalendarCreateTool
import io.github.enricof64.eri.assist.device.CalendarEventsTool
import io.github.enricof64.eri.assist.device.CallTool
import io.github.enricof64.eri.assist.device.ContactsSearchTool
import io.github.enricof64.eri.assist.device.MediaControlTool
import io.github.enricof64.eri.assist.device.NavigateTool
import io.github.enricof64.eri.assist.device.OpenAppTool
import io.github.enricof64.eri.assist.device.ReadNotificationsTool
import io.github.enricof64.eri.assist.device.SendSmsTool
import io.github.enricof64.eri.assist.device.SetAlarmTool
import io.github.enricof64.eri.assist.device.SetTimerTool
import io.github.enricof64.eri.assist.device.SetVolumeTool
import io.github.enricof64.eri.assist.location.AndroidLocationSource
import io.github.enricof64.eri.assist.location.LocationSharePrefs
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.device.CurrentLocationTool
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.PhoneLocationReader
import io.github.enricof64.eri.shared.device.PhoneTools

// Il Device Agent di Second Brain. Gli strumenti stanno in core/assist
// (io.github.enricof64.eri.assist.device, condivisi con ERI Chat in auto, SPEC §172),
// tranne «Non disturbare» e la torcia (SystemTools.kt qui accanto); le definizioni
// in shared/device/PhoneTools.kt.

/**
 * Il Device Agent Android. L'ordine è quello annunciato al server nel `hello`
 * e DEVE restare stabile (cache del prompt): prima i tre di P0, poi quelli di
 * P2 nell'ordine di [PhoneTools.ORDER]; uno nuovo si aggiunge in coda.
 */
fun androidDeviceAgent(context: Context): DeviceAgent {
    val p2: Map<String, DeviceTool> = listOf(
        ContactsSearchTool(context), SendSmsTool(context), CallTool(context, io.github.enricof64.eri.BuildConfig.PHONE_PACKAGE),
        CalendarEventsTool(context) { AgendaSettings.get(context).calendarIds.mapNotNull { it.toLongOrNull() } },
        CalendarCreateTool(context), NavigateTool(context),
        MediaControlTool(context), SetVolumeTool(context), DndTool(context), FlashlightTool(context),
        ReadNotificationsTool(context, BrainNotificationListener::class.java),
    ).associateBy { it.name }
    return DeviceAgent(
        listOf(SetTimerTool(context), SetAlarmTool(context), OpenAppTool(context)) +
            PhoneTools.ORDER.map { def -> p2[def.name] ?: error("strumento P2 senza implementazione: ${def.name}") } +
            // SPEC §40, in coda: chiesto solo dal server, mai offerto al modello
            currentLocationTool(context),
    )
}

/**
 * `current_location` (SPEC §40) for the Assist: the platform LocationManager,
 * the active profile's «Condividi la posizione con ERI» switch. A missing
 * permission is not asked here (the Assist may be over the lock screen): the
 * answer is `permission_required` and the Assist shows its «Consenti» chip.
 * The Assist runs only with its UI on screen; the permission is «while
 * using the app», so Android itself refuses a read from the background.
 */
fun currentLocationTool(context: Context): CurrentLocationTool {
    val app = context.applicationContext
    return CurrentLocationTool(
        reader = PhoneLocationReader(AndroidLocationSource(app), nowMs = { System.currentTimeMillis() }),
        enabled = { LocationSharePrefs(app).enabled(app.container.profiles.state.value.active?.id) },
    )
}

/**
 * Second Brain's notification listener (declared in its manifest under this
 * exact name: the access the person granted is tied to it). The logic is the
 * shared [EriNotificationListener].
 */
class BrainNotificationListener : io.github.enricof64.eri.assist.device.EriNotificationListener()
