// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.sync

import java.nio.file.Files
import kotlin.test.Test
import kotlin.test.assertEquals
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
}
