// ERI Telefono, experimental call recording (SPEC §189.8): a Shizuku UserService that runs
// as the shell user, the only non-root identity Android lets capture call audio.
package io.github.enricof64.eri.phone.recording;

import io.github.enricof64.eri.phone.recording.IRecorderListener;

interface ICallRecorder {
    /** Records into [file] (AAC in MP4, opened read-write by the app). Returns 2 = split, 1 = mixed, -1 = failed. */
    int start(in ParcelFileDescriptor file, IRecorderListener listener) = 1;
    /** Oneway: never blocks the app (G12). */
    oneway void stop() = 2;
    /**
     * SPEC §189.17: opens [uri] (only https://wa.me/<digits>) in [pkg] (only WhatsApp or
     * WhatsApp Business) as Android user [userId] — the Dual Messenger clone, which an app
     * cannot reach from its own user. Returns `am start`'s exit code, -1 = refused.
     */
    int openChatInUser(String uri, String pkg, int userId) = 3;
    /** Oneway: a held call is not recorded (G12). */
    oneway void setPaused(boolean pause) = 4;
    /**
     * SPEC §189.26: Wi-Fi calling of subscription [subId] (ImsMmTelManager, which the shell may
     * use: MODIFY_PHONE_STATE / READ_PRIVILEGED_PHONE_STATE). get: 1 on, 0 off, -1 unknown;
     * set: 0 done, -1 refused.
     */
    int getWifiCalling(int subId) = 5;
    int setWifiCalling(int subId, boolean enabled) = 6;
    /**
     * SPEC §189.27: record a VoIP call of ANOTHER app (Teams, WhatsApp, Meet, Signal…). The
     * shell captures the other side with AudioPlaybackCapture on USAGE_VOICE_COMMUNICATION and
     * the own voice with VOICE_COMMUNICATION, mixed to one track. Returns the CaptureMode code,
     * -1 = failed.
     */
    int startVoip(in ParcelFileDescriptor file, IRecorderListener listener) = 7;
    /**
     * SPEC §189.27: the package of a non-system app recording from a voice-communication source
     * right now (the app on a VoIP call), or null. The shell can read the client package of
     * active recordings, which a normal app cannot.
     */
    String activeVoipApp() = 8;
    /**
     * SPEC §189.30: live levels only, for the orb — the same call sources as [start], read and
     * measured, NEVER written anywhere (there is no file to write to). Refused (-1) while a
     * recording runs (it already sends levels). Returns the CaptureMode code.
     */
    int startMeter(IRecorderListener listener) = 9;
    /** Oneway: the meter stops (also stopped by [start]/[startVoip] and when the call ends). */
    oneway void stopMeter() = 10;
    /**
     * SPEC §189.31: a WhatsApp voice call (VIEW on contacts data row [row], type [mime], in
     * [pkg]) for a call asked from the car, where an app may not start an activity from the
     * background. Only the shapes ShellChat.callAllowed accepts. `am start`'s exit code, -1 = refused.
     */
    int openWhatsAppCall(String row, String mime, String pkg) = 11;
    /** Shizuku's reserved transaction: the service process exits. */
    void destroy() = 16777114;
}
