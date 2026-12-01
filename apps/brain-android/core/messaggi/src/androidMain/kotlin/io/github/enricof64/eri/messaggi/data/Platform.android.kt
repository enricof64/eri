// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import android.util.Log
import java.util.concurrent.locks.ReentrantLock
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.Dispatchers

internal actual class PlatformLock actual constructor() {
    private val lock = ReentrantLock()

    actual fun lock() = lock.lock()

    actual fun unlock() = lock.unlock()
}

internal actual fun logWarning(tag: String, message: String) {
    Log.w(tag, message)
}

internal actual val ioDispatcher: CoroutineDispatcher = Dispatchers.IO
