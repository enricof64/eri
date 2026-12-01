// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.push

import io.github.enricof64.eri.shared.model.ApprovalPush
import io.github.enricof64.eri.shared.push.PushMessage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals
import kotlin.test.assertNull

// Fictional data only.
class CodeOpenActionTest {
    private val id = "0123456789abcdef0123456789abcdef"
    private val nonce = "fedcba9876543210fedcba9876543210"

    @Test fun aCodeNotificationOpensItsSession() {
        val m = PushMessage.parse("""{"type":"assist","title":"Code: done","body":"3 files","deep_link":"brain://code/s-42"}""")!!
        assertEquals("s-42", CodeOpenAction.sessionOf(m))
        assertEquals("brain://code/s-42", CodeOpenAction.link("s-42"))
        val chat = PushMessage.parse("""{"type":"assist","title":"t","body":"b","deep_link":"brain://chat/c1"}""")!!
        assertNull(CodeOpenAction.sessionOf(chat))
        assertNull(CodeOpenAction.link("../x"))
    }

    @Test fun aCodeApprovalOpensItsSessionOthersDoNot() {
        val m = PushMessage.parse("""{"type":"approval","title":"Push?","body":"b","approval":
            {"id":"$id","nonce":"$nonce","verb":"code_pr","open_link":"brain://code/s-42"}}""")!!
        assertEquals("s-42", CodeOpenAction.sessionOf(m.approval!!))
        assertNull(CodeOpenAction.sessionOf(ApprovalPush(id = id, nonce = nonce)))
    }

    @Test fun anAgentApprovalFromAChatOpensTheConversation() {
        val m = PushMessage.parse("""{"type":"approval","title":"ERI media chiede conferma","body":"b","approval":
            {"id":"$id","nonce":"$nonce","verb":"mcp","open_link":"brain://chat/c0ffee42"}}""")!!
        assertEquals("c0ffee42", CodeOpenAction.conversationOf(m.approval!!))
        assertNull(CodeOpenAction.sessionOf(m.approval!!))
        // a Code approval keeps its own «Apri», never both
        val code = ApprovalPush(id = id, nonce = nonce, openLink = "brain://code/s-42")
        assertNull(CodeOpenAction.conversationOf(code))
        assertNull(CodeOpenAction.conversationOf(ApprovalPush(id = id, nonce = nonce)))
        assertNull(CodeOpenAction.conversationOf(ApprovalPush(id = id, nonce = nonce, openLink = "brain://chat/../x")))
    }

    @Test fun requestCodesDoNotCollideWithTheOtherActions() {
        val nid = 1000
        // approval: detail nid, Approva nid+1, Nega nid+2
        assertNotEquals(nid, CodeOpenAction.approvalRequestCode(nid))
        assertEquals(setOf(nid, nid + 1, nid + 2, CodeOpenAction.approvalRequestCode(nid)).size, 4)
        assertNotEquals(nid, CodeOpenAction.notificationRequestCode(nid))
    }
}
