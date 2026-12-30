#!/usr/bin/env python3
"""
Multi-Machine Profile Manager for Robolab Biohit Pipetting Platform.

Persists machine configuration locally outside the git repository
(default: ``C:\\ProgramData\\Biohit`` on Windows, or ``~/.robolab/Biohit`` on POSIX,
overridable via ``ROBOLAB_BIOHIT_CONFIG_DIR``) so calibrations survive ``git pull``:
- ``config.json``: Always loaded at startup; holds ``last_machine`` pointing to the
  active machine's setup ID.
- ``config.<machineId>.json``: Machine-specific calibrated heights, profile metadata,
  and deck workspace.
"""

from datetime import datetime
import json
import os
import re
import socket
from typing import Dict, Any, Optional

PROFILE_CONFIGS = {
    "machine_1_8x1000": {
        "display_name": "Machine 1: 8x1000 µL",
        "folder": "machine_1_8x1000",
        "head_name": "8-Channel Multi (8×1000 µL)",
        "tip_volume": 1000.0,
        "is_multichannel": True,
    },
    "machine_2_1_10ul": {
        "display_name": "Machine 2: 1-10 µL",
        "folder": "machine_2_1_10ul",
        "head_name": "8-Channel Multi (1-10 µL)",
        "tip_volume": 10.0,
        "is_multichannel": True,
    },
    "machine_3_300ul": {
        "display_name": "Machine 3: 300 µL",
        "folder": "machine_3_300ul",
        "head_name": "300 µL Single-Channel",
        "tip_volume": 300.0,
        "is_multichannel": False,
    },
}

DEFAULT_PROFILE_ID = "machine_1_8x1000"


def _find_roots():
    script_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.dirname(script_dir) if os.path.basename(script_dir) == "Biohit-Automated-Pipettor-GUI" else script_dir
    roots = [script_dir, repo_root, os.getcwd()]
    unique_roots = []
    for r in roots:
        if r not in unique_roots and os.path.isdir(r):
            unique_roots.append(r)
    return unique_roots


def _read_json_safe(path: str) -> Optional[Dict[str, Any]]:
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _write_json_safe(path: str, data: Dict[str, Any]) -> bool:
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        return True
    except Exception:
        return False


class MachineProfileManager:
    """Manages local C:/ProgramData/Biohit configs and isolated per-machine calibrations."""

    _active_hardware_machine_id: Optional[str] = None

    @classmethod
    def sanitize_machine_id(cls, machine_id: str) -> str:
        """Normalize a raw machine or serial ID into a filesystem-safe token."""
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", str(machine_id or "").strip()).strip("._")
        return cleaned or DEFAULT_PROFILE_ID

    @classmethod
    def get_local_config_dir(cls) -> str:
        """Return persistent local Biohit config directory (C:/ProgramData/Biohit on Windows)."""
        override = os.environ.get("ROBOLAB_BIOHIT_CONFIG_DIR", "").strip()
        candidates = []
        if override:
            candidates.append(override)
        elif os.name == "nt":
            prog_data = os.environ.get("ProgramData") or r"C:\ProgramData"
            candidates.append(os.path.join(prog_data, "Biohit"))
            candidates.append(r"C:\ProgramData\Biohit")
        else:
            candidates.append(os.path.join(os.path.expanduser("~"), ".robolab", "Biohit"))

        for cand in candidates:
            try:
                os.makedirs(cand, exist_ok=True)
                return cand
            except Exception:
                continue

        fallback = os.path.join(os.path.expanduser("~"), ".robolab", "Biohit")
        os.makedirs(fallback, exist_ok=True)
        return fallback

    @classmethod
    def get_main_config_path(cls) -> str:
        """Return path to ``config.json`` containing ``last_machine``."""
        return os.path.join(cls.get_local_config_dir(), "config.json")

    @classmethod
    def get_machine_config_path(cls, machine_id: str) -> str:
        """Return path to ``config.<machineId>.json``."""
        safe_id = cls.sanitize_machine_id(machine_id)
        return os.path.join(cls.get_local_config_dir(), f"config.{safe_id}.json")

    @classmethod
    def get_id_file_paths(cls):
        home_id = os.path.join(os.path.expanduser("~"), ".robolab_machine_id")
        paths = [cls.get_main_config_path(), home_id]
        for r in _find_roots():
            p = os.path.join(r, ".machine_id")
            if p not in paths:
                paths.append(p)
        return paths

    @classmethod
    def _match_profile_id(cls, value: str) -> Optional[str]:
        if not value:
            return None
        val = str(value).strip()
        if val in PROFILE_CONFIGS:
            return val
        for k in PROFILE_CONFIGS:
            if k.lower() in val.lower() or val.lower() in k.lower():
                return k
        return None

    @classmethod
    def _legacy_persisted_profile_id(cls) -> Optional[str]:
        for p in cls.get_id_file_paths():
            if os.path.basename(p) == "config.json":
                continue
            if os.path.isfile(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        matched = cls._match_profile_id(f.read().strip())
                        if matched:
                            return matched
                except Exception:
                    pass
        return None

    @classmethod
    def _hostname_fallback_profile_id(cls) -> str:
        try:
            host = socket.gethostname().lower()
            if "mach1" in host or "1000" in host:
                return "machine_1_8x1000"
            if "mach2" in host or "1-10" in host or "10ul" in host:
                return "machine_2_1_10ul"
            if "mach3" in host or "300" in host:
                return "machine_3_300ul"
        except Exception:
            pass
        return DEFAULT_PROFILE_ID

    @classmethod
    def load_main_config(cls) -> Dict[str, Any]:
        """Always read ``config.json``; bootstrap with ``last_machine`` if absent."""
        cfg_path = cls.get_main_config_path()
        data = _read_json_safe(cfg_path) or {}
        if not str(data.get("last_machine") or "").strip():
            fallback_id = cls._legacy_persisted_profile_id() or cls._hostname_fallback_profile_id()
            data["last_machine"] = cls.sanitize_machine_id(fallback_id)
        return data

    @classmethod
    def save_main_config(cls, data: Dict[str, Any]) -> str:
        """Persist ``config.json`` with ``last_machine``."""
        cfg_path = cls.get_main_config_path()
        payload = dict(data or {})
        payload["last_machine"] = cls.sanitize_machine_id(payload.get("last_machine") or DEFAULT_PROFILE_ID)
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _write_json_safe(cfg_path, payload)
        return cfg_path

    @classmethod
    def get_active_machine_id(cls) -> str:
        """Return active machine ID (live connected hardware ID or ``config.json['last_machine']``)."""
        if cls._active_hardware_machine_id:
            return cls._active_hardware_machine_id
        cfg = cls.load_main_config()
        return cls.sanitize_machine_id(cfg.get("last_machine") or DEFAULT_PROFILE_ID)

    @classmethod
    def has_persisted_profile_id(cls) -> bool:
        """Return True if local ``config.json`` or legacy ``.machine_id`` already identifies a station."""
        cfg = _read_json_safe(cls.get_main_config_path())
        if cfg and str(cfg.get("last_machine") or "").strip():
            return True
        return cls._legacy_persisted_profile_id() is not None

    @classmethod
    def get_profile_path(cls, profile_id: Optional[str] = None) -> str:
        """Return the repo default ``heights.json`` seed path for a profile ID."""
        pid = profile_id or cls.get_active_profile_id()
        folder = PROFILE_CONFIGS.get(pid, {}).get("folder", pid)
        for r in _find_roots():
            cand = os.path.join(r, "config", "machine_profiles", folder, "heights.json")
            if os.path.isfile(cand):
                return cand
            cand_gui = os.path.join(r, "Biohit-Automated-Pipettor-GUI", "config", "machine_profiles", folder, "heights.json")
            if os.path.isfile(cand_gui):
                return cand_gui
        return os.path.join(_find_roots()[0], "config", "machine_profiles", folder, "heights.json")

    @classmethod
    def _load_seed_heights(cls, profile_id: str) -> Dict[str, Any]:
        seed_path = cls.get_profile_path(profile_id)
        seed = _read_json_safe(seed_path)
        if seed:
            return seed
        cfg = PROFILE_CONFIGS.get(profile_id, {})
        return {
            "machine_id": cfg.get("display_name", profile_id),
            "pipettor_type": cfg.get("head_name", ""),
            "tip_volume_ul": cfg.get("tip_volume", 1000.0),
        }

    @classmethod
    def _build_default_machine_config(
        cls,
        machine_id: str,
        profile_id: str,
        hardware_id: Optional[str] = None,
        heights: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        pid = cls._match_profile_id(profile_id) or DEFAULT_PROFILE_ID
        meta = PROFILE_CONFIGS.get(pid, PROFILE_CONFIGS[DEFAULT_PROFILE_ID])
        base_heights = cls._load_seed_heights(pid)
        if isinstance(heights, dict):
            base_heights = dict(base_heights)
            base_heights.update(heights)
        return {
            "machine_id": cls.sanitize_machine_id(machine_id),
            "hardware_id": hardware_id,
            "profile_id": pid,
            "display_name": meta.get("display_name", pid),
            "head_name": meta.get("head_name", ""),
            "tip_volume": meta.get("tip_volume", 1000.0),
            "is_multichannel": meta.get("is_multichannel", True),
            "calibrated_heights": base_heights,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }

    @classmethod
    def load_machine_config(cls, machine_id: Optional[str] = None) -> Dict[str, Any]:
        """Load ``config.<machineId>.json``, seeding from defaults on first launch."""
        target_id = cls.sanitize_machine_id(machine_id or cls.get_active_machine_id())
        m_path = cls.get_machine_config_path(target_id)
        existing = _read_json_safe(m_path)
        if existing:
            pid = cls._match_profile_id(existing.get("profile_id") or target_id) or DEFAULT_PROFILE_ID
            seed = cls._load_seed_heights(pid)
            stored_heights = existing.get("calibrated_heights")
            if isinstance(stored_heights, dict):
                merged = dict(seed)
                merged.update(stored_heights)
                existing["calibrated_heights"] = merged
            else:
                existing["calibrated_heights"] = seed
            existing.setdefault("profile_id", pid)
            existing.setdefault("machine_id", target_id)
            return existing

        # First run for this machine ID: seed from matching profile (or repo defaults) and save locally
        guess_pid = cls._match_profile_id(target_id) or cls._legacy_persisted_profile_id() or cls._hostname_fallback_profile_id()
        created = cls._build_default_machine_config(target_id, guess_pid)
        _write_json_safe(m_path, created)
        return created

    @classmethod
    def save_machine_config(cls, machine_cfg: Dict[str, Any], machine_id: Optional[str] = None, update_last_machine: bool = True) -> str:
        """Persist ``config.<machineId>.json`` and optionally update ``config.json['last_machine']``."""
        target_id = cls.sanitize_machine_id(machine_id or (machine_cfg or {}).get("machine_id") or cls.get_active_machine_id())
        payload = dict(machine_cfg or {})
        payload["machine_id"] = target_id
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        m_path = cls.get_machine_config_path(target_id)
        _write_json_safe(m_path, payload)
        if update_last_machine:
            main_cfg = cls.load_main_config()
            main_cfg["last_machine"] = target_id
            cls.save_main_config(main_cfg)
        return m_path

    @classmethod
    def ensure_startup_configs(cls) -> Dict[str, Any]:
        """Always load ``config.json`` and corresponding ``config.<last_machine>.json`` on startup."""
        had_main = os.path.isfile(cls.get_main_config_path())
        main_cfg = cls.load_main_config()
        last_machine = cls.sanitize_machine_id(main_cfg.get("last_machine") or DEFAULT_PROFILE_ID)
        main_cfg["last_machine"] = last_machine
        if not had_main:
            cls.save_main_config(main_cfg)
        machine_cfg = cls.load_machine_config(last_machine)
        return {"config": main_cfg, "machine_config": machine_cfg}

    @classmethod
    def register_connected_machine(
        cls,
        hardware_id: str,
        current_profile_id: Optional[str] = None,
        current_heights: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Bind a hardware machine ID retrieved on connect to ``config.<machineId>.json``
        and point ``config.json['last_machine']`` to it.
        """
        safe_id = cls.sanitize_machine_id(hardware_id)
        cls._active_hardware_machine_id = safe_id
        m_path = cls.get_machine_config_path(safe_id)
        existed = os.path.isfile(m_path)

        if existed:
            m_cfg = cls.load_machine_config(safe_id)
            m_cfg["hardware_id"] = str(hardware_id)
            cls.save_machine_config(m_cfg, machine_id=safe_id, update_last_machine=True)
        else:
            pid = cls._match_profile_id(current_profile_id or safe_id) or DEFAULT_PROFILE_ID
            m_cfg = cls._build_default_machine_config(
                machine_id=safe_id,
                profile_id=pid,
                hardware_id=str(hardware_id),
                heights=current_heights,
            )
            cls.save_machine_config(m_cfg, machine_id=safe_id, update_last_machine=True)

        return {
            "machine_id": safe_id,
            "hardware_id": str(hardware_id),
            "profile_id": m_cfg.get("profile_id", DEFAULT_PROFILE_ID),
            "heights": dict(m_cfg.get("calibrated_heights") or {}),
            "deck_workspace": m_cfg.get("deck_workspace"),
            "existed": existed,
            "config_path": m_path,
        }

    @classmethod
    def get_active_profile_id(cls) -> str:
        """Load ``config.json`` -> ``last_machine`` -> ``config.<last_machine>.json`` -> ``profile_id``."""
        cfg_path = cls.get_main_config_path()
        main_cfg = _read_json_safe(cfg_path)
        if main_cfg and str(main_cfg.get("last_machine") or "").strip():
            last_m = cls.sanitize_machine_id(main_cfg["last_machine"])
            m_cfg = _read_json_safe(cls.get_machine_config_path(last_m))
            if m_cfg:
                matched = cls._match_profile_id(m_cfg.get("profile_id"))
                if matched:
                    return matched
            matched_last = cls._match_profile_id(last_m)
            if matched_last:
                return matched_last

        legacy = cls._legacy_persisted_profile_id()
        if legacy:
            return legacy
        return cls._hostname_fallback_profile_id()

    @classmethod
    def set_active_profile_id(cls, profile_id: str, machine_id: Optional[str] = None):
        """Persist active station profile to ``config.json`` and ``config.<machineId>.json``."""
        if profile_id not in PROFILE_CONFIGS:
            raise ValueError(f"Unknown machine profile ID '{profile_id}'. Valid: {list(PROFILE_CONFIGS.keys())}")

        target_machine_id = cls.sanitize_machine_id(
            machine_id or cls._active_hardware_machine_id or profile_id
        )
        m_path = cls.get_machine_config_path(target_machine_id)
        existing = _read_json_safe(m_path)
        if existing:
            meta = PROFILE_CONFIGS[profile_id]
            existing["profile_id"] = profile_id
            existing["display_name"] = meta["display_name"]
            existing["head_name"] = meta["head_name"]
            existing["tip_volume"] = meta["tip_volume"]
            existing["is_multichannel"] = meta["is_multichannel"]
            cls.save_machine_config(existing, machine_id=target_machine_id, update_last_machine=True)
        else:
            m_cfg = cls._build_default_machine_config(target_machine_id, profile_id)
            cls.save_machine_config(m_cfg, machine_id=target_machine_id, update_last_machine=True)

        # Keep legacy ~/.robolab_machine_id synced cleanly for backward compatibility
        for p in cls.get_id_file_paths():
            if os.path.basename(p) == "config.json":
                continue
            if p == os.path.join(os.path.expanduser("~"), ".robolab_machine_id") or os.path.isfile(p):
                try:
                    with open(p, "w", encoding="utf-8") as f:
                        f.write(profile_id + "\n")
                except Exception:
                    pass

    @classmethod
    def load_profile(cls, profile_id: Optional[str] = None) -> Dict[str, Any]:
        """Load calibrated heights from local ``config.<machineId>.json`` merged onto repo defaults."""
        pid = profile_id or cls.get_active_profile_id()
        seed = cls._load_seed_heights(pid)

        # Check active hardware / last_machine config first if its profile_id matches pid
        active_mid = cls.get_active_machine_id()
        for candidate_id in (active_mid, pid):
            m_cfg = _read_json_safe(cls.get_machine_config_path(candidate_id))
            if m_cfg and (cls._match_profile_id(m_cfg.get("profile_id") or candidate_id) == pid or candidate_id == pid):
                local_heights = m_cfg.get("calibrated_heights")
                if isinstance(local_heights, dict):
                    merged = dict(seed)
                    merged.update(local_heights)
                    return merged

        return seed

    @classmethod
    def save_profile(cls, profile_data: Dict[str, Any], profile_id: Optional[str] = None, machine_id: Optional[str] = None):
        """Save calibrated heights strictly into local ``config.<machineId>.json`` (never into git)."""
        pid = profile_id or cls.get_active_profile_id()
        meta = PROFILE_CONFIGS.get(pid, PROFILE_CONFIGS[DEFAULT_PROFILE_ID])
        heights_copy = dict(profile_data or {})

        target_ids = []
        if machine_id:
            target_ids.append(cls.sanitize_machine_id(machine_id))
        else:
            # Preserve active hardware / last_machine config when it belongs to this profile_id
            for cand_id in (cls._active_hardware_machine_id, cls.get_active_machine_id()):
                if not cand_id:
                    continue
                cand_cfg = _read_json_safe(cls.get_machine_config_path(cand_id))
                if cand_cfg and cls._match_profile_id(cand_cfg.get("profile_id")) == pid:
                    if cand_id not in target_ids:
                        target_ids.append(cand_id)
                elif cand_id == cls._active_hardware_machine_id and not cand_cfg:
                    if cand_id not in target_ids:
                        target_ids.append(cand_id)
            pid_safe = cls.sanitize_machine_id(pid)
            if pid_safe not in target_ids:
                target_ids.append(pid_safe)

        for idx, tid in enumerate(dict.fromkeys(target_ids)):
            m_path = cls.get_machine_config_path(tid)
            existing = _read_json_safe(m_path) or cls._build_default_machine_config(tid, pid)
            existing["profile_id"] = pid
            existing["display_name"] = meta["display_name"]
            existing["head_name"] = meta["head_name"]
            existing["tip_volume"] = meta["tip_volume"]
            existing["is_multichannel"] = meta["is_multichannel"]
            existing["calibrated_heights"] = dict(heights_copy)
            cls.save_machine_config(existing, machine_id=tid, update_last_machine=(idx == 0))

    @classmethod
    def get_foc48_xml(cls, protocol_key: Optional[str] = None, default: str = "myrPlate.xml") -> str:
        """Return remembered FOC48 XML filename/path from C:/ProgramData/Biohit/config.json."""
        cfg = cls.load_main_config()
        if protocol_key:
            by_proto = cfg.get("foc48_xml_by_protocol")
            if isinstance(by_proto, dict):
                val = str(by_proto.get(protocol_key) or "").strip()
                if val:
                    return val
        val = str(cfg.get("foc48_xml") or "").strip()
        return val or default

    @classmethod
    def set_foc48_xml(cls, xml_choice: str, protocol_key: Optional[str] = None) -> str:
        """Remember FOC48 XML choice locally in C:/ProgramData/Biohit/config.json (globally and per protocol)."""
        cleaned = str(xml_choice or "").strip() or "myrPlate.xml"
        cfg = cls.load_main_config()
        cfg["foc48_xml"] = cleaned
        if protocol_key:
            by_proto = cfg.get("foc48_xml_by_protocol")
            if not isinstance(by_proto, dict):
                by_proto = {}
            by_proto[str(protocol_key)] = cleaned
            cfg["foc48_xml_by_protocol"] = by_proto
        cls.save_main_config(cfg)
        return cleaned

    @classmethod
    def get_kinematic_speeds(cls, default_xy: int = 35, default_z: int = 100):
        """Return saved (xy_speed_pct, z_speed_pct) from C:/ProgramData/Biohit/config.json."""
        cfg = cls.load_main_config()
        try:
            xy = int(round(float(cfg.get("xy_speed_pct", default_xy))))
        except Exception:
            xy = int(default_xy)
        try:
            z = int(round(float(cfg.get("z_speed_pct", default_z))))
        except Exception:
            z = int(default_z)
        return max(1, min(100, xy)), max(1, min(100, z))

    @classmethod
    def set_kinematic_speeds(cls, xy_speed: Optional[int] = None, z_speed: Optional[int] = None):
        """Persist (xy_speed_pct, z_speed_pct) locally in C:/ProgramData/Biohit/config.json."""
        cfg = cls.load_main_config()
        if xy_speed is not None:
            cfg["xy_speed_pct"] = max(1, min(100, int(round(float(xy_speed)))))
        if z_speed is not None:
            cfg["z_speed_pct"] = max(1, min(100, int(round(float(z_speed)))))
        cls.save_main_config(cfg)

    @classmethod
    def get_display_name(cls, profile_id: Optional[str] = None) -> str:
        pid = profile_id or cls.get_active_profile_id()
        return PROFILE_CONFIGS.get(pid, {}).get("display_name", pid)
