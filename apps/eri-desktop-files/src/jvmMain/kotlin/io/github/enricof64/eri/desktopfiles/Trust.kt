// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import java.io.File
import java.io.FileInputStream
import java.security.KeyStore
import java.security.cert.CertificateException
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * What the shell's own HTTP client trusts: everything the system trusts, plus the authority in [caFile] (a PEM; the same file the
 * sync engine gets as `--ca-file`). The file is read when a certificate fails the system's check, and again when it changes, so
 * saving a new account needs no restart. The authority only ADDS trust for this app's connections; nothing is installed on the Mac.
 */
object MacTrust {
    @Volatile var caFile: File? = null

    val manager: X509TrustManager = Delegating()

    private fun systemManager(ks: KeyStore?): X509TrustManager =
        TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm()).apply { init(ks) }.trustManagers.filterIsInstance<X509TrustManager>().first()

    private class Delegating : X509TrustManager {
        private val system = systemManager(null)
        private var cachedFor: Pair<String, Long>? = null
        private var extra: X509TrustManager? = null

        @Synchronized
        private fun extraManager(): X509TrustManager? {
            val f = caFile?.takeIf { it.isFile } ?: return null.also { cachedFor = null; extra = null }
            val key = f.path to f.lastModified()
            if (key != cachedFor) {
                cachedFor = key
                extra = runCatching {
                    val ks = KeyStore.getInstance(KeyStore.getDefaultType()).apply { load(null, null) }
                    FileInputStream(f).use { CertificateFactory.getInstance("X.509").generateCertificates(it) }
                        .forEachIndexed { i, c -> ks.setCertificateEntry("ca-$i", c) }
                    check(ks.size() > 0)
                    systemManager(ks)
                }.getOrNull()
            }
            return extra
        }

        override fun checkClientTrusted(chain: Array<X509Certificate>, authType: String) = system.checkClientTrusted(chain, authType)

        override fun checkServerTrusted(chain: Array<X509Certificate>, authType: String) {
            try {
                system.checkServerTrusted(chain, authType)
            } catch (e: CertificateException) {
                val x = extraManager() ?: throw e
                try { x.checkServerTrusted(chain, authType) } catch (_: CertificateException) { throw e }
            }
        }

        override fun getAcceptedIssuers(): Array<X509Certificate> = system.acceptedIssuers + (extraManager()?.acceptedIssuers ?: emptyArray())
    }
}
