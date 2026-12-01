// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.account

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.shared.profile.ProfileInvite

// Sharing the profile between the ERI apps needs a Keychain access group, i.e. the paid Apple
// developer program (SPEC §209). Until then the iOS apps log in on their own: not offered.
@Composable
actual fun rememberProfileImporter(sharingPackage: String?, onResult: (ProfileInvite?) -> Unit): (() -> Unit)? = null
