// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.auth

import java.security.MessageDigest
import java.security.SecureRandom

actual fun secureRandomBytes(size: Int): ByteArray = ByteArray(size).also { SecureRandom().nextBytes(it) }

actual fun sha256(data: ByteArray): ByteArray = MessageDigest.getInstance("SHA-256").digest(data)
