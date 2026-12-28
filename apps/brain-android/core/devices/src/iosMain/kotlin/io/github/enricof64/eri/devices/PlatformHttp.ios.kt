// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.devices

import io.ktor.client.HttpClient
import io.ktor.client.engine.darwin.Darwin

actual fun platformDeviceHttpClient(): HttpClient = HttpClient(Darwin) { deviceDefaults() }
