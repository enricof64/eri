// SPDX-License-Identifier: MPL-2.0
// :core:network on the Mac: OkHttp (the JVM engine the Android app uses too), the JDK's SecureRandom and SHA-256.
// The certificate authority file of the account (the one the sync engine gets as `--ca-file`) is trusted here too.
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.desktopfiles.MacTrust
import io.ktor.client.engine.HttpClientEngine
import io.ktor.client.engine.okhttp.OkHttp
import javax.net.ssl.SSLContext

actual fun platformHttpEngine(): HttpClientEngine {
    val tm = MacTrust.manager
    val ctx = SSLContext.getInstance("TLS").apply { init(null, arrayOf(tm), null) }
    return OkHttp.create { config { sslSocketFactory(ctx.socketFactory, tm) } }
}
