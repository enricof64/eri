// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import android.content.Context
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import android.os.CancellationSignal
import io.github.enricof64.eri.chatui.code.ApprovalGate
import kotlin.coroutines.resume
import kotlinx.coroutines.suspendCancellableCoroutine

/**
 * The unlock in front of an «Approve» (biometric or the screen lock), the same prompt as the approval cards, as the common
 * [ApprovalGate]: true = unlocked, false = refused or cancelled, null = this phone has no lock to ask.
 */
class AndroidApprovalGate(private val context: Context, private val subtitle: String) : ApprovalGate {
    override suspend fun unlock(title: String): Boolean? {
        val auths = BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL
        val bm = context.getSystemService(BiometricManager::class.java)
        if (bm == null || bm.canAuthenticate(auths) != BiometricManager.BIOMETRIC_SUCCESS) return null
        return suspendCancellableCoroutine { cont ->
            val signal = CancellationSignal()
            cont.invokeOnCancellation { signal.cancel() }
            BiometricPrompt.Builder(context)
                .setTitle(title)
                .setSubtitle(subtitle)
                .setAllowedAuthenticators(auths)
                .setConfirmationRequired(true)
                .build()
                .authenticate(signal, context.mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) { if (cont.isActive) cont.resume(true) }
                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence?) { if (cont.isActive) cont.resume(false) }
                })
        }
    }
}
