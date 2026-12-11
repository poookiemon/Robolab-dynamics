#!/usr/bin/env python3
"""
Generator for 8-Channel (8x1000 uL) Ca2+ Dose-Response Protocol on CRC Cell Plates.

Builds a complete 100% hands-free 8x1000 uL step list for Ca2+ titration
across Myriamed 48-well CRC (colorectal cancer) cell plates on Machine 1.

Protocol phases (per plate):
  1. Old media removal  - 8ch aspirate 500 uL x 2 columns (pooled 1000 uL) -> Slot_6 waste lane
  2. Fresh media add    - 8ch aspirate 1000 uL from Slot_6 media lane -> multi-dispense 2x 500 uL
  3. Ca2+ dose-response - per column c (1..6): aspirate 2x ca2_vol_ul (per channel, rows A-H)
                          from the pre-diluted Ca2+ reservoir well mapped to column c, then
                          MULTI-DISPENSE ca2_vol_ul into BOTH cell plates' Col c (first dispense
                          keeps no_blowout so the rest stays in the tips) with 5x 100 uL mixing
                          -> one aspirate per column instead of one per plate (faster)

Ca2+ source modes (--ca2-source):
  reservoir (default): pre-diluted stocks in two 3-Well Reservoirs (30 mL per well) on the
      back row, prepared beforehand on Machine 3 by create_ca2_reservoir_prep_m3.py:
      Slot_1 A1..A3 = concentrations 1..3, Slot_2 A1..A3 = concentrations 4..6
      (reservoir stock = final x (fresh_vol + ca2_vol) / ca2_vol, e.g. 11x for 500+50 uL).
  plate: 96-well stock plate on Slot_1, columns A1..A6 = 6 concentrations.

Deck Layout (8x1000 uL Mode, Machine 1, reservoir mode):
  - Slot_1: 3-Well Reservoir #1 (reservoir_3_well.json) - pre-diluted Ca2+ concs 1-3 (A1-A3)
  - Slot_2: 3-Well Reservoir #2 (reservoir_3_well.json) - pre-diluted Ca2+ concs 4-6 (A1-A3)
  - Slot_3: CRC Plate 1 (myriamed_48_well.json, Cols 1..6, Rows A-H)
  - Slot_4: 1000 uL 96-Tip Rack (tip_rack_1000ul.json)
  - Slot_5: CRC Plate 2 (myriamed_48_well.json, Cols 1..6, Rows A-H) [optional]
  - Slot_6: 7-Column Reagent Reservoir (reservoir_7_column.json):
      * Lane 1 (A1): Plate 1 old-media waste
      * Lane 2 (A2): Plate 2 old-media waste
      * Lane 6 (A6): Plate 1 fresh media
      * Lane 7 (A7): Plate 2 fresh media
  (plate mode: Slot_1 = Ca2+ stock plate generic_96_well_plate.json, Slot_2 = waste trough)

Column-to-concentration map (final in-well Ca2+, mM) for both cell plates:
  Col 1 -> 0.0 mM (vehicle control)   Col 4 -> 1.0 mM
  Col 2 -> 0.2 mM                     Col 5 -> 2.0 mM
  Col 3 -> 0.5 mM                     Col 6 -> 4.0 mM

Usage:
  python examples/create_ca2_crc_8ch.py                      # reservoir mode, both plates
  python examples/create_ca2_crc_8ch.py --ca2-source plate   # 96-well stock plate on Slot_1
  python examples/create_ca2_crc_8ch.py --ca2-vol 25          # custom Ca2+ addition volume
"""

import argparse
import json
import os
from typing import Any, Dict, List, Optional, Sequence

# =============================================================================
# DEFAULT ASSAY PARAMETERS
# =============================================================================

# Final Ca2+ concentrations (mM) across plate columns 1..6.
# Matches the lab's standard calcium gradient range (0.2 mM - 4.0 mM).
DEFAULT_CA2_CONCENTRATIONS_MM: List[float] = [0.0, 0.2, 0.5, 1.0, 2.0, 4.0]

# Volume of Ca2+ stock added per well (uL). With 500 uL fresh media in the well,
# the stock plate must hold 10x the final concentration (C1*V1 = C2*V2).
DEFAULT_CA2_VOL_UL: float = 50.0

# Media change volumes (uL per well).
DEFAULT_REMOVE_VOL_UL: float = 500.0
DEFAULT_FRESH_VOL_UL: float = 500.0

# In-place mixing after Ca2+ addition.
DEFAULT_MIX_CYCLES: int = 5
DEFAULT_MIX_VOL_UL: float = 100.0

# Labware filenames (must exist in the labware directory).
TIP_LABWARE = "tip_rack_1000ul.json"
CELL_PLATE_LABWARE = "myriamed_48_well.json"
CA2_STOCK_LABWARE = "generic_96_well_plate.json"
CA2_RESERVOIR_LABWARE = "reservoir_3_well.json"
WASTE_TROUGH_LABWARE = "waste_trough.json"
DEFAULT_RESERVOIR_LABWARE = "reservoir_7_column.json"

# Default output filename.
DEFAULT_OUTPUT_NAME = "crc_8ch_1000ul_ca2_dose_response.json"

# Machine subfolder used by the protocol catalog for Machine 1 (8x1000 uL).
MACHINE_1_SUBFOLDER = "Machine 1 - 8x1000 uL"

# =============================================================================
# STEP HELPERS (8-channel symmetric step-dict schema)
# =============================================================================

def _pick_tip(tip_col: int, desc: str) -> Dict[str, Any]:
    return {
        "action": "Pick Up Tip",
        "mode": "auto",
        "slot": "Slot_4",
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
        "slot": "Slot_4",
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


def predilution_factor(fresh_vol_ul: float = DEFAULT_FRESH_VOL_UL,
                       ca2_vol_ul: float = DEFAULT_CA2_VOL_UL) -> float:
    """Dilution factor between reservoir stock and final in-well concentration.

    C_final = C_reservoir * ca2_vol / (fresh_vol + ca2_vol)
    => C_reservoir = C_final * (fresh_vol + ca2_vol) / ca2_vol   (11x for 500+50 uL)
    """
    if ca2_vol_ul <= 0:
        raise ValueError("ca2_vol_ul must be > 0")
    return (fresh_vol_ul + ca2_vol_ul) / ca2_vol_ul


def ca2_source_map(n_concs: int, mode: str = "reservoir") -> List[tuple]:
    """Map plate column c (1..n) -> (source_slot, source_well, labware).

    mode="reservoir": pre-diluted stocks in two 3-well reservoirs on the back row
        (prepared on Machine 3 by create_ca2_reservoir_prep_m3.py):
        Slot_1 A1..A3 = concs 1..3, Slot_2 A1..A3 = concs 4..6.
    mode="plate": 96-well stock plate on Slot_1, columns A1..A{n}.
    """
    if mode == "reservoir":
        if n_concs > 6:
            raise ValueError("reservoir mode supports at most 6 concentrations (2 x 3-well reservoirs)")
        return [
            ("Slot_1", f"A{c}", CA2_RESERVOIR_LABWARE) if c <= 3
            else ("Slot_2", f"A{c - 3}", CA2_RESERVOIR_LABWARE)
            for c in range(1, n_concs + 1)
        ]
    if mode == "plate":
        return [("Slot_1", f"A{c}", CA2_STOCK_LABWARE) for c in range(1, n_concs + 1)]
    raise ValueError(f"Unknown ca2 source mode: {mode!r} (expected 'reservoir' or 'plate')")


# =============================================================================
# PER-PLATE PHASE BUILDERS
# =============================================================================

def _build_media_removal(steps: List[Dict[str, Any]], plate_slot: str, plate_label: str,
                         tip_col: int, graveyard_col: int, waste_lane: int,
                         remove_vol_ul: float, reservoir_labware: str) -> None:
    """Phase 1: aspirate old media column-pairs (pooled 2x remove_vol) into waste lane."""
    steps.append(_pick_tip(tip_col, f"{plate_label} Old Media Removal"))
    for c1, c2 in [(1, 2), (3, 4), (5, 6)]:
        pooled = float(remove_vol_ul * 2)
        steps.append(_aspirate(
            plate_slot, f"A{c1}", remove_vol_ul, CELL_PLATE_LABWARE,
            f"[REMOVE 8-CH] Aspirate {remove_vol_ul:g} µL from {plate_label} Col {c1} "
            f"(1/2 to {pooled:g} µL pooled) [Rows A-H]",
            no_air_cushion=True,
        ))
        steps.append(_aspirate(
            plate_slot, f"A{c2}", remove_vol_ul, CELL_PLATE_LABWARE,
            f"[REMOVE 8-CH] Aspirate {remove_vol_ul:g} µL from {plate_label} Col {c2} "
            f"(2/2 to {pooled:g} µL pooled) [Rows A-H]",
            no_air_cushion=True,
        ))
        steps.append(_dispense(
            "Slot_6", f"A{waste_lane}", pooled, reservoir_labware,
            f"[WASTE 8-CH] Dispense {pooled:g} µL pooled to Slot_6 A{waste_lane} Waste "
            f"({plate_label} Cols {c1}&{c2})",
        ))
    steps.append(_discard_tip(graveyard_col, f"Eject {plate_label} Old Media Tips"))


def _build_fresh_media(steps: List[Dict[str, Any]], plate_slot: str, plate_label: str,
                       tip_col: int, graveyard_col: int, media_lane: int,
                       fresh_vol_ul: float, reservoir_labware: str) -> None:
    """Phase 2: aspirate 2x fresh_vol from media lane, multi-dispense to 2 columns."""
    steps.append(_pick_tip(tip_col, f"{plate_label} Fresh Media Addition"))
    multi_asp_vol = float(fresh_vol_ul * 2)
    for c1, c2 in [(1, 2), (3, 4), (5, 6)]:
        steps.append(_aspirate(
            "Slot_6", f"A{media_lane}", multi_asp_vol, reservoir_labware,
            f"[ASPIRATE 8-CH] {multi_asp_vol:g} µL from Slot_6 R{media_lane} "
            f"({plate_label} Cols {c1}&{c2})",
        ))
        steps.append(_dispense(
            plate_slot, f"A{c1}", fresh_vol_ul, CELL_PLATE_LABWARE,
            f"[DISPENSE 8-CH] {fresh_vol_ul:g} µL -> {plate_label} Col {c1} (Contact-Free)",
            no_blowout=True,
        ))
        steps.append(_dispense(
            plate_slot, f"A{c2}", fresh_vol_ul, CELL_PLATE_LABWARE,
            f"[DISPENSE 8-CH] {fresh_vol_ul:g} µL -> {plate_label} Col {c2} (Contact-Free)",
        ))
    steps.append(_discard_tip(graveyard_col, f"Eject {plate_label} Fresh Media Tips"))


def _build_ca2_addition(steps: List[Dict[str, Any]], plate_slot: str, plate_label: str,
                        tip_col: int, graveyard_col: int, ca2_vol_ul: float,
                        concentrations_mm: Sequence[float],
                        mix_cycles: int, mix_vol_ul: float,
                        source_map: Optional[List[tuple]] = None) -> None:
    """Phase 3: per-column Ca2+ transfer into cell plate with in-place mixing.

    Column c of the cell plate receives Ca2+ from source_map[c-1]
    (slot, well, labware), producing the final concentration mapped to column c.
    """
    n_concs = len(concentrations_mm)
    if source_map is None:
        source_map = ca2_source_map(n_concs, "reservoir")
    steps.append(_pick_tip(
        tip_col,
        f"{plate_label} Ca2+ Dose-Response ({ca2_vol_ul:g} µL, {n_concs} concs)",
    ))
    for c in range(1, n_concs + 1):
        conc = concentrations_mm[c - 1]
        conc_str = f"{conc:g} mM" if conc > 0 else "0 mM (vehicle)"
        src_slot, src_well, src_labware = source_map[c - 1]
        steps.append(_aspirate(
            src_slot, src_well, ca2_vol_ul, src_labware,
            f"[ASPIRATE 8-CH Ca2+] {ca2_vol_ul:g} µL from {src_slot} {src_well} "
            f"[{conc_str} final] [Rows A-H]",
        ))
        steps.append(_dispense(
            plate_slot, f"A{c}", ca2_vol_ul, CELL_PLATE_LABWARE,
            f"[Ca2+ + MIX 8-CH] {ca2_vol_ul:g} µL -> {plate_label} Col {c} "
            f"[{conc_str}] [{mix_cycles}x {mix_vol_ul:g} µL In-Place Mix]",
            mix_cycles=mix_cycles,
            mix_volume=mix_vol_ul,
        ))
    steps.append(_discard_tip(graveyard_col, f"Eject {plate_label} Ca2+ Tips"))


def _build_ca2_addition_multi(steps: List[Dict[str, Any]],
                              plates: List[tuple],
                              tip_col: int, graveyard_col: int, ca2_vol_ul: float,
                              concentrations_mm: Sequence[float],
                              mix_cycles: int, mix_vol_ul: float,
                              source_map: List[tuple]) -> None:
    """Multi-dispense Ca2+ phase: ONE aspirate of len(plates) x ca2_vol_ul per column
    feeds ALL plates (one dispense per plate -> halves the Ca2+ aspirate count).

    The first dispense of each pair keeps no_blowout=True so the remaining liquid stays
    in the tips for the next dispense (the executor preserves the air cushion across
    multi-dispense), matching the fresh-media multi-dispense pattern.
    """
    n_concs = len(concentrations_mm)
    n_plates = len(plates)
    total_asp = float(ca2_vol_ul * n_plates)
    plate_names = " + ".join(lbl for _, lbl in plates)
    steps.append(_pick_tip(
        tip_col,
        f"Ca2+ MULTI-DISPENSE ({plate_names}, {total_asp:g} µL asp/col, {n_concs} concs)",
    ))
    for c in range(1, n_concs + 1):
        conc = concentrations_mm[c - 1]
        conc_str = f"{conc:g} mM" if conc > 0 else "0 mM (vehicle)"
        src_slot, src_well, src_labware = source_map[c - 1]
        steps.append(_aspirate(
            src_slot, src_well, total_asp, src_labware,
            f"[ASPIRATE 8-CH Ca2+ MULTI] {total_asp:g} µL from {src_slot} {src_well} "
            f"[{conc_str} final] -> {n_plates} plates x {ca2_vol_ul:g} µL",
        ))
        for i, (plate_slot, plate_label) in enumerate(plates):
            last = (i == n_plates - 1)
            steps.append(_dispense(
                plate_slot, f"A{c}", ca2_vol_ul, CELL_PLATE_LABWARE,
                f"[Ca2+ MULTI-DISPENSE {i + 1}/{n_plates} + MIX 8-CH] {ca2_vol_ul:g} µL -> "
                f"{plate_label} Col {c} [{conc_str}] [{mix_cycles}x {mix_vol_ul:g} µL In-Place Mix]",
                no_blowout=not last,
                mix_cycles=mix_cycles,
                mix_volume=mix_vol_ul,
            ))
    steps.append(_discard_tip(graveyard_col, "Eject Ca2+ Multi-Dispense Tips"))

# =============================================================================
# MAIN PROTOCOL BUILDER
# =============================================================================

def create_ca2_crc_8ch_steps(
    ca2_concentrations_mm: Optional[Sequence[float]] = None,
    ca2_vol_ul: float = DEFAULT_CA2_VOL_UL,
    remove_vol_ul: float = DEFAULT_REMOVE_VOL_UL,
    fresh_vol_ul: float = DEFAULT_FRESH_VOL_UL,
    include_media_change: bool = True,
    process_plate1: bool = True,
    process_plate2: bool = True,
    mix_cycles: int = DEFAULT_MIX_CYCLES,
    mix_vol_ul: float = DEFAULT_MIX_VOL_UL,
    reservoir_labware: str = DEFAULT_RESERVOIR_LABWARE,
    ca2_source_mode: str = "reservoir",
    multi_dispense: bool = True,
) -> List[Dict[str, Any]]:
    """Build the full 8-channel Ca2+ dose-response step list for CRC cell plates.

    :param ca2_concentrations_mm: Final Ca2+ concentrations (mM) for columns 1..N
                                  (default: 0.0, 0.2, 0.5, 1.0, 2.0, 4.0).
    :param ca2_vol_ul: Volume (uL) of Ca2+ stock added per well.
    :param remove_vol_ul: Old media removal volume (uL per well, pooled 2x).
    :param fresh_vol_ul: Fresh media volume (uL per well).
    :param include_media_change: If True, run media removal + fresh media phases.
    :param process_plate1: Process CRC plate on Slot_3.
    :param process_plate2: Process CRC plate on Slot_5.
    :param mix_cycles: In-place mix cycles after Ca2+ addition.
    :param mix_vol_ul: In-place mix volume (uL).
    :param reservoir_labware: Slot_6 reservoir labware JSON filename.
    :param ca2_source_mode: "reservoir" (two 3-well reservoirs on Slot_1/Slot_2,
                            pre-diluted on Machine 3) or "plate" (96-well stock plate on Slot_1).
    :param multi_dispense: If True and both plates are processed, the Ca2+ phase aspirates
                           once per column (2 x ca2_vol_ul) and multi-dispenses to BOTH
                           plates (halves Ca2+ aspirates). Falls back to per-plate phases
                           if 2 x ca2_vol_ul exceeds the 1000 uL tip or only one plate runs.
    :return: List of step dicts in the Biohit JSON protocol format.
    """
    concentrations = list(ca2_concentrations_mm) if ca2_concentrations_mm else list(DEFAULT_CA2_CONCENTRATIONS_MM)
    if len(concentrations) > 6:
        raise ValueError(f"At most 6 Ca2+ concentrations supported (one per plate column), got {len(concentrations)}")
    source_map = ca2_source_map(len(concentrations), ca2_source_mode)

    # Adapt reservoir lanes for a 6-column reservoir.
    p1_waste_lane, p2_waste_lane = 1, 2
    p1_media_lane, p2_media_lane = 6, 7
    if "reservoir_6" in reservoir_labware:
        p1_media_lane, p2_media_lane = 5, 6

    steps: List[Dict[str, Any]] = []

    # Tip-rack column plan: P1 removal=1, P1 media=2, P2 removal=3, P2 media=4,
    # Ca2+=5 (multi-dispense both plates) or 5 (P1) + 6 (P2) when per-plate;
    # graveyard columns 12,11,10 (P1) and 9,8,7 (P2).
    # Multi-dispense Ca2+ needs 2 x ca2_vol_ul <= 1000 uL (tip capacity) and both plates.
    use_multi_ca2 = (multi_dispense and process_plate1 and process_plate2
                     and 2.0 * ca2_vol_ul <= 1000.0)

    if process_plate1:
        plate_slot, plate_label = "Slot_3", "Plate 1 (Slot_3)"
        if include_media_change:
            _build_media_removal(steps, plate_slot, plate_label, 1, 12, p1_waste_lane,
                                 remove_vol_ul, reservoir_labware)
            _build_fresh_media(steps, plate_slot, plate_label, 2, 11, p1_media_lane,
                               fresh_vol_ul, reservoir_labware)
        if not use_multi_ca2:
            _build_ca2_addition(steps, plate_slot, plate_label, 5, 10, ca2_vol_ul,
                                concentrations, mix_cycles, mix_vol_ul, source_map)

    if process_plate2:
        plate_slot, plate_label = "Slot_5", "Plate 2 (Slot_5)"
        if include_media_change:
            _build_media_removal(steps, plate_slot, plate_label, 3, 9, p2_waste_lane,
                                 remove_vol_ul, reservoir_labware)
            _build_fresh_media(steps, plate_slot, plate_label, 4, 8, p2_media_lane,
                               fresh_vol_ul, reservoir_labware)
        if not use_multi_ca2:
            _build_ca2_addition(steps, plate_slot, plate_label, 6, 7, ca2_vol_ul,
                                concentrations, mix_cycles, mix_vol_ul, source_map)

    if use_multi_ca2:
        _build_ca2_addition_multi(
            steps,
            [("Slot_3", "Plate 1 (Slot_3)"), ("Slot_5", "Plate 2 (Slot_5)")],
            5, 10, ca2_vol_ul, concentrations, mix_cycles, mix_vol_ul, source_map,
        )

    return steps


def get_deck_setup(reservoir_labware: str = DEFAULT_RESERVOIR_LABWARE,
                   process_plate2: bool = True,
                   ca2_source_mode: str = "reservoir") -> Dict[str, str]:
    """Return the deck setup mapping (slot -> labware file) for the Ca2+ CRC protocol."""
    if ca2_source_mode == "reservoir":
        ca2_slots = {"Slot_1": CA2_RESERVOIR_LABWARE, "Slot_2": CA2_RESERVOIR_LABWARE}
    else:
        ca2_slots = {"Slot_1": CA2_STOCK_LABWARE, "Slot_2": WASTE_TROUGH_LABWARE}
    deck = {
        **ca2_slots,
        "Slot_3": CELL_PLATE_LABWARE,
        "Slot_4": TIP_LABWARE,
        "Slot_6": reservoir_labware,
    }
    if process_plate2:
        deck["Slot_5"] = CELL_PLATE_LABWARE
    return deck

def build_protocol_dict(
    ca2_concentrations_mm: Optional[Sequence[float]] = None,
    ca2_vol_ul: float = DEFAULT_CA2_VOL_UL,
    remove_vol_ul: float = DEFAULT_REMOVE_VOL_UL,
    fresh_vol_ul: float = DEFAULT_FRESH_VOL_UL,
    include_media_change: bool = True,
    process_plate1: bool = True,
    process_plate2: bool = True,
    mix_cycles: int = DEFAULT_MIX_CYCLES,
    mix_vol_ul: float = DEFAULT_MIX_VOL_UL,
    reservoir_labware: str = DEFAULT_RESERVOIR_LABWARE,
    output_name: str = DEFAULT_OUTPUT_NAME,
    ca2_source_mode: str = "reservoir",
    multi_dispense: bool = True,
) -> Dict[str, Any]:
    """Build the full protocol dict (name, description, deck_setup, steps)."""
    steps = create_ca2_crc_8ch_steps(
        ca2_concentrations_mm=ca2_concentrations_mm,
        ca2_vol_ul=ca2_vol_ul,
        remove_vol_ul=remove_vol_ul,
        fresh_vol_ul=fresh_vol_ul,
        include_media_change=include_media_change,
        process_plate1=process_plate1,
        process_plate2=process_plate2,
        mix_cycles=mix_cycles,
        mix_vol_ul=mix_vol_ul,
        reservoir_labware=reservoir_labware,
        ca2_source_mode=ca2_source_mode,
        multi_dispense=multi_dispense,
    )
    concentrations = list(ca2_concentrations_mm) if ca2_concentrations_mm else list(DEFAULT_CA2_CONCENTRATIONS_MM)
    factor = predilution_factor(fresh_vol_ul, ca2_vol_ul)
    return {
        "name": output_name[:-5] if output_name.endswith(".json") else output_name,
        "description": (
            f"8-Channel (8x1000 uL) Ca2+ dose-response on CRC cell plates. "
            f"Final concentrations (mM): {concentrations}, {ca2_vol_ul:g} uL per well; "
            f"source mode: {ca2_source_mode} (reservoir stocks = final x {factor:g})."
        ),
        "target_head": "Machine 1 - 8x1000 uL",
        "deck_setup": get_deck_setup(reservoir_labware, process_plate2, ca2_source_mode),
        "metadata": {
            "assay": "Ca2+ dose-response",
            "cell_line": "CRC",
            "ca2_final_concentrations_mm": concentrations,
            "ca2_reservoir_concentrations_mm": [round(c * factor, 4) for c in concentrations],
            "predilution_factor": factor,
            "ca2_vol_ul": ca2_vol_ul,
            "ca2_source_mode": ca2_source_mode,
            "multi_dispense": multi_dispense,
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
    """Write the step list JSON to all protocol directories (flat + Machine 1 subfolder).

    Returns the list of written file paths.
    """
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
        # Flat copy (legacy loader location)
        flat_p = os.path.join(out_root, output_name)
        with open(flat_p, "w") as f:
            json.dump(steps, f, indent=2)
        written.append(flat_p)
        # Machine 1 subfolder copy (catalog location)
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
        description="Generate 8-channel Ca2+ dose-response protocol for CRC cell plates (Machine 1, 8x1000 uL)."
    )
    parser.add_argument(
        "--ca2-vol", type=float, default=DEFAULT_CA2_VOL_UL,
        help=f"Ca2+ stock volume added per well in uL (default {DEFAULT_CA2_VOL_UL:g}).",
    )
    parser.add_argument(
        "--ca2-source", choices=["reservoir", "plate"], default="reservoir",
        help="Ca2+ source: 'reservoir' = two 3-well 30 mL reservoirs on Slot_1/Slot_2 "
             "(pre-diluted on Machine 3, default); 'plate' = 96-well stock plate on Slot_1.",
    )
    parser.add_argument(
        "--no-multi-dispense", action="store_true",
        help="Disable Ca2+ multi-dispense across both plates (one aspirate per column "
             "feeding both plates); use separate per-plate aspirate/dispense instead.",
    )
    parser.add_argument(
        "--concentrations", type=float, nargs="+", default=DEFAULT_CA2_CONCENTRATIONS_MM,
        help="Final Ca2+ concentrations in mM for columns 1..N (max 6). "
             f"Default: {DEFAULT_CA2_CONCENTRATIONS_MM}",
    )
    parser.add_argument(
        "--remove-vol", type=float, default=DEFAULT_REMOVE_VOL_UL,
        help=f"Old media removal volume per well in uL (default {DEFAULT_REMOVE_VOL_UL:g}).",
    )
    parser.add_argument(
        "--fresh-vol", type=float, default=DEFAULT_FRESH_VOL_UL,
        help=f"Fresh media volume per well in uL (default {DEFAULT_FRESH_VOL_UL:g}).",
    )
    parser.add_argument(
        "--no-media-change", action="store_true",
        help="Skip old-media removal and fresh-media addition (Ca2+ addition only).",
    )
    parser.add_argument(
        "--plate1-only", action="store_true",
        help="Process only the Slot_3 plate (skip Slot_5).",
    )
    parser.add_argument(
        "--mix-cycles", type=int, default=DEFAULT_MIX_CYCLES,
        help=f"In-place mix cycles after Ca2+ addition (default {DEFAULT_MIX_CYCLES}).",
    )
    parser.add_argument(
        "--mix-vol", type=float, default=DEFAULT_MIX_VOL_UL,
        help=f"In-place mix volume in uL (default {DEFAULT_MIX_VOL_UL:g}).",
    )
    parser.add_argument(
        "--reservoir", default=DEFAULT_RESERVOIR_LABWARE,
        help=f"Slot_6 reservoir labware JSON (default {DEFAULT_RESERVOIR_LABWARE}).",
    )
    parser.add_argument(
        "--output", default=DEFAULT_OUTPUT_NAME,
        help=f"Output JSON filename (default {DEFAULT_OUTPUT_NAME}).",
    )
    args = parser.parse_args()

    if len(args.concentrations) > 6:
        parser.error(f"At most 6 Ca2+ concentrations supported (one per plate column), got {len(args.concentrations)}")

    protocol = build_protocol_dict(
        ca2_concentrations_mm=args.concentrations,
        ca2_vol_ul=args.ca2_vol,
        remove_vol_ul=args.remove_vol,
        fresh_vol_ul=args.fresh_vol,
        include_media_change=not args.no_media_change,
        process_plate1=True,
        process_plate2=not args.plate1_only,
        mix_cycles=args.mix_cycles,
        mix_vol_ul=args.mix_vol,
        reservoir_labware=args.reservoir,
        output_name=args.output,
        ca2_source_mode=args.ca2_source,
        multi_dispense=not args.no_multi_dispense,
    )

    written = save_protocol(protocol, args.output)
    n = len(protocol["steps"])
    print(f"Generated Ca2+ CRC 8ch protocol: {n} steps")
    print(f"  Ca2+ source mode: {args.ca2_source}")
    print(f"  Ca2+ multi-dispense across plates: {'yes' if not args.no_multi_dispense else 'no'}")
    print(f"  Final concentrations (mM): {args.concentrations}")
    print(f"  Reservoir stocks (mM): {[round(c * protocol['metadata']['predilution_factor'], 4) for c in args.concentrations]}")
    print(f"  Ca2+ volume per well: {args.ca2_vol:g} uL")
    print(f"  Media change: {'yes' if not args.no_media_change else 'no'} | "
          f"Plates: {'Slot_3 only' if args.plate1_only else 'Slot_3 + Slot_5'}")
    for p in written:
        print(f"  Saved -> {p}")


if __name__ == "__main__":
    main()

