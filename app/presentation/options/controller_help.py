"""Localized controller method reference, independent from the option layout."""

from PySide6.QtCore import QCoreApplication


def describe_method(category: str, method_key: str) -> str:
    """Localized help for controller capture/input methods (UI source strings are English)."""
    if not method_key:
        return QCoreApplication.translate(
            "ControllerSettingWidget", "(No description for this method.)"
        )

    if category == "win32_input":
        return _win32_input(method_key)
    if category == "win32_screencap":
        return _win32_screencap(method_key)
    if category == "adb_screencap":
        return _adb_screencap(method_key)
    if category == "adb_input":
        return _adb_input(method_key)
    return QCoreApplication.translate(
        "ControllerSettingWidget", "(No description for this category.)"
    )


def _win32_input(k: str) -> str:
    if k == "Seize":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Injects input on the target window thread; closest to real mouse/keyboard.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: Yes (continuous capture of the window input queue).\n"
            + "Compatibility: High.\n"
            + "Admin rights: Usually not required; match elevation if the target runs elevated.",
        )
    if k == "SendMessage":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Synchronously posts window messages via SendMessage.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium; some games/anti-cheat ignore synthetic messages.\n"
            + "Admin rights: Often depends on the target process (elevated targets need an elevated client).",
        )
    if k == "PostMessage":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Asynchronously posts window messages via PostMessage.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium; some games/anti-cheat ignore synthetic messages.\n"
            + "Admin rights: Often depends on the target process (elevated targets need an elevated client).",
        )
    if k == "LegacyEvent":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Legacy event-injection path.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: Yes.\n"
            + "Compatibility: Low.\n"
            + "Admin rights: Usually not required; depends on the target process.",
        )
    if k == "PostThreadMessage":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Posts messages to the window's owning thread.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Low.\n"
            + "Admin rights: Often depends on the target process.",
        )
    if k == "SendMessageWithCursorPos":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Briefly moves the cursor to the target point, sends the message, then restores the cursor.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: Brief cursor movement.\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Often depends on the target process.",
        )
    if k == "PostMessageWithCursorPos":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Briefly moves the cursor to the target point, sends the message, then restores the cursor.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: Brief cursor movement.\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Often depends on the target process.",
        )
    if k == "SendMessageWithWindowPos":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Briefly moves the window so the target aligns with the current cursor, sends the message, then restores the window.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: No (the window moves, not the cursor).\n"
            + "Compatibility: Medium; may fail for fullscreen or locked-layout games.\n"
            + "Admin rights: Often depends on the target process.",
        )
    if k == "PostMessageWithWindowPos":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Briefly moves the window so the target aligns with the current cursor, sends the message, then restores the window.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: No (the window moves, not the cursor).\n"
            + "Compatibility: Medium; may fail for fullscreen or locked-layout games.\n"
            + "Admin rights: Often depends on the target process.",
        )
    return QCoreApplication.translate(
        "ControllerSettingWidget", "(No description for this method.)"
    )


def _win32_screencap(k: str) -> str:
    if k == "GDI":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: GDI capture of the window client area.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Usually not required.\n"
            + "Background: Often fails while minimized.",
        )
    if k == "FramePool":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Windows.Graphics.Capture (Windows 10 1903+).\n"
            + "Speed: Very fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Usually not required.\n"
            + "Background: Better for pseudo-minimized / quasi-background capture.",
        )
    if k == "DXGI_DesktopDup":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: DXGI desktop duplication (full screen) then crop.\n"
            + "Speed: Very fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Lower (drivers / multi-GPU sensitive).\n"
            + "Admin rights: Usually not required.\n"
            + "Background: Full-screen duplication; not window-exclusive.",
        )
    if k == "DXGI_DesktopDup_Window":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Desktop duplication cropped to the window region.\n"
            + "Speed: Very fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Lower.\n"
            + "Admin rights: Usually not required.",
        )
    if k == "PrintWindow":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Capture via PrintWindow and related paths.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Usually not required.\n"
            + "Background: Friendlier to pseudo-minimized scenarios.",
        )
    if k == "ScreenDC":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Screen DC and other compatible paths.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: High.\n"
            + "Admin rights: Usually not required.\n"
            + "Background: Mostly foreground-oriented.",
        )
    if k == "Foreground":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Foreground preset (DXGI_DesktopDup_Window | ScreenDC).\n"
            + "Speed: Fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium to low.\n"
            + "Admin rights: Usually not required.",
        )
    if k == "Background":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Background preset (FramePool | PrintWindow).\n"
            + "Speed: Fast.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Usually not required.",
        )
    if k == "All":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Bitwise OR of all Win32 capture flags.\n"
            + "Speed: Framework picks the fastest available method.\n"
            + "Mouse capture: No.\n"
            + "Compatibility: Varies by combination.\n"
            + "Admin rights: Usually not required.",
        )
    return QCoreApplication.translate(
        "ControllerSettingWidget", "(No description for this method.)"
    )


def _adb_screencap(k: str) -> str:
    if k == "EncodeToFileAndPull":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Encodes to a file on the device, then adb pull.\n"
            + "Speed: Slow.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: High.\n"
            + "Admin rights: Not required on PC; USB debugging authorization on the device.\n"
            + "Encoding: Lossless.",
        )
    if k == "Encode":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Encoded stream pulled over the adb pipe.\n"
            + "Speed: Slow.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: High.\n"
            + "Admin rights: Not required.\n"
            + "Encoding: Lossless.",
        )
    if k == "RawWithGzip":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Raw frames with gzip compression.\n"
            + "Speed: Medium.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: High.\n"
            + "Admin rights: Not required.\n"
            + "Encoding: Lossless.",
        )
    if k == "RawByNetcat":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Raw frames over netcat.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Low (environment-dependent).\n"
            + "Admin rights: Not required.",
        )
    if k == "MinicapDirect":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Minicap direct connection.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Low.\n"
            + "Admin rights: Not required.\n"
            + "Encoding: Lossy JPEG; may hurt template matching — not recommended.",
        )
    if k == "MinicapStream":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Minicap streaming.\n"
            + "Speed: Very fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Low.\n"
            + "Admin rights: Not required.\n"
            + "Encoding: Lossy JPEG — not recommended.",
        )
    if k == "EmulatorExtras":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Emulator-specific fast path (e.g. MuMu 12, LDPlayer 9).\n"
            + "Speed: Very fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Low (specific emulators).\n"
            + "Admin rights: Not required.\n"
            + "Encoding: Lossless.",
        )
    if k == "All":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: All ADB capture flags enabled; framework benchmarks and picks one.\n"
            + "Speed: Fastest available on the device.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Device-dependent.\n"
            + "Admin rights: Not required.",
        )
    if k == "Default":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Framework default flag set (typically excludes netcat and lossy Minicap).\n"
            + "Speed: Best within the default set.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Medium to high.\n"
            + "Admin rights: Not required.",
        )
    return QCoreApplication.translate(
        "ControllerSettingWidget", "(No description for this method.)"
    )


def _adb_input(k: str) -> str:
    if k == "AdbShell":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Standard adb shell input commands.\n"
            + "Speed: Slow.\n"
            + "Mouse capture: N/A (injected on the device).\n"
            + "Compatibility: High.\n"
            + "Admin rights: Not required.",
        )
    if k == "MinitouchAndAdbKey":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Minitouch with adb key fallback.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Not required.",
        )
    if k == "Maatouch":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Maatouch protocol for touch injection.\n"
            + "Speed: Fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Medium.\n"
            + "Admin rights: Not required.",
        )
    if k == "EmulatorExtras":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Emulator extras (e.g. MuMu 12).\n"
            + "Speed: Fast.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Low (specific emulators).\n"
            + "Admin rights: Not required.",
        )
    if k == "All":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: All ADB input flags; order EmulatorExtras > Maatouch > MinitouchAndAdbKey > AdbShell.\n"
            + "Speed: First available wins.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Device-dependent.\n"
            + "Admin rights: Not required.",
        )
    if k == "Default":
        return QCoreApplication.translate(
            "ControllerSettingWidget",
            "Description: Default set with EmulatorExtras disabled; remaining methods by priority.\n"
            + "Speed: Device-dependent.\n"
            + "Mouse capture: N/A (device-side).\n"
            + "Compatibility: Medium to high.\n"
            + "Admin rights: Not required.",
        )
    return QCoreApplication.translate(
        "ControllerSettingWidget", "(No description for this method.)"
    )
