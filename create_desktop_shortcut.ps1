$WshShell = New-Object -ComObject WScript.Shell
$Desktop = [Environment]::GetFolderPath("Desktop")
$Shortcut = $WshShell.CreateShortcut("$Desktop\Project Echo.lnk")
$Shortcut.TargetPath = "$PSScriptRoot\.venv\Scripts\pythonw.exe"
$Shortcut.Arguments = "`"$PSScriptRoot\desktop_app.py`""
$Shortcut.WorkingDirectory = $PSScriptRoot
$Shortcut.Description = "Project Echo - AI Organizational Memory App"
$Shortcut.Save()
Write-Host "Created Desktop shortcut: $Desktop\Project Echo.lnk"
