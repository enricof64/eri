// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.theme

import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect

/**
 * How many times the app came back to the foreground since this composition started (the first start does not count:
 * the caller already loads at start). Use it as an extra key of a `LaunchedEffect` to refresh something on return, e.g.
 * the assistant's name (`/v1/me`), which can be renamed from another device or from the web while the app is in the background.
 */
@Composable
fun rememberResumeCount(): Int {
    var count by remember { mutableIntStateOf(0) }
    var started by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        if (started == 0) started = 1 else count += 1
    }
    return count
}
