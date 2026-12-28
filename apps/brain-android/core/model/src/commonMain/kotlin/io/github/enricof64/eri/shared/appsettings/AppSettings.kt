// SPDX-License-Identifier: MPL-2.0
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
    /** `eri` | `ehi-eri` (VoicePacks.WAKE_WORDS ids). */
    @SerialName("wake_phrase") val wakePhrase: String? = null,
    /** 0..1, on top of the stream volume. */
    @SerialName("earcon_volume") val earconVolume: Float? = null,
    @SerialName("earcon_mute_in_dnd") val earconMuteInDnd: Boolean? = null,
    @SerialName("calls_wifi_only") val callsWifiOnly: Boolean? = null,
    /** Package patterns whose screen the Assist never sends (ExcludedApps). */
    @SerialName("screen_excluded_apps") val screenExcludedApps: List<String>? = null,
    // §182.5 — the other apps' preferences.
    /** `system` | `light` | `dark`: every app (ThemeSettings). */
    val theme: String? = null,
    /** `auto` | `private` (VoicePreference, lowercase). */
    @SerialName("voice_offline_mode") val voiceOfflineMode: String? = null,
    /** `auto` (the phone's language) | `it` | `fr` | `en` (VoiceLang codes). */
    @SerialName("voice_offline_lang") val voiceOfflineLang: String? = null,
    @SerialName("voice_offline_wifi_only") val voiceOfflineWifiOnly: Boolean? = null,
    @SerialName("chat_focus_portrait") val chatFocusPortrait: Boolean? = null,
    @SerialName("chat_focus_landscape") val chatFocusLandscape: Boolean? = null,
    @SerialName("chat_gallery_resume_last") val chatGalleryResumeLast: Boolean? = null,
    /** `small` | `normal` | `large` (ERI Note TextSize, lowercase). */
    @SerialName("notes_text_size") val notesTextSize: String? = null,
    @SerialName("notes_eri_reads") val notesEriReads: Boolean? = null,
    @SerialName("notes_list_hidden") val notesListHidden: Boolean? = null,
    /** ERI Phone (§189): number match key (last 9 digits) → `cell` | `whatsapp` | `whatsapp_business` | `whatsapp_ask`. Sent whole. */
    @SerialName("phone_contact_channels") val phoneContactChannels: Map<String, String>? = null,
    /** ERI Phone (§189.12): look unknown numbers up online (opt-in). */
    @SerialName("phone_spam_lookup") val phoneSpamLookup: Boolean? = null,
    /** ERI Phone (§189.20): «Rifiuta con messaggio» texts, ≤ 5; empty = the app's own. */
    @SerialName("phone_reply_templates") val phoneReplyTemplates: List<String>? = null,
    /** ERI Chat: «Let the assistant call me for urgent things» (docs/operate/urgent-call.md), opt-in. */
    @SerialName("urgent_call_enabled") val urgentCallEnabled: Boolean? = null,
    /** «Let <assistant> call me» (SPEC 1006): the assistant may phone this person's ERI Phone. Off by default, on the server. */
    @SerialName("assistant_calls_enabled") val assistantCallsEnabled: Boolean? = null,
    /** «Contact card» (SPEC 1005): the server keeps the assistant as a contact card in the person's contacts. Off by default. */
    @SerialName("assistant_contact_enabled") val assistantContactEnabled: Boolean? = null,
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
    const val THEME = "theme"
    const val VOICE_OFFLINE_MODE = "voice_offline_mode"
    const val VOICE_OFFLINE_LANG = "voice_offline_lang"
    const val VOICE_OFFLINE_WIFI_ONLY = "voice_offline_wifi_only"
    const val CHAT_FOCUS_PORTRAIT = "chat_focus_portrait"
    const val CHAT_FOCUS_LANDSCAPE = "chat_focus_landscape"
    const val CHAT_GALLERY_RESUME_LAST = "chat_gallery_resume_last"
    const val NOTES_TEXT_SIZE = "notes_text_size"
    const val NOTES_ERI_READS = "notes_eri_reads"
    const val NOTES_LIST_HIDDEN = "notes_list_hidden"
    const val PHONE_CONTACT_CHANNELS = "phone_contact_channels"
    const val PHONE_SPAM_LOOKUP = "phone_spam_lookup"
    const val PHONE_REPLY_TEMPLATES = "phone_reply_templates"
    const val URGENT_CALL_ENABLED = "urgent_call_enabled"
    const val ASSISTANT_CALLS_ENABLED = "assistant_calls_enabled"
    const val ASSISTANT_CONTACT_ENABLED = "assistant_contact_enabled"
    val ALL = setOf(
        WAKE_PHRASE, EARCON_VOLUME, EARCON_MUTE_IN_DND, CALLS_WIFI_ONLY, SCREEN_EXCLUDED_APPS,
        THEME, VOICE_OFFLINE_MODE, VOICE_OFFLINE_LANG, VOICE_OFFLINE_WIFI_ONLY,
        CHAT_FOCUS_PORTRAIT, CHAT_FOCUS_LANDSCAPE, CHAT_GALLERY_RESUME_LAST,
        NOTES_TEXT_SIZE, NOTES_ERI_READS, NOTES_LIST_HIDDEN, PHONE_CONTACT_CHANNELS, PHONE_SPAM_LOOKUP, PHONE_REPLY_TEMPLATES,
        URGENT_CALL_ENABLED, ASSISTANT_CALLS_ENABLED, ASSISTANT_CONTACT_ENABLED,
    )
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

    fun patch(local: AppSettingsValues, fields: Set<String>) = only(local, fields)

    /** The server's values for the stored fields, minus [except]; null = leave the phone's value. */
    fun apply(view: AppSettingsView, except: Set<String> = emptySet()): AppSettingsValues =
        only(view.settings, view.stored.toSet() - except)

    /** [v] with every field not in [take] set to null (the volume kept in 0..1). */
    private fun only(v: AppSettingsValues, take: Set<String>): AppSettingsValues {
        fun <T> T.ifIn(field: String): T? = takeIf { field in take }
        return AppSettingsValues(
            wakePhrase = v.wakePhrase.ifIn(AppSettingsFields.WAKE_PHRASE),
            earconVolume = v.earconVolume?.coerceIn(0f, 1f).ifIn(AppSettingsFields.EARCON_VOLUME),
            earconMuteInDnd = v.earconMuteInDnd.ifIn(AppSettingsFields.EARCON_MUTE_IN_DND),
            callsWifiOnly = v.callsWifiOnly.ifIn(AppSettingsFields.CALLS_WIFI_ONLY),
            screenExcludedApps = v.screenExcludedApps.ifIn(AppSettingsFields.SCREEN_EXCLUDED_APPS),
            theme = v.theme.ifIn(AppSettingsFields.THEME),
            voiceOfflineMode = v.voiceOfflineMode.ifIn(AppSettingsFields.VOICE_OFFLINE_MODE),
            voiceOfflineLang = v.voiceOfflineLang.ifIn(AppSettingsFields.VOICE_OFFLINE_LANG),
            voiceOfflineWifiOnly = v.voiceOfflineWifiOnly.ifIn(AppSettingsFields.VOICE_OFFLINE_WIFI_ONLY),
            chatFocusPortrait = v.chatFocusPortrait.ifIn(AppSettingsFields.CHAT_FOCUS_PORTRAIT),
            chatFocusLandscape = v.chatFocusLandscape.ifIn(AppSettingsFields.CHAT_FOCUS_LANDSCAPE),
            chatGalleryResumeLast = v.chatGalleryResumeLast.ifIn(AppSettingsFields.CHAT_GALLERY_RESUME_LAST),
            notesTextSize = v.notesTextSize.ifIn(AppSettingsFields.NOTES_TEXT_SIZE),
            notesEriReads = v.notesEriReads.ifIn(AppSettingsFields.NOTES_ERI_READS),
            notesListHidden = v.notesListHidden.ifIn(AppSettingsFields.NOTES_LIST_HIDDEN),
            phoneContactChannels = v.phoneContactChannels.ifIn(AppSettingsFields.PHONE_CONTACT_CHANNELS),
            phoneSpamLookup = v.phoneSpamLookup.ifIn(AppSettingsFields.PHONE_SPAM_LOOKUP),
            phoneReplyTemplates = v.phoneReplyTemplates.ifIn(AppSettingsFields.PHONE_REPLY_TEMPLATES),
            urgentCallEnabled = v.urgentCallEnabled.ifIn(AppSettingsFields.URGENT_CALL_ENABLED),
            assistantCallsEnabled = v.assistantCallsEnabled.ifIn(AppSettingsFields.ASSISTANT_CALLS_ENABLED),
            assistantContactEnabled = v.assistantContactEnabled.ifIn(AppSettingsFields.ASSISTANT_CONTACT_ENABLED),
        )
    }
}
