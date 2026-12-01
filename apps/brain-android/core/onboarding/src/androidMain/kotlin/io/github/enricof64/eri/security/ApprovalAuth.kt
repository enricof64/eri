// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.security

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyPermanentlyInvalidatedException
import android.security.keystore.KeyProperties
import android.util.Log
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/**
 * Who may tap «Approva» for a profile (multi-user audit, finding 20).
 *
 * Android's BiometricPrompt accepts ANY fingerprint/face enrolled on the
 * phone, and cannot say whose it is. So the biometric is trusted only for the
 * set of biometrics that the device owner confirmed with the screen-lock
 * credential (PIN / pattern / password):
 *
 * - the first approval of a profile on this phone asks for the PIN only;
 *   success creates a per-profile Keystore key that requires a strong
 *   biometric and is INVALIDATED by Android when a new biometric is enrolled;
 * - later approvals accept a strong biometric OR the PIN, while that key is
 *   still valid;
 * - after somebody enrolls a new fingerprint/face, the key is invalid: the
 *   next approval asks for the PIN only again, and then trusts the new set.
 *
 * Limits (documented, not solvable on one Android user): the screen-lock
 * credential belongs to the Android user, not to a Brain profile — whoever
 * knows the PIN can approve, and a fingerprint enrolled BEFORE the owner's
 * PIN confirmation is trusted with the rest. Two people should each use
 * their own phone (or their own Android user); the server still checks that
 * the approving token belongs to the right person and may approve at all.
 */
object ApprovalAuth {
    private const val TAG = "BrainApproval"
    private const val KEYSTORE = "AndroidKeyStore"

    enum class Mode { BIOMETRIC_OR_CREDENTIAL, CREDENTIAL_ONLY }

    private fun alias(profileId: String) = "brain-approve-" + profileId.filter { it.isLetterOrDigit() || it == '-' }

    private fun keyStore(): KeyStore = KeyStore.getInstance(KEYSTORE).apply { load(null) }

    /** What the next approval of [profileId] may use. */
    fun mode(profileId: String?): Mode {
        if (profileId == null) return Mode.CREDENTIAL_ONLY
        return try {
            val ks = keyStore()
            val key = ks.getKey(alias(profileId), null) as? SecretKey ?: return Mode.CREDENTIAL_ONLY
            try {
                // Per-use key (timeout 0): init works without auth, but fails once the biometrics changed.
                Cipher.getInstance("AES/GCM/NoPadding").init(Cipher.ENCRYPT_MODE, key)
                Mode.BIOMETRIC_OR_CREDENTIAL
            } catch (e: KeyPermanentlyInvalidatedException) {
                Log.i(TAG, "biometrics changed since the last PIN confirmation: PIN required")
                runCatching { ks.deleteEntry(alias(profileId)) }
                Mode.CREDENTIAL_ONLY
            }
        } catch (e: Exception) {
            Log.w(TAG, "approval key unreadable (${e.javaClass.simpleName}): PIN required")
            Mode.CREDENTIAL_ONLY
        }
    }

    /** The owner just confirmed with the PIN: trust the biometrics enrolled NOW for [profileId]. */
    fun arm(profileId: String?) {
        if (profileId == null) return
        try {
            val spec = KeyGenParameterSpec.Builder(alias(profileId), KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setUserAuthenticationRequired(true)
                .setUserAuthenticationParameters(0, KeyProperties.AUTH_BIOMETRIC_STRONG)
                .setInvalidatedByBiometricEnrollment(true)
                .build()
            KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, KEYSTORE).apply { init(spec) }.generateKey()
        } catch (e: Exception) {
            // No strong biometric enrolled (or no secure hardware): the PIN stays required.
            Log.i(TAG, "biometric approvals not armed (${e.javaClass.simpleName})")
        }
    }

    /** The profile was removed from the phone. */
    fun forget(profileId: String) {
        runCatching { keyStore().deleteEntry(alias(profileId)) }
    }
}
