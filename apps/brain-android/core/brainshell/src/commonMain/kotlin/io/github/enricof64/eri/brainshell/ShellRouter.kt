package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.profile.InviteParse
import io.github.enricof64.eri.shared.profile.ProfileInvite
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update

enum class ShellTab { TODAY, CHAT, SETTINGS }

/**
 * Where the shell is and what it was asked to open. The chat requests are one-shot: the chat tab acts on them and
 * calls [ShellRouter.chatRequestHandled].
 */
data class ShellState(
    val tab: ShellTab = ShellTab.TODAY,
    /** Open this conversation in the chat tab. */
    val openConversation: String? = null,
    /** Open an empty new chat in the chat tab. */
    val newChat: Boolean = false,
    /** An invitation (QR or `brain://add-profile`) waiting for the onboarding screen. */
    val invite: ProfileInvite? = null,
    /** The onboarding screen is shown although a profile exists (adding another one). */
    val addingProfile: Boolean = false,
    /** A link carried an invalid invitation: the reason, shown once. */
    val linkProblem: String? = null,
)

/**
 * The router of ERI Brain on iOS: pure, no platform. Links come from the system (`.onOpenURL`, an App Shortcut that
 * opens `brain://…`) as strings. The rules are those of Android's [BrainRoute] where the iOS app has the destination,
 * and «Oggi» for the rest (the same rule Android applies to a link it does not know).
 */
class ShellRouter {
    private val _state = MutableStateFlow(ShellState())
    val state: StateFlow<ShellState> = _state.asStateFlow()

    /** `false` = not a `brain://` link, nothing changed. */
    fun onLink(raw: String?): Boolean {
        val route = BrainRoute.parse(raw) ?: return false
        _state.update { cur ->
            when (route) {
                is BrainRoute.Today, is BrainRoute.Checkin -> cur.copy(tab = ShellTab.TODAY)
                is BrainRoute.Eri -> cur.copy(tab = ShellTab.CHAT, openConversation = null, newChat = true)
                is BrainRoute.Chat -> route.conversationId?.takeIf { it.isNotBlank() }
                    ?.let { cur.copy(tab = ShellTab.CHAT, openConversation = it, newChat = false) }
                    ?: cur.copy(tab = ShellTab.CHAT)
                is BrainRoute.Profiles -> cur.copy(tab = ShellTab.SETTINGS)
                is BrainRoute.AddProfile -> when (val p = route.parse) {
                    is InviteParse.Ok -> cur.copy(invite = p.invite, addingProfile = true, linkProblem = null)
                    is InviteParse.Invalid -> cur.copy(linkProblem = p.reason)
                }
                else -> cur.copy(tab = ShellTab.TODAY)   // Memories, Tasks, Contacts… are not in the iOS app yet
            }
        }
        return true
    }

    fun select(tab: ShellTab) = _state.update { it.copy(tab = tab) }

    /** The brief's «open the conversation»: switches to the chat tab on that conversation. */
    fun openConversation(id: String) = _state.update { it.copy(tab = ShellTab.CHAT, openConversation = id, newChat = false) }

    fun chatRequestHandled() = _state.update { it.copy(openConversation = null, newChat = false) }

    /** Settings → «Add a profile». */
    fun startAddProfile() = _state.update { it.copy(addingProfile = true) }

    /** The onboarding screen finished or was left: the invitation is spent. */
    fun addProfileFinished() = _state.update { it.copy(addingProfile = false, invite = null) }

    fun inviteFromQr(invite: ProfileInvite) = _state.update { it.copy(invite = invite, addingProfile = true, linkProblem = null) }

    fun linkProblemShown() = _state.update { it.copy(linkProblem = null) }
}
