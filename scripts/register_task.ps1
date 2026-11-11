# Registers the 07:30 IST daily refresh. Remove with: Unregister-ScheduledTask -TaskName ShareResearchDaily
$project = Split-Path -Parent $PSScriptRoot
$python = "$env:USERPROFILE\.venvs\share-research\Scripts\python.exe"
$action = New-ScheduledTaskAction -Execute $python -Argument "`"$project\scripts\daily_refresh.py`"" -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At 7:30am
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1)
Register-ScheduledTask -TaskName "ShareResearchDaily" -Action $action -Trigger $trigger -Settings $settings -Description "Daily NSE/BSE share snapshot" -Force
