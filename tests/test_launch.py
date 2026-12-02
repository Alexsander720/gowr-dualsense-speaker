"""Unit tests for DualSense HID report layout, CLI arg parsing, and endpoint matching."""
import sys
import os
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from dualsense_hid import (
    build_report,
    DS_REPORT_ID, DS_MIN_SIZE,
    DS_VALID_FLAG0, DS_VALID_FLAG1,
    DS_SPEAKER_VOL, DS_AUDIO_CTRL, DS_AUDIO_CTRL2,
)
from launch import wwise_id, parse_own_args, find_endpoint_by_query


# ---------------------------------------------------------------------------
# HID Output Report 0x02 exact byte layout
# ---------------------------------------------------------------------------

class TestBuildReport(unittest.TestCase):

    def _r(self, size=DS_MIN_SIZE):
        return build_report(size)

    def test_length_minimum(self):
        self.assertEqual(len(self._r()), DS_MIN_SIZE)

    def test_length_larger(self):
        self.assertEqual(len(self._r(63)), 63)

    def test_too_small_raises(self):
        with self.assertRaises(ValueError):
            build_report(DS_MIN_SIZE - 1)

    # --- exact byte values ---

    def test_byte_0_report_id(self):
        self.assertEqual(self._r()[0], DS_REPORT_ID)         # 0x02

    def test_byte_1_valid_flag0(self):
        self.assertEqual(self._r()[1], DS_VALID_FLAG0)        # 0xA0

    def test_byte_2_valid_flag1(self):
        self.assertEqual(self._r()[2], DS_VALID_FLAG1)        # 0x80

    def test_byte_3_motor_right_zero(self):
        self.assertEqual(self._r()[3], 0)

    def test_byte_4_motor_left_zero(self):
        self.assertEqual(self._r()[4], 0)

    def test_byte_5_headphone_vol_zero(self):
        # valid bit 0x10 is NOT set in valid_flag0, so headphone_vol is ignored
        self.assertEqual(self._r()[5], 0)

    def test_byte_6_speaker_vol(self):
        self.assertEqual(self._r()[6], DS_SPEAKER_VOL)        # 0x64 = 100%

    def test_byte_7_mic_vol_zero(self):
        self.assertEqual(self._r()[7], 0)

    def test_byte_8_audio_control(self):
        self.assertEqual(self._r()[8], DS_AUDIO_CTRL)         # 0x30 = OUTPUT_PATH_SEL=3

    def test_bytes_9_10_zero(self):
        r = self._r()
        self.assertEqual(r[9],  0)   # mute_button_led untouched
        self.assertEqual(r[10], 0)   # power_save_control untouched

    def test_bytes_11_to_37_reserved_zero(self):
        r = self._r()
        for i in range(11, 38):
            self.assertEqual(r[i], 0, f"reserved byte [{i}] must be 0")

    def test_byte_38_audio_ctrl2(self):
        self.assertEqual(self._r()[38], DS_AUDIO_CTRL2)       # 0x02 = +6 dB preamp

    def test_bytes_39_to_47_zero(self):
        r = self._r()
        for i in range(39, DS_MIN_SIZE):
            self.assertEqual(r[i], 0, f"byte [{i}] must be 0")

    def test_larger_report_tail_zero(self):
        r = self._r(63)
        for i in range(48, 63):
            self.assertEqual(r[i], 0, f"padding byte [{i}] must be 0")

    # --- safety: motor / trigger / LED valid bits MUST be zero ---

    def test_no_motor_right_valid_bit(self):
        # valid_flag0 bit 0 = 0x01 = motors_right enable
        self.assertEqual(self._r()[1] & 0x01, 0)

    def test_no_motor_left_valid_bit(self):
        # valid_flag0 bit 1 = 0x02 = motors_left enable
        self.assertEqual(self._r()[1] & 0x02, 0)

    def test_no_right_trigger_valid_bit(self):
        # valid_flag0 bit 2 = 0x04 = right adaptive trigger
        self.assertEqual(self._r()[1] & 0x04, 0)

    def test_no_left_trigger_valid_bit(self):
        # valid_flag0 bit 3 = 0x08 = left adaptive trigger
        self.assertEqual(self._r()[1] & 0x08, 0)

    def test_no_headphone_vol_valid_bit(self):
        # valid_flag0 bit 4 = 0x10 = HEADPHONE_VOLUME_ENABLE
        self.assertEqual(self._r()[1] & 0x10, 0)

    def test_speaker_vol_valid_bit_set(self):
        # valid_flag0 bit 5 = 0x20 = SPEAKER_VOLUME_ENABLE (must be set!)
        self.assertNotEqual(self._r()[1] & 0x20, 0)

    def test_audio_control_valid_bit_set(self):
        # valid_flag0 bit 7 = 0x80 = AUDIO_CONTROL_ENABLE (must be set!)
        self.assertNotEqual(self._r()[1] & 0x80, 0)

    def test_audio_control_output_path_sel(self):
        # audio_control[8] bits 5..4 = OUTPUT_PATH_SEL
        # 0x30 = bits 5 and 4 both set => path 3 (mute HP, R-ch -> onboard speaker)
        self.assertEqual((self._r()[8] >> 4) & 0x3, 3)

    def test_audio_ctrl2_preamp_gain(self):
        # audio_ctrl2[38] bits 2..0 = SP_PREAMP_GAIN = 2 (+6 dB)
        self.assertEqual(self._r()[38] & 0x07, 2)


# ---------------------------------------------------------------------------
# CLI arg parsing
# ---------------------------------------------------------------------------

class TestParseOwnArgs(unittest.TestCase):

    def test_no_flags(self):
        ld, dq, nhr, rest = parse_own_args(["GoWR.exe", "--arg"])
        self.assertFalse(ld)
        self.assertIsNone(dq)
        self.assertFalse(nhr)
        self.assertEqual(rest, ["GoWR.exe", "--arg"])

    def test_list_devices_only(self):
        ld, dq, nhr, rest = parse_own_args(["--list-devices"])
        self.assertTrue(ld)
        self.assertEqual(rest, [])

    def test_device_flag(self):
        ld, dq, nhr, rest = parse_own_args(["--device", "Realtek", "GoWR.exe"])
        self.assertFalse(ld)
        self.assertEqual(dq, "Realtek")
        self.assertFalse(nhr)
        self.assertEqual(rest, ["GoWR.exe"])

    def test_no_hid_route(self):
        ld, dq, nhr, rest = parse_own_args(["--no-hid-route", "GoWR.exe"])
        self.assertTrue(nhr)
        self.assertEqual(rest, ["GoWR.exe"])

    def test_combined_device_and_no_hid(self):
        ld, dq, nhr, rest = parse_own_args(["--device", "DS", "--no-hid-route", "GoWR.exe", "steam-arg"])
        self.assertEqual(dq, "DS")
        self.assertTrue(nhr)
        self.assertEqual(rest, ["GoWR.exe", "steam-arg"])

    def test_game_args_all_passed_through(self):
        ld, dq, nhr, rest = parse_own_args(["--no-hid-route", "game.exe", "-dx12", "-nosplash"])
        self.assertEqual(rest, ["game.exe", "-dx12", "-nosplash"])

    def test_list_devices_before_exe(self):
        ld, dq, nhr, rest = parse_own_args(["--list-devices", "GoWR.exe"])
        self.assertTrue(ld)
        self.assertEqual(rest, ["GoWR.exe"])

    def test_empty_argv(self):
        ld, dq, nhr, rest = parse_own_args([])
        self.assertFalse(ld)
        self.assertIsNone(dq)
        self.assertFalse(nhr)
        self.assertEqual(rest, [])

    def test_device_query_with_spaces(self):
        ld, dq, nhr, rest = parse_own_args(["--device", "DualSense Wireless Controller", "GoWR.exe"])
        self.assertEqual(dq, "DualSense Wireless Controller")
        self.assertEqual(rest, ["GoWR.exe"])


# ---------------------------------------------------------------------------
# Endpoint matching
# ---------------------------------------------------------------------------

_ENDPOINTS = [
    {
        "name": "Speakers", "dev": "Realtek(R) Audio",
        "ep": "{0.0.0.00000000}.{aaaa-1111}", "wwise_id": 111, "is_dualsense": False,
    },
    {
        "name": "DualSense Wireless Controller", "dev": "Wireless Controller",
        "ep": "{0.0.0.00000000}.{bbbb-2222}", "wwise_id": 222, "is_dualsense": True,
    },
    {
        "name": "Monitor Speakers", "dev": "NVIDIA High Definition Audio",
        "ep": "{0.0.0.00000000}.{cccc-3333}", "wwise_id": 333, "is_dualsense": False,
    },
]


class TestFindEndpointByQuery(unittest.TestCase):

    def _q(self, query):
        return find_endpoint_by_query(query, _ENDPOINTS)

    def test_exact_ep_id(self):
        self.assertEqual(self._q("{0.0.0.00000000}.{bbbb-2222}")["wwise_id"], 222)

    def test_exact_ep_id_case_insensitive(self):
        self.assertEqual(self._q("{0.0.0.00000000}.{BBBB-2222}")["wwise_id"], 222)

    def test_name_dev_combined_substring(self):
        self.assertEqual(self._q("Speakers (Realtek")["wwise_id"], 111)

    def test_name_substring(self):
        self.assertEqual(self._q("DualSense")["wwise_id"], 222)

    def test_dev_substring(self):
        self.assertEqual(self._q("Realtek")["wwise_id"], 111)

    def test_dev_substring_nvidia(self):
        self.assertEqual(self._q("NVIDIA")["wwise_id"], 333)

    def test_case_insensitive_name(self):
        self.assertEqual(self._q("dualsense")["wwise_id"], 222)

    def test_no_match_returns_none(self):
        self.assertIsNone(self._q("Blue Yeti"))

    def test_empty_query_no_crash(self):
        # Empty string matches the first entry that contains "" (all do) — consistent behaviour
        result = self._q("")
        self.assertIsNotNone(result)


# ---------------------------------------------------------------------------
# wwise_id FNV-1 hash
# ---------------------------------------------------------------------------

class TestWwiseId(unittest.TestCase):

    def test_controller_speaker(self):
        # Must equal DEV_SPEAKER from patch_bank.py
        self.assertEqual(wwise_id("Controller_Speaker"), 1334442663)

    def test_case_folding_uppercase(self):
        # FNV-1 applies ASCII lowercase before hashing
        self.assertEqual(wwise_id("HELLO"), wwise_id("hello"))

    def test_case_folding_mixed(self):
        self.assertEqual(wwise_id("Controller_Speaker"), wwise_id("CONTROLLER_SPEAKER"))

    def test_deterministic(self):
        s = "some_wwise_event_name"
        self.assertEqual(wwise_id(s), wwise_id(s))


class TestHidRouteDaemon(unittest.TestCase):

    def test_daemon_reasserts_until_process_exits(self):
        import threading
        from unittest import mock
        import launch

        done = threading.Event()
        wait_results = iter([0x102, 0x102, 0x102, 0])  # 3 timeouts, then process exit
        calls = []

        def fake_wait(h, ms):
            self.assertEqual(ms, 3000)
            res = next(wait_results, 0)
            if res == 0:
                done.set()
            return res

        def fake_enable(log_fn=None):
            calls.append(log_fn)
            return []

        with mock.patch.object(launch.k32, "WaitForSingleObject", side_effect=fake_wait), \
             mock.patch("dualsense_hid.enable_dualsense_speaker", side_effect=fake_enable):
            launch._start_hid_route_daemon(12345)
            self.assertTrue(done.wait(timeout=2.0))

        self.assertEqual(len(calls), 3)
        self.assertTrue(all(fn is None for fn in calls))


if __name__ == "__main__":
    unittest.main(verbosity=2)
