"""Optional generic Steam launcher wrapper for games with native DualSense speaker/haptics over Bluetooth via DSX.

Example (Spider-Man 2, Silent Hill 2 Remake, Death Stranding, Returnal, etc.):
    Steam -> Game -> Properties -> Launch Options:
        "C:\\Path\\To\\pythonw.exe" "C:\\Path\\To\\gowr-dualsense-speaker\\dsx\\dsx_wrap.py" %command%

Requires one-time setup via setup_dsx_autolaunch.ps1.
If DualSense is connected, silently starts elevated DSX, waits for the virtual USB DualSense + HidHide,
runs the game, and softly closes DSX when the game exits. If DualSense is off, launches immediately.
"""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import launch


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit('Usage: python dsx_wrap.py "<path-to-game.exe>" [args...]')
    ep, started_dsx = launch.ensure_dsx_and_endpoint()
    try:
        if ep:
            launch.log(f"[dsx_wrap] launching with DSX ({ep[2]}):", args[0])
        else:
            launch.log("[dsx_wrap] DualSense not connected — launching without DSX:", args[0])
        rc = subprocess.call(args)
        launch.log("[dsx_wrap] game exited, code", rc)
        sys.exit(rc)
    finally:
        launch.stop_dsx_if_started(started_dsx)


if __name__ == "__main__":
    main()
