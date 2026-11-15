package io.github.enricof64.eri.chat

import android.util.Log

internal actual fun logDuplicateKey(where: String, key: Any) {
    runCatching { Log.w("UniqueKeys", "duplicate lazy-list key dropped in $where: $key") }
}
