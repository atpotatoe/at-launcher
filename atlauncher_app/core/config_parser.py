"""Structured BepInEx .cfg parser/serializer and profile config file scanner."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

EDITABLE_EXTENSIONS = {".cfg", ".ini", ".json", ".toml", ".xml", ".txt", ".yaml", ".yml"}


@dataclass
class ConfigEntry:
    section: str
    key: str
    value: str
    description: str = ""
    setting_type: str = ""
    default_value: str = ""
    acceptable_values: list[str] = field(default_factory=list)
    value_range: Optional[tuple[str, str]] = None
    line_index: int = -1

    def to_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "key": self.key,
            "value": self.value,
            "description": self.description,
            "setting_type": self.setting_type,
            "default_value": self.default_value,
            "acceptable_values": list(self.acceptable_values),
            "value_range": list(self.value_range) if self.value_range else None,
            "line_index": self.line_index,
        }


@dataclass
class ParsedBepInExCfg:
    path: Path
    lines: list[str]
    sections: list[str]
    entries: list[ConfigEntry]


def list_config_files(profile_dir: Path) -> list[Path]:
    cfg_root = profile_dir / "BepInEx" / "config"
    if not cfg_root.is_dir():
        return []
    found: list[Path] = []
    for p in cfg_root.rglob("*"):
        if p.is_file() and p.suffix.lower() in EDITABLE_EXTENSIONS:
            found.append(p)
    found.sort(key=lambda x: x.relative_to(cfg_root).as_posix().lower())
    return found


def parse_bepinex_cfg(path: Path) -> ParsedBepInExCfg:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    sections: list[str] = []
    entries: list[ConfigEntry] = []

    current_section = ""
    desc_lines: list[str] = []
    setting_type = ""
    default_val = ""
    acceptable: list[str] = []
    val_range: Optional[tuple[str, str]] = None

    for idx, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            desc_lines.clear()
            setting_type = ""
            default_val = ""
            acceptable = []
            val_range = None
            continue

        if stripped.startswith("[") and stripped.endswith("]"):
            current_section = stripped[1:-1].strip()
            if current_section and current_section not in sections:
                sections.append(current_section)
            desc_lines.clear()
            setting_type = ""
            default_val = ""
            acceptable = []
            val_range = None
            continue

        if stripped.startswith("##"):
            desc_lines.append(stripped.lstrip("#").strip())
            continue

        if stripped.startswith("#"):
            meta = stripped.lstrip("#").strip()
            low = meta.lower()
            if low.startswith("setting type:"):
                setting_type = meta.split(":", 1)[1].strip()
            elif low.startswith("default value:"):
                default_val = meta.split(":", 1)[1].strip()
            elif low.startswith("acceptable values:"):
                raw_vals = meta.split(":", 1)[1].strip()
                acceptable = [v.strip() for v in raw_vals.split(",") if v.strip()]
            elif low.startswith("acceptable value range:"):
                raw_rng = meta.split(":", 1)[1].strip()
                if "from" in raw_rng.lower() and "to" in raw_rng.lower():
                    parts = raw_rng.lower().replace("from", "").split("to")
                    if len(parts) == 2:
                        val_range = (parts[0].strip(), parts[1].strip())
            elif not desc_lines:
                desc_lines.append(meta)
            continue

        if "=" in line:
            k, _, v = line.partition("=")
            key = k.strip()
            val = v.strip()
            if not current_section:
                current_section = "General"
                if current_section not in sections:
                    sections.append(current_section)
            entries.append(
                ConfigEntry(
                    section=current_section,
                    key=key,
                    value=val,
                    description="\n".join(desc_lines),
                    setting_type=setting_type,
                    default_value=default_val,
                    acceptable_values=list(acceptable),
                    value_range=val_range,
                    line_index=idx,
                )
            )
            desc_lines.clear()
            setting_type = ""
            default_val = ""
            acceptable = []
            val_range = None

    return ParsedBepInExCfg(path=path, lines=lines, sections=sections, entries=entries)


def save_bepinex_cfg_entries(path: Path, updates: list[dict[str, Any]]) -> None:
    parsed = parse_bepinex_cfg(path)
    lines = list(parsed.lines)
    by_idx = {e.line_index: e for e in parsed.entries}
    for upd in updates:
        idx = int(upd.get("line_index", -1))
        val = str(upd.get("value", ""))
        if idx in by_idx and 0 <= idx < len(lines):
            entry = by_idx[idx]
            lines[idx] = f"{entry.key} = {val}"
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)
