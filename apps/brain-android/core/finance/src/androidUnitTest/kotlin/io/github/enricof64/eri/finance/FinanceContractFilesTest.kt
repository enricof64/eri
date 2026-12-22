// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.double
import kotlinx.serialization.json.int
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import java.io.File
import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * The Kotlin side of the contract files (SPEC §900, §905): the examples, the schema and `golden_vectors.json` of
 * `integrations/wealthfolio/contract/finance-read-v1` are read straight from the repository (like the board golden of `:core:kanban`),
 * so the Kotlin models cannot drift from what Python and the web are tested against.
 */
class FinanceContractFilesTest {
    private val dir = File("../../../../integrations/wealthfolio/contract/finance-read-v1")

    /** No unknown field allowed: a field the contract has and the Kotlin models lack fails here. */
    private val strict = Json { ignoreUnknownKeys = false; explicitNulls = false; isLenient = false }

    private val serializers: Map<String, KSerializer<*>> = mapOf(
        "net-worth" to NetWorth.serializer(), "allocation" to Allocation.serializer(), "accounts" to Accounts.serializer(),
        "investment" to InvestmentAccount.serializer(), "movers" to Movers.serializer(), "goals" to Goals.serializer(),
        "bank" to BankAccount.serializer(), "cashflow" to Cashflow.serializer(), "categories" to Categories.serializer(),
        "sankey" to Sankey.serializer(), "recurring" to Recurring.serializer(), "budget" to Budget.serializer(),
        "attention" to Attention.serializer(), "overview" to Overview.serializer(), "status" to FinanceStatus.serializer(),
    )

    private fun text(name: String): String {
        val f = File(dir, name)
        assertTrue(f.isFile, "contract file expected at ${f.absolutePath}")
        return f.readText()
    }

    @Test fun everyExampleParsesStrictlyAndIsTheEmbeddedDemo() {
        val files = File(dir, "examples").listFiles { f -> f.name.endsWith(".json") }!!.sortedBy { it.name }
        assertEquals(serializers.keys, files.map { it.nameWithoutExtension }.toSet(), "one example per route")
        for (f in files) {
            val ser = serializers.getValue(f.nameWithoutExtension)
            strict.decodeFromString(ser, f.readText())
            assertEquals(f.readText().trim(), FinanceDemoJson.bodies[f.nameWithoutExtension], "${f.name}: run python3 scripts/finance-contract-kt.py")
        }
    }

    @Test fun theSchemaHasExactlyTheResponsesTheClientModels() {
        val schema = Json.parseToJsonElement(text("schema.json")).jsonObject
        assertEquals("1", schema["contract_version"]!!.jsonPrimitive.content)
        val roots = schema["responses"]!!.jsonObject.keys - "Meta"
        assertEquals(
            setOf("NetWorth", "Allocation", "Accounts", "InvestmentAccount", "Movers", "Goals", "BankAccount", "Cashflow", "Categories",
                "Sankey", "Recurring", "Budget", "Attention", "Overview", "Household"),
            roots - NOT_IN_THE_APPS_YET,
            "a response was added to the contract: model it in FinanceModels.kt and add an example",
        )
    }

    /**
     * Shared expenses and settle-up (SPEC §920) and the per-asset read, Finance -> Beni (SPEC §922 slice 1): server and web only for now,
     * the apps do not draw them (owner decision D5; the Beni slice landed in 4bc33941f without the apps).
     */
    private val NOT_IN_THE_APPS_YET = setOf(
        "HouseholdSplit", "Assets", "AssetDetail", "Liabilities",
        // Companies, participations and the per-asset reads (SPEC §922, §926): server and web only, the apps do not draw them yet.
        "AssetDocuments", "AssetProfitability", "AssetTransactions", "AssetValuations", "DayMovements", "Entities", "EntityAccounts",
        "EntityDetail", "EntityRegister", "HouseholdAssets", "Reconciliation", "ShareholderLoans", "StakeDetail",
    )

    // ── household (SPEC §917, §923): the Kotlin classes are the schema, field for field ──────────────

    private fun defs(name: String): JsonObject =
        Json.parseToJsonElement(text("schema.json")).jsonObject["\$defs"]!!.jsonObject[name]!!.jsonObject

    private fun responses(name: String): JsonObject =
        Json.parseToJsonElement(text("schema.json")).jsonObject["responses"]!!.jsonObject[name]!!.jsonObject

    private fun elementNames(ser: KSerializer<*>): Set<String> = ser.descriptor.let { d -> (0 until d.elementsCount).map { d.getElementName(it) }.toSet() }

    @Test fun theHouseholdClassesHaveExactlyTheFieldsOfTheSchema() {
        assertEquals(responses("Household")["properties"]!!.jsonObject.keys, elementNames(Household.serializer()))
        assertEquals(defs("HouseholdMember")["properties"]!!.jsonObject.keys, elementNames(HouseholdMember.serializer()))
        assertEquals(defs("HouseholdJoint")["properties"]!!.jsonObject.keys, elementNames(HouseholdJoint.serializer()))
    }

    @Test fun noHouseholdFieldCanCarryAnotherAdultsAccountMovementCategoryOrMerchant() {
        val all = listOf(responses("Household"), defs("HouseholdMember"), defs("HouseholdJoint")).flatMap { it["properties"]!!.jsonObject.keys }.toSet()
        val banned = setOf("accounts", "movements", "transactions", "days", "category", "categories", "merchant", "payee", "counterparty")
        assertTrue(all.none { it in banned }, "the contract itself grew a field that must never cross: ${all.filter { it in banned }}")
    }

    @Test fun theDemoHouseholdIsStrictlyTheContractAndHasEveryRequiredKey() {
        for (body in listOf(FinanceDemoHousehold.SHARING, FinanceDemoHousehold.NOT_SHARING)) {
            strict.decodeFromString(Household.serializer(), body)
            val root = Json.parseToJsonElement(body).jsonObject
            assertTrue(root.keys.containsAll(responses("Household")["required"]!!.jsonArray.map { it.jsonPrimitive.content }))
            for (m in root["members"]!!.jsonArray) assertTrue(m.jsonObject.keys.containsAll(defs("HouseholdMember")["required"]!!.jsonArray.map { it.jsonPrimitive.content }))
            for (j in root["joint"]!!.jsonArray) assertTrue(j.jsonObject.keys.containsAll(defs("HouseholdJoint")["required"]!!.jsonArray.map { it.jsonPrimitive.content }))
        }
    }

    @Test fun theAppAllowsTheHouseholdReadAndNothingElseOfIt() {
        assertTrue(FinanceApi.allowed("household"))
        assertTrue(!FinanceApi.allowed("household/consent"))
        assertTrue(FinanceApi.allowed("household/split"))    // the split is read-only in the app (docs/dev/eri-finance-app-budget.md); its writes are not
        assertTrue(!FinanceApi.allowed("household/split/settings"))
        assertTrue(!FinanceApi.allowed("household/common"))
    }

    // ── golden_vectors.json: the calculations a client does itself ───────────

    private val vectors: JsonObject get() = Json.parseToJsonElement(text("golden_vectors.json")).jsonObject["vectors"]!!.jsonObject

    private fun near(a: Double?, b: Double?, what: String) {
        if (a == null || b == null) assertEquals(a, b, what) else assertTrue(abs(a - b) < 1e-6, "$what: $a vs $b")
    }

    private fun str(e: kotlinx.serialization.json.JsonElement?): String? = if (e == null || e is JsonNull) null else e.jsonPrimitive.content

    @Test fun theVectorFamiliesAreStillThere() {
        assertEquals(setOf("twr", "mwr", "annualise", "modified_dietz", "allocation", "period_start", "on_track", "month_flows", "sankey"), vectors.keys)
    }

    @Test fun periodStartFollowsTheVectors() {
        for (v in vectors["period_start"]!!.jsonArray) {
            val o = v.jsonObject
            assertEquals(o["expected"]!!.jsonPrimitive.content, FinanceMath.periodStart(o["period"]!!.jsonPrimitive.content, o["today"]!!.jsonPrimitive.content), o.toString())
        }
    }

    @Test fun annualiseFollowsTheVectors() {
        for (v in vectors["annualise"]!!.jsonArray) {
            val o = v.jsonObject
            near(o["expected"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.double }, FinanceMath.annualise(o["ratio"]!!.jsonPrimitive.double, o["days"]!!.jsonPrimitive.int), o["name"]!!.jsonPrimitive.content)
        }
    }

    @Test fun onTrackFollowsTheVectors() {
        for (v in vectors["on_track"]!!.jsonArray) {
            val o = v.jsonObject
            val want = o["expected"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.boolean }
            assertEquals(want, FinanceMath.onTrack(str(o["start"]), str(o["target_date"]), o["today"]!!.jsonPrimitive.content, o["progress"]!!.jsonPrimitive.double), o["name"]!!.jsonPrimitive.content)
        }
    }

    @Test fun allocationFollowsTheVectors() {
        for (v in vectors["allocation"]!!.jsonArray) {
            val o = v.jsonObject
            val items = o["items"]!!.jsonArray.map { r ->
                val a = r as JsonArray
                AllocationItem(a[0].jsonPrimitive.content, a[1].jsonPrimitive.content, a[2].jsonPrimitive.double)
            }
            val top = o["top"]!!.let { if (it is JsonNull) null else it.jsonPrimitive.int }
            val got = FinanceMath.foldAllocation(items, top)
            val want = o["expected"]!!.jsonArray
            val name = o["name"]!!.jsonPrimitive.content
            assertEquals(want.size, got.size, name)
            for (i in want.indices) {
                val w = want[i].jsonObject
                assertEquals(w["key"]!!.jsonPrimitive.content, got[i].key, name)
                assertEquals(w["label"]!!.jsonPrimitive.content, got[i].label, name)
                near(w["value"]!!.jsonPrimitive.double, got[i].value, "$name value")
                near(w["ratio"]!!.jsonPrimitive.double, got[i].ratio, "$name ratio")
            }
        }
    }

    // ── the module's own rules ───────────────────────────────────────────────

    @Test fun theModuleNeverLogsAndHasNoPlatformCode() {
        val src = File("src/commonMain/kotlin")
        assertTrue(src.isDirectory, "run from the module folder: ${src.absolutePath}")
        val banned = listOf("println(", "print(", "Log.", "Logger", "NSLog", "Napier", "Timber")
        for (f in src.walkTopDown().filter { it.extension == "kt" && it.name != "FinanceDemoJson.kt" }) {
            val body = f.readText()
            for (b in banned) assertTrue(!body.contains(b), "${f.name} contains '$b': no finance data in any log")
        }
    }
}
