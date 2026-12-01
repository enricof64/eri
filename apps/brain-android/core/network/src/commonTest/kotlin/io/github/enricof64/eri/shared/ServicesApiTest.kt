// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Sezioni «servizi»: forma delle risposte di brain-assist (app_routes_services.py). */
class ServicesApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(handler: suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; handler(req) }))

    @Test fun financeParsesOverviewHistoryAndChange() = runTest {
        val a = api {
            respond("""{"user_id":"alice","total":100000.0,"as_of":"2026-01-15","as_of_oldest":"2026-01-02",
                "accounts":[{"id":"a","name":"Conto A","group":"Liquidità","currency":"EUR","value":100000.0,"as_of":"2026-01-15"},
                            {"id":"z","name":"Conto B","group":"Liquidità","currency":"EUR","value":0.0,"as_of":"2026-01-02"}],
                "groups":[{"name":"Liquidità","value":100000.0}],
                "history":[{"date":"2025-12-16","value":105000.0},{"date":"2026-01-15","value":100000.0}],
                "change_30d":{"since":"2025-12-16","delta":-5000.0,"pct":-4.76},"change_period":null}""", headers = json)
        }
        val f = a.finance(historyDays = 90)
        assertEquals("90", seen.single().url.parameters["history_days"])
        assertEquals("/v1/app/finance", seen.single().url.encodedPath)
        assertEquals(1, f.activeAccounts.size)
        assertTrue(f.mixedDates)
        assertEquals(-4.76, f.change30d?.pct)
        assertNull(f.changePeriod)
        assertEquals(2, f.history.size)
    }

    @Test fun financeHistoryErrorKeepsOverview() = runTest {
        val f = api { respond("""{"total":10.0,"accounts":[],"history":[],"history_error":"Wealthfolio: timeout"}""", headers = json) }.finance()
        assertEquals(10.0, f.total)
        assertEquals("Wealthfolio: timeout", f.historyError)
        assertFalse(f.mixedDates)
    }

    @Test fun healthComponentsAreLenient() = runTest {
        val h = api {
            respond("""{"user_id":"alice","categories":["recovery","sleep"],
                "latest":{"recovery":{"value":50.0,"at":"2026-01-15T07:00:00Z","provider":"whoop",
                  "components":{"hrv_rmssd_milli":40.5,"resting_heart_rate":60,"note":"x","vuoto":null}}},
                "series":{"recovery":[{"value":50.0,"at":"2026-01-15T07:00:00Z","components":{}},{"value":45,"at":"2026-01-14T07:00:00Z"}]}}""", headers = json)
        }.health(limit = 14)
        assertEquals("14", seen.single().url.parameters["limit"])
        val r = h.latest.getValue("recovery")
        assertEquals(40.5, r.component("hrv_rmssd_milli"))
        assertEquals(60.0, r.component("resting_heart_rate"))
        assertNull(r.component("note"))
        assertNull(r.component("vuoto"))
        assertEquals(2, h.series.getValue("recovery").size)
    }

    @Test fun wikiCallsAndFrontMatterStripped() = runTest {
        val a = api { req ->
            when (req.url.encodedPath) {
                "/v1/app/wiki/notebooks" -> respond("""{"notebooks":[{"id":"n1","name":"Casa","owner":null}]}""", headers = json)
                "/v1/app/wiki/docs" -> respond("""{"notebook":"n1","path":"/","docs":[{"id":"d1","name":"Manuale","path":"/d1.sy","children":13,"updated":1767225600}]}""", headers = json)
                "/v1/app/wiki/search" -> respond("""{"query":"olio","results":[{"id":"d2","title":"Olio motore","hpath":"/Manuale/Olio motore","notebook":"n1","notebook_name":"Casa","snippet":"cambiare"}]}""", headers = json)
                else -> respond("""{"id":"20260101000000-abcdefg","title":"Olio","markdown":"---\ntitle: Olio\n---\n\n# Olio motore\n\ntesto","truncated":false}""", headers = json)
            }
        }
        assertEquals("Casa", a.wikiNotebooks().single().name)
        val docs = a.wikiDocs("n1", "/d1.sy")
        assertEquals("/d1.sy", seen.last().url.parameters["path"])
        assertEquals(13, docs.docs.single().children)
        assertEquals("Casa", a.wikiSearch(" olio ").results.single().notebookName)
        assertEquals("olio", seen.last().url.parameters["q"])
        val d = a.wikiDoc("20260101000000-abcdefg")
        assertEquals("# Olio motore\n\ntesto", d.body)
    }

    @Test fun wikiBodyDropsDuplicatedFrontMatterAndTitles() {
        val md = "---\ntitle: Manuale\ndate: 2026\nlastmod: 2026\n---\n\n# Manuale\n\n---\n\ntitle: Manuale  \ndate: 2026  \nlastmod: 2026\n\n---\n\n# Manuale\n\n# Manuale\n\nTesto\n\n---\n\nFine"
        val body = io.github.enricof64.eri.shared.model.WikiDoc(id = "x", markdown = md).body
        assertEquals("# Manuale|Testo|---|Fine", body.lines().filter { it.isNotBlank() }.joinToString("|"))
    }

    @Test fun weatherAndCalendarParams() = runTest {
        val a = api { req ->
            if (req.url.encodedPath == "/v1/app/weather")
                respond("""{"place":"Paris","current":{"temp":16.6,"code":61,"text":"pioggia debole","is_day":true},
                    "daily":[{"date":"2026-10-07","code":80,"min":13.6,"max":18.0,"rain_pct":100}],"source":"location"}""", headers = json)
            else respond("""{"start":"2026-10-07T00:00:00+02:00","count":1,"events":[{"uid":"u","summary":"Spoty","start":"2026-10-09T20:00:00+02:00","all_day":false,"owner":"family"}]}""", headers = json)
        }
        val w = a.weather()
        assertNull(seen.last().url.parameters["lat"])
        assertEquals(100, w.daily.single().rainPct)
        assertEquals("location", w.source)
        val c = a.calendar("2026-10-07", "2026-10-14")
        assertEquals("2026-10-07", seen.last().url.parameters["from"])
        assertEquals("Spoty", c.events.single().summary)
    }
}
