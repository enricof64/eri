// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosnote

import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.notes.NoteList
import io.github.enricof64.eri.shared.notes.NoteWrite
import io.github.enricof64.eri.shared.notes.RemoteNote

/**
 * DEBUG SEAM: a notes server in memory (no network), for screenshots and tests. The real [io.github.enricof64.eri.notes.sync.SyncEngine]
 * runs against it, so the fixture exercises the whole sync path; it holds a few generic notes.
 */
class FixtureNotesRemote(private val clock: () -> Long) : NotesRemote {
    private val notes = linkedMapOf<Long, RemoteNote>()
    private var version = 0
    private var next = 100L

    init {
        val t = clock()
        put(RemoteNote(1, content = "Weekend trip\n\n## Packing\n- [x] Passport\n- [ ] Charger\n- [ ] Rain jacket\n- [ ] Book the train\n", title = "Weekend trip", category = "Travel", favorite = true, modified = t - 7_200))
        put(RemoteNote(2, content = "Meeting notes\n\nAgenda for **Monday**: budget, hiring and the `release` checklist.\n\n- first point\n- second point\n", title = "Meeting notes", category = "Work", modified = t - 90_000))
        put(RemoteNote(3, content = "Groceries\n- [ ] Bread\n- [ ] Olive oil\n- [x] Coffee\n", title = "Groceries", category = "", modified = t - 400_000))
        put(RemoteNote(4, content = "Ideas\n\n# Garden\nA bed of herbs by the kitchen window.\n\n![sunset](.attachments.4/sunset.png)\n", title = "Ideas", category = "Home/Garden", modified = t - 2_000_000))
        put(RemoteNote(5, content = "Book list\n\n- [x] Dune\n- [x] Piranesi\n- [ ] Middlemarch\n", title = "Book list", category = "Home", favorite = true, modified = t - 3_300_000))
        put(RemoteNote(6, content = "Budget 2025\n\nRent, groceries and the **summer** trip.\n", title = "Budget 2025", category = "Work", modified = t - 31_000_000))
    }

    private fun put(n: RemoteNote) { version++; notes[n.id] = n.copy(etag = "e$version") }

    override suspend fun list(pruneBefore: Long?, ifNoneMatch: String?): NoteList? {
        val tag = "L$version"
        if (ifNoneMatch == tag) return null
        return NoteList(notes.values.toList(), lastModified = clock(), etag = tag)
    }

    override suspend fun get(id: Long): RemoteNote = notes[id] ?: throw BrainApiException(404, "notes.not_found", "not found")

    override suspend fun create(note: NoteWrite): RemoteNote {
        val n = RemoteNote(next++, content = note.content, title = note.title, category = note.category.orEmpty(), favorite = note.favorite ?: false,
            modified = note.modified ?: clock())
        put(n)
        return notes.getValue(n.id)
    }

    override suspend fun update(id: Long, note: NoteWrite, ifMatch: String?): RemoteNote {
        val cur = notes[id] ?: throw BrainApiException(404, "notes.not_found", "not found")
        put(cur.copy(content = note.content, title = note.title ?: cur.title, category = note.category ?: cur.category,
            favorite = note.favorite ?: cur.favorite, modified = note.modified ?: clock()))
        return notes.getValue(id)
    }

    private val trashed = mutableListOf(
        io.github.enricof64.eri.shared.notes.TrashedNote("t1", "Old shopping list", "", purgeAfter = (clock() + 20 * 86_400).toDouble()),
        io.github.enricof64.eri.shared.notes.TrashedNote("t2", "Draft: team offsite", "Work", purgeAfter = (clock() + 3 * 86_400).toDouble()),
    )

    override suspend fun trash() = io.github.enricof64.eri.shared.notes.NotesTrash(available = true, retentionDays = 30, items = trashed.toList())
    override suspend fun restoreFromTrash(item: String) { trashed.removeAll { it.id == item } }
    override suspend fun purgeFromTrash(item: String) { trashed.removeAll { it.id == item } }
    override suspend fun emptyTrash() { trashed.clear() }

    private var imageN = 0

    @OptIn(kotlin.io.encoding.ExperimentalEncodingApi::class)
    private val png = kotlin.io.encoding.Base64.decode(FIXTURE_PNG)

    override suspend fun addImage(id: Long, bytes: ByteArray, mime: String): io.github.enricof64.eri.shared.notes.NoteImage {
        val path = ".attachments.$id/image-${++imageN}.png"
        return io.github.enricof64.eri.shared.notes.NoteImage(path, "![image]($path)")
    }

    override suspend fun image(id: Long, path: String): ByteArray = pngs[path] ?: png

    private var drawingN = 0
    private val inks = mutableMapOf<String, String>()

    override suspend fun saveDrawing(id: Long, png: ByteArray, ink: String): io.github.enricof64.eri.shared.notes.NoteDrawing {
        val name = "drawing-" + (++drawingN).toString(16).padStart(16, '0')
        val path = ".attachments.$id/$name.png"
        inks[path] = ink
        pngs[path] = png
        return io.github.enricof64.eri.shared.notes.NoteDrawing(path, ".attachments.$id/$name.ink.json", "![drawing]($path)")
    }

    override suspend fun drawing(id: Long, path: String): String = inks[path] ?: throw BrainApiException(404, "notes.not_found", "not found")

    private val pngs = mutableMapOf<String, ByteArray>()

    override suspend fun transcribe(audio: ByteArray, mime: String, lang: String?): String = "Call the dentist tomorrow morning"

    override suspend fun delete(id: Long) {
        notes.remove(id) ?: throw BrainApiException(404, "notes.not_found", "not found")
        version++
    }

    // «Remind me»: the fixture keeps the server's reminders in memory
    private val reminderRows = mutableListOf<io.github.enricof64.eri.notes.reminders.ServerReminder>()
    override suspend fun noteReminders(noteId: Long?) = reminderRows.filter { noteId == null || it.noteId == noteId }.sortedBy { it.at }
    override suspend fun addNoteReminder(noteId: Long, title: String, at: Long) =
        io.github.enricof64.eri.notes.reminders.ServerReminder("fx-r${reminderRows.size}", noteId, title, at).also { reminderRows += it }
    override suspend fun deleteNoteReminder(id: String) { reminderRows.removeAll { it.id == id } }
}

/** DEBUG SEAM: ERI's answers without a server (screenshots and tests): a brief, a summary and two task proposals. */
class FixtureEriBackend : io.github.enricof64.eri.notes.eri.EriBackend {
    override suspend fun ask(action: String, title: String, content: String): io.github.enricof64.eri.shared.notes.NoteEriAnswer = when (action) {
        "summary" -> io.github.enricof64.eri.shared.notes.NoteEriAnswer(text = "- A short trip with a packing list.\n- Two items are still open.")
        "tasks" -> io.github.enricof64.eri.shared.notes.NoteEriAnswer(tasks = listOf("Charge the camera", "Check the train times"))
        else -> io.github.enricof64.eri.shared.notes.NoteEriAnswer(text = "A weekend trip with a packing list: the passport is ready, the charger, the rain jacket and the train ticket are still open.")
    }
    override suspend fun addTask(title: String, description: String) {}
    override suspend fun remember(text: String) {}
}

/** A 240x150 sunset-coloured PNG (generated, 410 bytes): what the fixture serves for every note image. */
private const val FIXTURE_PNG = "iVBORw0KGgoAAAANSUhEUgAAAPAAAACWCAIAAABvmpKCAAABYUlEQVR42u3SoQ2AQBAAwS+MIigCjUaj0WDfYL4F+qAOHAmKJk58LpNMBZst331CGkUCDA2GBkODoTE0GBoMDYYGQ2NoMDQYGgwNhsbQYGgwNMQO/V4HpGFoDA2GBkODoTE0GBoMDYYGQ2NoMDQYGgwNhsbQYGgwNAQP/dQN0jA0hgZDg6HB0BgaDA2GBkODoTE0GBoMDYYGQ2NoMDQYGoKHvtcd0jA0hgZDg6HB0BgaDA2GBkODoTE0GBoMDYYGQ2NoMDT0MHSbK6RhaAwNhgZDg6ExNBgaDA2GBkNjaDA0GBoMDYbG0GBoMDQED71MDdIwNIYGQ4OhwdAYGgwNhgZDg6ExNBgaDA2GBkNjaDA0GBqChx6nBmkYGkODocHQYGgMDYYGQ4OhwdAYGgwNhgZDg6ExNBgaDA3BQw9zhTQMjaHB0GBoMDSGBkODocHQYGgMDYYGQ4OhwdAYGgwNHfgBgWaF/xsmCp0AAAAASUVORK5CYII="

/** The fixture image's bytes (debug seam). */
@OptIn(kotlin.io.encoding.ExperimentalEncodingApi::class)
internal fun fixturePng(): ByteArray = kotlin.io.encoding.Base64.decode(FIXTURE_PNG)
