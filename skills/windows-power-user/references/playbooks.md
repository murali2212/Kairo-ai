# Troubleshooting playbooks

Work top to bottom, stop when fixed, and tell the user what fixed it. Read-only
checks run first; anything that changes the system is explained and confirmed.

## Wi-Fi / internet
1. `system.info` (network) or `netsh wlan show interfaces`: connected? signal %?
2. Airplane mode or Wi-Fi off: `system.toggle` wifi on / airplane off.
3. Connected but no internet: `Test-NetConnection 1.1.1.1 -Port 443` (internet
   reachable?) and `Resolve-DnsName example.com` (DNS?). Only DNS failing:
   `ipconfig /flushdns` (safe, L2 via shell).
4. Other devices also offline: the router or ISP; suggest restarting the router.
5. Only this PC: toggle Wi-Fi off/on; forget and rejoin the network
   (`ms-settings:network-wifi`); then Network reset (`ms-settings:network-status`
   > Network reset) as a last resort: warn that it removes VPNs and saved
   networks and restarts the PC.

## No sound / microphone not working
1. `system.volume` muted? Raise it. Check the output device: `ms-settings:sound`.
2. Wrong device (headphones vs speakers, HDMI monitor): pick the right output
   and input on `ms-settings:sound`; check the app's own device setting.
3. Microphone blocked for apps: `ms-settings:privacy-microphone` (both the main
   switch and "let desktop apps access").
4. `Get-PnpDevice -Class AudioEndpoint` shows errors: run the audio
   troubleshooter (`ms-settings:troubleshoot`); then restart the Windows Audio
   service (`Restart-Service Audiosrv`, admin, confirm).
5. Driver: Device Manager > Sound > Update/Roll back driver (guide with
   `screen-teaching`).

## Bluetooth
1. `system.toggle` bluetooth on; confirm the device is charged and in pairing mode.
2. Already paired but won't connect: remove it in `ms-settings:bluetooth` and
   pair again.
3. `Get-PnpDevice -Class Bluetooth` errors: restart the Bluetooth Support
   Service (`Restart-Service bthserv`, admin, confirm) or toggle airplane mode.
4. Audio stutters: other 2.4 GHz traffic or distance; move closer, disconnect
   unused devices.

## Low disk space
1. `Get-Volume` for free space per drive.
2. Biggest user folders (read-only):
   `Get-ChildItem $env:USERPROFILE -Directory | ForEach-Object { [pscustomobject]@{Name=$_.Name; GB=[math]::Round((Get-ChildItem $_.FullName -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum/1GB,2)} } | Sort GB -Desc`
3. Safe wins: empty Recycle Bin (confirm), Storage Sense temporary files
   (`ms-settings:storagesense`), old Downloads (use `file-organizer` to review
   and move, never auto-delete), `Disk Cleanup` > Clean up system files.
4. Big installers and duplicate videos: list them and let the user choose.

## Slow PC / startup apps
1. Top CPU and memory users (`Get-Process` table) and uptime
   (`(Get-CimInstance Win32_OperatingSystem).LastBootUpTime`); suggest a restart
   if it has been up for weeks.
2. Startup apps: list them (`Get-CimInstance Win32_StartupCommand`) and open
   `ms-settings:startupapps`; turn off only those the user agrees to.
3. Low free disk (< 10%) or RAM pressure: see the disk playbook; close heavy
   browser tabs.
4. Power mode: `ms-settings:powersleep` > Best performance when plugged in.
5. Pending updates or a scan running: check `ms-settings:windowsupdate`.

## Display
Resolution or scaling wrong: `ms-settings:display` (recommended values). Second
monitor missing: Win+P, then Display > Detect. Blurry text: ClearType tuner
(`cttune`). Eye strain: `system.toggle` night_light.

## Printer
`ms-settings:printers`: is it online and default? Clear the queue (open queue >
Cancel all). Restart the Print Spooler (`Restart-Service Spooler`, admin,
confirm). Reinstall from the maker's site only after the user agrees.

## Windows Update stuck
`ms-settings:windowsupdate` > Retry; run the Windows Update troubleshooter;
check free space (needs ~20 GB for feature updates); restart.
