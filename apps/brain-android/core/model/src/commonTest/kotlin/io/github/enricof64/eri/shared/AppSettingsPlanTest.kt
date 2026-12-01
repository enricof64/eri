// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.appsettings.AppSettingsFields as F
import io.github.enricof64.eri.shared.appsettings.AppSettingsPlan
import io.github.enricof64.eri.shared.appsettings.AppSettingsValues
import io.github.enricof64.eri.shared.appsettings.AppSettingsView
import io.github.enricof64.eri.shared.appsettings.DeviceSettingsReport
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AppSettingsPlanTest {
    private val server = AppSettingsView(
        settings = AppSettingsValues("ehi-eri", 0.6f, false, true, listOf("fr.lcl.*")),
        stored = listOf(F.WAKE_PHRASE, F.EARCON_VOLUME),
    )

    @Test fun firstRunPushesOnlyWhatTheServerDoesNotHave() {
        // the phone had a volume and a wifi choice; the server already stores the volume
        val push = AppSettingsPlan.push(server, dirty = emptySet(), localSet = setOf(F.EARCON_VOLUME, F.CALLS_WIFI_ONLY))
        assertEquals(setOf(F.CALLS_WIFI_ONLY), push)
    }

    @Test fun dirtyFieldsArePushedEvenIfStored() {
        assertEquals(setOf(F.WAKE_PHRASE), AppSettingsPlan.push(server, setOf(F.WAKE_PHRASE), emptySet()))
        assertTrue(AppSettingsPlan.push(server, setOf("unknown"), emptySet()).isEmpty())
    }

    @Test fun patchCarriesOnlyThePushedFields() {
        val local = AppSettingsValues("jarvis", 1.5f, true, false, emptyList())
        val p = AppSettingsPlan.patch(local, setOf(F.EARCON_VOLUME, F.SCREEN_EXCLUDED_APPS))
        assertEquals(AppSettingsValues(earconVolume = 1f, screenExcludedApps = emptyList()), p)
        // nulls are left out of the JSON: the server keeps the other fields as they are
        assertEquals("""{"earcon_volume":1.0,"screen_excluded_apps":[]}""", BrainJson.encodeToString(AppSettingsValues.serializer(), p))
    }

    @Test fun applyTakesOnlyStoredFields() {
        val a = AppSettingsPlan.apply(server)
        assertEquals("ehi-eri", a.wakePhrase)
        assertEquals(0.6f, a.earconVolume)
        assertNull(a.earconMuteInDnd)   // not stored: the server's default does not overwrite the phone
        assertNull(a.screenExcludedApps)
        assertNull(AppSettingsPlan.apply(server, except = setOf(F.WAKE_PHRASE)).wakePhrase)
    }

    @Test fun viewDecodesTolerantly() {
        val v = BrainJson.decodeFromString(
            AppSettingsView.serializer(),
            """{"settings":{"wake_phrase":"jarvis","earcon_volume":0.35,"future":1},"stored":["wake_phrase"],"devices":[]}""",
        )
        assertEquals("jarvis", v.settings.wakePhrase)
        assertEquals(listOf("wake_phrase"), v.stored)
    }

    @Test fun deviceReportEncodesScalars() {
        val r = DeviceSettingsReport("Phone", "brain", mapOf("wake_word_on" to JsonPrimitive(true)))
        assertEquals("""{"label":"Phone","app":"brain","local":{"wake_word_on":true}}""",
            BrainJson.encodeToString(DeviceSettingsReport.serializer(), r))
    }

    @Test fun otherAppsFieldsPushedAndApplied() {
        // §182.5: theme, offline voice, ERI Chat and ERI Note preferences ride the same plan
        val view = AppSettingsView(
            settings = AppSettingsValues(theme = "dark", notesTextSize = "large", chatFocusPortrait = true, voiceOfflineLang = "fr"),
            stored = listOf(F.THEME, F.NOTES_TEXT_SIZE, F.VOICE_OFFLINE_LANG),
        )
        assertEquals(setOf(F.CHAT_FOCUS_PORTRAIT, F.NOTES_ERI_READS),
            AppSettingsPlan.push(view, dirty = emptySet(), localSet = setOf(F.THEME, F.CHAT_FOCUS_PORTRAIT, F.NOTES_ERI_READS)))
        val a = AppSettingsPlan.apply(view, except = setOf(F.VOICE_OFFLINE_LANG))
        assertEquals("dark", a.theme)
        assertEquals("large", a.notesTextSize)
        assertNull(a.chatFocusPortrait)     // not stored
        assertNull(a.voiceOfflineLang)      // dirty here
        val p = AppSettingsPlan.patch(AppSettingsValues(theme = "light", notesListHidden = true, voiceOfflineWifiOnly = false),
            setOf(F.THEME, F.VOICE_OFFLINE_WIFI_ONLY))
        assertEquals("""{"theme":"light","voice_offline_wifi_only":false}""", BrainJson.encodeToString(AppSettingsValues.serializer(), p))
    }

    @Test fun phoneChannelsTravelAsOneMap() {
        val local = AppSettingsValues(theme = "dark", phoneContactChannels = mapOf("612345678" to "whatsapp_business"))
        val p = AppSettingsPlan.patch(local, setOf(F.PHONE_CONTACT_CHANNELS))
        assertEquals("""{"phone_contact_channels":{"612345678":"whatsapp_business"}}""", BrainJson.encodeToString(AppSettingsValues.serializer(), p))
        val view = BrainJson.decodeFromString(AppSettingsView.serializer(),
            """{"settings":{"phone_contact_channels":{"311234567":"whatsapp"}},"stored":["phone_contact_channels"]}""")
        assertEquals(mapOf("311234567" to "whatsapp"), AppSettingsPlan.apply(view).phoneContactChannels)
    }
}
