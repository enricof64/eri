-- SPDX-License-Identifier: MPL-2.0
-- Turns ON the File Provider switch of a TEST build in System Settings > Login Items & Extensions (a new domain starts userEnabled=false until
-- the person does this once: docs/dev/eri-files-finder.md sections 7 and 11). UI scripting: it runs only from Terminal.app (which has the
-- accessibility grant), never from a plain SSH shell, and it touches nothing but System Settings.
--   osascript Spike/enable-provider.applescript "ERI Files S3"       (the .app file name given as DISPLAY_NAME to build.sh)
on run argv
	set wanted to item 1 of argv
	do shell script "open \"x-apple.systempreferences:com.apple.LoginItems-Settings.extension\""
	delay 3
	tell application "System Events"
		tell process "System Settings"
			set els to entire contents of window 1
			set foundName to false
			repeat with e in els
				try
					if foundName and role of e is "AXButton" then
						click e
						exit repeat
					end if
					if role of e is "AXStaticText" and (value of e as string) is wanted then set foundName to true
				end try
			end repeat
			if not foundName then return "no extension called " & wanted
			delay 3
			set inSheet to false
			set res to "no switch"
			set els2 to entire contents of window 1
			repeat with e in els2
				try
					if role of e is "AXSheet" then set inSheet to true
					if inSheet and role of e is "AXCheckBox" then
						if (value of e) is 0 then click e
						set res to "on"
						exit repeat
					end if
				end try
			end repeat
			delay 1
			try
				repeat with b in (buttons of sheet 1 of window 1)
					if (name of b as string) is "Done" then click b
				end repeat
			end try
			return res
		end tell
	end tell
end run
