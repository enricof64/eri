// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.approval

import io.github.enricof64.eri.shared.model.ApprovalCard
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC 1012.7: the approval card of «link folder X to project Y». Invented data. */
class ProjectLinkApprovalTest {
    private fun params(vararg kv: Pair<String, String>) = JsonObject(kv.associate { (k, v) -> k to JsonPrimitive(v) })
    private fun card(kind: String = ProjectLinkApproval.KIND, p: JsonObject? = params(
        "project" to "Garden", "folder" to "personal-nova/Taxes", "label" to "Taxes 2025", "shared with you" to "")) =
        ApprovalCard(id = "a".repeat(32), kind = kind, params = p, canApprove = true, nonce = "b".repeat(32))

    @Test fun readsTheFrozenParameters() {
        val l = ProjectLinkApproval.of(card())
        assertEquals(ProjectLinkApproval("Garden", "personal-nova/Taxes", "Taxes 2025", false), l)
    }

    @Test fun aSharedFolderIsMarked() {
        val l = ProjectLinkApproval.of(card(p = params("project" to "Garden", "folder" to "personal-luna/Shared", "shared with you" to "yes")))
        assertTrue(l!!.shared)
        assertEquals("", l.label)
    }

    @Test fun aLabelEqualToTheFolderNameIsNotRepeated() {
        val l = ProjectLinkApproval.of(card(p = params("project" to "Garden", "folder" to "personal-nova/Taxes", "label" to "Taxes")))
        assertEquals("", l!!.label)
    }

    @Test fun otherKindsAndIncompleteCardsStayOnTheGenericCard() {
        assertNull(ProjectLinkApproval.of(card(kind = "finance_write")))
        assertNull(ProjectLinkApproval.of(card(p = null)))
        assertNull(ProjectLinkApproval.of(card(p = params("project" to "Garden"))))
        assertNull(ProjectLinkApproval.of(card(p = params("project" to " ", "folder" to "x"))))
        assertFalse(ProjectLinkApproval.of(card())!!.shared)
    }
}
