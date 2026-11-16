require 'fileutils'
require 'xcodeproj'
dir = File.expand_path(ENV['QA_PROJECT'] || '~/eri-ui-qa-project')
FileUtils.mkdir_p("#{dir}/QAUITests")
proj = Xcodeproj::Project.new("#{dir}/QAUITests.xcodeproj")
t = proj.new_target(:ui_test_bundle, 'QAUITests', :ios, '17.0')
t.build_configurations.each { |c| c.build_settings['PRODUCT_BUNDLE_IDENTIFIER']='qa.uitests'; c.build_settings['GENERATE_INFOPLIST_FILE']='YES'; c.build_settings['SWIFT_VERSION']='5.0'; c.build_settings['TEST_TARGET_NAME']=nil; c.build_settings['CODE_SIGNING_ALLOWED']='NO' }
ref = proj.main_group.new_file('QAUITests/QA.swift')
t.add_file_references([ref])
proj.save
scheme = Xcodeproj::XCScheme.new
scheme.add_test_target(t)
scheme.save_as(proj.path, 'QAUITests', true)
