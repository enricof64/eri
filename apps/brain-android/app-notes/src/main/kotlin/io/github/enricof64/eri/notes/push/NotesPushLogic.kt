// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.notes.push

/**
 * Where an ERI Note notification leads (SPEC §185): `brain://notes` (the app) or
 * `brain://notes/note/<id>` — the note's Nextcloud id, the same on every phone of
 * the person (local ids differ per phone). Pure, unit-tested.
 */
data class NoteLink(val remoteId: Long? = null) {
    companion object {
        const val ROOT = "brain://notes"
        private const val PREFIX = "brain://notes/note/"

        /** null = not a link of this app. */
        fun parse(link: String?): NoteLink? {
            if (link == null || link.length > 256) return null
            if (link == ROOT || link == "$ROOT/") return NoteLink()
            if (!link.startsWith(PREFIX)) return null
            val id = link.removePrefix(PREFIX).substringBefore('?').trimEnd('/').toLongOrNull() ?: return null
            return if (id > 0) NoteLink(id) else null
        }
    }
}

/** What a push message does in ERI Note. */
enum class NotesPushAction {
    /** Data only (SPEC §177 `refresh`): sync and redraw the widget, nothing on screen. */
    REFRESH,
    /** A notification, and a sync so the tap finds what changed. */
    NOTIFY;

    companion object {
        fun of(type: String): NotesPushAction = if (type.lowercase() == "refresh") REFRESH else NOTIFY
    }
}

/**
 * ERI Note's notification channels. A note reminder («Remind me») is something the person asked for at a time, so it gets its own channel
 * (sound and mute apart from the rest); everything else keeps the original one. Ids never change once shipped.
 */
enum class NotesPushChannel(val id: String, val importance: io.github.enricof64.eri.shared.push.ChannelImportance) {
    NOTES("notes_v1", io.github.enricof64.eri.shared.push.ChannelImportance.DEFAULT),
    REMINDERS("note_reminders_v1", io.github.enricof64.eri.shared.push.ChannelImportance.HIGH);

    companion object {
        fun forMessage(type: String): NotesPushChannel = if (type.lowercase() == "reminder") REMINDERS else NOTES
    }
}

/** The quick snooze offered on a reminder notification (pure, unit-tested). */
object NotesSnooze {
    const val HOUR_S = 3600L

    /** The reminder's new time, epoch seconds: one hour from [nowS]. */
    fun at(nowS: Long): Long = (nowS + HOUR_S) / 60 * 60
}
