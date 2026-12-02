// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.material3.DrawerState
import androidx.compose.material3.DrawerValue
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.platform.LocalSoftwareKeyboardController

/**
 * Opening the side drawer (button or swipe) hides the keyboard and drops the focus of
 * the field underneath, so the keyboard does not stay over the panel and does not come
 * back when the drawer closes: only a tap on the field brings it up again.
 * Reacts to `targetValue`, so it fires as soon as a swipe is committed to opening.
 * One call per host of a `ModalNavigationDrawer`.
 */
@Composable
fun HideKeyboardWhenDrawerOpens(state: DrawerState) {
    val keyboard = LocalSoftwareKeyboardController.current
    val focus = LocalFocusManager.current
    LaunchedEffect(state) {
        snapshotFlow { state.targetValue }.collect { target ->
            if (target == DrawerValue.Open) {
                keyboard?.hide()
                focus.clearFocus()
            }
        }
    }
}
