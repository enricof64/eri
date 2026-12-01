// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.platform

import org.jetbrains.compose.resources.StringResource
import io.github.enricof64.eri.core.onboarding.generated.resources.Res
import io.github.enricof64.eri.core.onboarding.generated.resources.onboarding_token_storage_android
import android.text.format.DateUtils
import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalClipboard
import androidx.compose.ui.platform.LocalContext

@Composable
actual fun rememberToaster(): (String) -> Unit {
    val context = LocalContext.current
    return remember(context) { { message: String -> Toast.makeText(context, message, Toast.LENGTH_SHORT).show() } }
}

@Composable
actual fun rememberClipboardReader(): suspend () -> String? {
    val clipboard = LocalClipboard.current
    return remember(clipboard) {
        suspend {
            clipboard.getClipEntry()?.clipData?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.text?.toString()
        }
    }
}

actual fun relativeTimeText(thenMillis: Long, nowMillis: Long): String =
    DateUtils.getRelativeTimeSpanString(thenMillis, nowMillis, DateUtils.MINUTE_IN_MILLIS).toString()

actual val tokenStorageNoteRes: StringResource = Res.string.onboarding_token_storage_android
