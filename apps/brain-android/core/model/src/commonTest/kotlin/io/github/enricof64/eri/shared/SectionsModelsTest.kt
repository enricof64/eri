// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.JournalDays
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.LocationTrack
import io.github.enricof64.eri.shared.model.SystemParser
import io.github.enricof64.eri.shared.model.percentDecode
import kotlinx.serialization.builtins.ListSerializer
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SectionsModelsTest {

    @Test fun journalGroupsByDayAndStripsPrefix() {
        val entries = BrainJson.decodeFromString(ListSerializer(JournalEntry.serializer()), """[
            {"id":"1","memory":"[2026-10-06] Corsa al parco","metadata":{"date":"2026-10-06","tags":["audio-diary"],"source_ui":"voice",
             "analysis":{"summary":"Corsa","mood":"felice"}}},
            {"id":"2","memory":"[2026-10-06] Cena","metadata":{"date":"2026-10-06","tags":[]}},
            {"id":"3","memory":"[2026-10-05] Lavoro","metadata":null}
        ]""")
        val days = JournalDays.group(entries)
        assertEquals(listOf("2026-10-06", "2026-10-05"), days.map { it.date })
        val first = days[0].entries[0]
        assertEquals("Corsa al parco", first.text)
        assertTrue(first.isVoice); assertEquals("felice", first.mood)
        assertFalse(days[0].entries[1].isVoice)
        assertEquals("Lavoro", days[1].entries.single().text)
    }

    @Test fun contactDetailBirthdayFromMonica() {
        val d = BrainJson.decodeFromString(ContactDetail.serializer(), """{
            "contact":{"id":2,"complete_name":"Bob Esempio","information":{"dates":{"birthdate":
              {"is_age_based":false,"is_year_unknown":false,"date":"1990-01-01T00:00:00Z","age":36}}}},
            "fields":[{"type":"email","label":"Email","value":"c@example.org"}],
            "notes":[{"id":5,"body":"Ama il teatro","created_at":"2026-09-01"}],
            "activities":[],"reminders":[],"tags":["famiglia"]}""")
        assertEquals("Bob Esempio", d.name)
        assertEquals("1990-01-01", d.birthdate)
        assertEquals(36, d.age); assertFalse(d.birthYearUnknown)
        assertEquals("Ama il teatro", d.notes.single().body)
    }

    @Test fun contactDetailWithoutBirthdate() {
        val d = BrainJson.decodeFromString(ContactDetail.serializer(), """{"contact":{"first_name":"Luca","information":{"dates":{"birthdate":{"date":null}}}}}""")
        assertNull(d.birthdate); assertEquals("Luca", d.name)
    }

    @Test fun contactSummaryLabels() {
        val c = BrainJson.decodeFromString(ContactSummary.serializer(), """{"id":3,"complete_name":"Carol Lee","company":"Copro Example"}""")
        assertEquals("CL", c.initials); assertEquals("Copro Example", c.subtitle)
        val n = BrainJson.decodeFromString(ContactSummary.serializer(), """{"id":"9","first_name":"Ugo"}""")
        assertEquals("Ugo", n.label)
    }

    @Test fun trackDropsInvalidPoints() {
        val t = BrainJson.decodeFromString(LocationTrack.serializer(), """{"points":[[48.9,2.31],[999,1],[45.0],[45.4,8.3]],"count":4}""")
        assertEquals(listOf(48.9 to 2.31, 45.4 to 8.3), t.latLon)
    }

    @Test fun systemParserToleratesPartialFailure() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{
            "brain_assist":{"version":"0.1.0"},
            "services":{"services":[{"name":"monica","ok":true,"ms":12},{"name":"siyuan","ok":false}],"last_ingest_at":"2026-10-05T23:06:03Z"},
            "ingest":{"error":"upstream HTTP 500"}}""")
        val s = SystemParser.parse(root)
        assertEquals("0.1.0", s.serverVersion)
        assertEquals(listOf(true, false), s.services.map { it.ok })
        assertEquals("upstream HTTP 500", s.ingestError)
        assertTrue(s.sources.isEmpty())
    }

    @Test fun systemParserSources() {
        val root = BrainJson.decodeFromString(JsonObject.serializer(), """{"services":{"error":"down"},
            "ingest":{"sources":[{"key":"paperless","label":"Paperless","status":"complete","configured":true,"docs":120,"chunks":900,
            "last_completed_at":"2026-10-06T01:00:00","last_error":""},{"key":"immich","status":"failed","configured":true,"last_error":"HTTP 500"}],
            "memories_by_user":{"alice":{"total":6038}}}}""")
        val s = SystemParser.parse(root)
        assertEquals("down", s.servicesError)
        assertTrue(s.sources[0].healthy); assertFalse(s.sources[1].healthy)
        assertEquals(6038, s.memoriesByUser["alice"])
    }

    @Test fun percentDecodeUtf8() {
        assertEquals("Mutuo casa è.pdf", percentDecode("Mutuo%20casa%20%C3%A8.pdf"))
        assertEquals("100%", percentDecode("100%"))
        assertEquals("plain", percentDecode("plain"))
    }
}
