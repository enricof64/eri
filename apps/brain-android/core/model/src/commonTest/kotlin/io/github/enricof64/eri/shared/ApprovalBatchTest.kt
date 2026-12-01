// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalGroups
import io.github.enricof64.eri.shared.model.ApprovalLayoutItem
import io.github.enricof64.eri.shared.model.BatchItemResult
import io.github.enricof64.eri.shared.model.BatchRequest
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.GroupSelection
import kotlinx.serialization.decodeFromString
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §312 grouping and batch decision (port of the web's approvals.test.mjs). Fictional data. */
class ApprovalBatchTest {
    private val now = 1_000_000L
    private val gid = "9".repeat(24)
    private fun hex(n: Int) = n.toString(16).padStart(32, '0')

    private fun card(n: Int, group: String? = gid, risk: String = "normal", fp: String? = "f".repeat(16), status: String = "pending",
                     kind: String = "mcp", canApprove: Boolean = true) =
        ApprovalCard(id = hex(n), kind = kind, title = "Request book $n", paramsText = "title: Book $n", status = status,
            expires = 2_000.0, canApprove = canApprove, nonce = hex(n + 1000), groupId = group, groupTitle = "Request book",
            risk = risk, fingerprint = fp)

    @Test
    fun twoOrMorePendingMembersBecomeOneGroupAtTheFirstMember() {
        val cards = listOf(card(1), card(2, group = null), card(3), card(4))
        val out = ApprovalGroups.layout(cards, now)
        assertEquals(2, out.size)
        val g = (out[0] as ApprovalLayoutItem.Group).group
        assertEquals(listOf(hex(1), hex(3), hex(4)), g.cards.map { it.id })
        assertEquals("Request book", g.title)
        assertTrue(out[1] is ApprovalLayoutItem.Single)
    }

    @Test
    fun aSingleMemberAnOldServerAndACodeApprovalStaySingle() {
        assertTrue(ApprovalGroups.layout(listOf(card(1)), now).single() is ApprovalLayoutItem.Single)
        // no fingerprint: cannot approve in a batch, shown as before
        assertTrue(ApprovalGroups.layout(listOf(card(1, fp = null), card(2, fp = null)), now).all { it is ApprovalLayoutItem.Single })
        // not actionable here: phone-only viewer
        assertTrue(ApprovalGroups.layout(listOf(card(1, canApprove = false), card(2, canApprove = false)), now).all { it is ApprovalLayoutItem.Single })
        // ERI Code is never grouped, whatever the server sends
        assertTrue(ApprovalGroups.layout(listOf(card(1, kind = "code"), card(2, kind = "code")), now).all { it is ApprovalLayoutItem.Single })
        // only pending members count
        assertTrue(ApprovalGroups.layout(listOf(card(1), card(2, status = "approved")), now).all { it is ApprovalLayoutItem.Single })
    }

    @Test
    fun groupGrowsIncrementallyAndCapsAtFifty() {
        assertEquals(2, (ApprovalGroups.layout(listOf(card(1), card(2)), now).single() as ApprovalLayoutItem.Group).group.cards.size)
        val many = (1..60).map { card(it) }
        assertEquals(50, (ApprovalGroups.layout(many, now).first() as ApprovalLayoutItem.Group).group.cards.size)
    }

    @Test
    fun higherRiskStartsUnselectedAndKeepsThePersonsChoices() {
        val cards = listOf(card(1), card(2, risk = "higher"), card(3))
        var s = ApprovalGroups.sync(GroupSelection(), cards)
        assertEquals(setOf(hex(1), hex(3)), s.on)
        s = ApprovalGroups.toggle(s, hex(1)) // the person unticks 1 and ticks the higher-risk one
        s = ApprovalGroups.toggle(s, hex(2))
        val more = cards + card(4)
        s = ApprovalGroups.sync(s, more)
        assertEquals(setOf(hex(3), hex(2), hex(4)), s.on) // 1 stays unselected, the newcomer is selected
        s = ApprovalGroups.sync(s, more.filter { it.id != hex(3) })
        assertFalse(hex(3) in s.on)
    }

    @Test
    fun selectAllNeverSelectsAHigherRiskItem() {
        val cards = listOf(card(1), card(2, risk = "higher"))
        val s = ApprovalGroups.setAll(GroupSelection(), cards, true)
        assertEquals(setOf(hex(1)), s.on)
        assertTrue(ApprovalGroups.setAll(s, cards, false).on.isEmpty())
    }

    @Test
    fun approveRequestCarriesFingerprintAndConfirmHigherOnlyForATickedHigherItem() {
        val cards = listOf(card(1), card(2, risk = "higher"), card(3))
        val g = (ApprovalGroups.layout(cards, now).single() as ApprovalLayoutItem.Group).group
        val sel = GroupSelection(on = setOf(hex(1), hex(2)))
        val r = ApprovalGroups.request(g, sel, ApprovalDecision.APPROVE, "b123abc456")!!
        assertEquals(listOf(hex(1), hex(2)), r.items.map { it.id })
        assertNull(r.items[0].confirmHigher)
        assertEquals(true, r.items[1].confirmHigher)
        assertEquals("f".repeat(16), r.items[0].fingerprint)
        assertEquals(hex(1001), r.items[0].nonce)
        // the JSON has no confirm_higher on a normal item and the snake_case names
        val json = BrainJson.encodeToString(BatchRequest.serializer(), r)
        assertTrue("\"group_id\"" in json && "\"batch_id\":\"b123abc456\"" in json)
        assertEquals(1, Regex("confirm_higher").findAll(json).count())
    }

    @Test
    fun denyAllCoversEveryMemberAndNeverConfirmsHigher() {
        val cards = listOf(card(1), card(2, risk = "higher"))
        val g = (ApprovalGroups.layout(cards, now).single() as ApprovalLayoutItem.Group).group
        val r = ApprovalGroups.request(g, GroupSelection(), ApprovalDecision.DENY, "b1b2b3b4b5")!!
        assertEquals(2, r.items.size)
        assertTrue(r.items.all { it.confirmHigher == null && it.decision == "deny" })
        assertNull(ApprovalGroups.request(g, GroupSelection(), ApprovalDecision.APPROVE, "b1b2b3b4b5")) // nothing selected
    }

    @Test
    fun batchIdIsValidAndDifferentEachTime() {
        val a = ApprovalGroups.newBatchId()
        assertTrue(Regex("^[A-Za-z0-9_-]{8,64}$").matches(a))
        assertTrue(a != ApprovalGroups.newBatchId())
    }

    @Test
    fun resultsMoveDecidedItemsOutAndKeepErrorsPendingWithTheirCode() {
        val cards = (1..6).map { card(it) }
        val a = ApprovalGroups.apply(cards, listOf(
            BatchItemResult(hex(1), "approved", "approved"),
            BatchItemResult(hex(2), "denied", "denied"),
            BatchItemResult(hex(3), "expired", "expired"),
            BatchItemResult(hex(4), "already_decided", "executed"),
            BatchItemResult(hex(5), "error", code = "changed"),
            BatchItemResult(hex(6), "already_decided", "pending"),
            BatchItemResult("zzz", "approved"),
        ))
        assertEquals(listOf(hex(5), hex(6)), a.cards.map { it.id })
        assertEquals(listOf("approved", "denied", "expired", "already_decided"), a.decided.map { it.result })
        assertEquals(mapOf(hex(5) to "changed"), a.failed)
        assertEquals(2, a.counts["approved"]) // the known one and the unknown id are both counted
        // a `changed` item must be ticked again
        val s = ApprovalGroups.unselectChanged(GroupSelection(on = setOf(hex(5), hex(6))), a.failed)
        assertEquals(setOf(hex(6)), s.on)
    }

    @Test
    fun errorCodesMapToKnownTextsOrTheGenericOne() {
        assertEquals("changed", ApprovalGroups.errorKey("changed"))
        assertEquals("error", ApprovalGroups.errorKey("internal"))
        assertEquals("error", ApprovalGroups.errorKey(null))
    }

    @Test
    fun anUpdateWithoutGroupFieldsKeepsThemWhilePendingAndDropsTheFingerprintAfter() {
        val old = card(1)
        val upd = ApprovalCard(id = old.id, status = "pending", expires = 2_000.0)
        val m = old.mergedWith(upd)
        assertEquals(gid, m.groupId); assertEquals("f".repeat(16), m.fingerprint); assertEquals("Request book", m.groupTitle)
        assertNull(old.mergedWith(ApprovalCard(id = old.id, status = "executed")).fingerprint)
    }

    @Test
    fun decodesTheServersCardFields() {
        val c = BrainJson.decodeFromString<ApprovalCard>(
            """{"id":"${hex(1)}","kind":"mcp","group_id":"$gid","group_title":"Request book","risk":"higher","fingerprint":"0123456789abcdef","display":{"summary":"ok","status":"done","fields":[]}}""")
        assertEquals(gid, c.groupKey); assertTrue(c.higherRisk); assertEquals("0123456789abcdef", c.fingerprint)
        assertTrue(c.display != null)
    }
}
