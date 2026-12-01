// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.security

import android.content.Context
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import android.util.Log
import androidx.core.content.edit
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.SecretStorage
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Metadati dei profili (nessun segreto): SharedPreferences in chiaro. */
class PrefsKeyValueStorage(context: Context) : KeyValueStorage {
    private val prefs: SharedPreferences = context.getSharedPreferences("brain_profiles", Context.MODE_PRIVATE)
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun putString(key: String, value: String?) {
        prefs.edit { if (value == null) remove(key) else putString(key, value) }
    }
}

/**
 * Token cifrati con una chiave AES-256-GCM che vive nell'Android Keystore
 * (hardware-backed sui telefoni recenti: la chiave non esce mai dal TEE/StrongBox).
 *
 * Perché non EncryptedSharedPreferences: `androidx.security:security-crypto`
 * è deprecata e porta con sé Tink intero per cifrare tre stringhe. Qui sono
 * quaranta righe di API di piattaforma, senza dipendenze.
 *
 * Formato salvato: base64(iv) + ":" + base64(ciphertext+tag).
 * Se la chiave viene invalidata (reset del lock screen, ripristino), la
 * decifratura fallisce e il token risulta assente: l'app chiede di
 * reinserirlo invece di andare in crash.
 */
class KeystoreSecretStorage(context: Context) : SecretStorage {
    private val prefs = context.getSharedPreferences("brain_secrets", Context.MODE_PRIVATE)

    private fun key(): SecretKey {
        val ks = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (ks.getEntry(ALIAS, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val gen = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        gen.init(
            KeyGenParameterSpec.Builder(ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return gen.generateKey()
    }

    override fun get(key: String): String? {
        val stored = prefs.getString(key, null) ?: return null
        return try {
            val (ivB64, ctB64) = stored.split(':', limit = 2)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, Base64.decode(ivB64, Base64.NO_WRAP)))
            String(cipher.doFinal(Base64.decode(ctB64, Base64.NO_WRAP)), Charsets.UTF_8)
        } catch (e: Exception) {
            Log.w(TAG, "token illeggibile per $key: ${e::class.simpleName}")
            null
        }
    }

    override fun put(key: String, value: String) {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, key())
        val ct = cipher.doFinal(value.toByteArray(Charsets.UTF_8))
        val out = Base64.encodeToString(cipher.iv, Base64.NO_WRAP) + ":" + Base64.encodeToString(ct, Base64.NO_WRAP)
        // commit(): il token deve essere su disco prima di dire "salvato".
        prefs.edit(commit = true) { putString(key, out) }
    }

    override fun remove(key: String) {
        prefs.edit(commit = true) { remove(key) }
    }

    private companion object {
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val ALIAS = "brain_tokens_v1"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val TAG = "BrainSecrets"
    }
}
