// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

/** The five slots of the bar, as on Android: Oggi, Agenda, [ERI orb], Memorie, Altro. */
enum class ShellTab { TODAY, AGENDA, CHAT, MEMORIES, MORE }

/** What «Altro» opens (each has a back arrow to where it was opened from). Only what the iOS app really has. */
enum class MoreSection { PROJECTS, NOTIFICATIONS, HEALTH, FINANCE, JOURNAL, NEWS, CONTACTS, WIKI, GRAPH, CALLS, FILES, SYSTEM, SETTINGS }

/**
 * Where the shell is and what it was asked to open. The chat requests are one-shot: the chat tab acts on them and
 * calls [ShellRouter.chatRequestHandled].
 */
data class ShellState(
    val tab: ShellTab = ShellTab.TODAY,
    /** A section of «Altro» on screen (then [tab] is [ShellTab.MORE]); null = the grid. */
    val sub: MoreSection? = null,
    /** The tab a section was opened from: Back returns there. */
    val from: ShellTab = ShellTab.MORE,
    /** Open this conversation in the chat tab. */
    val openConversation: String? = null,
    /** Open an empty new chat in the chat tab. */
    val newChat: Boolean = false,
    /** An invitation (QR or `brain://add-profile`) waiting for the onboarding screen. */
    val invite: ProfileInvite? = null,
    /** The onboarding screen is shown although a profile exists (adding another one). */
    val addingProfile: Boolean = false,
    /** [invite] came from a `brain://add-profile` link (not the QR scanner): the onboarding screen asks before connecting. */
    val inviteFromLink: Boolean = false,
    /** A link carried an invalid invitation: the reason, shown once. */
    val linkProblem: String? = null,
    /** SPEC 681.10: a work ticket or project asked by a link or a notification; one-shot, the shell acts on it and calls [ShellRouter.workLinkHandled]. */
    val workLink: WorkLink? = null,
)

/** `brain://work/…`: a ticket ([ticketId]) or a project ([projectId]) of [spaceId] (null = the shell looks for it). [seq] makes the same link twice count twice. */
data class WorkLink(val spaceId: String?, val ticketId: String? = null, val projectId: String? = null, val seq: Long = 0)

/**
 * The router of ERI Brain on iOS: pure, no platform. Links come from the system (`.onOpenURL`, an App Shortcut that
 * opens `brain://…`) as strings. The rules are those of Android's [BrainRoute] where the iOS app has the destination,
 * and «Oggi» for the rest (the same rule Android applies to a link it does not know).
 */
class ShellRouter {
    private val _state = MutableStateFlow(ShellState())
    private var workSeq = 0L
    val state: StateFlow<ShellState> = _state.asStateFlow()

    /** `false` = not a `brain://` link, nothing changed. */
    fun onLink(raw: String?): Boolean {
        val route = BrainRoute.parse(raw) ?: return false
        // SPEC 626: the item a link names goes to its section through SectionNav (the section consumes it), outside the state update
        when (route) {
            is BrainRoute.Calls -> route.id?.let { SectionNav.openCall(it) }
            is BrainRoute.Notifications -> route.id?.let { SectionNav.open(SectionNav.Request(AppSection.NOTIFICHE, notificationId = it)) }
            is BrainRoute.Person -> SectionNav.openPerson(route.id, null)
            else -> Unit
        }
        _state.update { cur ->
            when (route) {
                is BrainRoute.Today, is BrainRoute.Checkin -> cur.go(ShellTab.TODAY)
                is BrainRoute.Eri -> cur.go(ShellTab.CHAT).copy(openConversation = null, newChat = true)
                is BrainRoute.Chat -> route.conversationId?.takeIf { it.isNotBlank() }
                    ?.let { cur.go(ShellTab.CHAT).copy(openConversation = it, newChat = false) }
                    ?: cur.go(ShellTab.CHAT)
                is BrainRoute.Memories -> cur.go(ShellTab.MEMORIES)
                is BrainRoute.Journal -> cur.open(MoreSection.JOURNAL)
                is BrainRoute.News -> cur.open(MoreSection.NEWS)
                is BrainRoute.Contacts, is BrainRoute.Person -> cur.open(MoreSection.CONTACTS)
                // SPEC 626: `brain://calls/<id>` opens that call; the section reads the request through SectionNav, as on Android
                is BrainRoute.Calls -> cur.open(MoreSection.CALLS)
                // the phone's call index (number -> contact) is Android's; here the number opens the list, Android's own fallback
                is BrainRoute.Caller -> cur.open(MoreSection.CALLS)
                is BrainRoute.Notes -> cur.open(MoreSection.FILES)
                is BrainRoute.Notifications -> cur.open(MoreSection.NOTIFICATIONS)
                // approvals are cards of the notification archive on iOS (Android opens its own screen for one)
                is BrainRoute.Approvals -> cur.open(MoreSection.NOTIFICATIONS)
                is BrainRoute.Profiles -> cur.open(MoreSection.SETTINGS)
                // SPEC 681.10, 834: Progetti opens it (the shell checks the space is one of the person's); the tab is where we were
                is BrainRoute.WorkTicket -> cur.copy(workLink = WorkLink(route.spaceId, ticketId = route.ticketId, seq = ++workSeq))
                is BrainRoute.WorkProject -> cur.copy(workLink = WorkLink(route.spaceId, projectId = route.projectId, seq = ++workSeq))
                is BrainRoute.AddProfile -> when (val p = route.parse) {
                    is InviteParse.Ok -> cur.copy(invite = p.invite, inviteFromLink = true, addingProfile = true, linkProblem = null)
                    is InviteParse.Invalid -> cur.copy(linkProblem = p.reason)
                }
                else -> cur.go(ShellTab.TODAY)   // Tasks (ERI Task), Caller, Work… are not in the iOS app: same rule as Android for an unknown link
            }
        }
        return true
    }

    /** The shared frame moved (a tap on a slot, a section opened or closed): the router follows (SPEC 622). */
    fun frameMoved(f: io.github.enricof64.eri.brainshell.nav.ShellState) = _state.update { ShellMap.fromFrame(it, f) }

    /** A tap on a bar slot: that tab at its root. */
    fun select(tab: ShellTab) = _state.update { it.go(tab) }

    /** Opens a section of «Altro» from wherever we are (the bell, the avatar, a tile). */
    fun open(section: MoreSection) = _state.update { it.open(section) }

    /** The arrow of a section: back to the tab it came from. */
    fun back() = _state.update { if (it.sub != null) it.copy(tab = it.from, sub = null) else it }

    /** The brief's «open the conversation»: switches to the chat tab on that conversation. */
    fun openConversation(id: String) = _state.update { it.go(ShellTab.CHAT).copy(openConversation = id, newChat = false) }

    fun chatRequestHandled() = _state.update { it.copy(openConversation = null, newChat = false) }

    /** Settings → «Add a profile». */
    fun startAddProfile() = _state.update { it.copy(addingProfile = true) }

    /** The onboarding screen finished or was left: the invitation is spent. */
    fun addProfileFinished() = _state.update { it.copy(addingProfile = false, invite = null, inviteFromLink = false) }

    fun inviteFromQr(invite: ProfileInvite) = _state.update { it.copy(invite = invite, inviteFromLink = false, addingProfile = true, linkProblem = null) }

    fun workLinkHandled() = _state.update { it.copy(workLink = null) }

    fun linkProblemShown() = _state.update { it.copy(linkProblem = null) }
}

private fun ShellState.go(tab: ShellTab) = copy(tab = tab, sub = null)

private fun ShellState.open(section: MoreSection) =
    copy(tab = ShellTab.MORE, sub = section, from = if (sub != null) from else tab)
