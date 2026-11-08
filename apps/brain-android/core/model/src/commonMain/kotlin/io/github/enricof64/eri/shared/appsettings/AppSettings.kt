package io.github.enricof64.eri.shared.appsettings

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonPrimitive

// SPEC brain-assist §182: the apps' settings that are the person's choice live on the
// server (`GET/PUT /v1/app/settings`), edited on the web first and here in parity. The
// phone keeps a copy for offline use and pushes its own changes (and, once, the values
// it had before the server knew them).

/** The person's app settings. In a PUT, a null field is left out (BrainJson: explicitNulls = false) = unchanged. */
@Serializable
data class AppSettingsValues(
    /** `jarvis` | `ehi-eri` (VoicePacks.WAKE_WORDS ids). */
    @SerialName("wake_phrase") val wakePhrase: String? = null,
    /** 0..1, on top of the stream volume. */
    @SerialName("earcon_volume") val earconVolume: Float? = null,
    @SerialName("earcon_mute_in_dnd") val earconMuteInDnd: Boolean? = null,
    @SerialName("calls_wifi_only") val callsWifiOnly: Boolean? = null,
    /** Package patterns whose screen the Assist never sends (ExcludedApps). */
    @SerialName("screen_excluded_apps") val screenExcludedApps: List<String>? = null,
)

/** `GET /v1/app/settings`. */
@Serializable
data class AppSettingsView(
    val settings: AppSettingsValues = AppSettingsValues(),
    /** The fields the person has actually set (the rest are the server's defaults). */
    val stored: List<String> = emptyList(),
)

/** `PUT /v1/app/settings/devices/{id}`: this phone's device-bound settings, listed read-only on the web. */
@Serializable
data class DeviceSettingsReport(
    val label: String = "",
    val app: String = "",
    val local: Map<String, JsonPrimitive> = emptyMap(),
)

object AppSettingsFields {
    const val WAKE_PHRASE = "wake_phrase"
    const val EARCON_VOLUME = "earcon_volume"
    const val EARCON_MUTE_IN_DND = "earcon_mute_in_dnd"
    const val CALLS_WIFI_ONLY = "calls_wifi_only"
    const val SCREEN_EXCLUDED_APPS = "screen_excluded_apps"
    val ALL = setOf(WAKE_PHRASE, EARCON_VOLUME, EARCON_MUTE_IN_DND, CALLS_WIFI_ONLY, SCREEN_EXCLUDED_APPS)
}

/**
 * What one sync does, decided without Android (unit-tested):
 *
 * - [push]: the fields this phone sends — the ones changed here and not yet accepted by
 *   the server ([dirty]) plus, the first time, those it has a value for that the server
 *   has never stored (the migration from SharedPreferences);
 * - [apply]: the server's values to write into the phone's stores — every stored field
 *   except those just pushed (the push answer is applied the same way, so a server-side
 *   normalisation comes back).
 */
object AppSettingsPlan {
    fun push(view: AppSettingsView, dirty: Set<String>, localSet: Set<String>): Set<String> =
        (dirty + (localSet - view.stored.toSet())).intersect(AppSettingsFields.ALL)

    fun patch(local: AppSettingsValues, fields: Set<String>) = AppSettingsValues(
        wakePhrase = local.wakePhrase.takeIf { AppSettingsFields.WAKE_PHRASE in fields },
        earconVolume = local.earconVolume?.coerceIn(0f, 1f).takeIf { AppSettingsFields.EARCON_VOLUME in fields },
        earconMuteInDnd = local.earconMuteInDnd.takeIf { AppSettingsFields.EARCON_MUTE_IN_DND in fields },
        callsWifiOnly = local.callsWifiOnly.takeIf { AppSettingsFields.CALLS_WIFI_ONLY in fields },
        screenExcludedApps = local.screenExcludedApps.takeIf { AppSettingsFields.SCREEN_EXCLUDED_APPS in fields },
    )

    /** The server's values for the stored fields, minus [except]; null = leave the phone's value. */
    fun apply(view: AppSettingsView, except: Set<String> = emptySet()): AppSettingsValues {
        val take = view.stored.toSet() - except
        val s = view.settings
        return AppSettingsValues(
            wakePhrase = s.wakePhrase.takeIf { AppSettingsFields.WAKE_PHRASE in take },
            earconVolume = s.earconVolume?.coerceIn(0f, 1f).takeIf { AppSettingsFields.EARCON_VOLUME in take },
            earconMuteInDnd = s.earconMuteInDnd.takeIf { AppSettingsFields.EARCON_MUTE_IN_DND in take },
            callsWifiOnly = s.callsWifiOnly.takeIf { AppSettingsFields.CALLS_WIFI_ONLY in take },
            screenExcludedApps = s.screenExcludedApps.takeIf { AppSettingsFields.SCREEN_EXCLUDED_APPS in take },
        )
    }
}
