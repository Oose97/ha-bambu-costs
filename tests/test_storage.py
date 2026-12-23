"""The CSV store: parsing, pairing, and the write paths."""

import pytest

from custom_components.bambu_costs.storage import (
    JOB_FIELDS,
    BambuCostsStore,
    as_float,
    count_spools,
    distinct_filaments,
    is_disabled,
    job_status,
    minimal_filament,
    normalise_colour,
)


def tag(serial, serial_2="", price=13.22, disabled=False):
    return {
        "filament": "Bambu PLA Basic",
        "color_code": "#00AE42",
        "color_name": "Bambu Green (10501)",
        "serial": serial,
        "cost_per_kg": price,
        "disabled": disabled,
        "serial_2": serial_2,
    }


@pytest.fixture
def store(tmp_path):
    st = BambuCostsStore(str(tmp_path))
    st.ensure()
    return st


def test_tags_round_trip(store):
    store.write_tags([tag("AAA", serial_2="BBB", disabled=True)])
    rows = store.read_tags()
    assert len(rows) == 1
    assert rows[0]["serial_2"] == "BBB"
    assert rows[0]["disabled"] is True
    assert rows[0]["cost_per_kg"] == 13.22


def test_either_serial_prices_the_spool(store):
    store.write_tags([tag("AAA", serial_2="BBB")])
    assert store.set_tag_price("bbb", 15.0) == 1
    assert store.set_tag_price("AAA", 16.0) == 1
    assert store.read_tags()[0]["cost_per_kg"] == 16.0


def test_remaining_reaches_both_sides_of_a_pair(store):
    store.write_tags([tag("AAA", serial_2="BBB"), tag("BBB", serial_2="AAA")])
    assert store.set_remaining("bbb", 710.0) == 2
    assert [t["remaining_g"] for t in store.read_tags()] == ["710", "710"]
    # The same value again changes nothing — and writes nothing.
    assert store.set_remaining("AAA", 710.0) == 0


def test_scanning_the_far_side_of_a_pair_is_not_new(store):
    store.write_tags([tag("AAA", serial_2="BBB")])
    assert store.add_tag_if_new(tag("BBB")) is False
    assert store.add_tag_if_new(tag("CCC")) is True
    assert store.add_tag_if_new(tag("")) is False, "no serial, nothing to add"
    assert len(store.read_tags()) == 2


def test_rescan_is_a_no_op(store):
    assert store.add_tag_if_new(tag("AAA")) is True
    assert store.add_tag_if_new(tag("AAA")) is False
    assert len(store.read_tags()) == 1


def test_a_paired_spool_counts_once():
    tags = [tag("AAA", serial_2="BBB"), tag("BBB", serial_2="AAA"), tag("CCC")]
    assert count_spools(tags) == 2


def test_a_one_sided_pairing_still_counts_once():
    # A hand-edited file may carry the reference on only one of the rows.
    assert count_spools([tag("BBB"), tag("AAA", serial_2="BBB")]) == 1


def test_spool_serials_match_case_insensitively():
    assert count_spools([tag("aaa"), tag("BBB", serial_2="AAA")]) == 1


def test_a_row_with_no_serial_is_its_own_spool():
    assert count_spools([tag(""), tag("")]) == 2


def test_filtering_out_disabled_rows_keeps_the_half_enabled_pair():
    tags = [
        tag("AAA", serial_2="BBB"),
        tag("BBB", serial_2="AAA", disabled=True),
        tag("CCC", disabled=True),
    ]
    assert count_spools(tags) == 2
    assert count_spools([t for t in tags if not t["disabled"]]) == 1


def test_overlay_round_trips_and_clears(store, tmp_path):
    assert store.read_overlay() == {}, "no file is an empty overlay"
    store.write_overlay({"job": "Edited", "trays": {"0": {"price": 12.5}}})
    assert store.read_overlay() == {"job": "Edited", "trays": {"0": {"price": 12.5}}}
    store.write_overlay({})
    assert store.read_overlay() == {}
    assert not (tmp_path / "current_job.json").exists(), "empty means gone"


def test_a_corrupt_overlay_reads_as_empty(store, tmp_path):
    (tmp_path / "current_job.json").write_text("{not json", encoding="utf-8")
    assert store.read_overlay() == {}


def test_tray_uuid_round_trips(store):
    row = tag("AAA")
    row["tray_uuid"] = "2876A95C68DB435E9A139B404139AF43"
    store.write_tags([row])
    assert store.read_tags()[0]["tray_uuid"] == "2876A95C68DB435E9A139B404139AF43"


def test_learning_fills_a_blank_and_only_a_blank(store):
    store.write_tags([tag("AAA")])
    assert store.learn_tray_uuid("aaa", "UUID-ONE") == {"learned": "UUID-ONE"}
    assert store.read_tags()[0]["tray_uuid"] == "UUID-ONE"

    # A value on file stands — an edit, or a clone collision. Never churned.
    assert store.learn_tray_uuid("AAA", "UUID-TWO") is None
    assert store.read_tags()[0]["tray_uuid"] == "UUID-ONE"
    # Re-learning the same id is a quiet no-op, not a rewrite.
    assert store.learn_tray_uuid("AAA", "uuid-one") is None


def test_learning_ignores_junk(store):
    store.write_tags([tag("AAA")])
    assert store.learn_tray_uuid("AAA", "") is None
    assert store.learn_tray_uuid("AAA", "0" * 32) is None, "the cloud's all-zero id"
    assert store.learn_tray_uuid("ZZZ", "UUID-ONE") is None, "unknown tag"
    assert store.read_tags()[0]["tray_uuid"] == ""


def test_the_shared_id_pairs_the_two_sides_of_a_spool(store):
    """Side A scans in, the spool is flipped, side B scans in as its own row —
    the shared spool id is what betrays the two rows as one spool."""
    a = tag("AAA")
    a["tray_uuid"] = "UUID-ONE"
    store.write_tags([a, tag("BBB")])

    changed = store.learn_tray_uuid("BBB", "UUID-ONE")
    assert changed == {"learned": "UUID-ONE", "paired_with": "AAA"}

    rows = store.read_tags()
    assert rows[0]["serial_2"] == "BBB"
    assert rows[1]["serial_2"] == "AAA"


def test_rows_already_paired_are_never_repaired(store):
    """Two clone-tagged spools share one cloud id, but each is already paired
    to its own other side — the id must not stitch them together."""
    a = tag("AAA", serial_2="BBB")
    a["tray_uuid"] = "UUID-ONE"
    b = tag("BBB", serial_2="AAA")
    b["tray_uuid"] = "UUID-ONE"
    c = tag("CCC", serial_2="DDD")
    d = tag("DDD", serial_2="CCC")
    store.write_tags([a, b, c, d])

    changed = store.learn_tray_uuid("CCC", "UUID-ONE")
    rows = store.read_tags()
    assert rows[2]["serial_2"] == "DDD", "its own pairing stands"
    assert rows[2]["tray_uuid"] == "UUID-ONE"
    assert changed and "paired_with" not in changed


def test_learning_reaches_the_paired_rows_other_side(store):
    """One spool, one id: a pair learns the id on both rows at once."""
    store.write_tags([tag("AAA", serial_2="BBB"), tag("BBB", serial_2="AAA")])
    changed = store.learn_tray_uuid("AAA", "UUID-ONE")
    assert changed == {"learned": "UUID-ONE", "learned_partner": "BBB"}
    rows = store.read_tags()
    assert rows[0]["tray_uuid"] == "UUID-ONE" and rows[1]["tray_uuid"] == "UUID-ONE"


def test_a_half_paired_row_is_not_matched_by_id(store):
    """Pairing needs an empty second-tag slot on BOTH rows."""
    a = tag("AAA", serial_2="XXX")
    a["tray_uuid"] = "UUID-ONE"
    store.write_tags([a, tag("BBB")])
    changed = store.learn_tray_uuid("BBB", "UUID-ONE")
    assert changed == {"learned": "UUID-ONE"}, "learned, but not paired"
    assert store.read_tags()[1]["serial_2"] == ""


def test_no_other_side_is_a_declaration_not_a_serial(store):
    """Two single-tagged spools both saying NO OTHER SIDE share a phrase, not
    a tag: they count as two spools, and nothing matches rows on the phrase."""
    from custom_components.bambu_costs.storage import is_no_other_side

    assert is_no_other_side("NO OTHER SIDE")
    assert is_no_other_side(" no  other side ")
    assert not is_no_other_side("BBB") and not is_no_other_side("")

    store.write_tags([tag("AAA", serial_2="NO OTHER SIDE"), tag("BBB", serial_2="no other side")])
    assert count_spools(store.read_tags()) == 2
    assert store.set_tag_price("no other side", 9.0) == 0, "the phrase prices nothing"
    assert store.set_tag_price("bbb", 9.0) == 1


def test_a_declared_single_spool_is_left_alone_by_the_spool_id(store):
    """Clone-tagged spools share one cloud id. A row declared NO OTHER SIDE
    must neither be paired when a new clone scans in, nor spread its id onto
    the other declared rows when it is loaded itself."""
    a = tag("AAA", serial_2="NO OTHER SIDE")
    a["tray_uuid"] = "UUID-ONE"
    store.write_tags([a, tag("CCC", serial_2="NO OTHER SIDE"), tag("BBB")])

    # A new spool with the same cloud id scans in: it learns the id, nobody pairs.
    assert store.learn_tray_uuid("BBB", "UUID-ONE") == {"learned": "UUID-ONE"}
    rows = store.read_tags()
    assert rows[0]["serial_2"] == "NO OTHER SIDE" and rows[2]["serial_2"] == ""

    # The declared spool is loaded: nothing to learn, nothing to pair — and
    # the other declared row does not inherit its id as a phantom partner.
    assert store.learn_tray_uuid("AAA", "UUID-ONE") is None
    assert store.read_tags()[1]["tray_uuid"] == ""

    # The new spool, declared single later, stays single too.
    rows = store.read_tags()
    rows[2]["serial_2"] = "no other side"
    store.write_tags(rows)
    assert store.learn_tray_uuid("BBB", "UUID-ONE") is None
    assert count_spools(store.read_tags()) == 3


def _spool(uuid, remaining, name="PLA Basic", color="#00AE42"):
    return {
        "tray_uuid": uuid, "remaining_g": remaining,
        "match_name": name, "color_code": color,
        "seed": {"filament": f"Bambu {name}", "color_code": color,
                 "color_name": "Seeded", "serial": "", "cost_per_kg": 0.0,
                 "disabled": False, "serial_2": "", "tray_uuid": uuid},
    }


def test_inventory_updates_remaining_on_every_row_with_the_id(store):
    a = tag("AAA", serial_2="BBB")
    a["tray_uuid"] = "UUID-ONE"
    b = tag("BBB", serial_2="AAA")
    b["tray_uuid"] = "UUID-ONE"
    store.write_tags([a, b])

    out = store.sync_inventory([_spool("UUID-ONE", 590)])
    assert out == {"updated": 2, "seeded": 0}
    rows = store.read_tags()
    assert rows[0]["remaining_g"] == "590" and rows[1]["remaining_g"] == "590"

    # Unchanged values write nothing and count nothing.
    assert store.sync_inventory([_spool("UUID-ONE", 590)]) == {"updated": 0, "seeded": 0}
    # A moved value updates again.
    assert store.sync_inventory([_spool("UUID-ONE", 200)])["updated"] == 2


def test_an_unknown_spool_is_seeded_serial_less(store):
    store.write_tags([tag("AAA")])
    out = store.sync_inventory([_spool("UUID-NEW", 1000, name="PLA Glow", color="#A1FFAC")])
    assert out == {"updated": 0, "seeded": 1}
    rows = store.read_tags()
    assert len(rows) == 2
    seeded = rows[1]
    assert seeded["serial"] == "" and seeded["tray_uuid"] == "UUID-NEW"
    assert seeded["filament"] == "Bambu PLA Glow"
    assert seeded["remaining_g"] == "1000"


def test_a_matching_id_less_row_blocks_seeding(store):
    """A row with the same product and colour but no id yet is almost
    certainly this very spool, waiting to learn its id on the next load."""
    store.write_tags([tag("AAA")])  # Bambu PLA Basic #00AE42, no uuid
    out = store.sync_inventory([_spool("UUID-ONE", 700)])
    assert out == {"updated": 0, "seeded": 0}
    assert len(store.read_tags()) == 1


def test_scanning_claims_a_seeded_row_instead_of_twinning(store):
    store.sync_inventory([_spool("UUID-NEW", 1000)])
    assert store.claim_seeded_row("AAA", "UUID-NEW") is True
    rows = store.read_tags()
    assert len(rows) == 1 and rows[0]["serial"] == "AAA"

    # A serial already known claims nothing; neither does a blank id.
    assert store.claim_seeded_row("AAA", "UUID-NEW") is False
    assert store.claim_seeded_row("BBB", "") is False
    assert store.claim_seeded_row("BBB", "0" * 32) is False


def test_remaining_grams_round_trip_and_blank_stays_blank(store):
    row = tag("AAA")
    row["remaining_g"] = 590.4
    store.write_tags([row, tag("BBB")])
    rows = store.read_tags()
    assert rows[0]["remaining_g"] == "590"
    assert rows[1]["remaining_g"] == "", "unknown is not zero"


def test_write_keeps_a_backup(store, tmp_path):
    store.write_tags([tag("AAA")])
    store.write_tags([tag("AAA"), tag("CCC")])
    assert (tmp_path / "tags.csv.bak").exists()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("disabled", True), ("1", True), ("true", True), ("YES", True),
        ("", False), (None, False), ("nonsense", False), (True, True),
    ],
)
def test_disabled_column_is_lenient(value, expected):
    assert is_disabled(value) is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("13.22", 13.22), ("13,22", 13.22), ("1,300.5", 1300.5), ("", 0.0), ("x", 0.0)],
)
def test_as_float_accepts_both_separators(value, expected):
    assert as_float(value) == expected


def test_colour_normalised_to_rrggbb():
    assert normalise_colour("#00AE42FF") == "#00AE42"
    assert normalise_colour("00ae42") == "#00AE42"
    assert normalise_colour("nonsense") == "#808080"


# ── filament naming ──────────────────────────────────────────────────────────
def test_minimal_filament_drops_the_brand():
    assert minimal_filament("Bambu PLA Basic") == "PLA Basic"
    assert minimal_filament("  bambu  PETG HF ") == "PETG HF"
    assert minimal_filament("Sunlu PLA+") == "Sunlu PLA+", "other brands stay"
    assert minimal_filament("Bambulab PLA") == "Bambulab PLA", "only the word alone is a prefix"
    assert minimal_filament(None) == ""


def test_distinct_filaments_lists_each_material_once():
    slots = [
        {"filament": "Bambu PLA Basic"},
        {"filament": "Bambu PLA Basic"},
        {"filament": "Bambu PETG HF"},
        {"filament": "", "material": "TPU"},
        {"filament": "", "material": ""},  # untracked external: contributes nothing
    ]
    assert distinct_filaments(slots) == "PLA Basic, PETG HF, TPU"
    assert distinct_filaments([]) == ""


# ── the job log ──────────────────────────────────────────────────────────────
def job_row(ts, job="Benchy", types="PLA Basic"):
    return {
        "timestamp": ts,
        "job": job,
        "print_time": "1h 16min",
        "print_time_min": 76.0,
        "layers": 197.0,
        "weight_g": 42.5,
        "length_m": 14.2,
        "nozzle_size": "0.4",
        "nozzle_type": "stainless_steel",
        "energy_kwh": 0.214,
        "filament_cost": 0.85,
        "power_cost": 0.05,
        "total_cost": 0.9,
        "cover": "",
        "trays": [{"label": "Tray 1", "name": "Green", "type": types,
                   "color": "#00AE42", "weight": 42.5, "price": 20.0, "cost": 0.85}],
        "filament_type": types,
    }


def edit_for(row, **changes):
    """A card payload for one row: sensor shape plus the identity key."""
    edit = {
        "orig_ts": row["timestamp"], "ts": row["timestamp"], "job": row["job"],
        "time": row["print_time"], "mins": row["print_time_min"],
        "layers": row["layers"], "weight": row["weight_g"], "length": row["length_m"],
        "nozzle": row["nozzle_size"], "nozzle_type": row["nozzle_type"],
        "kwh": row["energy_kwh"], "f_cost": row["filament_cost"],
        "p_cost": row["power_cost"], "cost": row["total_cost"],
        "cover": row["cover"], "trays": row["trays"], "types": row["filament_type"],
    }
    edit.update(changes)
    return edit


def test_job_round_trip_carries_the_filament_type(store):
    store.append_job(job_row("2026-08-07 10:00:00", types="PLA Basic, PETG HF"))
    rows = store.read_jobs()
    assert rows[0]["types"] == "PLA Basic, PETG HF"
    assert rows[0]["trays"][0]["type"] == "PLA Basic, PETG HF"


def test_finish_estimate_round_trips_and_edits_carry_it(store):
    row = job_row("2026-08-07 10:12:00")
    row["finish_estimate"] = "2026-08-07 10:00:00"
    store.append_job(row)
    assert store.read_jobs()[0]["finish_est"] == "2026-08-07 10:00:00"

    # A card edit names it in the sensor's shape and it lands back in the file.
    store.update_jobs([edit_for(row, finish_est="2026-08-07 09:58:00")])
    assert store.read_jobs()[0]["finish_est"] == "2026-08-07 09:58:00"

    # Rows from before the column read as blank, not as an error.
    plain = job_row("2026-08-07 11:00:00")
    store.append_job(plain)
    assert store.read_jobs()[1]["finish_est"] == ""


def test_appending_to_an_old_header_upgrades_the_file(store, tmp_path):
    # A file from before filament_type existed: narrower header, one row.
    old_fields = JOB_FIELDS[:-1]
    with open(store.jobs_path, "w", encoding="utf-8", newline="") as handle:
        handle.write(",".join(old_fields) + "\n")
        handle.write("2026-08-01 09:00:00,Old job,1h 0min,60,100,10,3,0.4,steel,0.1,0.2,0.05,0.25,,[]\n")

    store.append_job(job_row("2026-08-07 10:00:00"))

    rows = store.read_jobs()
    assert len(rows) == 2, "the pre-upgrade row survives"
    assert rows[0]["job"] == "Old job" and rows[0]["types"] == ""
    assert rows[1]["types"] == "PLA Basic", "the new column is readable, not dropped"


def test_update_jobs_edits_in_place_and_spares_the_rest(store):
    for hour in ("10", "11", "12"):
        store.append_job(job_row(f"2026-08-07 {hour}:00:00", job=f"Job {hour}"))

    edit = edit_for(job_row("2026-08-07 11:00:00"), job="Renamed", cost=1.5)
    assert store.update_jobs([edit]) == 1

    rows = store.read_jobs()
    assert [r["job"] for r in rows] == ["Job 10", "Renamed", "Job 12"]
    assert rows[1]["cost"] == 1.5
    assert rows[0]["cost"] == 0.9 and rows[2]["cost"] == 0.9, "untouched rows keep their values"


def test_update_jobs_matches_by_original_timestamp(store):
    store.append_job(job_row("2026-08-07 10:00:00"))
    edit = edit_for(job_row("2026-08-07 10:00:00"), ts="2026-08-07 10:30:00")
    store.update_jobs([edit])
    assert store.read_jobs()[0]["ts"] == "2026-08-07 10:30:00"

    # A blanked timestamp falls back to the original instead of deleting the row.
    edit2 = edit_for(job_row("2026-08-07 10:30:00"), ts="")
    store.update_jobs([edit2])
    assert store.read_jobs()[0]["ts"] == "2026-08-07 10:30:00"


def test_update_jobs_refuses_a_row_the_file_no_longer_has(store, tmp_path):
    store.append_job(job_row("2026-08-07 10:00:00"))
    stranger = edit_for(job_row("2026-08-07 23:59:59"))
    with pytest.raises(LookupError):
        store.update_jobs([stranger])
    assert store.read_jobs()[0]["job"] == "Benchy", "a refused save writes nothing"
    assert not (tmp_path / "jobs.csv.bak").exists()


def test_update_jobs_pairs_duplicate_timestamps_in_order(store):
    store.append_job(job_row("2026-08-07 10:00:00", job="First"))
    store.append_job(job_row("2026-08-07 10:00:00", job="Second"))
    edits = [
        edit_for(job_row("2026-08-07 10:00:00"), job="First edited"),
        edit_for(job_row("2026-08-07 10:00:00"), job="Second edited"),
    ]
    store.update_jobs(edits)
    assert [r["job"] for r in store.read_jobs()] == ["First edited", "Second edited"]


def test_update_jobs_deletes_a_matched_row(store):
    for hour in ("10", "11", "12"):
        store.append_job(job_row(f"2026-08-07 {hour}:00:00", job=f"Job {hour}"))

    assert store.update_jobs([{"orig_ts": "2026-08-07 11:00:00", "delete": True}]) == 1

    rows = store.read_jobs()
    assert [r["job"] for r in rows] == ["Job 10", "Job 12"]
    assert rows[0]["cost"] == 0.9, "the survivors keep their values"


def test_update_jobs_mixes_edits_and_deletions(store):
    store.append_job(job_row("2026-08-07 10:00:00", job="Keep"))
    store.append_job(job_row("2026-08-07 11:00:00", job="Drop"))
    store.update_jobs([
        edit_for(job_row("2026-08-07 10:00:00"), job="Kept and renamed"),
        {"orig_ts": "2026-08-07 11:00:00", "delete": True},
    ])
    assert [r["job"] for r in store.read_jobs()] == ["Kept and renamed"]


def test_a_failed_job_round_trips_its_columns(store):
    row = job_row("2026-08-07 10:00:00", job="Died at layer 30")
    row["layers_done"] = 30.0
    row["status"] = "failed"
    store.append_job(row)
    read = store.read_jobs()[0]
    assert read["layers_done"] == 30.0
    assert read["status"] == "failed"


def test_rows_from_before_the_status_column_read_as_successes(store):
    store.append_job(job_row("2026-08-07 10:00:00"))
    read = store.read_jobs()[0]
    assert read["status"] == "success"
    assert read["layers_done"] == 0.0


@pytest.mark.parametrize(
    ("value", "expected"),
    [("failed", "failed"), ("FAILED", "failed"), ("", "success"),
     (None, "success"), ("done", "success")],
)
def test_status_is_lenient_like_the_disabled_column(value, expected):
    assert job_status(value) == expected


def test_service_row_schemas_name_every_sensor_field(store):
    """The write_jobs and add_job schemas use REMOVE_EXTRA, so any read_jobs
    key they forget to name is stripped on save and the CSV mapper blanks it —
    exactly how finish_est went missing. Every sensor-shape key must survive."""
    from custom_components.bambu_costs import _ADD_JOB_ROW_SCHEMA, _JOB_ROW_SCHEMA

    row = job_row("2026-08-07 10:12:00")
    row["finish_estimate"] = "2026-08-07 10:00:00"
    store.append_job(row)
    sensor_row = store.read_jobs()[0]

    edit = dict(sensor_row, orig_ts=sensor_row["ts"])
    kept = _JOB_ROW_SCHEMA(edit)
    assert set(sensor_row) <= set(kept), f"write_jobs drops {set(sensor_row) - set(kept)}"
    assert kept["finish_est"] == "2026-08-07 10:00:00"

    added = _ADD_JOB_ROW_SCHEMA(dict(sensor_row))
    assert set(sensor_row) <= set(added), f"add_job drops {set(sensor_row) - set(added)}"


def test_the_tag_schema_names_every_sensor_field(store):
    """write_tags whitelists keys with REMOVE_EXTRA: any read_tags key it does
    not name is stripped on a card save — which is how a mark can vanish."""
    from custom_components.bambu_costs import _TAG_SCHEMA

    row = tag("AAA", serial_2="BBB")
    row["external"] = True
    row["tray_uuid"] = "UUID-ONE"
    row["remaining_g"] = "710"
    store.write_tags([row])
    sensor_row = store.read_tags()[0]
    kept = _TAG_SCHEMA(dict(sensor_row))
    assert set(sensor_row) <= set(kept), f"write_tags drops {set(sensor_row) - set(kept)}"
    assert kept["external"] is True


def test_one_spool_at_a_time_is_external(store):
    store.write_tags([tag("AAA", serial_2="BBB"), tag("BBB", serial_2="AAA"), tag("CCC")])
    assert store.set_external("bbb") == 2, "both rows of the pair take the mark"
    assert [t["external"] for t in store.read_tags()] == [True, True, False]

    # Declaring another spool moves the mark; nothing is ever doubly external.
    assert store.set_external("CCC") == 3
    assert [t["external"] for t in store.read_tags()] == [False, False, True]
    assert store.set_external("CCC") == 0, "re-declaring the same spool writes nothing"

    # An empty serial clears it; the column survives a round trip as text.
    assert store.set_external("") == 1
    assert not any(t["external"] for t in store.read_tags())


def test_the_job_count_is_the_whole_file_not_the_window(store):
    for i in range(203):
        store.append_job(job_row(f"2026-08-{1 + i // 24:02d} {i % 24:02d}:00:00", job=f"Job {i}"))
    assert len(store.read_jobs()) == 200, "the cards get a window"
    assert store.count_jobs() == 203, "the sensor must still see every row"


def test_the_external_mark_survives_a_round_trip(store):
    row = tag("AAA")
    row["external"] = True
    store.write_tags([row, tag("BBB")])
    rows = store.read_tags()
    assert [t["external"] for t in rows] == [True, False]
    # A card save sends the rows back in the sensor's shape, mark included.
    store.write_tags(rows)
    assert [t["external"] for t in store.read_tags()] == [True, False]


# ── a dual-hotend printer's second holder (dual_nozzle.py asks for it) ───────
def test_a_second_holders_mark_is_a_column_only_when_asked_for(store):
    from custom_components.bambu_costs.storage import TAG_FIELDS

    row = tag("AAA")
    row["external_2"] = True
    store.write_tags([row])
    with open(store.tags_path, encoding="utf-8") as handle:
        assert handle.readline().strip().split(",") == TAG_FIELDS, \
            "any other printer's file is what it always was"
    assert "external_2" not in store.read_tags()[0]

    store.extra_tag_flags = ("external_2",)
    store.write_tags([row, tag("BBB")])
    with open(store.tags_path, encoding="utf-8") as handle:
        assert handle.readline().strip().split(",") == [*TAG_FIELDS, "external_2"]
    rows = store.read_tags()
    assert [t["external_2"] for t in rows] == [True, False]
    # A card save sends the rows back in the sensor's shape, mark included.
    store.write_tags(rows)
    assert [t["external_2"] for t in store.read_tags()] == [True, False]
    # A file from before the column existed reads as nothing marked.
    store.extra_tag_flags = ()
    store.write_tags(rows)
    store.extra_tag_flags = ("external_2",)
    assert [t["external_2"] for t in store.read_tags()] == [False, False]


def test_the_tag_schema_keeps_the_second_holders_mark(store):
    from custom_components.bambu_costs import _TAG_SCHEMA

    store.extra_tag_flags = ("external_2",)
    row = tag("AAA")
    row["external_2"] = True
    store.write_tags([row])
    sensor_row = store.read_tags()[0]
    kept = _TAG_SCHEMA(dict(sensor_row))
    assert set(sensor_row) <= set(kept), f"write_tags drops {set(sensor_row) - set(kept)}"
    assert kept["external_2"] is True


def test_a_spool_sits_on_one_holder_at_a_time(store):
    marks = ("external", "external_2")
    store.extra_tag_flags = ("external_2",)
    store.write_tags([tag("AAA", serial_2="BBB"), tag("BBB", serial_2="AAA"), tag("CCC")])

    def held():
        return [(t["external"], t["external_2"]) for t in store.read_tags()]

    assert store.set_holder("bbb", "external_2", marks) == 2, "both rows of the pair"
    assert held() == [(False, True), (False, True), (False, False)]
    assert store.set_holder("CCC", "external", marks) == 1
    assert held() == [(False, True), (False, True), (True, False)], "the other holder keeps its spool"

    # Moving a spool to the other holder takes it off the one it was on, and
    # whatever was on the holder it moves to makes way.
    assert store.set_holder("CCC", "external_2", marks) == 3
    assert held() == [(False, False), (False, False), (False, True)]
    assert store.set_holder("CCC", "external_2", marks) == 0, "re-declaring writes nothing"

    # An empty serial clears that holder, and only that one.
    assert store.set_holder("AAA", "external", marks) == 2
    assert store.set_holder("", "external_2", marks) == 1
    assert held() == [(True, False), (True, False), (False, False)]


# ── the backlog: spools bought and not opened yet ────────────────────────────
def test_the_backlog_round_trips_and_keeps_its_ids(store):
    import os

    from custom_components.bambu_costs.storage import BACKLOG_FIELDS

    assert store.read_backlog() == [], "no file yet is an empty backlog"
    written = store.write_backlog([
        {"filament": "  Bambu  PETG Matte ", "color_code": "ffffffff",
         "color_name": "White (30106)", "quantity": "3"},
        {"filament": "Bambu PLA Basic", "color_code": "", "quantity": 2.0, "note": "any colour"},
        {"filament": "", "quantity": 5},
        {"id": "keepme", "filament": "SUNLU PETG Basic", "color_code": "#d6001c", "quantity": -4},
    ])
    assert written == 3, "a line that names no product is dropped"
    rows = store.read_backlog()
    assert [(r["filament"], r["color_code"], r["quantity"]) for r in rows] == [
        ("Bambu PETG Matte", "#FFFFFF", 3),
        ("Bambu PLA Basic", "", 2),
        ("SUNLU PETG Basic", "#D6001C", 0),
    ], "a blank colour stays blank (any colour), and a count never goes below nothing"
    ids = [r["id"] for r in rows]
    assert ids[2] == "keepme" and len(set(ids)) == 3 and all(ids)
    with open(store.backlog_path, encoding="utf-8") as handle:
        assert handle.readline().strip().split(",") == BACKLOG_FIELDS

    # Saved again in the sensor's shape, every line is still the same line.
    store.write_backlog(rows)
    assert [r["id"] for r in store.read_backlog()] == ids
    assert os.path.exists(store.backlog_path + ".bak")

    # Two lines claiming one id, or an id no button could carry, get new ones.
    store.write_backlog([
        {"id": "same", "filament": "A"},
        {"id": "same", "filament": "B"},
        {"id": "bad id::x", "filament": "C"},
    ])
    ids = [r["id"] for r in store.read_backlog()]
    assert ids[0] == "same" and len(set(ids)) == 3 and "bad id::x" not in ids


def test_a_hand_made_backlog_gets_ids_that_hold(store):
    with open(store.backlog_path, "w", encoding="utf-8", newline="") as handle:
        handle.write("id,filament,color_code,color_name,quantity,note\n")
        handle.write(",Bambu PLA Basic,#00AE42,Green,2,\n")
        handle.write(",Bambu PLA Basic,#00AE42,Green,1,a second lot\n")
    first = store.read_backlog()
    assert [r["id"] for r in store.read_backlog()] == [r["id"] for r in first]
    assert len({r["id"] for r in first}) == 2, "two lines alike are still two lines"
    assert store.adjust_backlog(first[1]["id"], -1)["quantity"] == 0
    assert [(r["id"], r["quantity"]) for r in store.read_backlog()] == [
        (first[0]["id"], 2), (first[1]["id"], 0)], "the ids are stored now"


def test_a_backlog_count_stops_at_nothing(store):
    store.write_backlog([{"id": "pla", "filament": "Bambu PLA Basic", "quantity": 2}])
    assert [store.adjust_backlog("pla", -1)["quantity"] for _ in range(3)] == [1, 0, 0]
    assert store.adjust_backlog("pla", 3)["quantity"] == 3
    assert store.adjust_backlog("gone", -1) is None
    assert store.read_backlog()[0]["quantity"] == 3


def _lines(*specs):
    return [
        {"id": f"l{i}", "filament": name, "color_code": colour, "color_name": "", "quantity": count}
        for i, (name, colour, count) in enumerate(specs)
    ]


def test_a_new_spool_is_matched_to_its_backlog_line():
    from custom_components.bambu_costs.storage import backlog_matches

    backlog = _lines(
        ("Bambu PETG Matte", "#FFFFFF", 3),
        ("Bambu PETG Matte", "#000000", 2),
        ("SUNLU PETG Basic", "#FFFFFF", 1),
        ("bambu petg matte", "", 4),
        ("Bambu PETG Matte", "#FFFFFF", 0),
    )
    found = backlog_matches(backlog, "Bambu PETG Matte", "#ffffffff", "PETG")
    assert [(m["id"], m["exact"]) for m in found] == [("l0", True), ("l3", True)], \
        "the line in its colour, then the any-colour line; guesses and empty lines left out"
    assert found[0]["quantity"] == 3
    # The brand is not part of the product, either way round.
    assert backlog_matches(backlog, "PETG Matte", "#000000")[0]["id"] == "l1"


def test_a_cloned_tag_is_only_ever_a_guess():
    from custom_components.bambu_costs.storage import backlog_matches

    backlog = _lines(
        ("SUNLU PETG HS Matte", "#D6001C", 1),
        ("SUNLU PETG Basic", "#D6001C", 2),
        ("SUNLU PLA Matte", "#D6001C", 5),
        ("SUNLU PETG Basic", "", 9),
    )
    # The tag was cloned from a Bambu spool, so that is the product it reports:
    # only the colour and the material can be trusted, closest name first.
    found = backlog_matches(backlog, "Bambu PETG Basic", "#D6001C", "PETG")
    assert [(m["id"], m["exact"]) for m in found] == [("l1", False), ("l0", False)]
    # Nothing to go on without a colour both sides agree on.
    assert backlog_matches(backlog, "Bambu PETG Basic", "#123456", "PETG") == []
    assert backlog_matches([], "Bambu PETG Basic", "#D6001C", "PETG") == []


def test_a_spool_is_retired_whole(store):
    store.write_tags([tag("AAA", serial_2="BBB"), tag("BBB", serial_2="AAA"), tag("CCC")])
    assert store.set_tag_disabled("bbb") == 2, "both tags of the spool"
    assert [t["disabled"] for t in store.read_tags()] == [True, True, False]
    assert store.set_tag_disabled("AAA") == 0, "already retired: nothing is written"
    assert store.set_tag_disabled("AAA", False) == 2
    assert not any(t["disabled"] for t in store.read_tags())
    assert store.set_tag_disabled("") == 0 and store.set_tag_disabled("nope") == 0


def test_a_price_is_read_the_way_a_person_types_it():
    pytest.importorskip("voluptuous")
    from custom_components.bambu_costs import _SET_PRICE_SCHEMA, _price

    for typed, price in (
        ("7,11", 7.11), ("7.11", 7.11), (" 7,11 € ", 7.11), ("€7.11", 7.11),
        ("13", 13.0), ("7,11 eur/kg", 7.11), (8, 8.0), (0, 0.0),
    ):
        assert _price(typed) == pytest.approx(price), typed
    for junk in ("", "abc", "-5", "1.234,56", "7 11", "7,11,2", True, None):
        with pytest.raises(ValueError):
            _price(junk)
    # The service takes the price as text, typed or not: reading it is its
    # own job, so that a reply it cannot read is an error a script survives.
    for given in ("99,5", "abc", 13.22):
        assert _SET_PRICE_SCHEMA({"serial": "AAA", "price": given})["price"] == str(given)


def test_the_backlog_services_take_the_sensors_shape(store):
    from custom_components.bambu_costs import (
        _ADJUST_BACKLOG_SCHEMA,
        _SET_DISABLED_SCHEMA,
        _WRITE_BACKLOG_SCHEMA,
    )

    store.write_backlog([{"filament": "Bambu PLA Basic", "color_code": "#00AE42",
                          "color_name": "Green", "quantity": 2, "note": "n"}])
    row = store.read_backlog()[0]
    kept = _WRITE_BACKLOG_SCHEMA({"rows": [dict(row, junk=1)]})["rows"][0]
    assert set(row) <= set(kept) and "junk" not in kept, "a card save drops nothing it was given"
    assert _ADJUST_BACKLOG_SCHEMA({"id": "abc"})["delta"] == -1, "a button takes one off"
    assert _ADJUST_BACKLOG_SCHEMA({"id": "abc", "delta": "2"})["delta"] == 2
    assert _SET_DISABLED_SCHEMA({"serial": "AAA"})["disabled"] is True
