// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.TaskCreate
import io.github.enricof64.eri.shared.net.SectionsApi

/**
 * The calls Chiamate makes (SPEC 604). The list, the detail, «undo the saving», delete and «create the task of a summary» are plain
 * server calls, the same on both apps; what is the phone's (the import of the recordings and its settings) is not here: the host gives
 * it to the screen as a slot.
 */
interface CallsBackend {
    /** False = this backend only reads (the dev fixture): the screen leaves out undo, delete and «create task» instead of showing buttons that do nothing. */
    val canChange: Boolean
    suspend fun calls(limit: Int): List<CallRecord>
    suspend fun call(id: String): CallRecord
    suspend fun undo(id: String): CallRecord
    suspend fun delete(id: String)
    suspend fun addTask(task: TaskCreate)
}

/** The real thing: a [SectionsApi] per call. */
class ApiCallsBackend(private val api: suspend () -> SectionsApi) : CallsBackend {
    override val canChange: Boolean get() = true
    override suspend fun calls(limit: Int) = api().calls(limit)
    override suspend fun call(id: String) = api().callDetail(id)
    override suspend fun undo(id: String) = api().undoCall(id)
    override suspend fun delete(id: String) { api().deleteCall(id) }
    override suspend fun addTask(task: TaskCreate) { api().addTask(task) }
}

/** The same over a plain [SectionsBackend] (the dev fixture, the fakes of the tests): the list only. */
class SectionsCallsBackend(private val b: SectionsBackend) : CallsBackend {
    override val canChange: Boolean get() = false
    override suspend fun calls(limit: Int) = b.calls()
    override suspend fun call(id: String): CallRecord = b.calls().firstOrNull { it.id == id } ?: throw BrainApiException(404, "not_found", "call not found")
    override suspend fun undo(id: String): CallRecord = throw UnsupportedOperationException("read only")
    override suspend fun delete(id: String) = throw UnsupportedOperationException("read only")
    override suspend fun addTask(task: TaskCreate) = throw UnsupportedOperationException("read only")
}
