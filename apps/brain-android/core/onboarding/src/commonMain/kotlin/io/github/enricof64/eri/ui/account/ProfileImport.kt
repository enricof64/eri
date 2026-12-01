// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.account

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.shared.profile.ProfileInvite

/**
 * «Usa il profilo di ERI Brain»: asks the Second Brain app of the same family for its profile
 * (Android, same signing key). Returns the function that starts it, or null when it is not
 * available here (iOS: needs a Keychain access group, i.e. the paid developer program; or
 * [sharingPackage] is null or not installed). [onResult] gets null when nothing was shared.
 */
@Composable
expect fun rememberProfileImporter(sharingPackage: String?, onResult: (ProfileInvite?) -> Unit): (() -> Unit)?
