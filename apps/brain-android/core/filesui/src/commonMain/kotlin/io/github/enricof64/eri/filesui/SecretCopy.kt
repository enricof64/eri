// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.runtime.Composable

/**
 * A function that copies a secret (a share-link password) to the clipboard. On Android the clip is flagged as sensitive, so the
 * system's "copied" preview and keyboard clipboard histories do not show it; elsewhere it is an ordinary copy.
 */
@Composable
internal expect fun rememberSecretCopier(): (String) -> Unit
