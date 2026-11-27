package io.github.enricof64.eri.iosbrain

import io.github.enricof64.eri.brainshell.work.WorkHost
import platform.Foundation.NSURL
import platform.UIKit.UIApplication

/**
 * What the Lavoro screens ask of iOS (SPEC 681). Slice 1 gives only the browser: an http(s) address is opened in Safari
 * (`httpsOnly` = the links the server sends for the settings). Chats, ERI Code, file pickers, attachments and the web views stay
 * at the defaults of [WorkHost] («the platform has none»: the screens hide or refuse them) until their own slices.
 */
class IosWorkHost : WorkHost {
    override fun openWeb(url: String?, httpsOnly: Boolean) {
        val u = url?.trim().orEmpty()
        val ok = u.startsWith("https://", ignoreCase = true) || (!httpsOnly && u.startsWith("http://", ignoreCase = true))
        if (!ok) return
        val target = NSURL.URLWithString(u) ?: return
        UIApplication.sharedApplication.openURL(target, emptyMap<Any?, Any?>(), null)
    }
}
