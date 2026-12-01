// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.ktor.client.engine.HttpClientEngine
import io.ktor.client.engine.okhttp.OkHttp

/** Su Android il motore è OkHttp: supporta HTTP/2 e i WebSocket. */
actual fun platformHttpEngine(): HttpClientEngine = OkHttp.create()
