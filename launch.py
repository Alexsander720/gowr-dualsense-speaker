"""God of War Ragnarök (PC) — Runtime launcher for DualSense Controller Speaker routing.

Steam -> God of War Ragnarök -> Properties -> Launch Options:
    "C:\\Path\\To\\pythonw.exe" "C:\\Path\\To\\gowr-dualsense-speaker\\launch.py" %command%

Optional flags (place BEFORE %command% / the game executable):
    --list-devices          Print all active Windows audio render endpoints and exit.
    --device "<query>"      Route Controller_Speaker to any Windows audio device instead
                            of auto-detecting a DualSense. <query> can be an exact endpoint
                            ID, or a case-insensitive substring of "Name (Device)".
    --no-hid-route          Skip the DualSense HID Output Report 0x02 (speaker-enable).
                            Normally sent automatically for native USB-C connections.

How it works (does NOT modify GoWR.exe on disk):
  1) Detects an active DualSense / DualSense Edge Windows audio render endpoint
     (wired USB-C out of the box, or virtual USB DualSense via DSX over Bluetooth).
  2) For native USB-C connections without DSX: sends a DualSense HID Output Report 0x02
     to enable the onboard speaker (Windows boots DualSense with OUTPUT_PATH_SEL=0,
     routing audio to the 3.5mm jack only; this report sets OUTPUT_PATH_SEL=3 to also
     enable the onboard speaker — fixing GitHub Issue #1 / Reddit u/G305_Enjoyer).
  3) Optional Bluetooth/DSX automation: if no DualSense audio endpoint exists yet,
     a physical DualSense is connected, and the optional Task Scheduler task
     'DSX_Elevated_Start' is installed (see dsx/setup_dsx_autolaunch.ps1),
     it silently starts DSX elevated without a UAC prompt, waits for the virtual
     audio endpoint + HidHide, and softly closes DSX after the game exits.
  4) Scans GoWR.exe dynamically for the Wwise AddOutput("Controller_Speaker", idDevice=0)
     call site (works across game updates without hardcoded addresses).
  5) Launches GoWR.exe suspended, injects the DualSense endpoint's Wwise FNV-1 ID
     into AkOutputSettings.idDevice in memory, and resumes the game.
  6) If no DualSense is connected or the pattern is not found, launches GoWR.exe untouched.

Logs are written to launch.log in the same folder. Create an empty 'nopatch' file
next to launch.py to temporarily bypass patching.
"""
import ctypes
import struct
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes
from pathlib import Path

LOG = Path(__file__).with_name("launch.log")
NOPATCH = Path(__file__).with_name("nopatch")

TASK_DSX_START = "DSX_Elevated_Start"
TASK_DSX_STOP = "DSX_Elevated_Stop"
DSX_WAIT_ENDPOINT_SEC = 18.0
DSX_HIDHIDE_SETTLE_SEC = 1.5

SONY_VID = "054C"
DUALSENSE_PIDS = ("0CE6", "0DF2")  # DualSense & DualSense Edge
CREATE_NO_WINDOW = 0x08000000

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
ntdll = ctypes.WinDLL("ntdll")


def log(*args):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + " ".join(map(str, args)) + "\n")


def wwise_id(s: str) -> int:
    """AK::SoundEngine::GetIDFromString — lowercase ASCII FNV-1 32-bit."""
    h = 0x811C9DC5
    for c in s.encode("utf-8"):
        h = (h * 0x01000193) & 0xFFFFFFFF
        h ^= c + 0x20 if 0x41 <= c <= 0x5A else c
    return h


# ---------- Windows audio endpoint enumeration ----------

_REG_RENDER = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
_KEY_NAME = "{a45c254e-df1c-4efd-8020-67d146a850e0},2"
_KEY_DEV  = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"
_KEY_PNP  = "{b3f8fa53-0004-438e-9003-51a46e139bfc},2"


def _read_endpoint(guid: str) -> dict | None:
    """Read one registry endpoint entry; return None if inactive or unreadable."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _REG_RENDER + "\\" + guid) as k:
            if winreg.QueryValueEx(k, "DeviceState")[0] != 1:
                return None
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _REG_RENDER + "\\" + guid + r"\Properties") as p:
            dev  = winreg.QueryValueEx(p, _KEY_DEV)[0]
            name = winreg.QueryValueEx(p, _KEY_NAME)[0]
            ep   = "{0.0.0.00000000}." + guid.lower()
            try:
                pnp = str(winreg.QueryValueEx(p, _KEY_PNP)[0]).upper()
            except OSError:
                pnp = ""
            is_ds = (f"VID_{SONY_VID}" in pnp and
                     any(f"PID_{pid}" in pnp for pid in DUALSENSE_PIDS))
            return {"name": name, "dev": dev, "ep": ep,
                    "wwise_id": wwise_id(ep), "is_dualsense": is_ds, "pnp": pnp}
    except OSError:
        return None


def list_all_endpoints() -> list[dict]:
    """Return all active Windows audio Render endpoints as a list of dicts."""
    results = []
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _REG_RENDER) as root:
            i = 0
            while True:
                try:
                    guid = winreg.EnumKey(root, i)
                except OSError:
                    break
                i += 1
                ep = _read_endpoint(guid)
                if ep:
                    results.append(ep)
    except OSError:
        pass
    return results


def find_endpoint_by_query(query: str, endpoints: list[dict]) -> dict | None:
    """Match query against endpoints.

    Priority: exact endpoint ID > substring of "Name (Device)" > name only > dev only.
    All comparisons are case-insensitive.
    """
    ql = query.lower()
    for ep in endpoints:
        if ep["ep"].lower() == ql:
            return ep
    for ep in endpoints:
        if ql in f"{ep['name']} ({ep['dev']})".lower():
            return ep
    for ep in endpoints:
        if ql in ep["name"].lower():
            return ep
    for ep in endpoints:
        if ql in ep["dev"].lower():
            return ep
    return None


def dualsense_endpoint():
    """Find an active Windows audio Render endpoint for DualSense / DualSense Edge (any OS language)."""
    fallback = None
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _REG_RENDER) as root:
            i = 0
            while True:
                try:
                    guid = winreg.EnumKey(root, i)
                except OSError:
                    return fallback
                i += 1
                ep = _read_endpoint(guid)
                if ep is None:
                    continue
                if ep["is_dualsense"]:
                    return (ep["ep"], ep["name"], ep["dev"])
                if fallback is None and ("DualSense" in ep["dev"] or "Wireless Controller" in ep["dev"]):
                    fallback = (ep["ep"], ep["name"], ep["dev"])
    except OSError:
        return fallback
    return fallback


# ---------- CLI helpers ----------

def parse_own_args(argv: list[str]) -> tuple[bool, str | None, bool, list[str]]:
    """Parse our own flags from argv before the game executable.

    Returns (list_devices, device_query, no_hid_route, remaining_game_args).
    Stops at the first argument that is not one of our recognised flags.
    """
    list_devices = False
    device_query: str | None = None
    no_hid_route = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--list-devices":
            list_devices = True
            i += 1
        elif a == "--device":
            if i + 1 < len(argv):
                device_query = argv[i + 1]
                i += 2
            else:
                i += 1
        elif a == "--no-hid-route":
            no_hid_route = True
            i += 1
        else:
            break  # first non-flag arg = game executable; pass everything from here to game
    return list_devices, device_query, no_hid_route, argv[i:]


def _cmd_list_devices() -> None:
    """Print all active Windows audio render endpoints to stdout and exit."""
    endpoints = list_all_endpoints()
    if not endpoints:
        print("No active audio render endpoints found.")
        return
    print(f"{'#':>2}  {'Name (Device)':<52} {'wwise_id':>12}  Flags")
    print("-" * 74)
    for i, e in enumerate(endpoints):
        label = f"{e['name']} ({e['dev']})"
        if len(label) > 51:
            label = label[:48] + "..."
        flags = " [DualSense]" if e["is_dualsense"] else ""
        print(f"{i:>2}  {label:<52} {e['wwise_id']:>12}{flags}")


# ---------- DualSense HID speaker re-assertion daemon ----------

def _start_hid_route_daemon(hproc) -> None:
    """Start a daemon thread that continuously re-asserts the DualSense speaker route every 3 s.

    GoWR.exe (libScePad) resets audio_control back to 0x00 when the controller first wakes
    on button input at the title screen (and on USB reconnects or DualSense Edge profile
    switches). Periodic re-assertion keeps the onboard speaker enabled throughout gameplay
    without spamming launch.log or touching motors, LEDs, or adaptive triggers.
    """
    def _run():
        try:
            from dualsense_hid import enable_dualsense_speaker
        except Exception:
            return
        while k32.WaitForSingleObject(hproc, 3000) == 0x102:  # WAIT_TIMEOUT -> game still running
            enable_dualsense_speaker()

    t = threading.Thread(target=_run, daemon=True, name="hid-route")
    t.start()


# ---------- Physical DualSense / DSX helpers ----------

def has_physical_dualsense() -> bool:
    """Fast (~5 ms) cfgmgr32 check whether a DualSense / Edge HID node is currently connected."""
    try:
        cm = ctypes.WinDLL("cfgmgr32")
        sz = ctypes.c_ulong(0)
        if cm.CM_Get_Device_ID_List_SizeW(ctypes.byref(sz), None, 0x100) != 0 or sz.value == 0:
            return False
        buf = ctypes.create_unicode_buffer(sz.value)
        if cm.CM_Get_Device_ID_ListW(None, buf, sz.value, 0x100) != 0:
            return False
        for dev in buf[:sz.value].split("\x00"):
            u = dev.upper()
            if u.startswith("HID\\") and SONY_VID in u and any(pid in u for pid in DUALSENSE_PIDS):
                dn, st, pb = ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_ulong(0)
                if cm.CM_Locate_DevNodeW(ctypes.byref(dn), dev, 0) == 0:
                    if cm.CM_Get_DevNode_Status(ctypes.byref(st), ctypes.byref(pb), dn, 0) == 0:
                        if (st.value & 0x8) and pb.value == 0:  # DN_STARTED
                            return True
    except Exception as e:
        log("PnP DualSense check error:", e)
    return False


def is_process_running(exe_name: str) -> bool:
    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]
    target = exe_name.lower()
    snap = k32.CreateToolhelp32Snapshot(0x2, 0)
    if snap == wintypes.HANDLE(-1).value:
        return False
    try:
        pe = PROCESSENTRY32W(dwSize=ctypes.sizeof(PROCESSENTRY32W))
        if k32.Process32FirstW(snap, ctypes.byref(pe)):
            while True:
                if pe.szExeFile.lower() == target:
                    return True
                if not k32.Process32NextW(snap, ctypes.byref(pe)):
                    break
    finally:
        k32.CloseHandle(snap)
    return False


def schtask_exists(task_name: str) -> bool:
    try:
        r = subprocess.run(
            ["schtasks", "/query", "/tn", task_name],
            capture_output=True, timeout=5,
            creationflags=CREATE_NO_WINDOW,
        )
        return r.returncode == 0
    except Exception:
        return False


def run_schtask(task_name: str) -> tuple[bool, str]:
    try:
        r = subprocess.run(
            ["schtasks", "/run", "/tn", task_name],
            capture_output=True, timeout=8,
            creationflags=CREATE_NO_WINDOW,
        )
        if r.returncode == 0:
            return True, ""
        raw = r.stderr or r.stdout or b""
        return False, f"rc={r.returncode} {raw.decode('oem', errors='replace').strip()}"
    except Exception as e:
        return False, str(e)


def ensure_dsx_and_endpoint():
    """Return (endpoint_tuple | None, started_dsx_by_us: bool)."""
    ep = dualsense_endpoint()
    if ep:
        return ep, False

    if not has_physical_dualsense():
        return None, False

    dsx_already = is_process_running("DSX.Engine.Tray.Windows.exe") or is_process_running("DSX.exe")
    started_by_us = False
    if not dsx_already:
        if not schtask_exists(TASK_DSX_START):
            # Wired-only users don't use DSX — stay quiet and launch untouched.
            return None, False
        ok, err = run_schtask(TASK_DSX_START)
        if ok:
            started_by_us = True
            log("DSX auto-started via", TASK_DSX_START)
        else:
            log(f"Failed to start {TASK_DSX_START}: {err}")
            return None, False
    else:
        log("DSX is already running — waiting for virtual DualSense audio endpoint...")

    deadline = time.time() + (DSX_WAIT_ENDPOINT_SEC if started_by_us else 8.0)
    while time.time() < deadline:
        ep = dualsense_endpoint()
        if ep:
            if started_by_us:
                time.sleep(DSX_HIDHIDE_SETTLE_SEC)
            return ep, started_by_us
        time.sleep(0.25)

    log("DSX started, but DualSense audio endpoint did not appear in time")
    return None, started_by_us


def stop_dsx_if_started(started_by_us: bool) -> None:
    if not started_by_us:
        return
    ok, err = run_schtask(TASK_DSX_STOP)
    if ok:
        log("DSX softly closed via", TASK_DSX_STOP)
    else:
        log(f"Failed to stop DSX via {TASK_DSX_STOP}: {err}")


# ---------- Dynamic PE pattern scanner for GoWR.exe ----------

def find_patch_sites(exe_path: Path) -> dict | None:
    """Locate AddOutput('Controller_Speaker', idDevice=0) call site and a .text code cave dynamically."""
    data = exe_path.read_bytes()
    if data[:2] != b"MZ":
        return None
    pe_off = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe_off:pe_off + 4] != b"PE\x00\x00":
        return None
    n_sec = struct.unpack_from("<H", data, pe_off + 6)[0]
    opt_sz = struct.unpack_from("<H", data, pe_off + 20)[0]
    sec_off = pe_off + 24 + opt_sz

    secs = []
    for i in range(n_sec):
        o = sec_off + i * 40
        name = data[o:o + 8].rstrip(b"\x00").decode(errors="ignore")
        vsize, vaddr, rsize, rptr = struct.unpack_from("<IIII", data, o + 8)
        chars = struct.unpack_from("<I", data, o + 36)[0]
        secs.append((name, vaddr, vsize, rptr, rsize, chars))

    # 1. Locate the unique "Controller_Speaker\0" string RVA
    str_pos = data.find(b"Controller_Speaker\x00")
    if str_pos == -1 or data.find(b"Controller_Speaker\x00", str_pos + 1) != -1:
        return None
    str_rva = None
    for _, va, vs, rp, rs, _ in secs:
        if rp <= str_pos < rp + rs:
            str_rva = va + (str_pos - rp)
            break
    if str_rva is None:
        return None

    # 2. Scan executable .text section for: lea rdx, [rip + disp32] -> str_rva
    text = next((s for s in secs if s[0] == ".text"), None)
    if text is None:
        return None
    _, tvaddr, tvsize, trptr, trsize, _ = text
    tbytes = data[trptr:trptr + trsize]

    lea_rva = None
    idx = 0
    while True:
        idx = tbytes.find(b"\x48\x8d\x15", idx)
        if idx == -1 or idx + 7 > len(tbytes):
            break
        disp = struct.unpack_from("<i", tbytes, idx + 3)[0]
        if tvaddr + idx + 7 + disp == str_rva:
            lea_rva = tvaddr + idx
            break
        idx += 1
    if lea_rva is None:
        return None

    # 3. Verify the exact sequence right after lea rdx:
    #    48 8d 4c 24 <stack_off>   lea rcx, [rsp + stack_off]   (AkOutputSettings this ptr)
    #    e8 <rel32>                call AkOutputSettings::AkOutputSettings
    #    45 33 c9 45 33 c0         xor r9d, r9d ; xor r8d, r8d  (6-byte CALL_SITE)
    off_after = (lea_rva - tvaddr) + 7
    win = tbytes[off_after:off_after + 32]
    rcx_pos = win.find(b"\x48\x8d\x4c\x24")
    if rcx_pos == -1 or rcx_pos + 16 > len(win):
        return None
    stack_off = win[rcx_pos + 4]
    if win[rcx_pos + 5] != 0xE8:
        return None
    xor_off = rcx_pos + 10
    if win[xor_off:xor_off + 6] != b"\x45\x33\xc9\x45\x33\xc0":
        return None
    call_site_rva = tvaddr + off_after + xor_off

    # 4. Find a 32-byte zeroed code cave at the tail of the .text page (within mapped virtual page)
    mapped_end = (tvsize + 0xFFF) & ~0xFFF
    cave_rva = None
    tail_start = (tvsize + 0x1F) & ~0x1F
    for cand in range(tail_start, min(mapped_end, trsize) - 32 + 1, 16):
        if tbytes[cand:cand + 32] == b"\x00" * 32:
            cave_rva = tvaddr + cand
            break
    if cave_rva is None:
        virt_tail = (max(tail_start, trsize) + 0xF) & ~0xF
        if mapped_end - virt_tail >= 32:
            cave_rva = tvaddr + virt_tail
    if cave_rva is None:
        return None

    return {
        "lea_rva": lea_rva,
        "lea_bytes": tbytes[lea_rva - tvaddr:lea_rva - tvaddr + 7],
        "call_site_rva": call_site_rva,
        "call_site_bytes": b"\x45\x33\xc9\x45\x33\xc0",
        "stack_off": stack_off,
        "cave_rva": cave_rva,
    }


class STARTUPINFO(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p), ("hStdInput", wintypes.HANDLE),
                ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


class PBI(ctypes.Structure):
    _fields_ = [("ExitStatus", ctypes.c_void_p), ("PebBaseAddress", ctypes.c_void_p),
                ("r1", ctypes.c_void_p), ("r2", ctypes.c_void_p),
                ("UniqueProcessId", ctypes.c_void_p), ("r3", ctypes.c_void_p)]


def rpm(h, addr, n):
    buf = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t()
    if not k32.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) or got.value != n:
        raise OSError(f"ReadProcessMemory {addr:#x}: {ctypes.get_last_error()}")
    return buf.raw


def wpm(h, addr, data):
    old = wintypes.DWORD()
    if not k32.VirtualProtectEx(h, ctypes.c_void_p(addr), len(data), 0x40, ctypes.byref(old)):
        raise OSError(f"VirtualProtectEx {addr:#x}: {ctypes.get_last_error()}")
    got = ctypes.c_size_t()
    ok = k32.WriteProcessMemory(h, ctypes.c_void_p(addr), data, len(data), ctypes.byref(got))
    k32.VirtualProtectEx(h, ctypes.c_void_p(addr), len(data), old.value, ctypes.byref(old))
    if not ok or got.value != len(data):
        raise OSError(f"WriteProcessMemory {addr:#x}: {ctypes.get_last_error()}")
    k32.FlushInstructionCache(h, ctypes.c_void_p(addr), len(data))


def patch_process(h, sites: dict, device_id: int) -> str:
    pbi = PBI()
    ntdll.NtQueryInformationProcess(h, 0, ctypes.byref(pbi), ctypes.sizeof(pbi), None)
    base = struct.unpack("<Q", rpm(h, pbi.PebBaseAddress + 0x10, 8))[0]
    if (rpm(h, base + sites["lea_rva"], 7) != sites["lea_bytes"]
            or rpm(h, base + sites["call_site_rva"], 6) != sites["call_site_bytes"]):
        return "pattern mismatch in memory — skipped"
    if rpm(h, base + sites["cave_rva"], 32) != bytes(32):
        return "code cave occupied — skipped"

    # Inside the called cave, return address shifts RSP by +8; AkOutputSettings.idDevice is at +4.
    id_stack_off = sites["stack_off"] + 8 + 4
    if id_stack_off > 0x7F:
        return f"unsupported stack offset {id_stack_off:#x} — skipped"
    cave = (
        b"\xC7\x44\x24" + bytes([id_stack_off]) + struct.pack("<I", device_id)  # mov dword [rsp+off], idDevice
        + b"\x45\x31\xC9\x45\x31\xC0"                                           # xor r9d,r9d ; xor r8d,r8d
        + b"\xC3"                                                               # ret
    )
    wpm(h, base + sites["cave_rva"], cave)
    rel = (base + sites["cave_rva"]) - (base + sites["call_site_rva"] + 5)
    wpm(h, base + sites["call_site_rva"], b"\xE8" + struct.pack("<i", rel) + b"\x90")
    return f"patched OK (base={base:#x}, site={sites['call_site_rva']:#x}, cave={sites['cave_rva']:#x})"


def watch_speaker(hproc, endpoint_id: str) -> None:
    """Log DualSense audio bursts (all 4 channels) while the game runs if pycaw is installed.

    ch 1-2 (FL/FR) = speaker / headphone DAC output (controlled by HID OUTPUT_PATH_SEL).
    ch 3-4 (BL/BR) = haptic actuators / voice coils (vibration, NOT the onboard speaker).
    """
    try:
        sys.path.insert(0, str(Path(__file__).parent))
        from meter import open_meter
        meter, n = open_meter(endpoint_id)
    except Exception:
        k32.WaitForSingleObject(hproc, 0xFFFFFFFF)
        return
    arr = (ctypes.c_float * n)()
    sp_start = sp_peak = sp_last = None
    while k32.WaitForSingleObject(hproc, 20) == 0x102:  # WAIT_TIMEOUT
        meter.GetChannelsPeakValues(n, arr)
        v_sp  = max(arr[0], arr[1]) if n >= 2 else 0.0
        v_hap = max(arr[2], arr[3]) if n >= 4 else 0.0
        now = time.time()
        if v_sp > 0.01:
            if sp_start is None:
                sp_start, sp_peak = now, 0.0
            sp_peak, sp_last = max(sp_peak, v_sp), now
        elif sp_start is not None and now - sp_last > 0.3:
            hap_note = f", haptics={v_hap:.2f}" if n >= 4 else ""
            log(f"SPEAKER: {sp_last - sp_start + 0.02:.2f}s, peak {sp_peak:.2f}{hap_note}")
            sp_start = None


def main():
    all_args = sys.argv[1:]
    list_devs, device_query, no_hid_route, args = parse_own_args(all_args)

    if list_devs:
        _cmd_list_devices()
        return

    if not args:
        sys.exit(
            'Usage: python launch.py [--list-devices] [--device "<name>"] '
            '[--no-hid-route] "<GoWR.exe>" [args...]'
        )

    if NOPATCH.exists():
        log("nopatch file present — launching untouched")
        sys.exit(subprocess.call(args))

    # --- determine audio endpoint ---
    ep: tuple | None = None
    is_ds_ep = False
    started_dsx = False

    if device_query is not None:
        endpoints = list_all_endpoints()
        matched = find_endpoint_by_query(device_query, endpoints)
        if matched:
            ep = (matched["ep"], matched["name"], matched["dev"])
            is_ds_ep = matched["is_dualsense"]
            log(f"--device matched: {matched['name']} | {matched['dev']} -> wwise_id={matched['wwise_id']}")
        else:
            names = "; ".join(f"{e['name']} ({e['dev']})" for e in endpoints) or "none found"
            log(f"--device {device_query!r} not matched. Active devices: {names}")
            sys.exit(subprocess.call(args))  # never crash Steam — launch untouched
    else:
        ep, started_dsx = ensure_dsx_and_endpoint()
        is_ds_ep = ep is not None

    try:
        if not ep:
            log("DualSense audio endpoint not found — launching untouched")
            sys.exit(subprocess.call(args))

        endpoint_id, name, dev = ep
        dev_id = wwise_id(endpoint_id)
        log(f"endpoint: {name} | {dev} | {endpoint_id} -> wwise_id={dev_id}")

        exe_path = Path(args[0])
        sites = find_patch_sites(exe_path) if exe_path.exists() else None
        if not sites:
            log("Controller_Speaker pattern not found in", exe_path, "— launching untouched")
            sys.exit(subprocess.call(args))

        # HID speaker route: enable onboard speaker for native USB-C (Issue #1 fix)
        if is_ds_ep and not no_hid_route:
            try:
                from dualsense_hid import enable_dualsense_speaker
                enable_dualsense_speaker(log)
            except Exception as e:
                log(f"HID route (non-fatal): {e}")

        si = STARTUPINFO(cb=ctypes.sizeof(STARTUPINFO))
        pi = PROCESS_INFORMATION()
        cmd = subprocess.list2cmdline(args)
        cwd = str(exe_path.parent)
        if not k32.CreateProcessW(
            None, ctypes.create_unicode_buffer(cmd), None, None, False,
            0x4, None, cwd, ctypes.byref(si), ctypes.byref(pi)  # CREATE_SUSPENDED
        ):
            log("CreateProcessW failed:", ctypes.get_last_error())
            sys.exit(subprocess.call(args))

        try:
            log(patch_process(pi.hProcess, sites, dev_id))
        except OSError as e:
            log("Memory patch failed:", e)
        k32.ResumeThread(pi.hThread)
        k32.CloseHandle(pi.hThread)

        # Continuously re-assert HID speaker route every 3 s while GoWR.exe runs
        if is_ds_ep and not no_hid_route:
            _start_hid_route_daemon(pi.hProcess)

        watch_speaker(pi.hProcess, endpoint_id)
        code = wintypes.DWORD()
        k32.GetExitCodeProcess(pi.hProcess, ctypes.byref(code))
        k32.CloseHandle(pi.hProcess)
        log("game exited, code", code.value)
        sys.exit(code.value)
    finally:
        stop_dsx_if_started(started_dsx)


if __name__ == "__main__":
    main()
