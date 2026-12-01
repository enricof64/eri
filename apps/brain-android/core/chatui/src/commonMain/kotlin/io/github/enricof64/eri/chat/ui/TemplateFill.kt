// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

/**
 * `String.format` is JVM-only: fills a text read from the shared resources (`stringResource(Res.string.x)` with no arguments
 * leaves `%s`, `%d` and positional `%1$s` / `%2$d` as they are) in a callback, where a composable cannot be called (SPEC 515).
 */
fun String.fill(vararg args: Any?): String {
    var next = 0
    return Regex("%(?:(\\d+)\\$)?[sd]").replace(this) { m ->
        val i = m.groupValues[1].toIntOrNull()?.minus(1) ?: next++
        args.getOrNull(i)?.toString().orEmpty()
    }
}
