// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

import kotlinx.coroutines.CoroutineDispatcher

/**
 * The few things the Matrix client needs from the platform: a re-entrant lock (JVM `synchronized` semantics: the
 * same thread may take it again), a warning line in the log and the dispatcher for blocking disk work (`Dispatchers.IO` is
 * not visible from common code). Android: `ReentrantLock` and `android.util.Log`;
 * iOS: `NSRecursiveLock` and `println`.
 */
internal expect class PlatformLock() {
    fun lock()
    fun unlock()
}

internal inline fun <T> PlatformLock.withLock(block: () -> T): T {
    lock()
    try {
        return block()
    } finally {
        unlock()
    }
}

internal expect fun logWarning(tag: String, message: String)

internal expect val ioDispatcher: CoroutineDispatcher
