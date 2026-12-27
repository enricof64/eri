// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.account

import android.app.Activity
import android.content.Context
import android.content.ContextWrapper
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileImportBridge
import io.github.enricof64.eri.profileshare.ProfileShareLaunch
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.ProfileInvite

private tailrec fun Context.findActivity(): Activity? = when (this) {
    is Activity -> this
    is ContextWrapper -> baseContext.findActivity()
    else -> null
}

@Composable
actual fun rememberProfileImporter(sharingPackage: String?, onResult: (ProfileInvite?) -> Unit): (() -> Unit)? {
    val ctx = LocalContext.current
    val canImport = remember(sharingPackage) {
        sharingPackage != null && runCatching { ProfileSharePlatform.canShare(ctx, sharingPackage) }.getOrDefault(false)
    }
    val contract = remember(sharingPackage) { ImportSharedProfile(sharingPackage.orEmpty()) }
    val launcher = rememberLauncherForActivityResult(contract, onResult)
    val latest = rememberUpdatedState(onResult)
    val classic = ProfileImportBridge.classic
    // classic result: the answer comes through the host's onActivityResult into a mailbox that outlives this screen
    if (classic) LaunchedEffect(Unit) {
        ProfileImportBridge.slot.answer.collect { if (it != null) ProfileImportBridge.slot.consume()?.let { a -> latest.value(a.invite) } }
    }
    if (!canImport) return null
    return {
        val host = ctx.findActivity()
        val started = ProfileShareLaunch.guarded {
            if (classic && host != null) {
                @Suppress("DEPRECATION")
                host.startActivityForResult(contract.createIntent(ctx, Unit), ProfileImportBridge.REQUEST_CODE)
            } else {
                launcher.launch(Unit)
            }
        }
        // could not even open ERI Brain: the same message as a refusal, never a crash
        if (!started) latest.value(null)
    }
}
