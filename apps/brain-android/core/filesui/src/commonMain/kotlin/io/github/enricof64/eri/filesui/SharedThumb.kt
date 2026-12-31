// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.animation.ExperimentalSharedTransitionApi
import androidx.compose.animation.SharedTransitionScope
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.ui.components.rememberReduceMotion

/**
 * What the list and the preview share to move a picture between them: the scope of the transition layout and the id of the file
 * whose preview is open (null when none is). The list hides the picture of that file while the preview shows it, and the other way round.
 */
@OptIn(ExperimentalSharedTransitionApi::class)
internal class PreviewShare(val scope: SharedTransitionScope, val openId: () -> String?)

internal val LocalPreviewShare = compositionLocalOf<PreviewShare?> { null }

/**
 * Marks a picture as the element that travels between the list and the preview. [preview] is true on the preview side. Nothing is
 * added when no transition layout is above, or when the system asks for reduced motion (the preview then just appears).
 */
@OptIn(ExperimentalSharedTransitionApi::class)
@Composable
internal fun Modifier.sharedThumb(id: String, preview: Boolean = false): Modifier {
    val share = LocalPreviewShare.current ?: return this
    if (rememberReduceMotion()) return this
    val open = share.openId()
    val visible = if (preview) open == id else open != id
    val base = this
    return with(share.scope) { base.sharedElementWithCallerManagedVisibility(rememberSharedContentState("files-thumb-$id"), visible) }
}
