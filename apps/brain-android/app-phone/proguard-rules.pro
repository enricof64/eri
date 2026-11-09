# R8 rules for the ERI Telefono release build (debug builds skip R8).
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**

# Shizuku starts the recorder UserService BY NAME, with a (Context) constructor:
# nothing in the app calls it, so R8 must keep it (SPEC §189.8).
-keep class io.github.enricof64.eri.phone.recording.CallRecorderService { <init>(android.content.Context); *; }
