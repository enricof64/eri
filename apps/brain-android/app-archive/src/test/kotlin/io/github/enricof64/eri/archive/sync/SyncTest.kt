// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SyncTest {
    private val folder = SyncFolder("/storage/emulated/0/Download", "alice-downloads", "alice-phone", "profile-1")

    private class FakeEngine(var answer: String, override val available: Boolean = true) : SyncEngine {
        var lastConfig: String? = null
        override fun runPass(configJson: String): String { lastConfig = configJson; return answer }
        override fun readStatus(dir: String): String = answer
    }

    @Test fun wifiOnlyWaitsOnMeteredAndBatteryLowAlwaysWaits() {
        val s = SyncSettings()
        assertEquals(RunDecision.RUN, SyncRules.mayRun(s, unmetered = true, connected = true, charging = false, batteryLow = false))
        assertEquals(RunDecision.WAIT_WIFI, SyncRules.mayRun(s, unmetered = false, connected = true, charging = false, batteryLow = false))
        assertEquals(RunDecision.WAIT_BATTERY, SyncRules.mayRun(s, true, true, true, batteryLow = true))
        assertEquals(RunDecision.WAIT_WIFI, SyncRules.mayRun(SyncSettings(wifiOnly = false), unmetered = false, connected = false, charging = true, batteryLow = false))
        assertEquals(RunDecision.RUN, SyncRules.mayRun(SyncSettings(wifiOnly = false), unmetered = false, connected = true, charging = false, batteryLow = false))
    }

    @Test fun chargingOnlyIsOffByDefaultAndWaitsWhenOn() {
        assertFalse(SyncSettings().chargingOnly)
        assertEquals(RunDecision.WAIT_CHARGING, SyncRules.mayRun(SyncSettings(chargingOnly = true), true, true, charging = false, batteryLow = false))
    }

    @Test fun theConfigCarriesWhatTheEngineNeedsAndNothingElse() {
        val t = SyncRules.passConfig(folder, "https://files.example.org", "erif_invented", adopt = true)
        listOf("\"dir\":\"/storage/emulated/0/Download\"", "\"space\":\"alice-downloads\"", "\"device\":\"alice-phone\"", "\"adopt\":true", "\"url\":\"https://files.example.org\"").forEach { assertTrue(it in t, it) }
        assertFalse("ca_file" in t)
    }

    @Test fun anInSyncFolderParsesWithItsCounts() {
        val r = PassResult.parse("""{"ok":true,"rounds":2,"converged":true,"status":{"state":"idle","last_in_step":1700000000,"quarantined":[{"path":"a.txt","why":"x"}],"blocked":[]}}""")
        assertEquals(SyncState.IDLE, r.state)
        assertTrue(r.converged)
        assertEquals(1, r.quarantined)
        assertEquals(1700000000L, r.lastInStep)
        assertFalse(r.retry)
    }

    @Test fun filesKeptAsideAtTheStartAreNotFilesThatNeedYou() {
        val r = PassResult.parse("""{"ok":true,"converged":true,"status":{"state":"idle","quarantined":[{"path":"old-invoice-alice.pdf","why":"no_sync_history"},{"path":"x.txt","why":"deleted_on_server"}]}}""")
        assertEquals(1, r.kept)
        assertEquals(1, r.quarantined)
    }

    @Test fun waitingAndOfflineAskForAnotherPassAndNeedsConfirmationDoesNot() {
        fun st(s: String) = PassResult.parse("""{"ok":true,"converged":false,"status":{"state":"$s"}}""")
        assertTrue(st("waiting").retry)
        assertTrue(st("offline").retry)
        assertFalse(st("needs_confirmation").retry)
        assertFalse(st("revoked").retry)
        assertFalse(st("disk_full").retry)
        assertFalse(st("root_missing").retry)
    }

    @Test fun aStateThisVersionDoesNotKnowIsNeverInStep() {
        assertEquals(SyncState.WAITING, SyncState.fromWire("something_new"))
    }

    @Test fun errorsAndGarbageAreResultsNotCrashes() {
        val busy = PassResult.parse("""{"error":{"code":"busy","message":"another pass"}}""")
        assertEquals(SyncState.ERROR, busy.state)
        assertEquals("busy", busy.errorCode)
        assertTrue(busy.retry)
        val bad = PassResult.parse("not json")
        assertEquals(SyncState.ERROR, bad.state)
        assertFalse(bad.retry)
    }

    @Test fun withoutTheLibraryTheRunnerSaysSoAndNeverCalls() {
        val e = FakeEngine("{}", available = false)
        assertEquals(SyncState.NO_ENGINE, SyncRunner(e).run(folder, "https://x.example.org", "erif_t", false).state)
        assertNull(e.lastConfig)
    }

    @Test fun theRunnerHandsTheConfigAndReadsTheAnswer() {
        val e = FakeEngine("""{"ok":true,"converged":true,"status":{"state":"idle"}}""")
        val r = SyncRunner(e).run(folder, "https://files.example.org", "erif_invented", adopt = false)
        assertEquals(SyncState.IDLE, r.state)
        assertTrue("\"adopt\":false" in e.lastConfig!!)
    }

    private class MemPrefs : SyncPrefs {
        val m = HashMap<String, String>()
        override fun get(key: String) = m[key]
        override fun put(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    @Test fun theFolderAndItsRulesAreRememberedAndRemovedWithoutAToken() {
        val p = MemPrefs()
        val s = SyncStore(p)
        assertNull(s.folder())
        assertEquals(SyncSettings(), s.settings())
        s.save(folder, adopt = true)
        s.saveSettings(SyncSettings(wifiOnly = false, chargingOnly = true))
        assertEquals(folder, SyncStore(p).folder())
        assertTrue(s.adopt())
        s.adoptDone()
        assertFalse(s.adopt())
        assertEquals(SyncSettings(false, true), s.settings())
        assertTrue(p.m.values.none { "erif_" in it }, "no token is stored here")
        s.remove()
        assertNull(s.folder())
    }

    @Test fun theSummaryCountsWhatTheFirstPassWouldSendAndSkipsTheEngineFolder() {
        val d = Files.createTempDirectory("dl").toFile()
        java.io.File(d, "invoice-alice.pdf").writeText("12345")
        java.io.File(d, "sub").mkdirs()
        java.io.File(d, "sub/photo.jpg").writeText("123")
        java.io.File(d, ".eri-sync").mkdirs()
        java.io.File(d, ".eri-sync/state.sqlite").writeText("xxxxxxxxxx")
        assertEquals(2 to 8L, SyncPaths.summary(d))
        assertEquals("/storage/emulated/0/Download", SyncPaths.downloads("/storage/emulated/0/"))
    }

    private val digest = "3f9c0a1b2d4e5f60"
    private fun held(state: String = "needs_confirmation", extra: String = "") =
        """{"ok":true,"converged":false,"status":{"state":"$state","reason":"mass_delete_held","mass_delete":{"digest":"$digest","count":40,"on_server":30,"here":10,"known":40,"percent":100,"recent":0,"why":"cap","paths":[{"path":"Notes/a.txt","side":"server","is_dir":false,"files":1},{"path":"Photos","side":"here","is_dir":true,"files":39}],"more":5}$extra}}"""

    @Test fun aHeldSetIsReadWithItsDigestAndOnlyWhileItIsHeld() {
        val r = PassResult.parse(held())
        val m = r.massDelete!!
        assertEquals(digest, m.digest)
        assertEquals(30, m.onServer)
        assertEquals(10, m.here)
        assertEquals("cap", m.why)
        assertTrue(m.paths[1].isDir)
        assertEquals(39, m.paths[1].files)
        assertFalse(r.retry)
        assertNull(PassResult.parse(held("syncing")).massDelete)
        assertNull(PassResult.parse(held().replace(digest, "nope")).massDelete)
    }

    @Test fun anAnswerIsOneDigestInTheConfigAndNeverTheOldBoolean() {
        val c = SyncRules.passConfig(folder, "https://files.example.org", "erif_invented", adopt = false, answer = MassAnswer.Confirm(digest))
        assertTrue("\"confirm_mass_delete_digest\":\"$digest\"" in c)
        assertFalse("restore_mass_delete_digest" in c)
        val r = SyncRules.passConfig(folder, "https://files.example.org", "erif_invented", adopt = false, answer = MassAnswer.Restore(digest))
        assertTrue("\"restore_mass_delete_digest\":\"$digest\"" in r)
        assertFalse("confirm_mass_delete" in r)
        assertFalse("mass_delete" in SyncRules.passConfig(folder, "u", "t", false))
        listOf("", "abc", "3F9C0A1B2D4E5F60", "3f9c0a1b2d4e5f6g", "3f9c0a1b2d4e5f601").forEach { bad ->
            assertFailsWith<IllegalArgumentException>(bad) { MassAnswer.Confirm(bad) }
            assertFailsWith<IllegalArgumentException>(bad) { MassAnswer.Restore(bad) }
        }
    }

    @Test fun theRunnerSendsTheAnswerAndRetriesWhenAnotherPassIsAtWork() {
        val e = FakeEngine("""{"error":{"code":"busy"}}""")
        var calls = 0
        val busyThenDone = object : SyncEngine {
            override val available = true
            override fun runPass(configJson: String): String { calls++; e.lastConfig = configJson; return if (calls < 3) e.answer else held("idle", ",\"x\":1").replace("\"mass_delete\":", "\"mass_delete_answer\":{\"digest\":\"$digest\",\"action\":\"confirm\",\"result\":\"applied\"},\"old\":") }
            override fun readStatus(dir: String) = e.answer
        }
        val r = SyncRunner(busyThenDone).answer(folder, "u", "t", MassAnswer.Confirm(digest), retries = 3, pauseMs = 0)
        assertEquals(3, calls)
        assertEquals(MassOutcome.APPLIED, MassOutcome.of(r))
        assertTrue(digest in e.lastConfig!!)
    }

    @Test fun theOutcomeIsToldFromWhatThePassReturned() {
        fun p(state: String, result: String?) = PassResult.parse(
            """{"ok":true,"converged":false,"status":{"state":"$state"${if (result != null) ",\"mass_delete_answer\":{\"digest\":\"$digest\",\"action\":\"confirm\",\"result\":\"$result\"}" else ""}}}""",
        )
        assertEquals(MassOutcome.APPLIED, MassOutcome.of(p("idle", "applied")))
        assertEquals(MassOutcome.APPLIED, MassOutcome.of(p("idle", "nothing_held")))
        assertEquals(MassOutcome.CHANGED, MassOutcome.of(p("needs_confirmation", "stale")))
        assertEquals(MassOutcome.HELD_AGAIN, MassOutcome.of(p("needs_confirmation", null)))
        assertEquals(MassOutcome.BUSY, MassOutcome.of(PassResult.parse("""{"error":{"code":"busy"}}""")))
        assertEquals(MassOutcome.FAILED, MassOutcome.of(PassResult.parse("""{"error":{"code":"config"}}""")))
        assertEquals(MassOutcome.FAILED, MassOutcome.of(p("idle", null))) // no word about the answer: not claimed as done
    }

    @Test fun theViewListsTheFirstPathsCountsTheRestAndCutsLongNames() {
        val paths = (1..50).map { HeldPath("d/f$it.txt", "server", false, 1) }
        val m = MassDelete(digest, 80, 80, 0, 100, "cap", paths, more = 30)
        val (first, more) = MassDeleteView.listed(m)
        assertEquals(MassDeleteView.SHOWN, first.size)
        assertEquals(50 - MassDeleteView.SHOWN + 30, more)
        assertEquals(0, MassDeleteView.listed(m.copy(paths = paths.take(2), more = 0)).second)
        assertEquals(MassDeleteView.Side.SERVER, MassDeleteView.side(m))
        assertEquals(MassDeleteView.Side.HERE, MassDeleteView.side(m.copy(onServer = 0, here = 3)))
        assertEquals(MassDeleteView.Side.BOTH, MassDeleteView.side(m.copy(onServer = 2, here = 3)))
        assertEquals("a/b.txt", MassDeleteView.elide("a/b.txt"))
        val e = MassDeleteView.elide("Documents/" + "x".repeat(80) + "/report.pdf", 30)
        assertEquals(30, e.length)
        assertTrue(e.startsWith("Documents/") && e.endsWith("report.pdf"))
        assertTrue(MassDeleteView.sameSet(m, m.copy(count = 81)))
        assertFalse(MassDeleteView.sameSet(m, m.copy(digest = "0000000000000001")))
        assertFalse(MassDeleteView.sameSet(null, m))
    }
}
