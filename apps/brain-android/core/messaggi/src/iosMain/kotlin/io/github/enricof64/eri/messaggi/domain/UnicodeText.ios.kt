// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.domain

import platform.Foundation.NSString
import platform.Foundation.decomposedStringWithCanonicalMapping
import platform.Foundation.precomposedStringWithCanonicalMapping

// SPEC 531: to compile on a Mac (NFC and NFD, like java.text.Normalizer.Form.NFC / NFD). No iOS app uses :core:messaggi.
internal actual fun unicodeNfc(s: String): String = (s as NSString).precomposedStringWithCanonicalMapping

internal actual fun unicodeNfd(s: String): String = (s as NSString).decomposedStringWithCanonicalMapping
