#!/usr/bin/env python3
"""
8-Channel (8x1000 uL) Ca2+ CRC pipetting program generated FROM the Excel planning
table (examples/20261125_Biohit_Calcium_CRC_Pipetting_8ch.xlsx, sheet "8ch").

Excel table layout (cached values; col -> meaning):
  A4/B4 = Cols (6), A5/B5 = Volume per well (750 uL), A6/B6 = maxChange (150 uL)
  A7..A9 = reservoir definitions (B = Ca conc in mM, D = medium)
  Per step row (E..N): E=Step, F=ist (mM), H=change (mM), I=soll (mM),
  L=Reservoir (Ca conc of the reservoir to use: 0 / 1.8 / 7 mM), N=change volume (uL per well)

Reservoirs (3, as requested):
  Reservoir 1 = 0 mM   -> calcium-free DMEM        (col L = 0)
  Reservoir 2 = 1.8 mM -> alpha-MEM with 1.8 mM Ca2+ (col L = 1.8)
  Reservoir 3 = 7 mM   -> alpha-MEM with 7 mM Ca2+  (col L = 7)

Assay: start 1.8 mM -> two 500 uL exchanges with reservoir 1 (0-Ca) -> 0.2 mM,
then stepwise up to 5 mM (reservoir 2 while V <= 150 uL, then reservoir 3),
then back down to 1.8 mM (reservoir 1). Steps with N=0 (hold) are skipped.

Per step (8ch, volumes are PER CHANNEL = per well), well volume stays 750 uL
(working volume 750 uL, dead volume 250 uL -> max removal 500 uL):
  1. removal: aspirate N from plate columns (pooled up to 1000 uL/ch), dispense to waste
  2. addition: per stroke s of N (s <= maxChange = 150 uL): ONE aspirate of 6xs from the
     reservoir lane, then multi-dispense s into each of the 6 columns
     (no_blowout on all but the last) - e.g. N=150: 900 uL aspirate -> 6x150 uL
  3. on the way back: enter each column (6..1) and mix 5 x 500 uL in place
One tip set per plate (tips only aspirate FROM reservoir lanes, so lanes stay clean).

Deck layout (Machine 1 - 8x1000 uL):
  - Slot_1: 3-well reservoir - A1 = waste overflow, A2/A3 = Reservoir 1 overflow
  - Slot_2: 3-well reservoir - A1 = waste overflow, A2 = Reservoir 2 overflow, A3 = Reservoir 3 overflow
  - Slot_3: 48-well plate (myriamed_48_well.json, Cols 1..6 = Rows A-H)
  - Slot_4: 1000 uL tip rack
  - Slot_5: 48-well plate 2 (optional, --plate2; needs enough waste lanes)
  - Slot_6: 7-column reservoir - A1/A2 = Reservoir 1 (0 mM), A3 = Reservoir 2 (1.8 mM),
    A4 = Reservoir 3 (7 mM), A5..A7 = waste

Usage:
  python examples/create_ca2_crc_8ch_xlsx.py                 # read examples/*.xlsx, 1 plate
  python examples/create_ca2_crc_8ch_xlsx.py --plate2
  python examples/create_ca2_crc_8ch_xlsx.py --xlsx path/to/table.xlsx --output my.json
"""

import argparse
import json
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import Any, Dict, List, Optional, Sequence, Tuple

# =============================================================================
# MINIMAL XLSX READER (stdlib only - no openpyxl in this environment)
# =============================================================================

_XLSX_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
            "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}


def _col_to_idx(col: str) -> int:
    idx = 0
    for ch in col:
        idx = idx * 26 + (ord(ch.upper()) - ord("A") + 1)
    return idx - 1


def _split_ref(ref: str) -> Tuple[int, int]:
    m = re.match(r"([A-Z]+)(\d+)", ref)
    return _col_to_idx(m.group(1)), int(m.group(2)) - 1


def load_xlsx(path: str) -> Dict[str, List[List[Any]]]:
    """Return {sheet_name: grid}; grid[ri][ci] is the cached cell value
    (formula appended as 'value [=formula]')."""
    z = zipfile.ZipFile(path)
    shared: List[str] = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall("m:si", _XLSX_NS):
            shared.append("".join(t.text or "" for t in si.iter("{%s}t" % _XLSX_NS["m"])))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    rel_map = {rel.get("Id"): rel.get("Target") for rel in rels}
    out: Dict[str, List[List[Any]]] = {}
    for sh in wb.find("m:sheets", _XLSX_NS):
        target = rel_map[sh.get("{%s}id" % _XLSX_NS["r"])]
        if not target.startswith("xl/"):
            target = "xl/" + target.lstrip("/")
        root = ET.fromstring(z.read(target))
        rows: Dict[int, Dict[int, Any]] = {}
        max_col = 0
        for c in root.iter("{%s}c" % _XLSX_NS["m"]):
            ci, ri = _split_ref(c.get("r"))
            t = c.get("t")
            v = c.find("m:v", _XLSX_NS)
            f = c.find("m:f", _XLSX_NS)
            is_el = c.find("m:is", _XLSX_NS)
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr" and is_el is not None:
                val = "".join(x.text or "" for x in is_el.iter("{%s}t" % _XLSX_NS["m"]))
            elif v is not None:
                val = v.text
            else:
                val = ""
            if f is not None and f.text:
                val = "%s [=%s]" % (val, f.text)
            rows.setdefault(ri, {})[ci] = val
            max_col = max(max_col, ci)
        out[sh.get("name")] = [[rows[ri].get(ci, "") for ci in range(max_col + 1)]
                               for ri in sorted(rows)]
    return out


# =============================================================================
# CONFIGURATION
# =============================================================================

DEFAULT_XLSX = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "20261125_Biohit_Calcium_CRC_Pipetting_8ch.xlsx")
DEFAULT_SHEET = "8ch"

# Reservoir mapping by Ca concentration in col L: conc -> (reservoir #, medium description).
RESERVOIR_BY_CONC: Dict[float, Tuple[int, str]] = {
    0.0: (1, "calcium-free DMEM (0 mM Ca2+)"),
    1.8: (2, "alpha-MEM + 1.8 mM Ca2+"),
    7.0: (3, "alpha-MEM + 7 mM Ca2+"),
    8.0: (3, "alpha-MEM + 8 mM Ca2+"),
}

# 7 mM high-Ca fallback table (matching steps 1..24 for 7.0 mM alpha-MEM)
STEPS_7MM: List[Dict[str, Any]] = [
    {"row": 3, "step": 1, "ist_mm": 1.8, "change_mm": -1.2, "soll_mm": 0.6, "res_conc_mm": 0.0, "vol_ul": 500.0},
    {"row": 4, "step": 2, "ist_mm": 0.6, "change_mm": -0.4, "soll_mm": 0.2, "res_conc_mm": 0.0, "vol_ul": 500.0},
    {"row": 5, "step": 3, "ist_mm": 0.2, "change_mm": 0.1, "soll_mm": 0.3, "res_conc_mm": 1.8, "vol_ul": 46.875},
    {"row": 6, "step": 4, "ist_mm": 0.3, "change_mm": 0.1, "soll_mm": 0.4, "res_conc_mm": 1.8, "vol_ul": 50.0},
    {"row": 7, "step": 5, "ist_mm": 0.4, "change_mm": 0.1, "soll_mm": 0.5, "res_conc_mm": 1.8, "vol_ul": 53.571},
    {"row": 8, "step": 6, "ist_mm": 0.5, "change_mm": 0.1, "soll_mm": 0.6, "res_conc_mm": 1.8, "vol_ul": 57.692},
    {"row": 9, "step": 7, "ist_mm": 0.6, "change_mm": 0.1, "soll_mm": 0.7, "res_conc_mm": 1.8, "vol_ul": 62.5},
    {"row": 10, "step": 8, "ist_mm": 0.7, "change_mm": 0.1, "soll_mm": 0.8, "res_conc_mm": 1.8, "vol_ul": 68.182},
    {"row": 11, "step": 9, "ist_mm": 0.8, "change_mm": 0.1, "soll_mm": 0.9, "res_conc_mm": 1.8, "vol_ul": 75.0},
    {"row": 12, "step": 10, "ist_mm": 0.9, "change_mm": 0.1, "soll_mm": 1.0, "res_conc_mm": 1.8, "vol_ul": 83.333},
    {"row": 13, "step": 11, "ist_mm": 1.0, "change_mm": 0.1, "soll_mm": 1.1, "res_conc_mm": 1.8, "vol_ul": 93.75},
    {"row": 14, "step": 12, "ist_mm": 1.1, "change_mm": 0.1, "soll_mm": 1.2, "res_conc_mm": 1.8, "vol_ul": 107.143},
    {"row": 15, "step": 13, "ist_mm": 1.2, "change_mm": 0.2, "soll_mm": 1.4, "res_conc_mm": 7.0, "vol_ul": 25.862},
    {"row": 16, "step": 14, "ist_mm": 1.4, "change_mm": 0.2, "soll_mm": 1.6, "res_conc_mm": 7.0, "vol_ul": 26.786},
    {"row": 17, "step": 15, "ist_mm": 1.6, "change_mm": 0.2, "soll_mm": 1.8, "res_conc_mm": 7.0, "vol_ul": 27.778},
    {"row": 18, "step": 16, "ist_mm": 1.8, "change_mm": 0.2, "soll_mm": 2.0, "res_conc_mm": 7.0, "vol_ul": 28.846},
    {"row": 19, "step": 17, "ist_mm": 2.0, "change_mm": 0.5, "soll_mm": 2.5, "res_conc_mm": 7.0, "vol_ul": 75.0},
    {"row": 20, "step": 18, "ist_mm": 2.5, "change_mm": 0.5, "soll_mm": 3.0, "res_conc_mm": 7.0, "vol_ul": 83.333},
    {"row": 21, "step": 19, "ist_mm": 3.0, "change_mm": 0.5, "soll_mm": 3.5, "res_conc_mm": 7.0, "vol_ul": 93.75},
    {"row": 22, "step": 20, "ist_mm": 3.5, "change_mm": 0.5, "soll_mm": 4.0, "res_conc_mm": 7.0, "vol_ul": 107.143},
    {"row": 23, "step": 21, "ist_mm": 4.0, "change_mm": 0.5, "soll_mm": 4.5, "res_conc_mm": 7.0, "vol_ul": 125.0},
    {"row": 24, "step": 22, "ist_mm": 4.5, "change_mm": 0.5, "soll_mm": 5.0, "res_conc_mm": 7.0, "vol_ul": 150.0},
    {"row": 25, "step": 23, "ist_mm": 5.0, "change_mm": -1.7, "soll_mm": 3.3, "res_conc_mm": 0.0, "vol_ul": 255.0},
    {"row": 26, "step": 24, "ist_mm": 3.3, "change_mm": -1.5, "soll_mm": 1.8, "res_conc_mm": 0.0, "vol_ul": 340.909},
]

# Plate specs (48-well Myriamed): working 750 uL, dead 250 uL -> max removal 500 uL.
PLATE_WORKING_VOL_UL: float = 750.0
PLATE_DEAD_VOL_UL: float = 250.0
N_COLS: int = 6
TIP_CAPACITY_UL: float = 1000.0

# Mix on the way back after each step: 5 x 500 uL in-place per column.
MIX_CYCLES: int = 5
MIX_VOL_UL: float = 500.0

# Labware filenames (must exist in the labware directory).
PLATE_LABWARE = "myriamed_48_well.json"
TIP_LABWARE = "tip_rack_1000ul.json"
RESERVOIR_7_LABWARE = "reservoir_7_column.json"
RESERVOIR_3_LABWARE = "reservoir_3_well.json"

WASTE_TROUGH_LABWARE = "waste_trough.json"
DEFAULT_WAIT_SEC: int = 180

# Lab slots for FOC48 Ca2+ Curve (Slot_1/Slot_2 empty, Slot_3..6 active):
#   Slot_3 = tips, Slot_4 = 48-well EHM (imaging), Slot_5 = 7-col reservoir (26 mL usable/lane, leaving 4 mL dead vol in 30 mL lanes),
#   Slot_6 = open waste trough (liquid waste + final tip ejection)
FOC48_DECK_LANES: List[Tuple[str, str, str, str, float]] = [
    ("Slot_5", "A1", RESERVOIR_7_LABWARE, "r1", 26.0),
    ("Slot_5", "A2", RESERVOIR_7_LABWARE, "r1", 26.0),
    ("Slot_5", "A3", RESERVOIR_7_LABWARE, "r1", 26.0),
    ("Slot_5", "A4", RESERVOIR_7_LABWARE, "r2", 26.0),
    ("Slot_5", "A5", RESERVOIR_7_LABWARE, "r2", 26.0),
    ("Slot_5", "A6", RESERVOIR_7_LABWARE, "r3", 26.0),
    ("Slot_5", "A7", RESERVOIR_7_LABWARE, "r3", 26.0),
    ("Slot_6", "A1", WASTE_TROUGH_LABWARE, "waste", 1000.0),
]
DECK_LANES: List[Tuple[str, str, str, str, float]] = [
    ("Slot_6", "A1", RESERVOIR_7_LABWARE, "r1", 40.0),
    ("Slot_6", "A2", RESERVOIR_7_LABWARE, "r1", 40.0),
    ("Slot_6", "A3", RESERVOIR_7_LABWARE, "r2", 40.0),
    ("Slot_6", "A4", RESERVOIR_7_LABWARE, "r3", 40.0),
    ("Slot_6", "A5", RESERVOIR_7_LABWARE, "waste", 40.0),
    ("Slot_6", "A6", RESERVOIR_7_LABWARE, "waste", 40.0),
    ("Slot_6", "A7", RESERVOIR_7_LABWARE, "waste", 40.0),
    ("Slot_1", "A1", RESERVOIR_3_LABWARE, "waste", 40.0),
    ("Slot_1", "A2", RESERVOIR_3_LABWARE, "r1", 40.0),
    ("Slot_1", "A3", RESERVOIR_3_LABWARE, "r1", 40.0),
    ("Slot_2", "A1", RESERVOIR_3_LABWARE, "waste", 40.0),
    ("Slot_2", "A2", RESERVOIR_3_LABWARE, "r2", 40.0),
    ("Slot_2", "A3", RESERVOIR_3_LABWARE, "r3", 40.0),
]

PLATE_SLOTS: List[Tuple[str, str]] = [("Slot_3", "Plate 1 (Slot_3)"), ("Slot_5", "Plate 2 (Slot_5)")]
TIP_RACK_SLOT = "Slot_4"

MACHINE_1_SUBFOLDER = "Machine 1 - 8x1000 uL"

# =============================================================================
# STEP HELPERS (8-channel symmetric step-dict schema, same as the other 8ch scripts)
# =============================================================================

def _pick_tip(tip_col: int, desc: str) -> Dict[str, Any]:
    return {
        "action": "Pick Up Tip", "mode": "auto", "slot": TIP_RACK_SLOT, "well": f"A{tip_col}",
        "volume": 0.0, "labware": TIP_LABWARE, "eight_ch_symmetric": True,
        "tip_offset_rows": 0, "mounted_channels": "A-H",
        "label": f"[PICK 8-CH] Slot_4 Col {tip_col} (A{tip_col}-H{tip_col}) | {desc}",
    }


def _discard_tip(graveyard_col: int, desc: str) -> Dict[str, Any]:
    return {
        "action": "Discard Tip", "mode": "auto", "slot": TIP_RACK_SLOT, "well": f"A{graveyard_col}",
        "volume": 0.0, "labware": TIP_LABWARE, "eight_ch_symmetric": True,
        "tip_offset_rows": 0, "discard_z_override": 40.5, "mounted_channels": "A-H",
        "label": f"[DROP 8-CH] {desc} -> Slot_4 Col {graveyard_col} Graveyard",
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


# =============================================================================
# EXCEL TABLE PARSING
# =============================================================================

# Column indices in sheet "8ch" (0-based): A=0 ... E=4 Step, F=5 ist, H=7 change,
# I=8 soll, L=11 Reservoir conc, N=13 change uL.
COL_STEP, COL_IST, COL_CHANGE, COL_SOLL, COL_RES, COL_VOL = 4, 5, 7, 8, 11, 13


def _cell_num(grid: List[List[Any]], ri: int, ci: int) -> Optional[float]:
    if ri >= len(grid) or ci >= len(grid[ri]):
        return None
    v = grid[ri][ci]
    if isinstance(v, str):
        v = v.split(" [=")[0].strip()
        if v in ("", "None"):
            return None
        try:
            return float(v)
        except ValueError:
            return None
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def read_table(xlsx_path: str, sheet: str = DEFAULT_SHEET) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Read config block (A/B columns) and step rows (E..N) from the Excel sheet.

    Returns (config, steps) where each step is
    {"row", "step", "ist_mm", "soll_mm", "res_conc_mm", "vol_ul"} (vol_ul = col N, per well).
    """
    data = load_xlsx(xlsx_path)
    if sheet not in data:
        raise ValueError(f"Sheet {sheet!r} not found in {xlsx_path}; sheets: {list(data)}")
    grid = data[sheet]
    cfg: Dict[str, Any] = {"xlsx": xlsx_path, "sheet": sheet, "reservoirs": []}
    for ri, row in enumerate(grid):
        label = row[0] if row else ""
        if isinstance(label, str):
            label = label.split(" [=")[0].strip()
        if label == "Cols":
            cfg["cols"] = _cell_num(grid, ri, 1)
        elif label == "Volume":
            cfg["volume_ul"] = _cell_num(grid, ri, 1)
        elif label == "maxChange":
            cfg["max_change_ul"] = _cell_num(grid, ri, 1)
        elif isinstance(label, str) and label.lower().startswith("reservoir"):
            conc = _cell_num(grid, ri, 1)
            medium = grid[ri][3] if len(grid[ri]) > 3 else ""
            if isinstance(medium, str):
                medium = medium.split(" [=")[0].strip()
            cfg["reservoirs"].append({"label": label, "conc_mm": conc, "medium": medium})
    steps: List[Dict[str, Any]] = []
    for ri, row in enumerate(grid):
        step_no = _cell_num(grid, ri, COL_STEP)
        if step_no is None or step_no != int(step_no):
            continue  # header / Total row
        vol = _cell_num(grid, ri, COL_VOL)
        if vol is None:
            continue
        res = _cell_num(grid, ri, COL_RES)
        steps.append({
            "row": ri + 1,
            "step": int(step_no),
            "ist_mm": _cell_num(grid, ri, COL_IST),
            "change_mm": _cell_num(grid, ri, COL_CHANGE),
            "soll_mm": _cell_num(grid, ri, COL_SOLL),
            "res_conc_mm": res,
            "vol_ul": vol,
        })
    if not steps:
        raise ValueError(f"No step rows found in sheet {sheet!r} of {xlsx_path}")
    return cfg, steps


# =============================================================================
# LANE ALLOCATOR / STROKE SPLIT
# =============================================================================

class LaneAllocator:
    """Allocates draws across deck lanes, consuming capacity in lane order.

    Step volumes are PER CHANNEL (8ch), so a draw of X uL per channel consumes
    8*X uL of physical lane volume. A draw may split across lanes (extra aspirate steps).
    """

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
                f"({need * 8.0:g} uL total). Add more lanes or reduce plates."
            )
        return out


def split_strokes(total_ul: float, max_stroke_ul: float) -> List[float]:
    """Split a per-well exchange volume into multi-dispense strokes of <= max_stroke_ul."""
    strokes: List[float] = []
    remaining = float(total_ul)
    while remaining > 1e-9:
        s = min(max_stroke_ul, remaining)
        strokes.append(round(s, 3))
        remaining -= s
    return strokes


# =============================================================================
# STEP PLANNING (from Excel rows)
# =============================================================================

def plan_from_table(cfg: Dict[str, Any], raw_steps: List[Dict[str, Any]],
                    well_vol_ul: float = PLATE_WORKING_VOL_UL,
                    dead_vol_ul: float = PLATE_DEAD_VOL_UL,
                    max_change_ul: Optional[float] = None) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Validate/normalize the Excel steps.

    Returns (active_steps, skipped_steps). Active steps get reservoir_no, reservoir_kind,
    medium, vol_ul (rounded to 0.1), strokes, achieved_mm. Steps with vol_ul ~ 0 are skipped.
    """
    if max_change_ul is None:
        max_change_ul = cfg.get("max_change_ul") or 150.0
    max_remove = well_vol_ul - dead_vol_ul
    active: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    c = None
    for st in raw_steps:
        v = round(float(st["vol_ul"]), 1)
        if v <= 0.05:
            skipped.append(st)
            continue
        if v > max_remove + 1e-9:
            raise ValueError(
                f"Step {st['step']}: exchange {v:g} uL > max removal {max_remove:g} uL "
                f"(working {well_vol_ul:g} - dead {dead_vol_ul:g})"
            )
        conc = st["res_conc_mm"]
        key = round(float(conc), 1) if conc is not None else None
        if key not in RESERVOIR_BY_CONC:
            raise ValueError(
                f"Step {st['step']}: col L reservoir conc {conc!r} not in "
                f"RESERVOIR_BY_CONC {sorted(RESERVOIR_BY_CONC)}"
            )
        res_no, medium = RESERVOIR_BY_CONC[key]
        if c is None:
            c = st["ist_mm"] if st["ist_mm"] is not None else 1.8
        achieved = (c * (well_vol_ul - v) + key * v) / well_vol_ul
        active.append({
            **st, "vol_ul": v, "res_conc_mm": key, "reservoir_no": res_no,
            "reservoir_kind": f"r{res_no}", "medium": medium,
            "strokes": split_strokes(v, float(max_change_ul)),
            "from_mm": c, "achieved_mm": achieved,
        })
        c = achieved
    return active, skipped


# =============================================================================
# STEP BUILDERS
# =============================================================================

def build_plate_steps(steps: List[Dict[str, Any]], plate_slot: str, plate_label: str,
                      tip_col: int, graveyard_col: int,
                      plan: List[Dict[str, Any]], alloc: LaneAllocator,
                      max_change_ul: float, mix_cycles: int, mix_vol_ul: float,
                      tip_capacity_ul: float = TIP_CAPACITY_UL) -> None:
    """Append the full 8ch pipetting program for one 48-well plate (one tip set)."""
    n = len(plan)
    steps.append(_pick_tip(tip_col, f"{plate_label} Ca2+ CRC curve from Excel ({n} exchange steps)"))
    for i, st in enumerate(plan, 1):
        v = float(st["vol_ul"])
        res_label = f"Reservoir {st['reservoir_no']} [{st['res_conc_mm']:g} mM, {st['medium']}]"
        tag = (f"[Ca 8ch STEP {i}/{n} = sheet step {st['step']}] "
               f"{st['from_mm']:g}->{st['soll_mm']:g} mM | exchange {v:g} uL from {res_label}")
        # --- 1. removal: pool column aspirates up to tip capacity, dispense pool to waste
        pool = max(1, min(N_COLS, int(tip_capacity_ul // v)))
        for g in range(0, N_COLS, pool):
            group = list(range(g + 1, min(g + pool, N_COLS) + 1))
            for col in group:
                steps.append(_aspirate(
                    plate_slot, f"A{col}", v, PLATE_LABWARE,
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
        # --- 2. addition: per stroke, ONE aspirate of 6xs, multi-dispense s into each column
        for s in st["strokes"]:
            for lane, ch_vol in alloc.draw(st["reservoir_kind"], N_COLS * s):
                steps.append(_aspirate(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} ASPIRATE {ch_vol:g} uL/ch from {lane['slot']} {lane['well']} "
                    f"[{res_label}] -> 6x{s:g} uL multi-dispense",
                ))
            for col in range(1, N_COLS + 1):
                last = (col == N_COLS)
                steps.append(_dispense(
                    plate_slot, f"A{col}", s, PLATE_LABWARE,
                    f"{tag} MULTI-DISPENSE {col}/{N_COLS} {s:g} uL -> {plate_label} Col {col}",
                    no_blowout=not last,
                ))
        # --- 3. on the way back: enter each column (6..1) and mix in place
        if mix_cycles > 0:
            for col in range(N_COLS, 0, -1):
                steps.append(_aspirate(
                    plate_slot, f"A{col}", mix_vol_ul, PLATE_LABWARE,
                    f"{tag} MIX WAY BACK: aspirate {mix_vol_ul:g} uL from {plate_label} Col {col}",
                ))
                steps.append(_dispense(
                    plate_slot, f"A{col}", mix_vol_ul, PLATE_LABWARE,
                    f"{tag} MIX 8-CH Col {col} [{mix_cycles}x {mix_vol_ul:g} uL In-Place Mix]",
                    mix_cycles=mix_cycles, mix_volume=mix_vol_ul,
                ))
    steps.append(_discard_tip(graveyard_col, f"Eject {plate_label} tips"))


# =============================================================================
# PROTOCOL ASSEMBLY
# =============================================================================

def get_deck_setup(process_plate2: bool = False) -> Dict[str, str]:
    deck = {
        "Slot_1": RESERVOIR_3_LABWARE,   # A1 waste overflow, A2/A3 Reservoir 1 overflow
        "Slot_2": RESERVOIR_3_LABWARE,   # A1 waste overflow, A2 Reservoir 2, A3 Reservoir 3
        "Slot_3": PLATE_LABWARE,
        "Slot_4": TIP_LABWARE,
        "Slot_6": RESERVOIR_7_LABWARE,   # A1/A2 R1 (0 mM), A3 R2 (1.8 mM), A4 R3 (7 mM), A5-A7 waste
    }
    if process_plate2:
        deck["Slot_5"] = PLATE_LABWARE
    return deck


def build_protocol_dict(xlsx_path: str = DEFAULT_XLSX, sheet: str = DEFAULT_SHEET,
                        process_plate2: bool = False,
                        mix_cycles: int = MIX_CYCLES, mix_vol_ul: float = MIX_VOL_UL,
                        well_vol_ul: float = PLATE_WORKING_VOL_UL,
                        dead_vol_ul: float = PLATE_DEAD_VOL_UL,
                        max_change_ul: Optional[float] = None,
                        output_name: Optional[str] = None) -> Dict[str, Any]:
    """Build the full protocol dict (name, description, deck_setup, metadata, steps)."""
    cfg, raw_steps = read_table(xlsx_path, sheet)
    plan, skipped = plan_from_table(cfg, raw_steps, well_vol_ul, dead_vol_ul, max_change_ul)
    mc = float(max_change_ul if max_change_ul is not None else (cfg.get("max_change_ul") or 150.0))

    alloc = LaneAllocator(DECK_LANES)
    steps: List[Dict[str, Any]] = []
    plates = list(PLATE_SLOTS) if process_plate2 else PLATE_SLOTS[:1]
    for idx, (plate_slot, plate_label) in enumerate(plates):
        build_plate_steps(steps, plate_slot, plate_label,
                          tip_col=idx + 1, graveyard_col=12 - idx,
                          plan=plan, alloc=alloc, max_change_ul=mc,
                          mix_cycles=mix_cycles, mix_vol_ul=mix_vol_ul)

    if output_name is None:
        base = os.path.splitext(os.path.basename(xlsx_path))[0]
        output_name = base + ".json"

    # per-reservoir consumption per plate (mL): sum(N) x 48 wells / 1000
    per_plate_ml = {k: round(sum(s["vol_ul"] for s in plan if s["reservoir_kind"] == k)
                             * N_COLS * 8 / 1000.0, 2)
                    for k in ("r1", "r2", "r3")}
    waste_ml = round(sum(s["vol_ul"] for s in plan) * N_COLS * 8 / 1000.0, 2)

    return {
        "name": output_name[:-5] if output_name.endswith(".json") else output_name,
        "description": (
            f"8-Channel (8x1000 uL) Ca2+ CRC curve from Excel {os.path.basename(xlsx_path)} "
            f"(sheet {sheet!r}): 1.8 mM -> 0.2 mM via 0-Ca reservoir, stepwise up to 5 mM, "
            f"back to 1.8 mM. Per step: pooled removal, 6-col multi-dispense (strokes <= "
            f"{mc:g} uL) from the reservoir in col L, then {mix_cycles}x{mix_vol_ul:g} uL mix "
            f"per column on the way back."
        ),
        "target_head": "Machine 1 - 8x1000 uL",
        "deck_setup": get_deck_setup(process_plate2),
        "metadata": {
            "assay": "Ca2+ CRC cumulative curve (Excel-driven)",
            "source_xlsx": xlsx_path,
            "source_sheet": sheet,
            "excel_config": {k: v for k, v in cfg.items() if k != "reservoirs"},
            "excel_reservoirs": cfg.get("reservoirs", []),
            "reservoir_map": {str(k): {"reservoir": v[0], "medium": v[1]}
                              for k, v in RESERVOIR_BY_CONC.items()},
            "plate_working_vol_ul": well_vol_ul,
            "plate_dead_vol_ul": dead_vol_ul,
            "max_change_ul": mc,
            "mix_cycles": mix_cycles,
            "mix_vol_ul": mix_vol_ul,
            "n_columns": N_COLS,
            "plates": [p[0] for p in plates],
            "reservoir_consumption_ml_per_plate": per_plate_ml,
            "waste_ml_per_plate": waste_ml,
            "steps": [
                {
                    "sheet_row": s["row"], "sheet_step": s["step"],
                    "ist_mm": s["ist_mm"], "soll_mm": s["soll_mm"],
                    "from_mm": round(s["from_mm"], 6), "achieved_mm": round(s["achieved_mm"], 6),
                    "col_L_reservoir_conc_mm": s["res_conc_mm"],
                    "reservoir": s["reservoir_no"], "medium": s["medium"],
                    "exchange_ul_per_well": s["vol_ul"], "strokes": s["strokes"],
                }
                for s in plan
            ],
            "skipped_hold_steps": [{"sheet_step": s["step"], "vol_ul": s["vol_ul"]} for s in skipped],
            "eight_ch_symmetric": True,
        },
        "steps": steps,
    }


def _mix_well(slot: str, well: str, mix_cycles: int, mix_volume: float, label: str) -> Dict[str, Any]:
    return {
        "action": "Mix Well",
        "mode": "auto",
        "slot": slot,
        "well": well,
        "volume": float(mix_volume),
        "labware": PLATE_LABWARE,
        "eight_ch_symmetric": True,
        "mounted_channels": "A-H",
        "mix_cycles": int(mix_cycles),
        "mix_volume": float(mix_volume),
        "track_liquid": False,
        "label": label,
    }


def build_ca2_curve_foc48_protocol(
    high_ca_mm: float = 8.0,
    wait_sec: int = DEFAULT_WAIT_SEC,
    mix_cycles: int = MIX_CYCLES,
    mix_vol_ul: float = MIX_VOL_UL,
    well_vol_ul: float = PLATE_WORKING_VOL_UL,
    dead_vol_ul: float = PLATE_DEAD_VOL_UL,
    max_change_ul: Optional[float] = None,
    xlsx_path: str = DEFAULT_XLSX,
    sheet: str = DEFAULT_SHEET,
    output_name: Optional[str] = None,
) -> Dict[str, Any]:
    """Build Machine 1 (8x1000 uL) Ca2+ Curve protocol with Wait + FOC48 on Slots 3-6.

    Deck layout:
      - Slot_3: 1000 uL tip rack (single 8-tip pickup at A1, kept mounted for the run)
      - Slot_4: Myriamed 48-well EHM plate (imaging slot)
      - Slot_5: 7-column reservoir (A1-A3 = 0 mM, A4-A5 = 1.8 mM, A6-A7 = high_ca_mm)
      - Slot_6: Open waste trough (liquid waste + final 8-tip discard at Z=8.37mm)
    """
    high_key = round(float(high_ca_mm), 1)
    if high_key == 8.0:
        cfg, raw_steps = read_table(xlsx_path, sheet)
    elif high_key == 7.0:
        cfg = {"xlsx": xlsx_path, "sheet": sheet, "max_change_ul": 150.0, "reservoirs": []}
        raw_steps = [dict(r) for r in STEPS_7MM]
    else:
        raise ValueError(f"Unsupported high_ca_mm={high_ca_mm!r}; expected 7.0 or 8.0")

    plan, skipped = plan_from_table(cfg, raw_steps, well_vol_ul, dead_vol_ul, max_change_ul)
    mc = float(max_change_ul if max_change_ul is not None else (cfg.get("max_change_ul") or 150.0))
    alloc = LaneAllocator(FOC48_DECK_LANES)
    n = len(plan)
    steps: List[Dict[str, Any]] = []

    steps.append({
        "action": "Pick Up Tip",
        "mode": "auto",
        "slot": "Slot_3",
        "well": "A1",
        "volume": 0.0,
        "labware": TIP_LABWARE,
        "eight_ch_symmetric": True,
        "tip_offset_rows": 0,
        "mounted_channels": "A-H",
        "label": f"[PICK 8-CH] Slot_3 Col 1 (A1-H1) | Ca2+ Curve ({high_key:g} mM High-Ca, {n} steps)",
    })

    for i, st in enumerate(plan, 1):
        v = float(st["vol_ul"])
        res_label = f"Res {st['reservoir_no']} [{st['res_conc_mm']:g} mM]"
        tag = f"[Ca Curve {i}/{n} (Step {st['step']})] {st['from_mm']:g}->{st['soll_mm']:g} mM"

        # 1. Removal: pool across Slot_4 columns up to 1000 uL/ch, dispense into Slot_6 waste trough
        pool = max(1, min(N_COLS, int(TIP_CAPACITY_UL // v)))
        for g in range(0, N_COLS, pool):
            group = list(range(g + 1, min(g + pool, N_COLS) + 1))
            for col in group:
                steps.append(_aspirate(
                    "Slot_4", f"A{col}", v, PLATE_LABWARE,
                    f"{tag} REMOVE {v:g} uL from Slot_4 Col {col} (pooled {len(group) * v:g} uL/ch)",
                    no_air_cushion=True,
                ))
            for lane, ch_vol in alloc.draw("waste", len(group) * v):
                steps.append(_dispense(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} WASTE {ch_vol:g} uL/ch -> Slot_6 Waste Trough (Cols {group[0]}-{group[-1]})",
                ))

        # 2. Addition: aspirate 6*s from Slot_5 7-col reservoir -> multi-dispense s across Slot_4 Cols 1..6
        for s in st["strokes"]:
            for lane, ch_vol in alloc.draw(st["reservoir_kind"], N_COLS * s):
                steps.append(_aspirate(
                    lane["slot"], lane["well"], ch_vol, lane["labware"],
                    f"{tag} ASPIRATE {ch_vol:g} uL/ch from Slot_5 {lane['well']} [{res_label}] -> 6x{s:g} uL",
                ))
            for col in range(1, N_COLS + 1):
                last = (col == N_COLS)
                steps.append(_dispense(
                    "Slot_4", f"A{col}", s, PLATE_LABWARE,
                    f"{tag} MULTI-DISPENSE {col}/{N_COLS} {s:g} uL -> Slot_4 Col {col}",
                    no_blowout=not last,
                ))

        # 3. Mix on the way back (Cols 6 -> 1)
        if mix_cycles > 0:
            for col in range(N_COLS, 0, -1):
                steps.append(_mix_well(
                    "Slot_4", f"A{col}", mix_cycles, mix_vol_ul,
                    f"{tag} MIX WAY BACK Col {col} [{mix_cycles}x {mix_vol_ul:g} uL]",
                ))

        # 4. Wait & FOC48 measurement (head parks at 0,0,0 automatically)
        steps.append({
            "action": "System: Incubate (Wait)",
            "mode": "auto",
            "slot": "Slot_4",
            "well": "A1",
            "volume": float(wait_sec),
            "label": f"[WAIT {i}/{n}] Incubate {wait_sec}s before FOC48 ({st['soll_mm']:g} mM Ca2+)",
        })
        steps.append({
            "action": "System: FOC48 Measurement",
            "mode": "auto",
            "slot": "Slot_4",
            "well": "",
            "volume": 0.0,
            "label": f"[FOC48 {i}/{n}] Measure EHM at {st['soll_mm']:g} mM Ca2+",
        })

    steps.append({
        "action": "Discard Tip",
        "mode": "auto",
        "slot": "Slot_6",
        "well": "A1",
        "volume": 0.0,
        "labware": WASTE_TROUGH_LABWARE,
        "eight_ch_symmetric": True,
        "mounted_channels": "A-H",
        "discard_z_override": 8.37,
        "label": "[DROP 8-CH] Eject Ca2+ Curve Tips -> Slot_6 Open Waste Trough",
    })

    if output_name is None:
        output_name = f"ca2_curve_8ch_1000ul_{int(high_key)}mM_foc48.json"

    per_plate_ml = {k: round(sum(s["vol_ul"] for s in plan if s["reservoir_kind"] == k)
                             * N_COLS * 8 / 1000.0, 2)
                    for k in ("r1", "r2", "r3")}
    waste_ml = round(sum(s["vol_ul"] for s in plan) * N_COLS * 8 / 1000.0, 2)

    return {
        "name": output_name[:-5] if output_name.endswith(".json") else output_name,
        "description": (
            f"Machine 1 (8x1000 uL) Ca2+ Curve ({high_key:g} mM high-Ca) + {wait_sec}s Wait + FOC48 "
            f"(Slots 3-6: Tips S3, EHM S4, 7-Col Res S5, Waste Trough S6)."
        ),
        "target_head": "Machine 1 - 8x1000 uL",
        "deck_setup": {
            "Slot_3": TIP_LABWARE,
            "Slot_4": PLATE_LABWARE,
            "Slot_5": RESERVOIR_7_LABWARE,
            "Slot_6": WASTE_TROUGH_LABWARE,
        },
        "metadata": {
            "assay": f"Ca2+ Curve ({high_key:g} mM) + Wait + FOC48",
            "high_ca_mm": high_key,
            "wait_sec": int(wait_sec),
            "plate_working_vol_ul": well_vol_ul,
            "plate_dead_vol_ul": dead_vol_ul,
            "max_change_ul": mc,
            "mix_cycles": mix_cycles,
            "mix_vol_ul": mix_vol_ul,
            "n_columns": N_COLS,
            "plates": ["Slot_4"],
            "reservoir_consumption_ml_per_plate": per_plate_ml,
            "waste_ml_per_plate": waste_ml,
            "steps": [
                {
                    "sheet_row": s["row"], "sheet_step": s["step"],
                    "ist_mm": s["ist_mm"], "soll_mm": s["soll_mm"],
                    "from_mm": round(s["from_mm"], 6), "achieved_mm": round(s["achieved_mm"], 6),
                    "col_L_reservoir_conc_mm": s["res_conc_mm"],
                    "reservoir": s["reservoir_no"], "medium": s["medium"],
                    "exchange_ul_per_well": s["vol_ul"], "strokes": s["strokes"],
                }
                for s in plan
            ],
            "skipped_hold_steps": [{"sheet_step": s["step"], "vol_ul": s["vol_ul"]} for s in skipped],
            "eight_ch_symmetric": True,
        },
        "steps": steps,
    }


# =============================================================================
# SAVE
# =============================================================================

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


# =============================================================================
# CLI
# =============================================================================

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate the 8ch (Machine 1, 8x1000 uL) Ca2+ CRC pipetting program "
                    "from the Excel planning table (col L = reservoir Ca conc, col N = exchange "
                    "volume per well). 1.8 -> 0.2 mM, stepwise up to 5 mM, back to 1.8 mM."
    )
    parser.add_argument("--xlsx", default=DEFAULT_XLSX, help=f"Excel table (default {DEFAULT_XLSX}).")
    parser.add_argument("--sheet", default=DEFAULT_SHEET, help=f"Sheet name (default {DEFAULT_SHEET!r}).")
    parser.add_argument("--plate2", action="store_true",
                        help="Also process the Slot_5 plate (needs enough reservoir/waste lanes).")
    parser.add_argument("--mix-cycles", type=int, default=MIX_CYCLES,
                        help=f"In-place mix cycles per column on the way back, 0 = off (default {MIX_CYCLES}).")
    parser.add_argument("--mix-vol", type=float, default=MIX_VOL_UL,
                        help=f"Mix volume per cycle in uL (default {MIX_VOL_UL:g}).")
    parser.add_argument("--max-change", type=float, default=None,
                        help="Max per-column stroke in one 6-col multi-dispense (default: Excel maxChange).")
    parser.add_argument("--well-vol", type=float, default=PLATE_WORKING_VOL_UL,
                        help=f"48-well working volume per well in uL (default {PLATE_WORKING_VOL_UL:g}).")
    parser.add_argument("--dead-vol", type=float, default=PLATE_DEAD_VOL_UL,
                        help=f"48-well dead volume per well in uL (default {PLATE_DEAD_VOL_UL:g}).")
    parser.add_argument("--foc48-layout", action="store_true",
                        help="Generate Slots 3-6 Ca2+ Curve + Wait + FOC48 protocol (Tips S3, EHM S4, Res S5, Waste S6).")
    parser.add_argument("--high-ca", type=float, default=8.0,
                        help="High-Ca reservoir concentration in mM for --foc48-layout (8.0 or 7.0, default 8.0).")
    parser.add_argument("--wait-sec", type=int, default=DEFAULT_WAIT_SEC,
                        help=f"Incubation wait seconds before each FOC48 scan (default {DEFAULT_WAIT_SEC}).")
    parser.add_argument("--output", default=None,
                        help="Output JSON filename (default: <xlsx basename>.json).")
    args = parser.parse_args()

    try:
        if args.foc48_layout:
            protocol = build_ca2_curve_foc48_protocol(
                high_ca_mm=args.high_ca, wait_sec=args.wait_sec,
                mix_cycles=args.mix_cycles, mix_vol_ul=args.mix_vol,
                well_vol_ul=args.well_vol, dead_vol_ul=args.dead_vol,
                max_change_ul=args.max_change, xlsx_path=args.xlsx,
                sheet=args.sheet, output_name=args.output,
            )
        else:
            protocol = build_protocol_dict(
                xlsx_path=args.xlsx, sheet=args.sheet, process_plate2=args.plate2,
                mix_cycles=args.mix_cycles, mix_vol_ul=args.mix_vol,
                well_vol_ul=args.well_vol, dead_vol_ul=args.dead_vol,
                max_change_ul=args.max_change, output_name=args.output,
            )
    except ValueError as e:
        parser.error(str(e))

    meta = protocol["metadata"]
    out_name = protocol["name"] + ".json"
    written = save_protocol(protocol, out_name)

    print(f"Generated 8ch Ca2+ CRC protocol from {os.path.basename(args.xlsx)} "
          f"(sheet {args.sheet!r}): {len(protocol['steps'])} steps")
    print(f"  Plates: {meta['plates']} | well {meta['plate_working_vol_ul']:g} uL working / "
          f"{meta['plate_dead_vol_ul']:g} uL dead | maxChange {meta['max_change_ul']:g} uL | "
          f"mix {meta['mix_cycles']}x{meta['mix_vol_ul']:g} uL on the way back")
    print(f"  Reservoir consumption per plate (mL): {meta['reservoir_consumption_ml_per_plate']} "
          f"| waste per plate: {meta['waste_ml_per_plate']:g} mL")
    print("  Pipetting commands (per step, per well; 6 columns multi-dispensed):")
    for s in meta["steps"]:
        print(f"    step {s['sheet_step']:>2} (row {s['sheet_row']:>2}): {s['ist_mm']:>5g} -> "
              f"{s['soll_mm']:>4g} mM (achieved {s['achieved_mm']:.4g}) | exchange "
              f"{s['exchange_ul_per_well']:>6g} uL from Reservoir {s['reservoir']} "
              f"[{s['col_L_reservoir_conc_mm']:g} mM] | strokes {s['strokes']}")
    if meta["skipped_hold_steps"]:
        print(f"  Skipped hold steps (N=0): {[h['sheet_step'] for h in meta['skipped_hold_steps']]}")
    for p in written:
        print(f"  Saved -> {p}")


if __name__ == "__main__":
    main()
