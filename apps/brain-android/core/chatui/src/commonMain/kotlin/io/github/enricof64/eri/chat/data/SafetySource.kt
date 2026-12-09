// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.data

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.safety.SafetyView

/** The person's safety settings (brain-assist SPEC §857) as the screen sees them: a seam so the view model is tested without a server. */
interface SafetySource {
    suspend fun get(): SafetyView
    suspend fun set(field: String, value: Any): SafetyView
}

class ApiSafetySource(private val repository: BrainRepository) : SafetySource {
    override suspend fun get() = repository.safety().get()
    override suspend fun set(field: String, value: Any) = repository.safety().set(field, value)
}

object NoSafetySource : SafetySource {
    override suspend fun get(): SafetyView = SafetyView()
    override suspend fun set(field: String, value: Any): SafetyView = error("no safety settings")
}
