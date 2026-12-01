"""DualSense USB HID speaker-route helper (pure stdlib ctypes, zero pip dependencies).

Sends a minimal Output Report 0x02 to enable the onboard speaker on a natively
connected DualSense / DualSense Edge (VID_054C PID_0CE6 / PID_0DF2) over USB-C
without DSX.

Root cause of Issue #1 (GitHub @tb0mb, Reddit u/G305_Enjoyer):
  On Windows native USB-C, DualSense boots with audio_control.OUTPUT_PATH_SEL=0
  (L+R -> 3.5mm jack only, onboard speaker MUTED).  DSX sends this report on startup;
  without DSX the speaker stays silent even though audio IS reaching the DualSense.
  Channels 3-4 are haptic actuators (voice coils), NOT the onboard speaker — they
  vibrate audibly during the Windows 4.0 test, which misleads users into thinking
  the routing is on ch 3-4.

Report 0x02 layout (Linux kernel hid-playstation.c, dualsense_output_report_common):
  [0]  report_id     = 0x02
  [1]  valid_flag0   = 0xA0  (SPEAKER_VOLUME_ENABLE=0x20 | AUDIO_CONTROL_ENABLE=0x80)
  [2]  valid_flag1   = 0x80  (AUDIO_CONTROL2_ENABLE)
  [3]  motor_right   = 0x00  (valid bit 0x01 NOT set -> motor unchanged)
  [4]  motor_left    = 0x00  (valid bit 0x02 NOT set -> motor unchanged)
  [5]  headphone_vol = 0x00  (valid bit 0x10 NOT set -> unchanged)
  [6]  speaker_vol   = 0x64  (100%; accepted range 0x3d..0x64)
  [7]  mic_vol       = 0x00  (valid bit NOT set -> unchanged)
  [8]  audio_control = 0x30  (OUTPUT_PATH_SEL=3: mute HP, route R-ch -> onboard speaker)
  [9]  mute_btn_led  = 0x00  (untouched)
  [10] power_save    = 0x00  (untouched)
  [11..37] reserved  = 0x00  (27 bytes)
  [38] audio_ctrl2   = 0x02  (SP_PREAMP_GAIN=2 -> +6 dB, Linux kernel default)
  [39..N-1]          = 0x00  (zero-padded to OutputReportByteLength, minimum 48)
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

SONY_VID       = 0x054C
DUALSENSE_PIDS = (0x0CE6, 0x0DF2)  # DualSense, DualSense Edge

GENERIC_READ          = 0x80000000
GENERIC_WRITE         = 0x40000000
FILE_SHARE_READ       = 0x00000001
FILE_SHARE_WRITE      = 0x00000002
OPEN_EXISTING         = 3
DIGCF_PRESENT         = 0x00000002
DIGCF_DEVICEINTERFACE = 0x00000010
HIDP_STATUS_SUCCESS   = 0x00110000
INVALID_HANDLE_VALUE  = ctypes.c_void_p(-1).value

DS_REPORT_ID   = 0x02
DS_MIN_SIZE    = 48    # minimum bytes to reach audio_ctrl2 at index [38]
DS_MAX_USB_SIZE = 64   # USB OutputReportByteLength is 48 (or 63/64); BT is 78 (report 0x31)
DS_VALID_FLAG0 = 0xA0  # SPEAKER_VOLUME_ENABLE=0x20 | AUDIO_CONTROL_ENABLE=0x80
DS_VALID_FLAG1 = 0x80  # AUDIO_CONTROL2_ENABLE
DS_SPEAKER_VOL = 0x64  # 100% (range 0x3d..0x64)
DS_AUDIO_CTRL  = 0x30  # OUTPUT_PATH_SEL=3: mute HP jack, route R-ch -> onboard speaker
DS_AUDIO_CTRL2 = 0x02  # SP_PREAMP_GAIN=2 -> +6 dB (Linux kernel default)

# Target the gamepad top-level HID collection (not audio or other interfaces)
_USAGE_PAGE_GENERIC = 0x0001
_USAGE_GAMEPAD      = 0x0005

_k32      = ctypes.WinDLL("kernel32",  use_last_error=True)
_setupapi = ctypes.WinDLL("setupapi",  use_last_error=True)
_hid      = ctypes.WinDLL("hid",      use_last_error=True)

# cbSize for SP_DEVICE_INTERFACE_DETAIL_DATA_W: 8 on x64, 6 on x86
_DETAIL_CBSIZE = 8 if ctypes.sizeof(ctypes.c_void_p) == 8 else 6


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort),
                ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]


class _SP_DEVICE_INTERFACE_DATA(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("InterfaceClassGuid", _GUID),
                ("Flags", wt.DWORD), ("Reserved", ctypes.c_size_t)]


class _SP_IF_DETAIL(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("cbSize", wt.DWORD), ("DevicePath", ctypes.c_wchar * 512)]


class _HIDP_CAPS(ctypes.Structure):
    _fields_ = [
        ("Usage",      ctypes.c_ushort), ("UsagePage",  ctypes.c_ushort),
        ("InputReportByteLength",   ctypes.c_ushort),
        ("OutputReportByteLength",  ctypes.c_ushort),
        ("FeatureReportByteLength", ctypes.c_ushort),
        ("Reserved", ctypes.c_ushort * 17),
        ("NumberLinkCollectionNodes", ctypes.c_ushort),
        ("NumberInputButtonCaps",   ctypes.c_ushort),
        ("NumberInputValueCaps",    ctypes.c_ushort),
        ("NumberInputDataIndices",  ctypes.c_ushort),
        ("NumberOutputButtonCaps",  ctypes.c_ushort),
        ("NumberOutputValueCaps",   ctypes.c_ushort),
        ("NumberOutputDataIndices", ctypes.c_ushort),
        ("NumberFeatureButtonCaps", ctypes.c_ushort),
        ("NumberFeatureValueCaps",  ctypes.c_ushort),
        ("NumberFeatureDataIndices",ctypes.c_ushort),
    ]


# Explicit 64-bit-safe Win32 prototypes (prevents pointer/HANDLE truncation on x64)
_k32.CreateFileW.argtypes = [
    wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE,
]
_k32.CreateFileW.restype = wt.HANDLE
_k32.WriteFile.argtypes = [
    wt.HANDLE, ctypes.c_void_p, wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p,
]
_k32.WriteFile.restype = wt.BOOL
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL

_setupapi.SetupDiGetClassDevsW.argtypes = [
    ctypes.POINTER(_GUID), wt.LPCWSTR, wt.HWND, wt.DWORD,
]
_setupapi.SetupDiGetClassDevsW.restype = ctypes.c_void_p
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(_GUID), wt.DWORD,
    ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA),
]
_setupapi.SetupDiEnumDeviceInterfaces.restype = wt.BOOL
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    ctypes.c_void_p, ctypes.POINTER(_SP_DEVICE_INTERFACE_DATA), ctypes.c_void_p,
    wt.DWORD, ctypes.POINTER(wt.DWORD), ctypes.c_void_p,
]
_setupapi.SetupDiGetDeviceInterfaceDetailW.restype = wt.BOOL
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
_setupapi.SetupDiDestroyDeviceInfoList.restype = wt.BOOL

_hid.HidD_GetHidGuid.argtypes = [ctypes.POINTER(_GUID)]
_hid.HidD_GetHidGuid.restype = None
_hid.HidD_GetPreparsedData.argtypes = [wt.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
_hid.HidD_GetPreparsedData.restype = wt.BOOL
_hid.HidD_FreePreparsedData.argtypes = [ctypes.c_void_p]
_hid.HidD_FreePreparsedData.restype = wt.BOOL
_hid.HidP_GetCaps.argtypes = [ctypes.c_void_p, ctypes.POINTER(_HIDP_CAPS)]
_hid.HidP_GetCaps.restype = ctypes.c_long


def _hid_guid() -> _GUID:
    g = _GUID()
    _hid.HidD_GetHidGuid(ctypes.byref(g))
    return g


def _find_dualsense_paths() -> list[tuple[str, int]]:
    """Return [(device_path, pid_int), ...] for all USB DualSense/Edge HID interfaces."""
    guid = _hid_guid()
    hinfo = _setupapi.SetupDiGetClassDevsW(
        ctypes.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE
    )
    if not hinfo or hinfo == INVALID_HANDLE_VALUE:
        return []

    paths: list[tuple[str, int]] = []
    iface = _SP_DEVICE_INTERFACE_DATA(cbSize=ctypes.sizeof(_SP_DEVICE_INTERFACE_DATA))
    idx = 0
    try:
        while True:
            if not _setupapi.SetupDiEnumDeviceInterfaces(
                hinfo, None, ctypes.byref(guid), idx, ctypes.byref(iface)
            ):
                break
            idx += 1
            detail = _SP_IF_DETAIL(cbSize=_DETAIL_CBSIZE)
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                hinfo, ctypes.byref(iface), ctypes.byref(detail),
                ctypes.sizeof(detail), None, None
            ):
                continue
            path = detail.DevicePath
            pu = path.upper()
            # Report 0x02 is USB-only (Bluetooth uses 78-byte Report 0x31 with CRC32)
            if "BTHENUM" in pu:
                continue
            if f"VID_{SONY_VID:04X}" not in pu:
                continue
            pid = next((p for p in DUALSENSE_PIDS if f"PID_{p:04X}" in pu), None)
            if pid is None:
                continue
            paths.append((path, pid))
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(hinfo)
    return paths


def _get_output_report_size(hdev) -> int | None:
    """Return OutputReportByteLength for the DualSense gamepad HID collection, or None."""
    ppd = ctypes.c_void_p()
    if not _hid.HidD_GetPreparsedData(hdev, ctypes.byref(ppd)):
        return None
    try:
        caps = _HIDP_CAPS()
        if _hid.HidP_GetCaps(ppd, ctypes.byref(caps)) != HIDP_STATUS_SUCCESS:
            return None
        # Only target gamepad collection (UsagePage=Generic Desktop, Usage=Game Pad)
        if caps.UsagePage != _USAGE_PAGE_GENERIC or caps.Usage != _USAGE_GAMEPAD:
            return None
        return caps.OutputReportByteLength
    finally:
        _hid.HidD_FreePreparsedData(ppd)


def build_report(size: int) -> bytes:
    """Build a DualSense Output Report 0x02 of `size` bytes that enables the onboard speaker.

    Exactly sets audio routing (OUTPUT_PATH_SEL=3, speaker volume, preamp gain).
    All motor, adaptive-trigger, LED, and mic valid bits are ZERO — untouched.
    `size` must be >= DS_MIN_SIZE (48). Bytes beyond 47 are zero-padded.
    """
    if size < DS_MIN_SIZE:
        raise ValueError(f"report size {size} < DS_MIN_SIZE {DS_MIN_SIZE}")
    buf = bytearray(size)
    buf[0]  = DS_REPORT_ID    # 0x02
    buf[1]  = DS_VALID_FLAG0  # 0xA0: SPEAKER_VOLUME_ENABLE | AUDIO_CONTROL_ENABLE
    buf[2]  = DS_VALID_FLAG1  # 0x80: AUDIO_CONTROL2_ENABLE
    # [3]  motor_right   = 0  (valid bit 0x01 NOT set)
    # [4]  motor_left    = 0  (valid bit 0x02 NOT set)
    # [5]  headphone_vol = 0  (valid bit 0x10 NOT set)
    buf[6]  = DS_SPEAKER_VOL  # 0x64: 100% speaker volume
    # [7]  mic_vol       = 0  (not set)
    buf[8]  = DS_AUDIO_CTRL   # 0x30: OUTPUT_PATH_SEL=3 (mute HP, R-ch -> onboard speaker)
    # [9..37] = 0x00
    buf[38] = DS_AUDIO_CTRL2  # 0x02: SP_PREAMP_GAIN=2 (+6 dB)
    # [39..size-1] = 0x00
    return bytes(buf)


def enable_dualsense_speaker(log_fn=None) -> list[tuple[str, bool, str]]:
    """Find all connected DualSense/Edge USB HID gamepad interfaces and send speaker-enable report.

    Returns [(pid_hex, success, message), ...].
    Returns [] if no DualSense is connected or no gamepad HID interface is found.
    Safe when no DualSense is connected or when DSX virtual device is active.
    """
    results: list[tuple[str, bool, str]] = []
    try:
        paths = _find_dualsense_paths()
    except Exception as e:
        if log_fn:
            log_fn(f"HID enum error: {e}")
        return []

    for path, pid in paths:
        pid_hex = f"{pid:04X}"
        hdev = _k32.CreateFileW(
            path, GENERIC_READ | GENERIC_WRITE,
            FILE_SHARE_READ | FILE_SHARE_WRITE,
            None, OPEN_EXISTING, 0, None,
        )
        if not hdev or hdev == INVALID_HANDLE_VALUE:
            hdev = _k32.CreateFileW(
                path, GENERIC_WRITE,
                FILE_SHARE_READ | FILE_SHARE_WRITE,
                None, OPEN_EXISTING, 0, None,
            )
        if not hdev or hdev == INVALID_HANDLE_VALUE:
            # May fail on non-gamepad HID sub-interfaces; don't log these
            continue
        try:
            rpt_size = _get_output_report_size(hdev)
            if rpt_size is None:
                continue  # not the gamepad collection (audio/other sub-interface)
            if rpt_size < DS_MIN_SIZE or rpt_size > DS_MAX_USB_SIZE:
                msg = f"non-USB OutputReportByteLength={rpt_size} (expected {DS_MIN_SIZE}..{DS_MAX_USB_SIZE}) — skipped"
                if log_fn:
                    log_fn(f"DualSense HID PID={pid_hex}: {msg}")
                results.append((pid_hex, False, msg))
                continue
            report = build_report(rpt_size)
            written = wt.DWORD(0)
            ok = bool(_k32.WriteFile(hdev, report, len(report), ctypes.byref(written), None))
            if ok and written.value == len(report):
                msg = f"speaker route enabled (rpt={rpt_size}B, audio_ctrl=0x{DS_AUDIO_CTRL:02X})"
                if log_fn:
                    log_fn(f"DualSense HID PID={pid_hex}: {msg}")
                results.append((pid_hex, True, msg))
            else:
                err = ctypes.get_last_error()
                msg = f"WriteFile failed (err={err}, wrote={written.value}/{len(report)})"
                if log_fn:
                    log_fn(f"DualSense HID PID={pid_hex}: {msg}")
                results.append((pid_hex, False, msg))
        finally:
            _k32.CloseHandle(hdev)
    return results
