#!/usr/bin/env python3
"""
Cumulative Ca2+ prep (calcium dose-response curve) in 48-well plates on Machine 1
(8x1000 uL, 8-channel head).

Assay design (cumulative CRC - every well receives every concentration in ascending order):
  * 48-well plate (myriamed_48_well.json): working volume 750 uL, dead volume 250 uL.
    Wells operate at 750 uL; the dead volume caps a single removal at 500 uL.
  * Step 0: wells are filled with standard medium = 1.8 mM Ca2+.
  * Down-dilution with calcium-free (0-Ca) medium: replace 500 uL twice,
    1.8 -> 0.6 -> 0.2 mM, so the calcium curve starts at 0.2 mM.
  * Climb: for each target concentration (0.3 ... 10 mM) replace V uL of the well
    content with V uL of stock, keeping the well at 750 uL:
        V = well_vol * (C_target - C_current) / (C_stock - C_current)
    While V <= 150 uL the 1.8 mM calcium base medium is used (V grows 47 -> 107 uL
    for 0.2 -> 1.2 mM). Once V would exceed 150 uL - the maximum for a 6-column
    multi-dispense with 1000 uL tips (6 x 150 = 900 uL per channel) - the concentrated
    Ca2+ stock (default 100 mM, --ca-stock-mm) is used instead.
  * Per concentration step (8ch; all step volumes are PER CHANNEL):
      1. removal: aspirate V from the plate columns (pooled up to the 1000 uL tip
         capacity), dispense the pool to a waste lane;
      2. addition: ONE aspirate of 6xV from the stock lane, then multi-dispense V into
         each of the 6 columns (no_blowout on all but the last), e.g. 900 uL -> 6x150 uL;
      3. on the way back: enter each column (6..1) and mix 5 x 500 uL in place
         (a 500 uL mix needs 500 + 250 dead = 750 uL in the well = working volume).
  * One tip set per plate for the whole cumulative run: tips only aspirate FROM source
    lanes and dispense to plate/waste, so the source lanes are not contaminated.

Deck layout (Machine 1 - 8x1000 uL):
  - Slot_1: 3x 50 mL Falcon rack - A1/A2 = 0-Ca (Ca-free) medium, A3 = 1.8 mM Ca base medium
  - Slot_2: 3x 50 mL Falcon rack - A1 = 1.8 mM Ca base medium, A2 = concentrated Ca2+ stock,
    A3 = 0-Ca medium
  - Slot_3: 48-well plate 1 (myriamed_48_well.json, Cols 1..6 = Rows A-H)
  - Slot_4: 1000 uL tip rack (tip_rack_1000ul.json)
  - Slot_5: 48-well plate 2 (optional; --plate1-only skips it)
  - Slot_6: 7-column reservoir (reservoir_7_column.json) - lanes A1..A5 = waste

Default curve (mM): 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2, 1.5, 2, 2.5,
3, 3.5, 4, 5, 6, 8, 10  (the duplicated "0.7" in the request list is read as 0.4 so the
cumulative curve ascends monotonically 0.2 -> 1.2 before the stock switch).

Usage:
  python examples/create_ca2_prep_8ch.py
  python examples/create_ca2_prep_8ch.py --ca-stock-mm 100 --plate1-only
  python examples/create_ca2_prep_8ch.py --concentrations 0.2 0.5 1.0 2.0 4.0 10.0
"""

import argparse
import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

# =============================================================================
# CONFIGURATION - all plate specs, concentrations and volumes are defined here
# =============================================================================

# 48-well plate specs.
PLATE_WORKING_VOL_UL: float = 750.0    # working volume per well
PLATE_DEAD_VOL_UL: float = 250.0       # dead volume -> max single removal = 500 uL
N_COLS: int = 6                        # 48-well plate = 6 columns x 8 rows (A-H)

# Concentration scheme (mM).
STEP0_CONC_MM: float = 1.8             # starting Ca2+ at step 0 (standard medium)
CURVE_START_MM: float = 0.2            # curve starts at 0.2 mM after 0-Ca dilution
ZERO_CA_REPLACE_UL: float = 500.0      # each 0-Ca replacement volume (1.8->0.6->0.2)
BASE_CONC_MM: float = 1.8              # 1.8 mM calcium base medium (low range of climb)
CA_STOCK_MM: float = 100.0             # concentrated Ca2+ stock (upper range, CLI-tunable)
DEFAULT_CONCENTRATIONS_MM: List[float] = [
    0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0, 1.1, 1.2,
    1.5, 2.0, 2.5, 3.0, 3.5, 4.0, 5.0, 6.0, 8.0, 10.0,
]

# Pipetting limits (8ch 1000 uL head; step volumes are per channel).
TIP_CAPACITY_UL: float = 1000.0
MAX_MULTI_VOL_UL: float = 150.0        # 6 cols x V <= ~900 uL per channel (max multi-dispense)
MIN_ADD_VOL_UL: float = 50.0           # design window for additions (warning below this)

# Mix on the way back: 5 x 500 uL in-place per column (needs 750 uL = working volume).
MIX_CYCLES: int = 5
MIX_VOL_UL: float = 500.0

# Labware filenames (must exist in the labware directory).
PLATE_LABWARE = "myriamed_48_well.json"
TIP_LABWARE = "tip_rack_1000ul.json"
TUBE_RACK_LABWARE = "tube_rack_3x50ml.json"
RESERVOIR_LABWARE = "reservoir_7_column.json"

# Source lanes: (slot, well, labware, kind, usable_ml); kind in {"zero_ca", "base", "stock"}.
SOURCE_LANES: List[Tuple[str, str, str, str, float]] = [
    ("Slot_1", "A1", TUBE_RACK_LABWARE, "zero_ca", 45.0),   # 0-Ca medium
    ("Slot_1", "A2", TUBE_RACK_LABWARE, "zero_ca", 45.0),   # 0-Ca medium
    ("Slot_1", "A3", TUBE_RACK_LABWARE, "base", 45.0),      # 1.8 mM Ca base medium
    ("Slot_2", "A1", TUBE_RACK_LABWARE, "base", 45.0),      # 1.8 mM Ca base medium
    ("Slot_2", "A2", TUBE_RACK_LABWARE, "stock", 45.0),     # concentrated Ca2+ stock
    ("Slot_2", "A3", TUBE_RACK_LABWARE, "zero_ca", 45.0),   # 0-Ca medium
]
# Waste lanes on Slot_6 7-column reservoir (40 mL each).
WASTE_LANES: List[Tuple[str, str, str, str, float]] = [
    ("Slot_6", f"A{i}", RESERVOIR_LABWARE, "waste", 40.0) for i in range(1, 6)
]

PLATE_SLOTS: List[Tuple[str, str]] = [("Slot_3", "Plate 1 (Slot_3)"), ("Slot_5", "Plate 2 (Slot_5)")]
TIP_RACK_SLOT = "Slot_4"

DEFAULT_OUTPUT_NAME = "ca2_prep_8ch_1000ul_cumulative.json"
MACHINE_1_SUBFOLDER = "Machine 1 - 8x1000 uL"

# =============================================================================
# STEP HELPERS (8-channel symmetric step-dict schema, same as create_ca2_crc_8ch.py)
# =============================================================================

def _pick_tip(tip_col: int, desc: str) -> Dict[str, Any]:
    return {
        "action": "Pick Up Tip",
        "mode": "auto",
        "slot": TIP_RACK_SLOT,
        "well": f"A{tip_col}",
        "volume": 0.0,
        "labware": TIP_LABWARE,
        "eight_ch_symmetric": True,
        "tip_offset_rows": 0,
        "mounted_channels": "A-H",
        "label": f"[PICK 8-CH] Slot_4 Col {tip_col} (A{tip_col}-H{tip_col}) | {desc}",
    }


def _discard_tip(graveyard_col: int, desc: str) -> Dict[str, Any]:
    return {
        "action": "Discard Tip",
        "mode": "auto",
        "slot": TIP_RACK_SLOT,
        "well": f"A{graveyard_col}",
        "volume": 0.0,
        "labware": TIP_LABWARE,
        "eight_ch_symmetric": True,
        "tip_offset_rows": 0,
        "discard_z_override": 40.5,
        "mounted_channels": "A-H",
        "label": f"[DROP 8-CH] {desc} -> Slot_4 Col {graveyard_col} Graveyard",
    }


def _aspirate(slot: str, well: str, volume: float, labware: str, label: str,
              no_air_cushion: bool = False) -> Dict[str, Any]:
    step: Dict[str, Any] = {
        "action": "Aspirate Media",
        "mode": "auto",
        "slot": slot,
        "well": well,
        "volume": float(volume),
        "labware": labware,
        "eight_ch_symmetric": True,
        "mounted_channels": "A-H",
        "track_liquid": False,
        "label": label,
    }
    if no_air_cushion:
        step["no_air_cushion"] = True
    return step


def _dispense(slot: str, well: str, volume: float, labware: str, label: str,
              no_blowout: bool = False, mix_cycles: int = 0,
              mix_volume: float = 0.0) -> Dict[str, Any]:
    step: Dict[str, Any] = {
        "action": "Dispense Media",
        "mode": "auto",
        "slot": slot,
        "well": well,
        "volume": float(volume),
        "labware": labware,
        "eight_ch_symmetric": True,
        "mounted_channels": "A-H",
        "track_liquid": False,
        "label": label,
    }
    if no_blowout:
        step["no_blowout"] = True
    if mix_cycles > 0:
        step["mix_cycles"] = int(mix_cycles)
        step["mix_volume"] = float(mix_volume)
    return step


# =============================================================================
# PLANNING
# =============================================================================

class LaneAllocator:
    """Allocates draws across source/waste lanes, consuming capacity in lane order.

    Step volumes are PER CHANNEL (8ch head), so a draw of X uL per channel consumes
    8*X uL of physical lane volume. A draw may split across lanes (multiple aspirate
    steps), which is fine because additions are multi-dispensed afterwards anyway.
    """

    def __init__(self, lanes: Sequence[Tuple[str, str, str, str, float]],
                 kind: Optional[str] = None) -> None:
        self.lanes: List[Dict[str, Any]] = []
        for slot, well, labware, lane_kind, usable_ml in lanes:
            if kind is not None and lane_kind != kind:
                continue
            self.lanes.append({
                "slot": slot, "well": well, "labware": labware, "kind": lane_kind,
                "remaining_ul": float(usable_ml) * 1000.0,
            })
        if not self.lanes:
            raise ValueError(f"No lanes configured for kind={kind!r}")

    def draw(self, kind: str, per_channel_ul: float) -> List[Tuple[Dict[str, Any], float]]:
        """Return [(lane, per_channel_ul), ...] summing to per_channel_ul."""
        need = float(per_channel_ul)
        out: List[Tuple[Dict[str, Any], float]] = []
        for lane in self.lanes:
            if lane["kind"] != kind or need <= 1e-9:
                continue
            avail_ch = lane["remaining_ul"] / 8.0
            take = min(avail_ch, need)
            if take > 1e-9:
                out.append((lane, round(take, 3)))
                lane["remaining_ul"] -= 8.0 * take
                need -= take
        if need > 1e-6:
            raise ValueError(
                f"Lanes for kind={kind!r} exhausted: still need {need:g} uL/channel "
                f"({need * 8.0:g} uL total). Add more source lanes."
            )
        return out


def split_strokes(total_ul: float, max_stroke_ul: float) -> List[float]:
    """Split a per-well replacement volume into multi-dispense strokes of <= max_stroke_ul."""
    strokes: List[float] = []
    remaining = float(total_ul)
    while remaining > 1e-9:
        s = min(max_stroke_ul, remaining)
        strokes.append(round(s, 3))
        remaining -= s
    return strokes


# =============================================================================
# CURVE PLANNER
# =============================================================================

def plan_curve(concentrations_mm: Sequence[float],
               well_vol_ul: float = PLATE_WORKING_VOL_UL,
               dead_vol_ul: float = PLATE_DEAD_VOL_UL,
               step0_conc_mm: float = STEP0_CONC_MM,
               curve_start_mm: float = CURVE_START_MM,
               zero_ca_vol_ul: float = ZERO_CA_REPLACE_UL,
               base_conc_mm: float = BASE_CONC_MM,
               stock_conc_mm: float = CA_STOCK_MM,
               max_multi_vol_ul: float = MAX_MULTI_VOL_UL) -> List[Dict[str, Any]]:
    """Plan the cumulative concentration steps.

    Returns step dicts: {"kind": "zero_ca"|"base"|"stock", "from_mm", "to_mm_target",
    "to_mm" (achieved), "vol_ul" (replacement volume per well), "source_conc_mm"}.
    """
    targets = sorted(float(c) for c in concentrations_mm)
    if len(targets) < 2 or targets[0] > curve_start_mm + 1e-9:
        raise ValueError(
            f"First target must be the curve start {curve_start_mm:g} mM; got {targets}"
        )
    if any(b <= a + 1e-12 for a, b in zip(targets, targets[1:])):
        raise ValueError(f"Concentrations must be strictly ascending; got {targets}")

    plan: List[Dict[str, Any]] = []
    c = float(step0_conc_mm)

    # Down-dilution with 0-Ca medium: replace up to (well_vol - dead_vol) until curve start
    # (750 uL well: replace 500 uL twice -> 1.8 -> 0.6 -> 0.2 mM).
    max_remove = well_vol_ul - dead_vol_ul
    for _ in range(10):
        if c <= curve_start_mm + 1e-9:
            break
        v = min(zero_ca_vol_ul, max_remove)
        c_new = c * (well_vol_ul - v) / well_vol_ul
        plan.append({"kind": "zero_ca", "from_mm": c, "to_mm_target": c_new,
                     "to_mm": c_new, "vol_ul": v, "source_conc_mm": 0.0})
        c = c_new
    if abs(c - curve_start_mm) > 1e-6:
        raise ValueError(
            f"0-Ca dilution with {zero_ca_vol_ul:g} uL steps ends at {c:g} mM, "
            f"not the curve start {curve_start_mm:g} mM"
        )

    # Climb: every target above the curve start.
    for t in targets:
        if t <= curve_start_mm + 1e-9:
            continue  # curve start itself is reached by the 0-Ca dilution
        if t <= c + 1e-9:
            raise ValueError(f"Target {t:g} mM is not above current {c:g} mM")
        kind, source_conc = "stock", stock_conc_mm
        v = well_vol_ul * (t - c) / (source_conc - c)
        if t < base_conc_mm:
            v_base = well_vol_ul * (t - c) / (base_conc_mm - c)
            if v_base <= max_multi_vol_ul:
                # 1.8 mM calcium base medium, as long as the replacement stays within
                # the multi-dispense limit (6 x V <= 900 uL per channel).
                v, kind, source_conc = v_base, "base", base_conc_mm
        v = round(v, 1)
        if v > max_multi_vol_ul:
            raise ValueError(
                f"Step {c:g} -> {t:g} mM needs V={v:g} uL > max multi-dispense "
                f"{max_multi_vol_ul:g} uL; raise --ca-stock-mm"
            )
        if v > max_remove:
            raise ValueError(
                f"Step {c:g} -> {t:g} mM needs V={v:g} uL removal > {max_remove:g} uL "
                f"(working {well_vol_ul:g} - dead {dead_vol_ul:g})"
            )
        c_new = (c * (well_vol_ul - v) + source_conc * v) / well_vol_ul
        plan.append({"kind": kind, "from_mm": c, "to_mm_target": t,
                     "to_mm": c_new, "vol_ul": v, "source_conc_mm": source_conc})
        c = c_new
    return plan


# =============================================================================
# STEP BUILDERS
# =============================================================================

def build_plate_steps(steps: List[Dict[str, Any]], plate_slot: str, plate_label: str,
                      tip_col: int, graveyard_col: int,
                      plan: List[Dict[str, Any]],
                      src_alloc: LaneAllocator, waste_alloc: LaneAllocator,
                      mix_cycles: int, mix_vol_ul: float,
                      max_multi_vol_ul: float = MAX_MULTI_VOL_UL,
                      tip_capacity_ul: float = TIP_CAPACITY_UL) -> None:
    """Append the full cumulative Ca2+ prep for one 48-well plate (one tip set)."""
    n = len(plan)
    steps.append(_pick_tip(tip_col, f"{plate_label} cumulative Ca2+ prep ({n} steps)"))
    for i, st in enumerate(plan, 1):
        v = float(st["vol_ul"])
        tag = (f"[Ca PREP {i}/{n}] {st['from_mm']:g}->{st['to_mm_target']:g} mM "
               f"({st['kind']} {st['source_conc_mm']:g} mM, V={v:g} uL)")
        # --- 1. removal: pool column aspirates up to tip capacity, dispense pool to waste
        pool = max(1, min(N_COLS, int(tip_capacity_ul // v)))
        for g in range(0, N_COLS, pool):
            group = list(range(g + 1, min(g + pool, N_COLS) + 1))
            for c in group:
                steps.append(_aspirate(
                    plate_slot, f"A{c}", v, PLATE_LABWARE,
                    f"{tag} REMOVE {v:g} uL from {plate_label} Col {c} "
                    f"(pooled {len(group) * v:g} uL/ch) [Rows A-H]",
                    no_air_cushion=True,
                ))
            for lane, ch_vol in waste_alloc.draw("waste", len(group) * v):
                steps.append(_dispense(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} WASTE {ch_vol:g} uL/ch -> {lane['slot']} {lane['well']} "
                    f"(Cols {group[0]}-{group[-1]})",
                ))
        # --- 2. addition: ONE aspirate of 6xV per stroke, multi-dispense V into each column
        for s in split_strokes(v, max_multi_vol_ul):
            for lane, ch_vol in src_alloc.draw(st["kind"], N_COLS * s):
                steps.append(_aspirate(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} ASPIRATE {ch_vol:g} uL/ch from {lane['slot']} {lane['well']} "
                    f"[{st['source_conc_mm']:g} mM] -> 6x{s:g} uL multi-dispense",
                ))
            for c in range(1, N_COLS + 1):
                last = (c == N_COLS)
                steps.append(_dispense(
                    plate_slot, f"A{c}", s, PLATE_LABWARE,
                    f"{tag} MULTI-DISPENSE {c}/{N_COLS} {s:g} uL -> {plate_label} Col {c}",
                    no_blowout=not last,
                ))
        # --- 3. on the way back: enter each column (6..1) and mix 5x500 uL in place
        for c in range(N_COLS, 0, -1):
            steps.append(_aspirate(
                plate_slot, f"A{c}", mix_vol_ul, PLATE_LABWARE,
                f"{tag} MIX WAY BACK: aspirate {mix_vol_ul:g} uL from {plate_label} Col {c}",
            ))
            steps.append(_dispense(
                plate_slot, f"A{c}", mix_vol_ul, PLATE_LABWARE,
                f"{tag} MIX 8-CH Col {c} [{mix_cycles}x {mix_vol_ul:g} uL In-Place Mix]",
                mix_cycles=mix_cycles, mix_volume=mix_vol_ul,
            ))
    steps.append(_discard_tip(graveyard_col, f"Eject {plate_label} Ca prep tips"))


# =============================================================================
# PROTOCOL ASSEMBLY
# =============================================================================

def get_deck_setup(process_plate2: bool = True) -> Dict[str, str]:
    """Deck setup mapping (slot -> labware file) for the cumulative Ca2+ prep."""
    deck = {
        "Slot_1": TUBE_RACK_LABWARE,   # A1/A2 = 0-Ca medium, A3 = 1.8 mM Ca base
        "Slot_2": TUBE_RACK_LABWARE,   # A1 = 1.8 mM Ca base, A2 = Ca stock, A3 = 0-Ca
        "Slot_3": PLATE_LABWARE,
        "Slot_4": TIP_LABWARE,
        "Slot_6": RESERVOIR_LABWARE,   # lanes A1..A5 = waste
    }
    if process_plate2:
        deck["Slot_5"] = PLATE_LABWARE
    return deck


def build_protocol_dict(concentrations_mm: Optional[Sequence[float]] = None,
                        ca_stock_mm: float = CA_STOCK_MM,
                        base_conc_mm: float = BASE_CONC_MM,
                        step0_conc_mm: float = STEP0_CONC_MM,
                        curve_start_mm: float = CURVE_START_MM,
                        zero_ca_vol_ul: float = ZERO_CA_REPLACE_UL,
                        well_vol_ul: float = PLATE_WORKING_VOL_UL,
                        dead_vol_ul: float = PLATE_DEAD_VOL_UL,
                        mix_cycles: int = MIX_CYCLES,
                        mix_vol_ul: float = MIX_VOL_UL,
                        max_multi_vol_ul: float = MAX_MULTI_VOL_UL,
                        process_plate2: bool = True,
                        output_name: str = DEFAULT_OUTPUT_NAME) -> Dict[str, Any]:
    """Build the full protocol dict (name, description, deck_setup, metadata, steps)."""
    concs = list(concentrations_mm) if concentrations_mm else list(DEFAULT_CONCENTRATIONS_MM)
    plan = plan_curve(concs, well_vol_ul=well_vol_ul, dead_vol_ul=dead_vol_ul,
                      step0_conc_mm=step0_conc_mm, curve_start_mm=curve_start_mm,
                      zero_ca_vol_ul=zero_ca_vol_ul, base_conc_mm=base_conc_mm,
                      stock_conc_mm=ca_stock_mm, max_multi_vol_ul=max_multi_vol_ul)

    src_alloc = LaneAllocator(SOURCE_LANES)
    waste_alloc = LaneAllocator(WASTE_LANES, kind="waste")
    steps: List[Dict[str, Any]] = []
    plates = list(PLATE_SLOTS)
    if not process_plate2:
        plates = plates[:1]
    for idx, (plate_slot, plate_label) in enumerate(plates):
        build_plate_steps(steps, plate_slot, plate_label,
                          tip_col=idx + 1, graveyard_col=12 - idx,
                          plan=plan, src_alloc=src_alloc, waste_alloc=waste_alloc,
                          mix_cycles=mix_cycles, mix_vol_ul=mix_vol_ul,
                          max_multi_vol_ul=max_multi_vol_ul)

    return {
        "name": output_name[:-5] if output_name.endswith(".json") else output_name,
        "description": (
            f"8-Channel (8x1000 uL) cumulative Ca2+ prep in 48-well plates (working 750 uL, "
            f"dead 250 uL). Step 0 = {step0_conc_mm:g} mM; 0-Ca dilution to {curve_start_mm:g} mM, "
            f"then cumulative climb to {concs} mM. Per step: pooled removal, one 6xV aspirate "
            f"multi-dispensed V into each of the 6 columns (V <= {max_multi_vol_ul:g} uL), "
            f"then {mix_cycles}x{mix_vol_ul:g} uL mix per column on the way back."
        ),
        "target_head": "Machine 1 - 8x1000 uL",
        "deck_setup": get_deck_setup(process_plate2),
        "metadata": {
            "assay": "cumulative Ca2+ prep (calcium curve) in 48-well plates",
            "plate_working_vol_ul": well_vol_ul,
            "plate_dead_vol_ul": dead_vol_ul,
            "step0_conc_mm": step0_conc_mm,
            "curve_start_mm": curve_start_mm,
            "zero_ca_replace_ul": zero_ca_vol_ul,
            "base_conc_mm": base_conc_mm,
            "ca_stock_mm": ca_stock_mm,
            "max_multi_dispense_vol_ul": max_multi_vol_ul,
            "mix_cycles": mix_cycles,
            "mix_vol_ul": mix_vol_ul,
            "n_columns": N_COLS,
            "plates": [p[0] for p in plates],
            "curve_targets_mm": concs,
            "steps": [
                {
                    "i": i, "kind": st["kind"], "from_mm": round(st["from_mm"], 6),
                    "to_mm_target": st["to_mm_target"], "to_mm_achieved": round(st["to_mm"], 6),
                    "replace_vol_ul": st["vol_ul"], "source_conc_mm": st["source_conc_mm"],
                }
                for i, st in enumerate(plan, 1)
            ],
            "eight_ch_symmetric": True,
        },
        "steps": steps,
    }


# =============================================================================
# SAVE
# =============================================================================

def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def save_protocol(protocol: Dict[str, Any], output_name: str = DEFAULT_OUTPUT_NAME) -> List[str]:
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


# =============================================================================
# CLI
# =============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Machine 1 (8x1000 uL, 8ch): cumulative Ca2+ prep in 48-well plates "
                    "(750 uL working / 250 uL dead). Step 0 = 1.8 mM; two 500 uL 0-Ca "
                    "replacements -> 0.2 mM; then climb through the target concentrations "
                    "with 50-150 uL replacements (6-col multi-dispense + 5x500 uL mix)."
    )
    parser.add_argument("--concentrations", type=float, nargs="+",
                        default=DEFAULT_CONCENTRATIONS_MM,
                        help="Ascending curve targets in mM, first = curve start. "
                             f"Default: {DEFAULT_CONCENTRATIONS_MM}")
    parser.add_argument("--ca-stock-mm", type=float, default=CA_STOCK_MM,
                        help=f"Concentrated Ca2+ stock in mM used once the 1.8 mM base would "
                             f"need >150 uL replacement (default {CA_STOCK_MM:g}).")
    parser.add_argument("--base-conc-mm", type=float, default=BASE_CONC_MM,
                        help=f"Calcium base medium concentration in mM (default {BASE_CONC_MM:g}).")
    parser.add_argument("--step0-conc-mm", type=float, default=STEP0_CONC_MM,
                        help=f"Starting Ca2+ at step 0 in mM (default {STEP0_CONC_MM:g}).")
    parser.add_argument("--curve-start-mm", type=float, default=CURVE_START_MM,
                        help=f"Curve start reached by 0-Ca dilution (default {CURVE_START_MM:g}).")
    parser.add_argument("--zero-ca-vol", type=float, default=ZERO_CA_REPLACE_UL,
                        help=f"0-Ca replacement volume per dilution step in uL "
                             f"(default {ZERO_CA_REPLACE_UL:g}).")
    parser.add_argument("--well-vol", type=float, default=PLATE_WORKING_VOL_UL,
                        help=f"48-well working volume per well in uL (default {PLATE_WORKING_VOL_UL:g}).")
    parser.add_argument("--dead-vol", type=float, default=PLATE_DEAD_VOL_UL,
                        help=f"48-well dead volume per well in uL (default {PLATE_DEAD_VOL_UL:g}).")
    parser.add_argument("--max-multi-vol", type=float, default=MAX_MULTI_VOL_UL,
                        help=f"Max per-column volume in one 6-col multi-dispense in uL "
                             f"(default {MAX_MULTI_VOL_UL:g}).")
    parser.add_argument("--mix-cycles", type=int, default=MIX_CYCLES,
                        help=f"In-place mix cycles per column on the way back (default {MIX_CYCLES}).")
    parser.add_argument("--mix-vol", type=float, default=MIX_VOL_UL,
                        help=f"Mix volume per cycle in uL (default {MIX_VOL_UL:g}).")
    parser.add_argument("--plate1-only", action="store_true",
                        help="Process only the Slot_3 plate (skip Slot_5).")
    parser.add_argument("--output", default=DEFAULT_OUTPUT_NAME,
                        help=f"Output JSON filename (default {DEFAULT_OUTPUT_NAME}).")
    args = parser.parse_args()

    try:
        protocol = build_protocol_dict(
            concentrations_mm=args.concentrations,
            ca_stock_mm=args.ca_stock_mm,
            base_conc_mm=args.base_conc_mm,
            step0_conc_mm=args.step0_conc_mm,
            curve_start_mm=args.curve_start_mm,
            zero_ca_vol_ul=args.zero_ca_vol,
            well_vol_ul=args.well_vol,
            dead_vol_ul=args.dead_vol,
            mix_cycles=args.mix_cycles,
            mix_vol_ul=args.mix_vol,
            max_multi_vol_ul=args.max_multi_vol,
            process_plate2=not args.plate1_only,
            output_name=args.output,
        )
    except ValueError as e:
        parser.error(str(e))

    written = save_protocol(protocol, args.output)
    meta = protocol["metadata"]
    print(f"Generated cumulative Ca2+ prep protocol (Machine 1, 8ch): "
          f"{len(protocol['steps'])} steps")
    print(f"  Plates: {meta['plates']} | well {meta['plate_working_vol_ul']:g} uL working / "
          f"{meta['plate_dead_vol_ul']:g} uL dead | step 0 = {meta['step0_conc_mm']:g} mM")
    print(f"  0-Ca dilution: {meta['zero_ca_replace_ul']:g} uL replacements -> curve start "
          f"{meta['curve_start_mm']:g} mM | base {meta['base_conc_mm']:g} mM | "
          f"stock {meta['ca_stock_mm']:g} mM")
    print(f"  Mix on the way back: {meta['mix_cycles']}x{meta['mix_vol_ul']:g} uL per column")
    print("  Curve plan (per well):")
    for st in meta["steps"]:
        warn = ("  <-- below 50 uL design window"
                if 0 < st["replace_vol_ul"] < MIN_ADD_VOL_UL else "")
        print(f"    step {st['i']:>2}: {st['from_mm']:>6g} -> {st['to_mm_target']:>4g} mM "
              f"(achieved {st['to_mm_achieved']:g}) | replace {st['replace_vol_ul']:g} uL "
              f"with {st['kind']} {st['source_conc_mm']:g} mM{warn}")
    for p in written:
        print(f"  Saved -> {p}")


if __name__ == "__main__":
    main()
