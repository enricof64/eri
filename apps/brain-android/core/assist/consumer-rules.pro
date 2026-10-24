# R8 rules of :core:assist, applied to every app that uses it.

# Silero VAD (android-vad) runs on onnxruntime, which reaches its Java classes
# from JNI: R8 must not rename or drop them (Second Brain and ERI Chat).
-keep class ai.onnxruntime.** { *; }
