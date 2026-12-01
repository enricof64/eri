// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.prefs.LinkedApp
import io.github.enricof64.eri.shared.prefs.MemoryAccessView
import io.github.enricof64.eri.shared.prefs.NotifyPrefsView
import io.github.enricof64.eri.shared.prefs.PaidModelRow
import io.github.enricof64.eri.shared.prefs.PrefsPatch
import io.github.enricof64.eri.shared.prefs.ProactiveEvent
import io.github.enricof64.eri.shared.prefs.ProactivePrefsView
import io.github.enricof64.eri.shared.prefs.hhmm
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// SPEC brain-assist §188: the person's server settings in the apps. Fictional data only.
class PersonPrefsTest {
    private fun j(s: String) = BrainJson.parseToJsonElement(s) as JsonObject

    @Test fun patchMergesNestedObjectsOneLevel() {
        val view = j("""{"categories":{"alert":"both","job":"push"},"briefing_time":"08:30","x":1}""")
        val out = PrefsPatch.apply(view, NotifyPrefsView.channelPatch("job", "whatsapp"))
        assertEquals(j("""{"categories":{"alert":"both","job":"whatsapp"},"briefing_time":"08:30","x":1}"""), out)
        assertEquals("09:00", (PrefsPatch.apply(out, PrefsPatch.field("briefing_time", "09:00"))["briefing_time"] as kotlinx.serialization.json.JsonPrimitive).content)
        // two offline edits become one pending patch, the later wins
        val pending = PrefsPatch.merge(ProactivePrefsView.source("mail", true), PrefsPatch.merge(null, j("""{"sources":{"calendar":true},"enabled":false}""")))
        assertEquals(j("""{"sources":{"mail":true,"calendar":true},"enabled":false}"""), pending)
    }

    @Test fun notifyPrefs() {
        val v = NotifyPrefsView.parse(j("""{"categories":{"briefing":"push","alert":"both","job":"carrier-pigeon"},
            "defaults":{"reminder":"push"},"category_names":["briefing","reminder","alert","job"],"channels":["push","whatsapp","both"],
            "briefing_time":"07:45","briefing_enabled":false,"available":{"push":true,"whatsapp":false},
            "push_apps":{"brain":1,"notes":2}}"""))
        assertEquals(listOf("briefing" to "push", "reminder" to "push", "alert" to "both", "job" to "push"), v.categories)
        assertEquals("07:45", v.briefingTime)
        assertFalse(v.briefingEnabled)
        assertTrue(v.pushAvailable)
        assertFalse(v.whatsappAvailable)
        assertEquals(mapOf("brain" to 1, "notes" to 2), v.pushApps)
        assertEquals("08:30", NotifyPrefsView.parse(j("""{"briefing_time":"25:00"}""")).briefingTime)
    }

    @Test fun proactivePrefsHideInfraForOthers() {
        val d = """{"enabled":true,"sources":{"infra":true,"mail":true},"digest_time":"19:00","quiet_start":"23:00",
            "budget_hour":4,"budget_day":12,"vip_senders":["a@example.com","@example.org"],"server_enabled":true"""
        val other = ProactivePrefsView.parse(j("$d,\"infra_owner\":false}"))
        assertEquals(listOf("mail" to true, "documents" to false, "calendar" to false), other.sources)
        assertEquals(2, other.listSizes["vip_senders"])
        assertEquals("23:00", other.quietStart)
        assertEquals("07:30", other.quietEnd)
        val owner = ProactivePrefsView.parse(j("$d,\"infra_owner\":true}"))
        assertEquals("infra" to true, owner.sources.first())
    }

    @Test fun proactiveEventsNewestFirstAndWhatCanBeAcceptedHere() {
        val rows = ProactiveEvent.parseDay(j("""{"events":[
            {"id":"a","source":"mail","title":"Invoice","status":"notified","created":100,"action":{"kind":"reply","state":"pending","subject":"Re: invoice"}},
            {"id":"b","source":"documents","title":"Deadline","status":"notified","created":200.5,"count":2,"action":{"kind":"reminder","state":"pending","summary":"Pay by Friday"}},
            {"id":"c","source":"calendar","title":"Dentist","status":"digest","created":150},
            {"source":"mail"}]}"""))
        assertEquals(listOf("b", "c", "a"), rows.map { it.id })
        assertTrue(rows[0].acceptHere)
        assertEquals("Pay by Friday", rows[0].actionSummary)
        assertTrue(rows[2].pending)
        assertFalse(rows[2].acceptHere)
        assertFalse(rows[1].pending)
    }

    @Test fun paidModelsAccessAndLinkedApps() {
        val m = PaidModelRow.parse(j("""{"providers":[{"id":"p1","label":"Acme AI","kind":"openai"}],
            "models":[{"id":"p1/model-a","provider_id":"p1","upstream":"model-a","label":"","enabled":true,"synced":false,"last_error":"down"}]}"""))
        assertEquals(PaidModelRow("p1/model-a", "model-a", "Acme AI", enabled = true, synced = false, error = "down"), m.single())
        val a = MemoryAccessView.parse(j("""{"is_admin":false,"user_id":"alice",
            "scopes":[{"id":"alice","display_name":"Alice","readers":["alice","bob"]},{"id":"alice-agents","display_name":"Alice's agents","readers":[]}],
            "can_read":[{"id":"alice","display_name":"Alice","via":"self"},{"id":"family","display_name":"Family","via":"member"}],
            "spaces":[{"space_id":"ws_1","name":"Acme Care","role":"admin"}]}"""))
        assertEquals(listOf("Alice" to listOf("bob"), "Alice's agents" to emptyList()), a.mine)
        assertEquals(listOf("Alice" to "self", "Family" to "member"), a.canRead)
        assertEquals(listOf("Acme Care" to "admin"), a.spaces)
        assertTrue(MemoryAccessView.parse(j("""{"is_admin":true,"scopes":[{"id":"bob","readers":[]}]}""")).mine.isEmpty())
        val l = LinkedApp.parse(j("""{"apps":[{"id":3,"name":"app-alice-pixel","device":"pixel","expires_at":"2027-01-01T00:00:00"},{"name":"x"}]}"""))
        assertEquals(listOf(LinkedApp(3, "pixel", "2027-01-01")), l)
    }

    @Test fun clockText() {
        assertEquals("07:05", hhmm(7, 5))
        assertEquals("23:59", hhmm(30, 99))
    }
}
