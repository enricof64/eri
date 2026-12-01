// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.code

/**
 * The device-owner check in front of an «Approve» (Android: biometric or the screen lock; iOS: Face ID / Touch ID or the
 * passcode). A person who can approve from this phone has to unlock first, so a phone left on a table cannot let the agent
 * run a risky action. «Deny» needs none. Without a gate ([CodeController]'s `gate` = null) the page never offers «Approve».
 */
interface ApprovalGate {
    /** true = the person unlocked; false = refused or cancelled; null = this device has no lock to ask. */
    suspend fun unlock(title: String): Boolean?
}
