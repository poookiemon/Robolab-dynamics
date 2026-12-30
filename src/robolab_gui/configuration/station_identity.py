"""Workstation identity resolution and station selection hierarchy.

Determines which physical machine profile (Machine 1, Machine 2, Machine 3)
the current computer is connected to via C:/ProgramData/Biohit/config.json.
"""

import json
import os
import re
import socket
from pathlib import Path
from typing import Optional

from robolab_gui.configuration.paths import PathService


class StationIdentityService:
    """Manages local Biohit config.json ('last_machine') and machine config resolution."""

    DEFAULT_PROFILE_ID = "machine_2_1_10ul"

    # Known workstation hostname mappings
    HOSTNAME_MAP = {
        "robolab-pc1": "machine_1_8x1000",
        "robolab-station1": "machine_1_8x1000",
        "robolab-pc2": "machine_2_1_10ul",
        "robolab-station2": "machine_2_1_10ul",
        "robolab-pc3": "machine_3_300ul",
        "robolab-station3": "machine_3_300ul",
    }

    @classmethod
    def _sanitize_id(cls, machine_id: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", str(machine_id or "").strip()).strip("._") or cls.DEFAULT_PROFILE_ID

    @classmethod
    def get_main_config_path(cls) -> Path:
        return PathService.get_biohit_config_dir() / "config.json"

    @classmethod
    def get_machine_config_path(cls, machine_id: str) -> Path:
        return PathService.get_biohit_config_dir() / f"config.{cls._sanitize_id(machine_id)}.json"

    @classmethod
    def get_candidate_paths(cls) -> list[Path]:
        """Return candidate paths where legacy .machine_id may reside."""
        candidates = [Path(os.getcwd()) / ".machine_id"]
        cwd = Path(os.getcwd())
        if cwd.name == "Biohit-Automated-Pipettor-GUI":
            candidates.append(cwd.parent / ".machine_id")
        else:
            candidates.append(cwd / "Biohit-Automated-Pipettor-GUI" / ".machine_id")
        return candidates

    @classmethod
    def get_machine_id_file_path(cls) -> Path:
        """Return the primary location of the local config.json file."""
        return cls.get_main_config_path()

    @classmethod
    def has_persisted_station_profile(cls) -> bool:
        """Return True if local config.json or a non-empty .machine_id file exists."""
        cfg_p = cls.get_main_config_path()
        if cfg_p.is_file():
            try:
                data = json.loads(cfg_p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and str(data.get("last_machine") or "").strip():
                    return True
            except Exception:
                pass
        for p in cls.get_candidate_paths():
            if p.is_file():
                try:
                    val = p.read_text(encoding="utf-8").strip()
                    if val:
                        return True
                except Exception:
                    pass
        return False

    @classmethod
    def resolve_station_profile_id(cls) -> str:
        """Resolve active station ID via config.json['last_machine'], legacy .machine_id, hostname, default."""
        cfg_p = cls.get_main_config_path()
        if cfg_p.is_file():
            try:
                data = json.loads(cfg_p.read_text(encoding="utf-8"))
                last_m = str((data or {}).get("last_machine") or "").strip()
                if last_m:
                    m_cfg_p = cls.get_machine_config_path(last_m)
                    if m_cfg_p.is_file():
                        m_data = json.loads(m_cfg_p.read_text(encoding="utf-8"))
                        pid = str((m_data or {}).get("profile_id") or "").strip()
                        if pid:
                            return pid
                    return last_m
            except Exception:
                pass

        for id_path in cls.get_candidate_paths():
            if id_path.exists():
                try:
                    val = id_path.read_text(encoding="utf-8").strip()
                    if val:
                        return val
                except Exception:
                    pass

        try:
            host = socket.gethostname().lower().strip()
            if host in cls.HOSTNAME_MAP:
                return cls.HOSTNAME_MAP[host]
        except Exception:
            pass

        return cls.DEFAULT_PROFILE_ID

    @classmethod
    def set_station_profile_id(cls, profile_id: str, persist: bool = True, machine_id: Optional[str] = None) -> None:
        """Persist chosen station profile ID to local Biohit config.json and config.<machineId>.json."""
        if not persist:
            return
        target_id = cls._sanitize_id(machine_id or profile_id)
        try:
            cfg_p = cls.get_main_config_path()
            existing_main = {}
            if cfg_p.is_file():
                existing_main = json.loads(cfg_p.read_text(encoding="utf-8"))
            if not isinstance(existing_main, dict):
                existing_main = {}
            existing_main["last_machine"] = target_id
            cfg_p.write_text(json.dumps(existing_main, indent=2), encoding="utf-8")

            m_cfg_p = cls.get_machine_config_path(target_id)
            m_data = {}
            if m_cfg_p.is_file():
                m_data = json.loads(m_cfg_p.read_text(encoding="utf-8"))
            if not isinstance(m_data, dict):
                m_data = {}
            m_data["machine_id"] = target_id
            m_data["profile_id"] = profile_id.strip()
            m_cfg_p.write_text(json.dumps(m_data, indent=2), encoding="utf-8")
        except Exception:
            pass
