// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import platform.Foundation.NSString
import platform.Foundation.decomposedStringWithCanonicalMapping

// SPEC 515: to compile on a Mac (NFD, like java.text.Normalizer.Form.NFD).
internal actual fun decomposeNfd(s: String): String = (s as NSString).decomposedStringWithCanonicalMapping
