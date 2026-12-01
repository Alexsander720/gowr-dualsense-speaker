"""Optional peak meter for the DualSense 4-channel audio endpoint.

DualSense USB audio channel mapping (Windows 4.0 Quadraphonic device):
  ch 1-2 (FL/FR) -> audio DAC: onboard speaker AND/OR 3.5mm jack
                    (controlled by HID Output Report 0x02 audio_control.OUTPUT_PATH_SEL)
  ch 3-4 (BL/BR) -> haptic actuators / voice coils  (vibration, NOT the onboard speaker!)

Requires optional dependency: pip install pycaw comtypes
Can be run standalone to verify speaker/haptics output live:
    python meter.py 60
"""
import ctypes
import sys
import time
from ctypes import c_float, c_uint, POINTER as P

import comtypes
from comtypes import COMMETHOD, GUID, HRESULT, IUnknown, cast, POINTER
from pycaw.pycaw import AudioUtilities


class IAudioMeterInformation(IUnknown):
    _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
    _methods_ = (
        COMMETHOD([], HRESULT, "GetPeakValue", (["out"], P(c_float), "pfPeak")),
        COMMETHOD([], HRESULT, "GetMeteringChannelCount", (["out"], P(c_uint), "pnChannelCount")),
        COMMETHOD([], HRESULT, "GetChannelsPeakValues", (["in"], c_uint, "u32ChannelCount"),
                  (["in"], P(c_float), "afPeakValues")),
    )


def open_meter(endpoint_id: str | None = None):
    comtypes.CoInitialize()
    devices = AudioUtilities.GetAllDevices()
    dev = None
    if endpoint_id:
        target = endpoint_id.lower()
        dev = next((d for d in devices if d.id and d.id.lower() == target), None)
    if dev is None:
        dev = next(
            d for d in devices
            if d.FriendlyName and ("DualSense" in d.FriendlyName or "Wireless Controller" in d.FriendlyName)
            and d.state.value == 1 and d.id and d.id.startswith("{0.0.0.")
        )
    meter = cast(dev._dev.Activate(IAudioMeterInformation._iid_, comtypes.CLSCTX_ALL, None),
                 POINTER(IAudioMeterInformation))
    return meter, meter.GetMeteringChannelCount()


if __name__ == "__main__":
    secs = float(sys.argv[1]) if len(sys.argv) > 1 else 60.0
    meter, n = open_meter()
    ch_note = " (ch1-2: speaker/DAC, ch3-4: haptics)" if n >= 4 else ""
    print(f"Channels: {n}{ch_note}", flush=True)
    mx = [0.0] * n
    t0 = time.time()
    last = 0.0
    arr = (c_float * n)()
    while time.time() - t0 < secs:
        meter.GetChannelsPeakValues(n, arr)
        v = list(arr)
        mx = [max(a, b) for a, b in zip(mx, v)]
        sp_active  = max(v[:2]) > 0.01 if n >= 2 else False
        hap_active = max(v[2:4]) > 0.01 if n >= 4 else False
        if (sp_active or hap_active) and time.time() - last > 0.3:
            sp  = f"{v[0]:.2f}/{v[1]:.2f}" if n >= 2 else "n/a"
            hap = f"{v[2]:.2f}/{v[3]:.2f}" if n >= 4 else "n/a"
            note = ""
            if hap_active and not sp_active:
                note = "  <-- haptics only! ch3-4 = voice coils, NOT onboard speaker"
            print(f"{time.time() - t0:6.1f}s  ch1-2(spk)={sp}  ch3-4(hap)={hap}{note}", flush=True)
            last = time.time()
        time.sleep(0.02)
    print("Peaks:", " ".join(f"ch{i+1}={x:.2f}" for i, x in enumerate(mx)))
