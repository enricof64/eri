package io.github.enricof64.eri.chat

import android.content.Context
import androidx.annotation.StringRes
import io.github.enricof64.eri.shared.net.ChatErrorInfo
import io.github.enricof64.eri.shared.net.ChatErrorKind
import io.github.enricof64.eri.shared.net.ChatErrorKinds
import io.github.enricof64.eri.shared.net.ChatErrorWhat

/**
 * ERI Chat's errors in the user's language: WHAT failed («Invio del messaggio»), the most likely cause and what to
 * do about it, and the code to quote at the end. The classification is [ChatErrorKinds] (shared with iOS and tested
 * there); here only the words. Never the exception's own text.
 */
object ChatErrorText {
    @StringRes fun causeRes(kind: ChatErrorKind): Int = when (kind) {
        ChatErrorKind.NETWORK -> R.string.error_network
        ChatErrorKind.NETWORK_VPN -> R.string.error_c_network_vpn
        ChatErrorKind.DNS -> R.string.error_c_dns
        ChatErrorKind.TLS -> R.string.error_c_tls
        ChatErrorKind.TIMEOUT -> R.string.error_c_timeout
        ChatErrorKind.AUTH -> R.string.error_auth
        ChatErrorKind.FORBIDDEN -> R.string.error_c_forbidden
        ChatErrorKind.BUDGET -> R.string.error_c_budget
        ChatErrorKind.MODEL_UNAVAILABLE -> R.string.error_c_model_unavailable
        ChatErrorKind.NOT_FOUND -> R.string.error_not_found
        ChatErrorKind.CONFLICT -> R.string.error_c_conflict
        ChatErrorKind.READ_ONLY -> R.string.error_read_only
        ChatErrorKind.TOO_LARGE -> R.string.error_c_too_large
        ChatErrorKind.TOO_MANY_FILES -> R.string.error_c_too_many_files
        ChatErrorKind.FILE_EMPTY -> R.string.error_c_file_empty
        ChatErrorKind.FILE_UNSUPPORTED -> R.string.error_c_file_unsupported
        ChatErrorKind.FILE_NOT_CONFIGURED -> R.string.error_c_file_not_configured
        ChatErrorKind.FILE_INCOMPLETE -> R.string.error_c_file_incomplete
        ChatErrorKind.FILE_REJECTED -> R.string.error_c_file_rejected
        ChatErrorKind.RATE -> R.string.error_c_rate
        ChatErrorKind.BUSY -> R.string.error_c_busy
        ChatErrorKind.CONTEXT_FULL -> R.string.error_c_context_full
        ChatErrorKind.UNAVAILABLE -> R.string.error_c_unavailable
        ChatErrorKind.SERVER_DOWN -> R.string.error_c_server_down
        ChatErrorKind.RESTARTING -> R.string.error_c_restarting
        ChatErrorKind.SERVER -> R.string.error_server
        ChatErrorKind.BAD_REQUEST -> R.string.error_c_bad_request
        ChatErrorKind.UNKNOWN -> R.string.error_c_unknown
    }

    @StringRes fun whatRes(what: ChatErrorWhat): Int = when (what) {
        ChatErrorWhat.SEND -> R.string.error_what_send
        ChatErrorWhat.REGENERATE -> R.string.error_what_regenerate
        ChatErrorWhat.LOAD -> R.string.error_what_load
        ChatErrorWhat.OPEN -> R.string.error_what_open
        ChatErrorWhat.UPLOAD -> R.string.error_what_upload
        ChatErrorWhat.LOGIN -> R.string.error_what_login
        ChatErrorWhat.SAVE -> R.string.error_what_save
        ChatErrorWhat.SHARE -> R.string.error_what_share
    }

    /** «<what>: <cause>» and, on a new line, «(codice: <code>)»; without [what] only the cause. */
    fun text(context: Context, info: ChatErrorInfo, what: ChatErrorWhat? = null, detail: String? = null): String {
        val cause = context.getString(causeRes(info.kind)) + (detail?.let { " ($it)" } ?: "")
        val body = if (what == null) cause
        else context.getString(R.string.error_lead, context.getString(whatRes(what)), cause.replaceFirstChar { it.lowercaseChar() })
        return if (info.code.isBlank()) body else body + "\n" + context.getString(R.string.error_code, info.code)
    }

    /** The server's own note for a failure nobody here has a sentence for: one short line, never just the code or `HTTP n`. */
    fun note(info: ChatErrorInfo, message: String): String? {
        if (info.kind != ChatErrorKind.UNKNOWN && info.kind != ChatErrorKind.BAD_REQUEST) return null
        val m = message.replace(Regex("\\s+"), " ").trim()
        if (m.isEmpty() || m.startsWith("<") || m == info.code || m.startsWith("HTTP ") || m.all { it.isDigit() }) return null
        return if (m.length > 140) m.take(137) + "..." else m
    }

    /** A server error frame's [code] said in words, or null when nobody has a sentence for it (the server's note stays). */
    fun forFrame(context: Context, code: String, what: ChatErrorWhat? = ChatErrorWhat.SEND): String? {
        val info = ChatErrorKinds.ofFrame(code)
        return if (info.kind == ChatErrorKind.UNKNOWN) null else text(context, info, what)
    }
}
