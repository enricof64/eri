# R8 rules for the ERI Chat release build (debug builds skip R8).
# Optional references from libraries to classes that are not in the APK.
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
# Room instantiates the generated *_Impl databases (WorkManager's included) by
# reflection through the no-arg constructor: keep it even if a library's rule does not.
-keep class * extends androidx.room.RoomDatabase { <init>(); }
