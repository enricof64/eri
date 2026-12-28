// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import android.widget.Toast
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.flow.StateFlow
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import io.github.enricof64.eri.chatui.code.ApprovalGate

@Composable
actual fun rememberToast(): (message: String, long: Boolean) -> Unit {
    val context = LocalContext.current
    return remember(context) { { message, long -> Toast.makeText(context, message, if (long) Toast.LENGTH_LONG else Toast.LENGTH_SHORT).show() } }
}

@Composable
actual fun rememberApprovalGateFactory(): (subtitle: String) -> ApprovalGate {
    val context = LocalContext.current
    return remember(context) { { subtitle -> AndroidApprovalGate(context, subtitle) } }
}

actual fun clockText(epochMillis: Long): String =
    java.text.SimpleDateFormat("HH:mm", java.util.Locale.getDefault()).format(java.util.Date(epochMillis))

actual fun deviceLanguage(): String = java.util.Locale.getDefault().language

@Composable
actual fun KeepScreenOn() {
    val view = androidx.compose.ui.platform.LocalView.current
    androidx.compose.runtime.DisposableEffect(view) {
        view.keepScreenOn = true
        onDispose { view.keepScreenOn = false }
    }
}

@Composable
actual fun PlatformBackHandler(onBack: () -> Unit) = androidx.activity.compose.BackHandler(onBack = onBack)

@Composable
actual fun <T> StateFlow<T>.collectLifecycle(): State<T> = collectAsStateWithLifecycle()

@Composable
actual fun LifecycleStartedEffect(key: Any?, onStart: () -> Unit, onStop: () -> Unit) =
    androidx.lifecycle.compose.LifecycleStartEffect(key) { onStart(); onStopOrDispose { onStop() } }

@Composable
actual fun LifecycleResumedEffect(onResume: () -> Unit) =
    androidx.lifecycle.compose.LifecycleEventEffect(androidx.lifecycle.Lifecycle.Event.ON_RESUME) { onResume() }

actual fun dismissKeyboardOnListDrag(): Boolean = false
