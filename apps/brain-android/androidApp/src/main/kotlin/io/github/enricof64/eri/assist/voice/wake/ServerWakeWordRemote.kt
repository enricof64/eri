// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.assist.voice.wake

import io.github.enricof64.eri.shared.assist.voice.wake.RemoteWake
import io.github.enricof64.eri.shared.assist.voice.wake.VersionConflict
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordProfile
import io.github.enricof64.eri.shared.assist.voice.wake.WakeWordRemote
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.VoiceProfileRead
import io.github.enricof64.eri.shared.net.WakeWordSpecWire

/** The wake-word half of the voice-profile document on the signed-in person's server. */
class ServerWakeWordRemote(
    /** The signed-in profile's API client, or null when signed out. */
    private val api: suspend () -> SectionsApi?,
) : WakeWordRemote {
    private suspend fun a(): SectionsApi = api() ?: throw BrainApiException(0, "signed_out", "signed_out") // i18n-ok: internal, never shown

    override suspend fun fetch(since: Long?): RemoteWake = when (val r = a().voiceProfileDoc(since)) {
        is VoiceProfileRead.Doc -> RemoteWake.Doc(r.doc.version, r.doc.wakeWord?.let { WakeWordProfile.fromWire(it) })
        is VoiceProfileRead.NotModified -> RemoteWake.NotModified(r.version)
        is VoiceProfileRead.None -> RemoteWake.None(r.version)
    }

    override suspend fun put(profile: WakeWordProfile, ifMatch: Long?): Long = write(profile.toWire(), ifMatch)

    override suspend fun clear(ifMatch: Long?): Long = write(null, ifMatch)

    private suspend fun write(w: io.github.enricof64.eri.shared.net.WakeWordWire?, ifMatch: Long?): Long = try {
        a().putWakeWordHalf(w, ifMatch).version
    } catch (e: BrainApiException) {
        if (e.status == 412 || e.status == 428) throw VersionConflict() else throw e
    }

    override suspend fun spec(): WakeWordSpecWire? = a().wakeWordSpec()
}
