// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.net

import io.ktor.client.engine.HttpClientEngine
import io.ktor.client.engine.darwin.Darwin

/** On iOS the engine is URLSession (Darwin): HTTP/2 and WebSockets. */
actual fun platformHttpEngine(): HttpClientEngine = Darwin.create()
