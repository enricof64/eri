package io.github.enricof64.eri.chat.temporary

import androidx.compose.runtime.Composable

@Composable
internal actual fun TemporaryChatWindowGuard() {
    // No equivalent of FLAG_SECURE is reachable from Compose on iOS (SPEC §713.4): the app switcher snapshot is not blanked.
}
