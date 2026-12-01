// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.artifacts

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/**
 * The security test list of the iOS artifact preview: what the sandbox forbids, as data a test can read. The iOS host
 * maps every flag 1:1 (`IosArtifactWebView.kt`); what only a real web view can show (the probe page, WKWebView
 * itself) is checked on the simulator, see the PR.
 */
class ArtifactSandboxTest {
    private val flags = ArtifactSandbox.FLAGS

    @Test fun javaScriptIsTheOnlyCapabilityThatIsOn() {
        val on = flags.filterValues { it }.keys
        // the app's own calls run in an isolated world and media needs a tap: both are safeguards that are «on»
        assertEquals(
            setOf(ArtifactSandbox.Flag.JAVASCRIPT, ArtifactSandbox.Flag.MEDIA_NEEDS_USER_ACTION, ArtifactSandbox.Flag.APP_CALLS_IN_OWN_WORLD),
            on,
        )
        assertEquals(ArtifactSandbox.Flag.entries.toSet(), flags.keys, "every flag is decided, none left to a platform default")
    }

    @Test fun everyForbiddenAbilityIsOff() {
        for (f in listOf(
            ArtifactSandbox.Flag.PERSISTENT_DATA_STORE, ArtifactSandbox.Flag.LINK_PREVIEW, ArtifactSandbox.Flag.DATA_DETECTORS,
            ArtifactSandbox.Flag.JS_OPENS_WINDOWS, ArtifactSandbox.Flag.AIRPLAY, ArtifactSandbox.Flag.PICTURE_IN_PICTURE,
            ArtifactSandbox.Flag.BACK_FORWARD_GESTURES, ArtifactSandbox.Flag.FILE_ACCESS, ArtifactSandbox.Flag.INSPECTABLE,
            ArtifactSandbox.Flag.JS_BRIDGE, ArtifactSandbox.Flag.CUSTOM_URL_SCHEME,
        )) assertEquals(false, flags[f], "$f must be off")
        assertTrue(ArtifactSandbox.SCRIPT_MESSAGE_HANDLERS.isEmpty(), "no JavaScript bridge, ever")
        assertFalse(ArtifactSandbox.ALLOW_MEDIA_CAPTURE)
        assertFalse(ArtifactSandbox.ALLOW_MOTION)
        assertFalse(ArtifactSandbox.ALLOW_JS_DIALOGS)
        assertFalse(ArtifactSandbox.ALLOW_NEW_WINDOWS)
        assertFalse(ArtifactSandbox.ALLOW_FILE_CHOOSER)
    }

    @Test fun theOriginIsOpaqueAndNeverResolvable() {
        assertEquals("https://artifact.invalid/", ArtifactSandbox.BASE_URL)
        assertTrue(ArtifactSandbox.BASE_URL.contains(".invalid/"), "RFC 2606: never resolves")
    }

    @Test fun onlyDataAndBlobRequestsPass() {
        for (ok in listOf("data:text/html;base64,AAA", "blob:https://artifact.invalid/1-2", "DATA:image/png;base64,AA")) assertTrue(ArtifactSandbox.isAllowedRequest(ok), ok)
        for (bad in listOf(
            null, "", "https://example.org/x", "http://example.org", "wss://example.org", "ws://example.org", "ftp://example.org",
            "file:///etc/passwd", "content://x", "intent://x", "tel:123", "mailto:a@b.c", "javascript:alert(1)", "about:blank", "example.org/path",
            "eri://anything", "https://artifact.invalid/",
        )) assertFalse(ArtifactSandbox.isAllowedRequest(bad), "$bad must be blocked")
    }

    @Test fun noNavigationIsEverAllowedByTheLinkRule() {
        for (u in listOf("https://example.org", "http://example.org", "tel:1", "mailto:a@b.c", "https://artifact.invalid/", null)) assertFalse(ArtifactSandbox.isAllowedNavigation(u))
    }

    @Test fun theGateLetsExactlyTheDocumentThrough() {
        val g = NavigationGate()
        assertTrue(g.awaitingDocument)
        assertFalse(g.allow("https://example.org/", mainFrame = true), "a page cannot be the first thing loaded")
        assertTrue(g.allow(ArtifactSandbox.BASE_URL, mainFrame = true), "the document itself")
        assertFalse(g.awaitingDocument)
        // from now on every main-frame navigation is refused, including the same URL again and a reload
        for (u in listOf(ArtifactSandbox.BASE_URL, "https://example.org/", "data:text/html,x", "about:blank", "javascript:1", null)) assertFalse(g.allow(u, mainFrame = true), "$u")
        // sub-frames: local schemes and blank documents only
        assertTrue(g.allow("data:text/html,x", mainFrame = false))
        assertTrue(g.allow("about:blank", mainFrame = false))
        assertTrue(g.allow("about:srcdoc", mainFrame = false))
        assertFalse(g.allow("https://example.org/", mainFrame = false))
        assertFalse(g.allow("wss://example.org/", mainFrame = false))
    }

    @Test fun twoGatesAreIndependent() {
        val a = NavigationGate(); val b = NavigationGate()
        assertTrue(a.allow(ArtifactSandbox.BASE_URL, true))
        assertTrue(b.allow(ArtifactSandbox.BASE_URL, true), "a new web view gets its own one load")
    }

    @Test fun theContentRulesBlockEverythingExceptLocalSchemes() {
        val rules = Json.parseToJsonElement(ArtifactSandbox.CONTENT_RULES).jsonArray
        assertEquals(3, rules.size)
        fun JsonObject.filter() = getValue("trigger").jsonObject.getValue("url-filter").jsonPrimitive.content
        fun JsonObject.action() = getValue("action").jsonObject.getValue("type").jsonPrimitive.content
        val first = rules[0].jsonObject
        assertEquals(".*", first.filter())
        assertEquals("block", first.action(), "block everything first")
        val exceptions = rules.drop(1).map { it.jsonObject }
        assertEquals(listOf("^data:", "^blob:"), exceptions.map { it.filter() })
        assertTrue(exceptions.all { it.action() == "ignore-previous-rules" })
        assertTrue(rules.all { it is JsonObject })
    }

    @Test fun theProbeListsEveryAbilityAndTheProbePageTestsEachOne() {
        val doc = ArtifactFixtures.documentOf(ArtifactFixtures.PROBE, 1, "dark", "en")
        assertEquals(10, ArtifactSandbox.PROBED_ABILITIES.size)
        assertEquals(ArtifactSandbox.PROBED_ABILITIES.size, Regex("guard\\('").findAll(doc).count(), "one probe per ability")
        assertTrue("TOTAL=10" in doc)
        assertFalse("Content-Security-Policy" in doc, "the probe has NO CSP: it measures the web view, not the server's CSP")
    }

    @Test fun everyOtherFixtureDocumentCarriesTheServersCsp() = runTest {
        for (a in ArtifactFixtures.ALL.filter { it.id != ArtifactFixtures.PROBE }) {
            val doc = ArtifactFixtures.documentOf(a.id, a.latestVersion, "light", "it")
            assertTrue("connect-src 'none'" in doc && "default-src 'none'" in doc, "${a.id} must carry the CSP meta")
        }
    }

    @Test fun theCardFixtureSpeaksTheChannelAndOnlyWithItsFrozenFollowups() {
        val doc = ArtifactFixtures.documentOf(ArtifactFixtures.CARD, 1, "dark", "en")
        val fu = ArtifactCardChannel.followupsIn(doc)
        assertEquals(listOf("Compare with September", "Where can I save?"), fu)
        val u = ArtifactCardChannel.PREFIX + "%7B%22eri%22%3A%22card%2F1%22%2C%22type%22%3A%22followup%22%2C%22text%22%3A%22Where%20can%20I%20save%3F%22%7D"
        assertEquals(ArtifactCardChannel.Message.FollowUp("Where can I save?"), ArtifactCardChannel.parse(u, "ui", true, true, fu))
        assertNull(ArtifactCardChannel.parse(u, "html", true, true, fu), "an html artifact can never use the channel")
    }

    @Test fun percentDecoderIsStrict() {
        assertEquals("a b/é", PercentDecoder.decode("a%20b%2F%C3%A9"))
        assertNull(PercentDecoder.decode("%"))
        assertNull(PercentDecoder.decode("%4"))
        assertNull(PercentDecoder.decode("%zz"))
        assertNull(PercentDecoder.decode("%-1"))
        assertNull(PercentDecoder.decode("%FF"), "not UTF-8")
    }

    @Test fun inlineCardRules() {
        assertEquals(220, InlineCards.heightDp("220"))
        assertEquals(InlineCards.MIN_DP, InlineCards.heightDp("5"))
        assertEquals(400, InlineCards.heightDp("9999", maxDp = 400))
        assertNull(InlineCards.heightDp("null")); assertNull(InlineCards.heightDp("0")); assertNull(InlineCards.heightDp(null))
        assertEquals("Spent 1,240 of 1,500 this month.", InlineCards.text("""{"testo":"Spent 1,240 of 1,500 this month."}"""))
        val b = InlineWebViewBudget(max = 2)
        assertNull(b.acquire("a")); assertNull(b.acquire("b"))
        assertEquals("a", b.acquire("c"), "the oldest card loses its web view")
        assertEquals(setOf("b", "c"), b.alive.value)
        b.release("b")
        assertEquals(setOf("c"), b.alive.value)
        assertEquals(listOf("k2", "k3"), InlineCards.trim(linkedMapOf("k1" to 1, "k2" to 2, "k3" to 3), 2).keys.toList())
    }
}
