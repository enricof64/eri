#!/usr/bin/env ruby
# Generates the Xcode projects of the four iOS apps (needs the `xcodeproj` gem, which ships with CocoaPods):
#   ruby apps/brain-ios/generate-xcodeproj.rb            # every app
#   ruby apps/brain-ios/generate-xcodeproj.rb ERITask    # only the named ones
# One project per app (ERIChat, ERINote, ERITask, ERIBrain .xcodeproj), each built on the Kotlin framework of its Gradle module.
# Only ERIChat.xcodeproj is committed; the others are generated on the Mac (docs/dev/ios-mac-verification.md).
# ERI_SHORTCUTS=0 leaves ERIBrain's AppShortcuts.swift (App Intents, never compiled before the first Mac run) out of the target.
require 'xcodeproj'
require 'fileutils'

root = File.expand_path(__dir__)
shortcuts = ENV['ERI_SHORTCUTS'] != '0'
# ERI_APPLE_TEAM: the Apple Developer team id (10 characters) the apps are signed with. Empty = no team in the project (Xcode
# asks for one), nothing is ever committed. Remote push (SPEC §460) needs the paid program: with a team the apps get
# <App>.entitlements (aps-environment + time-sensitive notifications); ERI_PUSH=1 forces them, ERI_PUSH=0 leaves them out
# (a free Apple account cannot sign the Push Notifications capability).
team = ENV['ERI_APPLE_TEAM'].to_s.strip
abort 'ERI_APPLE_TEAM must be the 10-character team id' unless team.empty? || team.match?(/\A[A-Z0-9]{10}\z/)
push = ENV['ERI_PUSH'] == '1' || (ENV['ERI_PUSH'] != '0' && !team.empty?)

# name/display/bundle/module/framework: one row per app. mic/camera: Info.plist usage texts (nil = the app never asks).
# ldflags: SQLite, because the static Kotlin framework does not carry the store's `-lsqlite3` into the app's link.
# extra: Swift files besides <name>App.swift (ERIBrain: AppShortcuts.swift unless ERI_SHORTCUTS=0; ERIChat: ChatShortcuts.swift, SPEC 400).
# location: NSLocationWhenInUseUsageDescription (nil = never asks). strings: en/it .strings files of the app folder, as localized resources.
APPS = [
  { name: 'ERIChat', display: 'ERI Chat', bundle: 'io.github.enricof64.eri.chat.ios', module: 'app-ios-chat',
    framework: 'ERIChatShared', mic: 'ERI Chat listens when you talk to ERI in a voice conversation, and when you dictate a message.', camera: 'ERI Chat uses the camera to take a photo for a message and to scan the QR code of an invitation to pair with your server.', ldflags: '', extra: ['ChatShortcuts.swift'],
    location: 'ERI Chat reads your location only when you ask something that needs it (for example the weather here or places nearby), and only while the app is open.',
    strings: %w[Localizable.strings AppShortcuts.strings] },
  { name: 'ERINote', display: 'ERI Note', bundle: 'io.github.enricof64.eri.notes.ios', module: 'app-ios-note',
    framework: 'ERINoteShared', mic: 'ERI Note listens when you dictate a note.', camera: 'ERI Note scans the QR code of an invitation to pair with your server.', ldflags: ' -lsqlite3', extra: [] },
  { name: 'ERITask', display: 'ERI Task', bundle: 'io.github.enricof64.eri.tasks.ios', module: 'app-ios-task',
    framework: 'ERITaskShared', mic: 'ERI Task listens when you dictate a task with the orb. The audio goes only to your ERI server.', camera: 'ERI Task scans the QR code of an invitation to pair with your server.', ldflags: ' -lsqlite3', extra: [],
    strings: %w[InfoPlist.strings] },
  { name: 'ERIBrain', display: 'ERI Brain', bundle: 'io.github.enricof64.eri.brain.ios', module: 'app-ios-brain',
    framework: 'ERIBrainShared', mic: 'ERI listens when you talk to it.',
    camera: 'ERI Brain scans the QR code of an invitation to pair with your server.',
    ldflags: ' -lsqlite3', extra: shortcuts ? ['AppShortcuts.swift'] : [],
    # the chat tab is ERI Chat's screen (SPEC 456): the phone tools read the location when asked (weather here, places nearby)
    location: 'ERI Brain reads your location only when you ask something that needs it (for example the weather here or places nearby), and only while the app is open.' },
].freeze

wanted = ARGV.empty? ? APPS.map { |a| a[:name] } : ARGV
unknown = wanted - APPS.map { |a| a[:name] }
abort "unknown app(s): #{unknown.join(', ')}" unless unknown.empty?

APPS.select { |a| wanted.include?(a[:name]) }.each do |app|
  proj_path = File.join(root, "#{app[:name]}.xcodeproj")
  FileUtils.rm_rf(proj_path)
  project = Xcodeproj::Project.new(proj_path)
  target = project.new_target(:application, app[:name], :ios, '16.0')

  group = project.main_group.new_group(app[:name], app[:name])
  target.add_file_references(["#{app[:name]}App.swift", *app[:extra]].map { |f| group.new_file(f) })
  group.new_file('Info.plist')   # referenced for the editor only: it is not a bundle resource
  # Shared Swift (apps/brain-ios/Shared): the APNs delegate every app adapts into its SwiftUI App (SPEC §460)
  shared = project.main_group.new_group('Shared', 'Shared')
  target.add_file_references([shared.new_file('EriPush.swift')])
  if push
    entitlements = File.join(root, app[:name], "#{app[:name]}.entitlements")
    File.write(entitlements, <<~PLIST)
      <?xml version="1.0" encoding="UTF-8"?>
      <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
      <plist version="1.0">
      <dict>
      \t<key>aps-environment</key>
      \t<string>development</string>
      \t<key>com.apple.developer.usernotifications.time-sensitive</key>
      \t<true/>
      </dict>
      </plist>
    PLIST
    group.new_file("#{app[:name]}.entitlements")   # editor only; Xcode switches aps-environment to production when it signs for distribution
  end

  # App Intent titles and Siri phrases: one variant group per .strings file, English and Italian (SPEC 400)
  (app[:strings] || []).each do |name|
    variants = project.new(Xcodeproj::Project::Object::PBXVariantGroup)
    variants.name = name
    variants.source_tree = '<group>'
    group << variants
    %w[en it].each do |lang|
      ref = project.new(Xcodeproj::Project::Object::PBXFileReference)
      ref.name = lang
      ref.path = "#{lang}.lproj/#{name}"
      ref.last_known_file_type = 'text.plist.strings'
      ref.source_tree = '<group>'
      variants << ref
    end
    target.resources_build_phase.add_file_reference(variants)
  end
  project.root_object.known_regions = %w[en it Base]

  # Geist fonts: the same TTFs Android bundles (single source), copied into the app bundle
  fonts_dir = '../brain-android/core/designsystem/src/androidMain/res/font'
  fonts = project.main_group.new_group('Fonts')
  Dir.glob(File.join(root, fonts_dir, '*.ttf')).sort.each do |f|
    ref = fonts.new_file(File.join(fonts_dir, File.basename(f)))
    target.resources_build_phase.add_file_reference(ref)
  end

  # App icon: the active design option (design/icons/README.md: B-orb, dark), flattened (no alpha) into an asset catalog
  kind = app[:name].sub('ERI', '').downcase
  art = File.expand_path("../../design/icons/options/png/B-orb-#{kind}-dark.png", root)
  if File.exist?(art)
    set = File.join(root, app[:name], 'Assets.xcassets', 'AppIcon.appiconset')
    FileUtils.rm_rf(File.join(root, app[:name], 'Assets.xcassets'))
    FileUtils.mkdir_p(set)
    jpg = File.join(set, 'tmp.jpg')
    system('sips', '-s', 'format', 'jpeg', art, '--out', jpg, out: File::NULL, err: File::NULL) &&
      system('sips', '-s', 'format', 'png', jpg, '--out', File.join(set, 'icon-1024.png'), out: File::NULL, err: File::NULL)
    FileUtils.rm_f(jpg)
    File.write(File.join(set, 'Contents.json'), '{"images":[{"filename":"icon-1024.png","idiom":"universal","platform":"ios","size":"1024x1024"}],"info":{"author":"xcode","version":1}}')
    File.write(File.join(root, app[:name], 'Assets.xcassets', 'Contents.json'), '{"info":{"author":"xcode","version":1}}')
    target.resources_build_phase.add_file_reference(group.new_file('Assets.xcassets'))
    app_icon = 'AppIcon'
  end

  # the Kotlin framework is built first, by Gradle
  phase = target.new_shell_script_build_phase('Compile Kotlin')
  phase.shell_script = "\"$SRCROOT/scripts/build-kotlin.sh\" :#{app[:module]}\n"
  phase.always_out_of_date = '1'
  target.build_phases.delete(phase)
  target.build_phases.unshift(phase)

  target.build_configurations.each do |c|
    s = c.build_settings
    s['PRODUCT_BUNDLE_IDENTIFIER'] = app[:bundle]
    s['PRODUCT_NAME'] = app[:display]
    s['GENERATE_INFOPLIST_FILE'] = 'YES'
    s['INFOPLIST_FILE'] = "#{app[:name]}/Info.plist"   # extra keys (CADisableMinimumFrameDurationOnPhone); the rest is generated
    s['INFOPLIST_KEY_CFBundleDisplayName'] = app[:display]
    s['INFOPLIST_KEY_UILaunchScreen_Generation'] = 'YES'
    s['INFOPLIST_KEY_UIApplicationSceneManifest_Generation'] = 'YES'
    s['INFOPLIST_KEY_UISupportedInterfaceOrientations_iPhone'] = 'UIInterfaceOrientationPortrait'
    # iOS 14+ blocks connections to the LAN (Wi-Fi at home, the server) until the person allows "Local Network"; without this text the prompt never appears and requests just time out
    s['INFOPLIST_KEY_NSLocalNetworkUsageDescription'] = "#{app[:display]} connects to your ERI server on your home network."
    s['INFOPLIST_KEY_NSMicrophoneUsageDescription'] = app[:mic] if app[:mic]
    s['INFOPLIST_KEY_NSCameraUsageDescription'] = app[:camera] if app[:camera]
    s['INFOPLIST_KEY_NSLocationWhenInUseUsageDescription'] = app[:location] if app[:location]
    s['MARKETING_VERSION'] = '0.1.0'
    s['CURRENT_PROJECT_VERSION'] = '1'
    s['SWIFT_VERSION'] = '5.0'
    s['TARGETED_DEVICE_FAMILY'] = '1'
    s['ENABLE_USER_SCRIPT_SANDBOXING'] = 'NO'
    s['FRAMEWORK_SEARCH_PATHS'] = "$(inherited) \"$(SRCROOT)/../brain-android/#{app[:module]}/build/xcode-frameworks/$(CONFIGURATION)/$(SDK_NAME)\""
    s['OTHER_LDFLAGS'] = "$(inherited) -framework #{app[:framework]}#{app[:ldflags]}"
    s['CODE_SIGN_STYLE'] = 'Automatic'
    s['DEVELOPMENT_TEAM'] = team unless team.empty?
    s['CODE_SIGN_ENTITLEMENTS'] = "#{app[:name]}/#{app[:name]}.entitlements" if push
    s['ASSETCATALOG_COMPILER_APPICON_NAME'] = app_icon if app_icon
    # the Kotlin framework has an arm64 simulator slice only (Apple Silicon Macs)
    s['EXCLUDED_ARCHS[sdk=iphonesimulator*]'] = 'x86_64'
    s['ONLY_ACTIVE_ARCH'] = 'YES'
  end
  project.save

  scheme = Xcodeproj::XCScheme.new
  scheme.add_build_target(target)
  scheme.set_launch_target(target)
  scheme.save_as(proj_path, app[:name], true)
  puts "wrote #{proj_path}"
end
