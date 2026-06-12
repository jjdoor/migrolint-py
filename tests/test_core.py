from migrolint.core import parse_migration, analyze


# ---- parse_migration: the convention zoo ----------------------------------

def test_flyway_versioned_is_up():
    assert parse_migration("V1__init.sql") == {
        "versionRaw": "1", "numeric": 1, "direction": "up",
        "split": False, "repeatable": False, "label": "init",
    }


def test_flyway_undo_is_down():
    m = parse_migration("U1__rollback.sql")
    assert m["direction"] == "down"
    assert m["versionRaw"] == "1"


def test_flyway_repeatable_has_no_version():
    m = parse_migration("R__refresh_views.sql")
    assert m["repeatable"] is True
    assert m["versionRaw"] is None


def test_flyway_dotted_version_keeps_raw_numeric_none():
    m = parse_migration("V1.1__patch.sql")
    assert m["versionRaw"] == "1.1"
    assert m["numeric"] is None


def test_golang_migrate_up_split():
    assert parse_migration("0001_create_users.up.sql") == {
        "versionRaw": "0001", "numeric": 1, "direction": "up",
        "split": True, "repeatable": False, "label": "create_users",
    }


def test_golang_migrate_down_split():
    m = parse_migration("0001_create_users.down.sql")
    assert m["direction"] == "down"
    assert m["split"] is True


def test_goose_rails_timestamp_not_sequential():
    m = parse_migration("20230101120000_init.rb")
    assert m["versionRaw"] == "20230101120000"
    assert m["numeric"] == 20230101120000
    assert m["direction"] == "both"


def test_minimalist_numeric_prefix():
    assert parse_migration("1_init.sql")["numeric"] == 1
    assert parse_migration("2-add-index.sql")["label"] == "add-index"


def test_bare_number_no_label():
    m = parse_migration("0005.sql")
    assert m["versionRaw"] == "0005"
    assert m["label"] == ""


def test_unrecognized_returns_none():
    assert parse_migration("create_users.sql") is None
    assert parse_migration("notes.sql") is None


# ---- analyze: the four rules ----------------------------------------------

def test_dupe_num_two_ups_same_version_is_error():
    r = analyze(["0001_a.up.sql", "0001_b.up.sql"])
    assert len(r["errors"]) == 1
    assert r["errors"][0]["rule"] == "DUPE_NUM"
    assert r["errors"][0]["version"] == "0001"
    assert r["errors"][0]["files"] == ["0001_a.up.sql", "0001_b.up.sql"]
    assert len(r["warnings"]) == 0


def test_matched_up_down_pair_is_not_duplicate():
    r = analyze(["0001_a.up.sql", "0001_a.down.sql"])
    assert len(r["errors"]) == 0
    assert len(r["warnings"]) == 0


def test_missing_down_only_when_project_uses_splits():
    r = analyze(["0001_a.up.sql", "0001_a.down.sql", "0002_b.up.sql"])
    assert len(r["errors"]) == 0
    md = [w for w in r["warnings"] if w["rule"] == "MISSING_DOWN"]
    assert len(md) == 1
    assert md[0]["version"] == "0002"


def test_single_file_does_not_trigger_missing_down():
    r = analyze(["0001_a.sql", "0002_b.sql"])
    assert [w for w in r["warnings"] if w["rule"] == "MISSING_DOWN"] == []


def test_seq_gap_reports_hole():
    r = analyze(["0001_a.sql", "0003_c.sql"])
    gap = [w for w in r["warnings"] if w["rule"] == "SEQ_GAP"]
    assert len(gap) == 1
    assert gap[0]["missing"] == [2]


def test_timestamps_never_produce_seq_gap():
    r = analyze(["20230101120000_a.sql", "20230515090000_b.sql"])
    assert [w for w in r["warnings"] if w["rule"] == "SEQ_GAP"] == []
    assert len(r["errors"]) == 0


def test_bad_format_flags_versionless_migration_file():
    r = analyze(["0001_a.sql", "random.sql"])
    bad = [w for w in r["warnings"] if w["rule"] == "BAD_FORMAT"]
    assert len(bad) == 1
    assert bad[0]["file"] == "random.sql"


def test_non_migration_and_ignored_files_skipped():
    r = analyze(["0001_a.sql", "README.md", ".gitkeep", "schema.rb", "structure.sql"])
    assert len(r["errors"]) == 0
    assert len(r["warnings"]) == 0
    assert r["stats"]["migrations"] == 1


def test_stats_count_scanned_vs_migrations():
    r = analyze(["0001_a.up.sql", "0001_a.down.sql", "README.md"])
    assert r["stats"]["scanned"] == 3
    assert r["stats"]["migrations"] == 2


def test_flyway_dir_without_downs_is_clean():
    r = analyze(["V1__init.sql", "V2__users.sql", "R__view.sql"])
    assert len(r["errors"]) == 0
    assert len(r["warnings"]) == 0
