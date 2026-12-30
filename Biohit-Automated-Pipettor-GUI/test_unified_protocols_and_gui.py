#!/usr/bin/env python3
"""
Test Suite for Unified Protocols and GUI Deck Setup & Loading:
- 8-Channel Multi (8x1000 uL)
- 300 uL Single-Channel
- 20 uL Single-Channel
"""

import json
import os
import sys
import tkinter as tk

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from lims_master_gui import LIMSMasterApp

def test_protocol_files_exist():
    print("--- 1. Testing Protocol JSON File Generation ---")
    repo_root = os.path.dirname(SCRIPT_DIR)
    expected_files = [
        "ehm_8ch_1000ul_media_change_and_drug_7.5uL.json",
        "ehm_8ch_1000ul_media_change_and_drug_5.0uL.json",
        "ehm_8ch_1000ul_dmso_drug_dilution.json",
        "ehm_8ch_1000ul_media_change_plate5_plate6.json",
        "ehm_1ch_10ul_triplicate_drug_addition_7.5uL.json",
        "ehm_1ch_10ul_triplicate_drug_addition_5.0uL.json",
        "ehm_1ch_300ul_media_change_and_drug_7.5uL.json",
        "ehm_1ch_300ul_media_change_and_drug_5.0uL.json",
        "ehm_1ch_300ul_dmso_drug_dilution.json",
        "ehm_1ch_20ul_drug_addition_7.5uL.json",
        "ehm_1ch_20ul_drug_addition_5.0uL.json",
        "ehm_1ch_20ul_dmso_drug_dilution.json",
    ]

    for d in [os.path.join(SCRIPT_DIR, "protocols"), os.path.join(repo_root, "protocols")]:
        for fn in expected_files:
            fp = None
            for root, _, files in os.walk(d):
                if fn in files:
                    fp = os.path.join(root, fn)
                    break
            assert fp and os.path.exists(fp), f"Missing protocol file: {fn} in {d}"
            with open(fp, "r") as f:
                steps = json.load(f)
            assert isinstance(steps, list) and len(steps) > 0, f"Protocol {fn} is empty!"
            # Verify 20uL volumes
            if "20ul" in fn:
                for s in steps:
                    v = float(s.get("volume", 0.0))
                    assert v <= 20.0, f"Step volume {v} exceeds 20 uL in {fn}!"
    print(f"PASS: All {len(expected_files)} protocols verified in both protocol directories.")

def test_gui_loading():
    print("\n--- 2. Testing GUI Protocol Loading & Deck Setup Methods ---")
    root = tk.Tk()
    root.withdraw()
    try:
        app = LIMSMasterApp(root)

        # 1. 8-Channel Media Change + 7.5 uL Drug
        app.switch_pipettor_head(True, quiet=True)
        assert app.lims.pipettor.multichannel is True

        p8_path = LIMSMasterApp.resolve_protocol_path("ehm_8ch_1000ul_media_change_and_drug_7.5uL.json")
        with open(p8_path, "r") as f:
            seq8 = json.load(f)
        app._populate_workflow_from_sequence(seq8, "8-CH Media Change + 7.5uL Drug")
        assert len(app.workflow_sequence) == 72
        assert app.wf_box.size() == 72
        print("PASS: 8-Channel Media Change + 7.5 uL Drug loaded (72 steps).")

        # 2. 8-Channel DMSO Dilution
        p8_dmso = LIMSMasterApp.resolve_protocol_path("ehm_8ch_1000ul_dmso_drug_dilution.json")
        with open(p8_dmso, "r") as f:
            seq8_dmso = json.load(f)
        app._populate_workflow_from_sequence(seq8_dmso, "8-CH DMSO Dilution")
        assert len(app.workflow_sequence) == 26
        print("PASS: 8-Channel DMSO Dilution loaded (26 steps).")

        # 2b. 1-10 µL Single-Channel Dedicated Drug Addition to BOTH EHM Plates
        p10_path = LIMSMasterApp.resolve_protocol_path("ehm_1ch_10ul_drug_addition_to_ehm_7.5uL.json")
        with open(p10_path, "r") as f:
            seq10 = json.load(f)
        app._populate_workflow_from_sequence(seq10, "1-10 uL Drug Addition to EHM 7.5uL")
        assert len(app.workflow_sequence) == 252, f"Expected 252 steps, got {len(app.workflow_sequence)}"
        p1_steps = [s for s in seq10 if s.get("slot") == "Slot_5" and s.get("action") == "Dispense Media"]
        p2_steps = [s for s in seq10 if s.get("slot") == "Slot_6" and s.get("action") == "Dispense Media"]
        assert len(p1_steps) == 48, f"Expected 48 dispenses for Plate 1 (Slot 5), got {len(p1_steps)}"
        assert len(p2_steps) == 42, f"Expected 42 dispenses for Plate 2 (Slot 6), got {len(p2_steps)}"
        assert all(s.get("slot") == "Slot_3" for s in seq10 if s.get("action") == "Aspirate Media"), "All drug aspirations must come from Slot 3"
        pick_tips = [s.get("well") for s in seq10 if s.get("action") == "Pick Up Tip"]
        discard_tips = [s.get("well") for s in seq10 if s.get("action") == "Discard Tip"]
        assert len(pick_tips) == 36, f"Expected 36 tips picked, got {len(pick_tips)}"
        assert len(discard_tips) == 36, f"Expected 36 tips discarded, got {len(discard_tips)}"
        # Verify fresh tips come from Cols 1..5 and graveyard is Cols 7..11
        assert all(int(w[1:]) <= 5 for w in pick_tips), "All fresh tips must be picked from Columns 1..5"
        assert all(int(w[1:]) >= 7 for w in discard_tips), "All used tips must be discarded to Graveyard Columns 7..11"
        assert all(s.get("discard_z_override") == 40.5 for s in seq10 if s.get("action") == "Discard Tip"), "Graveyard discard Z must be 40.5 mm"
        print("PASS: 1-10 µL Single-Channel Drug Addition to Both EHMs verified (252 steps: 36 tips, Slot 3 Drug -> Slot 5 Plt 1 & Slot 6 Plt 2).")

        # 3. 300 uL Single-Channel Media Change + 7.5 uL Drug
        app.switch_pipettor_head(False, quiet=True)
        assert app.lims.pipettor.multichannel is False
        p300_path = LIMSMasterApp.resolve_protocol_path("ehm_1ch_300ul_media_change_and_drug_7.5uL.json")
        with open(p300_path, "r") as f:
            seq300 = json.load(f)
        app._populate_workflow_from_sequence(seq300, "300 uL Media Change + 7.5uL Drug")
        assert len(app.workflow_sequence) == 1372
        print("PASS: 300 uL Single-Channel Media Change + 7.5 uL Drug loaded (1372 steps).")

        # 4. 20 uL Single-Channel Drug Addition (7.5 uL)
        p20_path = LIMSMasterApp.resolve_protocol_path("ehm_1ch_20ul_drug_addition_7.5uL.json")
        with open(p20_path, "r") as f:
            seq20 = json.load(f)
        app._populate_workflow_from_sequence(seq20, "20 uL Drug Addition 7.5uL")
        assert len(app.workflow_sequence) == 206
        print("PASS: 20 uL Single-Channel Drug Addition loaded (206 steps).")

        # 5. 20 uL Single-Channel DMSO Dilution
        p20_dmso = LIMSMasterApp.resolve_protocol_path("ehm_1ch_20ul_dmso_drug_dilution.json")
        with open(p20_dmso, "r") as f:
            seq20_dmso = json.load(f)
        app._populate_workflow_from_sequence(seq20_dmso, "20 uL DMSO Dilution")
        assert len(app.workflow_sequence) == 122
        print("PASS: 20 uL Single-Channel DMSO Dilution loaded (122 steps).")

        # 5b. Verify 7-column and 6-column reservoir options & calibrated depths
        from labware_models import Reservoir6Column, Reservoir7Column
        app.switch_pipettor_head(True, quiet=True)
        res6 = Reservoir6Column(source_file="reservoir_6_column.json")
        res7 = Reservoir7Column(source_file="reservoir_7_column.json")
        assert app._calculate_z("Aspirate Media", res6, "A1", "auto", 0.0, "Slot_6") == 90.42
        assert app._calculate_z("Dispense Media", res6, "A6", "auto", 0.0, "Slot_6") == 8.37
        assert app._calculate_z("Aspirate Media", res7, "A1", "auto", 0.0, "Slot_6") == 90.42
        assert app._calculate_z("Dispense Media", res7, "A7", "auto", 0.0, "Slot_6") == 8.37
        print("PASS: Calibrated heights verified identical (Z=90.42 take, Z=8.37 discard) for both 6-col and 7-col reservoirs.")

        # 6. Test Tip Requirements and Clearance Slots Analysis
        print("\n--- 3. Testing Tip Requirements & Empty Clearance Slots ---")
        # 8-CH protocol check
        ti8, es8, as8 = app._analyze_protocol_tips_and_slots(
            sequence=seq8,
            is_multichannel=True,
            deck_setup={"Slot_1": "plate.json", "Slot_2": "(Empty / Clearance)", "Slot_3": "p5.json", "Slot_4": "tips.json", "Slot_5": "p6.json", "Slot_6": "res.json"},
            slot_descriptions={"Slot_2": "Clearance zone (Empty)"}
        )
        assert any("48 fresh tips" in t for t in ti8), f"Expected 48 tips for 8-ch, got: {ti8}"
        assert "Slot 2" in es8, f"Expected Slot 2 in empty slots, got: {es8}"
        print(f"PASS: 8-CH Tip & Clearance Analysis: {ti8} | Empty: {es8}")

        # 20 uL protocol check
        ti20, es20, as20 = app._analyze_protocol_tips_and_slots(
            sequence=seq20,
            is_multichannel=False,
            deck_setup={"Slot_1": "(Empty / Clearance)", "Slot_2": "res.json", "Slot_3": "plate.json", "Slot_4": "tips.json", "Slot_5": "p1.json", "Slot_6": "p2.json"},
            slot_descriptions={"Slot_1": "Clearance zone (Empty)"}
        )
        assert any("7 fresh tips" in t for t in ti20), f"Expected 7 tips for 20uL, got: {ti20}"
        assert "Slot 1" in es20, f"Expected Slot 1 in empty slots, got: {es20}"
        print(f"PASS: 20 uL Tip & Clearance Analysis: {ti20} | Empty: {es20}")

        # 300 uL protocol check (All slots occupied)
        ti300, es300, as300 = app._analyze_protocol_tips_and_slots(
            sequence=seq300,
            is_multichannel=False,
            deck_setup={"Slot_1": "res.json", "Slot_2": "res.json", "Slot_3": "plate.json", "Slot_4": "tips.json", "Slot_5": "p1.json", "Slot_6": "p2.json"},
            slot_descriptions={"Slot_1": "Fresh", "Slot_2": "Waste", "Slot_3": "Drug", "Slot_4": "Tips", "Slot_5": "P1", "Slot_6": "P2"}
        )
        assert any("20 fresh tips" in t for t in ti300), f"Expected 20 tips for 300uL, got: {ti300}"
        assert len(es300) == 0, f"Expected 0 empty slots for 300uL full deck, got: {es300}"
        print(f"PASS: 300 uL Tip & Clearance Analysis: {ti300} | Empty: {es300}")

        # Check Tab 4 dynamic deck summary widget
        assert hasattr(app, "lbl_deck_summary"), "lbl_deck_summary missing on Tab 4 run_frame"
        app._update_deck_and_tip_preview()
        summary_text = app.lbl_deck_summary.cget("text")
        assert "Tips Needed" in summary_text and "KEEP EMPTY" in summary_text and "Volumes:" in summary_text, f"Summary widget text malformed: {summary_text}"
        print(f"PASS: Tab 4 Live Deck & Tip Summary: {summary_text.replace(chr(10), ' | ')}")

        # 7. Test Single-Source Hardware Selection in '1. Jog & Hardware' & Strict Protocol Runner Filtering
        print("\n--- 4. Testing Hardware-Tab-Only Selection & Dynamic Protocol Dropdown Filtering ---")
        assert hasattr(app, "head_cb"), "head_cb missing in '1. Jog & Hardware' tab"
        assert not hasattr(app, "proto_pipettor_cb"), "Duplicate hardware selector 'proto_pipettor_cb' must NOT exist in Tab 4"
        assert str(app.btn_profile_select.master.master.master) == str(app.tab_jog), "Station Switch button must live inside Tab 1 (Jog & Hardware)"
        assert hasattr(app, "lbl_proto_hardware"), "Read-only Active Hardware indicator missing on Tab 4"
        assert hasattr(app, "proto_workflow_cb"), "proto_workflow_cb missing"
        assert hasattr(app, "btn_load_proto"), "btn_load_proto missing"

        # 7a. Test Machine 2 (8-Channel Multi 1-10 uL) selected in '1. Jog & Hardware'
        app.head_mode_var.set("8-Channel Multi (1-10 µL)")
        app._on_head_mode_combo()
        assert app.active_profile_id == "machine_2_1_10ul"
        assert app.lims.pipettor.multichannel is True
        assert app.lims.pipettor.tip_volume == 10.0
        assert app.proto_pipettor_var.get() == "8-Channel Multi (1-10 µL)"
        assert "Machine 2: 1-10 µL" in app.lbl_station_badge.cget("text")
        if hasattr(app, 'lbl_head_badge'):
            assert "8×10 µL MULTI" in app.lbl_head_badge.cget("text")
        p10_choices = list(app.proto_workflow_cb["values"])
        assert len(p10_choices) == 12
        assert any("7.5 µL" in c for c in p10_choices)
        assert not any("Media Change" in c or "DMSO-Drug" in c or "Ca2+ Curve" in c for c in p10_choices), (
            f"Tab 4 leaked non-M2 protocols: {p10_choices}"
        )
        print(f"PASS: Machine 2 selected in Hardware tab -> {len(p10_choices)} M2-only protocols populated: {p10_choices}")

        # 7b. Test Machine 3 (300 uL Single-Channel) selected in '1. Jog & Hardware'
        app.head_mode_var.set("300 µL Single-Channel")
        app._on_head_mode_combo()
        assert app.active_profile_id == "machine_3_300ul"
        assert app.lims.pipettor.multichannel is False
        assert app.lims.pipettor.tip_volume == 300.0
        assert app.proto_pipettor_var.get() == "300 µL Single-Channel"
        assert "Machine 3: 300 µL" in app.lbl_station_badge.cget("text")
        if hasattr(app, 'lbl_head_badge'):
            assert "1×300 µL SINGLE" in app.lbl_head_badge.cget("text")
        p300_choices = list(app.proto_workflow_cb["values"])
        assert len(p300_choices) == 5
        assert any("DMSO-Drug" in c for c in p300_choices)
        assert not any("Ca2+ Curve" in c or "1.25 µL" in c for c in p300_choices), (
            f"Tab 4 leaked non-M3 protocols: {p300_choices}"
        )
        print(f"PASS: Machine 3 selected in Hardware tab -> {len(p300_choices)} M3-only protocols populated: {p300_choices}")

        # 7c. Test Machine 1 (8-Channel Multi 8x1000 uL) selected in '1. Jog & Hardware'
        app.head_mode_var.set("8-Channel Multi (8×1000 µL)")
        app._on_head_mode_combo()
        assert app.active_profile_id == "machine_1_8x1000"
        assert app.lims.pipettor.multichannel is True
        assert app.lims.pipettor.tip_volume == 1000.0
        assert app.proto_pipettor_var.get() == "8-Channel Multi (8×1000 µL)"
        assert "Machine 1: 8x1000 µL" in app.lbl_station_badge.cget("text")
        if hasattr(app, 'lbl_head_badge'):
            assert "8×1000 µL MULTI" in app.lbl_head_badge.cget("text")
        p1000_choices = list(app.proto_workflow_cb["values"])
        assert len(p1000_choices) == 5
        assert any("Ca2+ Curve" in c for c in p1000_choices)
        assert any("Media Change" in c for c in p1000_choices)
        assert any("Fresh Media Only" in c for c in p1000_choices)
        assert any("Test Slot 5" in c for c in p1000_choices)
        assert not any("DMSO-Drug" in c or "Triplicate Assay" in c for c in p1000_choices), (
            f"Tab 4 leaked non-M1 protocols: {p1000_choices}"
        )
        print(f"PASS: Machine 1 selected in Hardware tab -> {len(p1000_choices)} M1-only protocols populated: {p1000_choices}")

        # 7e. Test Quick Homing & Safe Z Tools
        app.current_pos = {"X": 45.0, "Y": 60.0, "Z": 25.0}
        app.jog_vars["X"].set(45.0)
        app.jog_vars["Z"].set(25.0)
        app.quick_home_head()
        assert app.current_pos["X"] == 0.0 and app.current_pos["Y"] == 0.0 and app.current_pos["Z"] == 0.0
        assert app.jog_vars["X"].get() == 0.0 and app.jog_vars["Z"].get() == 0.0
        print("PASS: Quick Home Head verified (origin reset to 0,0,0).")

        app.jog_vars["Z"].set(89.32)
        app.quick_safe_z()
        assert app.jog_vars["Z"].get() == 0.0

        # 8. Test Protocol Selection, Deck Preservation & Machine ID -> config.<machineId>.json Persistence
        print("\n--- 5. Testing Protocol/Deck Non-Reset & Hardware Machine ID Local Config ---")
        import tempfile
        app.head_mode_var.set("300 µL Single-Channel")
        app._on_head_mode_combo()
        chosen_1x = "Prepping DMSO-Drug Dilution (1x Plate - 200 µL Limit)"
        app.proto_workflow_var.set(chosen_1x)
        mock_dmso_seq = [
            {"action": "Pick Up Tip", "slot": "Slot_4", "well": "A1", "labware": "tip_rack_1000ul.json"},
            {"action": "Aspirate Media", "slot": "Slot_1", "well": "A1", "volume": 200.0, "labware": "reservoir_3_well.json", "label": "DMSO"},
            {"action": "Aspirate Media", "slot": "Slot_3", "well": "A1", "volume": 50.0, "labware": "generic_96_well_plate.json"},
            {"action": "Dispense Media", "slot": "Slot_5", "well": "A1", "volume": 50.0, "labware": "generic_96_well_plate.json"},
            {"action": "Discard Tip", "slot": "Slot_2", "well": "A1", "labware": "waste_trough.json"},
        ]
        dmso_deck = {
            "Slot_1": "reservoir_3_well.json",
            "Slot_2": "waste_trough.json",
            "Slot_3": "generic_96_well_plate.json",
            "Slot_4": "tip_rack_1000ul.json",
            "Slot_5": "generic_96_well_plate.json",
            "Slot_6": "(Empty / Clearance)",
        }
        app.apply_drug_well_mapping_and_load(
            mock_dmso_seq,
            protocol_name="[300 µL Single] DMSO-Drug Serial Dilution (1x Plate - 200 µL Limit)",
            deck_setup=dmso_deck,
            chosen_wells=["B2"],
            dmso_labware="reservoir_3_well.json",
        )
        assert app.head_mode_var.get() == "300 µL Single-Channel", f"Head reset to: {app.head_mode_var.get()}"
        assert app.proto_workflow_var.get() == chosen_1x, f"Protocol dropdown reset to: {app.proto_workflow_var.get()}"
        assert getattr(app.lims.deck_labware.get("Slot_2"), "source_file", None) == "waste_trough.json", "Slot_2 deck wiped!"

        # Switching profile with preserve_deck=True must preserve custom EHM deck
        ehm_lw_p = os.path.join(app.get_labware_dir(), "myriamed_48_well.json")
        from working import Labware as _Labware
        app.lims.deck_labware["Slot_5"] = _Labware(ehm_lw_p)
        app.lims.deck_labware["Slot_5"].source_file = "myriamed_48_well.json"
        app.switch_machine_profile("machine_1_8x1000", save_to_disk=False)
        app.lims.deck_labware["Slot_5"] = _Labware(ehm_lw_p)
        app.lims.deck_labware["Slot_5"].source_file = "myriamed_48_well.json"
        app._populate_workflow_from_sequence(
            [{"action": "Dispense Media", "slot": "Slot_5", "well": "A1", "volume": 7.5, "label": "300uL drug"}],
            "[300 µL Single] Drug Addition to EHM",
        )
        assert getattr(app.lims.deck_labware.get("Slot_5"), "source_file", None) == "myriamed_48_well.json", "EHM Slot_5 overwritten by _populate_workflow_from_sequence!"

        # Hardware Machine ID retrieval + config.json / config.<machineId>.json persistence
        class _DummyLibUsbDev:
            SymbolicName = r"\\?\usb#vid_199d&pid_0001#BH300_SN9988#{a5dcbf10}"
        class _DummyComm:
            LibUsbList = [_DummyLibUsbDev()]
        class _DummyCtrl:
            Comm = _DummyComm()
        class _DummyInst:
            Control = _DummyCtrl()
        class _DummyHw:
            _Pipettor__instrument = _DummyInst()

        prev_env = os.environ.get("ROBOLAB_BIOHIT_CONFIG_DIR")
        try:
            with tempfile.TemporaryDirectory() as biohit_dir:
                os.environ["ROBOLAB_BIOHIT_CONFIG_DIR"] = biohit_dir
                app.profile_manager._active_hardware_machine_id = None
                app.lims.pipettor.hardware = _DummyHw()
                app.lims.hw.active_port = "NATIVE_PACKAGE_BRIDGE"
                got_id = app.lims.hw.retrieve_machine_id()
                assert got_id == "BH300_SN9988", f"Expected BH300_SN9988, got {got_id}"

                app.calibrated_heights["plate96_aspirate_z"] = 99.15
                info = app.apply_detected_machine_config(got_id)
                assert info is not None
                main_cfg_p = os.path.join(biohit_dir, "config.json")
                mach_cfg_p = os.path.join(biohit_dir, "config.BH300_SN9988.json")
                assert os.path.isfile(main_cfg_p) and os.path.isfile(mach_cfg_p)
                with open(main_cfg_p, "r") as f:
                    assert json.load(f)["last_machine"] == "BH300_SN9988"

                # Simulate fresh restart reading config.json -> last_machine -> config.BH300_SN9988.json
                app.profile_manager._active_hardware_machine_id = None
                startup = app.profile_manager.ensure_startup_configs()
                assert startup["config"]["last_machine"] == "BH300_SN9988"
                assert abs(startup["machine_config"]["calibrated_heights"]["plate96_aspirate_z"] - 99.15) < 1e-4

                # Offline calibration save BEFORE reconnecting must still update config.BH300_SN9988.json & keep last_machine
                app.calibrated_heights["plate96_aspirate_z"] = 99.25
                app.profile_manager.save_profile(app.calibrated_heights, app.active_profile_id)
                with open(main_cfg_p, "r") as f:
                    assert json.load(f)["last_machine"] == "BH300_SN9988", "Offline save detached from hardware machine ID!"
                with open(mach_cfg_p, "r") as f:
                    assert abs(json.load(f)["calibrated_heights"]["plate96_aspirate_z"] - 99.25) < 1e-4

                # Non-iterable single-object .NET LibUsbList must also extract serial cleanly
                class _SingleLibUsbObj:
                    SymbolicName = r"\\?\usb#vid_199d&pid_0001#BH1000_SINGLE77#{a5dcbf10}"
                class _SingleComm:
                    LibUsbList = _SingleLibUsbObj()
                class _SingleCtrl:
                    Comm = _SingleComm()
                class _SingleInst:
                    Control = _SingleCtrl()
                class _SingleHw:
                    _Pipettor__instrument = _SingleInst()
                app.lims.pipettor.hardware = _SingleHw()
                assert app.lims.hw.retrieve_machine_id() == "BH1000_SINGLE77"
                print(f"PASS: Machine ID '{got_id}' & single-object LibUsbList retrieved -> config.json & config.{got_id}.json persisted cleanly.")

            # 9. Verify Deck Setup UI removed SBS Width/Height and uses Aspirate Height & Adapter Height without touching finalized depths
            assert "width_mm" not in app.entries and "height_mm" not in app.entries, "SBS Width/Height must be removed from Deck Setup entries"
            assert "aspirate_height_mm" in app.entries and "adapter_height_mm" in app.entries, "Aspirate Height & Adapter Height entries missing"
            app.selected_slot_name = "Slot_4"
            app._populate_slot_entries(app.lims.deck_slots["Slot_4"])
            assert float(app.entries["aspirate_height_mm"].get()) == 8.0
            app.entries["aspirate_height_mm"].set("8.5")
            app.entries["adapter_height_mm"].set("60.0")
            assert app.lims.deck_slots["Slot_4"].aspirate_height_mm == 8.5
            assert app.lims.deck_slots["Slot_4"].adapter_height_mm == 60.0
            assert abs(app.deck_manager.slots["Slot_4"].adapter.height_mm - 60.0) < 1e-6
            # Finalized Machine 1 Slot_4 EHM calibrated depth MUST stay untouched (35.48 mm)
            app.switch_machine_profile("machine_1_8x1000", save_to_disk=False)
            app.lims.deck_slots["Slot_4"].adapter_height_mm = 60.0
            app.lims.deck_slots["Slot_4"].aspirate_height_mm = 8.0
            app.sync_deck_manager()
            z_ehm_s4 = app._calculate_z("Aspirate Media", app.lims.deck_labware["Slot_4"], "A1", "auto", 0.0, "Slot_4")
            assert abs(z_ehm_s4 - 35.48) < 1e-4, f"Finalized Slot_4 EHM depth altered! Got {z_ehm_s4}"
            print("PASS: Deck Setup Width/Height replaced with Aspirate Height (8 mm) & Adapter Height (60 mm); finalized depths untouched.")

            # 10. Verify separate XY Speed (default 35%) and Z Speed (default 100%) controls & hardware speed isolation
            assert hasattr(app, "speed_var") and hasattr(app, "z_speed_var"), "Separate XY/Z speed vars missing"
            assert app.speed_var.get() == 35, f"Expected default XY speed 35%, got {app.speed_var.get()}"
            assert app.z_speed_var.get() == 100, f"Expected default Z speed 100%, got {app.z_speed_var.get()}"

            class _SpeedCaptureHw:
                def __init__(self):
                    self.x_speed = 0
                    self.y_speed = 0
                    self.z_speed = 0
                    self.last_xy_speed_arg = None
                def move_z(self, z, wait=True): pass
                def move_xy(self, x, y, speed=None, wait=True):
                    self.last_xy_speed_arg = speed

            spd_hw = _SpeedCaptureHw()
            prev_init = app.lims.hw.is_initialized
            try:
                app.lims.pipettor.hardware = spd_hw
                app.lims.hw.is_initialized = True
                app.lims.hw.move_to(100.0, 80.0, 20.0, speed=app.speed_var.get())
                assert spd_hw.x_speed == 3 and spd_hw.y_speed == 3 and spd_hw.last_xy_speed_arg == 3, (
                    f"Expected XY speed level 3 (35%), got x={spd_hw.x_speed}, y={spd_hw.y_speed}, arg={spd_hw.last_xy_speed_arg}"
                )
                assert spd_hw.z_speed == 9, f"Expected independent Z speed level 9 (100%), got z={spd_hw.z_speed}"

                app.z_speed_var.set(55.4)
                app.speed_var.set(35.6)
                app.lims.hw.move_to(100.0, 80.0, 20.0, speed=app._safe_get_speed())
                assert spd_hw.x_speed == 3 and spd_hw.y_speed == 3
                assert spd_hw.z_speed == 4, f"Expected Z speed level 4 (55%), got z={spd_hw.z_speed}"
            finally:
                app.lims.hw.is_initialized = prev_init
                app.lims.pipettor.hardware = None
                app.speed_var.set(35)
                app.z_speed_var.set(100)
            print("PASS: Separate XY Speed (35% -> Lvl 3/9) and Z Speed (100% -> Lvl 9/9) verified independently.")
        finally:
            app.lims.pipettor.hardware = None
            app.profile_manager._active_hardware_machine_id = None
            if prev_env is None:
                os.environ.pop("ROBOLAB_BIOHIT_CONFIG_DIR", None)
            else:
                os.environ["ROBOLAB_BIOHIT_CONFIG_DIR"] = prev_env
        print("PASS: Quick Safe Z verified (Z clearance reset to 0.0 mm).")

    finally:
        try:
            app.on_closing()
        except Exception:
            pass

    print("\n=======================================================")
    print("ALL UNIFIED PROTOCOL TESTS & GUI CHECKS PASSED (100%)!")
    print("=======================================================")

if __name__ == "__main__":
    test_protocol_files_exist()
    test_gui_loading()
