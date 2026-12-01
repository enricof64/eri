// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.chatui.code.ApprovalGate
import kotlinx.cinterop.ExperimentalForeignApi
import kotlinx.coroutines.suspendCancellableCoroutine
import platform.LocalAuthentication.LAContext
import platform.LocalAuthentication.LAPolicyDeviceOwnerAuthentication
import kotlin.coroutines.resume

/**
 * The unlock in front of an approval in ERI Brain's Chat tab (a copy of ERI Chat's): Face ID or Touch ID, falling back to the passcode
 * (`LAPolicyDeviceOwnerAuthentication`), like Android's biometric-or-screen-lock. A device with no passcode cannot approve here.
 */
@OptIn(ExperimentalForeignApi::class)
class IosApprovalGate : ApprovalGate {
    override suspend fun unlock(title: String): Boolean? {
        val ctx = LAContext()
        if (!ctx.canEvaluatePolicy(LAPolicyDeviceOwnerAuthentication, error = null)) return null
        return suspendCancellableCoroutine { k ->
            ctx.evaluatePolicy(LAPolicyDeviceOwnerAuthentication, localizedReason = title) { ok, _ -> if (k.isActive) k.resume(ok) }
        }
    }
}
