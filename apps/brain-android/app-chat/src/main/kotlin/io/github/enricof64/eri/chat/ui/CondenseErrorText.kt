// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.annotation.StringRes
import io.github.enricof64.eri.chat.R
import io.github.enricof64.eri.chat.conversation.CondenseError

/**
 * «Condensa ora» refused or failed, as an Android string id: [MainActivity] shows it in a toast, where Compose Resources
 * (suspend) cannot be read. The shared screen reads the same kinds through `condenseErrorText`.
 */
@StringRes
fun condenseErrorRes(e: CondenseError): Int = when (e) {
    CondenseError.NOTHING_TO_CONDENSE -> R.string.chat_ctx_err_nothing
    CondenseError.BUSY -> R.string.chat_ctx_err_busy
    CondenseError.READ_ONLY -> R.string.error_read_only
    CondenseError.FAILED -> R.string.chat_ctx_err_failed
}
