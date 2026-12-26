// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.respondError
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Public links: the rules of the controller, the fake that stands for the server, and the wire of [NativeBackend]. Invented data only. */
class ShareLinksTest {
    private val now = 1_800_000_000L
    private var clock = now
    private fun fake() = FakeBackend(clockSec = { clock })
    private fun ctl(b: FilesBackend) = ShareLinksController(b, { clock })

    private suspend fun itemId(b: FakeBackend, space: String, name: String): String {
        suspend fun find(parent: String?): String? {
            for (i in b.listFolder(space, parent).items) {
                if (i.name == name) return i.id
                if (i.isDir) find(i.id)?.let { return it }
            }
            return null
        }
        return assertNotNull(find(null))
    }

    // ---- pure rules ----
    @Test fun theLinkIsTheBasePlusTheProducerPath() {
        assertEquals("https://share.example/files/abc", ShareUrl.build("https://share.example/", "/files/abc"))
        assertNull(ShareUrl.build(null, "/files/abc"))
        assertEquals("https://s.example/files/abc", ShareUrl.pick("https://s.example/files/abc", null, "https://x.example", "/files/abc"))
        assertEquals("https://s.example/files/abc", ShareUrl.pick(null, "https://s.example", "https://x.example", "/files/abc"))
        assertEquals("https://x.example/files/abc", ShareUrl.pick(null, null, "https://x.example", "/files/abc"))
        assertNull(ShareUrl.pick(null, null, null, "/files/abc"))
        assertNull(ShareUrl.build("share.example", "/files/abc"))          // no scheme
        assertNull(ShareUrl.build("https://share.example/path", "/files/abc"))
        assertNull(ShareUrl.build("https://user@share.example", "/files/abc"))
        assertEquals("https://share.example", ShareUrl.derive("https://files.example"))
        assertEquals("http://share.example.test", ShareUrl.derive("http://files.example.test/"))
        assertNull(ShareUrl.derive("https://other.example"))                // never guessed
    }

    @Test fun anExtensionNeverOffersADateThatShortensTheLink() {
        val l = ShareLink("a", expires = now + 5 * ShareRules.DAY_SEC)
        assertEquals(5, l.daysLeft(now))
        assertEquals(6, ShareLinksController.minExtendDays(l, now))
        assertTrue(ShareLinksController.canExtend(l, now))
        val near = l.copy(expires = now + 90 * ShareRules.DAY_SEC)
        assertFalse(ShareLinksController.canExtend(near, now))             // nothing above 90 left to pick
        assertFalse(ShareLinksController.canExtend(l.copy(state = "revoked"), now))
        assertFalse(ShareLinksController.canExtend(l.copy(expires = now - 1), now))
        assertEquals(2, ShareLinksController.minExtendDays(l.copy(expires = now + 1), now))
    }

    @Test fun theOptionsAreCheckedBeforeAnythingIsSent() {
        val ok = ShareOptions()
        assertNull(ShareLinksController.problem(listOf("i"), ok))
        assertEquals(ShareLinksController.Why.NO_ITEMS, ShareLinksController.problem(emptyList(), ok))
        assertEquals(ShareLinksController.Why.DAYS, ShareLinksController.problem(listOf("i"), ok.copy(days = 91)))
        assertEquals(ShareLinksController.Why.DAYS, ShareLinksController.problem(listOf("i"), ok.copy(days = 0)))
        assertEquals(ShareLinksController.Why.PASSWORD_SHORT, ShareLinksController.problem(listOf("i"), ok.copy(password = "short-pass")))
        assertNull(ShareLinksController.problem(listOf("i"), ok.copy(password = "twelve-chars")))
        assertEquals(ShareLinksController.Why.NOTE_LONG, ShareLinksController.problem(listOf("i"), ok.copy(note = "x".repeat(501))))
    }

    @Test fun theWireOmitsWhatHasNoValueAndTheGeneratedPasswordIsNeverNull() {
        assertEquals("""{"space":"alice","items":["u1"],"days":7,"mode":"download"}""", FilesJson.encodeToString(kotlinx.serialization.json.JsonObject.serializer(), ShareWire.create("alice", listOf("u1"), ShareOptions())))
        val full = ShareWire.create("alice", listOf("u1", "u2"), ShareOptions(days = 30, password = "a-long-password", note = "hi", viewOnly = true, title = " T "))
        assertEquals("""{"space":"alice","items":["u1","u2"],"days":30,"password":"a-long-password","note":"hi","title":"T","mode":"view"}""", FilesJson.encodeToString(kotlinx.serialization.json.JsonObject.serializer(), full))
        assertEquals("""{"days":9}""", FilesJson.encodeToString(kotlinx.serialization.json.JsonObject.serializer(), ShareWire.update(9, false)))
        assertEquals("""{"regenerate_password":true}""", FilesJson.encodeToString(kotlinx.serialization.json.JsonObject.serializer(), ShareWire.update(null, true)))
    }

    // ---- controller on the fake ----
    @Test fun aManagerCreatesAndTheServerGeneratesTheOnlyPassword() = runTest {
        val b = fake(); val c = ctl(b)
        val r = c.create("alice", listOf(itemId(b, "alice", "Taxes")), ShareOptions())
        assertIs<ShareLinksController.Created.Done>(r)
        assertNotNull(r.share.password)
        assertEquals(now + 7 * ShareRules.DAY_SEC, r.share.expires)
        assertEquals("/files/${r.share.id}", r.share.urlPath)
        assertFalse(r.share.unscanned)
        val mine = assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.id == r.share.id }
        assertNull(mine.password)                                           // the list never carries it
    }

    @Test fun aChosenPasswordIsNotEchoedBack() = runTest {
        val b = fake()
        val r = assertIs<ShareLinksController.Created.Done>(ctl(b).create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions(password = "my-own-passphrase")))
        assertNull(r.share.password)
    }

    @Test fun anEditorGets403AndAFolderOnlyPersonGets404() = runTest {
        val b = fake(); val c = ctl(b)
        val f = assertIs<ShareLinksController.Created.Failed>(c.create("family", listOf(itemId(b, "family", "Holidays")), ShareOptions()))
        assertIs<FilesError.Forbidden>(f.error)
        b.folderOnlySpaces.add("alice")
        val n = assertIs<ShareLinksController.Created.Failed>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions()))
        assertIs<FilesError.NotFound>(n.error)
    }

    @Test fun aDownScannerRefusesATooBigFileIsPublishedMarkedNotScannedAndBlockModeRefusesIt() = runTest {
        val b = fake(); val c = ctl(b)
        b.scanDown = true
        val down = assertIs<ShareLinksController.Created.Failed>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions()))
        assertEquals("scan_unavailable", down.error.code)
        assertEquals("error.files.scan_unavailable", down.error.i18nKey)
        // a file above what the scanner can take: the link is made and says it was not scanned (the server's default)
        b.scanDown = false; b.unscannableName = "shopping.md"
        val big = assertIs<ShareLinksController.Created.Done>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions()))
        assertTrue(big.share.unscanned)
        // the server in `block` mode refuses it
        b.overLimitBlocks = true
        val blocked = assertIs<ShareLinksController.Created.Failed>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions()))
        assertEquals("unscanned", blocked.error.code)
        assertEquals("error.files.unscanned", blocked.error.i18nKey)
        b.overLimitBlocks = false; b.unscannableName = null; b.scanOff = true
        val r = assertIs<ShareLinksController.Created.Done>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions()))
        assertTrue(r.share.unscanned)
        assertTrue(assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.id == r.share.id }.unscanned)
        b.scanOff = false; b.infectedName = "shopping.md"
        val bad = assertIs<ShareLinksController.Created.Failed>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions()))
        assertEquals("blocked", bad.error.code)
    }

    @Test fun extendingMovesTheDateFromNowAndTheTotalLifeIsCapped() = runTest {
        val b = fake(); val c = ctl(b)
        val made = assertIs<ShareLinksController.Created.Done>(c.create("alice", listOf(itemId(b, "alice", "Notes")), ShareOptions(days = 7))).share
        var link = assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.id == made.id }
        // 7 days left: 7 is below the floor (it would not extend), 8 is the least
        assertIs<ShareLinksController.Changed.Invalid>(c.extend(link, 7))
        link = assertIs<ShareLinksController.Changed.Done>(c.extend(link, 30)).link
        assertEquals(now + 30 * ShareRules.DAY_SEC, link.expires)
        // walk the clock to the cap (20 days a step, so the link is still active when it hits it): every extension reaches 30 days from then, until the 90 days of life run out
        var capped = false
        for (step in 1..10) {
            if (capped) break
            clock += 20 * ShareRules.DAY_SEC
            link = assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.id == made.id }
            when (val r = c.extend(link, 30)) {
                is ShareLinksController.Changed.Done -> { assertTrue(r.link.expires <= now + b.shareLifeCapDays * ShareRules.DAY_SEC); link = r.link }
                ShareLinksController.Changed.LifetimeCap -> capped = true
                else -> error("unexpected $r")
            }
        }
        assertTrue(capped)
    }

    @Test fun anEndedLinkNeverComesBack() = runTest {
        val b = fake(); val c = ctl(b)
        val links = assertIs<ShareLinksController.Listing.Ready>(c.list()).links
        val expired = links.first { it.state == ShareRules.STATE_EXPIRED }
        assertEquals(ShareLinksController.Changed.Ended, c.extend(expired.copy(expires = now + 1), 30))   // the server says not_active
        val active = links.first { it.isActive }
        assertEquals(ShareRules.STATE_REVOKED, assertIs<ShareLinksController.Changed.Done>(c.revoke(active)).link.state)
        assertEquals(ShareRules.STATE_REVOKED, assertIs<ShareLinksController.Changed.Done>(c.revoke(active)).link.state)   // idempotent
        assertEquals(ShareLinksController.Changed.Ended, c.regeneratePassword(active))
    }

    @Test fun regeneratingGivesTheNewPasswordOnce() = runTest {
        val b = fake(); val c = ctl(b)
        val active = assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.isActive }
        val l = assertIs<ShareLinksController.Changed.Done>(c.regeneratePassword(active)).link
        assertNotNull(l.password)
        assertNull(assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.id == active.id }.password)
    }

    @Test fun aFailureIsReportedNotThrown() = runTest {
        val b = fake(); val c = ctl(b)
        b.failures.add(FilesError.Unreachable("down"))
        assertIs<ShareLinksController.Listing.Failed>(c.list())
        val notes = itemId(b, "alice", "Notes")
        b.failures.add(FilesError.Timeout("slow"))
        assertIs<ShareLinksController.Created.Failed>(c.create("alice", listOf(notes), ShareOptions()))
    }

    @Test fun theGateRefusesWithoutTheCapability() = runTest {
        val b = GatedBackend(FakeBackend(capabilities = Capabilities.NATIVE))       // no EXTERNAL_LINKS in NATIVE
        assertIs<ShareLinksController.Listing.Failed>(ctl(b).list()).error.let { assertIs<FilesError.CapabilityMissing>(it) }
    }

    // ---- NativeBackend wire ----
    private val seen = ArrayList<HttpRequestData>()
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private fun native(status: () -> HttpStatusCode = { HttpStatusCode.OK }, body: (HttpRequestData) -> String = { "{}" }): NativeBackend {
        val engine = MockEngine { req ->
            seen.add(req)
            val st = status()
            if (st.value < 300) respond(body(req), st, json) else respondError(st, body(req), json)
        }
        return NativeBackend("https://files.example.test/", { "sbmcp_test" }, HttpClient(engine))
    }

    @Test fun theRoutesAreNotUnderV1Files() = runTest {
        val b = native(body = { r -> if (r.method == HttpMethod.Get) """{"shares":[{"id":"s1","title":"T","state":"active","created":1,"expires":2,"bytes":3,"entries":1,"max_downloads":null,"mode":"download","scan":"unscanned","space":"alice","downloads":4,"last_access":null,"failed_attempts":0}]}""" else """{"id":"s1","producer":"files","title":"T","state":"revoked","created":1,"expires":2}""" })
        val l = b.shareLinks().single()
        assertEquals("https://files.example.test/v1/share-links", seen.last().url.toString())
        assertTrue(l.unscanned); assertEquals(4, l.downloads); assertEquals("/files/s1", l.urlPath)
        b.revokeShareLink("s1")
        assertEquals(HttpMethod.Delete, seen.last().method)
        assertEquals("https://files.example.test/v1/share-links/s1", seen.last().url.toString())
        b.updateShareLink("s1", days = 9)
        assertEquals(HttpMethod.Patch, seen.last().method)
        assertEquals("""{"days":9}""", (seen.last().body as TextContent).text)
        assertEquals("Bearer sbmcp_test", seen.last().headers[HttpHeaders.Authorization])
    }

    @Test fun createDecodesTheServersShapeAndMapsItsErrors() = runTest {
        var st = HttpStatusCode.Created
        var body = """{"id":"s2","url_path":"/files/s2","title":"T","expires":9,"entries":2,"bytes":5,"scan":"clean","password":"gen-erated-pass-1"}"""
        val b = native({ st }, { body })
        val c = b.createShareLink("alice", listOf("u1"), ShareOptions())
        assertEquals("gen-erated-pass-1", c.password); assertEquals("/files/s2", c.urlPath)
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("https://files.example.test/v1/share-links", seen.last().url.toString())
        st = HttpStatusCode.Forbidden; body = """{"error":{"code":"forbidden","message":"x"}}"""
        assertIs<FilesError.Forbidden>(runCatching { b.createShareLink("alice", listOf("u1"), ShareOptions()) }.exceptionOrNull())
        st = HttpStatusCode.NotFound; body = """{"error":{"code":"not_found","message":"x"}}"""
        assertIs<FilesError.NotFound>(runCatching { b.createShareLink("alice", listOf("u1"), ShareOptions()) }.exceptionOrNull())
        st = HttpStatusCode.Conflict; body = """{"error":{"code":"lifetime_cap","message":"x"}}"""
        val e = assertIs<FilesError>(runCatching { b.updateShareLink("s2", days = 30) }.exceptionOrNull())
        assertEquals("lifetime_cap", e.code); assertEquals("error.files.lifetime_cap", e.i18nKey)
    }

    @Test fun theScanCodesKeepTheirOwnCodeAndStatusClass() {
        val un = FilesError.fromHttp(503, """{"error":{"code":"scan_unavailable","message":"x"}}""")
        assertEquals("scan_unavailable", un.code); assertEquals(Retry.LATER, un.retry)
        val big = FilesError.fromHttp(422, """{"error":{"code":"unscanned","message":"x"}}""")
        assertEquals("unscanned", big.code); assertEquals(Retry.NEVER, big.retry)
        assertEquals("blocked", FilesError.fromHttp(422, """{"error":{"code":"blocked"}}""").code)
    }

    @Test fun theLinksProbeIsIndependentOfTheFolderProbe() = runTest {
        var st = HttpStatusCode.OK
        val b = native({ st })
        assertFalse(Capability.EXTERNAL_LINKS in b.capabilities)
        b.refreshCapabilities()
        assertTrue(Capability.EXTERNAL_LINKS in b.capabilities); assertTrue(Capability.SHARE_FOLDER in b.capabilities)
        assertEquals("https://files.example.test/v1/share-links", seen.last().url.toString())
        st = HttpStatusCode.BadGateway; b.refreshCapabilities()
        assertTrue(Capability.EXTERNAL_LINKS in b.capabilities)             // a bad moment says nothing
        st = HttpStatusCode.NotFound; b.refreshCapabilities()
        assertFalse(Capability.EXTERNAL_LINKS in b.capabilities)
    }

    @Test fun onlyTheManagerGateOffersTheAction() {
        val caps = Capabilities(Capabilities.NATIVE.supported + Capability.EXTERNAL_LINKS)
        assertTrue(FilesGate.allowed(FilesAction.CREATE_EXTERNAL_LINK, caps, SpaceRole.OWNER))
        assertFalse(FilesGate.allowed(FilesAction.CREATE_EXTERNAL_LINK, caps, SpaceRole.WRITE))
        assertFalse(FilesGate.allowed(FilesAction.CREATE_EXTERNAL_LINK, Capabilities.NATIVE, SpaceRole.OWNER))
    }

    // ---- the server's own range (GET /v1/share-links/config) ----
    @Test fun theRangeComesFromTheServerNotFromTheBuiltInNinety() = runTest {
        val b = fake().apply { shareSettingsNow = shareSettingsNow.copy(defaultDays = 14, maxDays = 30) }
        val c = ctl(b)
        assertEquals(ShareRules.MAX_DAYS, c.config.maxDays)                        // before the answer: the built-in range
        assertEquals(30, c.loadConfig().maxDays)
        assertEquals(14, c.config.defaultDays)
        val id = itemId(b, "alice", "shopping.md")
        assertEquals(ShareLinksController.Why.DAYS, assertIs<ShareLinksController.Created.Invalid>(c.create("alice", listOf(id), ShareOptions(days = 31))).why)
        assertIs<ShareLinksController.Created.Done>(c.create("alice", listOf(id), ShareOptions(days = 30)))
        val link = assertIs<ShareLinksController.Listing.Ready>(c.list()).links.first { it.isActive && it.daysLeft(clock) >= 5 }
        assertEquals(ShareLinksController.Changed.Invalid(ShareLinksController.Why.DAYS), c.extend(link, 31))
    }

    @Test fun aServerWithoutTheRouteKeepsTheBuiltInRange() = runTest {
        val b = fake().apply { shareConfigRoute = false }
        val c = ctl(b)
        assertEquals(ShareConfig.FALLBACK, c.loadConfig())
        assertEquals(90, c.config.maxDays)
        assertEquals(7, c.config.defaultDays)
        // an unreachable server too: the creation is checked by the server anyway
        b.failures.addLast(FilesError.Unreachable("down"))
        assertEquals(ShareConfig.FALLBACK, ctl(b).loadConfig())
    }

    @Test fun nonsenseFromTheServerNeverGivesAnEmptyRange() {
        val s = ShareConfig(minDays = 0, defaultDays = 99, maxDays = -3).sane()
        assertEquals(1, s.minDays); assertEquals(1, s.maxDays); assertEquals(1, s.defaultDays)
        assertEquals(1..1, s.range)
    }

    @Test fun thePersonsLimitsAreShownAsNullMeansNone() = runTest {
        val b = fake().apply { shareCallerLimits = ShareLimits(maxBytes = 50L * 1024 * 1024, maxActive = 5, quotaBytes = null) }
        val c = ctl(b).loadConfig()
        assertTrue(c.limits.hasMaxBytes); assertTrue(c.limits.hasMaxActive); assertFalse(c.limits.hasQuota)
    }

    @Test fun configIsReadFromTheRouteAndDecoded() = runTest {
        val b = native(body = { """{"min_days":1,"default_days":10,"max_days":45,"scan":true,"over_limit":"block","scan_max_bytes":1048576,"limits":{"max_bytes":null,"max_active":3,"quota_bytes":null},"usage":{"active":2,"bytes":2048},"future_field":1}""" })
        val c = b.shareConfig()
        assertEquals("https://files.example.test/v1/share-links/config", seen.last().url.toString())
        assertEquals(HttpMethod.Get, seen.last().method)
        assertEquals(45, c.maxDays); assertTrue(c.blocksOverLimit); assertEquals(3L, c.limits.maxActive); assertEquals(2L, c.usage.active)
    }

    // ---- the administrator's settings (PATCH /v1/share-links/settings) ----
    @Test fun onlyTheAdministratorGetsTheSettings() = runTest {
        val b = fake()
        assertEquals(ShareSettingsController.Loaded.NotAvailable, ShareSettingsController(b).load())          // 403
        b.shareAdmin = true
        assertIs<ShareSettingsController.Loaded.Ready>(ShareSettingsController(b).load())
        b.failures.addLast(FilesError.Unreachable("down"))
        assertIs<ShareSettingsController.Loaded.Failed>(ShareSettingsController(b).load())
    }

    @Test fun saveSendsOnlyWhatChangedAndTheServerObeysIt() = runTest {
        val b = fake().apply { shareAdmin = true }
        val ctl = ShareSettingsController(b)
        val v = assertIs<ShareSettingsController.Loaded.Ready>(ctl.load()).view
        val form = ShareSettingsForm.of(v.effective).copy(defaultDays = 3, maxDays = 20, maxMb = 200, maxActive = 4)
        assertEquals("""{"default_days":3,"max_days":20,"max_mb":200,"max_active":4}""", ShareSettingsController.patch(v.effective, form).toString())
        val after = assertIs<ShareSettingsController.Saved.Done>(ctl.save(v, form)).view
        assertEquals(20, after.effective.maxDays); assertEquals(200L, after.effective.maxMb)
        assertEquals(20, ShareLinksController(b) { clock }.loadConfig().maxDays)                              // what people see follows
        // nothing changed: no call at all
        val calls = b.callLog.size
        assertIs<ShareSettingsController.Saved.Done>(ctl.save(after, ShareSettingsForm.of(after.effective)))
        assertEquals(calls, b.callLog.size)
        // "no limit" goes back as 0
        val cleared = ShareSettingsForm.of(after.effective).copy(maxMb = null)
        assertEquals("""{"max_mb":0}""", ShareSettingsController.patch(after.effective, cleared).toString())
    }

    @Test fun theFormIsCheckedBeforeAnythingIsSent() = runTest {
        val b = fake().apply { shareAdmin = true }
        val ctl = ShareSettingsController(b)
        val v = assertIs<ShareSettingsController.Loaded.Ready>(ctl.load()).view
        val ok = ShareSettingsForm.of(v.effective)
        suspend fun why(f: ShareSettingsForm) = assertIs<ShareSettingsController.Saved.Invalid>(ctl.save(v, f)).why
        assertEquals(ShareSettingsController.Why.DAYS, why(ok.copy(maxDays = 91)))
        assertEquals(ShareSettingsController.Why.DAYS, why(ok.copy(defaultDays = 0)))
        assertEquals(ShareSettingsController.Why.DEFAULT_ABOVE_MAX, why(ok.copy(defaultDays = 10, maxDays = 5)))
        assertEquals(ShareSettingsController.Why.SIZE, why(ok.copy(maxMb = 100_000_001)))
        assertEquals(ShareSettingsController.Why.COUNT, why(ok.copy(maxActive = 1_000_001)))
        assertEquals(ShareSettingsController.Why.OVER_LIMIT, why(ok.copy(overLimit = "maybe")))
        assertFalse(b.callLog.contains("patchShareSettings"))
    }

    @Test fun theScanCanBeTurnedOnHereButNeverOff() = runTest {
        val b = fake().apply { shareAdmin = true; shareSettingsNow = shareSettingsNow.copy(scan = false) }
        val ctl = ShareSettingsController(b)
        val off = assertIs<ShareSettingsController.Loaded.Ready>(ctl.load()).view
        assertEquals("""{"scan":true}""", ShareSettingsController.patch(off.effective, ShareSettingsForm.of(off.effective).copy(scan = true)).toString())
        val on = assertIs<ShareSettingsController.Saved.Done>(ctl.save(off, ShareSettingsForm.of(off.effective).copy(scan = true))).view
        assertTrue(on.effective.scan)
        assertEquals(ShareSettingsController.Why.SCAN_OFF, assertIs<ShareSettingsController.Saved.Invalid>(ctl.save(on, ShareSettingsForm.of(on.effective).copy(scan = false))).why)
    }

    @Test fun aNonAdministratorsWriteIsRefusedByTheServer() = runTest {
        val b = fake()
        val v = ShareSettingsView()
        val r = ShareSettingsController(b).save(v, ShareSettingsForm.of(v.effective).copy(maxDays = 10))
        assertIs<FilesError.Forbidden>(assertIs<ShareSettingsController.Saved.Failed>(r).error)
    }

    @Test fun settingsUseTheSettingsRouteAndAPatchBody() = runTest {
        val view = """{"stored":{},"environment":{"default_days":7,"max_days":90,"max_mb":0,"max_active":0,"quota_mb":0,"scan":true,"over_limit":"allow_unscanned","scan_max_mb":25},"effective":{"default_days":7,"max_days":30,"max_mb":0,"max_active":0,"quota_mb":0,"scan":true,"over_limit":"block","scan_max_mb":25},"ceilings":{"max_days":90,"max_mb":100000000,"max_active":1000000,"scan_max_mb":25}}"""
        val b = native(body = { view })
        assertEquals("block", b.shareSettings().effective.overLimit)
        assertEquals("https://files.example.test/v1/share-links/settings", seen.last().url.toString())
        b.patchShareSettings(kotlinx.serialization.json.buildJsonObject { put("max_days", kotlinx.serialization.json.JsonPrimitive(30)) })
        assertEquals(HttpMethod.Patch, seen.last().method)
        assertEquals("""{"max_days":30}""", (seen.last().body as TextContent).text)
        assertEquals(25L, b.patchShareSettings(kotlinx.serialization.json.JsonObject(emptyMap())).ceilings.scanMaxMb)
    }

    @Test fun theGateRefusesTheNewRoutesWithoutTheCapability() = runTest {
        val b = GatedBackend(FakeBackend(capabilities = Capabilities.NATIVE))
        assertIs<FilesError.CapabilityMissing>(runCatching { b.shareConfig() }.exceptionOrNull())
        assertIs<ShareSettingsController.Loaded.Failed>(ShareSettingsController(b).load())
    }
}
