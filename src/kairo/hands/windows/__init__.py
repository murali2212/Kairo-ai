"""Real Windows driver for Kairo Hands (Win32, COM, WinRT, PowerShell).

Every module here imports cleanly on any OS; Windows APIs and optional
packages are only loaded when a method runs. Build the backend with
:func:`kairo.hands.windows.backend.windows_backend`.
"""
