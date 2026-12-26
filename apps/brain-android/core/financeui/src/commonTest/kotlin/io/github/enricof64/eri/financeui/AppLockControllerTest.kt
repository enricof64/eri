// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The lock state machine with fakes: no platform, no UI, no real clock. */
class AppLockControllerTest {
    private class FakeAuth(var availability: LockAvailability = LockAvailability.AVAILABLE, var next: AuthResult = AuthResult.Success) : DeviceAuthenticator {
        var prompts = 0
        override fun availability() = availability
        override suspend fun authenticate(prompt: LockPrompt): AuthResult { prompts++; return next }
    }

    private val prompt = LockPrompt("t", "r")
    private var now = 1_000_000L
    private val auth = FakeAuth()
    private val settings = MemoryLockSettings()
    private fun lock() = AppLockController(auth, settings) { now }

    @Test fun coldStartIsLockedByDefault() {
        assertEquals(LockState.Locked(LockReason.START), lock().state.value)
        assertTrue(settings.enabled, "default ON for Finance")
        assertEquals(60_000L, settings.idleTimeoutMs, "default idle time is one minute")
    }

    @Test fun disabledStartsUnlockedAndNeverLocks() = runTest {
        settings.enabled = false
        val c = lock()
        assertTrue(c.isUnlocked)
        c.onBackground(); now += 10 * 60_000L; c.onForeground()
        assertTrue(c.isUnlocked)
        c.lockNow()
        assertTrue(c.isUnlocked)
    }

    @Test fun successUnlocks() = runTest {
        val c = lock(); c.unlock(prompt)
        assertTrue(c.isUnlocked); assertEquals(1, auth.prompts)
        c.unlock(prompt); assertEquals(1, auth.prompts, "already unlocked: no second prompt")
    }

    @Test fun cancelAndFailureStayLockedWithTheirReason() = runTest {
        val c = lock()
        auth.next = AuthResult.Cancelled; c.unlock(prompt)
        assertEquals(LockState.Locked(LockReason.CANCELLED), c.state.value)
        auth.next = AuthResult.Failed; c.unlock(prompt)
        assertEquals(LockState.Locked(LockReason.FAILED), c.state.value)
        auth.next = AuthResult.Success; c.unlock(prompt)
        assertTrue(c.isUnlocked)
    }

    @Test fun backgroundShorterThanIdleStaysUnlocked() = runTest {
        val c = lock(); c.unlock(prompt)
        c.onBackground(); now += 59_999; c.onForeground()
        assertTrue(c.isUnlocked)
    }

    @Test fun backgroundForTheIdleTimeLocks() = runTest {
        val c = lock(); c.unlock(prompt)
        c.onBackground(); now += 60_000; c.onForeground()
        assertEquals(LockState.Locked(LockReason.IDLE), c.state.value)
    }

    @Test fun zeroIdleLocksOnEveryReturn() = runTest {
        settings.idleTimeoutMs = 0
        val c = lock(); c.unlock(prompt)
        c.onBackground(); c.onForeground()
        assertEquals(LockState.Locked(LockReason.IDLE), c.state.value)
    }

    @Test fun clockGoingBackwardsLocks() = runTest {
        val c = lock(); c.unlock(prompt)
        c.onBackground(); now -= 3_600_000; c.onForeground()
        assertEquals(LockState.Locked(LockReason.IDLE), c.state.value)
    }

    @Test fun repeatedBackgroundEventsKeepTheFirstTimestamp() = runTest {
        val c = lock(); c.unlock(prompt)
        c.onBackground(); now += 40_000; c.onBackground(); now += 30_000; c.onForeground()
        assertEquals(LockState.Locked(LockReason.IDLE), c.state.value, "70 s since the FIRST background")
    }

    @Test fun notEnrolledNeverOpensByItselfAndNeverPrompts() = runTest {
        auth.availability = LockAvailability.NOT_ENROLLED
        val c = lock(); c.unlock(prompt)
        assertEquals(LockState.Locked(LockReason.NOT_AVAILABLE), c.state.value)
        assertEquals(0, auth.prompts)
        auth.availability = LockAvailability.UNSUPPORTED; c.unlock(prompt)
        assertEquals(LockState.Locked(LockReason.NOT_AVAILABLE), c.state.value)
    }

    @Test fun continueWithoutLockIsExplicitAndTurnsTheLockOff() = runTest {
        auth.availability = LockAvailability.NOT_ENROLLED
        val c = lock(); c.unlock(prompt)
        c.continueWithoutLock()
        assertTrue(c.isUnlocked); assertFalse(settings.enabled); assertFalse(c.config.value.enabled)
    }

    @Test fun continueWithoutLockIsRefusedForAnyOtherLock() = runTest {
        val c = lock()
        c.continueWithoutLock()
        assertIs<LockState.Locked>(c.state.value, "a cold-start lock cannot be skipped")
        auth.next = AuthResult.Cancelled; c.unlock(prompt)
        c.continueWithoutLock()
        assertIs<LockState.Locked>(c.state.value, "cancelling is not a way in")
    }

    @Test fun settingsCannotBeChangedWhileLocked() {
        val c = lock()
        c.setEnabled(false); c.setIdleTimeoutMs(5)
        assertTrue(settings.enabled); assertEquals(60_000L, settings.idleTimeoutMs)
    }

    @Test fun togglePersistsAndAppliesFromTheNextBackground() = runTest {
        val c = lock(); c.unlock(prompt)
        c.setIdleTimeoutMs(300_000)
        assertEquals(300_000L, settings.idleTimeoutMs)
        c.onBackground(); now += 120_000; c.onForeground()
        assertTrue(c.isUnlocked)
        c.setEnabled(false); assertFalse(settings.enabled)
        c.onBackground(); now += 3_600_000; c.onForeground()
        assertTrue(c.isUnlocked)
    }

    @Test fun lockNowLocksAnUnlockedApp() = runTest {
        val c = lock(); c.unlock(prompt)
        c.lockNow()
        assertEquals(LockState.Locked(LockReason.MANUAL), c.state.value)
    }

    @Test fun backgroundWhileLockedIsIgnored() = runTest {
        val c = lock()
        c.onBackground(); now += 5; c.onForeground()
        assertEquals(LockState.Locked(LockReason.START), c.state.value)
    }

    @Test fun offControllerIsUnlocked() { assertTrue(AppLockController.off().isUnlocked) }
}
