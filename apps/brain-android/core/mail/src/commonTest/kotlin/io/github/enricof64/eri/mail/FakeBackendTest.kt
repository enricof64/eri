// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertTrue

/** The invented data stays invented and valid: ids the server would accept, only example domains. */
class FakeBackendTest {
    @Test fun idsAndAddressesAreSafe() = runTest {
        val f = FakeMailBackend()
        val id = Regex("^[A-Za-z0-9_.:~=-]{1,300}$")
        f.convs.forEach { c -> assertTrue(id.matches(c.cid)); c.messages.forEach { assertTrue(id.matches(it.id)) } }
        val addr = f.convs.flatMap { c -> c.messages.map { it.from.addr } } + f.mailboxList.map { it.address }
        assertTrue(addr.all { it.endsWith("example.org") }, addr.toString())
    }
}
