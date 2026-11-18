package io.github.enricof64.eri.chatui

import androidx.compose.runtime.Composable

/** The Android app has its own read-aloud (app-chat); the shared screen does not offer one. */
@Composable
actual fun rememberReadAloud(): ReadAloud? = null
