// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.push

import io.github.enricof64.eri.shared.profile.assistantSentenceName
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.hardware.biometrics.BiometricManager
import android.hardware.biometrics.BiometricPrompt
import io.github.enricof64.eri.security.ApprovalAuth
import android.os.Bundle
import android.os.CancellationSignal
import android.widget.Toast
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.chatContainer
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.launch

/**
 * «Approva» on an approval notification: asks the unlock (biometric or the
 * screen lock) and only then sends the decision with the profile that
 * received the push. No UI of its own: a translucent activity that finishes
 * as soon as the prompt is answered.
 */
class ChatApprovalActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val id = intent.getStringExtra(EXTRA_ID)?.takeIf { ApprovalLogic.validId(it) }
        val nonce = intent.getStringExtra(EXTRA_NONCE)?.takeIf { ApprovalLogic.validNonce(it) }
        val profileId = intent.getStringExtra(EXTRA_PROFILE)
        val title = intent.getStringExtra(EXTRA_TITLE).orEmpty()
        if (id == null || nonce == null) { finish(); return }
        // Biometrics only while they are the set the owner confirmed with the PIN (ApprovalAuth, audit #20).
        val mode = ApprovalAuth.mode(profileId)
        val auths = if (mode == ApprovalAuth.Mode.BIOMETRIC_OR_CREDENTIAL) {
            BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL
        } else {
            BiometricManager.Authenticators.DEVICE_CREDENTIAL
        }
        val bm = getSystemService(BiometricManager::class.java)
        if (bm == null || bm.canAuthenticate(auths) != BiometricManager.BIOMETRIC_SUCCESS) {
            Toast.makeText(this, R.string.code_unlock_none, Toast.LENGTH_LONG).show()
            finish()
            return
        }
        BiometricPrompt.Builder(this)
            .setTitle(getString(R.string.code_unlock_title, title))
            .setSubtitle(getString(
                if (mode == ApprovalAuth.Mode.BIOMETRIC_OR_CREDENTIAL) R.string.approval_unlock_subtitle else R.string.approval_unlock_pin_subtitle,
                chatContainer.profiles.assistantSentenceName(),
            ))
            .setAllowedAuthenticators(auths)
            .setConfirmationRequired(true)
            .build()
            .authenticate(CancellationSignal(), mainExecutor, object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (mode == ApprovalAuth.Mode.CREDENTIAL_ONLY &&
                        result.authenticationType == BiometricPrompt.AUTHENTICATION_RESULT_TYPE_DEVICE_CREDENTIAL
                    ) ApprovalAuth.arm(profileId)
                    approve(applicationContext, id, nonce, profileId)
                    finish()
                }

                // cancelled or failed for good: the notification stays as it was
                override fun onAuthenticationError(errorCode: Int, errString: CharSequence?) = finish()
            })
    }

    companion object {
        const val EXTRA_ID = "approval_id"
        const val EXTRA_NONCE = "approval_nonce"
        const val EXTRA_PROFILE = "approval_profile"
        const val EXTRA_TITLE = "approval_title"

        fun intent(context: Context, id: String, nonce: String?, profileId: String?, title: String): Intent =
            Intent(context, ChatApprovalActivity::class.java)
                .putExtra(EXTRA_ID, id).putExtra(EXTRA_NONCE, nonce)
                .putExtra(EXTRA_PROFILE, profileId).putExtra(EXTRA_TITLE, title)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_NO_HISTORY)

        private fun approve(ctx: Context, id: String, nonce: String, profileId: String?) {
            ctx.chatContainer.appScope.launch {
                val (title, body) = try {
                    val api = ctx.chatContainer.sections(profileId) ?: throw BrainApiException(404, "no_profile", "")
                    val r = api.decideApproval(id, ApprovalDecision.APPROVE, nonce)
                    ctx.getString(R.string.approval_approved_title, r.text.ifBlank { "${r.verb} ${r.arg}" }) to
                        ApprovalLogic.statusLabel(r.status)
                } catch (e: BrainApiException) {
                    ctx.getString(R.string.approval_card_label) to ApprovalLogic.errorLabel(e.status, e.code)
                } catch (e: Exception) {
                    ctx.getString(R.string.approval_card_label) to ApprovalLogic.errorLabel(0, null)
                }
                ChatNotifier.showOutcome(ctx, id, title, body, profileId)
            }
        }
    }
}
