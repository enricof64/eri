// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone.domain

/**
 * WhatsApp calls the person ANSWERED or PLACED, in Recenti (SPEC §1009). WhatsApp keeps an «ongoing call» notification
 * while a call lasts; this object recognises it (and the ringing one before it), follows it from start to end and turns
 * it into one [WaMissed.Event]. Only the name, the times and «video or not» are kept — never a message. Pure Kotlin so it
 * is tested without a phone; the wording of WhatsApp's notifications is matched from known phrases and may need a line.
 */
object WaCalls {
    /** `Notification.CATEGORY_CALL`, spelled out so the domain stays platform-free. */
    const val CATEGORY_CALL = "call"

    /** A ring older than this does not make the next in-call notification «received». */
    const val RING_WINDOW_MS = 120_000L

    /** Slack when deciding that two traces are the same call. */
    const val SAME_CALL_SLACK_MS = 5_000L

    /** A call notification not heard of for this long is considered gone (the phone was off, the listener killed). */
    const val STALE_MS = 6 * 3_600_000L

    private val VIDEO = Regex("video|vid[eé]o", RegexOption.IGNORE_CASE)
    private const val CALL_WORD = "(?:call|chiamata|appel|llamada|chamada|anruf|videochiamata|videollamada|videochamada|videoanruf)"
    private val INCOMING = Regex(
        "^\\s*(?:whatsapp\\s+)?(?:" +
            "(?:incoming|eingehende?r?|entrante|entrant|recebida).{0,16}$CALL_WORD|" +
            "(?:$CALL_WORD|vid[eé]o|voice|vocale|vocal).{0,24}(?:in arrivo|entrante?|recebida|eingehend|incoming))\\s*$",
        RegexOption.IGNORE_CASE,
    )
    private val ONGOING = Regex(
        "(?:ongoing|in corso|en cours|en curso|em andamento|laufend|calling|chiamata in corso|ringing|squill|sonnerie|llamando|chamando|ruft an)",
        RegexOption.IGNORE_CASE,
    )
    private val GENERIC_TITLE = Regex("^\\s*whatsapp(?:\\s+business)?\\s*$", RegexOption.IGNORE_CASE)

    sealed interface Signal { val pkg: String; val name: String; val video: Boolean }

    /** The phone is ringing with an incoming WhatsApp call. */
    data class Ringing(override val pkg: String, override val name: String, override val video: Boolean) : Signal

    /** A call is on (or being placed): [startedAt] is the in-call timer's start when the notification shows one. */
    data class InCall(
        override val pkg: String, override val name: String, override val video: Boolean, val startedAt: Long?,
    ) : Signal

    /** Lower-case, trimmed, single-spaced: the only normalisation used to compare two names. */
    fun norm(s: String): String = s.trim().lowercase().replace(Regex("\\s+"), " ")

    /**
     * What a WhatsApp notification says about a call, or null for anything else (a message, a missed call — that one is
     * [WaMissed.parse]'s —, a summary, another app). [whenMs] is the notification's `when`, used as the timer's start only
     * when [showChronometer] is set.
     */
    fun parse(
        pkg: String?, category: String?, ongoing: Boolean, title: String?, text: String?,
        showChronometer: Boolean, whenMs: Long, fullScreen: Boolean, nowMs: Long,
    ): Signal? {
        if (pkg == null || pkg !in WaMissed.PACKAGES) return null
        val t = title?.trim().orEmpty()
        val x = text?.trim().orEmpty()
        if (WaMissed.parse(pkg, category, t, x, nowMs) != null) return null
        val phrase = INCOMING.containsMatchIn(t) || INCOMING.containsMatchIn(x)
        val isCall = category == CATEGORY_CALL || (ongoing && (phrase || ONGOING.containsMatchIn(x)))
        if (!isCall) return null
        fun generic(s: String) = s.isBlank() || INCOMING.containsMatchIn(s) || GENERIC_TITLE.containsMatchIn(s) || ONGOING.containsMatchIn(s)
        val name = listOf(t, x).firstOrNull { !generic(it) } ?: return null
        val video = VIDEO.containsMatchIn(t) || VIDEO.containsMatchIn(x)
        if (phrase || (fullScreen && !showChronometer)) return Ringing(pkg, name, video)
        val start = whenMs.takeIf { showChronometer && it in (nowMs - 12 * 3_600_000L)..(nowMs + SAME_CALL_SLACK_MS) }
        return InCall(pkg, name, video, start)
    }

    /** One call being followed. [sbnKey] is the notification's key, so its removal finds the call. */
    data class Session(
        val sbnKey: String, val pkg: String, val name: String, val video: Boolean,
        val startedAt: Long, val answered: Boolean, val received: Boolean, val lastSeen: Long,
    )

    /** Follows calls from start to end. Plain state in, plain state out: [sessions] and [rings] are what the store persists. */
    class Tracker(sessions: Collection<Session> = emptyList(), rings: Map<String, Long> = emptyMap()) {
        private val live = LinkedHashMap<String, Session>().apply { sessions.forEach { put(it.sbnKey, it) } }
        private val ringAt = HashMap<String, Long>(rings)
        val sessions: List<Session> get() = live.values.toList()
        val rings: Map<String, Long> get() = ringAt.toMap()

        private fun who(pkg: String, name: String) = "$pkg|${norm(name)}"

        /** A call notification was posted or updated; returns the calls this finished (a stale one, or the previous call of a re-used notification). */
        fun onSignal(sbnKey: String, s: Signal, now: Long): List<WaMissed.Event> {
            val done = purge(now).toMutableList()
            ringAt.entries.removeAll { now - it.value > RING_WINDOW_MS }
            when (s) {
                is Ringing -> ringAt[who(s.pkg, s.name)] = now
                is InCall -> {
                    val cur = live.values.firstOrNull { it.pkg == s.pkg && norm(it.name) == norm(s.name) }
                    if (cur != null && s.startedAt != null && cur.answered && kotlin.math.abs(s.startedAt - cur.startedAt) > 60_000L) {
                        finish(cur, cur.lastSeen)?.let { done += it }
                        live.remove(cur.sbnKey)
                        start(sbnKey, s, now)
                    } else if (cur != null) {
                        live.remove(cur.sbnKey)
                        val gotTimer = s.startedAt != null && !cur.answered
                        live[sbnKey] = cur.copy(
                            sbnKey = sbnKey, video = cur.video || s.video, lastSeen = now,
                            answered = cur.answered || s.startedAt != null,
                            startedAt = if (gotTimer) s.startedAt!! else cur.startedAt,
                        )
                    } else start(sbnKey, s, now)
                }
            }
            return done
        }

        private fun start(sbnKey: String, s: InCall, now: Long) {
            val ring = ringAt[who(s.pkg, s.name)]?.takeIf { now - it <= RING_WINDOW_MS }
            live[sbnKey] = Session(sbnKey, s.pkg, s.name, s.video, s.startedAt ?: now, s.startedAt != null, ring != null, now)
        }

        /** A call notification went away: that call is over. */
        fun onRemoved(sbnKey: String, now: Long): WaMissed.Event? =
            live.remove(sbnKey)?.let { finish(it, now) }

        private fun purge(now: Long): List<WaMissed.Event> {
            val old = live.values.filter { now - it.lastSeen > STALE_MS }
            old.forEach { live.remove(it.sbnKey) }
            return old.mapNotNull { finish(it, it.lastSeen) }
        }

        private fun finish(s: Session, end: Long): WaMissed.Event? {
            val span = (end - s.startedAt).coerceAtLeast(0)
            // a placed call that never showed the timer was not answered (or its timer is not known): no duration, never a made-up one
            val seconds = if (s.received || s.answered) span / 1000 else 0L
            if (!s.received && !s.answered && span < 2_000L) return null // a flicker, not a call
            val kind = if (s.received) WaMissed.Kind.RECEIVED else WaMissed.Kind.PLACED
            return WaMissed.Event(
                key = "${s.pkg}|${s.name}|$kind|${s.startedAt}", name = s.name, video = s.video,
                atMillis = s.startedAt, pkg = s.pkg, kind = kind, durationSeconds = seconds,
            )
        }
    }

    /**
     * One entry per real call: a «missed» trace stamped inside the span of an answered or placed call of the same person is
     * that call (not a second one), and the same missed notification posted twice within seconds is one.
     */
    fun dedupe(events: List<WaMissed.Event>): List<WaMissed.Event> {
        val calls = events.filter { it.kind != WaMissed.Kind.MISSED }
        val out = ArrayList<WaMissed.Event>()
        for (e in events.sortedBy { it.atMillis }) {
            val dup = if (e.kind == WaMissed.Kind.MISSED) {
                calls.any { c ->
                    c.pkg == e.pkg && norm(c.name) == norm(e.name) &&
                        e.atMillis in (c.atMillis - SAME_CALL_SLACK_MS)..(c.atMillis + c.durationSeconds * 1000 + SAME_CALL_SLACK_MS)
                } || out.any { o ->
                    o.kind == WaMissed.Kind.MISSED && o.pkg == e.pkg && norm(o.name) == norm(e.name) && e.atMillis - o.atMillis <= 10_000L
                }
            } else out.any { o -> o.key == e.key }
            if (!dup) out += e
        }
        return out.sortedByDescending { it.atMillis }
    }

    /**
     * The notification-derived rows minus those the system call log already holds (Android's unified call history):
     * same direction, started within [RING_WINDOW_MS], and the same name — or the system row has no name to compare.
     */
    fun withoutSystemDuplicates(derived: List<RecentCall>, system: List<RecentCall>): List<RecentCall> =
        derived.filter { d ->
            system.none { s ->
                s.kind == d.kind && kotlin.math.abs(s.atMillis - d.atMillis) <= RING_WINDOW_MS &&
                    (s.name.isNullOrBlank() || norm(s.name) == norm(d.name.orEmpty()))
            }
        }

    /** Gives each WhatsApp row the contact whose name it is, ONLY when exactly one contact has that name; otherwise it stays a bare name. */
    fun link(rows: List<RecentCall>, contacts: List<PhoneContact>): List<RecentCall> {
        val byName = contacts.groupBy { norm(it.name) }
        return rows.map { r ->
            if (r.source != WaMissed.SOURCE || r.contactId != null || r.name.isNullOrBlank()) r
            else byName[norm(r.name.orEmpty())]?.singleOrNull()?.let { r.copy(contactId = it.id) } ?: r
        }
    }
}
