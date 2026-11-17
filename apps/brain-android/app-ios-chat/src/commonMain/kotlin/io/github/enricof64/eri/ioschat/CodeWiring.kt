package io.github.enricof64.eri.ioschat

import io.github.enricof64.eri.chatui.code.ApprovalGate
import io.github.enricof64.eri.chatui.code.CodeArea
import io.github.enricof64.eri.chatui.code.CodeController
import io.github.enricof64.eri.chatui.code.FixtureCodeBackend
import io.github.enricof64.eri.chatui.code.RepositoryCodeBackend
import io.github.enricof64.eri.shared.BrainRepository
import kotlinx.coroutines.CoroutineScope

/** ERI Code's side-panel area (kept out of `ChatApp` so the Artifacts module can register its own area beside it). */
internal fun codeArea(repository: BrainRepository, fixture: Boolean, scope: CoroutineScope, gate: ApprovalGate?): CodeArea =
    if (fixture) CodeArea(CodeController(FixtureCodeBackend(), scope, gate = object : ApprovalGate { override suspend fun unlock(title: String) = true }))
    else CodeArea(CodeController(RepositoryCodeBackend(repository), scope, gate = gate))
