// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers
import platform.Foundation.NSRecursiveLock

// SPEC 532: to compile on a Mac. No iOS app uses :core:messaggi.
internal actual class PlatformLock actual constructor() {
    private val lock = NSRecursiveLock()

    actual fun lock() = lock.lock()

    actual fun unlock() = lock.unlock()
}

internal actual fun logWarning(tag: String, message: String) {
    println("W/$tag: $message")
}

internal actual val ioDispatcher: CoroutineDispatcher = Dispatchers.Default
