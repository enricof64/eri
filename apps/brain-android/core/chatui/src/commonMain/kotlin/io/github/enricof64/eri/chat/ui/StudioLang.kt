// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

/** The language of the server's labels (templates): Italian or English. */
fun studioLang(): String = if (deviceLanguage() == "it") "it" else "en"
