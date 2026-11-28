package io.github.enricof64.eri.chat.temporary

import androidx.compose.runtime.Composable

/**
 * The window of an open temporary chat keeps what is on it out of the system's own copies (SPEC §713.4). Android: `FLAG_SECURE`
 * while the screen is shown (no screenshot, a blank card in the recents); iOS has no equivalent that Compose can reach from
 * here, so it does nothing there and the app says so in the documentation, not on screen.
 */
@Composable
internal expect fun TemporaryChatWindowGuard()
