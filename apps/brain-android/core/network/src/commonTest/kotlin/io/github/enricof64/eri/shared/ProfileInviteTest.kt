// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.nav.BrainUri
import io.github.enricof64.eri.shared.nav.BrainSection
import io.github.enricof64.eri.shared.nav.section
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileDefaults
import io.github.enricof64.eri.shared.profile.ProfileInvite
import io.github.enricof64.eri.shared.profile.ProfileInvites
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Contenuto dei QR della dashboard e dei link `brain://` (SPEC §4.A-bis). */
class ProfileInviteTest {
    private val tok = "sbmcp_AbCdEf0123456789_-xyz"
    private val defaultServer = "https://brain.example.org"

    // The default server is a deployment setting each app sets at startup
    // (BuildConfig.DEFAULT_SERVER_URL); the shared code has none of its own.
    @BeforeTest fun setDefault() { ProfileDefaults.serverUrl = defaultServer }
    @AfterTest fun clearDefault() { ProfileDefaults.serverUrl = "" }

    private fun ok(raw: String): ProfileInvite = assertIs<InviteParse.Ok>(ProfileInvites.parse(raw)).invite

    @Test fun jsonFromDashboard() {
        val i = ok("""{"server":"https://assist.example.com","token":"$tok","name":"Alice (telefono di prova)"}""")
        assertEquals("https://assist.example.com", i.server)
        assertEquals(tok, i.token)
        assertEquals("Alice (telefono di prova)", i.name)
    }

    @Test fun jsonWithUnicodeEscapesAndTrailingSlash() {
        // La dashboard scrive i caratteri non ASCII come \uXXXX (il QR resta ASCII).
        val i = ok("""{"server":"https://assist.example.com/","token":"$tok","name":"Bob è qui"}""")
        assertEquals("https://assist.example.com", i.server)
        assertEquals("Bob è qui", i.name)
    }

    @Test fun jsonWithoutServerUsesDefault() {
        assertEquals(defaultServer, ok("""{"token":"$tok"}""").server)
    }

    @Test fun jsonExtraFieldsIgnored() {
        assertEquals(tok, ok("""{"v":1,"token":"$tok","server":"http://192.168.0.10:8790","x":[1]}""").token)
    }

    @Test fun uriFormRoundTrips() {
        val orig = ProfileInvite("https://assist.example.com", tok, "Città & co")
        val uri = ProfileInvites.toUri(orig)
        assertTrue(uri.startsWith("brain://add-profile?server=https%3A%2F%2Fassist.example.com"))
        assertEquals(orig.copy(legacyQr = true), ok(uri))
    }

    @Test fun uriWithPlusAsSpace() {
        assertEquals("Alice Fold", ok("brain://add-profile?token=$tok&name=Alice+Fold").name)
    }

    @Test fun bareToken() {
        val i = ok("  $tok\n")
        assertEquals(defaultServer, i.server); assertNull(i.name)
    }

    @Test fun withoutAnyDefaultAServerlessInviteIsRefused() {
        ProfileDefaults.serverUrl = ""
        assertIs<InviteParse.Invalid>(ProfileInvites.parse(tok))
        assertIs<InviteParse.Invalid>(ProfileInvites.parse("""{"token":"$tok"}"""))
        // An invite that names its server does not need the default.
        assertEquals("https://brain.example.org", ok("""{"server":"https://brain.example.org","token":"$tok"}""").server)
    }

    @Test fun rejectsGarbage() {
        listOf(
            "", "   ", "https://example.com", "{not json", """{"server":"https://a.b"}""",
            """{"token":"plain-token"}""", """{"token":"$tok","server":"ftp://x.y.z"}""",
            """{"token":"$tok","server":"javascript:alert(1)"}""",
            "brain://eri?token=$tok", "sbmcp_short",
        ).forEach { assertIs<InviteParse.Invalid>(ProfileInvites.parse(it), "doveva fallire: $it") }
    }

    // ── one-time pairing code (multi-user audit, finding 21) ─────────────────

    private val code = "sbpair_Q2xhdWRlUGFpcmluZ0NvZGUxMjM"

    @Test fun pairingJsonFromNewDashboard() {
        val i = ok("""{"v":2,"server":"https://assist.example.com","pair":"$code","name":"Bob · Pixel"}""")
        assertEquals(code, i.pairingCode)
        assertEquals("", i.token)
        assertFalse(i.legacyQr)
        assertEquals("Bob · Pixel", i.name)
    }

    @Test fun pairingUriRoundTrips() {
        val orig = ProfileInvite("https://assist.example.com", "", "Bob", pairingCode = code)
        val uri = ProfileInvites.toUri(orig)
        assertTrue("pair=" in uri && "token=" !in uri)
        assertEquals(orig, ok(uri))
    }

    @Test fun oldQrStillWorksButIsFlagged() {
        assertTrue(ok("""{"server":"https://assist.example.com","token":"$tok"}""").legacyQr)
        assertTrue(ok("brain://add-profile?token=$tok").legacyQr)
        assertFalse(ok(tok).legacyQr, "a typed token is not a QR")
    }

    @Test fun badPairingCodesAndPublicHttpAreRefused() {
        listOf(
            """{"pair":"sbpair_short"}""", """{"pair":"nope_0123456789abcdef"}""",
            """{"server":"http://assist.example.com","pair":"$code"}""",
            """{"server":"http://assist.example.com","token":"$tok"}""",
        ).forEach { assertIs<InviteParse.Invalid>(ProfileInvites.parse(it), "doveva fallire: $it") }
        assertEquals(code, ok("""{"server":"http://192.168.0.10:8790","pair":"$code"}""").pairingCode)
    }

    @Test fun toStringNeverLeaksPairingCode() {
        assertFalse(code in ok("""{"pair":"$code"}""").toString())
    }

    @Test fun serverHostShowsOnlyTheHost() {
        assertEquals("brain.example.org", ProfileInvite("https://brain.example.org", tok, null).serverHost())
        assertEquals("brain.example.org:8443", ProfileInvite("https://brain.example.org:8443/x?y=1", tok, null).serverHost())
        // credentials before the real host must never hide it
        assertEquals("evil.example", ProfileInvite("https://brain.example.org@evil.example", tok, null).serverHost())
    }

    @Test fun toStringNeverLeaksToken() {
        assertFalse(tok in ok(tok).toString())
    }

    // ── deep link ───────────────────────────────────────────────────────────

    @Test fun routes() {
        assertEquals(BrainRoute.Today, BrainRoute.parse("brain://today"))
        assertEquals(BrainRoute.Eri("t-42"), BrainRoute.parse("brain://eri?turn_id=t-42"))
        assertEquals(BrainRoute.Eri(null), BrainRoute.parse("brain://eri"))
        assertEquals(BrainRoute.Profiles, BrainRoute.parse("BRAIN://profiles"))
        assertEquals(BrainSection.TASK, BrainRoute.parse("brain://tasks")!!.section)
        assertEquals(BrainSection.NEWS, BrainRoute.parse("brain://news")!!.section)
        assertIs<BrainRoute.Unknown>(BrainRoute.parse("brain://boh/1"))
        assertNull(BrainRoute.parse("https://assist.example.com"))
        assertNull(BrainRoute.parse(null))
        val add = assertIs<BrainRoute.AddProfile>(BrainRoute.parse("brain://add-profile?token=$tok"))
        assertIs<InviteParse.Ok>(add.parse)
    }

    @Test fun percentDecodingIsUtf8AndLenient() {
        assertEquals("è", BrainUri.percentDecode("%C3%A8", plusIsSpace = false))
        assertEquals("100%", BrainUri.percentDecode("100%", plusIsSpace = false))
        assertEquals("a+b", BrainUri.percentDecode("a+b", plusIsSpace = false))
        assertEquals("a b", BrainUri.percentDecode("a+b", plusIsSpace = true))
    }
}
