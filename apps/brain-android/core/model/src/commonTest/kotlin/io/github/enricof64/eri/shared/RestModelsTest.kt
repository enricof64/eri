// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.ActionResultRequest
import io.github.enricof64.eri.shared.model.AssistContext
import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.model.AssistResponse
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Contact
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.Me
import io.github.enricof64.eri.shared.model.Memory
import io.github.enricof64.eri.shared.model.Risk
import io.github.enricof64.eri.shared.model.TodayParser
import io.github.enricof64.eri.shared.model.extractList
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class RestModelsTest {

    @Test fun meScopeAsString() {
        val me = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"alice","scope":"alice+family","display_name":"Alice","persona":"…"}""")
        assertEquals(listOf("alice", "family"), me.scopeUsers)
        assertEquals("Alice", me.displayName)
    }

    @Test fun meScopeAsListOrMissing() {
        val a = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"bob","scope":["bob","family"]}""")
        assertEquals(listOf("bob", "family"), a.scopeUsers)
        val b = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"bob"}""")
        assertEquals(listOf("bob"), b.scopeUsers)
    }

    @Test fun assistRequestFirstTurnHasNoSessionId() {
        val o = BrainJson.parseToJsonElement(
            BrainJson.encodeToString(AssistRequest.serializer(), AssistRequest(text = "ciao", context = AssistContext(timezone = "Europe/Rome"))),
        ).jsonObject
        assertFalse("session_id" in o)
        assertEquals("ciao", o["text"]!!.jsonPrimitive.content)
        assertEquals("Europe/Rome", o["context"]!!.jsonObject["timezone"]!!.jsonPrimitive.content)
        assertFalse("device_tools" in o); assertFalse("model" in o)
    }

    @Test fun assistResponse() {
        val r = BrainJson.decodeFromString(
            AssistResponse.serializer(),
            """{"session_id":"s1","text":"Fatto.","device_actions":[{"id":"a1","name":"set_timer","args":{"seconds":180},"risk":"low"}],"timings":{"llm_total":800,"total":950,"tools":[]}}""",
        )
        assertEquals("s1", r.sessionId); assertEquals("Fatto.", r.text)
        val a = r.deviceActions.single()
        assertEquals("set_timer", a.name); assertEquals(Risk.LOW, a.risk); assertEquals("180", a.args["seconds"]!!.jsonPrimitive.content)
        assertEquals(950.0, r.timings?.total); assertNull(r.timings?.stt)
    }

    /** La forma che il server P0 manda davvero (letta da brain-assist/assist/orchestrator.py). */
    @Test fun assistResponseAsTheServerSendsIt() {
        val r = BrainJson.decodeFromString(
            AssistResponse.serializer(),
            """{"session_id":"s1","text":"Ciao","device_actions":[],"awaiting":["c1"],
               "timings":{"route":0.4,"model":"eri-tastiera","tools_offered":["ask_brain"],
               "llm":[{"ms":640,"first_token_ms":null,"usage":{}}],
               "tools":[{"name":"ask_brain","ms":210.5,"ok":true,"prefetch":true},{"name":"x","ms":null,"ok":false}],
               "prefetch":211.0,"llm_total":640,"steps":1,"total":905}}""",
        )
        val t = r.timings!!
        assertEquals("eri-tastiera", t.model); assertEquals(1, t.steps); assertEquals(640.0, t.llmTotal)
        assertEquals(905.0, t.total); assertNull(t.llmFirstToken)
        assertEquals(210.5, t.tools[0].ms); assertNull(t.tools[1].ms)
    }

    @Test fun assistResponseMinimal() {
        val r = BrainJson.decodeFromString(AssistResponse.serializer(), """{"text":"ok"}""")
        assertTrue(r.deviceActions.isEmpty()); assertNull(r.timings)
    }

    @Test fun actionResultRequest() {
        val o = BrainJson.parseToJsonElement(
            BrainJson.encodeToString(ActionResultRequest.serializer(), ActionResultRequest("s1", "a1", true, JsonPrimitive("ok"))),
        ).jsonObject
        assertEquals("s1", o["session_id"]!!.jsonPrimitive.content)
        assertEquals("a1", o["id"]!!.jsonPrimitive.content)
        assertFalse("error" in o)
    }

    @Test fun numericAndStringIds() {
        val m = BrainJson.decodeFromString(Memory.serializer(), """{"id":"a-b","memory":"x","metadata":{"category":"homelab"}}""")
        assertEquals("a-b", m.id)
        val c = BrainJson.decodeFromString(Contact.serializer(), """{"id":42,"complete_name":"Bob R."}""")
        assertEquals("42", c.id); assertEquals("Bob R.", c.label)
        val t = BrainJson.decodeFromString(BrainTask.serializer(), """{"id":7,"title":"Bollo auto","due_date":"2026-10-10","priority":3,"project_id":2}""")
        assertEquals("7", t.id); assertEquals(3, t.priority); assertFalse(t.done)
    }

    @Test fun calendarAndJournal() {
        val e = BrainJson.decodeFromString(
            CalendarEvent.serializer(),
            """{"uid":"u1","calendar":"Casa","summary":"Dentista","start":"2026-10-06T15:00:00+02:00","end":"2026-10-06T16:00:00+02:00","all_day":false,"location":"Torino","description":""}""",
        )
        assertEquals("Dentista", e.summary); assertEquals("Torino", e.location)
        val j = BrainJson.decodeFromString(
            JournalEntry.serializer(),
            """{"id":"j1","memory":"giornata lunga","metadata":{"date":"2026-10-05","tags":["lavoro"],"analysis":{"summary":"stanco","mood":"calmo","themes":["lavoro"]}}}""",
        )
        assertEquals("calmo", j.metadata!!.analysis!!.mood)
    }

    @Test fun extractListAcceptsAllShapes() {
        val bare = BrainJson.parseToJsonElement("""[{"id":1}]""")
        val wrapped = BrainJson.parseToJsonElement("""{"events":[{"id":1}],"count":1}""")
        val results = BrainJson.parseToJsonElement("""{"results":[{"id":1},{"id":2}]}""")
        assertEquals(1, extractList(bare).size)
        assertEquals(1, extractList(wrapped, "events").size)
        assertEquals(2, extractList(results).size)
        assertEquals(0, extractList(BrainJson.parseToJsonElement("""{"x":1}""")).size)
    }

    @Test fun todayFullPayload() {
        val t = TodayParser.parse(
            """
            {"date":"2026-10-06","user_id":"alice",
             "events":[{"uid":"u1","summary":"Dentista","start":"2026-10-06T15:00:00+02:00","end":"","all_day":false}],
             "tasks":{"overdue":[{"id":1,"title":"Bollo","due_date":"2026-10-01","priority":2}],"due_soon":[],"open_count":12,"top":[{"id":2,"title":"Caldaia"}]},
             "birthdays":[{"id":5,"name":"Luca Bianchi","birthdate":"1990-10-06","age":36}],
             "reminders":[{"id":9,"title":"Chiama la nonna","next_expected_date":"2026-10-08","contact_name":"Nonna"}],
             "journal":{"id":"j1","memory":"ieri","metadata":{"date":"2026-10-05"}}}
            """.trimIndent(),
        )
        assertEquals("2026-10-06", t.date)
        assertEquals("Dentista", t.events.value!!.single().summary)
        assertEquals(12, t.tasks.value!!.openCount)
        assertEquals("Bollo", t.tasks.value.overdue.single().title)
        assertEquals(36, t.birthdays.value!!.single().age)
        assertEquals("Nonna", t.reminders.value!!.single().contactName)
        assertEquals("ieri", t.journal.value!!.memory)
        assertFalse(t.events.failed)
    }

    @Test fun todaySectionsFailInIsolation() {
        val t = TodayParser.parse(
            """{"date":"2026-10-06","events":{"error":"ConnectError: caldav"},"tasks":{"error":"HTTPStatusError: 502"},"birthdays":[],"reminders":[],"journal":null}""",
        )
        assertTrue(t.events.failed); assertEquals("ConnectError: caldav", t.events.error)
        assertTrue(t.tasks.failed)
        assertEquals(emptyList(), t.birthdays.value)
        assertNull(t.journal.value); assertFalse(t.journal.failed)
    }

    @Test fun todayUnexpectedShapeBecomesSectionError() {
        val t = TodayParser.parse("""{"events":"boh","tasks":[1,2]}""")
        assertEquals(emptyList(), t.events.value) // stringa → nessuna lista, non un crash
        assertTrue(t.tasks.failed)
        assertNotNull(t.tasks.error)
    }

    @Test fun listOfTasks() {
        val l = BrainJson.decodeFromJsonElement(
            ListSerializer(BrainTask.serializer()),
            extractList(BrainJson.parseToJsonElement("""{"tasks":[{"id":1,"title":"a","done":true}]}"""), "tasks"),
        )
        assertTrue(l.single().done)
    }

    @Test fun meAssistantNameIsOptionalAndServerDriven() {
        val withName = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"alice","assistant_name":"Nova"}""")
        assertEquals("Nova", withName.assistantName)
        val legacy = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"alice"}""")
        assertEquals(null, legacy.assistantName)
    }

    @Test fun meSpaceAndPersonName() {
        val withSpace = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"alice","display_name":"Alice Rossi","space":{"id":"ws_01JABCDEFGHJKMNPQRSTVWXYZ0","name":"Acme"}}""")
        assertEquals("Alice Rossi", withSpace.personName())
        assertEquals("Acme", withSpace.space?.name)
        val blankDisplay = BrainJson.decodeFromString(Me.serializer(), """{"user_id":"bob","display_name":"   "}""")
        assertNull(blankDisplay.personName())
    }
}
