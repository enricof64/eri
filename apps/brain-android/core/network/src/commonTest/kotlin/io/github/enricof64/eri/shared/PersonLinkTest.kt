// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import kotlin.test.Test
import kotlin.test.assertEquals

/** `brain://person/<id>`: the link a mention of a person in a chat or in the Brain carries. */
class PersonLinkTest {
    @Test fun aPersonLinkNamesThePersonByNumber() {
        assertEquals(BrainRoute.Person("42"), BrainRoute.parse("brain://person/42"))
        assertEquals(BrainRoute.Person("42"), BrainRoute.parse("brain://persona?id=42"))
    }

    @Test fun anythingThatIsNotANumberOpensTheListInstead() {
        assertEquals(BrainRoute.Contacts, BrainRoute.parse("brain://person/"))
        assertEquals(BrainRoute.Contacts, BrainRoute.parse("brain://person/abc"))
        assertEquals(BrainRoute.Contacts, BrainRoute.parse("brain://person/../4"))
        assertEquals(BrainRoute.Contacts, BrainRoute.parse("brain://person/${"9".repeat(40)}"))
    }
}
