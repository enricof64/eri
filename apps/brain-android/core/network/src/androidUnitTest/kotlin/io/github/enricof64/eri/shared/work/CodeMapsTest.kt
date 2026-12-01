// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.work

import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only (SPEC §185, §188.5: the web's mapsState / mapsChoice, in ERI Chat and ERI Brain).
class CodeMapsTest {
    private fun j(s: String) = BrainJson.parseToJsonElement(s) as JsonObject

    @Test fun readyMapWithHistoryAndUpdate() {
        val v = CodeMaps.parse(j("""{"available":true,"can_generate":true,"behind":3,
            "meta":{"commit":"abcdef1234","generated_at":"2026-11-08T10:00:00Z","model":"local-27b","language":"it"},
            "status":{"state":"done"},
            "history":[{"commit":"0123456789","generated_at":"2026-11-01T09:00:00Z","model":"haiku","language":"en"}],
            "choices":{"models":[{"id":"local","available":true},{"id":"cloud","available":true,"label":"Claude Haiku 4.5"}],
              "default_model":"local","languages":["it","en","xx"],"language":"en"}}"""))
        assertEquals("ready", v.phase)
        assertEquals("abcdef1", v.commit)
        assertEquals(1794132000L, v.generatedAt)
        assertTrue(v.stale)
        assertEquals("update", v.action)
        assertEquals(listOf("0123456"), v.history.map { it.commit })
        assertEquals(listOf("it", "en"), v.choices.languages)
        assertTrue(v.choices.cloudAvailable)
        assertEquals("Claude Haiku 4.5", v.choices.cloudLabel)
    }

    @Test fun activeJobHasNoAction() {
        val v = CodeMaps.parse(j("""{"can_generate":true,"status":{"state":"queued","position":2}}"""))
        assertEquals("active", v.phase)
        assertEquals(2, v.position)
        assertNull(v.action)
        assertFalse(v.hasMap)
    }

    @Test fun failedAndUnavailable() {
        assertEquals("timeout", CodeMaps.parse(j("""{"status":{"state":"failed","error":"timeout"}}""")).error)
        val u = CodeMaps.parse(j("""{"available":false,"reason":"no_repo","can_generate":false}"""))
        assertEquals("unavailable", u.phase)
        assertEquals("no_repo", u.reason)
        assertEquals("none", CodeMaps.parse(j("""{"available":true,"can_generate":true}""")).phase)
        assertEquals("generate", CodeMaps.parse(j("""{"available":true,"can_generate":true}""")).action)
    }

    @Test fun pickFollowsTheWeb() {
        val c = CodeMaps.parseChoices(j("""{"models":[{"id":"cloud","available":false,"reason":"policy"}],
            "default_model":"cloud","languages":["it","fr"],"language":""}"""))
        assertEquals("policy", c.cloudReason)
        // cloud unavailable → local; UI language fr offered → fr
        assertEquals(MapsPick("local", "fr"), CodeMaps.pick(c, "fr-FR"))
        assertEquals(MapsPick("local", "it"), CodeMaps.pick(c, "de", MapsPick("cloud", "it")))
        assertEquals(MapsPick("local", "it"), CodeMaps.pick(c, "de"))
        val ok = c.copy(cloudAvailable = true)
        assertEquals("cloud", CodeMaps.pick(ok, "it").model)
    }

    @Test fun generateBody() {
        assertEquals("""{"tool":"floorplan","model":"cloud","language":"en"}""", CodeMaps.generateBody(MapsPick("cloud", "en")).toString())
        assertEquals("""{"tool":"floorplan","model":"local"}""", CodeMaps.generateBody(MapsPick("x", "zz")).toString())
    }

    @Test fun onlyWorkSpaces() {
        assertTrue(CodeMaps.available("ws_01HZY3K8Q4N6V2B7C9D0E1F2G3"))
        assertFalse(CodeMaps.available("personal:alice"))
        assertFalse(CodeMaps.available(null))
    }

    @Test fun localOnlyOverride() {
        val v = CodeMaps.parse(j("""{"available":true,"can_manage":true,"settings":{"initial_model":"local"}}"""))
        assertTrue(v.canManage)
        assertTrue(v.localOnly)
        val w = CodeMaps.parse(j("""{"available":true,"settings":{"initial_model":"auto"}}"""))
        assertFalse(w.canManage)
        assertFalse(w.localOnly)
        assertEquals("""{"initial_model":"local"}""", CodeMaps.settingsBody(true).toString())
        assertEquals("""{"initial_model":"auto"}""", CodeMaps.settingsBody(false).toString())
    }

    // SPEC §181.16: the automatic refresh and the budget, as on the web
    @Test fun autoAndBudget() {
        val v = CodeMaps.parse(j("""{"can_generate":true,"can_auto":true,
            "auto":{"enabled":true,"model":"cloud","by":"alice","state":{"due_at":1700000000.5,"last_reason":"auto:merge","error":"maps.bad_repo"}},
            "meta":{"commit":"abc","cloud_fallback":"budget.project_over"},
            "budget":{"runs":2,"tokens":221100,"seconds":630,"amount":0,"currency":null,"cloud_blocked":"budget.project_over"}}"""))
        assertTrue(v.canAuto)
        assertEquals(MapsAuto(true, "cloud", "alice", 1700000000L, "merge", "maps.bad_repo"), v.auto)
        assertEquals("budget.project_over", v.fallback)
        assertEquals(MapsBudget(221100, 2, 630.0, null, "", "budget.project_over"), v.budget)
        assertTrue(v.budget.show)
        assertFalse(v.budget.paused)
        val none = CodeMaps.parse(j("""{"auto":{"state":{"last_reason":"auto:other"}},"budget":{"runs":0,"cloud_blocked":"x"}}"""))
        assertEquals("", none.auto.last)
        assertFalse(none.auto.enabled)
        assertFalse(none.budget.show)
        assertFalse(none.canAuto)
        val paid = CodeMaps.parseBudget(j("""{"runs":1,"tokens":10,"amount":0.5,"currency":"USD","cloud_blocked":"budget.project_paused"}"""))
        assertEquals(0.5, paid.amount)
        assertTrue(paid.paused)
    }

    @Test fun autoBody() {
        assertEquals("""{"auto":false}""", CodeMaps.autoBody(false, true).toString())
        assertEquals("""{"auto":true,"model":"local"}""", CodeMaps.autoBody(true).toString())
        assertEquals("""{"auto":true,"model":"cloud"}""", CodeMaps.autoBody(true, true).toString())
    }

    // SPEC §181.17: Archify's diagrams, as the web's diagramsState / diagramBody
    @Test fun diagramsAndTheirJob() {
        val v = CodeMaps.parse(j("""{"can_draw":true,"can_auto":true,"diagram_model":"cloud","diagrams_max":1,
            "diagrams":[{"slug":"login","title":"Login","type":"sequence","commit":"abcdef1234","generated_at":"2026-11-08T10:00:00Z",
              "model":"m","question":"il login","cloud_fallback":"budget.project_over"},{"title":"no slug"},{"slug":"x","type":"pie"}],
            "diagram_status":{"state":"running","question":"il checkout","progress":{"llm_calls":4},"checking":true}}"""))
        assertEquals(listOf("login", "x"), v.diagrams.map { it.slug })
        assertEquals(MapsDiagram("login", "Login", "sequence", "abcdef1", 1794132000L, "m", "il login", "budget.project_over"), v.diagrams[0])
        assertEquals("", v.diagrams[1].type)
        assertEquals(DiagramJob("active", "running", null, 4, true, "il checkout", ""), v.diagramJob)
        assertFalse(v.canDraw)                     // a diagram is being drawn
        assertTrue(v.diagramsFull)
        assertEquals("cloud", v.diagramModel)
        val f = CodeMaps.parse(j("""{"can_draw":true,"diagram_status":{"state":"failed","error":"check_failed"}}"""))
        assertTrue(f.canDraw)
        assertEquals("check_failed", f.diagramJob.error)
        assertFalse(f.diagramsFull)
    }

    @Test fun diagramBody() {
        assertEquals("""{"question":"il login","type":"sequence","model":"cloud","language":"en"}""",
            CodeMaps.diagramBody(" il login ", "sequence", MapsPick("cloud", "en")).toString())
        assertEquals("""{"question":"x","model":"local"}""", CodeMaps.diagramBody("x", "pie", MapsPick("x", "zz")).toString())
    }
}
