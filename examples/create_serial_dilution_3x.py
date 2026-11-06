#!/usr/bin/env python3
"""
Serial Dilution Protocol Generator for Biohit Robolone Pipettor (Machine 3 - 300 uL)

Deck Setup:
- Slot_1: 3x Falcon rack (DMSO in A1)
- Slot_2: Tip rack (1000 uL tips)
- Slot_3: 96-well plate (5 compounds: A1, A2, A3, A4, B1 - 10 mM stock each)
- Slot_4: 96-well plate (serial dilution destination - empty at start)
- Slot_5: (optional)
- Slot_6: Waste trough

Protocol:
1. DMSO Loading: Fill destination plate with DMSO
   - 135 uL to columns 6 and 12 (rows A-H except H12) - stock addition wells
   - 100 uL to columns 1-5, 7-11 (exclude H7-H11) using transfer_1_to_2
   - H7-H12 remain completely empty (controls: no DMSO, no drug)
   - Col 1 and col 7 are DMSO-only controls (no drug)
   
2. Compound Serial Dilution (5 compounds, 3 replicates each = 15 dilutions):
   - Source A1 -> target rows A, B, C (cols 1-6): A1=control, A2-A6 dilution series
   - Source A2 -> target rows D, E, F (cols 1-6): D1=control, D2-D6 dilution series
   - Source A3 -> target row G (cols 1-6) + row A (cols 7-12): G1/A7=control
   - Source A4 -> target rows B, C, D (cols 7-12): B7/C7/D7=control
   - Source B1 -> target rows E, F, G (cols 7-12): E7/F7/G7=control
   - Row H remains empty

   For each dilution row:
   - Control well (col 1 or col 7): DMSO only, no drug
   - Stock well (col 6 or col 12): 135 uL DMSO + 1.35 uL stock = 100 uM
   - Serial dilution: col 6->5->4->3->2 (or 12->11->10->9->8), 50 uL each, mix 2x
   - Concentrations: 330 uM -> 100 uM -> 33 uM -> 10 uM -> 3.3 uM

Author: Robolab Dynamics
"""

import json
import os
from typing import List, Dict, Any


# =============================================================================
# HELPER FUNCTIONS
# =============================================================================

def transfer(steps, source_slot, source_well, dest_slot, dest_well, volume,
             extra_z=0.0, mix_cycles=0, mix_volume=0.0):
    """Transfer volume from source to single destination (aspirate + dispense).
    
    mix_cycles/mix_volume: optional mixing after dispense (0 = no mixing).
    """
    steps.append({
        "action": "Aspirate Media", "mode": "auto", "slot": source_slot,
        "well": source_well, "volume": volume, "extra_z": extra_z
    })
    steps.append({
        "action": "Dispense Media", "mode": "auto", "slot": dest_slot,
        "well": dest_well, "volume": volume, "extra_z": extra_z,
        "mix_cycles": mix_cycles, "mix_volume": mix_volume
    })


def transfer_1_to_2(steps, source_slot, source_well, dest_slot, dest_well1, dest_well2, extra_z=0.0):
    """Transfer 200 uL from source, dispense 100 uL to each of two target wells."""
    steps.append({
        "action": "Aspirate Media", "mode": "auto", "slot": source_slot,
        "well": source_well, "volume": 200.0, "extra_z": extra_z
    })
    steps.append({
        "action": "Dispense Media", "mode": "auto", "slot": dest_slot,
        "well": dest_well1, "volume": 100.0, "extra_z": extra_z
    })
    steps.append({
        "action": "Dispense Media", "mode": "auto", "slot": dest_slot,
        "well": dest_well2, "volume": 100.0, "extra_z": extra_z
    })


def serial_dilute_row(steps, source_slot, source_well, target_slot, row, col_start, col_end,
                      stock_vol=5.0, transfer_vol=50.0, mix_cycles=2, mix_volume=100.0):
    """
    Serial dilution for one row (assumes tip already picked up).
    
    col_start: column with highest concentration (stock added here, e.g., 6 or 12)
    col_end: column with lowest drug concentration (e.g., 2 or 8)
    Column before col_end (col 1 or 7) is the no-drug control - never touched.
    
    Serial dilution goes from col_start down to col_end:
    e.g., 6 -> 5 -> 4 -> 3 -> 2 (each step: aspirate transfer_vol, dispense to next col, mix)
    
    1. Transfer stock_vol to col_start (highest concentration)
    2. Serial dilution: col_start -> col_start-1 -> ... -> col_end
    """
    # 1. Transfer stock to col_start (highest concentration well) with mixing
    stock_well_target = f"{row}{col_start}"
    transfer(steps, source_slot, source_well, target_slot, stock_well_target, stock_vol,
             mix_cycles=mix_cycles, mix_volume=mix_volume)
    
    # 3. Serial dilution: col_start -> col_start-1 -> ... -> col_end
    #    Loop from col_start down to col_end+1, each iteration transfers to col-1
    for source_col in range(col_start, col_end, -1):  # 6->5->4->3, transfers to 5->4->3->2
        source_well_t = f"{row}{source_col}"
        dest_well_t = f"{row}{source_col - 1}"
        transfer(steps, target_slot, source_well_t, target_slot, dest_well_t, transfer_vol,
                 mix_cycles=mix_cycles, mix_volume=mix_volume)

    # Note: Tip is NOT discarded here - handled by caller when compound changes


def build_serial_dilution_protocol():
    """Build the complete serial dilution protocol with 5 compounds x 3 replicates."""
    steps = []
    
    # Protocol parameters
    dmso_vol_high = 145.0   # uL for columns 6 and 12 (stock addition wells) - 145 uL DMSO + 5 uL stock = 330 uM
    dmso_vol_low = 100.0    # uL for other columns
    stock_vol = 5.0         # uL of 10 mM stock added to col 6/12 (1:30 dilution -> 330 uM)
    
    rows = "ABCDEFGH"
    
    # =========================================================================
    # STEP 1: DMSO Loading (1 tip for entire step)
    # =========================================================================
    steps.append({
        "action": "Pick Up Tip", "mode": "auto"
    })
    
    dmso_source = "A1"
    
    # 135 uL to columns 6 and 12 (rows A-G only, exclude H7-12 which stays empty)
    for row in rows:
        for col in [6, 12]:
            if row == "H" and col == 12:
                continue  # H12 stays empty - control without DMSO or drug
            well = f"{row}{col}"
            transfer(steps, "Slot_1", dmso_source, "Slot_4", well, dmso_vol_high)
    
    # 100 uL to columns 1-5, 7-11 (exclude H7-H11 - these stay empty as controls)
    # H1-H6 still get DMSO (part of A3 dilution row H in section 1)
    row_pairs = [("A", "B"), ("C", "D"), ("E", "F"), ("G", "H")]
    for col in [1, 2, 3, 4, 5, 7, 8, 9, 10, 11]:
        for row1, row2 in row_pairs:
            # Skip H7-H11 (controls without DMSO or drug)
            if col >= 7 and row2 == "H":
                continue
            well1 = f"{row1}{col}"
            well2 = f"{row2}{col}"
            # For row H in cols 1-6, use single transfer since no pair
            if col <= 6 and row2 == "H":
                transfer(steps, "Slot_1", dmso_source, "Slot_4", well2, dmso_vol_low)
            else:
                transfer_1_to_2(steps, "Slot_1", dmso_source, "Slot_4", well1, well2)
    
    # Discard DMSO tip
    steps.append({
        "action": "Discard Tip", "mode": "auto"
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
            "action": "Pick Up Tip", "mode": "auto"
        })
        for target_row, col_start, col_end in targets:
            serial_dilute_row(steps, "Slot_3", source_well, "Slot_4",
                              target_row, col_start, col_end,
                              stock_vol=5.0, transfer_vol=50.0,
                              mix_cycles=2, mix_volume=100.0)
        steps.append({
            "action": "Discard Tip", "mode": "auto"
        })
    
    return steps


def save_protocol(steps, output_dir=None):
    """Save the protocol to a JSON file."""
    if output_dir is None:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        output_dir = script_dir
    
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
    
    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(script_dir)
    machine3_dir = os.path.join(repo_root, "protocols", "Machine 3 - 300 uL")
    os.makedirs(machine3_dir, exist_ok=True)
    machine3_path = os.path.join(machine3_dir, "1_Serial_Dilution_3x_Plate.json")
    
    with open(machine3_path, "w") as f:
        json.dump(steps, f, indent=4)
    print(f"Also saved to: {machine3_path}")
    print()
    
    stock_vol = 5.0  # 5 uL of 10 mM stock into 145 uL DMSO = 330 uM
    
    print("Protocol Summary:")
    print("-" * 40)
    print(f"  DMSO loading: 1 tip")
    print(f"  Compound dilutions: 5 compounds x replicates")
    print(f"  Total tips: 1 + 14 = 15")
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
    print(f"  Stock well: col 6 or 12 (145 uL DMSO + {stock_vol:.2f} uL stock = 100 uM)")
    print(f"  Serial dilution: 50 uL transfers, mix 2x 100 uL")
    print(f"  Concentrations: 330 -> 100 -> 33 -> 10 -> 3.3 uM")
    print()
    print("Deck Setup:")
    print("  - Slot_1: 3x Falcon rack (DMSO in A1)")
    print("  - Slot_2: Tip rack (1000 uL tips)")
    print("  - Slot_3: 96-well plate (compounds A1,A2,A3,A4,B1)")
    print("  - Slot_4: 96-well plate (destination)")
    print("  - Slot_5: (optional)")
    print("  - Slot_6: Waste trough")
    print()
    print("Done!")


if __name__ == "__main__":
    main()