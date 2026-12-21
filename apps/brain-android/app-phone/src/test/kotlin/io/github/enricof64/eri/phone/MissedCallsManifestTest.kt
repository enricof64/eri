// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The missed-call receiver is exported for Telecom only: the manifest must keep a sender permission on it (SPEC section 716). */
class MissedCallsManifestTest {
    private fun receiverTag(): String {
        val m = java.io.File("src/main/AndroidManifest.xml").readText()
        val start = m.indexOf("android:name=\".incall.MissedCallsReceiver\"")
        assertTrue(start > 0, "MissedCallsReceiver is not declared")
        val open = m.lastIndexOf("<receiver", start)
        return m.substring(open, m.indexOf(">", start) + 1)
    }

    @Test fun onlyTheSystemCanSendIt() {
        val tag = receiverTag()
        assertTrue("android:permission=\"android.permission.MODIFY_PHONE_STATE\"" in tag, "the sender must hold MODIFY_PHONE_STATE: $tag")
    }

    @Test fun stillAnswersTelecomsAction() {
        val m = java.io.File("src/main/AndroidManifest.xml").readText()
        val body = m.substring(m.indexOf(".incall.MissedCallsReceiver"), m.indexOf("</receiver>", m.indexOf(".incall.MissedCallsReceiver")))
        assertEquals(1, Regex("android.telecom.action.SHOW_MISSED_CALLS_NOTIFICATION").findAll(body).count())
        assertTrue("android:exported=\"true\"" in receiverTag(), "Telecom is another process: the receiver has to stay exported")
    }
}
