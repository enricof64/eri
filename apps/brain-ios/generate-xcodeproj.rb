#!/usr/bin/env ruby
# Generates the Xcode projects of the iOS apps: ERI Chat, Note, Task, Brain, Files and the not yet released ERI Finance
# (needs the `xcodeproj` gem, which ships with CocoaPods):
#   ruby apps/brain-ios/generate-xcodeproj.rb            # every app
#   ruby apps/brain-ios/generate-xcodeproj.rb ERITask    # only the named ones
# One project per app (ERIChat, ERINote, ERITask, ERIBrain, ERIFiles .xcodeproj), each built on the Kotlin framework of its Gradle module.
# Version: apps/brain-ios/VERSION. Only ERIChat.xcodeproj is committed; the others are generated on the Mac (docs/dev/ios-mac-verification.md).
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
# ERI_APS_ENV=production: the aps-environment of the entitlements. A manual App Store / TestFlight signing needs `production`
# (an App Store profile carries it and the signature must match); the default `development` is for Xcode-signed device builds
# (automatic signing rewrites it itself when it signs for distribution). docs/dev/testflight.md.
aps_env = ENV['ERI_APS_ENV'].to_s.strip.empty? ? 'development' : ENV['ERI_APS_ENV'].strip
abort 'ERI_APS_ENV must be development or production' unless %w[development production].include?(aps_env)
# Marketing version (CFBundleShortVersionString) of the app AND its extensions: ONE source, apps/brain-ios/VERSION (X.Y.Z), the same number as
# the Android release of the moment. ERI_MARKETING_VERSION overrides it for one run (the release workflows write the tag's version into VERSION).
# Never type a version into this script: tests/test_ios_version.py fails if ERIChat.xcodeproj disagrees with VERSION.
version_file = File.join(root, 'VERSION')
from_env = ENV['ERI_MARKETING_VERSION'].to_s.strip
MARKETING_VERSION = if !from_env.empty? then from_env
                    elsif File.exist?(version_file) then File.read(version_file).strip
                    else ''
                    end
abort "marketing version must look like 1.2.3 (apps/brain-ios/VERSION or ERI_MARKETING_VERSION), got '#{MARKETING_VERSION}'" unless MARKETING_VERSION.match?(/\A\d+\.\d+\.\d+\z/)

# name/display/bundle/module/framework: one row per app. mic/camera: Info.plist usage texts (nil = the app never asks).
# ldflags: SQLite, because the static Kotlin framework does not carry the store's `-lsqlite3` into the app's link.
# extra: Swift files besides <name>App.swift (ERIBrain: AppShortcuts.swift unless ERI_SHORTCUTS=0; ERIChat: ChatShortcuts.swift, SPEC 400).
# location: NSLocationWhenInUseUsageDescription (nil = never asks). strings: en/it .strings files of the app folder, as localized resources.
APPS = [
  { name: 'ERIChat', display: 'ERI Chat', bundle: 'io.github.enricof64.eri.chat.ios', module: 'app-ios-chat',
    framework: 'ERIChatShared', mic: 'ERI Chat listens when you talk to your assistant in a voice conversation, and when you dictate a message.', camera: 'ERI Chat uses the camera to take a photo for a message and to scan the QR code of an invitation to pair with your server.', ldflags: '', extra: ['ChatShortcuts.swift'],
    location: 'ERI Chat reads your location only when you ask something that needs it (for example the weather here or places nearby), and only while the app is open.',
    strings: %w[Localizable.strings AppShortcuts.strings InfoPlist.strings] },
  { name: 'ERINote', display: 'ERI Note', bundle: 'io.github.enricof64.eri.notes.ios', module: 'app-ios-note',
    framework: 'ERINoteShared', mic: 'ERI Note listens when you dictate a note.', camera: 'ERI Note scans the QR code of an invitation to pair with your server.', ldflags: ' -lsqlite3', extra: [],
    strings: %w[InfoPlist.strings] },
  { name: 'ERITask', display: 'ERI Task', bundle: 'io.github.enricof64.eri.tasks.ios', module: 'app-ios-task',
    framework: 'ERITaskShared', mic: 'ERI Task listens when you dictate a task with the orb. The audio goes only to your ERI server.', camera: 'ERI Task scans the QR code of an invitation to pair with your server.', ldflags: ' -lsqlite3', extra: [],
    strings: %w[InfoPlist.strings] },
  { name: 'ERIBrain', display: 'ERI Brain', bundle: 'io.github.enricof64.eri.brain.ios', module: 'app-ios-brain',
    framework: 'ERIBrainShared', mic: 'ERI listens when you talk to it, and when you record a diary entry.',
    camera: 'ERI Brain scans the QR code of an invitation to pair with your server.',
    ldflags: ' -lsqlite3', extra: shortcuts ? ['AppShortcuts.swift'] : [],
    # the chat tab is ERI Chat's screen (SPEC 456): the phone tools read the location when asked (weather here, places nearby)
    location: 'ERI Brain reads your location only when you ask something that needs it (for example the weather here or places nearby), and only while the app is open.',
    strings: %w[InfoPlist.strings] },
  # ERI Files: no push (the files server sends none), no widget. Two extensions, both on the App Group (registered on the App IDs
  # files.ios, files.ios.share and files.ios.provider; the profiles carry it): the share extension (spec 1017) and the File Provider extension
  # (PROVIDER_APPS below: ERI Files as locations of the Files app, docs/dev/eri-files-ios-provider.md). FileProviderHost.swift is the host
  # side of the second one; it is compiled in with or without the extension (the app calls it), as is the Swift core it shares with the Mac.
  # `push: false` keeps the aps-environment entitlement and the Notification Service Extension out even when ERI_APPLE_TEAM is set.
  { name: 'ERIFiles', display: 'ERI Files', bundle: 'io.github.enricof64.eri.files.ios', module: 'app-ios-files',
    framework: 'ERIFilesShared', mic: nil, camera: 'ERI Files uses the camera to scan paper documents into a PDF and to scan the QR code of an invitation to pair with your server.', ldflags: ' -lsqlite3', extra: ['FileProviderHost.swift'],
    push: false, strings: %w[InfoPlist.strings Localizable.strings] },
  # ERI Finance (docs/dev/eri-finance-app.md): no microphone, no push (balances never go through a notification or an APNs
  # payload; `push: false` leaves aps-environment and the Notification Service Extension out), no share extension, no widget.
  # NSFaceIDUsageDescription lives in ERIFinance/Info.plist: the app lock (IosAppLock, LocalAuthentication) is wired.
  { name: 'ERIFinance', display: 'ERI Finance', bundle: 'io.github.enricof64.eri.finance.ios', module: 'app-ios-finance',
    framework: 'ERIFinanceShared', mic: nil, camera: 'ERI Finance scans the QR code of an invitation to pair with your server.', ldflags: ' -lsqlite3', extra: [],
    push: false, strings: %w[InfoPlist.strings] },
].freeze

# --- App Group + share extensions (SPEC 470) ---
# ERI_APPLE_TEAM (env, the 10-character Apple team id, NEVER written in the repo): when set, the apps and their extensions get
# DEVELOPMENT_TEAM and an .entitlements file with the App Group. Without it nothing is signed with a capability, the project
# builds for the simulator, and the share extensions find no App Group (they say so; the apps see an empty inbox).
TEAM = ENV['ERI_APPLE_TEAM'].to_s.strip
# ERI_APP_GROUP=0: no App Group at all (no entitlement, no extension targets). A FREE Apple account cannot sign the App Groups
# capability, so with a free team id set ERI_APP_GROUP=0 (as ERI_PUSH=0 does for push): the apps then sign as before, without share
# extensions and widgets. Left unset it changes nothing without a team (extensions are built unsigned, which is how CI compiles them).
APP_GROUP_ON = ENV['ERI_APP_GROUP'] != '0'
APP_GROUP = 'group.io.github.enricof64.eri'
# apps that get a share extension (ShareExtension/ShareViewController.swift, one source for all three) -> the kind it serves
SHARE_KINDS = { 'ERIChat' => 'chat', 'ERINote' => 'note', 'ERITask' => 'task', 'ERIFiles' => 'files' }.freeze
# apps that get the File Provider extension (FileProvider/Info.plist; the Swift code is the Mac one, apps/eri-finder). ERI_FILE_PROVIDER=0
# leaves it out (one App ID and profile less). It needs the App Group like the share extension (the document group, and the settings file
# host and extension share), so ERI_APP_GROUP=0 leaves it out too.
PROVIDER_APPS = %w[ERIFiles].freeze
FILE_PROVIDER_ON = ENV['ERI_FILE_PROVIDER'] != '0'
# the Swift core of ERI Files in Finder (apps/eri-finder, Foundation only), compiled here as a static library for the iOS host and its extension
FINDER_SRC = '../eri-finder/Sources'
# the apps whose host carries the App Group (they have an extension to share it with)
def group_app?(app_name)
  SHARE_KINDS.key?(app_name) || PROVIDER_APPS.include?(app_name)
end

# What the apps and the extensions are entitled to. Add capabilities here (one key each): the entitlements files are written from it.
# The App Group only for the apps that have extensions to share with (Brain has none: one capability less to register in the portal).
# SPEC 770: the four apps share one Keychain access group (one login for ERI Brain, Chat, Note and Task). Only the host apps
# get it (extensions never touch the login). The app's own group stays in the list: the tokens saved before the shared group
# live there, and the first entry is the group an item without an explicit group lands in (as it always did).
KEYCHAIN_SHARED_GROUP = 'io.github.enricof64.eri.shared'

# Entitlements of the EXTENSIONS (share, widget): the App Group only. Built from scratch on every run.
def entitlements_hash(app_name)
  ent = {}
  ent['com.apple.security.application-groups'] = [APP_GROUP] if APP_GROUP_ON && group_app?(app_name)
  ent
end

# Entitlements of the HOST app, from scratch on every run and from the flags alone (security audit V7-M1): the shared Keychain
# group follows the TEAM, NOT ERI_APP_GROUP (the Notification Service Extension always gets it, so the host must too, or the NSE
# cannot read the token); the push keys follow ERI_PUSH only (a later run with ERI_PUSH=0 leaves none behind); the App Group
# follows ERI_APP_GROUP. Empty = the app has no entitlements file at all.
def host_entitlements(app_name, push:, aps_env:)
  ent = {}
  if push
    ent['aps-environment'] = aps_env
    ent['com.apple.developer.usernotifications.time-sensitive'] = true
  end
  unless TEAM.empty?
    ent['keychain-access-groups'] = ['$(AppIdentifierPrefix)$(PRODUCT_BUNDLE_IDENTIFIER)', "$(AppIdentifierPrefix)#{KEYCHAIN_SHARED_GROUP}"]
    ent['com.apple.security.application-groups'] = [APP_GROUP] if APP_GROUP_ON && group_app?(app_name)
  end
  ent
end

# Writes [ent] as the whole file: never merged into what is on disk (a key of an earlier run must not survive); an empty hash
# removes a stale file.
def write_entitlements(path, ent)
  if ent.empty?
    FileUtils.rm_f(path)
    return
  end
  FileUtils.mkdir_p(File.dirname(path))
  Xcodeproj::Plist.write_to_path(ent, path)
end

def sign_with_team(target, entitlements_rel)
  return if TEAM.empty?
  target.build_configurations.each do |c|
    c.build_settings['DEVELOPMENT_TEAM'] = TEAM
    c.build_settings['CODE_SIGN_ENTITLEMENTS'] = entitlements_rel
  end
end

# Shared/PrivacyInfo.xcprivacy as a resource of [target] (App Store privacy manifest; every bundle that ships code carries one).
def add_privacy_manifest(project, target)
  shared = project.main_group.children.find { |g| g.display_name == 'Shared' } || project.main_group.new_group('Shared', 'Shared')
  ref = shared.files.find { |f| f.path == 'PrivacyInfo.xcprivacy' } || shared.new_file('PrivacyInfo.xcprivacy')
  target.resources_build_phase.add_file_reference(ref)
end

# apps that have a widget (Widgets/<Name>Widget.swift is the @main of its extension) -> same names as SHARE_KINDS
WIDGET_KINDS = { 'ERIChat' => 'chat', 'ERINote' => 'note', 'ERITask' => 'task' }.freeze

# The WidgetKit extension of [app] (SPEC 471): WidgetCommon.swift + <Name>Widget.swift, no Kotlin; reads the App Group's snapshot.
def add_widget_extension(project, host, app, root)
  kind = WIDGET_KINDS.fetch(app[:name])
  name = "#{app[:name]}Widgets"
  ext = project.new_target(:app_extension, name, :ios, '16.0')
  group = project.main_group.new_group(name, 'Widgets')
  ext.add_file_references([group.new_file('WidgetCommon.swift'), group.new_file("#{app[:name].sub('ERI', '')}Widget.swift")])
  group.new_file("Info-#{kind}.plist")   # for the editor only
  variants = project.new(Xcodeproj::Project::Object::PBXVariantGroup)
  variants.name = 'Localizable.strings'
  variants.source_tree = '<group>'
  group << variants
  %w[en it].each do |lang|
    ref = project.new(Xcodeproj::Project::Object::PBXFileReference)
    ref.name = lang
    ref.path = "#{lang}.lproj/Localizable.strings"
    ref.last_known_file_type = 'text.plist.strings'
    ref.source_tree = '<group>'
    variants << ref
  end
  ext.resources_build_phase.add_file_reference(variants)
  add_privacy_manifest(project, ext)

  ext.build_configurations.each do |c|
    s = c.build_settings
    s['PRODUCT_BUNDLE_IDENTIFIER'] = "#{app[:bundle]}.widgets"
    s['PRODUCT_NAME'] = '$(TARGET_NAME)'
    s['GENERATE_INFOPLIST_FILE'] = 'YES'
    s['INFOPLIST_FILE'] = "Widgets/Info-#{kind}.plist"
    s['INFOPLIST_KEY_CFBundleDisplayName'] = app[:display]
    s['MARKETING_VERSION'] = MARKETING_VERSION
    s['CURRENT_PROJECT_VERSION'] = '1'
    s['SWIFT_VERSION'] = '5.0'
    s['TARGETED_DEVICE_FAMILY'] = '1,2'
    s['SKIP_INSTALL'] = 'YES'
    s['APPLICATION_EXTENSION_API_ONLY'] = 'YES'
    s['LD_RUNPATH_SEARCH_PATHS'] = '$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks'
    s['CODE_SIGN_STYLE'] = 'Automatic'
  end
  sign_with_team(ext, "Widgets/#{name}.entitlements")
  write_entitlements(File.join(root, 'Widgets', "#{name}.entitlements"), entitlements_hash(app[:name])) unless TEAM.empty?

  host.add_dependency(ext)
  embed = host.copy_files_build_phases.find { |p| p.name == 'Embed Foundation Extensions' } || host.new_copy_files_build_phase('Embed Foundation Extensions').tap { |p| p.dst_subfolder_spec = '13' }
  file = embed.add_file_reference(ext.product_reference)
  file.settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }
  ext
end

# WidgetBridge.swift (Shared/) in the host app: Kotlin cannot call WidgetCenter, Swift reloads the timelines for it (SPEC 471).
def add_widget_bridge(project, host)
  shared = project.main_group.children.find { |g| g.display_name == 'Shared' } || project.main_group.new_group('Shared', 'Shared')
  host.add_file_references([shared.new_file('WidgetBridge.swift')])
end

# The Share extension target of [app] (ShareExtension/Info-<kind>.plist has the NSExtension dictionary and the activation rule).
def add_share_extension(project, host, app, root)
  kind = SHARE_KINDS.fetch(app[:name])
  name = "#{app[:name]}Share"
  ext = project.new_target(:app_extension, name, :ios, '16.0')
  group = project.main_group.new_group(name, 'ShareExtension')
  ext.add_file_references([group.new_file('ShareViewController.swift')])
  group.new_file("Info-#{kind}.plist")   # for the editor only
  variants = project.new(Xcodeproj::Project::Object::PBXVariantGroup)
  variants.name = 'Localizable.strings'
  variants.source_tree = '<group>'
  group << variants
  %w[en it].each do |lang|
    ref = project.new(Xcodeproj::Project::Object::PBXFileReference)
    ref.name = lang
    ref.path = "#{lang}.lproj/Localizable.strings"
    ref.last_known_file_type = 'text.plist.strings'
    ref.source_tree = '<group>'
    variants << ref
  end
  ext.resources_build_phase.add_file_reference(variants)
  add_privacy_manifest(project, ext)

  ext.build_configurations.each do |c|
    s = c.build_settings
    s['PRODUCT_BUNDLE_IDENTIFIER'] = "#{app[:bundle]}.share"
    s['PRODUCT_NAME'] = '$(TARGET_NAME)'
    s['GENERATE_INFOPLIST_FILE'] = 'YES'
    s['INFOPLIST_FILE'] = "ShareExtension/Info-#{kind}.plist"
    s['INFOPLIST_KEY_CFBundleDisplayName'] = app[:display]
    s['MARKETING_VERSION'] = MARKETING_VERSION
    s['CURRENT_PROJECT_VERSION'] = '1'
    s['SWIFT_VERSION'] = '5.0'
    s['TARGETED_DEVICE_FAMILY'] = '1,2'
    s['SKIP_INSTALL'] = 'YES'
    s['APPLICATION_EXTENSION_API_ONLY'] = 'YES'
    s['LD_RUNPATH_SEARCH_PATHS'] = '$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks'
    s['CODE_SIGN_STYLE'] = 'Automatic'
  end
  sign_with_team(ext, "ShareExtension/#{name}.entitlements")
  write_entitlements(File.join(root, 'ShareExtension', "#{name}.entitlements"), entitlements_hash(app[:name])) unless TEAM.empty?

  # the host embeds the extension (PlugIns) and builds it first
  host.add_dependency(ext)
  embed = host.new_copy_files_build_phase('Embed Foundation Extensions')
  embed.dst_subfolder_spec = '13'
  file = embed.add_file_reference(ext.product_reference)
  file.settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }
  ext
end

# The Notification Service Extension of [app] (SPEC 792): NotificationService/NotificationService.swift, one source for the four apps.
# It confirms the delivery to the server and reconciles the lock screen when a push arrives, reading the login the apps leave in the shared
# Keychain group. Entitlement: that Keychain group only (no App Group, no push capability: an extension never registers for push).
def add_nse_extension(project, host, app, root)
  name = "#{app[:name]}NSE"
  ext = project.new_target(:app_extension, name, :ios, '16.0')
  group = project.main_group.new_group(name, 'NotificationService')
  ext.add_file_references([group.new_file('NotificationService.swift')])
  group.new_file('Info.plist')   # for the editor only
  add_privacy_manifest(project, ext)

  ext.build_configurations.each do |c|
    s = c.build_settings
    s['PRODUCT_BUNDLE_IDENTIFIER'] = "#{app[:bundle]}.nse"
    s['PRODUCT_NAME'] = '$(TARGET_NAME)'
    s['GENERATE_INFOPLIST_FILE'] = 'YES'
    s['INFOPLIST_FILE'] = 'NotificationService/Info.plist'
    s['INFOPLIST_KEY_CFBundleDisplayName'] = app[:display]
    s['MARKETING_VERSION'] = MARKETING_VERSION
    s['CURRENT_PROJECT_VERSION'] = '1'
    s['SWIFT_VERSION'] = '5.0'
    s['TARGETED_DEVICE_FAMILY'] = '1,2'
    s['SKIP_INSTALL'] = 'YES'
    s['APPLICATION_EXTENSION_API_ONLY'] = 'YES'
    s['LD_RUNPATH_SEARCH_PATHS'] = '$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks'
    s['CODE_SIGN_STYLE'] = 'Automatic'
  end
  sign_with_team(ext, "NotificationService/#{name}.entitlements")
  unless TEAM.empty?
    path = File.join(root, 'NotificationService', "#{name}.entitlements")
    FileUtils.mkdir_p(File.dirname(path))
    write_entitlements(path, { 'keychain-access-groups' => ["$(AppIdentifierPrefix)#{KEYCHAIN_SHARED_GROUP}"] })
  end

  host.add_dependency(ext)
  embed = host.new_copy_files_build_phase('Embed Notification Service')
  embed.dst_subfolder_spec = '13'
  file = embed.add_file_reference(ext.product_reference)
  file.settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }
  ext
end

# ERIFilesCore (apps/eri-finder/Sources/ERIFilesCore) as a static library: the module the Mac extension imports, so its sources compile here
# unchanged. Linked into the host (FileProviderHost.swift) and the extension; Foundation and Security only, no Kotlin.
def add_finder_core(project)
  name = 'ERIFilesCore'
  lib = project.new_target(:static_library, name, :ios, '16.0')
  group = project.main_group.new_group(name, "#{FINDER_SRC}/ERIFilesCore")
  Dir.glob(File.join(__dir__, FINDER_SRC, 'ERIFilesCore', '*.swift')).sort.each { |f| lib.add_file_references([group.new_file(File.basename(f))]) }
  lib.build_configurations.each do |c|
    s = c.build_settings
    s['PRODUCT_NAME'] = name
    s['PRODUCT_MODULE_NAME'] = name
    s['SWIFT_VERSION'] = '5.0'
    s['SKIP_INSTALL'] = 'YES'
    s['APPLICATION_EXTENSION_API_ONLY'] = 'YES'
    s['TARGETED_DEVICE_FAMILY'] = '1,2'
    s['EXCLUDED_ARCHS[sdk=iphonesimulator*]'] = 'x86_64'
    s['ONLY_ACTIVE_ARCH'] = 'YES'
    s['CODE_SIGN_STYLE'] = 'Automatic'
  end
  lib
end

def link_finder_core(target, lib)
  target.add_dependency(lib)
  target.frameworks_build_phase.add_file_reference(lib.product_reference)
  target.build_configurations.each { |c| c.build_settings['SWIFT_INCLUDE_PATHS'] = '$(inherited) $(BUILT_PRODUCTS_DIR)' }
end

# Where host and extension find each other (Info.plist keys ERIFinderAppGroup / ERIFinderKeychainGroup, read by Connection.swift): the App
# Group and the shared Keychain group with the team prefix. Build settings filled from ERI_APPLE_TEAM, so no team id is in a committed file;
# empty without a team or with ERI_APP_GROUP=0 (the host then skips the locations, the extension answers "not signed in").
def set_provider_groups(target)
  on = !TEAM.empty? && APP_GROUP_ON
  target.build_configurations.each do |c|
    c.build_settings['ERI_APP_GROUP_ID'] = on ? APP_GROUP : ''
    c.build_settings['ERI_KEYCHAIN_GROUP'] = on ? "#{TEAM}.#{KEYCHAIN_SHARED_GROUP}" : ''
  end
end

# The File Provider extension of [app]: the Mac extension's two files (ERIFilesExtension.swift, Provider.swift) on top of ERIFilesCore.
# Entitlements: the App Group (document group and shared settings) and the shared Keychain group (the token the host stores). NEVER the
# File Provider testing mode (com.apple.developer.fileprovider.testing-mode): development only, and not in a release build.
def add_file_provider_extension(project, host, app, root, core)
  name = "#{app[:name]}Provider"
  ext = project.new_target(:app_extension, name, :ios, '17.0')
  src = project.main_group.new_group("#{name}Sources", "#{FINDER_SRC}/ERIFilesProvider")
  ext.add_file_references(%w[ERIFilesExtension.swift Provider.swift].map { |f| src.new_file(f) })
  group = project.main_group.new_group(name, 'FileProvider')
  group.new_file('Info.plist')   # for the editor only
  add_privacy_manifest(project, ext)
  link_finder_core(ext, core)
  set_provider_groups(ext)

  ext.build_configurations.each do |c|
    s = c.build_settings
    s['PRODUCT_BUNDLE_IDENTIFIER'] = "#{app[:bundle]}.provider"
    s['PRODUCT_NAME'] = '$(TARGET_NAME)'
    s['GENERATE_INFOPLIST_FILE'] = 'YES'
    s['INFOPLIST_FILE'] = 'FileProvider/Info.plist'
    # the name of the locations in the Files app
    s['INFOPLIST_KEY_CFBundleDisplayName'] = app[:display]
    s['MARKETING_VERSION'] = MARKETING_VERSION
    s['CURRENT_PROJECT_VERSION'] = '1'
    s['SWIFT_VERSION'] = '5.0'
    s['TARGETED_DEVICE_FAMILY'] = '1,2'
    s['SKIP_INSTALL'] = 'YES'
    s['APPLICATION_EXTENSION_API_ONLY'] = 'YES'
    s['LD_RUNPATH_SEARCH_PATHS'] = '$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks'
    s['EXCLUDED_ARCHS[sdk=iphonesimulator*]'] = 'x86_64'
    s['CODE_SIGN_STYLE'] = 'Automatic'
  end
  sign_with_team(ext, "FileProvider/#{name}.entitlements")
  unless TEAM.empty?
    write_entitlements(File.join(root, 'FileProvider', "#{name}.entitlements"),
                       { 'com.apple.security.application-groups' => [APP_GROUP],
                         'keychain-access-groups' => ["$(AppIdentifierPrefix)#{KEYCHAIN_SHARED_GROUP}"] })
  end

  host.add_dependency(ext)
  embed = host.copy_files_build_phases.find { |p| p.name == 'Embed Foundation Extensions' } || host.new_copy_files_build_phase('Embed Foundation Extensions').tap { |p| p.dst_subfolder_spec = '13' }
  file = embed.add_file_reference(ext.product_reference)
  file.settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }
  ext
end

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
  add_privacy_manifest(project, target)
  app_push = push && app.fetch(:push, true)
  host_ent = host_entitlements(app[:name], push: app_push, aps_env: aps_env)
  host_ent_path = File.join(root, app[:name], "#{app[:name]}.entitlements")
  write_entitlements(host_ent_path, host_ent)
  # editor only; Xcode switches aps-environment to production when it signs for distribution
  group.new_file("#{app[:name]}.entitlements") unless host_ent.empty?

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
    # iPad: every orientation (a multitasking-capable app must offer all four); the layout adapts to the width, see core/designsystem AdaptiveWidth
    s['INFOPLIST_KEY_UISupportedInterfaceOrientations_iPad'] = 'UIInterfaceOrientationPortrait UIInterfaceOrientationPortraitUpsideDown UIInterfaceOrientationLandscapeLeft UIInterfaceOrientationLandscapeRight'
    # iOS 14+ blocks connections to the LAN (Wi-Fi at home, the server) until the person allows "Local Network"; without this text the prompt never appears and requests just time out
    s['INFOPLIST_KEY_NSLocalNetworkUsageDescription'] = "#{app[:display]} connects to your ERI server on your home network."
    s['INFOPLIST_KEY_NSMicrophoneUsageDescription'] = app[:mic] if app[:mic]
    s['INFOPLIST_KEY_NSCameraUsageDescription'] = app[:camera] if app[:camera]
    s['INFOPLIST_KEY_NSLocationWhenInUseUsageDescription'] = app[:location] if app[:location]
    s['MARKETING_VERSION'] = MARKETING_VERSION
    s['CURRENT_PROJECT_VERSION'] = '1'
    s['SWIFT_VERSION'] = '5.0'
    s['TARGETED_DEVICE_FAMILY'] = '1,2'
    s['ENABLE_USER_SCRIPT_SANDBOXING'] = 'NO'
    s['FRAMEWORK_SEARCH_PATHS'] = "$(inherited) \"$(SRCROOT)/../brain-android/#{app[:module]}/build/xcode-frameworks/$(CONFIGURATION)/$(SDK_NAME)\""
    s['OTHER_LDFLAGS'] = "$(inherited) -framework #{app[:framework]}#{app[:ldflags]}"
    s['CODE_SIGN_STYLE'] = 'Automatic'
    s['DEVELOPMENT_TEAM'] = team unless team.empty?
    s['CODE_SIGN_ENTITLEMENTS'] = "#{app[:name]}/#{app[:name]}.entitlements" unless host_ent.empty?
    s['ASSETCATALOG_COMPILER_APPICON_NAME'] = app_icon if app_icon
    # the Kotlin framework has an arm64 simulator slice only (Apple Silicon Macs)
    s['EXCLUDED_ARCHS[sdk=iphonesimulator*]'] = 'x86_64'
    s['ONLY_ACTIVE_ARCH'] = 'YES'
  end
  if PROVIDER_APPS.include?(app[:name])
    # the host side (FileProviderHost.swift) and the core are always compiled in: the app calls them; only the extension is optional
    core = add_finder_core(project)
    link_finder_core(target, core)
    set_provider_groups(target)
  end
  if APP_GROUP_ON
    add_share_extension(project, target, app, root) if SHARE_KINDS.key?(app[:name])
    add_widget_extension(project, target, app, root) if WIDGET_KINDS.key?(app[:name])
    add_file_provider_extension(project, target, app, root, core) if PROVIDER_APPS.include?(app[:name]) && FILE_PROVIDER_ON
  end
  # SPEC 792: with push on, the Notification Service Extension (ERI_NSE=0 leaves it out: one App ID and profile less to create)
  add_nse_extension(project, target, app, root) if app_push && ENV['ERI_NSE'] != '0'
  # the apps call WidgetBridge from their SwiftUI App: it is compiled in with or without the extensions
  add_widget_bridge(project, target) if WIDGET_KINDS.key?(app[:name])
  project.save

  scheme = Xcodeproj::XCScheme.new
  scheme.add_build_target(target)
  scheme.set_launch_target(target)
  scheme.save_as(proj_path, app[:name], true)
  puts "wrote #{proj_path}"
end
