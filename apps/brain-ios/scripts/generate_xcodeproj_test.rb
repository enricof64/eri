#!/usr/bin/env ruby
# Entitlements of generate-xcodeproj.rb for every ERI_APP_GROUP x ERI_PUSH combination (security audit V7-M1).
#   ruby apps/brain-ios/scripts/generate_xcodeproj_test.rb      (needs the `xcodeproj` gem)
# The script is copied to a temp dir (it writes next to itself) and run for real; the generated plists are parsed.
require 'minitest/autorun'
require 'tmpdir'
require 'fileutils'
require 'open3'
require 'xcodeproj'

class GenerateXcodeprojTest < Minitest::Test
  SCRIPT = File.expand_path('../generate-xcodeproj.rb', __dir__)
  VERSION_FILE = File.expand_path('../VERSION', __dir__)
  SHARED = '$(AppIdentifierPrefix)io.github.enricof64.eri.shared'
  APPS = %w[ERIBrain ERIChat].freeze

  def generate(dir, group:, push:, team: 'ABCDE12345', apps: APPS, extra_env: {})
    FileUtils.cp(SCRIPT, dir)
    FileUtils.cp(VERSION_FILE, dir)
    env = { 'ERI_APPLE_TEAM' => team, 'ERI_APP_GROUP' => group, 'ERI_PUSH' => push }.compact.merge(extra_env)
    out, st = Open3.capture2e(env, 'ruby', File.join(dir, 'generate-xcodeproj.rb'), *apps)
    assert st.success?, out
  end

  def plist(dir, rel)
    path = File.join(dir, rel)
    File.exist?(path) ? Xcodeproj::Plist.read_from_path(path) : nil
  end

  def check_combo(dir, group, push)
    APPS.each do |app|
      host = plist(dir, "#{app}/#{app}.entitlements")
      refute_nil host, "#{app} host entitlements (group=#{group} push=#{push})"
      assert_includes host['keychain-access-groups'], SHARED, "#{app} host lacks the shared Keychain group (group=#{group} push=#{push})"
      if push == '1'
        assert_equal 'development', host['aps-environment']
        assert_equal true, host['com.apple.developer.usernotifications.time-sensitive']
      else
        refute host.key?('aps-environment'), "#{app}: stale aps-environment (group=#{group} push=#{push})"
        refute host.key?('com.apple.developer.usernotifications.time-sensitive')
      end
      if group == '0'
        refute host.key?('com.apple.security.application-groups'), "#{app}: App Group with ERI_APP_GROUP=0"
      elsif app == 'ERIChat'
        assert_equal ['group.io.github.enricof64.eri'], host['com.apple.security.application-groups']
      end
      nse = plist(dir, "NotificationService/#{app}NSE.entitlements")
      if push == '1'
        refute_nil nse, "#{app} NSE entitlements"
        # the NSE reads the token from the SAME group the host writes it to
        assert_equal [SHARED], nse['keychain-access-groups']
        assert_includes host['keychain-access-groups'], nse['keychain-access-groups'].first
      end
    end
  end

  %w[0 1].product(%w[0 1]).each do |group, push|
    define_method("test_group_#{group}_push_#{push}") do
      Dir.mktmpdir do |dir|
        generate(dir, group: group, push: push)
        check_combo(dir, group, push)
      end
    end
  end

  def test_turning_push_off_in_a_later_run_leaves_no_old_keys
    Dir.mktmpdir do |dir|
      generate(dir, group: '1', push: '1')
      assert plist(dir, 'ERIChat/ERIChat.entitlements').key?('aps-environment')
      generate(dir, group: '1', push: '0')
      check_combo(dir, '1', '0')
    end
  end

  def test_no_team_and_no_push_leaves_no_stale_file
    Dir.mktmpdir do |dir|
      generate(dir, group: '1', push: '1')
      generate(dir, group: '1', push: '0', team: '')
      assert_nil plist(dir, 'ERIChat/ERIChat.entitlements')
    end
  end

  def test_signing_setting_points_at_the_file_that_exists
    Dir.mktmpdir do |dir|
      generate(dir, group: '0', push: '1', apps: ['ERIBrain'])
      project = Xcodeproj::Project.open(File.join(dir, 'ERIBrain.xcodeproj'))
      target = project.targets.find { |t| t.name == 'ERIBrain' }
      target.build_configurations.each do |c|
        assert_equal 'ERIBrain/ERIBrain.entitlements', c.build_settings['CODE_SIGN_ENTITLEMENTS']
      end
    end
  end

  # ERI Files has no push or widget: with a team and push on it still gets no aps-environment and no NSE. With the App Group on it
  # has ONE extension, the share extension (spec 1017), and the group entitlement on both.
  def test_files_app_has_only_the_share_extension
    Dir.mktmpdir do |dir|
      generate(dir, group: '1', push: '1', apps: ['ERIFiles'])
      host = plist(dir, 'ERIFiles/ERIFiles.entitlements')
      refute_nil host
      refute host.key?('aps-environment')
      assert_equal ['group.io.github.enricof64.eri'], host['com.apple.security.application-groups']
      assert_equal ['group.io.github.enricof64.eri'], plist(dir, 'ShareExtension/ERIFilesShare.entitlements')['com.apple.security.application-groups']
      assert_nil plist(dir, 'NotificationService/ERIFilesNSE.entitlements')
      project = Xcodeproj::Project.open(File.join(dir, 'ERIFiles.xcodeproj'))
      assert_equal ['ERIFiles', 'ERIFilesShare'], project.targets.map(&:name)
      assert_equal 'io.github.enricof64.eri.files.ios', project.targets.first.build_configurations.first.build_settings['PRODUCT_BUNDLE_IDENTIFIER']
      assert_equal 'io.github.enricof64.eri.files.ios.share', project.targets.last.build_configurations.first.build_settings['PRODUCT_BUNDLE_IDENTIFIER']
    end
  end

  # the Files app without the App Group (the TestFlight line today): no extension, no group
  def test_files_app_without_app_group_has_no_extension
    Dir.mktmpdir do |dir|
      generate(dir, group: '0', push: '0', apps: ['ERIFiles'])
      project = Xcodeproj::Project.open(File.join(dir, 'ERIFiles.xcodeproj'))
      assert_equal ['ERIFiles'], project.targets.map(&:name)
    end
  end

  # ERI Finance: same shape as Files (no push, widget, share extension or NSE) and its own bundle id
  def test_finance_app_has_no_push_widget_or_extensions
    Dir.mktmpdir do |dir|
      generate(dir, group: '1', push: '1', apps: ['ERIFinance'])
      host = plist(dir, 'ERIFinance/ERIFinance.entitlements')
      refute_nil host
      refute host.key?('aps-environment')
      refute host.key?('com.apple.security.application-groups')
      assert_nil plist(dir, 'NotificationService/ERIFinanceNSE.entitlements')
      project = Xcodeproj::Project.open(File.join(dir, 'ERIFinance.xcodeproj'))
      assert_equal ['ERIFinance'], project.targets.map(&:name)
      assert_equal 'io.github.enricof64.eri.finance.ios', project.targets.first.build_configurations.first.build_settings['PRODUCT_BUNDLE_IDENTIFIER']
    end
  end

  # ONE version for the app and every extension: the VERSION file, or ERI_MARKETING_VERSION for a single run
  def versions(dir, app)
    Xcodeproj::Project.open(File.join(dir, "#{app}.xcodeproj")).targets.flat_map do |t|
      t.build_configurations.map { |c| c.build_settings['MARKETING_VERSION'] }
    end.compact.uniq
  end

  def test_version_comes_from_the_version_file_for_every_target
    Dir.mktmpdir do |dir|
      generate(dir, group: '1', push: '0', apps: ['ERIChat'])
      assert_equal [File.read(VERSION_FILE).strip], versions(dir, 'ERIChat')
    end
  end

  def test_env_version_overrides_the_file
    Dir.mktmpdir do |dir|
      generate(dir, group: '1', push: '0', apps: ['ERIChat'], extra_env: { 'ERI_MARKETING_VERSION' => '9.8.7' })
      assert_equal ['9.8.7'], versions(dir, 'ERIChat')
    end
  end

  def test_a_malformed_version_aborts
    Dir.mktmpdir do |dir|
      FileUtils.cp(SCRIPT, dir)
      FileUtils.cp(VERSION_FILE, dir)
      _out, st = Open3.capture2e({ 'ERI_MARKETING_VERSION' => '1.2' }, 'ruby', File.join(dir, 'generate-xcodeproj.rb'), 'ERIChat')
      refute st.success?
    end
  end
end
