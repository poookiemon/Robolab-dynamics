#!/usr/bin/env python3
"""
Ca2+ Reservoir Pre-Dilution Prep on Machine 3 (300 uL single-channel).

Step 1 of the two-machine Ca2+ response-curve workflow:
  Machine 3 (this script) pre-dilutes a 1 M Ca2+ stock (50 mL Falcon tube) into a set of
  30 mL wells of 3-Well Reservoirs - one pre-diluted concentration per well.
  Machine 1 (examples/create_ca2_crc_8ch.py --ca2-source reservoir) later aspirates these
  reservoir wells with the 8x1000 uL head to dose the 48-well Myriamed cell plates.

Deck Layout (Machine 3 - 300 uL):
  - Slot_1: 3-Well Reservoir #1 (reservoir_3_well.json) -> DESTINATION wells A1..A3 = concs 1..3
  - Slot_2: 3-Well Reservoir #2 (reservoir_3_well.json) -> DESTINATION wells A1..A3 = concs 4..6
  - Slot_3: 3x 50 mL Falcon rack (tube_rack_3x50ml.json):
      * A1 = 1 M Ca2+ stock, A2 + A3 = diluent (e.g. water/PBS)
  - Slot_4: 1000 uL tip rack (tip_rack_1000ul.json)
  - Slot_5: 3-Well Reservoir #3 (reservoir_3_well.json) -> diluent buffer wells A1..A3
  - Slot_6: Waste trough (waste_trough.json)

Per destination well i (one fresh tip per well):
  1. Pick tip (Slot_4, column-major)
  2. Add stock: V_stock = fill_ul * predil_mm[i] / stock_conc_mm, in <= max_stroke_ul strokes
     from Slot_3 A1 -> dispense into the destination well
  3. Add diluent: fill_ul - V_stock, in <= max_stroke_ul strokes, drawn sequentially from
     the diluent sources (Slot_3 A2, A3, then Slot_5 A1..A3) -> dispense into destination well
  4. Optional light mix (mix_cycles x mix_volume; default off - the ~100 fill strokes
     already agitate the well, and the 8ch aspirate on Machine 1 mixes further)
  5. Discard tip -> Slot_6 A1 (waste trough)

Concentration math (shared with create_ca2_crc_8ch.py):
  final in-well Ca2+ on the 48-well plate: C_final = C_reservoir * ca2_add_vol / (media_vol + ca2_add_vol)
  => reservoir stock:              C_reservoir = C_final * (media_vol + ca2_add_vol) / ca2_add_vol
  Defaults: media 500 uL + 50 uL per well => factor 11x
            final [0, 0.2, 0.5, 1, 2, 4] mM -> reservoir [0, 2.2, 5.5, 11, 22, 44] mM
  30 mL per reservoir well at 44 mM needs 1320 uL of 1 M stock (50 mL tube is plenty);
  total diluent for 6 x 30 mL wells ~ 177.5 mL (2 x 50 mL Falcons + 3 x 30 mL buffer wells).

Usage:
  python examples/create_ca2_reservoir_prep_m3.py                          # defaults
  python examples/create_ca2_reservoir_prep_m3.py --final-concs 0 1 3 10   # custom curve
  python examples/create_ca2_reservoir_prep_m3.py --lane-fill-ml 20         # smaller fills
"""

import argparse
import json
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

# =============================================================================
# CONFIGURATION - all volumes/counts for this prep are defined here
# =============================================================================

STOCK_CONC_MM: float = 1000.0                      # 1 M Ca2+ stock in the 50 mL Falcon
FINAL_CONCS_MM: List[float] = [0.0, 0.2, 0.5, 1.0, 2.0, 4.0]  # final in-well curve (plate cols 1..6)
MEDIA_VOL_UL: float = 500.0                        # fresh media per cell well (Machine 1)
CA2_ADD_VOL_UL: float = 50.0                       # pre-diluted stock added per cell well (Machine 1)
LANE_FILL_ML: float = 30.0                         # fill volume per reservoir well (max 40 mL)
MAX_STROKE_UL: float = 300.0                       # Machine 3 pipette limit per aspirate/dispense
MIX_CYCLES: int = 0                                # optional post-fill mix cycles (0 = off)
MIX_VOLUME_UL: float = 250.0                       # mix volume per cycle

# Labware filenames (must exist in the labware directory).
RESERVOIR_LABWARE = "reservoir_3_well.json"        # 3 wells x up to 40 mL (A1..A3)
TUBE_RACK_LABWARE = "tube_rack_3x50ml.json"        # 3 x 50 mL Falcons (A1..A3)
TIP_LABWARE = "tip_rack_1000ul.json"
WASTE_LABWARE = "waste_trough.json"

# Deck layout: (slot, well, labware, usable_ml) for sources; (slot, labware) for destinations.
STOCK_SOURCE: Tuple[str, str, str, float] = ("Slot_3", "A1", TUBE_RACK_LABWARE, 45.0)   # 1 M Ca2+ Falcon
DILUENT_SOURCES: List[Tuple[str, str, str, float]] = [                                  # diluent (water/PBS)
    ("Slot_3", "A2", TUBE_RACK_LABWARE, 45.0),
    ("Slot_3", "A3", TUBE_RACK_LABWARE, 45.0),
    ("Slot_5", "A1", RESERVOIR_LABWARE, 30.0),
    ("Slot_5", "A2", RESERVOIR_LABWARE, 30.0),
    ("Slot_5", "A3", RESERVOIR_LABWARE, 30.0),
]
DEST_RESERVOIRS: List[Tuple[str, str]] = [         # destination 3-well reservoirs (wells A1..A3 each)
    ("Slot_1", RESERVOIR_LABWARE),
    ("Slot_2", RESERVOIR_LABWARE),
]
TIP_RACK_SLOT = "Slot_4"
WASTE_SLOT, WASTE_WELL = "Slot_6", "A1"

RESERVOIR_MAX_ML = 40.0                            # reservoir_3_well max_volume_ul = 40000

DEFAULT_OUTPUT_NAME = "ca2_reservoir_prep_300ul.json"
MACHINE_3_SUBFOLDER = "Machine 3 - 300 uL"

# =============================================================================
# PLANNING HELPERS
# =============================================================================

def predilution_factor(media_vol_ul: float = MEDIA_VOL_UL,
                       ca2_add_vol_ul: float = CA2_ADD_VOL_UL) -> float:
    """Reservoir stock = final x (media_vol + ca2_add_vol) / ca2_add_vol (11x for 500+50 uL).

    Kept identical to examples/create_ca2_crc_8ch.py so both machines agree.
    """
    if ca2_add_vol_ul <= 0:
        raise ValueError("ca2_add_vol_ul must be > 0")
    return (media_vol_ul + ca2_add_vol_ul) / ca2_add_vol_ul


def split_strokes(total_ul: float, max_stroke_ul: float = MAX_STROKE_UL) -> List[float]:
    """Split a total volume into strokes of at most max_stroke_ul."""
    if total_ul <= 0:
        return []
    strokes: List[float] = []
    remaining = float(total_ul)
    while remaining > 1e-9:
        s = min(max_stroke_ul, remaining)
        strokes.append(round(s, 3))
        remaining -= s
    return strokes


def allocate_diluent(total_ul: float,
                     sources: Sequence[Tuple[str, str, str, float]],
                     remaining_ul: Optional[List[float]] = None
                     ) -> Tuple[List[Tuple[str, str, str, float]], List[float]]:
    """Allocate a diluent volume across source wells in order, respecting usable capacities.

    remaining_ul carries the remaining usable volume (uL) of each source ACROSS wells,
    so capacities are consumed globally in well order. A source boundary can split a draw.

    Returns (draws, remaining_ul) where draws is a list of (slot, well, labware, ul).
    Raises ValueError if the sources cannot supply the requested volume.
    """
    if remaining_ul is None:
        remaining_ul = [s[3] * 1000.0 for s in sources]
    draws: List[Tuple[str, str, str, float]] = []
    remaining = float(total_ul)
    for i, (slot, well, labware, usable_ml) in enumerate(sources):
        if remaining <= 1e-9:
            break
        take = min(remaining_ul[i], remaining)
        if take > 1e-9:
            draws.append((slot, well, labware, round(take, 3)))
            remaining_ul[i] -= take
            remaining -= take
    if remaining > 1e-6:
        capacity_ml = sum(s[3] for s in sources)
        raise ValueError(
            f"Diluent sources hold only {capacity_ml:g} mL usable but more is needed - "
            f"add more diluent (Slot_3 A2/A3 Falcons and/or Slot_5 reservoir wells)."
        )
    return draws, remaining_ul


def plan_wells(
    final_concs_mm: Optional[Sequence[float]] = None,
    lane_fill_ml: float = LANE_FILL_ML,
    stock_conc_mm: float = STOCK_CONC_MM,
    media_vol_ul: float = MEDIA_VOL_UL,
    ca2_add_vol_ul: float = CA2_ADD_VOL_UL,
    diluent_sources: Sequence[Tuple[str, str, str, float]] = DILUENT_SOURCES,
) -> List[Dict[str, Any]]:
    """Compute the per-well prep plan: destination, concentrations, stock/diluent volumes, draws.

    Returns one dict per destination well:
      {dest_slot, dest_well, dest_labware, final_mm, predil_mm, fill_ul, stock_ul,
       stock_strokes, diluent_ul, diluent_draws}
    """
    finals = list(final_concs_mm) if final_concs_mm else list(FINAL_CONCS_MM)
    n_dest_wells = sum(3 for _ in DEST_RESERVOIRS)  # 3 wells per 3-well reservoir
    if len(finals) > n_dest_wells:
        raise ValueError(f"At most {n_dest_wells} concentrations supported, got {len(finals)}")
    if lane_fill_ml <= 0 or lane_fill_ml > RESERVOIR_MAX_ML:
        raise ValueError(f"lane_fill_ml must be in (0, {RESERVOIR_MAX_ML}] mL, got {lane_fill_ml}")

    factor = predilution_factor(media_vol_ul, ca2_add_vol_ul)
    fill_ul = lane_fill_ml * 1000.0

    # Destination wells: reservoir 1 -> Slot_1 A1..A3, reservoir 2 -> Slot_2 A1..A3, ...
    dest_wells: List[Tuple[str, str, str]] = []
    for slot, labware in DEST_RESERVOIRS:
        for col in (1, 2, 3):
            dest_wells.append((slot, f"A{col}", labware))

    plan: List[Dict[str, Any]] = []
    remaining_cap_ul = [s[3] * 1000.0 for s in diluent_sources]  # consumed globally across wells
    for i, final_mm in enumerate(finals):
        predil_mm = final_mm * factor
        stock_ul = round(fill_ul * predil_mm / stock_conc_mm, 3)
        diluent_ul = round(fill_ul - stock_ul, 3)
        dest_slot, dest_well, dest_labware = dest_wells[i]
        draws, remaining_cap_ul = allocate_diluent(diluent_ul, diluent_sources, remaining_cap_ul)
        plan.append({
            "dest_slot": dest_slot,
            "dest_well": dest_well,
            "dest_labware": dest_labware,
            "final_mm": final_mm,
            "predil_mm": round(predil_mm, 4),
            "fill_ul": fill_ul,
            "stock_ul": stock_ul,
            "stock_strokes": split_strokes(stock_ul),
            "diluent_ul": diluent_ul,
            "diluent_draws": draws,
        })

    # Global capacity validations.
    total_stock = sum(w["stock_ul"] for w in plan)
    if total_stock > STOCK_SOURCE[3] * 1000.0:
        raise ValueError(
            f"Stock needed {total_stock / 1000.0:.2f} mL exceeds usable {STOCK_SOURCE[3]:g} mL "
            f"in {STOCK_SOURCE[0]} {STOCK_SOURCE[1]} - reduce lane fill or concentrations."
        )
    total_diluent = sum(w["diluent_ul"] for w in plan)
    total_diluent_cap = sum(s[3] for s in diluent_sources) * 1000.0
    if total_diluent > total_diluent_cap + 1e-6:
        raise ValueError(
            f"Diluent needed {total_diluent / 1000.0:.2f} mL exceeds usable "
            f"{total_diluent_cap / 1000.0:g} mL - add more diluent sources."
        )
    return plan


def tip_well(index: int) -> str:
    """Tip well in the Slot_4 rack, column-major: A1..H1, A2..H2, ..."""
    return f"{'ABCDEFGH'[index % 8]}{index // 8 + 1}"

# =============================================================================
# STEP BUILDERS (single-channel legacy step-dict schema)
# =============================================================================

def _step(action: str, slot: str, well: str, volume: float, labware: str,
          label: str, **extra: Any) -> Dict[str, Any]:
    step: Dict[str, Any] = {
        "action": action,
        "mode": "auto",
        "slot": slot,
        "well": well,
        "volume": float(volume),
        "extra_z": 0.0,
        "labware": labware,
        "label": label,
    }
    step.update(extra)
    return step


def build_prep_steps(
    final_concs_mm: Optional[Sequence[float]] = None,
    lane_fill_ml: float = LANE_FILL_ML,
    stock_conc_mm: float = STOCK_CONC_MM,
    media_vol_ul: float = MEDIA_VOL_UL,
    ca2_add_vol_ul: float = CA2_ADD_VOL_UL,
    max_stroke_ul: float = MAX_STROKE_UL,
    mix_cycles: int = MIX_CYCLES,
    mix_volume_ul: float = MIX_VOLUME_UL,
) -> List[Dict[str, Any]]:
    """Build the full Machine 3 step list for pre-diluting the Ca2+ reservoirs.

    One fresh tip per destination well: stock strokes from the 1 M Falcon, then diluent
    strokes from the diluent sources, then optional mix, then tip to waste.
    """
    plan = plan_wells(final_concs_mm=final_concs_mm, lane_fill_ml=lane_fill_ml,
                      stock_conc_mm=stock_conc_mm, media_vol_ul=media_vol_ul,
                      ca2_add_vol_ul=ca2_add_vol_ul)
    stock_slot, stock_well, stock_labware, _ = STOCK_SOURCE

    steps: List[Dict[str, Any]] = []
    for i, w in enumerate(plan):
        dest = f"{w['dest_slot']} {w['dest_well']}"
        conc_str = f"{w['predil_mm']:g} mM reservoir ({w['final_mm']:g} mM final)"
        steps.append(_step("Pick Up Tip", TIP_RACK_SLOT, tip_well(i), 0.0, TIP_LABWARE,
                           f"[PICK] Slot_4 {tip_well(i)} | prep {dest} [{conc_str}]"))

        # Stock strokes from the 1 M Falcon.
        for s in split_strokes(w["stock_ul"], max_stroke_ul):
            if s <= 0:
                continue
            steps.append(_step("Aspirate Media", stock_slot, stock_well, s, stock_labware,
                               f"[STOCK] {s:g} uL 1M Ca2+ from {stock_slot} {stock_well} -> {dest}"))
            steps.append(_step("Dispense Media", w["dest_slot"], w["dest_well"], s, w["dest_labware"],
                               f"[DISPENSE STOCK] {s:g} uL -> {dest} [{conc_str}]"))

        # Diluent strokes from the diluent sources (each draw split into <= max_stroke strokes).
        for src_slot, src_well, src_labware, draw_ul in w["diluent_draws"]:
            for s in split_strokes(draw_ul, max_stroke_ul):
                steps.append(_step("Aspirate Media", src_slot, src_well, s, src_labware,
                                   f"[DILUENT] {s:g} uL from {src_slot} {src_well} -> {dest}"))
                steps.append(_step("Dispense Media", w["dest_slot"], w["dest_well"], s, w["dest_labware"],
                                   f"[DISPENSE DILUENT] {s:g} uL -> {dest} [{conc_str}]"))

        # Optional light mix in the reservoir well.
        if mix_cycles > 0:
            steps.append(_step("Dispense Media", w["dest_slot"], w["dest_well"], mix_volume_ul,
                               w["dest_labware"],
                               f"[MIX] {mix_cycles}x {mix_volume_ul:g} uL in {dest}",
                               mix_cycles=mix_cycles, mix_volume=mix_volume_ul))

        steps.append(_step("Discard Tip", WASTE_SLOT, WASTE_WELL, 0.0, WASTE_LABWARE,
                           f"[DISCARD] tip -> {WASTE_SLOT} {WASTE_WELL} waste"))

    return steps


def get_deck_setup() -> Dict[str, str]:
    """Deck setup mapping (slot -> labware file) for the Machine 3 Ca2+ prep."""
    return {
        "Slot_1": RESERVOIR_LABWARE,      # destination reservoir #1 (concs 1-3)
        "Slot_2": RESERVOIR_LABWARE,      # destination reservoir #2 (concs 4-6)
        "Slot_3": TUBE_RACK_LABWARE,      # A1 = 1 M Ca2+ stock, A2/A3 = diluent
        "Slot_4": TIP_LABWARE,
        "Slot_5": RESERVOIR_LABWARE,      # diluent buffer (A1..A3)
        "Slot_6": WASTE_LABWARE,
    }

# =============================================================================
# SAVE / PROTOCOL DICT
# =============================================================================

def _repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def build_protocol_dict(
    final_concs_mm: Optional[Sequence[float]] = None,
    lane_fill_ml: float = LANE_FILL_ML,
    stock_conc_mm: float = STOCK_CONC_MM,
    media_vol_ul: float = MEDIA_VOL_UL,
    ca2_add_vol_ul: float = CA2_ADD_VOL_UL,
    max_stroke_ul: float = MAX_STROKE_UL,
    mix_cycles: int = MIX_CYCLES,
    mix_volume_ul: float = MIX_VOLUME_UL,
    output_name: str = DEFAULT_OUTPUT_NAME,
) -> Dict[str, Any]:
    """Build the full protocol dict (name, description, deck_setup, metadata, steps)."""
    steps = build_prep_steps(final_concs_mm=final_concs_mm, lane_fill_ml=lane_fill_ml,
                             stock_conc_mm=stock_conc_mm, media_vol_ul=media_vol_ul,
                             ca2_add_vol_ul=ca2_add_vol_ul, max_stroke_ul=max_stroke_ul,
                             mix_cycles=mix_cycles, mix_volume_ul=mix_volume_ul)
    plan = plan_wells(final_concs_mm=final_concs_mm, lane_fill_ml=lane_fill_ml,
                      stock_conc_mm=stock_conc_mm, media_vol_ul=media_vol_ul,
                      ca2_add_vol_ul=ca2_add_vol_ul)
    factor = predilution_factor(media_vol_ul, ca2_add_vol_ul)
    return {
        "name": output_name[:-5] if output_name.endswith(".json") else output_name,
        "description": (
            f"Machine 3 (300 uL 1ch) pre-dilution of 1 M Ca2+ stock into "
            f"{len(plan)} x {lane_fill_ml:g} mL 3-well reservoir wells "
            f"(reservoir concs mM: {[w['predil_mm'] for w in plan]} for final {[w['final_mm'] for w in plan]} mM)."
        ),
        "target_head": "Machine 3 - 300 uL",
        "deck_setup": get_deck_setup(),
        "metadata": {
            "assay": "Ca2+ reservoir pre-dilution (feeds Machine 1 8ch Ca2+ curve)",
            "stock_conc_mm": stock_conc_mm,
            "stock_source": f"{STOCK_SOURCE[0]} {STOCK_SOURCE[1]}",
            "predilution_factor": factor,
            "lane_fill_ml": lane_fill_ml,
            "max_stroke_ul": max_stroke_ul,
            "wells": [
                {
                    "dest": f"{w['dest_slot']} {w['dest_well']}",
                    "final_mm": w["final_mm"],
                    "reservoir_mm": w["predil_mm"],
                    "stock_ul": w["stock_ul"],
                    "diluent_ul": w["diluent_ul"],
                }
                for w in plan
            ],
        },
        "steps": steps,
    }


def save_protocol(protocol: Dict[str, Any], output_name: str = DEFAULT_OUTPUT_NAME) -> List[str]:
    """Write the step list JSON to all protocol dirs (flat + 'Machine 3 - 300 uL' subfolder)."""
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
        sub_dir = os.path.join(out_root, MACHINE_3_SUBFOLDER)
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
        description="Machine 3 (300 uL 1ch): pre-dilute 1 M Ca2+ stock (50 mL Falcon) into 30 mL "
                    "3-well reservoirs for the Machine 1 8ch Ca2+ response curve."
    )
    parser.add_argument("--final-concs", type=float, nargs="+", default=FINAL_CONCS_MM,
                        help=f"Final in-well Ca2+ concentrations (mM) for reservoirs 1..N (max 6). Default: {FINAL_CONCS_MM}")
    parser.add_argument("--lane-fill-ml", type=float, default=LANE_FILL_ML,
                        help=f"Fill volume per reservoir well in mL (max {RESERVOIR_MAX_ML:g}). Default: {LANE_FILL_ML:g}")
    parser.add_argument("--stock-conc-mm", type=float, default=STOCK_CONC_MM,
                        help=f"Ca2+ stock concentration in mM (default {STOCK_CONC_MM:g} = 1 M).")
    parser.add_argument("--media-vol", type=float, default=MEDIA_VOL_UL,
                        help=f"Fresh media per cell well on Machine 1 in uL (default {MEDIA_VOL_UL:g}).")
    parser.add_argument("--ca2-add-vol", type=float, default=CA2_ADD_VOL_UL,
                        help=f"Pre-diluted stock added per cell well on Machine 1 in uL (default {CA2_ADD_VOL_UL:g}).")
    parser.add_argument("--max-stroke", type=float, default=MAX_STROKE_UL,
                        help=f"Max volume per aspirate/dispense stroke in uL (default {MAX_STROKE_UL:g}).")
    parser.add_argument("--mix-cycles", type=int, default=MIX_CYCLES,
                        help=f"Optional post-fill mix cycles per reservoir well (default {MIX_CYCLES}).")
    parser.add_argument("--mix-vol", type=float, default=MIX_VOLUME_UL,
                        help=f"Mix volume per cycle in uL (default {MIX_VOLUME_UL:g}).")
    parser.add_argument("--output", default=DEFAULT_OUTPUT_NAME,
                        help=f"Output JSON filename (default {DEFAULT_OUTPUT_NAME}).")
    args = parser.parse_args()

    if len(args.final_concs) > 6:
        parser.error(f"At most 6 concentrations supported (2 x 3-well reservoirs), got {len(args.final_concs)}")

    try:
        protocol = build_protocol_dict(
        final_concs_mm=args.final_concs,
        lane_fill_ml=args.lane_fill_ml,
        stock_conc_mm=args.stock_conc_mm,
        media_vol_ul=args.media_vol,
        ca2_add_vol_ul=args.ca2_add_vol,
        max_stroke_ul=args.max_stroke,
        mix_cycles=args.mix_cycles,
        mix_volume_ul=args.mix_vol,
        output_name=args.output,
        )
    except ValueError as e:
        parser.error(str(e))

    written = save_protocol(protocol, args.output)
    meta = protocol["metadata"]
    n = len(protocol["steps"])
    print(f"Generated Ca2+ reservoir prep protocol (Machine 3): {n} steps")
    print(f"  Stock: {meta['stock_conc_mm']:g} mM Ca2+ from {meta['stock_source']}")
    print(f"  Predilution factor: {meta['predilution_factor']:g}x  ({args.media_vol:g} uL media + {args.ca2_add_vol:g} uL stock)")
    print(f"  Lane fill: {meta['lane_fill_ml']:g} mL per well")
    for w in meta["wells"]:
        print(f"    {w['dest']}: {w['reservoir_mm']:g} mM reservoir ({w['final_mm']:g} mM final) "
              f"= {w['stock_ul']:g} uL stock + {w['diluent_ul']:g} uL diluent")
    for p in written:
        print(f"  Saved -> {p}")


if __name__ == "__main__":
    main()

