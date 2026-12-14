// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

/** The language of the server's labels (templates): Italian or English. */
fun studioLang(): String = if (deviceLanguage() == "it") "it" else "en"
