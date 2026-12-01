// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.ui

import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.UriHandler
import androidx.core.net.toUri
import io.github.enricof64.eri.tasks.BuildConfig

/**
 * How the shared «Work» screen opens its links on Android: a `brain://` ticket opens in ERI Brain only (explicit package: no
 * other app can catch the link), anything else (an agent's board on the web) goes to the system.
 */
private class SecondBrainUriHandler(private val ctx: Context) : UriHandler {
    override fun openUri(uri: String) {
        val intent = Intent(Intent.ACTION_VIEW, uri.toUri()).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        if (uri.startsWith("brain://")) intent.setPackage(BuildConfig.SECOND_BRAIN_PACKAGE)
        ctx.startActivity(intent)
    }
}

@Composable
fun rememberSecondBrainUriHandler(): UriHandler {
    val ctx = LocalContext.current
    return remember(ctx) { SecondBrainUriHandler(ctx) }
}
