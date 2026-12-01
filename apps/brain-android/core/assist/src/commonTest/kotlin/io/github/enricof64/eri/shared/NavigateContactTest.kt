// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.assist.car.CarNavigation
import io.github.enricof64.eri.shared.device.AddressKind
import io.github.enricof64.eri.shared.device.ContactCandidate
import io.github.enricof64.eri.shared.device.ContactDirectory
import io.github.enricof64.eri.shared.device.ContactNavigation
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.Kinship
import io.github.enricof64.eri.shared.device.NavPlan
import io.github.enricof64.eri.shared.device.PersonQueries
import io.github.enricof64.eri.shared.device.PhoneTools
import io.github.enricof64.eri.shared.device.PostalAddress
import io.github.enricof64.eri.shared.device.Relation
import io.github.enricof64.eri.shared.device.RelationEntry
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** Invented contacts, no real person. */
private class FakeDirectory(
    val contacts: List<ContactCandidate>,
    val rel: List<RelationEntry> = emptyList(),
    val addr: Map<String, List<PostalAddress>> = emptyMap(),
) : ContactDirectory {
    override fun candidates() = contacts
    override fun relations() = rel
    override fun addresses(contactId: String) = addr[contactId].orEmpty()
}

private val ANNA_HOME = PostalAddress("Via dei Tigli 4, 00000 Borgoverde", AddressKind.HOME, "Casa", "Borgoverde")
private val ANNA_WORK = PostalAddress("Corso Esempio 12, 00001 Pianalta", AddressKind.WORK, "Lavoro", "Pianalta")
private val MARCO_HOME = PostalAddress("Via dei Tigli 4, 00000 Borgoverde", AddressKind.HOME, "Casa", "Borgoverde")

private fun dir(
    rel: List<RelationEntry> = emptyList(),
    addr: Map<String, List<PostalAddress>> = mapOf("1" to listOf(ANNA_HOME)),
    contacts: List<ContactCandidate> = listOf(
        ContactCandidate("1", "Anna Bianchi"),
        ContactCandidate("2", "Marco Bianchi"),
        ContactCandidate("3", "Lucia Verdi", nicknames = listOf("Lulu")),
    ),
) = FakeDirectory(contacts, rel, addr)

private fun plan(dest: String, d: ContactDirectory?, which: String? = null, places: Map<String, String> = mapOf("casa" to "Via Nostra 1, Borgoverde")) =
    ContactNavigation.plan(dest, which, places, d) { "missing $it" }

private fun NavPlan.error(): String = (this as NavPlan.Fail).result.error.orEmpty()

class NavigateContactTest {

    // ── Parole di parentela IT/FR/EN ────────────────────────────────────────

    @Test fun kinshipWordsInThreeLanguages() {
        listOf("mamma", "madre", "maman", "mère", "mom", "mother").forEach { assertEquals(setOf(Relation.MOTHER), Kinship.kinds(it), it) }
        listOf("papà", "babbo", "père", "dad").forEach { assertEquals(setOf(Relation.FATHER), Kinship.kinds(it), it) }
        listOf("sorella", "sœur", "sister").forEach { assertEquals(setOf(Relation.SISTER), Kinship.kinds(it), it) }
        assertTrue(Relation.SPOUSE in Kinship.kinds("moglie") && Relation.PARTNER in Kinship.kinds("moglie"))
        assertTrue(Kinship.kinds("Anna").isEmpty())
    }

    @Test fun destinationPhrases() {
        assertEquals(setOf(Relation.MOTHER), PersonQueries.parse("da mamma")?.kinds)
        assertEquals(setOf(Relation.SISTER), PersonQueries.parse("a casa di mia sorella")?.kinds)
        assertEquals(setOf(Relation.MOTHER), PersonQueries.parse("chez ma mère")?.kinds)
        assertEquals(setOf(Relation.MOTHER), PersonQueries.parse("to my mom's")?.kinds)
        assertEquals(setOf(Relation.MOTHER, Relation.FATHER, Relation.PARENT), PersonQueries.parse("dai miei")?.kinds)
        PersonQueries.parse("a casa di Anna")!!.let { assertEquals("anna", it.text); assertTrue(it.strong) }
        PersonQueries.parse("da Anna")!!.let { assertTrue(it.cue); assertFalse(it.strong) }
        PersonQueries.parse("a Roma")!!.let { assertFalse(it.cue); assertEquals("roma", it.text) }
    }

    // ── Relazione, nome, soprannome ─────────────────────────────────────────

    @Test fun relationOnTheOwnProfileFindsTheContact() {
        val d = dir(rel = listOf(RelationEntry(null, Relation.MOTHER, null, "Anna Bianchi")))
        listOf("da mamma", "mamma", "a casa di mia madre", "chez maman", "to my mom's").forEach { dest ->
            val p = assertIs<NavPlan.Go>(plan(dest, d), dest)
            assertEquals("Via dei Tigli 4, 00000 Borgoverde", p.query)
            assertEquals("Anna Bianchi (casa, Borgoverde)", p.display)
        }
    }

    @Test fun relationOnTheContactItselfAndCustomLabel() {
        // «Mother» set on Anna's own card, no name; «Nonna» as a custom label
        val d = dir(
            rel = listOf(RelationEntry("1", Relation.MOTHER), RelationEntry("3", Relation.CUSTOM, "Nonna")),
            addr = mapOf("1" to listOf(ANNA_HOME), "3" to listOf(ANNA_WORK)),
        )
        assertEquals("Anna Bianchi (casa, Borgoverde)", assertIs<NavPlan.Go>(plan("da mamma", d)).display)
        assertEquals("Lucia Verdi (lavoro, Pianalta)", assertIs<NavPlan.Go>(plan("dalla nonna", d)).display)
    }

    @Test fun contactNamedMammaOrNickname() {
        val d = dir(
            contacts = listOf(ContactCandidate("1", "Mamma"), ContactCandidate("3", "Lucia Verdi", nicknames = listOf("Lulu"))),
            addr = mapOf("1" to listOf(ANNA_HOME), "3" to listOf(ANNA_WORK)),
        )
        assertIs<NavPlan.Go>(plan("da mamma", d))
        assertIs<NavPlan.Go>(plan("chez maman", d))
        assertEquals("Lucia Verdi (lavoro, Pianalta)", assertIs<NavPlan.Go>(plan("da Lulu", d)).display)
    }

    @Test fun byName() {
        assertEquals("Anna Bianchi (casa, Borgoverde)", assertIs<NavPlan.Go>(plan("da Anna", dir())).display)
        assertEquals("Anna Bianchi (casa, Borgoverde)", assertIs<NavPlan.Go>(plan("a casa di Anna", dir())).display)
        // no cue: only a full name counts
        assertIs<NavPlan.Go>(plan("Anna Bianchi", dir())).let { assertEquals("Via dei Tigli 4, 00000 Borgoverde", it.query) }
    }

    // ── Più indirizzi, nessuno ──────────────────────────────────────────────

    @Test fun severalAddressesAskWhichAndTheAnswerPicks() {
        val d = dir(rel = listOf(RelationEntry(null, Relation.MOTHER, null, "Anna Bianchi")), addr = mapOf("1" to listOf(ANNA_HOME, ANNA_WORK)))
        val ask = plan("da mamma", d)
        assertEquals(DeviceErrors.AMBIGUOUS, DeviceErrors.code(ask.error()))
        assertTrue("casa, Borgoverde; lavoro, Pianalta" in ask.error(), ask.error())
        // privacy: the model reads label and city, never the street
        assertFalse("Tigli" in ask.error() || "Esempio" in ask.error(), ask.error())
        mapOf("lavoro" to "Pianalta", "quella di Pianalta" to "Pianalta", "casa" to "Borgoverde", "Borgoverde" to "Borgoverde", "la seconda" to "Pianalta", "work" to "Pianalta")
            .forEach { (which, city) -> assertTrue(city in assertIs<NavPlan.Go>(plan("da mamma", d, which), which).display, which) }
        assertEquals(DeviceErrors.AMBIGUOUS, DeviceErrors.code(plan("da mamma", d, "Napoli").error()))
    }

    @Test fun noAddressOffersMapOrContact() {
        val d = dir(addr = emptyMap())
        val e = plan("da Anna", d).error()
        assertEquals(DeviceErrors.NOT_FOUND, DeviceErrors.code(e))
        assertTrue("which=map" in e && "which=contact" in e, e)
        assertEquals(NavPlan.Go("Anna Bianchi", "Anna Bianchi"), plan("da Anna", d, "map"))
        assertEquals(NavPlan.OpenContact("1", "Anna Bianchi"), plan("da Anna", d, "contatto"))
    }

    @Test fun kinshipWithoutContactSaysWhatToSet() {
        val e = plan("da mamma", dir()).error()
        assertEquals(DeviceErrors.NOT_FOUND, DeviceErrors.code(e))
        assertTrue("relationship" in e && "nickname" in e, e)
    }

    // ── Più persone ─────────────────────────────────────────────────────────

    @Test fun twoAnnaAskWhich() {
        val d = dir(
            contacts = listOf(ContactCandidate("1", "Anna Bianchi"), ContactCandidate("4", "Anna Neri")),
            addr = mapOf("1" to listOf(ANNA_HOME), "4" to listOf(ANNA_WORK)),
        )
        val e = plan("da Anna", d).error()
        assertEquals(DeviceErrors.AMBIGUOUS, DeviceErrors.code(e))
        assertTrue("Anna Bianchi; Anna Neri" in e, e)
        assertEquals("Anna Neri (lavoro, Pianalta)", assertIs<NavPlan.Go>(plan("da Anna", d, "Neri")).display)
    }

    @Test fun parentsSameHomeGoesStraightDifferentHomesAsk() {
        val rel = listOf(RelationEntry(null, Relation.MOTHER, null, "Anna Bianchi"), RelationEntry(null, Relation.FATHER, null, "Marco Bianchi"))
        val same = dir(rel = rel, addr = mapOf("1" to listOf(ANNA_HOME), "2" to listOf(MARCO_HOME)))
        assertEquals("Via dei Tigli 4, 00000 Borgoverde", assertIs<NavPlan.Go>(plan("dai miei", same)).query)
        val apart = dir(rel = rel, addr = mapOf("1" to listOf(ANNA_HOME), "2" to listOf(ANNA_WORK)))
        assertEquals(DeviceErrors.AMBIGUOUS, DeviceErrors.code(plan("dai miei", apart).error()))
        assertEquals("Marco Bianchi (lavoro, Pianalta)", assertIs<NavPlan.Go>(plan("dai miei", apart, "papà")).display)
        assertEquals("Anna Bianchi (casa, Borgoverde)", assertIs<NavPlan.Go>(plan("dai miei", apart, "Anna")).display)
    }

    // ── Tutto il resto resta com'era ────────────────────────────────────────

    @Test fun placesAndAddressesUnchanged() {
        assertEquals(NavPlan.Go("Via Nostra 1, Borgoverde", "casa"), plan("casa", dir()))
        assertEquals("missing lavoro", plan("al lavoro", dir()).error().substringAfter(": "))
        assertEquals(NavPlan.Go("Via Roma 1, Borgoverde", "Via Roma 1, Borgoverde"), plan("Via Roma 1, Borgoverde", dir()))
        // «da Ikea»: no contact, so a place on the map
        assertEquals(NavPlan.Go("ikea", "ikea"), plan("da Ikea", dir()))
        // no contacts permission: a person needs it, an address does not
        assertEquals("permission_required", DeviceErrors.code(plan("da mamma", null).error()))
        assertEquals(NavPlan.Go("Via Roma 1, Borgoverde", "Via Roma 1, Borgoverde"), plan("Via Roma 1, Borgoverde", null))
    }

    // ── In auto: la scelta detta a voce ─────────────────────────────────────

    @Test fun carFlowWithSpokenChoice() {
        val d = dir(rel = listOf(RelationEntry(null, Relation.MOTHER, null, "Anna Bianchi")), addr = mapOf("1" to listOf(ANNA_HOME, ANNA_WORK)))
        // «mettimi Waze per andare da mamma»
        val raw = "da mamma con Waze"
        assertTrue(CarNavigation.wantsWaze(raw, null))
        val dest = CarNavigation.cleanDestination(raw)
        val first = plan(dest, d)
        // ERI says «Anna Bianchi ha due indirizzi: casa a Borgoverde o lavoro a Pianalta?»
        assertTrue("2 addresses" in first.error())
        // «al lavoro» → the model calls navigate again with which
        val go = assertIs<NavPlan.Go>(plan(dest, d, "al lavoro"))
        val intent = CarNavigation.intentFor(go.query, wantsWaze = true, wazeInstalled = true)
        assertEquals("com.waze", intent.packageName)
        assertTrue(intent.data.startsWith("geo:0,0?q=Corso%20Esempio"))
    }

    @Test fun descriptionTellsTheModelAboutPeople() {
        val d = PhoneTools.NAVIGATE
        assertTrue("a person" in d.description && "never ask" in d.description)
        val props = d.parameters["properties"].toString()
        assertTrue("da mamma" in props && "which" in props)
    }
}
