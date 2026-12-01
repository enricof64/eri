// SPDX-License-Identifier: AGPL-3.0-only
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
    else -> openProject(url) || openWiki(url)
}

/** SPEC §809.5: `eri-chat://project/<pr_id>[?section=…]` opens the project's page in ERI Chat. */
private fun openProject(url: String): Boolean {
    val id = Regex("^eri-chat://project/(pr_[0-9A-HJKMNP-TV-Z]{26})(?:[/?].*)?$").matchEntire(url.trim())?.groupValues?.get(1) ?: return false
    ChatLaunchInbox.post(LaunchRequest("", projectId = id))
    return true
}

/** SPEC §809.5: `eri-chat://wiki/<page id>` belongs to ERI Note's Wiki section: hand the id over to that app (ids only). True = it was one. */
private fun openWiki(url: String): Boolean {
    val id = Regex("^eri-chat://wiki/([0-9A-HJKMNP-TV-Z]{26})/?$").matchEntire(url.trim())?.groupValues?.get(1) ?: return false
    val target = platform.Foundation.NSURL.URLWithString("eri-note://wiki/$id") ?: return false
    platform.UIKit.UIApplication.sharedApplication.openURL(target, emptyMap<Any?, Any?>(), null)
    return true
}
