#!/usr/bin/env python3
"""
8-Channel (8x1000 uL) Ca2+ CRC curve WITH FOC48 measurement after every step
(Machine 1). Step volumes/reservoirs are HARDCODED below - copied once from the
Excel planning table examples/20261125_Biohit_Calcium_CRC_Pipetting_8ch.xlsx
(sheet "8ch": col F = ist, col I = soll/target, col L = reservoir Ca conc,
col N = exchange volume per well). The program does NOT read the Excel at runtime.

Curve: 1.8 mM -> 0.2 mM (two 500 uL exchanges with Reservoir 1, 0 mM), stepwise up
to 5 mM (Reservoir 2 = 1.8 mM alpha-MEM while V <= 150 uL, then Reservoir 3 = 7 mM
alpha-MEM), then back down to 1.8 mM (Reservoir 1). 24 exchange steps; the Excel
hold rows (steps 25-27, N=0) need no pipetting and are omitted.

Deck (8ch-usable slots only 3-6; Slot_4 is the imaging slot):
  - Slot_3: 1000 uL tip rack (tip_rack_1000ul.json) - tips live here
  - Slot_4: myrPlate = 48-well plate (myriamed_48_well.json) - IMAGING slot
  - Slot_5: 7-column reservoir (waste overflow lanes A1..A3)
  - Slot_6: 7-column reservoir - A1/A2 = Reservoir 1 (0 mM Ca-free DMEM),
    A3 = Reservoir 2 (1.8 mM alpha-MEM), A4 = Reservoir 3 (7 mM alpha-MEM),
    A5..A7 = waste

Tip handling: ONE tip pickup at the very start (Slot_3 A1), kept on the head for the
whole experiment (no tip change), returned to the tray (Slot_3 A1) only at the very end.

Per step (8ch, volumes are PER CHANNEL = per well; well volume stays 750 uL,
working 750 / dead 250 -> max removal 500 uL):
  1. removal: aspirate N from plate columns (pooled up to 1000 uL/ch) -> waste lane
  2. addition: per stroke s of N (s <= maxChange = 150 uL): ONE aspirate of 6xs from
     the reservoir lane, multi-dispense s into each of the 6 columns
     (no_blowout on all but the last) - e.g. N=150: 900 uL -> 6x150 uL
  3. mix on the way back: each column (6..1), 5 x 500 uL in place
  4. System: Incubate (Wait) 180 s
  5. System call: run C:\\labhub\\FOC48.bat and WAIT for it to finish
     (encoded as "System: FOC48 Measurement" + command/wait_for_finish fields;
      the executor's FOC48 branch launches the program and blocks until done)

Usage:
  python examples/create_ca2_foc48_8ch.py
  python examples/create_ca2_foc48_8ch.py --incubate-sec 180 --foc48-bat C:\\labhub\\FOC48.bat
"""

import argparse
import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

# =============================================================================
# HARDCODED STEP TABLE - copied once from
# examples/20261125_Biohit_Calcium_CRC_Pipetting_8ch.xlsx, sheet "8ch"
# (col F ist, col I soll, col L reservoir conc mM, col N exchange uL per well)
# =============================================================================

STEPS: List[Dict[str, Any]] = [
    {"step": 1, "ist_mm": 1.8, "soll_mm": 0.6, "res_conc_mm": 0, "vol_ul": 500},
    {"step": 2, "ist_mm": 0.6, "soll_mm": 0.2, "res_conc_mm": 0, "vol_ul": 500},
    {"step": 3, "ist_mm": 0.2, "soll_mm": 0.3, "res_conc_mm": 1.8, "vol_ul": 46.9},
    {"step": 4, "ist_mm": 0.3, "soll_mm": 0.4, "res_conc_mm": 1.8, "vol_ul": 50},
    {"step": 5, "ist_mm": 0.4, "soll_mm": 0.5, "res_conc_mm": 1.8, "vol_ul": 53.6},
    {"step": 6, "ist_mm": 0.5, "soll_mm": 0.6, "res_conc_mm": 1.8, "vol_ul": 57.7},
    {"step": 7, "ist_mm": 0.6, "soll_mm": 0.7, "res_conc_mm": 1.8, "vol_ul": 62.5},
    {"step": 8, "ist_mm": 0.7, "soll_mm": 0.8, "res_conc_mm": 1.8, "vol_ul": 68.2},
    {"step": 9, "ist_mm": 0.8, "soll_mm": 0.9, "res_conc_mm": 1.8, "vol_ul": 75},
    {"step": 10, "ist_mm": 0.9, "soll_mm": 1, "res_conc_mm": 1.8, "vol_ul": 83.3},
    {"step": 11, "ist_mm": 1,0, "soll_mm": 1.1, "res_conc_mm": 1.8, "vol_ul": 93.7},
    {"step": 12, "ist_mm": 1.1, "soll_mm": 1.2, "res_conc_mm": 1.8, "vol_ul": 107.1},
    {"step": 13, "ist_mm": 1.2, "soll_mm": 1.4, "res_conc_mm": 7, "vol_ul": 25.9},
    {"step": 14, "ist_mm": 1.4, "soll_mm": 1.6, "res_conc_mm": 7, "vol_ul": 26.8},
    {"step": 15, "ist_mm": 1.6, "soll_mm": 1.8, "res_conc_mm": 7, "vol_ul": 27.8},
    {"step": 16, "ist_mm": 1.8, "soll_mm": 2, "res_conc_mm": 7, "vol_ul": 28.8},
    {"step": 17, "ist_mm": 2, "soll_mm": 2.5, "res_conc_mm": 7, "vol_ul": 75},
    {"step": 18, "ist_mm": 2.5, "soll_mm": 3, "res_conc_mm": 7, "vol_ul": 83.3},
    {"step": 19, "ist_mm": 3, "soll_mm": 3.5, "res_conc_mm": 7, "vol_ul": 93.8},
    {"step": 20, "ist_mm": 3.5, "soll_mm": 4, "res_conc_mm": 7, "vol_ul": 107.1},
    {"step": 21, "ist_mm": 4, "soll_mm": 4.5, "res_conc_mm": 7, "vol_ul": 125},
    {"step": 22, "ist_mm": 4.5, "soll_mm": 5, "res_conc_mm": 7, "vol_ul": 150},
    {"step": 23, "ist_mm": 5, "soll_mm": 3.3, "res_conc_mm": 0, "vol_ul": 255},
    {"step": 24, "ist_mm": 3.3, "soll_mm": 1.8, "res_conc_mm": 0, "vol_ul": 340.9},
]
# Excel hold rows 25-27 (col N = 0) are omitted - no pipetting needed.

# =============================================================================
# CONFIGURATION
# =============================================================================

# Reservoir mapping by Ca concentration (col L): conc -> (reservoir #, medium).
RESERVOIR_BY_CONC: Dict[float, Tuple[int, str]] = {
    0.0: (1, "calcium-free DMEM (0 mM Ca2+)"),
    1.8: (2, "alpha-MEM + 1.8 mM Ca2+"),
    7.0: (3, "alpha-MEM + 7 mM Ca2+"),
}

# Plate specs (48-well Myriamed): working 750 uL, dead 250 uL -> max removal 500 uL.
PLATE_WORKING_VOL_UL: float = 750.0
PLATE_DEAD_VOL_UL: float = 250.0
N_COLS: int = 6
TIP_CAPACITY_UL: float = 1000.0
MAX_CHANGE_UL: float = 150.0          # Excel maxChange: max per-column stroke per multi-dispense

# After each step: incubate, then FOC48 system call (wait for finish).
INCUBATE_SEC: float = 180.0
FOC48_BAT: str = r"C:\labhub\FOC48.bat"

# Mix on the way back after each step: 5 x 500 uL in-place per column.
MIX_CYCLES: int = 5
MIX_VOL_UL: float = 500.0

# Deck (8ch-usable slots 3-6 only):
#   Slot_3 = tip rack, Slot_4 = myrPlate (imaging), Slot_5 = waste overflow reservoir,
#   Slot_6 = 7-col reservoir with the 3 Ca reservoirs + waste.
TIP_RACK_SLOT = "Slot_3"
PLATE_SLOT = "Slot_4"                  # myrPlate imaging slot
TIP_LABWARE = "tip_rack_1000ul.json"
PLATE_LABWARE = "myriamed_48_well.json"
RESERVOIR_LABWARE = "reservoir_7_column.json"
TIP_RACK_WELL = "A1"                   # single tip column used for the whole run

# Deck lanes: (slot, well, labware, kind, usable_ml); kind in {"r1","r2","r3","waste"}.
DECK_LANES: List[Tuple[str, str, str, str, float]] = [
    ("Slot_6", "A1", RESERVOIR_LABWARE, "r1", 40.0),   # Reservoir 1: 0 mM Ca-free DMEM
    ("Slot_6", "A2", RESERVOIR_LABWARE, "r1", 40.0),
    ("Slot_6", "A3", RESERVOIR_LABWARE, "r2", 40.0),   # Reservoir 2: 1.8 mM alpha-MEM
    ("Slot_6", "A4", RESERVOIR_LABWARE, "r3", 40.0),   # Reservoir 3: 7 mM alpha-MEM
    ("Slot_6", "A5", RESERVOIR_LABWARE, "waste", 40.0),
    ("Slot_6", "A6", RESERVOIR_LABWARE, "waste", 40.0),
    ("Slot_6", "A7", RESERVOIR_LABWARE, "waste", 40.0),
    ("Slot_5", "A1", RESERVOIR_LABWARE, "waste", 40.0),  # waste overflow
    ("Slot_5", "A2", RESERVOIR_LABWARE, "waste", 40.0),
    ("Slot_5", "A3", RESERVOIR_LABWARE, "waste", 40.0),
]

DEFAULT_OUTPUT_NAME = "20261125_Biohit_Calcium_CRC_FOC48_8ch.json"
MACHINE_1_SUBFOLDER = "Machine 1 - 8x1000 uL"

# =============================================================================
# STEP HELPERS (8-channel symmetric step-dict schema, same as the other 8ch scripts)
# =============================================================================

def _pick_tip(tip_col: int, desc: str) -> Dict[str, Any]:
    return {
        "action": "Pick Up Tip", "mode": "auto", "slot": TIP_RACK_SLOT, "well": f"A{tip_col}",
        "volume": 0.0, "labware": TIP_LABWARE, "eight_ch_symmetric": True,
        "tip_offset_rows": 0, "mounted_channels": "A-H",
        "label": f"[PICK 8-CH] {TIP_RACK_SLOT} Col {tip_col} (A{tip_col}-H{tip_col}) | {desc}",
    }


def _return_tip_to_tray(tip_col: int, desc: str) -> Dict[str, Any]:
    """Discard Tip aimed back at the tip rack position -> tip is returned to the tray."""
    return {
        "action": "Discard Tip", "mode": "auto", "slot": TIP_RACK_SLOT, "well": f"A{tip_col}",
        "volume": 0.0, "labware": TIP_LABWARE, "eight_ch_symmetric": True,
        "tip_offset_rows": 0, "return_to_tray": True, "mounted_channels": "A-H",
        "label": f"[RETURN 8-CH TO TRAY] {desc} -> {TIP_RACK_SLOT} Col {tip_col} (tip rack)",
    }


def _aspirate(slot: str, well: str, volume: float, labware: str, label: str,
              no_air_cushion: bool = False) -> Dict[str, Any]:
    step: Dict[str, Any] = {
        "action": "Aspirate Media", "mode": "auto", "slot": slot, "well": well,
        "volume": float(volume), "labware": labware, "eight_ch_symmetric": True,
        "mounted_channels": "A-H", "track_liquid": False, "label": label,
    }
    if no_air_cushion:
        step["no_air_cushion"] = True
    return step


def _dispense(slot: str, well: str, volume: float, labware: str, label: str,
              no_blowout: bool = False, mix_cycles: int = 0,
              mix_volume: float = 0.0) -> Dict[str, Any]:
    step: Dict[str, Any] = {
        "action": "Dispense Media", "mode": "auto", "slot": slot, "well": well,
        "volume": float(volume), "labware": labware, "eight_ch_symmetric": True,
        "mounted_channels": "A-H", "track_liquid": False, "label": label,
    }
    if no_blowout:
        step["no_blowout"] = True
    if mix_cycles > 0:
        step["mix_cycles"] = int(mix_cycles)
        step["mix_volume"] = float(mix_volume)
    return step


def _incubate(seconds: float, desc: str) -> Dict[str, Any]:
    """System: Incubate (Wait) - 'volume' field carries the wait time in seconds."""
    return {
        "action": "System: Incubate (Wait)", "mode": "auto", "volume": float(seconds),
        "label": f"[SYSTEM] Incubate {seconds:g} s | {desc}",
    }


def _system_call(bat_path: str, desc: str) -> Dict[str, Any]:
    """System call: run the given program (.bat) and WAIT for it to finish.

    Action contains 'FOC48' so the executor's system branch launches the FOC48
    program and blocks until it exits (Popen + wait); 'command' records the exact
    program called and 'wait_for_finish' marks the blocking semantics.
    """
    return {
        "action": "System: FOC48 Measurement", "mode": "auto", "well": "A1",
        "command": bat_path, "wait_for_finish": True,
        "label": f"[SYSTEM CALL] {bat_path} (wait for finish) | {desc}",
    }


# =============================================================================
# LANE ALLOCATOR / STROKE SPLIT
# =============================================================================

class LaneAllocator:
    """Allocates draws across deck lanes in order. Step volumes are PER CHANNEL (8ch),
    so a draw of X uL per channel consumes 8*X uL of physical lane volume."""

    def __init__(self, lanes: Sequence[Tuple[str, str, str, str, float]]) -> None:
        self.lanes: List[Dict[str, Any]] = [
            {"slot": s, "well": w, "labware": lw, "kind": k, "remaining_ul": float(ml) * 1000.0}
            for s, w, lw, k, ml in lanes
        ]

    def draw(self, kind: str, per_channel_ul: float) -> List[Tuple[Dict[str, Any], float]]:
        need = float(per_channel_ul)
        out: List[Tuple[Dict[str, Any], float]] = []
        for lane in self.lanes:
            if lane["kind"] != kind or need <= 1e-9:
                continue
            take = min(lane["remaining_ul"] / 8.0, need)
            if take > 1e-9:
                out.append((lane, round(take, 3)))
                lane["remaining_ul"] -= 8.0 * take
                need -= take
        if need > 1e-6:
            raise ValueError(
                f"Lanes for kind={kind!r} exhausted: still need {need:g} uL/channel "
                f"({need * 8.0:g} uL total). Add more lanes."
            )
        return out


def split_strokes(total_ul: float, max_stroke_ul: float) -> List[float]:
    strokes: List[float] = []
    remaining = float(total_ul)
    while remaining > 1e-9:
        s = min(max_stroke_ul, remaining)
        strokes.append(round(s, 3))
        remaining -= s
    return strokes


# =============================================================================
# PROGRAM BUILDER
# =============================================================================

def build_steps(steps_table: Sequence[Dict[str, Any]],
                incubate_sec: float = INCUBATE_SEC,
                foc48_bat: Optional[str] = FOC48_BAT,
                mix_cycles: int = MIX_CYCLES, mix_vol_ul: float = MIX_VOL_UL,
                max_change_ul: float = MAX_CHANGE_UL,
                well_vol_ul: float = PLATE_WORKING_VOL_UL,
                dead_vol_ul: float = PLATE_DEAD_VOL_UL,
                tip_capacity_ul: float = TIP_CAPACITY_UL) -> List[Dict[str, Any]]:
    """One tip for the whole run; per step: removal -> multi-dispense addition -> mix ->
    incubate -> FOC48 system call; tip returned to tray only at the very end."""
    max_remove = well_vol_ul - dead_vol_ul
    alloc = LaneAllocator(DECK_LANES)
    steps: List[Dict[str, Any]] = []
    plate_label = f"myrPlate ({PLATE_SLOT})"
    n = len(steps_table)

    steps.append(_pick_tip(1, f"{plate_label} Ca2+ CRC + FOC48: single tip for all {n} steps"))

    for i, st in enumerate(steps_table, 1):
        v = float(st["vol_ul"])
        if v > max_remove + 1e-9:
            raise ValueError(f"Step {st['step']}: exchange {v:g} uL > max removal {max_remove:g} uL")
        key = round(float(st["res_conc_mm"]), 1)
        if key not in RESERVOIR_BY_CONC:
            raise ValueError(f"Step {st['step']}: reservoir conc {st['res_conc_mm']!r} unknown")
        res_no, medium = RESERVOIR_BY_CONC[key]
        res_label = f"Reservoir {res_no} [{key:g} mM, {medium}]"
        tag = (f"[Ca 8ch STEP {i}/{n} = table step {st['step']}] "
               f"{st['ist_mm']:g}->{st['soll_mm']:g} mM (target, col I) | "
               f"exchange {v:g} uL/well from {res_label} (col L)")

        # --- 1. removal: pooled column aspirates up to tip capacity -> waste
        pool = max(1, min(N_COLS, int(tip_capacity_ul // v)))
        for g in range(0, N_COLS, pool):
            group = list(range(g + 1, min(g + pool, N_COLS) + 1))
            for col in group:
                steps.append(_aspirate(
                    PLATE_SLOT, f"A{col}", v, PLATE_LABWARE,
                    f"{tag} REMOVE {v:g} uL from {plate_label} Col {col} "
                    f"(pooled {len(group) * v:g} uL/ch) [Rows A-H]",
                    no_air_cushion=True,
                ))
            for lane, ch_vol in alloc.draw("waste", len(group) * v):
                steps.append(_dispense(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} WASTE {ch_vol:g} uL/ch -> {lane['slot']} {lane['well']} "
                    f"(Cols {group[0]}-{group[-1]})",
                ))

        # --- 2. addition: per stroke, ONE aspirate of 6xs, multi-dispense s into 6 columns
        for s in split_strokes(v, max_change_ul):
            for lane, ch_vol in alloc.draw(f"r{res_no}", N_COLS * s):
                steps.append(_aspirate(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} ASPIRATE {ch_vol:g} uL/ch from {lane['slot']} {lane['well']} "
                    f"[{res_label}] -> 6x{s:g} uL multi-dispense",
                ))
            for col in range(1, N_COLS + 1):
                last = (col == N_COLS)
                steps.append(_dispense(
                    PLATE_SLOT, f"A{col}", s, PLATE_LABWARE,
                    f"{tag} MULTI-DISPENSE {col}/{N_COLS} {s:g} uL -> {plate_label} Col {col}",
                    no_blowout=not last,
                ))

        # --- 3. mix on the way back: each column (6..1)
        if mix_cycles > 0:
            for col in range(N_COLS, 0, -1):
                steps.append(_aspirate(
                    PLATE_SLOT, f"A{col}", mix_vol_ul, PLATE_LABWARE,
                    f"{tag} MIX WAY BACK: aspirate {mix_vol_ul:g} uL from {plate_label} Col {col}",
                ))
                steps.append(_dispense(
                    PLATE_SLOT, f"A{col}", mix_vol_ul, PLATE_LABWARE,
                    f"{tag} MIX 8-CH Col {col} [{mix_cycles}x {mix_vol_ul:g} uL In-Place Mix]",
                    mix_cycles=mix_cycles, mix_volume=mix_vol_ul,
                ))

        # --- 4. incubate, 5. FOC48 system call (wait for finish)
        steps.append(_incubate(incubate_sec, f"after step {i}/{n} (target {st['soll_mm']:g} mM)"))
        if foc48_bat:
            steps.append(_system_call(foc48_bat, f"after step {i}/{n} (target {st['soll_mm']:g} mM)"))

    steps.append(_return_tip_to_tray(1, f"end of run: return tip to {TIP_RACK_SLOT} tray"))
    return steps


# =============================================================================
# PROTOCOL ASSEMBLY / SAVE / CLI
# =============================================================================

def get_deck_setup() -> Dict[str, str]:
    return {
        "Slot_3": TIP_LABWARE,          # tips (8ch-usable slots are 3-6 only)
        "Slot_4": PLATE_LABWARE,        # myrPlate - imaging slot
        "Slot_5": RESERVOIR_LABWARE,    # waste overflow lanes A1..A3
        "Slot_6": RESERVOIR_LABWARE,    # A1/A2 R1 (0 mM), A3 R2 (1.8 mM), A4 R3 (7 mM), A5-A7 waste
    }


def build_protocol_dict(incubate_sec: float = INCUBATE_SEC,
                        foc48_bat: Optional[str] = FOC48_BAT,
                        mix_cycles: int = MIX_CYCLES, mix_vol_ul: float = MIX_VOL_UL,
                        max_change_ul: float = MAX_CHANGE_UL,
                        output_name: str = DEFAULT_OUTPUT_NAME) -> Dict[str, Any]:
    steps = build_steps(STEPS, incubate_sec=incubate_sec, foc48_bat=foc48_bat,
                        mix_cycles=mix_cycles, mix_vol_ul=mix_vol_ul,
                        max_change_ul=max_change_ul)
    per_plate_ml = {k: round(sum(s["vol_ul"] for s in STEPS if round(float(s["res_conc_mm"]), 1) == conc)
                             * N_COLS * 8 / 1000.0, 2)
                    for conc, k in ((0.0, "r1"), (1.8, "r2"), (7.0, "r3"))}
    waste_ml = round(sum(s["vol_ul"] for s in STEPS) * N_COLS * 8 / 1000.0, 2)
    return {
        "name": output_name[:-5] if output_name.endswith(".json") else output_name,
        "description": (
            "8-Channel (8x1000 uL) Ca2+ CRC curve on myrPlate (Slot_4, imaging slot) with "
            "tips on Slot_3 and the 3 Ca reservoirs on Slot_6. Hardcoded from "
            "20261125_Biohit_Calcium_CRC_Pipetting_8ch.xlsx: 1.8 -> 0.2 mM, stepwise to 5 mM, "
            "back to 1.8 mM (24 exchange steps). After each step: incubate 180 s, then system "
            f"call {foc48_bat} (wait for finish). Single tip for the whole run, returned to "
            "tray at the end."
        ),
        "target_head": "Machine 1 - 8x1000 uL",
        "deck_setup": get_deck_setup(),
        "metadata": {
            "assay": "Ca2+ CRC cumulative curve with FOC48 measurement per step",
            "source_table": "examples/20261125_Biohit_Calcium_CRC_Pipetting_8ch.xlsx (copied once into STEPS)",
            "plate_slot": PLATE_SLOT,
            "plate_working_vol_ul": PLATE_WORKING_VOL_UL,
            "plate_dead_vol_ul": PLATE_DEAD_VOL_UL,
            "max_change_ul": max_change_ul,
            "mix_cycles": mix_cycles,
            "mix_vol_ul": mix_vol_ul,
            "incubate_sec": incubate_sec,
            "foc48_bat": foc48_bat,
            "tip_handling": "single tip (Slot_3 A1) for the whole run; returned to tray at the end",
            "reservoir_map": {str(k): {"reservoir": v[0], "medium": v[1]}
                              for k, v in RESERVOIR_BY_CONC.items()},
            "reservoir_consumption_ml": per_plate_ml,
            "waste_ml": waste_ml,
            "steps": [
                {"step": s["step"], "ist_mm": s["ist_mm"], "target_soll_mm": s["soll_mm"],
                 "reservoir_conc_mm": s["res_conc_mm"],
                 "reservoir": RESERVOIR_BY_CONC[round(float(s["res_conc_mm"]), 1)][0],
                 "exchange_ul_per_well": s["vol_ul"],
                 "strokes": split_strokes(float(s["vol_ul"]), max_change_ul)}
                for s in STEPS
            ],
            "eight_ch_symmetric": True,
        },
        "steps": steps,
    }


def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def save_protocol(protocol: Dict[str, Any], output_name: str) -> List[str]:
    """Write the step list JSON to all protocol dirs (flat + 'Machine 1 - 8x1000 uL')."""
    root = _repo_root()
    steps = protocol["steps"]
    out_roots = [
        os.path.join(root, "protocols"),
        os.path.join(root, "Biohit-Automated-Pipettor-GUI", "protocols"),
        os.path.join(root, "src", "robolab_gui", "resources", "protocols"),
    ]
    written: List[str] = []
    for out_root in out_roots:
        os.makedirs(out_root, exist_ok=True)
        flat_p = os.path.join(out_root, output_name)
        with open(flat_p, "w") as f:
            json.dump(steps, f, indent=2)
        written.append(flat_p)
        sub_dir = os.path.join(out_root, MACHINE_1_SUBFOLDER)
        os.makedirs(sub_dir, exist_ok=True)
        sub_p = os.path.join(sub_dir, output_name)
        with open(sub_p, "w") as f:
            json.dump(steps, f, indent=2)
        written.append(sub_p)
    return written


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Machine 1 (8x1000 uL, 8ch): Ca2+ CRC curve on myrPlate (Slot_4) with "
                    "180 s incubation + FOC48.bat system call (wait) after each of the 24 "
                    "hardcoded steps. Tips on Slot_3, reservoirs on Slot_6; one tip for the "
                    "whole run, returned to tray at the end."
    )
    parser.add_argument("--incubate-sec", type=float, default=INCUBATE_SEC,
                        help=f"Incubation after each step in seconds (default {INCUBATE_SEC:g}).")
    parser.add_argument("--foc48-bat", default=FOC48_BAT,
                        help=f"Program called by the system call after each step (default {FOC48_BAT}).")
    parser.add_argument("--no-foc48", action="store_true", help="Omit the FOC48 system call steps.")
    parser.add_argument("--mix-cycles", type=int, default=MIX_CYCLES,
                        help=f"In-place mix cycles per column on the way back, 0 = off (default {MIX_CYCLES}).")
    parser.add_argument("--mix-vol", type=float, default=MIX_VOL_UL,
                        help=f"Mix volume per cycle in uL (default {MIX_VOL_UL:g}).")
    parser.add_argument("--max-change", type=float, default=MAX_CHANGE_UL,
                        help=f"Max per-column stroke in one 6-col multi-dispense (default {MAX_CHANGE_UL:g}).")
    parser.add_argument("--output", default=DEFAULT_OUTPUT_NAME,
                        help=f"Output JSON filename (default {DEFAULT_OUTPUT_NAME}).")
    args = parser.parse_args()

    try:
        protocol = build_protocol_dict(
            incubate_sec=args.incubate_sec,
            foc48_bat=None if args.no_foc48 else args.foc48_bat,
            mix_cycles=args.mix_cycles, mix_vol_ul=args.mix_vol,
            max_change_ul=args.max_change, output_name=args.output,
        )
    except ValueError as e:
        parser.error(str(e))

    written = save_protocol(protocol, args.output)
    meta = protocol["metadata"]
    print(f"Generated 8ch Ca2+ CRC + FOC48 protocol: {len(protocol['steps'])} steps")
    print("  Deck: Slot_3 = tips, Slot_4 = myrPlate (imaging), Slot_5 = waste overflow, "
          "Slot_6 = reservoirs R1(0 mM)/R2(1.8 mM)/R3(7 mM) + waste")
    print("  Tip: single pickup Slot_3 A1, kept all run, returned to tray at the end")
    print(f"  After each step: incubate {meta['incubate_sec']:g} s + system call "
          f"{meta['foc48_bat']} (wait for finish)")
    print(f"  Reservoir use (mL): {meta['reservoir_consumption_ml']} | waste {meta['waste_ml']:g} mL")
    print("  Steps (target = col I):")
    for s in meta["steps"]:
        print(f"    step {s['step']:>2}: -> {s['target_soll_mm']:>4g} mM | exchange "
              f"{s['exchange_ul_per_well']:>6g} uL from Reservoir {s['reservoir']} "
              f"[{s['reservoir_conc_mm']:g} mM] | strokes {s['strokes']}")
    for p in written:
        print(f"  Saved -> {p}")


if __name__ == "__main__":
    main()
