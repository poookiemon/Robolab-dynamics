#!/usr/bin/env python3
"""
Serial Dilution Protocol Generator for Biohit Robolone Pipettor (Machine 3 - 300 uL)

Deck Setup (physical deck: back row Slot_1/Slot_2 = half-SBS carriers,
front Slot_3-Slot_6 = full-SBS slots; tip racks fit ONLY in full-SBS slots 3-6):
- Slot_1: 3x Falcon rack (DMSO in A1)               [half SBS]
- Slot_2: Waste trough                                [half SBS]
- Slot_3: 96-well plate (5 compounds A1,A2,A3,A4,B1)  [full SBS]
- Slot_4: Tip rack (1000 uL tips)                     [full SBS]
- Slot_5: 96-well plate (destination, empty at start) [full SBS]
- Slot_6: (optional)                                  [full SBS]

ALL volumes and mixing parameters are defined in the CONFIGURATION block
right after the imports - edit them there, everything below reads them.

Protocol:
1. DMSO Loading: Fill destination plate with DMSO (1 tip for the whole step)
   - Per row: aspirate the DMSO required for cols 6->1 in a single aspirate
     (dmso_high + 5 x dmso_low), then dispense dmso_high to col 6 and
     dmso_low to cols 5, 4, 3, 2, 1
   - Repeat with a second aspirate for cols 12->7: dmso_high to col 12,
     dmso_low to cols 11, 10, 9, 8, 7
   - H7-H12 remain completely empty (controls: no DMSO, no drug)
   - Col 1 and col 7 are DMSO-only controls (no drug)

2. Compound Serial Dilution (5 compounds, 3 replicates each = 15 dilutions):
   - Source A1 -> target rows A, B, C (cols 1-6): A1=control, A2-A6 dilution series
   - Source A2 -> target rows D, E, F (cols 1-6): D1=control, D2-D6 dilution series
   - Source A3 -> target row G (cols 1-6) + row A (cols 7-12): G1/A7=control
   - Source A4 -> target rows B, C, D (cols 7-12): B7/C7/D7=control
   - Source B1 -> target rows E, F, G (cols 7-12): E7/F7/G7=control

   For each dilution row:
   - Control well (col 1 or col 7): DMSO only, no drug
   - Stock well (col 6 or col 12): dmso_high DMSO + drug_initial stock = 1:2 initial dilution (5 mM)
   - Serial dilution: col 6->5->4->3->2 (or 12->11->10->9->8), transfer_vol each into
     dmso_low DMSO (20:60 = 1:3 per step), mix mix_cycles x mix_volume
   - Concentrations: 5 mM -> 1.67 mM -> 556 uM -> 185 uM -> 61.7 uM

Author: Robolab Dynamics
"""

import json
import os


# =============================================================================
# CONFIGURATION - the single place where ALL volumes (uL) and mixing for every
# transfer in this protocol are defined. Edit values here only; all routines
# below (DMSO filling, drug initial transfer, serial transfers, mixing) read
# them directly from this block.
# Volumes are doubled vs the minimal scheme to reduce relative pipetting error;
# all dilution ratios are unchanged (max aspirate 230 uL < 300 uL pipettor limit).
# =============================================================================
dmso_high = 30.0      # uL DMSO dispensed to col 6 / col 12 (stock wells); + drug_initial = 1:2 initial dilution
dmso_low = 40.0       # uL DMSO dispensed to cols 1-5 / 7-11 (transfer_vol into dmso_low = 1:3 per serial step)
drug_initial = 30.0   # uL of 10 mM stock in the first transfer to col 6/12 (30 uL drug + 30 uL DMSO = 1:2 -> 5 mM)
transfer_vol = 20.0   # uL serial transfer col_start -> col_start-1 -> ... (20 uL into 40 uL dmso_low = 60 uL total = 1:3)
mix_cycles = 2        # mixing cycles after each drug dispense
mix_volume = 40.0     # uL mixing volume per cycle


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def transfer(steps, source_slot, source_well, dest_slot, dest_well, volume,
             mix_cycles=0, mix_volume=0.0):
    """Transfer volume from source to single destination (aspirate + dispense).

    mix_cycles/mix_volume: optional mixing after dispense (0 = no mixing).
    """
    steps.append({
        "action": "Aspirate Media", "mode": "auto", "slot": source_slot,
        "well": source_well, "volume": volume, "extra_z": 0.0
    })
    steps.append({
        "action": "Dispense Media", "mode": "auto", "slot": dest_slot,
        "well": dest_well, "volume": volume, "extra_z": 0.0,
        "mix_cycles": mix_cycles, "mix_volume": mix_volume
    })


def fill_dmso_group(steps, source_slot, source_well, dest_slot, row, high_cols, low_cols):
    """Fill one 6-column group of a row with DMSO using a single aspirate.

    Aspirates the total DMSO required (len(high_cols)*dmso_high + len(low_cols)*dmso_low,
    volumes from the CONFIGURATION block) from the source once, then dispenses dmso_high
    to each high column (e.g., col 6) and dmso_low to each low column (e.g., cols 5-1).
    """
    total = dmso_high * len(high_cols) + dmso_low * len(low_cols)
    steps.append({
        "action": "Aspirate Media", "mode": "auto", "slot": source_slot,
        "well": source_well, "volume": total, "extra_z": 0.0
    })
    for col in high_cols:
        steps.append({
            "action": "Dispense Media", "mode": "auto", "slot": dest_slot,
            "well": f"{row}{col}", "volume": dmso_high, "extra_z": 0.0
        })
    for col in low_cols:
        steps.append({
            "action": "Dispense Media", "mode": "auto", "slot": dest_slot,
            "well": f"{row}{col}", "volume": dmso_low, "extra_z": 0.0
        })


def serial_dilute_row(steps, source_slot, source_well, target_slot, row, col_start, col_end):
    """
    Serial dilution for one row (assumes tip already picked up).
    All volumes (drug_initial, transfer_vol, mix_cycles, mix_volume) are read directly
    from the CONFIGURATION block at the top of this file.

    col_start: column with highest concentration (stock added here, e.g., 6 or 12)
    col_end: column with lowest drug concentration (e.g., 2 or 8)
    Column before col_end (col 1 or 7) is the no-drug control - never touched.

    Serial dilution goes from col_start down to col_end:
    e.g., 6 -> 5 -> 4 -> 3 -> 2 (each step: aspirate transfer_vol, dispense to next col, mix)

    1. Transfer drug_initial to col_start: drug_initial uL stock into dmso_high uL DMSO
       = 1:2 initial dilution (10 mM stock -> 5 mM)
    2. Serial dilution: col_start -> col_start-1 -> ... -> col_end,
       transfer_vol uL into dmso_low uL DMSO = 1:3 per step
    """
    # 1. Transfer stock to col_start (highest concentration well) with mixing
    stock_well_target = f"{row}{col_start}"
    transfer(steps, source_slot, source_well, target_slot, stock_well_target, drug_initial,
             mix_cycles=mix_cycles, mix_volume=mix_volume)

    # 2. Serial dilution: col_start -> col_start-1 -> ... -> col_end
    #    Loop from col_start down to col_end+1, each iteration transfers to col-1
    for source_col in range(col_start, col_end, -1):  # 6->5->4->3, transfers to 5->4->3->2
        source_well_t = f"{row}{source_col}"
        dest_well_t = f"{row}{source_col - 1}"
        transfer(steps, target_slot, source_well_t, target_slot, dest_well_t, transfer_vol,
                 mix_cycles=mix_cycles, mix_volume=mix_volume)

    # Note: Tip is NOT discarded here - handled by caller when compound changes


def tip_well(index):
    """Tip well in the Slot_4 tip rack, column-major: A1..H1, A2..H2, ..."""
    return f"{'ABCDEFGH'[index % 8]}{index // 8 + 1}"


def build_serial_dilution_protocol():
    """Build the complete serial dilution protocol with 5 compounds x 3 replicates."""
    steps = []

    rows = "ABCDEFGH"
    # Deck layout: Slot_1/Slot_2 (back) = half-SBS carriers, Slot_3-Slot_6 (front) = full SBS.
    # Tip racks only fit full-SBS slots -> tip rack is Slot_4; plates are Slot_3 (compound)
    # and Slot_5 (destination); Slot_1 (DMSO Falcon) and Slot_2 (waste) are half-SBS.
    tip_idx = 0  # first tip = Slot_4 A1, then B1..H1, A2.. (column-major via tip_well)

    # =========================================================================
    # STEP 1: DMSO Loading (1 tip for entire step)
    # =========================================================================
    steps.append({
        "action": "Pick Up Tip", "mode": "auto", "slot": "Slot_4", "well": tip_well(tip_idx)
    })
    tip_idx += 1

    dmso_source = "A1"

    # Per row: one aspirate fills cols 6->1, a second aspirate fills cols 12->7.
    # Col 6/12 take dmso_high, the other five columns of each group take dmso_low.
    # H7-H12 stay completely empty (controls: no DMSO, no drug).
    for row in rows:
        # Left half: col 6 (dmso_high) down to col 1 (dmso_low)
        fill_dmso_group(steps, "Slot_1", dmso_source, "Slot_5", row,
                        high_cols=[6], low_cols=[5, 4, 3, 2, 1])
        if row == "H":
            continue  # H7-H12 stay empty - controls without DMSO or drug
        # Right half: col 12 (dmso_high) down to col 7 (dmso_low)
        fill_dmso_group(steps, "Slot_1", dmso_source, "Slot_5", row,
                        high_cols=[12], low_cols=[11, 10, 9, 8, 7])

    # Discard DMSO tip into the tip-drop position Slot_1 A3
    steps.append({
        "action": "Discard Tip", "mode": "auto", "slot": "Slot_1", "well": "A3"
    })

    # =========================================================================
    # STEP 2: Compound Serial Dilution (5 compounds x 3 replicates)
    # =========================================================================

    # Compound mapping: source_well -> list of (target_row, col_start, col_end)
    # col_start = highest concentration column (stock added here)
    # col_end = lowest drug concentration column
    # Column col_end-1 (col 1 or 7) is the no-drug control - never touched
    # Left section (cols 1-6): col_start=6, col_end=2 (col 1 is control)
    # Right section (cols 7-12): col_start=12, col_end=8 (col 7 is control)
    compound_map = {
        "A1": [("A", 6, 2), ("B", 6, 2), ("C", 6, 2)],      # rows A,B,C left section
        "A2": [("D", 6, 2), ("E", 6, 2), ("F", 6, 2)],      # rows D,E,F left section
        "A3": [("G", 6, 2), ("H", 6, 2), ("A", 12, 8)],     # rows G,H left, row A right
        "A4": [("B", 12, 8), ("C", 12, 8), ("D", 12, 8)],   # rows B,C,D right section
        "B1": [("E", 12, 8), ("F", 12, 8), ("G", 12, 8)],   # rows E,F,G right section
    }

    # Process each compound - one tip per compound, reused for all 3 replicate rows
    for source_well, targets in compound_map.items():
        steps.append({
            "action": "Pick Up Tip", "mode": "auto", "slot": "Slot_4", "well": tip_well(tip_idx)
        })
        tip_idx += 1
        for target_row, col_start, col_end in targets:
            serial_dilute_row(steps, "Slot_3", source_well, "Slot_5",
                              target_row, col_start, col_end)
        steps.append({
            "action": "Discard Tip", "mode": "auto", "slot": "Slot_1", "well": "A3"
        })

    # Guard: tip racks only fit full-SBS slots (3-6), never the half-SBS back slots (1-2)
    full_sbs_slots = {"Slot_3", "Slot_4", "Slot_5", "Slot_6"}
    for st in steps:
        if st["action"] == "Pick Up Tip":
            assert st.get("slot") in full_sbs_slots, \
                f"Tip rack in {st.get('slot')} - tips only allowed in full-SBS slots 3-6"

    return steps


def save_protocol(steps, output_dir=None):
    """Save the protocol JSON to the protocols/Machine 3 - 300 uL folder.

    The script itself lives in examples/, but its output goes to protocols/.
    """
    if output_dir is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        repo_root = os.path.dirname(script_dir)
        output_dir = os.path.join(repo_root, "protocols", "Machine 3 - 300 uL")
    os.makedirs(output_dir, exist_ok=True)

    output_file = os.path.join(output_dir, "1_Serial_Dilution_3x_Plate.json")
    with open(output_file, "w") as f:
        json.dump(steps, f, indent=4)
    print(f"Saved {len(steps)} steps -> {output_file}")
    return output_file


def main():
    """Main entry point."""
    print("Generating Serial Dilution Protocol (5 compounds x 3 replicates)...")
    print("=" * 60)

    steps = build_serial_dilution_protocol()
    print(f"Generated {len(steps)} protocol steps")
    print()

    save_protocol(steps)
    print()

    print("Configuration:")
    print("-" * 40)
    print(f"  dmso_high={dmso_high} uL, dmso_low={dmso_low} uL, drug_initial={drug_initial} uL, "
          f"transfer_vol={transfer_vol} uL, mix={mix_cycles}x{mix_volume} uL")
    print()
    print("Protocol Summary:")
    print("-" * 40)
    print("  DMSO loading: 1 tip, one aspirate per 6-col group per row")
    print("  Compound dilutions: 5 compounds x replicates")
    print(f"  Total tips: {sum(1 for s in steps if s['action'] == 'Pick Up Tip')} (1 DMSO + 5 compounds), dropped at Slot_1 A3")
    print(f"  Total steps: {len(steps)}")
    print()
    print("Compound Mapping:")
    print("  Source A1 -> rows A,B,C (cols 1-6)")
    print("  Source A2 -> rows D,E,F (cols 1-6)")
    print("  Source A3 -> rows G,H (cols 1-6), row A (cols 7-12)")
    print("  Source A4 -> rows B,C,D (cols 7-12)")
    print("  Source B1 -> rows E,F,G (cols 7-12)")
    print("  H7-12: completely empty (no DMSO, no drug - controls)")
    print("  Col 1 & col 7: DMSO-only controls (no drug)")
    print()
    print("Per dilution row:")
    print(f"  Control: col {1} or {7} (DMSO only)")
    print(f"  DMSO fill: col 6/12 = {dmso_high} uL, cols 5-1/11-7 = {dmso_low} uL each (single aspirate per 6-col group)")
    print(f"  Stock well: col 6 or 12 ({dmso_high} uL DMSO + {drug_initial} uL stock = 1:2 -> 5 mM)")
    print(f"  Serial dilution: {transfer_vol} uL transfers into {dmso_low} uL DMSO (1:3 per step), mix {mix_cycles}x {mix_volume} uL")
    print("  Concentrations: 5 mM -> 1.67 mM -> 556 uM -> 185 uM -> 61.7 uM")
    print()
    print("Deck Setup (back Slot_1/Slot_2 = half SBS, front Slot_3-Slot_6 = full SBS; tips only in full SBS):")
    print("  - Slot_1: 3x Falcon rack (DMSO in A1) [half SBS]")
    print("  - Slot_2: Waste trough [half SBS]")
    print("  - Slot_3: 96-well plate (compounds A1,A2,A3,A4,B1) [full SBS]")
    print("  - Slot_4: Tip rack (1000 uL tips) [full SBS]")
    print("  - Slot_5: 96-well plate (destination) [full SBS]")
    print("  - Slot_6: (optional) [full SBS]")
    print()
    print("Done!")


if __name__ == "__main__":
    main()
