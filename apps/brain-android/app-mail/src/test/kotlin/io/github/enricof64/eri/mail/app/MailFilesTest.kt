// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail.app

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The name of an attachment that reaches the cache folder: no path, no leading dot, bounded. */
class MailFilesTest {
    @Test fun aNameCannotLeaveTheFolderOrHideItself() {
        assertEquals("passwd", AndroidMailFiles.safeName("../../etc/passwd"))
        assertEquals("evil.txt", AndroidMailFiles.safeName("C:\\temp\\evil.txt"))
        assertEquals("hidden", AndroidMailFiles.safeName(".hidden"))
        assertEquals("attachment", AndroidMailFiles.safeName("   "))
        assertEquals("a_b_c.pdf", AndroidMailFiles.safeName("a?b*c.pdf"))
        assertTrue(AndroidMailFiles.safeName("x".repeat(500)).length <= 80)
    }
}
