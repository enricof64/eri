// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.crews

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

// Crews (brain-assist SPEC §854): teams of agents, a lead and members. The apps list them, start a run, watch each member and
// answer the human gate. The server decides every rule (levels, confirmation, caps); this is only what it sends.

@Serializable
data class CrewSlot(
    val id: String = "",
    val kind: String = "chat",
    val consent: String = "",
    @SerialName("human_gate") val humanGate: Boolean = false,
)

@Serializable
data class CrewFlow(val type: String = "pipeline", val steps: List<String> = emptyList())

/** What a client must do before a run: [needed] = a member would run semi-auto or full-auto, [confirmed] = the person already did. */
@Serializable
data class CrewAutoConfirm(val needed: Boolean = false, val confirmed: Boolean = false)

@Serializable
data class Crew(
    val id: String = "",
    val name: String = "",
    val autonomy: String = "classic",
    val slots: List<CrewSlot> = emptyList(),
    val flow: CrewFlow = CrewFlow(),
    @SerialName("auto_confirm") val autoConfirm: CrewAutoConfirm = CrewAutoConfirm(),
)

@Serializable
data class CrewList(val crews: List<Crew> = emptyList())

@Serializable
data class CrewRunStarted(val job: String = "", val status: String = "queued")

@Serializable
data class CrewMemberState(val state: String = "waiting", val steps: Int = 0, val text: String = "")

@Serializable
data class CrewGate(val slot: String = "", val output: String = "", val since: Double = 0.0)

@Serializable
data class CrewDirect(val slot: String = "", val text: String = "", val reply: String = "")

@Serializable
data class CrewProgress(
    val slots: Map<String, CrewMemberState> = emptyMap(),
    val gate: CrewGate? = null,
    val direct: List<CrewDirect> = emptyList(),
)

@Serializable
data class CrewJob(val status: String = "queued", val result: String = "", val error: String? = null)

@Serializable
data class CrewRun(
    val job: CrewJob = CrewJob(),
    val progress: CrewProgress = CrewProgress(),
    @SerialName("gate_open") val gateOpen: Boolean = false,
)

@Serializable
data class CrewMessageReply(val reply: String = "")

/** One row of the run view. */
data class CrewMemberRow(val id: String, val state: String, val steps: Int, val text: String, val chat: Boolean, val direct: List<CrewDirect>)

object CrewState {
    /** The members in the crew's order, the lead last (the server keys progress by slot id; a member it has not reached is `waiting`). */
    fun rows(crew: Crew, run: CrewRun?): List<CrewMemberRow> {
        val slots = run?.progress?.slots.orEmpty()
        val direct = run?.progress?.direct.orEmpty()
        val members = crew.slots.map { it.id to (it.kind == "chat") } + ("lead" to false)
        return members.map { (id, chat) ->
            val s = slots[id] ?: CrewMemberState()
            CrewMemberRow(id, s.state, s.steps, s.text, chat, direct.filter { it.slot == id })
        }
    }

    fun finished(run: CrewRun?): Boolean = run != null && run.job.status in setOf("done", "failed")

    /** The gate to show: only while the server says it is open. */
    fun gate(run: CrewRun?): CrewGate? = if (run != null && run.gateOpen) run.progress.gate else null

    /** Must the person confirm the automatic levels before a run? */
    fun needsConfirm(crew: Crew): Boolean = crew.autoConfirm.needed && !crew.autoConfirm.confirmed
}
