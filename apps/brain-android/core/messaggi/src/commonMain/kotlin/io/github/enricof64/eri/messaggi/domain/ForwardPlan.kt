// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

/** A photo, video, voice note, audio, file or location that can be sent again as it is: it still has the
 * `mxc://` file on the homeserver (or the coordinates). A message read from the phone's own SMS/MMS provider never does. */
fun isForwardableMedia(msg: ChatMessage): Boolean = !msg.fromPhone && when (msg.msgtype) {
    "m.image", "m.video", "m.audio", "m.file" -> !msg.mediaUrl.isNullOrBlank()
    "m.location" -> !msg.geoUri.isNullOrBlank()
    else -> false
}

/** Whether Forward has anything to send for [msg]: its text, or its attachment. */
fun canForwardMessage(msg: ChatMessage): Boolean = messageActionText(msg) != null || isForwardableMedia(msg)

sealed interface ForwardItem {
    data class Text(val text: String) : ForwardItem
    data class Media(val message: ChatMessage) : ForwardItem
}

/** What goes to [target], in chat order, and how many attachments it cannot take (reported to the person, never silent). */
data class ForwardPlan(val items: List<ForwardItem>, val skippedAttachments: Int)

/**
 * Plans forwarding [messages] (already in chat order) to [target]. Text goes everywhere. An attachment is
 * re-sent as the same `mxc://` file (no re-upload) to a Matrix chat, with the limits the composer already
 * has: files and locations only on WhatsApp chats (the Google Messages bridge advertises neither). A
 * phone-only SMS chat (`local-sms:`) has no MMS sender in this app, so every attachment is skipped there.
 */
fun planForward(messages: List<ChatMessage>, target: ChatRoom): ForwardPlan {
    val local = io.github.enricof64.eri.messaggi.domain.sms.isLocalRoomId(target.roomId)
    val items = ArrayList<ForwardItem>()
    var skipped = 0
    for (m in messages) {
        val text = messageActionText(m)
        when {
            text != null -> items += ForwardItem.Text(text)
            isForwardableMedia(m) -> if (mediaAllowedOn(m.msgtype, target, local)) items += ForwardItem.Media(m) else skipped++
        }
    }
    return ForwardPlan(items, skipped)
}

private fun mediaAllowedOn(msgtype: String, target: ChatRoom, local: Boolean): Boolean = !local && when (msgtype) {
    "m.file", "m.location" -> target.source == RoomSource.WHATSAPP
    else -> true
}
