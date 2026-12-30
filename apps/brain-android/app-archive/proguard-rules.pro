# R8 rules for the ERI Archive release build (debug builds skip R8).
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
# JNI: the native library exports Java_io_github_enricof64_eri_archive_sync_NativeSync_*, so this object and its external functions keep their names
-keep class io.github.enricof64.eri.archive.sync.NativeSync { *; }
