// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.agents

import java.text.Normalizer

internal actual fun decomposeNfd(s: String): String = Normalizer.normalize(s, Normalizer.Form.NFD)
