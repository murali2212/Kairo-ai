---
name: windows-power-user
description: "Everyday Windows 10/11 PC work done right - open the exact Settings page with ms-settings URIs, run safe read-only PowerShell diagnostics first, and follow troubleshooting playbooks for Wi-Fi and internet, sound and microphone, Bluetooth, low disk space, slow PC and startup apps, display and printer problems, all through Guardian. Use when the user says \"my wifi isn't working\", \"no sound\", \"bluetooth won't connect\", \"my disk is full\", \"PC is slow\", \"turn off startup apps\", \"open display settings\", \"how much RAM do I have\", or asks how to do something in Windows."
license: Apache-2.0
allowed-tools: web.open shell.run system.info system.toggle system.volume system.brightness apps.open apps.list apps.close files.open_folder files.search uia.find screen.capture notify.toast
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: "wifi not working; no internet; no sound; microphone not working; bluetooth won't connect; disk is full; low disk space; pc is slow; computer is slow; startup apps; open settings; display settings; how much ram; windows update; printer not working; battery drain; change my wallpaper; dark mode; windows settings"
  kairo-summary: "Prefer built-in tools (system.toggle/volume/info) and ms-settings: URIs (web.open \"ms-settings:network-wifi\"); diagnose with read-only PowerShell (Get-NetAdapter, Get-PnpDevice, Get-Volume) before any change; every change is explained first and goes through Guardian (shell.run is L2). Playbooks for wifi, audio, bluetooth, disk, startup, slow PC in references/playbooks.md."
---

# Windows power user

## Rules

1. **Built-in tools first:** `system.toggle` (wifi, bluetooth, dark_mode,
   night_light, focus, airplane), `system.volume`, `system.brightness`,
   `system.info` (battery, disk, memory, network). They are fast and undoable.
2. **Open the right page:** `web.open` with an `ms-settings:` URI (list in
   [ms-settings URIs](references/ms-settings.md)). For "guide me", combine with
   `screen-teaching`.
3. **Read before you change.** Diagnose with read-only PowerShell
   (`Get-*`, `Test-*`). Changes (`Set-*`, `Restart-*`, `Remove-*`, registry
   edits, installs) are explained first, one at a time, with how to undo them.
   `shell.run` is L2: Guardian asks the owner each time. Never disable
   Defender, the firewall or UAC; Guardian blocks those (L3).
4. Never delete user files to free space; suggest, and send to the Recycle Bin
   only with a yes.

## Playbooks

Step-by-step troubleshooting for Wi-Fi/internet, sound and microphone,
Bluetooth, disk space, slow PC and startup apps, display, printer and Windows
Update: [playbooks](references/playbooks.md).

## Useful read-only PowerShell

| Question | Command |
|---|---|
| Specs | `Get-ComputerInfo -Property OsName,OsVersion,CsProcessors,CsTotalPhysicalMemory` |
| Disk space | `Get-Volume \| Where-Object DriveLetter \| Select DriveLetter,SizeRemaining,Size` |
| Network | `Get-NetAdapter \| Select Name,Status,LinkSpeed`; `Test-NetConnection 1.1.1.1 -Port 443` |
| Wi-Fi details | `netsh wlan show interfaces` |
| Audio devices | `Get-PnpDevice -Class AudioEndpoint \| Select FriendlyName,Status` |
| Bluetooth | `Get-PnpDevice -Class Bluetooth \| Select FriendlyName,Status` |
| Startup apps | `Get-CimInstance Win32_StartupCommand \| Select Name,Command,Location` |
| Top memory users | `Get-Process \| Sort WorkingSet64 -Desc \| Select -First 10 Name,@{n='MB';e={[int]($_.WorkingSet64/1MB)}}` |
| Battery report | `powercfg /batteryreport /output "$env:USERPROFILE\battery.html"` (writes a file) |
| Recent errors | `Get-WinEvent -LogName System -MaxEvents 30 \| Where Level -le 2` |

Explain results in plain words ("Your C: drive has 3 GB free of 256 GB; the
biggest folders are Downloads and Videos").

## Handy shortcuts to teach

Win+V clipboard history, Win+Shift+S snip, Win+. emoji, Win+Arrow snap,
Win+Ctrl+D new desktop, Ctrl+Shift+Esc Task Manager, Win+X power menu,
Win+I Settings, Win+L lock.
