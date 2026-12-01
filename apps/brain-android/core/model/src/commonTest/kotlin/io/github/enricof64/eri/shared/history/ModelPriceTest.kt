// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.
class ModelPriceTest {
    @Test fun wholeAmountsHaveNoDecimals() {
        val p = ModelPrice.of(ModelCost(2.0, 10.0, "USD"), decimalComma = false)!!
        assertEquals("$2", p.input)
        assertEquals("$10", p.output)
        assertEquals("2", p.inputAmount)
    }

    @Test fun otherAmountsKeepTwoToFourDecimalsAndTheLocalesSeparator() {
        assertEquals("0,10", ModelPrice.amount(0.1, true))
        assertEquals("0.075", ModelPrice.amount(0.075, false))
        assertEquals("2,50", ModelPrice.amount(2.5, true))
        assertEquals("0,0375", ModelPrice.amount(0.0375, true))
    }

    @Test fun theCurrencyOfTheProviderAndItsPlace() {
        val it = ModelPrice.of(ModelCost(0.6, 2.5, "EUR"), decimalComma = true)!!
        assertEquals("0,60 €", it.input)
        assertEquals("2,50 €", it.output)
        assertEquals("EUR", it.currency)
        assertEquals("$0.60", ModelPrice.of(ModelCost(0.6, 2.5), decimalComma = false)!!.input)
    }

    @Test fun theCacheReadIsKeptForTheDetail() {
        val p = ModelPrice.of(ModelCost(2.0, 10.0, cacheReadPerMtok = 0.2), decimalComma = false)!!
        assertEquals("$0.20", p.cacheRead)
        assertNull(ModelPrice.of(ModelCost(2.0, 10.0), false)!!.cacheRead)
    }

    @Test fun anUnknownPriceIsNoPriceNeverZero() {
        assertNull(ModelPrice.of(null, false))
        assertNull(ModelPrice.of(ModelCost(null, null), false))
        assertNull(ModelPrice.of(ModelCost(3.0, null), false))
        assertNull(ModelPrice.of(ModelCost(0.0, 0.0), false))
        assertNull(CodeModelInfo(id = "x", paid = true).price(false))
    }

    @Test fun aLocalModelIsFreeAndHasNoPrice() {
        val local = CodeModelInfo(id = "local-chat")
        assertTrue(local.isFreeToRun())
        assertNull(local.price(false))
        assertEquals("$3", CodeModelInfo(id = "api", paid = true, cost = ModelCost(3.0, 15.0)).price(false)!!.input)
    }

    @Test fun theServersRowIsReadWithItsCurrencyAndCache() {
        val json = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }
        val m = json.decodeFromString(CodeModelInfo.serializer(),
            """{"id":"a","paid":true,"cost":{"input_per_mtok":3,"output_per_mtok":15,"cache_read_per_mtok":0.3,"currency":"EUR"}}""")
        assertEquals(0.3, m.cost?.cacheReadPerMtok)
        assertEquals("3 €", m.price(true)!!.input)
    }
}
