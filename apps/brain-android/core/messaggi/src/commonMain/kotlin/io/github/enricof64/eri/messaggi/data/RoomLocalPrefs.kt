// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi.data

/**
 * Device-local, per-room metadata that must NEVER sync over Matrix — same reasoning as
 * `ComposerPrefs.channelIdFor`/`setChannelIdFor` (the Android implementation, `SharedPreferencesRoomLocalPrefs`, keeps
 * one `SharedPreferences` row per fact), just a different fact being remembered:
 *
 * - [forceChannelFor]/[setForceChannelFor]: the "Sposta in Canali"/"Togli da Canali" manual
 *   override (feature request: "posso farlo anche a mano io stesso dai settings della chat"). A
 *   personal VIEW preference ("how I want to see this room listed"), not a change to the room
 *   itself — unlike archive (a plain Matrix tag, see `RoomAccumulator`'s own doc), this has no
 *   Matrix-native equivalent and other members/devices have no reason to see it, so there is
 *   nothing to sync. `null` = no override, use the real power-level signal
 *   ([io.github.enricof64.eri.messaggi.domain.isChannelByPowerLevel]).
 * - [muteExpiryAtFor]/[setMuteExpiryAtFor]: the wake-up timestamp for a TIMED mute (8h/1d/1w —
 *   see [io.github.enricof64.eri.messaggi.domain.MuteDuration]'s own doc). The actual silencing
 *   is the Matrix push-rule override (`MatrixApi.setRoomMuteRule`), which is cross-client and has
 *   no expiry of its own; this is purely "when should THIS device ask the server to lift it" —
 *   genuinely local-only, there being no other reasonable place for a one-shot alarm that exists
 *   only to call that same API again later. `null` = no timed mute pending (either never muted,
 *   muted "per sempre", or already expired and cleared).
 *
 * Wiped on sign-out ([clear]) for the same reason [MessaggiDatabase.clear] is: a signed-out
 * device must not keep another session's per-room facts around.
 */
interface RoomLocalPrefs {
    fun forceChannelFor(roomId: String): Boolean?

    fun setForceChannelFor(roomId: String, override: Boolean?)

    /** Every room id with a stored manual override right now, resolved eagerly: callers
     * (`MessaggiViewModel`'s own `channelOverrides` `StateFlow`) do it once at startup and keep the result in memory
     * from then on, updating it incrementally through [setForceChannelFor], never re-scanning. */
    fun allForceChannelOverrides(): Map<String, Boolean>

    fun muteExpiryAtFor(roomId: String): Long?

    fun setMuteExpiryAtFor(roomId: String, expiryAtMillis: Long?)

    /** Every room id with a pending timed-mute expiry right now — `MatrixSyncEngine.checkExpiredMutes`
     * reads this on each foreground sync tick (see that method's own doc on why foreground-only
     * is an honest, stated simplification, not an oversight) to find mutes due to be lifted. */
    fun allMuteExpiries(): Map<String, Long>

    /** Signed out: see this interface's own doc on why nothing here may outlive the session. */
    fun clear()
}
