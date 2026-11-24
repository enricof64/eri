package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.chatui.shortcuts.ChatLaunchInbox
import io.github.enricof64.eri.chatui.shortcuts.LaunchRequest

// What the App Intents of ERIChat/ChatShortcuts.swift call (SPEC §400). Plain top-level functions, so Swift sees `ChatShortcutsKt.askEri(prompt:)`.

/** «Ask ERI …»: a new chat with [prompt] as its first message. */
fun askEri(prompt: String) = ChatLaunchInbox.post(LaunchRequest(prompt.trim()))

/** «New chat with ERI»: an empty new chat. */
fun startNewEriChat() = ChatLaunchInbox.post(LaunchRequest(""))

/** SPEC §471: a tap on the ERI Chat widget (`eri-chat://new`, `eri-chat://voice`), handed over by the app's `onOpenURL`. True = it was ours. */
fun handleChatLink(url: String): Boolean = when (io.github.enricof64.eri.shared.widgets.WidgetSnapshots.linkTarget(url, "eri-chat")) {
    "new" -> { ChatLaunchInbox.post(LaunchRequest("")); true }
    "voice" -> { ChatLaunchInbox.post(LaunchRequest("", voice = true)); true }
    else -> false
}
