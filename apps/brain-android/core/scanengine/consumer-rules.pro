# R8 rules of :core:scanengine, applied to every app that uses it.
# OpenCV binds its JNI methods by symbol name derived from the Java class name (Java_org_opencv_core_...) and resolves members
# such as Mat.nativeObj by name. The AAR ships no consumer rules, so without these keeps R8 renaming breaks every call at run time.
-keep class org.opencv.** { *; }
-dontwarn org.opencv.**
