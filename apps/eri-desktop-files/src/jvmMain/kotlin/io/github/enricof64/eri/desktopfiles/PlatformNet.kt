// SPDX-License-Identifier: MPL-2.0
// :core:network on the Mac: OkHttp (the JVM engine the Android app uses too), the JDK's SecureRandom and SHA-256.
package io.github.enricof64.eri.shared.net

import io.ktor.client.engine.HttpClientEngine
import io.ktor.client.engine.okhttp.OkHttp

actual fun platformHttpEngine(): HttpClientEngine = OkHttp.create()
