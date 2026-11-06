#!/usr/bin/env python3
"""
Serial Dilution Protocol Generator for Biohit Robolone Pipettor (Machine 3 - 300 uL)

This script generates a JSON protocol for performing serial dilutions across a 96-well plate
using the 300 uL single-channel pipettor. The protocol performs:

1. Pick up tip from Slot_4
2. Aspirate media from source tube (Slot_1)
3. Dispense 100 uL to initial wells (A1, B1, C1, D1, E1)
4. Aspirate from source tube again
5. Dispense 24 uL to final wells (A6, B6, C6, D6, E6)
6. Aspirate from source reservoir (Slot_3) to each well
7. Mix in the final well (2x 100 uL)
8. Serial transfer and dilution across the plate
9. Discard tip to waste

Plate Layout (Slot_5 - 96-well plate):
- Col 1: Initial seeding (100 uL each well)
- Col 6: Final well for each row with 24 uL + 22 uL source
- Columns 6->5->4->3->2->1: Serial dilution (46 uL transfers with 2x mix)

Source Labware:
- Slot_1: Tube rack with media (2mL tubes)
- Slot_3: 96-well plate with compound
- Slot_4: Tip rack (1000 uL tips)
- Slot_2: Waste trough

Author: Robolab Dynamics
"""

import json
import os
from typing import List, Dict, Any


def build_serial_dilution_protocol() -> List[Dict[str, Any]]:
    """
    Build the complete serial dilution protocol for a 96-well plate.
    
    Returns:
        List of protocol steps as dictionaries
    """
    steps: List[Dict[str, Any]] = []
    
    # Define rows to process (A-E for 5 rows, or A-H for full plate)
    rows = "ABCDE"
    
    # Protocol parameters
    initial_dispense_vol = 100.0  # uL - dispense to first 6 wells
    final_well_vol = 24.0         # uL - dispense to final well (col 6)
    compound_vol = 22.0           # uL - compound to add from reservoir
    transfer_vol = 46.0           # uL - serial transfer volume
    mix_cycles = 2
    mix_volume = 100.0
    
    # tip_cols maps to A1, B1, C1, D1, E1 in tip rack
    tip_cols = ["A1", "B1", "C1", "D1", "E1", "F1", "G1", "H1", 
                "A2", "B2", "C2", "D2", "E2", "F2", "G2", "H2",
                "A3", "B3", "C3", "D3", "E3", "F3", "G3", "H3"]
    tip_idx = 0
    
    def get_next_tip() -> str:
        nonlocal tip_idx
        tip = tip_cols[tip_idx]
        tip_idx += 1
        return tip
    
    # Process each row
    for row_idx, row in enumerate(rows):
        # ------------------------------------------------------------------
        # PHASE 1: Pick up tip
        # ------------------------------------------------------------------
        tip_well = get_next_tip()
        steps.append({
            "action": "Pick Up Tip",
            "mode": "auto",
            "slot": "Slot_4",
            "well": tip_well,
            "volume": 0.0,
            "extra_z": 0.0,
            "labware": "tip_rack_1000ul.json"
        })
        
        # ------------------------------------------------------------------
        # PHASE 2: Aspirate media from source tube (Slot_1)
        # ------------------------------------------------------------------
        steps.append({
            "action": "Aspirate Media",
            "mode": "auto",
            "slot": "Slot_1",
            "well": "A1",
            "volume": 200.0,
            "extra_z": 0.0,
            "labware": "tube_rack_2x6_2ml.json"
        })
        
        # ------------------------------------------------------------------
        # PHASE 3: Dispense 100 uL to first 6 columns (no blowout for A1, B1, C1, D1, E1)
        # ------------------------------------------------------------------
        for col in range(1, 7):
            well = f"{row}{col}"
            no_blowout = (col <= 5)  # No blowout for first 5 wells
            steps.append({
                "action": "Dispense Media",
                "mode": "auto",
                "slot": "Slot_5",
                "well": well,
                "volume": initial_dispense_vol,
                "extra_z": 0.0,
                "no_blowout": no_blowout,
                "labware": "generic_96_well_plate.json"
            })
        
        # ------------------------------------------------------------------
        # PHASE 4: Aspirate media for final well (24 uL)
        # ------------------------------------------------------------------
        steps.append({
            "action": "Aspirate Media",
            "mode": "auto",
            "slot": "Slot_1",
            "well": "A1",
            "volume": 24.0,
            "extra_z": 0.0,
            "labware": "tube_rack_2x6_2ml.json"
        })
        
        # ------------------------------------------------------------------
        # PHASE 5: Dispense 24 uL to final well (col 6)
        # ------------------------------------------------------------------
        final_well = f"{row}6"
        steps.append({
            "action": "Dispense Media",
            "mode": "auto",
            "slot": "Slot_5",
            "well": final_well,
            "volume": final_well_vol,
            "extra_z": 0.0,
            "labware": "generic_96_well_plate.json"
        })
        
        # ------------------------------------------------------------------
        # PHASE 6: Aspirate compound from reservoir (Slot_3)
        # The compound source well changes per row:
        # Row A -> A1, Row B -> A2, Row C -> A3, Row D -> A4, Row E -> B1
        # ------------------------------------------------------------------
        compound_source_wells = ["A1", "A2", "A3", "A4", "B1"]
        source_well = compound_source_wells[row_idx]
        
        steps.append({
            "action": "Aspirate Media",
            "mode": "auto",
            "slot": "Slot_3",
            "well": source_well,
            "volume": compound_vol,
            "extra_z": 0.0,
            "labware": "generic_96_well_plate.json"
        })
        
        # ------------------------------------------------------------------
        # PHASE 7: Dispense compound to final well and mix
        # ------------------------------------------------------------------
        steps.append({
            "action": "Dispense Media",
            "mode": "auto",
            "slot": "Slot_5",
            "well": final_well,
            "volume": compound_vol,
            "extra_z": 0.0,
            "mix_cycles": mix_cycles,
            "mix_volume": mix_volume,
            "labware": "generic_96_well_plate.json"
        })
        
        # ------------------------------------------------------------------
        # PHASE 8: Serial dilution - transfer 46 uL from col 6 -> col 5 -> col 4 -> col 3 -> col 2 -> waste
        # ------------------------------------------------------------------
        current_vol = transfer_vol
        for target_col in [6, 5, 4, 3, 2]:
            source_well = f"{row}{target_col}"
            
            # Aspirate from current well
            steps.append({
                "action": "Aspirate Media",
                "mode": "auto",
                "slot": "Slot_5",
                "well": source_well,
                "volume": current_vol,
                "extra_z": 0.0,
                "labware": "generic_96_well_plate.json"
            })
            
            if target_col > 2:  # Don't discard from col 2, go to waste
                # Calculate next column (target_col - 1)
                next_col = target_col - 1
                dest_well = f"{row}{next_col}"
                
                # Dispense with mixing
                steps.append({
                    "action": "Dispense Media",
                    "mode": "auto",
                    "slot": "Slot_5",
                    "well": dest_well,
                    "volume": current_vol,
                    "extra_z": 0.0,
                    "mix_cycles": mix_cycles,
                    "mix_volume": mix_volume,
                    "labware": "generic_96_well_plate.json"
                })
            else:
                # Last transfer to waste trough
                steps.append({
                    "action": "Dispense Media",
                    "mode": "auto",
                    "slot": "Slot_2",
                    "well": "A1",
                    "volume": current_vol,
                    "extra_z": 0.0,
                    "labware": "waste_trough.json"
                })
        
        # ------------------------------------------------------------------
        # PHASE 9: Discard tip to waste trough
        # ------------------------------------------------------------------
        steps.append({
            "action": "Discard Tip",
            "mode": "auto",
            "slot": "Slot_2",
            "well": "A1",
            "volume": 0.0,
            "extra_z": 0.0,
            "labware": "waste_trough.json"
        })
    
    return steps


def save_protocol(steps: List[Dict[str, Any]], output_dir: str | None = None) -> str:
    """
    Save the protocol to a JSON file.
    
    Args:
        steps: List of protocol steps
        output_dir: Optional directory to save to. If None, saves to examples/
    
    Returns:
        Path to the saved file
    """
    if output_dir is None:
        # Get the directory where this script is located
        script_dir = os.path.dirname(os.path.abspath(__file__))
        output_dir = script_dir
    
    output_file = os.path.join(output_dir, "1_Serial_Dilution_Plate.json")
    
    with open(output_file, "w") as f:
        json.dump(steps, f, indent=4)
    
    print(f"Saved {len(steps)} steps -> {output_file}")
    return output_file


def main():
    """Main entry point."""
    print("Generating Serial Dilution Protocol...")
    print("=" * 60)
    
    # Build the protocol
    steps = build_serial_dilution_protocol()
    
    print(f"Generated {len(steps)} protocol steps")
    print()
    
    # Save to examples directory (return value not used, but kept for API consistency)
    save_protocol(steps)
    
    # Also save to the protocols/Machine 3 - 300 uL folder for consistency
    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(script_dir)
    machine3_dir = os.path.join(repo_root, "protocols", "Machine 3 - 300 uL")
    
    os.makedirs(machine3_dir, exist_ok=True)
    machine3_path = os.path.join(machine3_dir, "1_Serial_Dilution_Plate.json")
    
    with open(machine3_path, "w") as f:
        json.dump(steps, f, indent=4)
    
    print(f"Also saved to: {machine3_path}")
    print()
    
    # Print summary of protocol steps
    print("Protocol Summary:")
    print("-" * 40)
    print(f"  Rows processed: {len('ABCDE')}")
    print(f"  Tip changes: {len('ABCDE')}")
    print(f"  Steps per row: ~{len(steps) // len('ABCDE')}")
    print(f"  Total steps: {len(steps)}")
    print()
    print("Plate Layout:")
    print("  - Each row starts with 100 uL in cols 1-5")
    print("  - 24 uL + 22 uL compound in col 6")
    print("  - Serial dilution: col 6 -> 5 -> 4 -> 3 -> 2 -> waste")
    print("  - 2x mixing at each dilution step (100 uL mix volume)")
    print()
    print("Done!")


if __name__ == "__main__":
    main()