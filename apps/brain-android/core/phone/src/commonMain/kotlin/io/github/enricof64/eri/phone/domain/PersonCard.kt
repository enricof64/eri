// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerIndexEntry
import io.github.enricof64.eri.shared.model.CallerLastContact
import io.github.enricof64.eri.shared.model.CallerRelation

/** How a person is named: the [main] label and, when there is a nickname, the other name under it. */
data class CardNames(val main: String, val sub: String? = null)

/** «The last time we talked»: what the card prints. [text] is a count (not words) when [counts]. */
data class CardLast(val date: String, val channel: String?, val text: String?, val counts: Boolean)

/**
 * The person card of the call screen and the contact page (roadmap C6), decided here and drawn elsewhere. Pure: no Android, no clock.
 *
 * Privacy (the rule of `docs/dev/lock-screen-assist.md`: nothing private on a locked screen). While the phone is locked the summary,
 * the last-time line and the important information are WITHHELD ([PersonCardView.withheld] says that something was left out, so the
 * screen can ask to unlock); the names and «You» stay: they are what the call screen shows anyway.
 */
data class PersonCardView(
    val isSelf: Boolean,
    val names: CardNames,
    val summary: String?,
    val last: CardLast?,
    val birthdayMonthDay: String?,
    val birthdayInDays: Int?,
    val relations: List<CallerRelation>,
    val commitments: List<String>,
    val notes: List<String>,
    /** The card has private lines that a locked phone did not show. */
    val withheld: Boolean,
) {
    val hasImportant: Boolean get() = birthdayMonthDay != null || relations.isNotEmpty() || commitments.isNotEmpty() || notes.isNotEmpty()
    val isEmpty: Boolean get() = summary == null && last == null && !hasImportant
}

object PersonCards {
    /** `First Last`, else the composed name without the «(Nickname)» the server appends. */
    fun realName(c: CallerContact, fallback: String = ""): String {
        val parts = listOfNotNull(c.firstName?.trim()?.takeIf { it.isNotEmpty() }, c.lastName?.trim()?.takeIf { it.isNotEmpty() }).joinToString(" ")
        if (parts.isNotEmpty()) return parts
        val composed = c.name.ifBlank { fallback }
        return composed.replace(Regex("\\s*\\([^)]*\\)\\s*$"), "").trim()
    }

    /** The nickname as the main label with the real name below, or the other way round ([nicknameFirst] = false). */
    fun names(real: String, nickname: String?, nicknameFirst: Boolean): CardNames {
        val nick = nickname?.trim().orEmpty()
        if (nick.isEmpty() || nick.equals(real, ignoreCase = true)) return CardNames(real.ifBlank { nick })
        return if (nicknameFirst) CardNames(nick, real.takeIf { it.isNotBlank() }) else CardNames(real.ifBlank { nick }, nick)
    }

    /** The last time they talked: the server's merged line, else the older `last_talk` (a call, an activity or a note). */
    fun last(c: CallerContact): CardLast? {
        val lc: CallerLastContact? = c.lastContact
        val lcDate = lc?.date?.takeIf { it.isNotBlank() }
        if (lc != null && lcDate != null) {
            return CardLast(lcDate, lc.channel?.takeIf { it.isNotBlank() },
                lc.text?.let { BriefText.firstSentence(it, 140) }?.takeIf { it.isNotEmpty() }, lc.counts)
        }
        val lt = c.lastTalk ?: return null
        val d = lt.date?.takeIf { it.isNotBlank() } ?: return null
        return CardLast(d, if (lt.source == "call") "call" else null, BriefText.firstSentence(lt.text, 140).takeIf { it.isNotEmpty() }, false)
    }

    fun view(c: CallerContact, fallbackName: String, nicknameFirst: Boolean, unlocked: Boolean): PersonCardView {
        val names = names(realName(c, fallbackName), c.nickname, nicknameFirst)
        if (c.isSelf) {
            return PersonCardView(true, names, null, null, null, null, emptyList(), emptyList(), emptyList(), withheld = false)
        }
        val summary = c.summary?.text?.let { BriefText.clean(it) }?.takeIf { it.isNotEmpty() }
        val last = last(c)
        val imp = c.important
        val relations = imp?.relations.orEmpty().filter { it.code.isNotBlank() }
        val commitments = imp?.commitments.orEmpty().map { BriefText.firstSentence(it.text, 110) }.filter { it.isNotEmpty() }.take(5)
        val notes = imp?.notes.orEmpty().map { BriefText.firstSentence(it, 140) }.filter { it.isNotEmpty() }.take(5)
        val birthday = imp?.birthday
        val md = birthday?.monthDay?.takeIf { it.isNotBlank() }
        val anything = summary != null || last != null || md != null || relations.isNotEmpty() || commitments.isNotEmpty() || notes.isNotEmpty()
        if (!unlocked) {
            return PersonCardView(false, names, null, null, null, null, emptyList(), emptyList(), emptyList(), withheld = anything)
        }
        return PersonCardView(false, names, summary, last, md, birthday?.inDays, relations, commitments, notes, withheld = false)
    }
}

/** How old a cached card is, in the words the screen needs: the unit and the count. */
enum class AgeUnit { NOW, MINUTES, HOURS, DAYS }

data class CardAge(val unit: AgeUnit, val count: Int)

object CardAges {
    /** Under a minute is «now»; then minutes up to an hour, hours up to a day, days after. A clock that went back is «now». */
    fun of(nowMillis: Long, savedMillis: Long): CardAge {
        val s = ((nowMillis - savedMillis) / 1000).coerceAtLeast(0)
        return when {
            s < 60 -> CardAge(AgeUnit.NOW, 0)
            s < 3600 -> CardAge(AgeUnit.MINUTES, (s / 60).toInt())
            s < 86_400 -> CardAge(AgeUnit.HOURS, (s / 3600).toInt())
            else -> CardAge(AgeUnit.DAYS, (s / 86_400).toInt())
        }
    }
}

/** Which contacts are the owner's own, by the last digits of their numbers (the same key the caller index uses). */
object SelfContacts {
    fun keys(entries: List<CallerIndexEntry>): Set<String> =
        entries.filter { it.isSelf }.map { it.key }.filter { it.isNotBlank() }.toSet()

    /** The people to call: everyone but the owner. A contact is the owner when ANY of its numbers is one of the owner's. */
    fun without(contacts: List<PhoneContact>, selfKeys: Set<String>): List<PhoneContact> {
        if (selfKeys.isEmpty()) return contacts
        return contacts.filterNot { c -> c.numbers.any { n -> isSelf(n, selfKeys) } }
    }

    fun isSelf(number: String, selfKeys: Set<String>): Boolean =
        selfKeys.isNotEmpty() && (io.github.enricof64.eri.shared.calls.PhoneNumbers.matchKey(number)?.let { it in selfKeys } == true)
}
