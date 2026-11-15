#!/usr/bin/env ruby
# Generates ERIChat.xcodeproj (needs the `xcodeproj` gem, which ships with CocoaPods):
#   ruby apps/brain-ios/generate-xcodeproj.rb
# The project is committed too, so a build does not need Ruby; regenerate it when files or settings change.
require 'xcodeproj'
require 'fileutils'

root = File.expand_path(__dir__)
proj_path = File.join(root, 'ERIChat.xcodeproj')
FileUtils.rm_rf(proj_path)
project = Xcodeproj::Project.new(proj_path)
target = project.new_target(:application, 'ERIChat', :ios, '16.0')

group = project.main_group.new_group('ERIChat', 'ERIChat')
target.add_file_references([group.new_file('ERIChatApp.swift')])
group.new_file('Info.plist')   # referenced for the editor only: it is not a bundle resource

# Geist fonts: the same TTFs Android bundles (single source), copied into the app bundle
fonts_dir = '../brain-android/core/designsystem/src/androidMain/res/font'
fonts = project.main_group.new_group('Fonts')
Dir.glob(File.join(root, fonts_dir, '*.ttf')).sort.each do |f|
  ref = fonts.new_file(File.join(fonts_dir, File.basename(f)))
  target.resources_build_phase.add_file_reference(ref)
end

# the Kotlin framework is built first, by Gradle
phase = target.new_shell_script_build_phase('Compile Kotlin')
phase.shell_script = "\"$SRCROOT/scripts/build-kotlin.sh\"\n"
phase.always_out_of_date = '1'
target.build_phases.delete(phase)
target.build_phases.unshift(phase)

target.build_configurations.each do |c|
  s = c.build_settings
  s['PRODUCT_BUNDLE_IDENTIFIER'] = 'io.github.enricof64.eri.chat.ios'
  s['PRODUCT_NAME'] = 'ERI Chat'
  s['GENERATE_INFOPLIST_FILE'] = 'YES'
  s['INFOPLIST_FILE'] = 'ERIChat/Info.plist'   # extra keys (CADisableMinimumFrameDurationOnPhone); the rest is generated
  s['INFOPLIST_KEY_CFBundleDisplayName'] = 'ERI Chat'
  s['INFOPLIST_KEY_UILaunchScreen_Generation'] = 'YES'
  s['INFOPLIST_KEY_UIApplicationSceneManifest_Generation'] = 'YES'
  s['INFOPLIST_KEY_UISupportedInterfaceOrientations_iPhone'] = 'UIInterfaceOrientationPortrait'
  s['INFOPLIST_KEY_NSMicrophoneUsageDescription'] = 'ERI listens when you talk to it.'
  s['MARKETING_VERSION'] = '0.1.0'
  s['CURRENT_PROJECT_VERSION'] = '1'
  s['SWIFT_VERSION'] = '5.0'
  s['TARGETED_DEVICE_FAMILY'] = '1'
  s['ENABLE_USER_SCRIPT_SANDBOXING'] = 'NO'
  s['FRAMEWORK_SEARCH_PATHS'] = '$(inherited) "$(SRCROOT)/../brain-android/app-ios-chat/build/xcode-frameworks/$(CONFIGURATION)/$(SDK_NAME)"'
  s['OTHER_LDFLAGS'] = '$(inherited) -framework ERIChatShared'
  s['CODE_SIGN_STYLE'] = 'Automatic'
  # the Kotlin framework has an arm64 simulator slice only (Apple Silicon Macs)
  s['EXCLUDED_ARCHS[sdk=iphonesimulator*]'] = 'x86_64'
  s['ONLY_ACTIVE_ARCH'] = 'YES'
end
project.save

scheme = Xcodeproj::XCScheme.new
scheme.add_build_target(target)
scheme.set_launch_target(target)
scheme.save_as(proj_path, 'ERIChat', true)
puts "wrote #{proj_path}"
