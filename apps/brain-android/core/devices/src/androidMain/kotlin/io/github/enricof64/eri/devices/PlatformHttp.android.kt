// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.HttpClient
import io.ktor.client.engine.okhttp.OkHttp

actual fun platformDeviceHttpClient(): HttpClient = HttpClient(OkHttp) { deviceTimeouts() }
