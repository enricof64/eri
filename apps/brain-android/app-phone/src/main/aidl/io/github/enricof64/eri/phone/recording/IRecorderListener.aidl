// ERI Telefono, experimental call recording (SPEC §189.8): the shell-side recorder reports
// to the app. Levels are 0..1 (−60..0 dBFS); in MIXED mode both carry the same value.
package io.github.enricof64.eri.phone.recording;

oneway interface IRecorderListener {
    void onLevels(float you, float them);
    void onStopped(long durationMs, String error);
}
