// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.data.LocalNote
import io.github.enricof64.eri.notes.reminders.NoteReminders
import io.github.enricof64.eri.notes.reminders.PendingReminder
import io.github.enricof64.eri.notes.reminders.ReminderPlan
import io.github.enricof64.eri.notes.reminders.ReminderPlan.Preset
import io.github.enricof64.eri.notes.reminders.ReminderRemoved
import io.github.enricof64.eri.notes.reminders.ReminderScheduler
import io.github.enricof64.eri.notes.reminders.ServerReminder
import io.github.enricof64.eri.notes.sync.NotesRemote
import io.github.enricof64.eri.notes.ui.noteForKey
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.notes.NoteList
import io.github.enricof64.eri.shared.notes.NoteWrite
import io.github.enricof64.eri.shared.notes.RemoteNote
import kotlinx.coroutines.test.runTest
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

// SPEC §410: «Remind me» on iOS. Fictional data only.
class NoteRemindersTest {
    private val paris = TimeZone.of("Europe/Paris")
    private fun epoch(y: Int, mo: Int, d: Int, h: Int, mi: Int, s: Int = 0) = LocalDateTime(y, mo, d, h, mi, s).toInstant(paris).epochSeconds

    @Test fun presetsInTheMorning() {
        val now = epoch(2026, 11, 9, 10, 17, 42)
        val p = ReminderPlan.presets(now, paris)
        assertEquals(listOf(Preset.IN_AN_HOUR, Preset.THIS_EVENING, Preset.TOMORROW_MORNING), p.map { it.first })
        assertEquals(epoch(2026, 11, 9, 11, 17), p[0].second)
        assertEquals(epoch(2026, 11, 9, 18, 0), p[1].second)
        assertEquals(epoch(2026, 11, 10, 9, 0), p[2].second)
    }

    @Test fun noEveningWhenItIsTooLate() {
        val now = epoch(2026, 11, 9, 17, 40)
        assertEquals(listOf(Preset.IN_AN_HOUR, Preset.TOMORROW_MORNING), ReminderPlan.presets(now, paris).map { it.first })
    }

    @Test fun tomorrowMorningCrossesTheMonthAndTheClockChange() {
        // Europe/Paris goes back to winter time on 2026-10-25: 9:00 the day after is still 9:00 on the wall clock
        val now = epoch(2026, 10, 24, 22, 0)
        assertEquals(epoch(2026, 10, 25, 9, 0), ReminderPlan.presets(now, paris).last().second)
        val eve = epoch(2026, 11, 30, 23, 0)
        assertEquals(epoch(2026, 12, 1, 9, 0), ReminderPlan.presets(eve, paris).last().second)
    }

    @Test fun parseKeepsTheNoteTitleAndSkipsBrokenRows() {
        val d = BrainJson.parseToJsonElement(
            """{"reminders":[{"id":"b","note_id":7,"title":"Call Alice","at":200},{"id":"a","note_id":7,"at":100},{"at":5},{"id":"c","note_id":1},{"id":"d","at":3}]}""",
        ) as JsonObject
        assertEquals(listOf(ServerReminder("a", 7, "", 100), ServerReminder("b", 7, "Call Alice", 200)), ReminderPlan.parse(d))
    }

    @Test fun reconcileCancelsWhatVanishedAndSchedulesWhatIsNew() {
        val now = 1_000L
        val server = listOf(ServerReminder("s1", 7, "One", 2_000), ServerReminder("s2", 8, "Two", 3_000), ServerReminder("s3", 9, "Past", 1_002))
        val pending = listOf(
            PendingReminder("s1", "r:7", 2_000),          // still there
            PendingReminder("gone", "r:5", 4_000),        // fired or deleted elsewhere: cancel
            PendingReminder("l-x", "l:abc", 5_000),       // only on this phone: leave alone
        )
        val plan = ReminderPlan.reconcile(server, pending, now)
        assertEquals(listOf("gone"), plan.cancel)
        assertEquals(listOf("s2"), plan.schedule.map { it.id })   // s3 is within 5 s: too late to schedule
    }

    @Test fun reconcileNeverBeyondTheSystemLimit() {
        val pending = (1..58).map { PendingReminder("p$it", "r:1", 10_000L + it) }
        val server = pending.map { ServerReminder(it.id, 1, "", it.at) } + (1..10).map { ServerReminder("n$it", 2, "", 20_000L + it) }
        val plan = ReminderPlan.reconcile(server, pending, 1_000)
        assertEquals(listOf("n1", "n2"), plan.schedule.map { it.id })
    }

    // ── the orchestration, with a fake phone and a fake server ──

    private class FakeScheduler(var allowed: Boolean = true) : ReminderScheduler {
        val scheduled = mutableMapOf<String, Triple<PendingReminder, String, String>>()
        override val available = true
        override suspend fun requestPermission() = allowed
        override suspend fun pending() = scheduled.values.map { it.first }
        override fun schedule(r: PendingReminder, title: String, body: String) { scheduled[r.id] = Triple(r, title, body) }
        override fun cancel(id: String) { scheduled.remove(id) }
    }

    private class FakeServer : NotesRemote {
        val rows = mutableListOf<ServerReminder>()
        var down = false
        var gone = false
        override suspend fun list(pruneBefore: Long?, ifNoneMatch: String?): NoteList? = null
        override suspend fun get(id: Long): RemoteNote = error("unused")
        override suspend fun create(note: NoteWrite): RemoteNote = error("unused")
        override suspend fun update(id: Long, note: NoteWrite, ifMatch: String?): RemoteNote = error("unused")
        override suspend fun delete(id: Long) = error("unused")
        override suspend fun noteReminders(noteId: Long?): List<ServerReminder> {
            if (down) throw BrainApiException(0, "network", "offline")
            return rows.filter { noteId == null || it.noteId == noteId }
        }
        override suspend fun addNoteReminder(noteId: Long, title: String, at: Long): ServerReminder {
            if (down) throw BrainApiException(0, "network", "offline")
            return ServerReminder("srv${rows.size}", noteId, title, at).also { rows += it }
        }
        override suspend fun deleteNoteReminder(id: String) {
            if (down) throw BrainApiException(0, "network", "offline")
            if (gone || rows.none { it.id == id }) throw BrainApiException(404, "notes.reminder_not_found", "not found")
            rows.removeAll { it.id == id }
        }
    }

    private val phone = FakeScheduler()
    private val server = FakeServer()
    private var ids = 0
    private fun reminders(remote: NotesRemote? = server) = NoteReminders(phone, remote, { 1_000L }, { "u${ids++}" }, { "Reminder" })

    @Test fun onlineAReminderIsOnTheServerAndOnThePhone() = runTest {
        val r = reminders().add("loc1", 7, "Call Alice", 5_000, online = true)
        assertTrue(r.onServer)
        assertEquals("srv0", r.id)
        assertEquals(PendingReminder("srv0", "r:7", 5_000), phone.scheduled.getValue("srv0").first)
        assertEquals("Reminder" to "Call Alice", phone.scheduled.getValue("srv0").let { it.second to it.third })
    }

    @Test fun offlineOrWithoutTheServerCopyItStaysOnThePhoneOnly() = runTest {
        val a = reminders().add("loc1", 7, "Call Alice", 5_000, online = false)
        val b = reminders().add("loc2", null, "Fresh note", 6_000, online = true)
        server.down = true
        val c = reminders().add("loc3", 9, "Down", 7_000, online = true)
        assertEquals(listOf(false, false, false), listOf(a.onServer, b.onServer, c.onServer))
        assertTrue(a.id.startsWith("l-") && b.id.startsWith("l-") && c.id.startsWith("l-"))
        assertEquals("l:loc2", phone.scheduled.getValue(b.id).first.noteKey)
        assertEquals("offline", c.serverError)
        assertEquals(0, server.rows.size)
    }

    @Test fun refusedNotificationsAreReportedButTheReminderIsKept() = runTest {
        phone.allowed = false
        val r = reminders().add("loc1", 7, "Call Alice", 5_000, online = true)
        assertTrue(!r.alertsAllowed && r.onServer)
    }

    @Test fun cancellingAServerReminderNeedsTheServerButALocalOneDoesNot() = runTest {
        val n = reminders()
        val onServer = n.add("loc1", 7, "A", 5_000, online = true).id
        val local = n.add("loc1", 7, "B", 6_000, online = false).id
        assertEquals(ReminderRemoved.NeedsServer, n.remove(onServer, online = false))
        assertTrue(onServer in phone.scheduled)
        assertEquals(ReminderRemoved.Ok, n.remove(local, online = false))
        assertEquals(ReminderRemoved.Ok, n.remove(onServer, online = true))
        assertTrue(phone.scheduled.isEmpty() && server.rows.isEmpty())
    }

    @Test fun aReminderAlreadyGoneOnTheServerIsStillCancelledHere() = runTest {
        val n = reminders()
        val id = n.add("loc1", 7, "A", 5_000, online = true).id
        server.gone = true
        assertEquals(ReminderRemoved.Ok, n.remove(id, online = true))
        assertTrue(phone.scheduled.isEmpty())
    }

    @Test fun listForFindsTheNoteByItsServerIdOrItsLocalId() = runTest {
        val n = reminders()
        n.add("loc1", 7, "A", 5_000, online = true)
        n.add("loc1", null, "B", 6_000, online = true)
        n.add("other", 8, "C", 7_000, online = true)
        assertEquals(listOf(5_000L, 6_000L), n.listFor("loc1", 7).map { it.at })
        assertEquals(listOf(6_000L), n.listFor("loc1", null).map { it.at })
    }

    @Test fun reconcileBringsTheServersRemindersToThePhoneAndIsQuietOffline() = runTest {
        server.rows += ServerReminder("w1", 7, "Set on the web", 9_000)
        val n = reminders()
        server.down = true
        n.reconcile()
        assertTrue(phone.scheduled.isEmpty())
        server.down = false
        n.reconcile()
        assertEquals(PendingReminder("w1", "r:7", 9_000), phone.scheduled.getValue("w1").first)
        server.rows.clear()
        n.reconcile()
        assertTrue(phone.scheduled.isEmpty())
    }

    @Test fun aTappedReminderFindsItsNote() {
        val notes = listOf(
            LocalNote(localId = "a", remoteId = 11, title = "A", content = "", modified = 1),
            LocalNote(localId = "b", title = "B", content = "", modified = 1),
        )
        assertEquals("a", noteForKey(notes, "r:11")?.localId)
        assertEquals("b", noteForKey(notes, "l:b")?.localId)
        assertEquals("b", noteForKey(notes, "b")?.localId)
        assertEquals(null, noteForKey(notes, "r:99"))
    }
}
