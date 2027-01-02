// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

/**
 * The name of the copy an edit becomes when it cannot replace the file it started from: `plan.txt` -> `plan (conflict Android 2027-01-02).txt`.
 * Same shape as the conflict copies of the synced folders (`name (conflict <device> <date>).ext`), so one reader recognises both.
 * The name is cut to the server's limit HERE: a name that is too long is refused by the queue, and the edit would be lost silently.
 */
object ConflictNames {
    /** [device] is a [DeviceLabel]; [dateIso] is `yyyy-MM-dd` (anything else than digits and `-` is dropped). The extension is what follows the LAST dot. */
    fun conflictName(name: String, device: String, dateIso: String): String {
        val dot = name.lastIndexOf('.')
        var (base, ext) = if (dot > 0) name.substring(0, dot) to name.substring(dot) else name to ""
        val tag = " (conflict ${DeviceLabel.clean(device, DeviceLabel.DEFAULT)} ${dateIso.filter { it.isDigit() || it == '-' }})"
        // an absurd extension must not make the whole name impossible: keep the tag and what fits
        if ((tag + ext).utf8() > FilesNames.MAX_NAME_BYTES - 1) ext = ""
        while ((base + tag + ext).utf8() > FilesNames.MAX_NAME_BYTES && base.length > 1) {
            // never cut a surrogate pair in half
            base = if (base.length > 2 && base[base.length - 1].isLowSurrogate() && base[base.length - 2].isHighSurrogate()) base.dropLast(2) else base.dropLast(1)
        }
        return base + tag + ext
    }

    private fun String.utf8(): Int = encodeToByteArray().size
}
