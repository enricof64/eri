// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.agents

import java.text.Normalizer

internal actual fun decomposeNfd(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFD)
