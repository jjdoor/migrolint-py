"""migrolint command-line interface."""

import json as _json
import os
import sys

from . import core

VERSION = "0.1.0"

# ---- tiny color helpers (no dep) ----
_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(code, s):
    return f"\x1b[{code}m{s}\x1b[0m" if _COLOR else s


def red(s): return _c("31", s)
def green(s): return _c("32", s)
def yellow(s): return _c("33", s)
def dim(s): return _c("2", s)
def bold(s): return _c("1", s)


# Directories migrolint looks in when you don't name one.
CANDIDATE_DIRS = [
    "migrations", "db/migrations", "database/migrations", "migrate",
    "sql/migrations", "priv/repo/migrations", "supabase/migrations",
]

HELP = f"""{bold('migrolint')} — framework-agnostic sanity check for your migrations folder.

{bold('Usage')}
  migrolint [dir...]          Scan migration dirs (auto-detects common paths)
  migrolint --json            Machine-readable output
  migrolint --strict          Treat warnings as errors (exit 1)
  migrolint --ext .sql,.py    Override which extensions count as migrations
  migrolint --ignore a,b      Extra filenames to skip
  migrolint --version

{bold('Checks')}
  {red('DUPE_NUM')}     two migrations share a version number  {dim('(error)')}
  {yellow('MISSING_DOWN')} an up migration with no matching .down  {dim('(warning)')}
  {yellow('SEQ_GAP')}      a hole in an integer sequence           {dim('(warning)')}
  {yellow('BAD_FORMAT')}   a file whose name no convention parses  {dim('(warning)')}

{bold('Recognizes')}  Flyway (V1__/U1__/R__) · golang-migrate/dbmate (0001_x.up.sql) ·
            goose/Rails timestamps · minimalist (1_x.sql)

{bold('Exit')}  0 clean · 1 errors (or warnings with --strict) · 2 usage/IO error
"""


def die(msg):
    sys.stderr.write(red(f"migrolint: {msg}\n"))
    sys.exit(2)


def parse_args(argv):
    opts = {"dirs": [], "json": False, "strict": False, "quiet": False, "exts": None, "ignore": None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--json":
            opts["json"] = True
        elif a == "--strict":
            opts["strict"] = True
        elif a in ("--quiet", "-q"):
            opts["quiet"] = True
        elif a == "--ext":
            i += 1
            if i >= len(argv):
                die("--ext needs a comma-separated list, e.g. --ext .sql,.py")
            opts["exts"] = [e if e.startswith(".") else "." + e
                            for e in (x.strip().lower() for x in argv[i].split(",")) if e]
        elif a == "--ignore":
            i += 1
            if i >= len(argv):
                die("--ignore needs a comma-separated list of filenames")
            opts["ignore"] = [s.strip() for s in argv[i].split(",") if s.strip()]
        elif a.startswith("-"):
            die(f"unknown flag: {a} (try --help)")
        else:
            opts["dirs"].append(a)
        i += 1
    return opts


def resolve_dirs(requested):
    if requested:
        return requested
    found = [d for d in CANDIDATE_DIRS if os.path.isdir(d)]
    if not found:
        die("no migrations directory found (looked for: " + ", ".join(CANDIDATE_DIRS) + ").\n"
            "  Pass a path explicitly:  migrolint path/to/migrations")
    return [found[0]]


def analyze_dir(directory, opts):
    if not os.path.exists(directory):
        die(f"cannot read {directory}: no such file or directory")
    if not os.path.isdir(directory):
        die(f"not a directory: {directory}")
    try:
        names = os.listdir(directory)
    except OSError as e:
        die(f"cannot read {directory}: {e}")
    ignore = (core.DEFAULT_IGNORE | set(opts["ignore"])) if opts["ignore"] else core.DEFAULT_IGNORE
    result = core.analyze(names, ignore=ignore, exts=opts["exts"] or core.MIGRATION_EXTS)
    result["dir"] = directory
    return result


def fmt_missing(missing):
    if len(missing) <= 15:
        return ", ".join(str(v) for v in missing)
    return ", ".join(str(v) for v in missing[:15]) + dim(f" (+{len(missing) - 15} more)")


def print_human(report, opts):
    errors, warnings, stats = report["errors"], report["warnings"], report["stats"]
    mig = stats["migrations"]
    if not errors and not warnings:
        if not opts["quiet"]:
            tail = dim("— {} migration(s), no issues".format(mig))
            sys.stdout.write("{} {} {}\n".format(green("✓"), report["dir"], tail))
        return
    info = dim("({} files, {} migrations)".format(stats["scanned"], mig))
    sys.stdout.write("{} {} {}\n\n".format(bold("migrolint"), report["dir"], info))
    for e in errors:
        if e["rule"] == "DUPE_NUM":
            sys.stdout.write(f"  {red('✗ DUPE_NUM')}     version {bold(e['version'])} used by {len(e['files'])} migrations:\n")
            for f in e["files"]:
                sys.stdout.write(f"       {f}\n")
    for w in warnings:
        if w["rule"] == "MISSING_DOWN":
            sys.stdout.write(f"  {yellow('⚠ MISSING_DOWN')} {w['file']} {dim('— no matching .down file')}\n")
        elif w["rule"] == "SEQ_GAP":
            sys.stdout.write(f"  {yellow('⚠ SEQ_GAP')}      missing version(s): {fmt_missing(w['missing'])}\n")
        elif w["rule"] == "BAD_FORMAT":
            sys.stdout.write(f"  {yellow('⚠ BAD_FORMAT')}   {w['file']} {dim('— no recognized version prefix')}\n")
    parts = []
    if errors:
        parts.append(red(f"{len(errors)} error{'s' if len(errors) > 1 else ''}"))
    if warnings:
        parts.append(yellow(f"{len(warnings)} warning{'s' if len(warnings) > 1 else ''}"))
    sys.stdout.write("\n" + ", ".join(parts) + ".\n")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if "-h" in argv or "--help" in argv:
        sys.stdout.write(HELP)
        return 0
    if "-v" in argv or "--version" in argv:
        sys.stdout.write(VERSION + "\n")
        return 0

    opts = parse_args(argv)
    dirs = resolve_dirs(opts["dirs"])
    reports = [analyze_dir(d, opts) for d in dirs]

    if opts["json"]:
        payload = [{"dir": r["dir"], "stats": r["stats"], "errors": r["errors"], "warnings": r["warnings"]}
                   for r in reports]
        sys.stdout.write(_json.dumps(payload[0] if len(dirs) == 1 else payload, indent=2) + "\n")
    else:
        for i, r in enumerate(reports):
            if i > 0:
                sys.stdout.write("\n")
            print_human(r, opts)

    total_errors = sum(len(r["errors"]) for r in reports)
    total_warnings = sum(len(r["warnings"]) for r in reports)
    if total_errors > 0 or (opts["strict"] and total_warnings > 0):
        return 1
    return 0
