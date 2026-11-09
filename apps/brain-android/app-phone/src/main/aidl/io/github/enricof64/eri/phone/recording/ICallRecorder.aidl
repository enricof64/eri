// ERI Telefono, experimental call recording (SPEC §188.8): a Shizuku UserService that runs
// as the shell user, the only non-root identity Android lets capture call audio.
package io.github.enricof64.eri.phone.recording;

import io.github.enricof64.eri.phone.recording.IRecorderListener;

interface ICallRecorder {
    /** Records into [file] (AAC in MP4, opened read-write by the app). Returns 2 = split, 1 = mixed, -1 = failed. */
    int start(in ParcelFileDescriptor file, IRecorderListener listener) = 1;
    void stop() = 2;
    /** Shizuku's reserved transaction: the service process exits. */
    void destroy() = 16777114;
}
