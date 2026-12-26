// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.app

/** What kind of storage a root is. */
enum class RootKind { PHONE, SD_CARD, USB, OTHER }

/** A volume the device offers: its place on the home screen. [path] is null when the volume is not mounted. */
data class StorageRoot(
    val id: String,
    val kind: RootKind,
    /** The system's own description, shown only for [RootKind.OTHER]. */
    val description: String?,
    val path: String?,
    val freeBytes: Long,
    val totalBytes: Long,
) {
    val ready: Boolean get() = path != null
}

/** Whether the app can read all of shared storage (spec 1000.3). The skeleton only reports it. */
enum class AccessMode { ALL_FILES, LIMITED }

/** The pure rules of the first screen, so they are tested without a device. */
object StorageRules {
    /** The phone's own storage first, then the removable volumes in the order the system gave them. */
    fun ordered(roots: List<StorageRoot>): List<StorageRoot> =
        roots.sortedBy { if (it.kind == RootKind.PHONE) 0 else 1 }

    fun accessMode(isExternalStorageManager: Boolean): AccessMode =
        if (isExternalStorageManager) AccessMode.ALL_FILES else AccessMode.LIMITED

    /** The kind of a volume from what the system says about it. A mounted card is told from a USB drive by its description. */
    fun kindOf(isPrimary: Boolean, isRemovable: Boolean, description: String?): RootKind = when {
        isPrimary -> RootKind.PHONE
        !isRemovable -> RootKind.OTHER
        description?.contains("usb", ignoreCase = true) == true -> RootKind.USB
        else -> RootKind.SD_CARD
    }

    /** `1.5 GB`: decimal units, one digit, no locale-dependent separators (the screen shows them in a plain sentence). */
    fun size(bytes: Long): String {
        if (bytes < 0) return "?"
        val units = listOf("B", "KB", "MB", "GB", "TB")
        var v = bytes.toDouble()
        var i = 0
        while (v >= 1000 && i < units.lastIndex) { v /= 1000; i++ }
        val tenths = Math.round(v * 10) / 10.0
        return if (i == 0) "${bytes} B" else "$tenths ${units[i]}"
    }
}
