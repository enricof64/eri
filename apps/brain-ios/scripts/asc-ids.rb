# SPDX-License-Identifier: MPL-2.0
# App Store Connect API helper: list and create App IDs, capabilities and provisioning profiles, WITHOUT the portal. Runs on the Mac (system Ruby,
# no gems). Reads the same ~/.eri-testflight.env as testflight.sh (ERI_ASC_KEY_FILE / ERI_ASC_KEY_ID / ERI_ASC_ISSUER); prints names and ids only,
# never a key. Profiles are written (mode 600) to ~/eri-dev/apple-signing/profiles. The API CANNOT assign an App Group to an App ID: that one
# step stays in the portal (docs/dev/apple-ids-needed.md).
#   ruby asc-ids.rb ids | certs | profiles | devices | caps <bundle resource id>
#   ruby asc-ids.rb create <bundle id> <name>              ensure an App ID (idempotent)
#   ruby asc-ids.rb cap <bundle resource id> <TYPE>        e.g. APP_GROUPS, PUSH_NOTIFICATIONS
#   ruby asc-ids.rb profile <bundle resource id> <name> <TYPE> <cert type regex> [device ids]   e.g. IOS_APP_STORE DISTRIBUTION
#   ruby asc-ids.rb delprofile <name> <TYPE>               (a profile goes INVALID when its App ID changes: delete and recreate it)
#   ruby asc-ids.rb adddev <name> <udid>                   register a Mac (development profiles)
%w[openssl json base64 net/http uri].each{|x| require x}
env = File.read(File.expand_path('~/.eri-testflight.env')).lines.map{|l| l.strip.sub(/^export /,'')}.select{|l| l.include?('=')}.map{|l| k,v=l.split('=',2); [k, v.gsub(/\A["']|["']\z/,'').gsub('$HOME',ENV['HOME']).sub(/\A~/,ENV['HOME'])]}.to_h
kid=env['ERI_ASC_KEY_ID']; iss=env['ERI_ASC_ISSUER']; key=OpenSSL::PKey.read(File.read(env['ERI_ASC_KEY_FILE']))
def b64(s) Base64.urlsafe_encode64(s, padding: false) end
def token(kid,iss,key)
  h=b64({alg:'ES256',kid:kid,typ:'JWT'}.to_json); p=b64({iss:iss,iat:Time.now.to_i,exp:Time.now.to_i+900,aud:'appstoreconnect-v1'}.to_json)
  d=OpenSSL::Digest::SHA256.digest("#{h}.#{p}"); sig=key.dsa_sign_asn1(d); a=OpenSSL::ASN1.decode(sig)
  raw=a.value.map{|i| i.value.to_s(2).rjust(32,"\0")}.join
  "#{h}.#{p}.#{b64(raw)}"
end
def api(method,path,body,tok)
  u=URI("https://api.appstoreconnect.apple.com#{path}"); http=Net::HTTP.new(u.host,443); http.use_ssl=true
  r=Net::HTTPGenericRequest.new(method,!body.nil?,true,u.request_uri,{'Authorization'=>"Bearer #{tok}",'Content-Type'=>'application/json'})
  r.body=body.to_json if body
  res=http.request(r); [res.code.to_i, (JSON.parse(res.body) rescue {})]
end
tok=token(kid,iss,key)
cmd=ARGV[0]
case cmd
when 'ids'
  c,j=api('GET','/v1/bundleIds?limit=200&filter[identifier]=io.github.enricof64.eri',nil,tok)
  puts c; (j['data']||[]).each{|d| puts "#{d['attributes']['identifier']} #{d['attributes']['platform']} #{d['id']}"}
  puts j['errors'].to_json if j['errors']
when 'caps'
  c,j=api('GET',"/v1/bundleIds/#{ARGV[1]}/bundleIdCapabilities",nil,tok); puts c; (j['data']||[]).each{|d| puts d['attributes']['capabilityType']}
when 'certs'
  c,j=api('GET','/v1/certificates?limit=200',nil,tok); puts c; (j['data']||[]).each{|d| puts "#{d['attributes']['certificateType']} #{d['attributes']['displayName']} exp #{d['attributes']['expirationDate']} #{d['id']}"}
  puts j['errors'].to_json if j['errors']
when 'profiles'
  c,j=api('GET','/v1/profiles?limit=200&include=bundleId',nil,tok); puts c; (j['data']||[]).each{|d| a=d['attributes']; puts "#{a['name']} | #{a['profileType']} | #{a['profileState']} | #{a['expirationDate']}"}
  puts j['errors'].to_json if j['errors']
when 'devices'
  c,j=api('GET','/v1/devices?limit=200',nil,tok); puts c; (j['data']||[]).each{|d| a=d['attributes']; puts "#{a['platform']} #{a['deviceClass']} #{a['status']}"}
when 'create'
  # create <bundle id> <name> -> ensure App ID (UNIVERSAL)
  bid=ARGV[1]; name=ARGV[2]
  c,j=api('GET',"/v1/bundleIds?filter[identifier]=#{bid}&limit=50",nil,tok)
  ex=(j['data']||[]).find{|d| d['attributes']['identifier']==bid}
  if ex then puts "exists #{bid} #{ex['id']}" else
    c,j=api('POST','/v1/bundleIds',{data:{type:'bundleIds',attributes:{identifier:bid,name:name,platform:'UNIVERSAL'}}},tok)
    puts "create #{bid} -> #{c} #{(j['data']||{})['id']} #{j['errors'] ? j['errors'].map{|e| e['detail']}.join(';') : ''}"
  end
when 'cap'
  c,j=api('POST','/v1/bundleIdCapabilities',{data:{type:'bundleIdCapabilities',attributes:{capabilityType:ARGV[2]},relationships:{bundleId:{data:{type:'bundleIds',id:ARGV[1]}}}}},tok)
  puts "cap #{ARGV[2]} -> #{c} #{j['errors'] ? j['errors'].map{|e| e['detail']}.join(';') : ''}"
when 'profile'
  # profile <bundle resource id> <name> <type> <certtype-regex> [device ids...]
  certs=api('GET','/v1/certificates?limit=200',nil,tok)[1]['data'].select{|d| d['attributes']['certificateType']=~/#{ARGV[4]}/}
  rel={bundleId:{data:{type:'bundleIds',id:ARGV[1]}},certificates:{data:certs.map{|d|{type:'certificates',id:d['id']}}}}
  devs=ARGV[5..-1]||[]; rel[:devices]={data:devs.map{|d|{type:'devices',id:d}}} unless devs.empty?
  c,j=api('POST','/v1/profiles',{data:{type:'profiles',attributes:{name:ARGV[2],profileType:ARGV[3]},relationships:rel}},tok)
  if c==201
    ext=ARGV[3]=~/^MAC/ ? 'provisionprofile' : 'mobileprovision'
    dir=File.expand_path('~/eri-dev/apple-signing/profiles'); Dir.mkdir(dir) unless Dir.exist?(dir)
    f="#{dir}/#{ARGV[2].gsub(' ','_')}.#{ext}"; File.write(f,Base64.decode64(j['data']['attributes']['profileContent'])); File.chmod(0600,f)
    puts "profile #{ARGV[2]} #{ARGV[3]} -> 201 #{f}"
  else puts "profile #{ARGV[2]} #{ARGV[3]} -> #{c} #{j['errors'] ? j['errors'].map{|e| e['detail']}.join(';') : ''}" end
when 'delprofile'
  c,j=api('GET','/v1/profiles?limit=200',nil,tok)
  (j['data']||[]).select{|d| d['attributes']['name']==ARGV[1] && d['attributes']['profileType']==ARGV[2]}.each{|d| r=api('DELETE',"/v1/profiles/#{d['id']}",nil,tok); puts "delete #{ARGV[1]} -> #{r[0]}"}
when 'adddev'
  c,j=api('POST','/v1/devices',{data:{type:'devices',attributes:{name:ARGV[1],udid:ARGV[2],platform:'MAC_OS'}}},tok)
  puts "device -> #{c} #{(j['data']||{})['id']} #{j['errors'] ? j['errors'].map{|e| e['detail']}.join(';') : ''}"
else
  puts 'usage'
end
