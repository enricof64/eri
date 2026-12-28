// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.nav

import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvites

/**
 * Dove porta un deep link `brain://…` (notifiche, QR, link esterni).
 *
 * Ogni rotta che il server manda ha una destinazione vera: una scheda, una
 * sezione di Second Brain ([section]), l'app ERI Chat o l'archivio delle
 * notifiche. Solo un link sconosciuto ([Unknown]) finisce su «Oggi».
 */
sealed interface BrainRoute {
    data object Today : BrainRoute
    data class Eri(val turnId: String? = null) : BrainRoute
    data object Memories : BrainRoute
    data object Journal : BrainRoute
    data object Tasks : BrainRoute
    data object Contacts : BrainRoute
    /** The person page of one person (`brain://person/<id>`): what the phone's address book cannot show. [id] is the person's number. */
    data class Person(val id: String) : BrainRoute
    data object Profiles : BrainRoute
    /** Documenti e note (`brain://notes`): in Second Brain la sezione Documenti. */
    data object Notes : BrainRoute
    /** ERI News (`brain://news`): the News section (the home-screen widget's header). */
    data object News : BrainRoute
    /**
     * Un check-in di ERI (`brain://checkin/<id>`, promemoria con i tasti Sì/Rimanda):
     * le azioni stanno sulla notifica, il tocco apre «Oggi».
     */
    data class Checkin(val id: String? = null) : BrainRoute
    /** P7: sezione Chiamate, eventualmente su una chiamata (`brain://calls/<id>`). */
    data class Calls(val id: String? = null) : BrainRoute
    /** P7: scheda di un numero (`brain://caller?number=+33…`). */
    data class Caller(val number: String) : BrainRoute
    /** Archivio delle notifiche, eventualmente su una (`brain://notifications/<id>`). */
    data class Notifications(val id: String? = null) : BrainRoute
    /** Richiesta di approvazione di un'azione sul server (`brain://approvals/<id>`). */
    data class Approvals(val id: String? = null) : BrainRoute
    /** A conversation of the history (`brain://chat/<id>[?task_id=…]`, SPEC §16.2); opened by the chat app. */
    data class Chat(val conversationId: String?, val taskId: String? = null) : BrainRoute
    /** An ERI Code session (`brain://code/<id>`, SPEC §25); opened by the chat app's «Code» section. */
    data class Code(val sessionId: String?) : BrainRoute
    /**
     * A work ticket (SPEC §59.3, §71.2): `brain://work/<space>/tickets/<id>`, or
     * `brain://work/tickets/<id>?space=<space>`; opened by Progetti (SPEC 834).
     */
    data class WorkTicket(val spaceId: String?, val ticketId: String) : BrainRoute
    /**
     * A work project (SPEC §62): `brain://work/<space>/projects/<id>`, or
     * `brain://work/projects/<id>?space=<space>`; opened by Progetti (SPEC 834).
     */
    data class WorkProject(val spaceId: String?, val projectId: String) : BrainRoute
    /**
     * A project by its one id (SPEC §809.5): `brain://project/<pr_id>[?section=chats|wiki|brain]`. Only ids travel; the
     * receiving app re-checks access, and an app that does not own the section falls back to the project page.
     */
    data class Project(val projectId: String, val section: String? = null, val spaceId: String? = null) : BrainRoute
    /**
     * The Projects area of ERI Chat (SPEC §832): `brain://projects[/invites][?folder=<id>]`, and the older
     * `brain://chat/folder/<id>` of a shared-folder message. [invites] = the person was invited and cannot open the folder
     * yet: land on the pending invitations (Accept / Decline). [folderId] is the folder the notification is about: the
     * area opens it when the person is a member, and says so (no error) when the invitation is gone. Only ids travel.
     */
    data class Projects(val folderId: String? = null, val invites: Boolean = false) : BrainRoute
    /** A native wiki page (`brain://wiki/<page id>`, SPEC §806): opened by ERI Note's Wiki section. */
    /** brain-assist SPEC §854: `brain://crews[/<crew id>/runs/<job>]` (the push of a human gate): the Crew page, and a run when named. */
    data class Crews(val crewId: String? = null, val job: String? = null) : BrainRoute
    /** `brain://files/invitations[?id=<n>]`: a share offered to the person in ERI Files, answered in its inbox. Only a numeric id travels. */
    data class FilesInvitations(val id: String? = null) : BrainRoute
    data class Wiki(val pageId: String) : BrainRoute
    /** A new-mail notification (`brain://mail[...]`, see [MailLink]): opened by ERI Mail, never by this app. */
    data class Mail(val link: MailLink) : BrainRoute
    data class AddProfile(val parse: InviteParse) : BrainRoute
    data class Unknown(val raw: String) : BrainRoute

    companion object {
        const val SCHEME = "brain"

        private val TICKET_ID = Regex("^tk_[0-9A-HJKMNP-TV-Z]{26}$")
        private val PROJECT_ID = Regex("^pr_[0-9A-HJKMNP-TV-Z]{26}$")
        private val CREW_ID = Regex("^cr_[0-9a-f]{12}$")
        private val JOB_ID = Regex("^[0-9a-f]{12}$")
        private val WORK_ID = Regex("^ws_[0-9A-HJKMNP-TV-Z]{26}$")
        private val WIKI_PAGE_ID = Regex("^[0-9A-HJKMNP-TV-Z]{26}$")
        private val SECTIONS = setOf("chats", "wiki", "brain")
        private val INVITES_SEGMENT = setOf("invites", "inviti")

        private fun workTicket(seg: List<String>, spaceQ: String?): WorkTicket? {
            val s = seg.filter { it.isNotBlank() }
            val (space, rest) = if (s.firstOrNull()?.let(WORK_ID::matches) == true) s.first() to s.drop(1) else spaceQ to s
            if (rest.size != 2 || rest[0] != "tickets" || !TICKET_ID.matches(rest[1])) return null
            return WorkTicket(space?.takeIf(WORK_ID::matches), rest[1])
        }

        private fun workProject(seg: List<String>, spaceQ: String?): WorkProject? {
            val s = seg.filter { it.isNotBlank() }
            val (space, rest) = if (s.firstOrNull()?.let(WORK_ID::matches) == true) s.first() to s.drop(1) else spaceQ to s
            if (rest.size != 2 || rest[0] != "projects" || !PROJECT_ID.matches(rest[1])) return null
            return WorkProject(space?.takeIf(WORK_ID::matches), rest[1])
        }

        /** `null` se non è un link `brain://`. */
        fun parse(raw: String?): BrainRoute? {
            val u = raw?.let { BrainUri.parse(it) } ?: return null
            if (u.scheme != SCHEME) return null
            return when (u.host) {
                "", "today", "oggi" -> Today
                "eri", "assist" -> Eri(u.query["turn_id"]?.takeIf { it.isNotBlank() } ?: u.pathSegments.firstOrNull())
                "memories", "memorie" -> Memories
                "journal", "diario" -> Journal
                "tasks", "task" -> Tasks
                "contacts", "contatti" -> Contacts
                "person", "persona" -> (u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })?.takeIf { id -> id.length <= 18 && id.all { it.isDigit() } }?.let { Person(it) } ?: Contacts
                "notes", "note" -> Notes
                "news", "notizie" -> News
                "checkin" -> Checkin(u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })
                "profiles", "profili" -> Profiles
                "calls", "chiamate" -> Calls(u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })
                "caller", "chiamante" -> u.query["number"]?.takeIf { it.isNotBlank() }?.let { Caller(it) } ?: Calls()
                "notifications", "notifiche", "inbox" -> Notifications(u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })
                "approvals", "approvazioni" -> Approvals(u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })
                // Ids are checked (ChatLink.isValidId): a malformed one opens the chat app on its list.
                // SPEC §832: `brain://chat/folder/<id>` is a shared folder, not a conversation named «folder»
                "chat", "conversation" -> if (u.host == "chat" && u.pathSegments.firstOrNull() == "folder") {
                    Projects(u.pathSegments.getOrNull(1)?.takeIf(ChatLink::isValidId))
                } else Chat(
                    (u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })
                        ?.takeIf(ChatLink::isValidId),
                    u.query["task_id"]?.takeIf(ChatLink::isValidId),
                )
                "code" -> Code(
                    (u.pathSegments.firstOrNull()?.takeIf { it.isNotBlank() } ?: u.query["id"]?.takeIf { it.isNotBlank() })
                        ?.takeIf(ChatLink::isValidId),
                )
                "work", "lavoro" -> workTicket(u.pathSegments, u.query["space"]) ?: workProject(u.pathSegments, u.query["space"]) ?: Unknown(raw)
                // SPEC §832: `brain://projects/invites?folder=<id>` (a pending invitation), `brain://projects?folder=<id>`
                "projects", "progetti" -> Projects(
                    u.query["folder"]?.takeIf(ChatLink::isValidId),
                    invites = u.pathSegments.firstOrNull() in INVITES_SEGMENT,
                )
                "project", "progetto" -> u.pathSegments.firstOrNull()?.takeIf(PROJECT_ID::matches)?.let {
                    Project(it, u.query["section"]?.takeIf { sec -> sec in SECTIONS }, u.query["space"]?.takeIf(WORK_ID::matches))
                } ?: Unknown(raw)
                "crews", "crew" -> {
                    val seg = u.pathSegments
                    val crew = seg.getOrNull(0)?.takeIf(CREW_ID::matches)
                    val job = seg.getOrNull(2)?.takeIf(JOB_ID::matches)
                    if (crew != null && seg.getOrNull(1) == "runs" && job != null) Crews(crew, job) else Crews()
                }
                "files" -> if (u.pathSegments.firstOrNull() == "invitations") {
                    FilesInvitations(u.query["id"]?.takeIf { it.isNotEmpty() && it.length <= 18 && it.all(Char::isDigit) })
                } else Unknown(raw)
                "wiki" -> u.pathSegments.firstOrNull()?.takeIf(WIKI_PAGE_ID::matches)?.let { Wiki(it) } ?: Unknown(raw)
                "mail", "posta" -> MailLink.parse(raw)?.let { Mail(it) } ?: Unknown(raw)
                "add-profile" -> AddProfile(ProfileInvites.parse(raw))
                else -> Unknown(raw)
            }
        }
    }
}

/** Le sezioni di Second Brain che aprono le rotte senza schermata propria (stessi nomi di `AppSection`). */
enum class BrainSection { MEMORIE, DIARIO, TASK, CONTATTI, DOCUMENTI, NEWS }

/**
 * La sezione di Second Brain di una rotta, null per quelle che hanno un'altra
 * destinazione. Prima finivano tutte su «Oggi» con «Questa sezione arriva presto
 * nell'app», anche dopo che le sezioni erano arrivate.
 */
val BrainRoute.section: BrainSection?
    get() = when (this) {
        BrainRoute.Memories -> BrainSection.MEMORIE
        BrainRoute.Journal -> BrainSection.DIARIO
        BrainRoute.Tasks -> BrainSection.TASK
        BrainRoute.Contacts -> BrainSection.CONTATTI
        BrainRoute.Notes -> BrainSection.DOCUMENTI
        BrainRoute.News -> BrainSection.NEWS
        else -> null
    }
