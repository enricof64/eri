// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import platform.Foundation.NSLog

internal actual fun logDuplicateKey(where: String, key: Any) {
    NSLog("UniqueKeys: duplicate lazy-list key dropped in %s: %s", where, key.toString())
}
