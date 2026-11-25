package io.github.enricof64.eri.chat.ui

/** The language of the server's labels (templates): Italian or English. */
internal fun studioLang(): String = if (java.util.Locale.getDefault().language == "it") "it" else "en"
