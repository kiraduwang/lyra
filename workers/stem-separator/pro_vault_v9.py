"""Index locally curated instruments. Placement in pro_vault indicates human curation."""
from pathlib import Path
import re

_EXTENSIONS = (".vital", ".sfz", ".wav")
_KEYWORDS = {
    "drums": {"drum", "drums", "kick", "snare", "hat", "hats", "hihat", "clap", "perc",
              "percussion", "tom", "cymbal", "kit"},
    "bass": {"bass", "sub", "subbass", "808", "contrabass"},
    "lead": {"lead", "leads", "solo", "hook", "melody", "pluck"},
    "chords": {"chord", "chords", "pad", "pads", "keys", "piano", "strings", "organ"},
    "guitar": {"guitar", "guitars", "gtr", "strum"},
    "other": {"other"},
}


def _role(relative: Path) -> str:
    # Folder labels take priority over descriptive filenames.
    for part in (*relative.parts[:-1], relative.stem):
        words = set(re.findall(r"[a-z]+|[0-9]+", part.lower()))
        for role, keywords in _KEYWORDS.items():
            if words & keywords:
                return role
    return "other"


def scan_pro_vault(repo_root: Path | str) -> dict:
    vault = Path(repo_root) / "samples" / "pro_vault"
    by_role = {role: [] for role in _KEYWORDS}
    exists = vault.is_dir()
    if exists:
        for path in sorted(vault.rglob("*"), key=lambda p: (str(p).casefold(), str(p))):
            if path.suffix.lower() in _EXTENSIONS and path.is_file() and not path.is_symlink():
                by_role[_role(path.relative_to(vault))].append(str(path))
    total = sum(map(len, by_role.values()))
    return dict(vault_dir=str(vault), exists=exists, total_assets=total, by_role=by_role,
                prefer_vault_over_raw_synth=total > 0)


def resolve_role_asset(repo_root: Path | str, role: str, *,
                       preferred_exts: tuple[str, ...] = _EXTENSIONS) -> Path | None:
    assets = scan_pro_vault(repo_root)["by_role"].get(role.strip().lower(), [])
    for ext in preferred_exts:
        for asset in assets:
            if Path(asset).suffix.lower() == ext.lower():
                return Path(asset)
    return None
