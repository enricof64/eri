// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui.artifacts

import io.github.enricof64.eri.shared.history.ArtifactContent
import io.github.enricof64.eri.shared.history.ArtifactList
import io.github.enricof64.eri.shared.history.ArtifactPage
import io.github.enricof64.eri.shared.history.ArtifactShareConfig
import io.github.enricof64.eri.shared.history.ArtifactShareInfo
import io.github.enricof64.eri.shared.history.ArtifactShareLink
import io.github.enricof64.eri.shared.history.ArtifactShareMade
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** «Share with a link» of an artifact: when the action is offered, what is checked before sending, what each error says, the one-time password. */
@OptIn(ExperimentalCoroutinesApi::class)
class ArtifactShareModelTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private class Fake(var config: ArtifactShareConfig? = ArtifactShareConfig(enabled = true, folder = "Shared from chat")) : ArtifactSource {
        val created = mutableListOf<List<Any?>>()
        val revoked = mutableListOf<String>()
        var links = mutableListOf(ArtifactShareLink(id = "S1", url = "https://share.example/files/S1", expires = 1e12))
        var fail: BrainApiException? = null
        override suspend fun list(conversationId: String) = ArtifactList(conversationId, emptyList())
        override suspend fun all(before: Double?) = ArtifactPage(emptyList())
        override suspend fun get(id: String, version: Int?): ArtifactContent = error("unused")
        override suspend fun render(id: String, version: Int?, theme: String, lang: String) = ""
        override suspend fun download(id: String, version: Int?) = ByteArray(0)
        override suspend fun shareConfig() = config
        override suspend fun shareLinks(id: String) = links.toList()
        override suspend fun createShare(id: String, version: Int?, days: Int, password: String?, maxDownloads: Int?): ArtifactShareMade {
            fail?.let { throw it }
            created += listOf(id, version, days, password, maxDownloads)
            return ArtifactShareMade(ArtifactShareInfo("S2", "https://share.example/files/S2"), password = password ?: "generated-by-server")
        }
        override suspend fun revokeShare(id: String, shareId: String) { revoked += shareId; links.removeAll { it.id == shareId } }
    }

    private fun model(f: Fake) = ArtifactShareModel(CoroutineScope(UnconfinedTestDispatcher()), f)

    @Test fun theActionIsOfferedOnlyWhenTheServerSaysSoAndNeverForCardsOrMaps() {
        val on = ArtifactShareConfig(enabled = true)
        assertTrue(ArtifactShareRules.offered(on, "markdown"))
        assertFalse(ArtifactShareRules.offered(on, "ui"))
        assertFalse(ArtifactShareRules.offered(on, "map"))
        assertFalse(ArtifactShareRules.offered(null, "markdown"))
        assertFalse(ArtifactShareRules.offered(ArtifactShareConfig(enabled = false, reason = "links_off"), "markdown"))
    }

    @Test fun aHintIsGivenOnlyWhenLinksAreOffOrNotSetUp() {
        assertEquals(ShareHint.LINKS_OFF, ArtifactShareRules.hint(ArtifactShareConfig(reason = "links_off")))
        assertEquals(ShareHint.NOT_CONFIGURED, ArtifactShareRules.hint(ArtifactShareConfig(reason = "not_configured")))
        assertNull(ArtifactShareRules.hint(ArtifactShareConfig(reason = "not_allowed")))
        assertNull(ArtifactShareRules.hint(ArtifactShareConfig(enabled = true)))
        assertNull(ArtifactShareRules.hint(null))
    }

    @Test fun whatIsTypedIsCheckedBeforeAnythingIsSent() {
        val cfg = ArtifactShareConfig(enabled = true, maxDays = 30)
        assertNull(ArtifactShareRules.problem(cfg, 7, false, "", null))
        assertEquals(ShareProblem.DAYS, ArtifactShareRules.problem(cfg, 0, false, "", null))
        assertEquals(ShareProblem.DAYS, ArtifactShareRules.problem(cfg, 31, false, "", null))
        assertEquals(ShareProblem.PASSWORD, ArtifactShareRules.problem(cfg, 7, true, "short", null))
        assertNull(ArtifactShareRules.problem(cfg, 7, true, "a-long-chosen-pass", null))
        assertEquals(ShareProblem.DOWNLOADS, ArtifactShareRules.problem(cfg, 7, false, "", 0))
        assertEquals(3, ArtifactShareRules.daysLeft(1000.0 + 3 * 86400 - 1, 1000.0))
        assertEquals(0, ArtifactShareRules.daysLeft(1000.0, 1000.0))
    }

    @Test fun serverCodesMapToTheirOwnMessageAndAnythingElseToTheGenericOne() {
        assertEquals(ShareError.SCAN_UNAVAILABLE, ShareError.fromCode("share.scan_unavailable"))
        assertEquals(ShareError.UNSCANNED, ShareError.fromCode("share.unscanned"))
        assertEquals(ShareError.BLOCKED, ShareError.fromCode("share.blocked"))
        assertEquals(ShareError.DISABLED, ShareError.fromCode("share.disabled"))
        assertEquals(ShareError.NO_PERSONAL_SPACE, ShareError.fromCode("share.no_space_of_yours"))
        assertEquals(ShareError.GENERIC, ShareError.fromCode("share.surprise"))
        assertEquals(ShareError.GENERIC, ShareError.fromCode("auth.missing"))
        assertEquals(ShareError.GENERIC, ShareError.fromCode(null))
    }

    @Test fun createSendsTheChoicesAndKeepsThePasswordOnlyInMemory() = runTest {
        val f = Fake()
        val m = model(f)
        m.loadConfig()
        m.open("art-1")
        assertEquals(listOf("S1"), m.state.value.links.map { it.id })
        m.create(version = 2, days = 3, ownPassword = false, password = "ignored-ignored-ignored", maxDownloads = 5)
        assertEquals(listOf<List<Any?>>(listOf("art-1", 2, 3, null, 5)), f.created, "no password is sent unless the person chose one")
        assertEquals("generated-by-server", m.state.value.made?.password)
        m.close()
        assertNull(m.state.value.made, "closing the sheet forgets the password")
    }

    @Test fun aChosenPasswordIsSentAsIs() = runTest {
        val f = Fake()
        val m = model(f)
        m.loadConfig(); m.open("art-1")
        m.create(null, 7, true, "a-long-chosen-pass", null)
        assertEquals(listOf<Any?>("art-1", null, 7, "a-long-chosen-pass", null), f.created.single())
    }

    @Test fun badInputIsRefusedWithoutACallAndAServerErrorKeepsItsCode() = runTest {
        val f = Fake()
        val m = model(f)
        m.loadConfig(); m.open("art-1")
        m.create(null, 7, true, "short", null)
        assertEquals(ShareError.PASSWORD, m.state.value.error)
        assertTrue(f.created.isEmpty())
        f.fail = BrainApiException(422, "share.blocked", "x")
        m.create(null, 7, false, "", null)
        assertEquals(ShareError.BLOCKED, m.state.value.error)
        assertFalse(m.state.value.busy)
        assertNull(m.state.value.made)
    }

    @Test fun revokingDropsTheLinkFromTheList() = runTest {
        val f = Fake()
        val m = model(f)
        m.loadConfig(); m.open("art-1")
        m.revoke("S1")
        assertEquals(listOf("S1"), f.revoked)
        assertTrue(m.state.value.links.isEmpty())
    }

    @Test fun aSourceThatCannotShareLeavesTheActionHidden() = runTest {
        val m = model(Fake(config = null))
        m.loadConfig()
        assertNull(m.state.value.config)
        assertFalse(ArtifactShareRules.offered(m.state.value.config, "markdown"))
    }

    @Test fun theDemoSourceSupportsTheWholeFlow() = runTest {
        val m = ArtifactShareModel(CoroutineScope(UnconfinedTestDispatcher()), FixtureArtifactSource())
        m.loadConfig()
        assertTrue(ArtifactShareRules.offered(m.state.value.config, "markdown"))
        val id = ArtifactFixtures.ALL.first().id
        m.open(id)
        m.create(null, 5, false, "", null)
        assertTrue(m.state.value.made?.share?.url.orEmpty().startsWith("https://share.example/"))
        assertEquals(1, m.state.value.links.size)
        m.revoke(m.state.value.links.single().id)
        assertTrue(m.state.value.links.isEmpty())
    }
}
