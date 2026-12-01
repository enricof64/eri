// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.account

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.profileshare.ImportSharedProfile
import io.github.enricof64.eri.profileshare.ProfileSharePlatform
import io.github.enricof64.eri.shared.profile.ProfileInvite

@Composable
actual fun rememberProfileImporter(sharingPackage: String?, onResult: (ProfileInvite?) -> Unit): (() -> Unit)? {
    val ctx = LocalContext.current
    val canImport = remember(sharingPackage) { sharingPackage != null && ProfileSharePlatform.canShare(ctx, sharingPackage) }
    val launcher = rememberLauncherForActivityResult(ImportSharedProfile(sharingPackage.orEmpty()), onResult)
    return if (canImport) { { launcher.launch(Unit) } } else null
}
