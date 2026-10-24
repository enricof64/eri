# R8 rules for the Second Brain release build (debug builds skip R8).
#
# Native libraries look up Java classes and methods BY NAME from C/C++ (JNI):
# if R8 renames or drops them, the crash comes at runtime, not at build time.
-keep class com.k2fsa.sherpa.onnx.** { *; }
-keep class ai.onnxruntime.** { *; }
-keep class com.google.ai.edge.litertlm.** { *; }

# Optional references from libraries to classes that are not in the APK
# (Ktor/Netty logging, compile-time annotations): not errors.
-dontwarn org.slf4j.**
-dontwarn javax.annotation.**
-dontwarn com.google.errorprone.annotations.**
