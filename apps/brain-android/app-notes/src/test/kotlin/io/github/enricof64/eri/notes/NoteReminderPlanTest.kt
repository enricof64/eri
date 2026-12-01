// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ui.NoteReminder
import io.github.enricof64.eri.notes.ui.NoteReminderPlan
import io.github.enricof64.eri.notes.ui.NoteReminderPlan.Preset
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import java.time.ZoneId
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals

// SPEC brain-assist §188.2 «Ricordamelo». Fictional data only.
class NoteReminderPlanTest {
    private val zone = ZoneId.of("Europe/Paris")

    @Test fun presetsInTheMorning() {
        val now = ZonedDateTime.of(2026, 11, 9, 10, 17, 42, 0, zone)
        val p = NoteReminderPlan.presets(now)
        assertEquals(listOf(Preset.IN_AN_HOUR, Preset.THIS_EVENING, Preset.TOMORROW_MORNING), p.map { it.first })
        assertEquals(ZonedDateTime.of(2026, 11, 9, 11, 17, 0, 0, zone).toEpochSecond(), p[0].second)
        assertEquals(ZonedDateTime.of(2026, 11, 9, 18, 0, 0, 0, zone).toEpochSecond(), p[1].second)
        assertEquals(ZonedDateTime.of(2026, 11, 10, 9, 0, 0, 0, zone).toEpochSecond(), p[2].second)
    }

    @Test fun noEveningWhenItIsTooLate() {
        val now = ZonedDateTime.of(2026, 11, 9, 17, 40, 0, 0, zone)
        assertEquals(listOf(Preset.IN_AN_HOUR, Preset.TOMORROW_MORNING), NoteReminderPlan.presets(now).map { it.first })
    }

    @Test fun parseSortsAndSkipsBrokenRows() {
        val d = BrainJson.parseToJsonElement("""{"reminders":[{"id":"b","at":200},{"id":"a","at":100},{"at":5},{"id":"c"}]}""") as JsonObject
        assertEquals(listOf(NoteReminder("a", 100), NoteReminder("b", 200)), NoteReminderPlan.parse(d))
    }
}
