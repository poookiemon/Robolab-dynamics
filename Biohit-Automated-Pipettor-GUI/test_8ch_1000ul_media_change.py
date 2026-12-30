#!/usr/bin/env python3
"""
End-to-End Kinematics, 8-Nozzle Socket Occupancy, Head-Switch, and Zero-Cross-Contamination
Verification Suite for the 8x1000 uL EHM Media Change Protocol (Plate 5 & Plate 6).
"""

import os
import sys
import tkinter as tk

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from working import Pipettor, Labware
from generate_8ch_1000ul_ehm_media_change import build_8ch_ehm_media_change_steps
from lims_master_gui import LIMSMasterApp


ROWS = "ABCDEFGH"


def parse_channel_mask(ch_str: str):
    """'A-C' -> [0, 1, 2], 'H' -> [7], 'A-H' -> [0..7]."""
    ch_str = ch_str.strip().upper()
    if "-" in ch_str:
        a, b = ch_str.split("-", 1)
        return list(range(ROWS.index(a), ROWS.index(b) + 1))
    return [ROWS.index(c) for c in ch_str.replace(",", "") if c in ROWS]


def test_head_reconfigure():
    print("--- 1. Testing 1x200 uL <-> 8x1000 uL Live Head Reconfiguration ---")
    p = Pipettor(tip_volume=200.0, multichannel=False)
    assert not p.multichannel and p.tip_volume == 200.0 and p.channels == 1

    class MockRealDriver:
        def __init__(self):
            self._AbstractPipettor__multichannel = False
            self._tip_vol = 200

        @property
        def is_multichannel(self):
            return self._AbstractPipettor__multichannel

        @property
        def tip_volume(self):
            return self._tip_vol

        @tip_volume.setter
        def tip_volume(self, v):
            if v == 200 and self.is_multichannel:
                raise RuntimeError("OperationNotSupported: Multi-channel requires 1000uL")
            self._tip_vol = v

    mock_hw = MockRealDriver()
    p.hardware = mock_hw

    ok, msg = p.reconfigure(1000.0, True)
    assert ok, msg
    assert p.multichannel is True and p.tip_volume == 1000.0 and p.channels == 8
    assert mock_hw.is_multichannel is True and mock_hw.tip_volume == 1000

    ok2, msg2 = p.reconfigure(200.0, False)
    assert ok2, msg2
    assert p.multichannel is False and p.tip_volume == 200.0 and p.channels == 1
    assert mock_hw.is_multichannel is False and mock_hw.tip_volume == 200
    print("PASS: Live in-place driver head switching verified without COM teardown or OperationNotSupported.")


def simulate_all_8ch_media_change(app: LIMSMasterApp, name: str, steps, loaded_cols):
    print(f"\n--- Simulating All 8 Channels Variant: {name} ({len(steps)} steps) ---")
    lw_dir = app.get_labware_dir()
    app.switch_pipettor_head(True, quiet=True)
    for empty_s in ("Slot_1", "Slot_2"):
        app.lims.deck_labware.pop(empty_s, None)
    for s_name, lw_file in {
        "Slot_3": "myriamed_48_well.json",
        "Slot_4": "tip_rack_1000ul.json",
        "Slot_5": "myriamed_48_well.json",
        "Slot_6": "reservoir_7_column.json",
    }.items():
        lp = os.path.join(lw_dir, lw_file)
        app.lims.deck_labware[s_name] = Labware(lp)
        app.lims.deck_labware[s_name].source_file = lw_file
    app.sync_deck_manager()
    app.eight_ch_cal_offset = {"X": 0.0, "Y": 0.0, "Z": 0.0}

    # Initialize Slot_4 96-socket rack state: True = tip standing in socket
    rack = {
        (r_idx, c_idx): ((c_idx + 1) in loaded_cols)
        for r_idx in range(8)
        for c_idx in range(12)
    }

    mounted = [False] * 8
    removed_wells = {"Slot_3": set(), "Slot_5": set()}
    filled_wells = {"Slot_3": set(), "Slot_5": set()}
    held_media = None

    for idx, step in enumerate(steps, 1):
        action = step["action"]
        slot = step["slot"]
        well = step["well"]
        tx, ty = app._resolve_step_xy(step, slot, well)

        is_8ch = bool(app.lims.pipettor.multichannel or step.get("eight_ch_symmetric"))
        if action == "Pick Up Tip":
            tz = 90.50 if is_8ch else 55.09
        elif action == "Discard Tip" and step.get("discard_z_override") is not None:
            tz = float(step["discard_z_override"])
        else:
            tz = app._calculate_z(action, app.lims.deck_labware.get(slot), well, "auto", 0.0, slot)
            lw_kind = app._lw_kind(app.lims.deck_labware.get(slot))
            is_already_cal = getattr(app.lims.deck_labware.get(slot), 'is_8ch_calibrated', False) or lw_kind in ("ehm48", "reservoir_7", "reservoir_6", "waste")
            if is_8ch and not is_already_cal:
                tz = max(0.0, tz - app.EIGHT_CH_TIP_Z_COMP_MM)

        # Strict workspace envelope checks
        assert 0.0 <= tx <= 263.0, f"Step {idx} X out of bounds: {tx}"
        assert 0.0 <= ty <= 212.0, f"Step {idx} Y out of bounds: {ty} ({step.get('label')})"
        assert 0.0 <= tz <= 102.0, f"Step {idx} Z out of bounds: {tz} ({step.get('label')})"

        # All 8 channels MUST be mounted and active for every single step
        assert step["mounted_channels"] == "A-H", f"Step {idx}: Expected A-H, got {step['mounted_channels']}"

        if action == "Pick Up Tip":
            assert not any(mounted), f"Step {idx}: Pick Up Tip called while tips still mounted"
            c_idx = round((105.12 - tx) / 9.0)
            assert 0 <= c_idx < 12
            for r_idx in range(8):
                assert rack[(r_idx, c_idx)], f"Step {idx}: Tip missing at Slot 4 {ROWS[r_idx]}{c_idx+1}"
                rack[(r_idx, c_idx)] = False
            mounted = [True] * 8

        elif action == "Discard Tip":
            assert all(mounted), f"Step {idx}: Discard called without 8 tips mounted"
            if slot == "Slot_4":
                assert abs(tz - 40.5) < 1e-6
                c_idx = round((105.12 - tx) / 9.0)
                for r_idx in range(8):
                    assert not rack[(r_idx, c_idx)], f"Step {idx}: Drop collision at Slot 4 {ROWS[r_idx]}{c_idx+1}"
                    rack[(r_idx, c_idx)] = True
            else:
                assert slot == "Slot_6"
            mounted = [False] * 8
            held_media = None

        elif action == "Aspirate Media":
            assert all(mounted)
            if slot in ("Slot_3", "Slot_5"):
                assert abs(tz - 24.17) < 1e-6, f"Expected EHM aspirate 24.17mm, got {tz}"
                col_num = int(well[1:])
                for r in ROWS:
                    removed_wells[slot].add(f"{r}{col_num}")
                held_media = "OLD_MEDIA"
            elif slot == "Slot_6":
                assert abs(tz - 90.42) < 1e-6, f"Expected 7-well reservoir aspirate 90.42mm, got {tz}"
                held_media = well

        elif action == "Dispense Media":
            assert all(mounted)
            if slot == "Slot_6":
                assert abs(tz - 8.37) < 1e-6, f"Expected 7-well reservoir dispense 8.37mm, got {tz}"
                assert held_media == "OLD_MEDIA"
            elif slot in ("Slot_3", "Slot_5"):
                assert abs(tz - 14.17) < 1e-6, f"Expected EHM dispense 14.17mm (~10mm above bottom), got {tz}"
                col_num = int(well[1:])
                for r in ROWS:
                    w_id = f"{r}{col_num}"
                    assert w_id not in filled_wells[slot], f"Step {idx}: Duplicate fill {w_id}"
                    filled_wells[slot].add(w_id)

    all_48 = {f"{r}{c}" for r in ROWS for c in range(1, 7)}
    assert filled_wells["Slot_3"] == all_48, "Plate 5 fresh media fill incomplete!"
    assert filled_wells["Slot_5"] == all_48, "Plate 6 fresh media fill incomplete!"
    if len(steps) >= 50:
        assert removed_wells["Slot_3"] == all_48, "Plate 5 old removal incomplete!"
        assert removed_wells["Slot_5"] == all_48, "Plate 6 old removal incomplete!"

    print(f"PASS: {name} -> 96/96 wells verified, All 8 Channels full parallel, 0 collisions, all XYZ in bounds!")


def simulate_protocol_variant(app: LIMSMasterApp, name: str, steps, loaded_cols, pre_removed_tips=()):
    print(f"\n--- Simulating Variant: {name} ({len(steps)} steps) ---")
    lw_dir = app.get_labware_dir()
    app.switch_pipettor_head(True, quiet=True)
    for empty_s in ("Slot_1", "Slot_2"):
        app.lims.deck_labware.pop(empty_s, None)
    for s_name, lw_file in {
        "Slot_3": "myriamed_48_well.json",
        "Slot_4": "tip_rack_1000ul.json",
        "Slot_5": "myriamed_48_well.json",
        "Slot_6": "reservoir_6_column.json",
    }.items():
        lp = os.path.join(lw_dir, lw_file)
        app.lims.deck_labware[s_name] = Labware(lp)
        app.lims.deck_labware[s_name].source_file = lw_file
    app.sync_deck_manager()
    app.eight_ch_cal_offset = {"X": 0.0, "Y": 0.0, "Z": 0.0}

    # Initialize Slot_4 96-socket rack state: True = tip standing in socket
    rack = {
        (r_idx, c_idx): ((c_idx + 1) in loaded_cols)
        for r_idx in range(8)
        for c_idx in range(12)
    }
    for tip_id in pre_removed_tips:
        r_i = ROWS.index(tip_id[0])
        c_i = int(tip_id[1:]) - 1
        rack[(r_i, c_i)] = False

    mounted = [False] * 8  # True if tip currently mounted on channel 0..7
    tip_taint = [None] * 8  # Tracks condition/waste touched by each mounted tip
    res_taint = {f"A{i}": set() for i in range(1, 7)}

    # Expected drug layout per plate & row:
    expected_p5 = {
        "A": ("A1", "Drug 11"), "B": ("A1", "Drug 11"), "C": ("A1", "Drug 11"),
        "D": ("A2", "Drug 12"), "E": ("A2", "Drug 12"), "F": ("A2", "Drug 12"),
        "G": ("A3", "Drug 13"), "H": ("A3", "Drug 13"),
    }
    expected_p6 = {
        "A": ("A3", "Drug 13"),
        "B": ("A4", "Drug 14"), "C": ("A4", "Drug 14"), "D": ("A4", "Drug 14"),
        "E": ("A5", "Drug 15"), "F": ("A5", "Drug 15"), "G": ("A5", "Drug 15"),
        "H": ("A4", "Control"),
    }
    removed_wells = {"Slot_3": set(), "Slot_5": set()}
    filled_wells = {"Slot_3": {}, "Slot_5": {}}
    held_source_lane = None

    for idx, step in enumerate(steps, 1):
        action = step["action"]
        slot = step["slot"]
        well = step["well"]
        tx, ty = app._resolve_step_xy(step, slot, well)

        is_8ch = bool(app.lims.pipettor.multichannel or step.get("eight_ch_symmetric"))
        if action == "Pick Up Tip":
            tz = 90.50 if is_8ch else 55.09
        elif action == "Discard Tip" and step.get("discard_z_override") is not None:
            tz = float(step["discard_z_override"])
        else:
            tz = app._calculate_z(action, app.lims.deck_labware.get(slot), well, "auto", 0.0, slot)
            lw_kind = app._lw_kind(app.lims.deck_labware.get(slot))
            is_already_cal = getattr(app.lims.deck_labware.get(slot), 'is_8ch_calibrated', False) or lw_kind in ("ehm48", "reservoir_7", "reservoir_6", "waste")
            if is_8ch and not is_already_cal:
                tz = max(0.0, tz - app.EIGHT_CH_TIP_Z_COMP_MM)

        # Strict machine workspace envelope checks (max machine travel: X 300mm, Y 300mm, Z 103.5mm)
        assert 0.0 <= tx <= 263.0, f"Step {idx} X out of bounds: {tx}"
        assert 0.0 <= ty <= 225.0, f"Step {idx} Y out of bounds: {ty} ({step.get('label')})"
        assert 0.0 <= tz <= 102.0, f"Step {idx} Z out of bounds: {tz} ({step.get('label')})"

        expected_ch = parse_channel_mask(step["mounted_channels"])

        if action == "Pick Up Tip":
            assert not any(mounted), f"Step {idx}: Pick Up Tip called while tips still mounted: {mounted}"
            c_idx = round((105.60 - tx) / 9.0)
            assert 0 <= c_idx < 12, f"Step {idx}: Invalid tip column X={tx}"

            actual_picked = []
            for ch in range(8):
                nozzle_y = (ty - 31.5) + ch * 9.0
                r_float = (nozzle_y - 53.02) / 9.0
                r_idx = round(r_float)
                assert abs(r_float - r_idx) < 1e-4, f"Step {idx}: Misaligned row Y={nozzle_y}"
                if 0 <= r_idx < 8:
                    if rack[(r_idx, c_idx)]:
                        rack[(r_idx, c_idx)] = False
                        mounted[ch] = True
                        tip_taint[ch] = "CLEAN"
                        actual_picked.append(ch)
            assert actual_picked == expected_ch, (
                f"Step {idx} ({step.get('label')}): Expected channels {expected_ch}, "
                f"but physically picked {actual_picked}!"
            )

        elif action == "Discard Tip":
            active_ch = [c for c in range(8) if mounted[c]]
            assert active_ch == expected_ch, f"Step {idx}: Expected mounted {expected_ch}, got {active_ch}"
            if slot == "Slot_4":
                assert abs(tz - 40.5) < 1e-6, f"Step {idx}: Rack drop/shovel Z must be 42.0mm, got {tz}"
                c_idx = round((105.12 - tx) / 9.0)
                for ch in range(8):
                    nozzle_y = (ty - 31.5) + ch * 9.0
                    r_idx = round((nozzle_y - 53.02) / 9.0)
                    if 0 <= r_idx < 8:
                        # Bare nozzles MUST NOT hit a standing tip, and dropped tips MUST land in an empty socket!
                        assert not rack[(r_idx, c_idx)], (
                            f"Step {idx} ({step.get('label')}): COLLISION at Slot_4 {ROWS[r_idx]}{c_idx + 1} "
                            f"(socket already occupied)!"
                        )
                        if mounted[ch]:
                            if step.get("is_shovel_place"):
                                assert tip_taint[ch] == "CLEAN", "Shoveled tip must be 100% clean!"
                            rack[(r_idx, c_idx)] = True
            else:
                assert slot == "Slot_6" and well == "A6" and abs(tz - 48.0) < 1e-6
            mounted = [False] * 8
            tip_taint = [None] * 8
            held_source_lane = None

        elif action == "Aspirate Media":
            active_ch = [c for c in range(8) if mounted[c]]
            assert active_ch == expected_ch
            if slot in ("Slot_3", "Slot_5"):
                # Old media removal from EHM plate (User calibrated Z = 24.17 mm)
                assert abs(tz - 24.17) < 1e-6, f"Expected 24.17mm, got {tz}"
                col_num = int(well[1:])
                for ch in active_ch:
                    w_id = f"{ROWS[ch]}{col_num}"
                    removed_wells[slot].add(w_id)
                    tip_taint[ch] = f"OLD_{slot}_{ROWS[ch]}"
                held_source_lane = "OLD_MEDIA"
            elif slot == "Slot_6":
                # Fresh media aspiration from Reservoir (Z = 90.42mm)
                assert abs(tz - 90.42) < 1e-4 or abs(tz - 80.5) < 1e-4, f"Expected 90.42mm or 80.5mm, got {tz}"
                lbl = step.get("label", "")
                if "Control" in lbl:
                    # CRITICAL: R4 must have ZERO drug taint when Control is aspirated!
                    assert len(res_taint[well]) == 0, f"Step {idx}: R4 contaminated before Control: {res_taint[well]}"
                    cond = "Control"
                else:
                    cond = next(d for d in ("Drug 11", "Drug 12", "Drug 13", "Drug 14", "Drug 15") if d in lbl)
                    res_taint[well].add(cond)
                for ch in active_ch:
                    assert tip_taint[ch] in ("CLEAN", cond), (
                        f"Step {idx}: Cross-contamination on Ch {ROWS[ch]} ({tip_taint[ch]} vs {cond})"
                    )
                    tip_taint[ch] = cond
                held_source_lane = (well, cond)

        elif action == "Dispense Media":
            active_ch = [c for c in range(8) if mounted[c]]
            assert active_ch == expected_ch
            if slot == "Slot_6":
                # Dispensing old media waste into reservoir discard lane at brim Z = 8.37 mm
                assert well in ("A1", "A2", "A6", "A7") and (abs(tz - 8.37) < 1e-4 or abs(tz - 57.5) < 1e-4), f"Expected 8.37mm or 57.5mm, got {tz}"
                assert held_source_lane == "OLD_MEDIA"
            elif slot in ("Slot_3", "Slot_5"):
                # Dispensing fresh media onto EHM plate at brim Z = 14.17 mm (~10mm above well bottom)
                assert abs(tz - 14.17) < 1e-6, f"Expected 14.17mm, got {tz}"
                col_num = int(well[1:])
                res_lane, cond = held_source_lane
                exp_map = expected_p5 if slot == "Slot_3" else expected_p6
                for ch in active_ch:
                    r_letter = ROWS[ch]
                    assert exp_map[r_letter] == (res_lane, cond), (
                        f"Step {idx}: Row {r_letter} on {slot} expected {exp_map[r_letter]}, got {(res_lane, cond)}"
                    )
                    w_id = f"{r_letter}{col_num}"
                    assert w_id not in filled_wells[slot], f"Step {idx}: Duplicate fill on {slot} {w_id}"
                    filled_wells[slot][w_id] = (res_lane, cond, step["volume"])

    # Verify all 48 wells of Plate 5 and all 48 wells of Plate 6 received exact fresh media
    all_48 = {f"{r}{c}" for r in ROWS for c in range(1, 7)}
    assert set(filled_wells["Slot_3"].keys()) == all_48, "Plate 5 missing wells!"
    assert set(filled_wells["Slot_5"].keys()) == all_48, "Plate 6 missing wells!"
    if len(loaded_cols) >= 4 and len(steps) >= 44:
        assert removed_wells["Slot_3"] == all_48, "Plate 5 old media removal incomplete!"
        assert removed_wells["Slot_5"] == all_48, "Plate 6 old media removal incomplete!"

    print(f"PASS: {name} -> 96/96 wells verified, 0 nozzle/tip collisions, 0 cross-contamination, all XYZ in bounds!")


def main():
    test_head_reconfigure()

    root = tk.Tk()
    root.withdraw()
    try:
        app = LIMSMasterApp(root)

        # 1a. All 8 Channels Full Media Change (56 steps 1-to-1: 4 full tip cols, 96/96 wells, 50uL air cushion)
        steps_all8_full_1to1 = build_8ch_ehm_media_change_steps(
            include_old_media_removal=True,
            remove_vol_ul=550.0,
            fresh_vol_ul=500.0,
            tip_drop_mode="rack_graveyard",
            media_addition_mode="all_8ch",
            p5_res_lane=6,
            p6_res_lane=7,
            p5_waste_lane=1,
            p6_waste_lane=2,
            reservoir_labware="reservoir_7_column.json",
            multi_dispense=False,
        )
        assert len(steps_all8_full_1to1) == 56, f"Expected 56 steps, got {len(steps_all8_full_1to1)}"
        simulate_all_8ch_media_change(app, "All 8 Channels Full Media Change 1-to-1 (56 steps)", steps_all8_full_1to1, loaded_cols={1, 2, 3, 4})

        # 1b. All 8 Channels Full Media Change (44 steps multi-dispense / pooled removal: 4 full tip cols, 96/96 wells)
        steps_all8_full_multi = build_8ch_ehm_media_change_steps(
            include_old_media_removal=True,
            remove_vol_ul=500.0,
            fresh_vol_ul=500.0,
            tip_drop_mode="rack_graveyard",
            media_addition_mode="all_8ch",
            p5_res_lane=6,
            p6_res_lane=7,
            p5_waste_lane=1,
            p6_waste_lane=2,
            reservoir_labware="reservoir_7_column.json",
            multi_dispense=True,
        )
        assert len(steps_all8_full_multi) == 44, f"Expected 44 steps, got {len(steps_all8_full_multi)}"
        simulate_all_8ch_media_change(app, "All 8 Channels Full Media Change Multi-Dispense (44 steps)", steps_all8_full_multi, loaded_cols={1, 2, 3, 4})

        # 2a. All 8 Channels Fresh Media Only (28 steps 1-to-1: 2 full tip cols, 96/96 wells)
        steps_all8_fresh_1to1 = build_8ch_ehm_media_change_steps(
            include_old_media_removal=False,
            fresh_vol_ul=500.0,
            tip_drop_mode="rack_graveyard",
            media_addition_mode="all_8ch",
            p5_res_lane=6,
            p6_res_lane=7,
            p5_waste_lane=1,
            p6_waste_lane=2,
            reservoir_labware="reservoir_7_column.json",
            multi_dispense=False,
        )
        assert len(steps_all8_fresh_1to1) == 28, f"Expected 28 steps, got {len(steps_all8_fresh_1to1)}"
        simulate_all_8ch_media_change(app, "All 8 Channels Fresh Media Only 1-to-1 (28 steps)", steps_all8_fresh_1to1, loaded_cols={1, 2})

        # 2b. All 8 Channels Fresh Media Only (22 steps multi-dispense: 2 full tip cols, 96/96 wells)
        steps_all8_fresh_multi = build_8ch_ehm_media_change_steps(
            include_old_media_removal=False,
            fresh_vol_ul=500.0,
            tip_drop_mode="rack_graveyard",
            media_addition_mode="all_8ch",
            p5_res_lane=6,
            p6_res_lane=7,
            p5_waste_lane=1,
            p6_waste_lane=2,
            reservoir_labware="reservoir_7_column.json",
            multi_dispense=True,
        )
        assert len(steps_all8_fresh_multi) == 22, f"Expected 22 steps, got {len(steps_all8_fresh_multi)}"
        simulate_all_8ch_media_change(app, "All 8 Channels Fresh Media Only Multi-Dispense (22 steps)", steps_all8_fresh_multi, loaded_cols={1, 2})

        # 3. Legacy Multi-Drug Offset with Shovel (128 steps)
        steps_legacy_shovel = build_8ch_ehm_media_change_steps(
            include_old_media_removal=True,
            remove_vol_ul=550.0,
            fresh_vol_ul=500.0,
            tip_drop_mode="rack_graveyard",
            use_shovel=True,
            media_addition_mode="offset_drugs",
            reservoir_labware="reservoir_6_column.json",
            waste_lane=6,
        )
        simulate_protocol_variant(app, "Legacy Offset (Shovel + Rack Graveyard)", steps_legacy_shovel, loaded_cols={1, 2, 3, 4})

        # 4. Legacy Multi-Drug Offset Zero-Shovel Fallback
        steps_legacy_no_shovel = build_8ch_ehm_media_change_steps(
            include_old_media_removal=True,
            remove_vol_ul=550.0,
            fresh_vol_ul=500.0,
            tip_drop_mode="rack_graveyard",
            use_shovel=False,
            media_addition_mode="offset_drugs",
            reservoir_labware="reservoir_6_column.json",
            waste_lane=6,
        )
        simulate_protocol_variant(
            app,
            "Legacy Offset (Zero-Shovel Fallback)",
            steps_legacy_no_shovel,
            loaded_cols={1, 2, 3, 4, 5},
            pre_removed_tips=("E4", "E5"),
        )

        # 5. Ca2+ Curve (8 mM & 7 mM) + Wait & FOC48 on Machine 1 Slots 3..6
        test_ca2_curve_foc48(app)
    finally:
        try:
            app.on_closing()
        except Exception:
            pass

    print("\n======================================================================")
    print("ALL 8x1000 uL EHM MEDIA CHANGE VERIFICATION TESTS PASSED (6/6)!")
    print("======================================================================")


def test_ca2_curve_foc48(app):
    """Verify Ca2+ Curve (8 mM & 7 mM) + Wait & FOC48 protocols, Slot_5 reservoir XY, and FOC48/Wait runtime overrides."""
    import json
    import time as _time
    import foc_automation

    app.switch_machine_profile("machine_1_8x1000", save_to_disk=False)
    app.switch_pipettor_head("8-Channel Multi (8×1000 µL)", quiet=True)

    # 1. Machine 1 protocol dropdown exposes both 8 mM and 7 mM Ca2+ Curve + Wait & FOC48
    m1_protos = app._get_protocols_for_pipettor("8-Channel Multi (8×1000 µL)")
    assert "Ca2+ Curve (8 mM High-Ca) + Wait & FOC48" in m1_protos
    assert "Ca2+ Curve (7 mM High-Ca) + Wait & FOC48" in m1_protos

    # 2. Verify JSON structure for both 8 mM and 7 mM versions
    loaded = {}
    for ca_mm in (8, 7):
        fn = f"ca2_curve_8ch_1000ul_{ca_mm}mM_foc48.json"
        fp = app.resolve_protocol_path(fn)
        assert fp and os.path.exists(fp), f"Missing {fn}"
        with open(fp, "r") as f:
            seq = json.load(f)
        loaded[ca_mm] = seq
        picks = [s for s in seq if s.get("action") == "Pick Up Tip"]
        drops = [s for s in seq if s.get("action") == "Discard Tip"]
        waits = [s for s in seq if s.get("action") == "System: Incubate (Wait)"]
        focs = [s for s in seq if s.get("action") == "System: FOC48 Measurement"]
        mixes = [s for s in seq if s.get("action") == "Mix Well"]
        res_asps = [s for s in seq if s.get("action") == "Aspirate Media" and s.get("slot") == "Slot_5"]
        assert len(picks) == 1 and picks[0]["slot"] == "Slot_3" and picks[0]["well"] == "A1"
        assert len(drops) == 1 and drops[0]["slot"] == "Slot_6" and drops[0]["well"] == "A1"
        assert len(waits) == 24 and all(w["volume"] == 180.0 for w in waits)
        assert len(focs) == 24
        assert len(mixes) == 24 * 6 and all(m["slot"] == "Slot_4" and m["mix_cycles"] == 5 and m["mix_volume"] == 500.0 for m in mixes)
        assert res_asps and all(s["well"] in ("A1", "A2", "A3", "A4", "A5", "A6", "A7") for s in res_asps)

        # Verify tip liquid capacity never exceeds 1000 uL/ch anywhere in the full protocol
        held_ch = 0.0
        for st_idx, st_chk in enumerate(seq):
            act_chk = st_chk.get("action")
            if act_chk == "Aspirate Media":
                held_ch += float(st_chk.get("volume", 0.0) or 0.0)
                assert held_ch <= 1000.0 + 1e-6, f"{fn} step {st_idx} overfills tip: {held_ch} uL/ch"
            elif act_chk == "Dispense Media":
                held_ch = max(0.0, held_ch - float(st_chk.get("volume", 0.0) or 0.0))

        # Verify pre-run per-slot volume calculation keeps every Slot_5 well <= 26.0 mL (leaving >=4 mL dead vol in 30 mL wells)
        vol_info = app._analyze_protocol_slot_volumes(
            seq,
            is_multichannel=True,
            deck_setup={"Slot_3": "tip_rack_1000ul.json", "Slot_4": "myriamed_48_well.json", "Slot_5": "reservoir_7_column.json", "Slot_6": "waste_trough.json"},
        )
        assert not vol_info["warnings"], f"{fn} should have 0 capacity warnings under 26 mL cap, got {vol_info['warnings']}"
        s5_wells = vol_info["slots"]["Slot_5"]["wells_aspirated_ml"]
        assert all(w_ml <= 26.0 + 1e-4 for w_ml in s5_wells.values()), f"{fn} Slot_5 well exceeded 26.0 mL cap: {s5_wells}"
        assert vol_info["slots"]["Slot_5"]["max_pull"] == (8, 900.0), f"Expected max pull (8, 900.0), got {vol_info['slots']['Slot_5']['max_pull']}"

    # Verify capacity warnings fire cleanly if a protocol draws > 27 mL or > 30 mL from a Slot_5 7-col lane
    warn_seq_near = [{"action": "Aspirate Media", "slot": "Slot_5", "well": "A1", "volume": 900.0, "labware": "reservoir_7_column.json", "eight_ch_symmetric": True, "mounted_channels": "A-H"}] * 4
    warn_near = app._analyze_protocol_slot_volumes(warn_seq_near, is_multichannel=True, deck_setup={"Slot_5": "reservoir_7_column.json"})
    assert any("NEAR 30 mL LIMIT" in w for w in warn_near["warnings"]), f"Expected near-30mL warning, got {warn_near}"
    warn_seq_over = warn_seq_near + [{"action": "Aspirate Media", "slot": "Slot_5", "well": "A1", "volume": 900.0, "labware": "reservoir_7_column.json", "eight_ch_symmetric": True, "mounted_channels": "A-H"}]
    warn_over = app._analyze_protocol_slot_volumes(warn_seq_over, is_multichannel=True, deck_setup={"Slot_5": "reservoir_7_column.json"})
    assert any("OVER 30 mL CAPACITY" in w for w in warn_over["warnings"]), f"Expected over-30mL warning, got {warn_over}"

    # 3. Verify Slot_5 vs Slot_6 7-column reservoir coordinates
    app.lims.deck_labware.clear()
    for slot_n, lw_fn in [("Slot_3", "tip_rack_1000ul.json"), ("Slot_4", "myriamed_48_well.json"), ("Slot_5", "reservoir_7_column.json"), ("Slot_6", "waste_trough.json")]:
        lw = Labware(os.path.join(app.get_labware_dir(), lw_fn))
        lw.source_file = lw_fn
        app.lims.deck_labware[slot_n] = lw
        app.deck_manager.slots[slot_n].labware = None
    app.sync_deck_manager()

    expected_s5_x = [246.19, 231.19, 212.44, 193.69, 174.94, 156.19, 143.29]
    for ci, exp_x in enumerate(expected_s5_x, start=1):
        rx, ry = app._resolve_step_xy({"action": "Aspirate Media", "eight_ch_symmetric": True, "mounted_channels": "A-H", "labware": "reservoir_7_column.json"}, "Slot_5", f"A{ci}")
        assert abs(rx - exp_x) < 1e-2 and abs(ry - 183.64) < 1e-2, f"Slot_5 A{ci} expected ({exp_x}, 183.64), got ({rx}, {ry})"
    # Slot_6 Reservoir7Column preserved unchanged
    lw_r7 = Labware(os.path.join(app.get_labware_dir(), "reservoir_7_column.json"))
    lw_r7.source_file = "reservoir_7_column.json"
    app.lims.deck_labware["Slot_6"] = lw_r7
    app.deck_manager.slots["Slot_6"].labware = None
    assert app._calculate_xy("Slot_6", "A4") == (56.31, 183.64)
    # Restore Slot_6 open waste trough
    lw_w = Labware(os.path.join(app.get_labware_dir(), "waste_trough.json"))
    lw_w.source_file = "waste_trough.json"
    app.lims.deck_labware["Slot_6"] = lw_w
    app.deck_manager.slots["Slot_6"].labware = None

    # 4. End-to-end headless run_sequence on step-1 + Wait + FOC48 + Discard slice verifying overrides & XYZ
    seq_8mm = loaded[8]
    # Slice: Tip Pickup (0) + Step 1 removal/addition/mix/wait/foc48 + Final Discard (-1)
    first_foc_idx = next(idx for idx, s in enumerate(seq_8mm) if s.get("action") == "System: FOC48 Measurement")
    test_slice = list(seq_8mm[: first_foc_idx + 1]) + [seq_8mm[-1]]

    class _MockM1Hw:
        def __init__(self):
            self.multichannel = True
            self.tip_volume = 1000.0
            self.z_position = 0.0
            self.z_speed = 8
            self.x_speed = 8
            self.y_speed = 8
            self.tip_pickup_force = 26
            self.aspirate_speed = 1
            self.dispense_speed = 5
            self.z_moves = []
            self.piston = []

        def move_z(self, z, wait=True):
            self.z_position = float(z)
            self.z_moves.append(float(z))

        def move_xy(self, x, y, speed=None, wait=True):
            pass

        def pick_tip(self, lim):
            self.z_position = 86.36

        def eject_tip(self):
            pass

        def aspirate(self, v, wait=True):
            self.piston.append(("asp", float(v)))

        def dispense(self, v, wait=True):
            self.piston.append(("disp", float(v)))

    orig_hw_ready = app.lims.hw.is_initialized
    orig_pip_hw = app.lims.pipettor.hardware
    orig_move_to = app.lims.hw.move_to
    orig_home_z = app.lims.hw.home_z_only
    orig_headless = getattr(app, "headless_test_mode", False)
    orig_enable_mix = getattr(app, "enable_mixing_for_run", True)
    orig_z_home = app.mid_protocol_z_home_var.get() if hasattr(app, "mid_protocol_z_home_var") else True
    orig_sleep = _time.sleep
    orig_exec_foc = foc_automation.execute_foc48_measurement

    mock_hw = _MockM1Hw()
    xy_moves = []
    sleeps = []
    foc_calls = []

    try:
        app.headless_test_mode = True
        app.enable_mixing_for_run = True
        if hasattr(app, "mid_protocol_z_home_var"):
            app.mid_protocol_z_home_var.set(False)
        app.lims.hw.is_initialized = True
        app.lims.pipettor.hardware = mock_hw
        app.lims.hw.move_to = lambda x, y, z, speed=100: xy_moves.append((round(float(x), 2), round(float(y), 2), round(float(z), 2)))
        app.lims.hw.home_z_only = lambda **_k: (True, "mock")
        _time.sleep = lambda s: sleeps.append(float(s))
        foc_automation.execute_foc48_measurement = lambda plate_name="", logger=None: (foc_calls.append(plate_name), True)[1]

        app.reset_tip_rack_memory("Slot_3", announce=False)
        app._worker_has_tip = False
        app.has_tip_var.set(False)
        app.run_foc_experiment = "20261215_PlateA"
        app.run_incubate_wait_override_sec = 45.0
        app.workflow_sequence = test_slice
        app.run_sequence()

        assert foc_calls == ["20261215_PlateA"], f"Expected FOC48 save experiment '20261215_PlateA', got {foc_calls}"
        # Wait slice 45.0s should produce 90 x 0.5s sleeps (vs 360 x 0.5s for 180s)
        assert sleeps.count(0.5) >= 90 and sleeps.count(0.5) < 120, f"Expected 45s wait override (~90x0.5s), got {sleeps.count(0.5)}x0.5s"
        # Wait + FOC48 parked at safety origin (0,0,0)
        assert (0.0, 0.0, 0.0) in xy_moves
        # Slot_3 tips (243.20, 84.58), Slot_4 EHM (105.95, 84.39, Z=35.48), Slot_5 res (246.19, 183.64, Z=90.42), Slot_6 waste (63.9, 186.75, Z=8.37)
        assert (243.20, 84.58, 0.0) in xy_moves, f"Expected Slot_3 tip pickup (243.20, 84.58), got {xy_moves}"
        assert (105.95, 84.39, 0.0) in xy_moves, f"Expected Slot_4 EHM A1 (105.95, 84.39), got {xy_moves}"
        assert (246.19, 183.64, 0.0) in xy_moves
        assert (63.9, 186.75, 0.0) in xy_moves
        assert 90.42 in [round(z, 2) for z in mock_hw.z_moves]
        assert 35.48 in [round(z, 2) for z in mock_hw.z_moves]
        assert 12.97 not in [round(z, 2) for z in mock_hw.z_moves], f"Must NEVER drop to 12.97mm (tip_rack Z): {mock_hw.z_moves}"
        assert 8.37 in [round(z, 2) for z in mock_hw.z_moves]
        # Clean reset after run completes
        assert app.run_foc_experiment is None and app.run_incubate_wait_override_sec is None

        # Regression test: Even if Machine 2 deck (Slot_3 96-plate, Slot_4 tip_rack) was active prior to run,
        # running Ca2+ Curve slice auto-reconciles labware & profile so Slot_3=243.20 and Slot_4 Z=35.48 (never 243.81 or 12.97mm)
        app.switch_machine_profile("machine_2_1_10ul", save_to_disk=False)
        app.session_tip_tracker.clear()
        xy_moves.clear()
        mock_hw.z_moves.clear()
        app._worker_has_tip = False
        app.has_tip_var.set(False)
        app.workflow_sequence = test_slice[:4]
        app.switch_pipettor_head("8-Channel Multi (8×1000 µL)", quiet=True)
        # Intentionally corrupt deck back to Machine 2 layout before run_sequence to test run_sequence guard
        for s_bad, f_bad in (("Slot_3", "generic_96_well_plate.json"), ("Slot_4", "tip_rack_1000ul.json")):
            bad_lw = Labware(os.path.join(app.get_labware_dir(), f_bad))
            bad_lw.source_file = f_bad
            app.lims.deck_labware[s_bad] = bad_lw
        app.sync_deck_manager()
        app.run_sequence()
        assert (243.20, 84.58, 0.0) in xy_moves, f"Guard failed on Slot_3 tip X: {xy_moves}"
        assert 35.48 in [round(z, 2) for z in mock_hw.z_moves], f"Guard failed on Slot_4 EHM Z: {mock_hw.z_moves}"
        assert 12.97 not in [round(z, 2) for z in mock_hw.z_moves], f"Stale tip_rack Z=12.97mm leaked: {mock_hw.z_moves}"
    finally:
        _time.sleep = orig_sleep
        foc_automation.execute_foc48_measurement = orig_exec_foc
        app.lims.hw.is_initialized = orig_hw_ready
        app.lims.pipettor.hardware = orig_pip_hw
        app.lims.hw.move_to = orig_move_to
        app.lims.hw.home_z_only = orig_home_z
        app.headless_test_mode = orig_headless
        app.enable_mixing_for_run = orig_enable_mix
        if hasattr(app, "mid_protocol_z_home_var"):
            app.mid_protocol_z_home_var.set(orig_z_home)
        app.workflow_sequence.clear()
        app.wf_box.delete(0, "end")
        app.apply_default_deck_for_profile("machine_1_8x1000")

    print("PASS: Machine 1 Ca2+ Curve (8 mM & 7 mM) + Wait & FOC48 protocol, Slot_5 reservoir XY, and FOC48/Wait prompt overrides verified!")

    # 5. Verify Per-Slot / Labware X & Y Offsets (Slot_5 myriamed_48_well.json +1.0mm Y vs reservoir untouched & slot-wide)
    try:
        lw_ehm = Labware(os.path.join(app.get_labware_dir(), "myriamed_48_well.json"))
        lw_ehm.source_file = "myriamed_48_well.json"
        lw_res7 = Labware(os.path.join(app.get_labware_dir(), "reservoir_7_column.json"))
        lw_res7.source_file = "reservoir_7_column.json"
        app.lims.deck_labware["Slot_5"] = lw_ehm
        app.deck_manager.slots["Slot_5"].labware = None

        step_s5_ehm = {"action": "Dispense Media", "eight_ch_symmetric": True, "mounted_channels": "A-H", "labware": "myriamed_48_well.json"}
        step_s5_res = {"action": "Aspirate Media", "eight_ch_symmetric": True, "mounted_channels": "A-H", "labware": "reservoir_7_column.json"}
        step_s3_ehm = {"action": "Dispense Media", "eight_ch_symmetric": True, "mounted_channels": "A-H", "labware": "myriamed_48_well.json"}

        nom_s5_ehm = app._resolve_step_xy(step_s5_ehm, "Slot_5", "A1")
        nom_s3_ehm = app._resolve_step_xy(step_s3_ehm, "Slot_3", "A1")
        app.calibrated_heights["slot_xy_offsets"] = {"Slot_5::myriamed_48_well.json": {"X": 0.0, "Y": 1.0}}

        adj_s5_ehm = app._resolve_step_xy(step_s5_ehm, "Slot_5", "A1")
        assert abs(adj_s5_ehm[0] - nom_s5_ehm[0]) < 1e-4 and abs(adj_s5_ehm[1] - (nom_s5_ehm[1] + 1.0)) < 1e-4, (
            f"Expected +1.0mm Y on Slot_5 EHM, got {adj_s5_ehm} vs nominal {nom_s5_ehm}"
        )
        # Labware-specific offset must NOT affect Slot_3 or reservoir_7_column.json on Slot_5
        assert app._resolve_step_xy(step_s3_ehm, "Slot_3", "A1") == nom_s3_ehm
        app.lims.deck_labware["Slot_5"] = lw_res7
        app.deck_manager.slots["Slot_5"].labware = None
        assert app._resolve_step_xy(step_s5_res, "Slot_5", "A1") == (246.19, 183.64)

        # Slot-wide offset applies when no labware-specific entry overrides it
        app.calibrated_heights["slot_xy_offsets"] = {"Slot_5": {"X": -0.5, "Y": 1.0}}
        slotwide_res = app._resolve_step_xy(step_s5_res, "Slot_5", "A1")
        assert abs(slotwide_res[0] - 245.69) < 1e-4 and abs(slotwide_res[1] - 184.64) < 1e-4, f"Got {slotwide_res}"
    finally:
        app.calibrated_heights["slot_xy_offsets"] = {}
        app.apply_default_deck_for_profile("machine_1_8x1000")

    print("PASS: Per-Slot & Labware X/Y Offset adjustments and isolation verified!")

    # 6. Verify FOC48 wait_for_foc_completion ignores unrelated Explorer/Save windows on desktop
    import foc_automation as _fa
    import time as _time2
    orig_is_win = _fa.IS_WINDOWS
    orig_u32 = _fa.user32
    orig_is_proc = _fa.is_process_running
    orig_find_wins = _fa.find_windows_by_title
    orig_sleep2 = _time2.sleep
    try:
        desktop_windows = [
            (9001, "FOC48_DATA", 9999),      # Unrelated Explorer folder
            (9002, "Save Changes", 8888),    # Unrelated editor window
            (101, "FOC48 Recording", 4242),  # Actual FOC48 window (same PID)
        ]
        polls = [0]

        class _FakeUser32:
            def IsWindow(self, h):
                return any(hwnd == h for hwnd, _, _ in desktop_windows)

            def IsWindowVisible(self, h):
                return self.IsWindow(h)

        def _fake_is_proc(pid):
            polls[0] += 1
            if polls[0] >= 2:
                # FOC48 closes cleanly on 2nd poll while unrelated Explorer/Save remain open!
                desktop_windows[:] = [w for w in desktop_windows if w[2] != 4242]
                return False
            return pid == 4242

        def _fake_find_wins(sub, pid=None, exclude_pid=None, ignore_external_apps=False):
            out = []
            for hwnd, title, wpid in desktop_windows:
                if sub.lower() not in title.lower():
                    continue
                if pid is not None and wpid != pid:
                    continue
                if exclude_pid is not None and wpid == exclude_pid:
                    continue
                out.append((hwnd, title))
            return out

        _fa.IS_WINDOWS = True
        _fa.user32 = _FakeUser32()
        _fa.is_process_running = _fake_is_proc
        _fa.find_windows_by_title = _fake_find_wins
        _time2.sleep = lambda s: None

        logs = []
        class _CapLog:
            def info(self, m): logs.append(("INFO", m))
            def warning(self, m): logs.append(("WARN", m))

        ok_wait = _fa.wait_for_foc_completion(foc_pid=4242, main_hwnd=101, duration=0, save_time=1, logger=_CapLog())
        assert ok_wait is True
        assert polls[0] == 2, f"Expected immediate completion after FOC48 closed on poll 2, got {polls[0]} polls"
        assert any("finished recording, saved data" in m for _, m in logs), f"Expected clean finish log, got {logs}"
        assert not any("Timeout" in m for _, m in logs), f"Must NOT time out on unrelated desktop windows: {logs}"
    finally:
        _fa.IS_WINDOWS = orig_is_win
        _fa.user32 = orig_u32
        _fa.is_process_running = orig_is_proc
        _fa.find_windows_by_title = orig_find_wins
        _time2.sleep = orig_sleep2

    print("PASS: FOC48 completion detection strictly ignores unrelated Explorer/'Save' windows!")

    # 7. Verify FOC48 XML selection from import dir, <exportPath> plate listing, and config.json memory
    import tempfile as _tf
    prev_imp = os.environ.get("ROBOLAB_FOC48_IMPORT_DIR")
    prev_cfg = os.environ.get("ROBOLAB_BIOHIT_CONFIG_DIR")
    try:
        with _tf.TemporaryDirectory() as tmp_base:
            imp_dir = os.path.join(tmp_base, "import")
            cfg_dir = os.path.join(tmp_base, "biohit_cfg")
            exp_default = os.path.join(tmp_base, "FOC48_DATA", "2026_default")
            exp_cyt = os.path.join(tmp_base, "FOC48_DATA", "2026_cyt")
            os.makedirs(imp_dir, exist_ok=True)
            os.makedirs(cfg_dir, exist_ok=True)
            os.makedirs(os.path.join(exp_default, "20260917a_autoorgan_plate_1"), exist_ok=True)
            os.makedirs(os.path.join(exp_default, "20260917b_autoorgan_plate_2"), exist_ok=True)
            os.makedirs(os.path.join(exp_cyt, "20261230_ca_curve_plate_A"), exist_ok=True)
            os.makedirs(os.path.join(exp_cyt, "20261230_ca_curve_plate_B"), exist_ok=True)

            # Fake FOC48 executables inside import_dir (dated FOC48_20240227.exe must beat FOC48_autoOrgan.exe)
            fake_exe = os.path.join(imp_dir, "FOC48_20240227.exe")
            with open(fake_exe, "w") as f:
                f.write("")
            with open(os.path.join(imp_dir, "FOC48_autoOrgan.exe"), "w") as f:
                f.write("")

            with open(os.path.join(imp_dir, "myrPlate.xml"), "w") as f:
                f.write(
                    f"<! non-standard comment>\n"
                    f"<exportPath>{exp_default}</exportPath>\n"
                    f"<duration>90</duration>\n<saveTime>60</saveTime>\n"
                )
            with open(os.path.join(imp_dir, "myrPlate_cyt_0.xml"), "w") as f:
                f.write(
                    f"<! Parameters that modify the saving behaviour>\n"
                    f"<exportPath>{exp_cyt}</exportPath>\n"
                    f"<duration>30</duration> <! comment>\n<saveTime>10</saveTime>\n"
                )
            with open(os.path.join(imp_dir, "profiles_settings.xml"), "w") as f:
                f.write("<settings/>")

            os.environ["ROBOLAB_FOC48_IMPORT_DIR"] = imp_dir
            os.environ["ROBOLAB_BIOHIT_CONFIG_DIR"] = cfg_dir

            xmls = _fa.get_available_xml_files()
            assert xmls == ["myrPlate.xml", "myrPlate_cyt_0.xml"], f"Expected myrPlate*.xml with default first, got {xmls}"

            foc_exe, foc_xml = _fa.get_default_paths(xml_path="myrPlate_cyt_0.xml")
            assert foc_exe == fake_exe, f"Expected FOC48 exe in import_dir, got {foc_exe}"
            assert foc_xml == os.path.join(imp_dir, "myrPlate_cyt_0.xml"), f"Unexpected xml path: {foc_xml}"

            cyt_params = _fa.parse_xml_parameters("myrPlate_cyt_0.xml")
            assert cyt_params["duration"] == 30 and cyt_params["saveTime"] == 10
            assert cyt_params["exportPath"] == exp_cyt

            # Exact folder matching must beat legacy 17a/17b substring shortcuts
            idx_exact = _fa.resolve_experiment_index(
                "20261217b_ca_curve",
                ["[20260917b_autoorgan_plate_2]", "[20261217b_ca_curve]"],
                export_path=exp_cyt,
            )
            assert idx_exact == 1, f"Expected exact match Row 1 for 20261217b_ca_curve, got {idx_exact}"

            # GUI combobox dynamic plate refresh + config.json per-protocol persistence
            app.loaded_protocol_name = "[8-CH] Ca2+ Curve (8 mM High-Ca) + Wait & FOC48"
            app.foc_xml_var.set("myrPlate.xml")
            app._refresh_foc48_xml_and_plates(persist=False)
            assert list(app.cbx_foc_exp["values"]) == ["20260917b_autoorgan_plate_2", "20260917a_autoorgan_plate_1"]

            app.foc_xml_var.set("myrPlate_cyt_0.xml")
            app._on_foc48_xml_changed()
            assert list(app.cbx_foc_exp["values"]) == ["20261230_ca_curve_plate_B", "20261230_ca_curve_plate_A"]
            assert app.foc_exp_var.get() == "20261230_ca_curve_plate_B"

            # Verify remembered in config.json and restored for Ca2+ Curve
            assert app.profile_manager.get_foc48_xml(protocol_key="ca2_curve") == "myrPlate_cyt_0.xml"
            app.foc_xml_var.set("myrPlate.xml")
            app._restore_foc48_xml_for_protocol("[8-CH] Ca2+ Curve (7 mM High-Ca) + Wait & FOC48")
            assert app.foc_xml_var.get() == "myrPlate_cyt_0.xml"
            assert list(app.cbx_foc_exp["values"]) == ["20261230_ca_curve_plate_B", "20261230_ca_curve_plate_A"]
    finally:
        if prev_imp is None:
            os.environ.pop("ROBOLAB_FOC48_IMPORT_DIR", None)
        else:
            os.environ["ROBOLAB_FOC48_IMPORT_DIR"] = prev_imp
        if prev_cfg is None:
            os.environ.pop("ROBOLAB_BIOHIT_CONFIG_DIR", None)
        else:
            os.environ["ROBOLAB_BIOHIT_CONFIG_DIR"] = prev_cfg

    print("PASS: FOC48 myrPlate*.xml selector, <exportPath> plate refresh, and config.json persistence verified!")


if __name__ == "__main__":
    main()
