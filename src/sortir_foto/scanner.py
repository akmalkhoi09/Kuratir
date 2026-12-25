from __future__ import annotations

import os
from collections import defaultdict
from pathlib import Path

from sortir_foto.config import (
    IGNORED_DIRS,
    JPG_EXTENSIONS,
    PhotoUnit,
    RAW_EXTENSIONS,
    SIDECAR_EXTENSIONS,
)


def _should_skip_dir(dir_path: Path, excluded_output: Path | None) -> bool:
    name_low = dir_path.name.lower()
    if name_low in IGNORED_DIRS or dir_path.name.startswith("."):
        return True
    if excluded_output is not None:
        try:
            if dir_path.resolve() == excluded_output:
                return True
        except OSError:
            pass
    return False


def scan_photos(
    source_dir: Path,
    include_subfolders: bool = True,
    output_dir: Path | None = None,
) -> list[PhotoUnit]:
    source = Path(source_dir)
    if not source.is_dir():
        return []

    source_resolved = source.resolve()
    excluded_output: Path | None = None
    if output_dir is not None:
        out_resolved = Path(output_dir).resolve()
        if out_resolved != source_resolved:
            excluded_output = out_resolved

    units: list[PhotoUnit] = []

    for root_str, dirnames, filenames in os.walk(source):
        root = Path(root_str)

        if include_subfolders:
            dirnames[:] = sorted(
                d for d in dirnames
                if not _should_skip_dir(root / d, excluded_output)
            )
        else:
            dirnames[:] = []

        groups: dict[str, dict[str, list[Path]]] = defaultdict(
            lambda: {"raw": [], "jpg": [], "sidecar": []}
        )

        for fname in filenames:
            if fname.startswith("."):
                continue
            ext = Path(fname).suffix.lower()
            if ext in RAW_EXTENSIONS:
                kind = "raw"
            elif ext in JPG_EXTENSIONS:
                kind = "jpg"
            elif ext in SIDECAR_EXTENSIONS:
                kind = "sidecar"
            else:
                continue
            fpath = root / fname
            groups[fpath.stem.lower()][kind].append(fpath)

        for stem_key in sorted(groups):
            bucket = groups[stem_key]
            raws = sorted(bucket["raw"], key=lambda p: p.name.lower())
            jpgs = sorted(bucket["jpg"], key=lambda p: p.name.lower())
            sidecars = sorted(bucket["sidecar"], key=lambda p: p.name.lower())

            if not raws and not jpgs:
                continue

            primary = raws[0] if raws else jpgs[0]
            analysis = jpgs[0] if jpgs else raws[0]
            all_paths = tuple(raws + jpgs + sidecars)
            rel_id = str(primary.relative_to(source)) if primary.is_relative_to(source) else str(primary)

            units.append(
                PhotoUnit(
                    unit_id=rel_id,
                    primary_path=primary,
                    analysis_path=analysis,
                    all_paths=all_paths,
                    is_raw_unit=bool(raws),
                    stem=primary.stem,
                    parent_dir=root,
                )
            )

    units.sort(key=lambda u: (str(u.parent_dir).lower(), u.stem.lower()))
    return units
