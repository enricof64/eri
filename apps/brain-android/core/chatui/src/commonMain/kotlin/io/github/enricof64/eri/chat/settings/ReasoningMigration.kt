// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.settings

/** The once-only push of a device's reasoning level to the server (pure; used by the conversation view model). */
object ReasoningMigration {
    /**
     * The reasoning level to push once to the server: null if already migrated,
     * or the server is newer (has reasoningDefault), or already has a level, or
     * the device has no levels stored. Otherwise the most frequent level in
     * deviceLevels (ties go to the first occurrence).
     */
    fun levelToMigrate(
        server: io.github.enricof64.eri.shared.history.ChatPrefs,
        alreadyMigrated: Boolean,
        deviceLevels: List<String>,
    ): String? {
        if (alreadyMigrated) return null
        if (server.reasoningDefault == null) return null  // older server
        if (server.reasoningLevel != null) return null    // server already has one
        if (deviceLevels.isEmpty()) return null           // no device levels to migrate

        // Most frequent level, ties go to first occurrence
        return deviceLevels
            .groupingBy { it }
            .eachCount()
            .maxByOrNull { it.value }
            ?.key
    }
}
