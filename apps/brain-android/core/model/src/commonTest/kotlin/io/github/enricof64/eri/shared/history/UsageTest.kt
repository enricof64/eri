// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.json.Json
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// Fictional data only.
class UsageTest {
    private val json = Json { ignoreUnknownKeys = true }
    private fun row(key: String, messages: Int = 0, lin: Long = 0, lout: Long = 0, pin: Long = 0, pout: Long = 0, measured: Int = 0, unmeasured: Int = 0) =
        UsageRow(key = key, label = key, messages = messages, localIn = lin, localOut = lout, paidIn = pin, paidOut = pout, measured = measured, unmeasured = unmeasured)

    @Test fun theServersAnswerParses() {
        val r = json.decodeFromString(UsageReport.serializer(), """{"days":7,"group":"agent","scope":"me","can_system":true,"tz_offset_s":3600,
            "generated_at":1788000000,"extra":1,"rows":[{"key":"ag_1","label":"Chef Luna","messages":2,"local_in":10,"local_out":5,"measured":2,
            "paid_cost":{"USD":1.5},"month_tokens":900}],"total":{"key":"total","messages":2,"paid_cost":{}}}""")
        assertEquals(7, r.days)
        assertTrue(r.canSystem)
        assertEquals("Chef Luna", r.rows[0].label)
        assertEquals(900L, r.rows[0].monthTokens)
        assertEquals(1.5, r.rows[0].paidCost["USD"])
        assertEquals(null, r.total.monthTokens)
    }

    @Test fun anUncountedNumberIsNeverZero() {
        assertFalse(UsageRules.hasTokens(row("t", messages = 4, unmeasured = 4)))
        assertTrue(UsageRules.hasTokens(row("t", measured = 1)))
        assertTrue(UsageRules.hasTokens(row("t", pin = 5)))
        assertEquals(0.25, UsageRules.coverage(row("t", measured = 1, unmeasured = 3)))
        assertEquals(1.0, UsageRules.coverage(row("t")))
    }

    @Test fun shortNumbersAndMoney() {
        assertEquals("950", UsageRules.compact(950))
        assertEquals("1.2k", UsageRules.compact(1234))
        assertEquals("12k", UsageRules.compact(12_000))
        assertEquals("1.5M", UsageRules.compact(1_500_000))
        assertEquals("1.20 USD · 0.50 EUR", UsageRules.costText(linkedMapOf("USD" to 1.2, "EUR" to 0.5, "GBP" to 0.0)))
        assertEquals("", UsageRules.costText(emptyMap()))
    }

    @Test fun civilDatesRoundTrip() {
        assertEquals(0L, UsageRules.epochDay("1970-01-01"))
        assertEquals("2026-12-29", UsageRules.ymd(UsageRules.epochDay("2026-12-29")!!))
        assertEquals("2024-02-29", UsageRules.ymd(UsageRules.epochDay("2024-02-28")!! + 1))
        assertEquals("2027-01-01", UsageRules.ymd(UsageRules.epochDay("2026-12-31")!! + 1))
        assertEquals(null, UsageRules.epochDay("nope"))
    }

    @Test fun everyDayIsFilledOldestFirstInTheServersZone() {
        // 2026-12-29 23:30 UTC, server zone +2h: «today» is already the 30th
        val now = UsageRules.epochDay("2026-12-29")!! * 86_400 + 23 * 3600 + 1800
        val r = UsageReport(days = 4, generatedAt = now, tzOffsetS = 7200, rows = listOf(row("2026-12-29", messages = 2)))
        val days = UsageRules.fillDays(r)
        assertEquals(listOf("2026-12-27", "2026-12-28", "2026-12-29", "2026-12-30"), days.map { it.key })
        assertEquals(2, days[2].messages)
        assertEquals(0, days[3].messages)
    }

    @Test fun listsDropEmptyRowsAndScaleToTheBiggest() {
        val rows = listOf(row("small", messages = 1, lin = 20, lout = 5), row("big", messages = 4, lin = 80, lout = 20), row("none"))
        assertEquals(listOf("big" to 100, "small" to 25), UsageRules.listRows(rows, true).map { it.first.key to it.second })
        assertEquals(listOf("big" to 100, "small" to 25), UsageRules.listRows(rows, false).map { it.first.key to it.second })
    }
}
