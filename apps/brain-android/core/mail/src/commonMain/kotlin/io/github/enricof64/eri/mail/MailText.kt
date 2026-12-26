// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/**
 * Mail text shown as a NAME (subject, sender): removes the characters that let a sender flip or hide what the person reads,
 * U+202A-202E (embedding and override), U+2066-2069 (isolates), U+061C, U+200E/200F (direction marks), U+200B, U+2060, U+FEFF.
 * The zero-width (non-)joiners U+200C/200D stay: emoji sequences and Persian/Indic text need them. Mirrors the web client's
 * `cleanText`; the stored message is never changed.
 */
object MailText {
    private fun spoof(c: Char): Boolean = c in '‪'..'‮' || c in '⁦'..'⁩' ||
        c == '؜' || c == '​' || c == '‎' || c == '‏' || c == '⁠' || c == '﻿'

    fun clean(s: String): String = if (s.none(::spoof)) s else s.filterNot(::spoof)
}
