# R8 rules for the ERI Note release build (debug builds skip R8).
# Optional references from libraries to classes that are not in the APK.
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
