// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import android.content.ActivityNotFoundException
import android.content.Intent
import android.os.Build
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.robolectric.annotation.Config
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Invented URLs only. Robolectric cannot model which app the real system would pick: that part is for a phone. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [34], application = android.app.Application::class)
class OpenLinkTest {
    private val maps = "https://maps.app.goo.gl/example"
    private fun Intent.nonBrowser() = flags and Intent.FLAG_ACTIVITY_REQUIRE_NON_BROWSER != 0

    @Test fun nativeAppPresent_firstIntentRequiresNonBrowser() {
        val started = mutableListOf<Intent>()
        assertTrue(openLinkWith(maps, Build.VERSION_CODES.UPSIDE_DOWN_CAKE) { started += it })
        assertEquals(1, started.size)
        assertTrue(started[0].nonBrowser())
        assertTrue(started[0].hasCategory(Intent.CATEGORY_BROWSABLE))
        assertEquals(Intent.ACTION_VIEW, started[0].action)
        assertEquals(maps, started[0].data.toString())
    }

    @Test fun noNativeApp_fallsBackToPlainView() {
        val started = mutableListOf<Intent>()
        val ok = openLinkWith(maps, Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
            started += it
            if (it.nonBrowser()) throw ActivityNotFoundException()
        }
        assertTrue(ok)
        assertEquals(2, started.size)
        assertFalse(started[1].nonBrowser())
    }

    @Test fun nothingCanOpen_returnsFalse() {
        assertFalse(openLinkWith(maps, Build.VERSION_CODES.UPSIDE_DOWN_CAKE) { throw ActivityNotFoundException() })
    }

    @Test fun beforeAndroid11_noNonBrowserFlag() {
        val started = mutableListOf<Intent>()
        assertTrue(openLinkWith(maps, Build.VERSION_CODES.Q) { started += it })
        assertEquals(1, started.size)
        assertFalse(started[0].nonBrowser())
    }

    @Test fun geoLink_isOpenedDirectly() {
        val started = mutableListOf<Intent>()
        assertTrue(openLinkWith("geo:0,0?q=example", Build.VERSION_CODES.UPSIDE_DOWN_CAKE) { started += it })
        assertEquals(1, started.size)
        assertFalse(started[0].nonBrowser())
    }

    @Test fun otherSchemes_areRefused() {
        var called = false
        assertFalse(openLinkWith("intent://example#Intent;end", Build.VERSION_CODES.UPSIDE_DOWN_CAKE) { called = true })
        assertFalse(openLinkWith("not a url", Build.VERSION_CODES.UPSIDE_DOWN_CAKE) { called = true })
        assertFalse(called)
    }

    @Test fun bareUrlsInText_becomeClickableLinks() {
        val text = "see $maps, then https://example.org/a."
        val opened = mutableListOf<String>()
        val out = withClickableLinks(AnnotatedString(text), LinkOpener { u, _ -> opened += u })
        val links = out.getLinkAnnotations(0, text.length)
        assertEquals(2, links.size)
        (links[0].item as LinkAnnotation.Clickable).linkInteractionListener!!.onClick(links[0].item)
        assertEquals(listOf(maps), opened)
        assertEquals(maps, text.substring(links[0].start, links[0].end))
        assertEquals("https://example.org/a", text.substring(links[1].start, links[1].end))
    }

    @Test fun mapsLinks_areRecognised() {
        for (u in listOf(maps, "https://www.google.com/maps/place/example", "https://www.google.it/maps?q=example", "geo:0,0?q=example",
            "google.navigation:q=example", "https://goo.gl/maps/example", "https://www.openstreetmap.org/?mlat=1&mlon=2")) assertTrue(MapsLinks.isMapsLink(u), u)
        for (u in listOf("https://example.org/maps-are-fun", "https://www.google.com/search?q=maps", "https://goo.gl/example", "mailto:a@example.org", "not a url"))
            assertFalse(MapsLinks.isMapsLink(u), u)
    }

    @Test fun decision_followsSavedChoiceOrAsks() {
        assertEquals(MapsDecision.Open("a.b"), decideMapsOpen("a.b", true, listOf("c.d", "a.b")))
        assertEquals(MapsDecision.Ask(false), decideMapsOpen(null, false, listOf("a.b")))          // one app only: still asks the first time
        assertEquals(MapsDecision.Ask(true), decideMapsOpen("a.b", false, listOf("c.d")))          // uninstalled -> forget + ask
        assertEquals(MapsDecision.Ask(false), decideMapsOpen("a.b", true, listOf("c.d")))          // installed but cannot open this one -> ask, keep
        assertEquals(MapsDecision.NoApp, decideMapsOpen(null, false, emptyList()))
    }

    @Test fun prefs_roundTripAndReset() {
        val ctx = androidx.test.core.app.ApplicationProvider.getApplicationContext<android.content.Context>()
        val prefs = MapsAppPrefs(ctx)
        assertEquals(null, prefs.chosenPackage)
        prefs.chosenPackage = "example.maps"
        assertEquals("example.maps", MapsAppPrefs(ctx).chosenPackage)
        prefs.chosenPackage = null
        assertEquals(null, MapsAppPrefs(ctx).chosenPackage)
    }

    @Test fun candidates_listAppsThatResolveTheLink_dedupedByPackage() {
        val ctx = androidx.test.core.app.ApplicationProvider.getApplicationContext<android.content.Context>()
        val spm = org.robolectric.Shadows.shadowOf(ctx.packageManager)
        val intent = Intent(Intent.ACTION_VIEW, android.net.Uri.parse(maps)).addCategory(Intent.CATEGORY_BROWSABLE)
        for ((pkg, name) in listOf("example.maps" to "Zeta Maps", "example.browser" to "Alpha Browser", "example.maps" to "Zeta Maps")) {
            val ri = android.content.pm.ResolveInfo().apply {
                activityInfo = android.content.pm.ActivityInfo().apply {
                    packageName = pkg; this.name = "$pkg.Main"; exported = true
                    applicationInfo = android.content.pm.ApplicationInfo().apply { packageName = pkg; nonLocalizedLabel = name }
                    nonLocalizedLabel = name
                }
            }
            spm.addResolveInfoForIntent(intent, ri)
        }
        val found = mapsCandidates(ctx, maps)
        assertEquals(listOf("example.browser", "example.maps"), found.map { it.packageName })
    }

    @Test fun geoCandidates_areQueriedWithoutBrowsableCategory() {
        val ctx = androidx.test.core.app.ApplicationProvider.getApplicationContext<android.content.Context>()
        val spm = org.robolectric.Shadows.shadowOf(ctx.packageManager)
        val ri = android.content.pm.ResolveInfo().apply {
            activityInfo = android.content.pm.ActivityInfo().apply {
                packageName = "example.geo"; name = "example.geo.Main"; exported = true
                applicationInfo = android.content.pm.ApplicationInfo().apply { packageName = "example.geo" }
            }
        }
        spm.addResolveInfoForIntent(Intent(Intent.ACTION_VIEW, android.net.Uri.parse("geo:0,0?q=example")), ri)
        assertEquals(listOf("example.geo"), mapsCandidates(ctx, "geo:0,0?q=example").map { it.packageName })
    }
}
