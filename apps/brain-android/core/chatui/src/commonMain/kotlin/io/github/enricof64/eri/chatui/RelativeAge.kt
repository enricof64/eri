package io.github.enricof64.eri.chatui

/** "5 min ago", "yesterday"… in the device language; null when the time is unknown. [epochSeconds] is the server's `updated_at`. */
expect fun relativeAge(epochSeconds: Double): String?
