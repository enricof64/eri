package io.github.enricof64.eri.ioschat

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatRoot
import io.github.enricof64.eri.chatui.ChatVoiceHook
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.NoProfileScreen
import io.github.enricof64.eri.chatui.RepositoryChatBackend
import io.github.enricof64.eri.chatui.rememberChatController
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode

/** What the platform side gives the shared screen. */
class ChatAppEnv(
    val repository: BrainRepository,
    val hello: () -> ClientMessage.Hello,
    /** The iOS voice path (another module); null = no microphone button. */
    val voice: ChatVoiceHook? = null,
    /** DEBUG SEAM: runs before the UI (seeds a profile from the launch arguments); never in release builds. */
    val devPrepare: suspend () -> Unit = {},
    /** DEBUG SEAM: use the scripted [FixtureChatBackend] instead of a server. */
    val devFixture: Boolean = false,
    /** DEBUG SEAM: open this chat when the UI starts. */
    val devOpenChat: String? = null,
    /** DEBUG SEAM: start a new chat and send this text when the UI starts. */
    val devAutoSend: String? = null,
    /** DEBUG SEAM: open an empty new chat when the UI starts. */
    val devNewChat: Boolean = false,
)

/** ERI Chat on iOS: the shared chat screen (:core:chatui) on the active profile. */
@Composable
fun ChatApp(env: ChatAppEnv) {
    BrainTheme(ThemeMode.SYSTEM) {
        var ready by remember { mutableStateOf(false) }
        LaunchedEffect(Unit) { env.devPrepare(); ready = true }
        if (!ready) return@BrainTheme
        val profiles by env.repository.profiles.state.collectAsState()
        val active = profiles.active
        val backend: ChatBackend? = remember(active?.id, env.devFixture) {
            when {
                env.devFixture -> FixtureChatBackend()
                active != null -> RepositoryChatBackend(env.repository)
                else -> null
            }
        }
        if (backend == null) {
            NoProfileScreen()
            return@BrainTheme
        }
        val controller = rememberChatController(backend, env.hello, env.voice)
        LaunchedEffect(controller) {
            when {
                env.devAutoSend != null -> { controller.newChat(); controller.send(env.devAutoSend) }
                env.devOpenChat != null -> controller.open(env.devOpenChat)
                env.devNewChat -> controller.newChat()
            }
        }
        ChatRoot(controller)
    }
}
