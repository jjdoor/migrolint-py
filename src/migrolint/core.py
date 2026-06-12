"""migrolint core — pure migration-filename analysis. No fs, no DB, no clock.

Database migration folders break in three boring, expensive ways that no
framework-agnostic tool catches before CI runs the migrations:

  - DUPE_NUM     two migrations claim the same version number. The classic
                 merge-of-two-branches collision (golang-migrate #574) — the
                 runner picks one, silently skips the other, or aborts.
  - MISSING_DOWN an ``up`` migration with no matching ``down`` (only flagged
                 for projects that use up/down splits).
  - SEQ_GAP      a hole in an integer sequence — usually a deleted/un-merged
                 migration. Advisory.
  - BAD_FORMAT   a file in the dir whose name no convention recognizes.

The parser understands the conventions people actually use: Flyway
(``V1__x.sql``, ``U1__x.sql``, ``R__x.sql``), golang-migrate / dbmate
(``0001_x.up.sql`` + ``0001_x.down.sql``), goose / Rails timestamps
(``20230101120000_x.sql``), and the minimalist ``1_x.sql``. This module mirrors
the Node port function-for-function so both produce identical verdicts.
"""

import re

# File extensions that can hold a migration body. Anything else in the folder
# is ignored outright (READMEs, .gitkeep) rather than flagged.
MIGRATION_EXTS = [".sql", ".py", ".rb", ".js", ".ts", ".go"]

# Well-known non-migration files that legitimately live in a migrations dir.
DEFAULT_IGNORE = {
    "schema.rb", "structure.sql", "schema.sql", "seeds.rb", "seed.sql", "database.sql",
}

# Integer versions at or above this look like dates/timestamps, not an
# incrementing sequence — so they're exempt from gap analysis.
SEQ_MAX = 1_000_000

_DIR_SUFFIX_RE = re.compile(r"\.(up|down)(\.(?:sql|py|rb|js|ts|go))$", re.IGNORECASE)
_FLYWAY_RE = re.compile(r"^([VUR])(\d[\d.]*)?__(.*)$")
_GENERIC_RE = re.compile(r"^(\d+)[_-](.*)$")
_BARE_NUM_RE = re.compile(r"^(\d+)$")


def ext_of(name):
    i = name.rfind(".")
    return name[i:].lower() if i > 0 else ""


def parse_migration(filename):
    """Parse a migration filename into structured fields, or ``None`` if no
    recognized convention matches (a BAD_FORMAT candidate).

    Returns a dict with: ``versionRaw`` (str|None), ``numeric`` (int|None),
    ``direction`` ('up'|'down'|'both'), ``split`` (bool), ``repeatable`` (bool),
    ``label`` (str).
    """
    # 1. Peel off an .up/.down suffix (golang-migrate / dbmate split style).
    direction = "both"
    split = False
    m = _DIR_SUFFIX_RE.search(filename)
    if m:
        direction = m.group(1).lower()
        split = True
        stem = filename[: m.start()]
    else:
        ext = ext_of(filename)
        stem = filename[: -len(ext)] if ext else filename

    # 2. Flyway: V/U/R prefix + double-underscore description.
    fly = _FLYWAY_RE.match(stem)
    if fly:
        kind = fly.group(1).upper()
        version_raw = fly.group(2) or None
        if kind == "R":
            return {"versionRaw": None, "numeric": None, "direction": "both",
                    "split": False, "repeatable": True, "label": fly.group(3)}
        numeric = int(version_raw) if version_raw and version_raw.isdigit() else None
        return {
            "versionRaw": version_raw,
            "numeric": numeric,
            "direction": "down" if kind == "U" else (direction if split else "up"),
            "split": split,
            "repeatable": False,
            "label": fly.group(3),
        }

    # 3. Generic numeric prefix: "0001_create", "20230101120000_init", "1-init".
    gen = _GENERIC_RE.match(stem) or _BARE_NUM_RE.match(stem)
    if gen:
        version_raw = gen.group(1)
        numeric = int(version_raw) if version_raw.isdigit() else None
        label = gen.group(2) if gen.re.groups >= 2 else ""
        return {"versionRaw": version_raw, "numeric": numeric, "direction": direction,
                "split": split, "repeatable": False, "label": label}

    return None  # unrecognized — BAD_FORMAT


def analyze(filenames, ignore=None, exts=None):
    """Analyze a folder's filenames. Returns ``{errors, warnings, stats}``.

    Pure: give it the list of basenames, it gives you the verdict.
    """
    ignore = ignore if ignore is not None else DEFAULT_IGNORE
    exts = exts if exts is not None else MIGRATION_EXTS

    # Sort first so the verdict is deterministic regardless of listdir order.
    candidates = [f for f in sorted(filenames) if ext_of(f) in exts and f not in ignore]
    parsed = []
    bad_format = []
    for f in candidates:
        m = parse_migration(f)
        if m is None:
            bad_format.append(f)
        else:
            parsed.append(dict(file=f, **m))

    versioned = [p for p in parsed if not p["repeatable"] and p["versionRaw"] is not None]
    errors = []
    warnings = []

    # DUPE_NUM — same (version, direction) used by more than one file. up & down
    # of the same version are a legitimate pair, so they don't collide.
    by_ver_dir = {}
    for p in versioned:
        by_ver_dir.setdefault((p["versionRaw"], p["direction"]), []).append(p["file"])
    dupe_by_version = {}
    for (version, _direction), files in by_ver_dir.items():
        if len(files) > 1:
            dupe_by_version.setdefault(version, []).extend(files)
    for version, files in dupe_by_version.items():
        errors.append({"rule": "DUPE_NUM", "version": version, "files": sorted(files)})

    # MISSING_DOWN — only when the project actually uses .up/.down splits.
    uses_split = any(p["split"] and p["direction"] == "down" for p in versioned)
    if uses_split:
        down_versions = {p["versionRaw"] for p in versioned if p["split"] and p["direction"] == "down"}
        seen_up = set()
        for p in versioned:
            if (p["split"] and p["direction"] == "up"
                    and p["versionRaw"] not in down_versions
                    and p["versionRaw"] not in seen_up):
                seen_up.add(p["versionRaw"])
                warnings.append({"rule": "MISSING_DOWN", "version": p["versionRaw"], "file": p["file"]})

    # SEQ_GAP — integer sequences only (timestamps/dotted versions skipped).
    seq = sorted({p["numeric"] for p in versioned if p["numeric"] is not None and p["numeric"] < SEQ_MAX})
    if len(seq) >= 2:
        present = set(seq)
        missing = [v for v in range(seq[0], seq[-1]) if v not in present]
        if missing:
            warnings.append({"rule": "SEQ_GAP", "missing": missing})

    # BAD_FORMAT — recognized extension but no parseable version.
    for f in bad_format:
        warnings.append({"rule": "BAD_FORMAT", "file": f})

    return {
        "errors": errors,
        "warnings": warnings,
        "stats": {"scanned": len(filenames), "candidates": len(candidates), "migrations": len(versioned)},
    }
