# Put a Chess Lens shortcut on the desktop. It starts the app without a terminal window.
param([string]$Folder = [Environment]::GetFolderPath('Desktop'))
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Folder 'Chess Lens.lnk'))
$link.TargetPath = Join-Path $root '.venv\Scripts\pythonw.exe'
$link.Arguments = '"' + (Join-Path $root 'run.py') + '"'
$link.WorkingDirectory = $root
$link.Description = 'Chess Lens'
$icon = Join-Path $root 'assets\pieces\chess-lens.ico'
if (Test-Path $icon) { $link.IconLocation = $icon }
$link.Save()
