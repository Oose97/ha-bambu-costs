"""The cost accounting: banking, provenance, and the power-cost cross-check.

The coordinator is instantiated bare (``__new__``) and given only the state
these methods actually touch, so the accounting is tested as it ships without
needing a running Home Assistant.
"""

from types import SimpleNamespace

import pytest

homeassistant = pytest.importorskip("homeassistant")

from custom_components.bambu_costs.coordinator import BambuCostsCoordinator


def make(power_sensors=True, price=0.23):
    c = BambuCostsCoordinator.__new__(BambuCostsCoordinator)
    c.entry = SimpleNamespace(
        title="Test",
        data={"power_sensors": ["sensor.p"] if power_sensors else [],
              "energy_sensors": []},
        options={},
        entry_id="test",
    )
    c.values = {"total_cost": 100.0}
    c.cost_total = 0.0
    c._rate = 0.0
    c._rate_since = None
    c._saw_print_start = False
    c._ended_had_start = False
    c._job_at_start = ""
    c._job_logged = False
    c._print_started_at = None
    c._print_ended_at = None
    c.last_good = None
    c.slot_memory = {}
    c.overlay = {}
    c.maintenance = False
    c.load_remaining = False
    c.finish_estimate = None
    c.external_loaded = None
    # the pieces that would need hass, pinned per test instead
    c.hass = SimpleNamespace(async_add_executor_job=lambda fn, *a: fn(*a))
    c.async_update_listeners = lambda: None
    c.accrue_cost = lambda now=None: None
    c.energy_now = lambda: 0.0
    c.electricity_price = lambda: (price, "number")
    c._state = lambda key: "Job"
    return c


def log_job(c, filament, power):
    """Mirror the service's total update."""
    addition = filament
    if not c.options.get("power_sensors"):
        addition += power
    c.set_value("total_cost", c.value("total_cost") + addition)


# ── banking ──────────────────────────────────────────────────────────────────
def test_normal_job_banks_idle_stint_and_filament_once_each():
    c = make()
    c.cost_total = 0.30
    c.mark_print_start(new_job=True)
    c.cost_total = 0.55
    c.mark_print_end()
    log_job(c, filament=1.0, power=0.25)
    assert c.value("total_cost") == pytest.approx(101.55)
    assert c.value("last_print_power_cost") == pytest.approx(0.25)
    assert c.value("last_idle_cost") == pytest.approx(0.30)


def test_aborted_stint_reaches_the_total_without_a_log():
    c = make()
    c.cost_total = 0.10
    c.mark_print_start(new_job=True)
    c.cost_total = 0.1023
    c.mark_print_end()               # abort: nothing will log this
    c.cost_total = 0.15
    c.mark_print_start(new_job=True)
    assert c.value("total_cost") == pytest.approx(100.15)
    assert c.value("last_idle_cost") == pytest.approx(0.0477)


def test_jam_recovery_banks_power_exactly_once():
    c = make()
    c.mark_print_start(new_job=True)
    c.cost_total = 0.10
    c.mark_print_end()               # failed mid-print
    c.mark_print_start(new_job=False)  # recovered
    c.cost_total = 0.15
    c.mark_print_end()
    log_job(c, filament=0.50, power=0.15)
    assert c.value("total_cost") == pytest.approx(100.65)
    assert c.value("last_print_power_cost") == pytest.approx(0.15), \
        "the row reports the whole stint even though banking was split"


def test_reconnect_resync_banks_idle_and_records_no_print():
    c = make()
    c.cost_total = 0.30                      # standby accrued while away
    c.mark_print_end()                        # unavailable -> finish
    assert c.value("total_cost") == pytest.approx(100.30)
    assert c.value("last_print_power_cost") == 0.0
    assert c.value("cost_at_print_end") == pytest.approx(0.30)


def test_idle_window_survives_a_reconnect_resync():
    """A restart mid-idle must not truncate the idle figure.

    The resync moves the banking marker — that is what stops double
    counting — but the idle window is measured off its own marker, set only
    when a print really ends, so the figure spans the whole window.
    """
    c = make()
    c.mark_print_start(new_job=True)
    c.cost_total = 0.10
    c.mark_print_end()                # idle window opens at 0.10
    c.cost_total = 0.20
    c._saw_print_start = False
    c.mark_print_end()                # reconnect resync mid-idle
    c.cost_total = 0.25
    c.mark_print_start(new_job=True)
    assert c.value("last_idle_cost") == pytest.approx(0.15), \
        "the whole window, not just the post-resync segment"
    assert c.value("total_cost") == pytest.approx(100.25), \
        "and still every cent banked exactly once"


def test_resync_flapping_banks_each_stretch_once():
    c = make()
    for step in (0.10, 0.20, 0.30):
        c.cost_total = step
        c._saw_print_start = False
        c.mark_print_end()
    assert c.value("total_cost") == pytest.approx(100.30)


# ── power cost for a logged job ──────────────────────────────────────────────
def test_integral_kept_after_the_listener_consumed_the_flag():
    c = make()
    c.mark_print_start(new_job=True)
    c.cost_total = 0.0465
    c.mark_print_end()               # clears the running flag before log_job
    assert c.power_cost_for_job(0.2141, 76.0) == pytest.approx(0.0465)


def test_counter_overrides_a_reporting_gap():
    c = make()
    c.mark_print_start(new_job=True)
    c.cost_total = 0.0165            # plug dropped off mid-print
    c.mark_print_end()
    assert c.power_cost_for_job(0.8372, 376.0) == pytest.approx(0.8372 * 0.23)


def test_phantom_finish_stays_metered():
    c = make()
    c.cost_total = 0.30
    c.mark_print_end()               # resync — no job ended
    assert c.power_cost_for_job(0.10, 60.0) == pytest.approx(0.10 * 0.23)


def test_discontinuity_guard_rejects_impossible_deltas():
    c = make()
    c.mark_print_start(new_job=True)
    c.cost_total = 0.0733
    c.mark_print_end()
    # repointed energy sensors: tens of kWh over a normal print
    assert c.power_cost_for_job(92.21, 376.0) == pytest.approx(0.0733)


def test_without_power_sensors_the_estimate_is_used():
    c = make(power_sensors=False)
    assert c.power_cost_for_job(0.8372, 376.0) == pytest.approx(0.8372 * 0.23)


# ── self-logging ─────────────────────────────────────────────────────────────
def test_resync_and_real_end_are_distinguishable():
    c = make()
    c.cost_total = 0.30
    assert c.mark_print_end() is None, "resync: nothing was running"
    c.mark_print_start(new_job=True)
    c.cost_total = 0.35
    assert c.mark_print_end() == pytest.approx(0.05), "a real end returns the stint"


def test_session_power_cost_follows_the_running_print():
    """The live session sensor: the integral while running, the last print's
    figure once it ends — never the idle accruing after the finish."""
    c = make()
    assert c.print_running is False
    c.mark_print_start(new_job=True)
    assert c.print_running is True
    c.cost_total = 0.04
    assert c.spend_since("cost_at_print_start") == pytest.approx(0.04)
    c.mark_print_end()
    assert c.print_running is False
    assert c.value("last_print_power_cost") == pytest.approx(0.04)
    c.cost_total = 0.09   # idle after the finish must not leak into the figure
    assert c.value("last_print_power_cost") == pytest.approx(0.04)


def test_print_minutes_measured_and_fallback():
    import datetime as dt

    c = make()
    t0 = dt.datetime(2026, 8, 6, 12, 0, tzinfo=dt.UTC)
    c.mark_print_start(new_job=True, now=t0)
    c.mark_print_end(now=t0 + dt.timedelta(minutes=76))
    assert c.print_minutes() == pytest.approx(76.0)

    # start never observed: the printer's own clocks are the fallback
    c2 = make()
    c2._state = lambda key: {
        "start_time": "2026-08-06T15:53:42+00:00",
        "end_time": "2026-08-06T16:24:42+00:00",
    }.get(key, "Job")
    assert c2.print_minutes() == pytest.approx(31.0)

    c3 = make()
    c3._state = lambda key: None
    assert c3.print_minutes() == 0.0


def _run(coro):
    import asyncio

    return asyncio.new_event_loop().run_until_complete(coro)


def _loggable(c):
    """Stub the I/O around async_log_current_job so only the logic runs."""
    c.build_job_row = lambda overrides: {
        "timestamp": "2026-08-06 12:00:00", "filament_cost": 1.0,
        "power_cost": 0.25, "total_cost": 1.25, "weight_g": 40.0, "cover": "",
    }

    async def _noop_cover(name):
        return ""

    async def _noop_append(row):
        c.appended = getattr(c, "appended", 0) + 1

    c.async_capture_cover = _noop_cover
    c.async_append_job = _noop_append
    return c


def test_second_log_call_for_the_same_job_is_skipped():
    c = _loggable(make())
    c.mark_print_start(new_job=True)
    c.mark_print_end()

    first = _run(c.async_log_current_job())        # the integration, on finish
    second = _run(c.async_log_current_job())       # an automation, same finish
    assert first["logged"] is True
    assert second["logged"] is False
    assert c.appended == 1
    assert c.value("total_cost") == pytest.approx(101.0), "totals advanced once"

    forced = _run(c.async_log_current_job(force=True))
    assert forced["logged"] is True and c.appended == 2


def test_next_job_can_log_again():
    c = _loggable(make())
    c.mark_print_start(new_job=True)
    c.mark_print_end()
    _run(c.async_log_current_job())
    c.mark_print_start(new_job=True)               # new job resets the guard
    c.mark_print_end()
    assert _run(c.async_log_current_job())["logged"] is True
    assert c.appended == 2


def test_a_running_prints_fallback_measures_elapsed_not_the_estimate():
    """Restart mid-print: the stopwatch is gone and the printer's end-time
    sensor is its ESTIMATED finish — the fallback must read start → now, or
    a failed print drafted mid-job reports the whole planned duration."""
    import datetime as dt

    c = make()
    c._saw_print_start = True
    start = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=30)
    estimate = dt.datetime.now(dt.UTC) + dt.timedelta(hours=3)
    c._state = lambda key: {
        "start_time": start.isoformat(),
        "end_time": estimate.isoformat(),
    }.get(key, "Job")
    assert c.print_minutes() == pytest.approx(30.0, abs=0.1)


def test_print_end_snapshots_the_energy_counter():
    c = make()
    c.energy_now = lambda: 5.2
    c.mark_print_start(new_job=True)
    c.energy_now = lambda: 5.9
    c.mark_print_end()
    assert c.value("energy_at_print_start") == pytest.approx(5.2)
    assert c.value("energy_at_print_end") == pytest.approx(5.9)


def _draftable(c):
    """Pin the live reads the failed-print draft leans on."""
    c.breakdown = lambda remember=True: {
        "slots": [{"id": "a1", "label": "Tray 1", "name": "Green", "material": "PLA",
                   "filament": "Bambu PLA Basic", "color": "#00AE42",
                   "weight": 40.0, "price": 20.0, "cost": 0.8}],
        "cost": 0.8, "weight": 40.0, "weight_total": 40.0,
        "source": "slots", "restored": False,
    }
    c.print_minutes = lambda: 90.0
    c._state = lambda key: {
        "task_name": "Benchy", "layers": "70", "current_layer": "30",
        "print_length": "14.2", "nozzle_size": "0.4", "nozzle_type": "hardened_steel",
    }.get(key)
    c.entity_of = lambda key: "camera.printer" if key == "camera_entity" else None
    return c


def test_draft_prefills_from_the_running_print():
    import datetime as dt

    c = _draftable(make())
    c._saw_print_start = True
    c.cost_total = 0.30
    c.values.update({"cost_at_print_start": 0.10, "energy_at_print_start": 4.5})
    c.energy_now = lambda: 5.0
    start = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=90)
    estimate = dt.datetime.now(dt.UTC) + dt.timedelta(minutes=120)
    base = c._state
    c._state = lambda key: {
        "start_time": start.isoformat(),
        "end_time": estimate.isoformat(),
    }.get(key) or base(key)

    d = c.draft_job()
    assert d["running"] is True and d["has_camera"] is True
    assert d["mins_planned"] == pytest.approx(210.0, abs=0.1), \
        "start to estimated finish — the plan the form shows the ran-time against"
    row = d["row"]
    assert row["status"] == "failed"
    assert row["layers"] == 70.0 and row["layers_done"] == 30.0
    assert row["kwh"] == pytest.approx(0.5)
    assert row["p_cost"] == pytest.approx(0.20), "the stint's own integral"
    assert row["f_cost"] == pytest.approx(0.8), "the plan — the card scales it"
    assert row["cost"] == pytest.approx(1.0)
    assert row["mins"] == pytest.approx(90.0) and row["time"] == "1h 30min"
    assert row["trays"][0]["type"] == "Bambu PLA Basic"
    assert row["types"] == "PLA Basic"


def test_draft_for_the_idle_printer_uses_the_closed_markers():
    c = _draftable(make())
    c.values.update({
        "last_print_power_cost": 0.25,
        "energy_at_print_start": 4.8,
        "energy_at_print_end": 5.2,
    })
    c.energy_now = lambda: 6.0  # standby kept counting after the failure

    d = c.draft_job()
    assert d["running"] is False
    assert d["row"]["p_cost"] == pytest.approx(0.25)
    assert d["row"]["kwh"] == pytest.approx(0.4), "post-failure standby stays out"

    # An entry from before the closing marker existed falls back to the
    # counter, standby included — a prefill beats a zero.
    c.values["energy_at_print_end"] = 0.0
    assert c.draft_job()["row"]["kwh"] == pytest.approx(1.2)


def test_maintenance_mode_logs_electricity_only():
    """An upkeep run bills its power and nothing else — no filament figures,
    no picture, and the name says what it was."""
    c = _loggable_row(make())
    c.maintenance = True
    c.overlay = {"job": "Edited mid-print", "f_cost": 0.5}  # outranked too

    row = c.build_job_row({})
    assert row["job"] == "Maintenance"
    assert row["filament_cost"] == 0.0 and row["weight_g"] == 0.0
    assert row["trays"] == [] and row["filament_type"] == ""
    assert row["layers"] == 0.0 and row["length_m"] == 0.0
    assert row["nozzle_size"] == "" and row["nozzle_type"] == ""
    assert row["energy_kwh"] >= 0.0
    assert row["power_cost"] == pytest.approx(0.05)
    assert row["total_cost"] == pytest.approx(0.05), "electricity is the whole bill"


def test_maintenance_mode_skips_the_cover():
    c = _loggable(make())
    c.maintenance = True
    captures = []

    async def _capture(name, sources=None):
        captures.append(name)
        return "cover.jpg"

    c.async_capture_cover = _capture
    c.mark_print_start(new_job=True)
    c.mark_print_end()
    result = _run(c.async_log_current_job())
    assert result["logged"] is True
    assert captures == [], "no screenshot in maintenance mode"


def test_maintenance_off_logs_normally():
    c = _loggable_row(make())
    c.maintenance = False
    row = c.build_job_row({})
    assert row["job"] == "Job"
    assert row["filament_cost"] == pytest.approx(0.8)


def test_overlay_edits_win_when_the_job_is_logged():
    c = _loggable_row(make())
    c.overlay = {
        "job": "Renamed mid-print",
        "f_cost": 0.5,
        "trays": {"0": {"price": 12.5, "cost": 0.5}},
    }
    row = c.build_job_row({})
    assert row["job"] == "Renamed mid-print"
    assert row["filament_cost"] == 0.5
    assert row["trays"][0]["price"] == 12.5
    assert row["total_cost"] == pytest.approx(0.5 + row["power_cost"]), \
        "the total follows the edited filament plus the measured power"


def test_explicit_overrides_outrank_the_overlay():
    c = _loggable_row(make())
    c.overlay = {"job": "From the card", "f_cost": 0.5}
    row = c.build_job_row({"job": "From the service", "filament_cost": 0.9})
    assert row["job"] == "From the service"
    assert row["filament_cost"] == 0.9


def test_a_new_job_clears_the_overlay_and_a_resume_keeps_it():
    c = make()
    written = []
    c.store = SimpleNamespace(write_overlay=written.append)
    c.overlay = {"job": "Edited"}
    c.mark_print_start(new_job=False)
    assert c.overlay == {"job": "Edited"}, "a resume is the same job continuing"
    c.mark_print_start(new_job=True)
    assert c.overlay == {}
    assert written == [{}], "the cleared overlay reaches the disk too"


def test_draft_carries_the_overlay_into_the_forms():
    c = _draftable(make())
    c.values.update({"last_print_power_cost": 0.25})
    c.overlay = {"job": "Edited name", "f_cost": 0.5}
    row = c.draft_job()["row"]
    assert row["job"] == "Edited name"
    assert row["f_cost"] == 0.5
    assert row["cost"] == pytest.approx(0.75)


def _planned(c, planned_minutes):
    import datetime as dt

    start = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    end = start + dt.timedelta(minutes=planned_minutes)
    base = c._state
    c._state = lambda key: {
        "start_time": start.isoformat(),
        "end_time": end.isoformat(),
    }.get(key) or base(key)
    return c


def test_prediction_extrapolates_from_the_prints_own_rate():
    c = _planned(_draftable(make()), 210)
    c._saw_print_start = True
    c.cost_total = 0.30
    c.values.update({"cost_at_print_start": 0.10, "energy_at_print_start": 4.5})
    c.energy_now = lambda: 5.0

    d = c.draft_job()  # 90 of 210 minutes, 0.20 spent
    assert d["p_cost_predicted"] == pytest.approx(0.20 / (90 / 210), abs=1e-3)
    assert d["cost_predicted"] == pytest.approx(0.8 + d["p_cost_predicted"], abs=1e-3)


def test_early_prediction_leans_on_the_last_prints_rate():
    c = _planned(_draftable(make()), 210)
    c._saw_print_start = True
    c.print_minutes = lambda: 5.0          # under 5% of the plan
    c.cost_total = 0.101
    c.values.update({"cost_at_print_start": 0.10, "energy_at_print_start": 4.5})
    c.energy_now = lambda: 5.0
    c.data = {"jobs": [{"mins": 76.0, "p_cost": 0.05}]}

    d = c.draft_job()
    assert d["p_cost_predicted"] == pytest.approx(0.05 / 76.0 * 210, abs=1e-3), \
        "the last print's measured rate, scaled to this plan"

    # With no history at all the floor is what the meter already shows.
    c.data = {"jobs": []}
    assert c.draft_job()["p_cost_predicted"] == pytest.approx(0.001)


def test_no_plan_means_no_prediction():
    c = _draftable(make())
    c._saw_print_start = True
    c.cost_total = 0.30
    c.values.update({"cost_at_print_start": 0.10})
    assert c.draft_job()["cost_predicted"] == 0.0


def test_update_overlay_merges_and_clears():
    import asyncio

    c = make()
    c._overlay_lock = asyncio.Lock()
    written = []

    async def _exec(fn, *args):
        return fn(*args)

    c.hass = SimpleNamespace(async_add_executor_job=_exec)
    c.store = SimpleNamespace(write_overlay=written.append)

    _run(c.async_update_overlay({"job": "A", "trays": {"0": {"price": 10.0}}}))
    _run(c.async_update_overlay({"trays": {"0": {"cost": 0.4}, "1": {"weight": 5.0}}}))
    assert c.overlay["job"] == "A"
    assert c.overlay["trays"]["0"] == {"price": 10.0, "cost": 0.4}, \
        "tray patches merge per slot instead of replacing each other"
    assert c.overlay["trays"]["1"] == {"weight": 5.0}

    out = _run(c.async_update_overlay(None, clear=True))
    assert c.overlay == {} and out == {"edited": []}
    assert written[-1] == {}


def _loggable_row(c):
    """Live reads pinned so build_job_row runs bare, like the logger uses it."""
    c.breakdown = lambda remember=True: {
        "slots": [{"id": "a1", "label": "Tray 1", "name": "Green", "material": "PLA",
                   "filament": "Bambu PLA Basic", "color": "#00AE42",
                   "weight": 40.0, "price": 20.0, "cost": 0.8}],
        "cost": 0.8, "weight": 40.0, "weight_total": 40.0,
        "source": "slots", "restored": False,
    }
    c.print_minutes = lambda: 76.0
    c.power_cost_for_job = lambda kwh, minutes: 0.05
    return c


def test_add_job_appends_verbatim_and_leaves_the_guard_alone():
    c = make()
    captured = []

    async def _append(row):
        captured.append(row)

    c.async_append_job = _append
    c.entity_of = lambda key: None

    out = _run(c.async_add_job(
        {"ts": "2026-08-07 14:00:00", "job": "Died at 30", "weight": 12.5,
         "f_cost": 0.25, "p_cost": 0.05, "cost": 0.3, "layers": 70,
         "layers_done": 30, "status": "failed", "trays": []},
        capture_cover=True, update_totals=True,
    ))

    assert out["logged"] is True
    assert captured[0]["status"] == "failed"
    assert captured[0]["layers_done"] == 30.0
    assert c._job_logged is False, "the running job's own auto-log must survive"
    assert c.value("total_cost") == pytest.approx(100.25), \
        "filament only — electricity is banked live, aborts included"
    assert c.value("total_filament_used") == pytest.approx(12.5)


def test_add_job_stamps_a_blank_timestamp():
    c = make()
    captured = []

    async def _append(row):
        captured.append(row)

    c.async_append_job = _append
    c.entity_of = lambda key: None

    _run(c.async_add_job({"job": "No ts"}, capture_cover=False))
    assert captured[0]["timestamp"], "a blank timestamp would make the row invisible"


def test_breakdown_prefers_the_tag_librarys_filament_name():
    """The library's curated name beats the printer's echo of the tag.

    A clone-tagged SUNLU spool reads as "Bambu PETG HF" on the tray, but the
    user has named it properly in the library; the log should carry their
    name. A spool the library does not know keeps the printer's report.
    """
    from custom_components.bambu_costs.coordinator import SlotDef

    c = make()
    slot = SlotDef(attribute="AMS 1 Tray 1", label="A1", entity="sensor.tray_1")
    c.slots = [slot]
    c._attrs = lambda key: {"AMS 1 Tray 1": 10.0}
    c.data = {"tags": [{"serial": "AAA", "serial_2": "",
                        "filament": "SUNLU PETG HS Matte",
                        "color_name": "White", "cost_per_kg": 9.35}]}
    tray = {"available": True, "name": "Bambu PETG HF", "material": "PETG",
            "tag_uid": "AAA", "color": "#FFFFFF"}
    c.tray_info = lambda s: tray

    assert c.breakdown(remember=False)["slots"][0]["filament"] == "SUNLU PETG HS Matte"

    tray = {"available": True, "name": "Bambu PETG HF", "material": "PETG",
            "tag_uid": "", "color": "#FFFFFF"}
    assert c.breakdown(remember=False)["slots"][0]["filament"] == "Bambu PETG HF"


def _one_tagged_slot(c):
    """One slot, one library spool, the tray under the test's control."""
    from custom_components.bambu_costs.coordinator import SlotDef

    slot = SlotDef(attribute="AMS 1 Tray 1", label="A1", entity="sensor.tray_1")
    c.slots = [slot]
    c._attrs = lambda key: {"AMS 1 Tray 1": 40.0}
    c.data = {"tags": [{"serial": "AAA", "serial_2": "", "filament": "Bambu PLA Basic",
                        "color_name": "Jade White (10100)", "color_code": "#FFFFFF",
                        "cost_per_kg": 13.22}]}
    c.tray_info = lambda s: c._tray
    c._tray = {"available": True, "empty": False, "name": "Bambu PLA Basic",
               "material": "PLA", "tag_uid": "AAA", "color": "#FFFFFF"}
    return c


def test_a_spool_running_out_mid_print_keeps_what_it_was_printed_with():
    """The AMS reads no tag on the replacement, so the slot goes anonymous
    while the same job prints. It must keep costing what it started with."""
    c = _one_tagged_slot(make())
    c.mark_print_start(new_job=True)

    row = c.breakdown()["slots"][0]
    assert row["price"] == 13.22 and row["price_source"] == "tag"

    # Ran out; the user drops in a bare spool the AMS cannot read.
    c._tray = {"available": True, "empty": False, "name": None,
               "material": None, "tag_uid": "0000000000000000", "color": None}

    row = c.breakdown()["slots"][0]
    assert row["price"] == 13.22, "still the spool the job was printed with"
    assert row["price_source"] == "remembered"
    assert row["filament"] == "Bambu PLA Basic"
    assert row["name"] == "Jade White (10100)"
    assert row["color"] == "#FFFFFF"


def test_the_memory_still_applies_when_the_job_is_logged():
    """A spool that runs out at the very end: the row is built after the
    print-end transition, and must still carry the real spool."""
    c = _one_tagged_slot(make())
    c.mark_print_start(new_job=True)
    c.breakdown()
    c.mark_print_end()
    c._tray = {"available": True, "empty": True, "name": None,
               "material": None, "tag_uid": None, "color": None}

    c.print_minutes = lambda: 60.0
    c.power_cost_for_job = lambda kwh, minutes: 0.05
    row = c.build_job_row({})
    assert row["trays"][0]["price"] == 13.22
    assert row["trays"][0]["type"] == "Bambu PLA Basic"
    assert row["filament_type"] == "PLA Basic"
    assert row["filament_cost"] == pytest.approx(40.0 / 1000 * 13.22, abs=1e-4)


def test_the_next_job_starts_from_what_is_actually_loaded():
    c = _one_tagged_slot(make())
    c.mark_print_start(new_job=True)
    c.breakdown()
    c.mark_print_end()

    c._tray = {"available": True, "empty": False, "name": None,
               "material": None, "tag_uid": "0000000000000000", "color": None}
    c.mark_print_start(new_job=True)

    row = c.breakdown()["slots"][0]
    assert row["price_source"] != "remembered", "a new job inherits nothing"
    assert row["filament"] == ""


def test_a_resume_keeps_the_memory():
    c = _one_tagged_slot(make())
    c.mark_print_start(new_job=True)
    c.breakdown()
    c._tray = {"available": True, "empty": False, "name": None,
               "material": None, "tag_uid": "0000000000000000", "color": None}
    c.mark_print_start(new_job=False)  # a pause, or a jam recovered
    assert c.breakdown()["slots"][0]["price"] == 13.22


def test_a_slot_that_never_had_a_tag_is_untouched():
    c = _one_tagged_slot(make())
    c._tray = {"available": True, "empty": False, "name": None,
               "material": None, "tag_uid": "0000000000000000", "color": None}
    c.values[c.slots[0].price_key] = 18.0
    c.mark_print_start(new_job=True)

    row = c.breakdown()["slots"][0]
    assert row["price"] == 18.0 and row["price_source"] == "slot", \
        "a generic spool still prices from its slot number"


def test_nothing_is_remembered_between_prints():
    """Off the clock the printer is not printing this job — a tag read while
    idle must not become the next job's fallback."""
    c = _one_tagged_slot(make())
    c.breakdown()  # idle: no print start observed
    assert c.slot_memory == {}


def test_loaded_spools_maps_serials_to_slot_labels():
    c = _one_tagged_slot(make())
    assert c.loaded_spools() == {"AAA": "A1"}

    # No readable tag, or no printer at all: the map claims nothing.
    c._tray = {"available": True, "empty": False, "tag_uid": "0000000000000000"}
    assert c.loaded_spools() == {}
    c._tray = {"available": False}
    assert c.loaded_spools() == {}


def test_printing_slots_lists_fed_trays_only_while_a_print_runs():
    c = _one_tagged_slot(make())
    # Idle: the leftover per-slot weights claim nothing.
    assert c.printing_slots() == []

    c.mark_print_start(new_job=True)
    assert c.printing_slots() == ["A1"]

    # A loaded slot the job does not draw from stays quiet.
    c._attrs = lambda key: {"AMS 1 Tray 1": 0.0}
    assert c.printing_slots() == []

    c._attrs = lambda key: {"AMS 1 Tray 1": 40.0}
    c.mark_print_end()
    assert c.printing_slots() == []


def test_load_remaining_takes_tray_percent_as_grams_of_a_kilo():
    import asyncio

    c = _one_tagged_slot(make())
    c._tray["remain"] = 71
    calls = []
    c.store = SimpleNamespace(
        set_remaining=lambda serial, grams: calls.append((serial, grams)) or 1
    )

    async def _refresh():
        return None

    c.async_request_refresh = _refresh

    # The factory's executor stub is synchronous; this path awaits it.
    async def _job(fn, *a):
        return fn(*a)

    c.hass.async_add_executor_job = _job

    def apply():
        # A fresh lock per run: asyncio primitives bind to their first loop.
        c._tag_write_lock = asyncio.Lock()
        return asyncio.run(c.async_apply_load_remaining(c.slots[0]))

    # No inventory sensor: the tray's % is the only figure, taken always.
    assert apply() == 710.0
    assert calls == [("AAA", 710.0)]

    # With an inventory configured it is opt-in via the switch.
    c.entry.options = {"filament_inventory": "sensor.inv"}
    assert apply() is None
    c.load_remaining = True
    assert apply() == 710.0

    # A tray that does not know (-1, or no attribute) stays silent.
    c._tray["remain"] = -1
    assert apply() is None
    del c._tray["remain"]
    assert apply() is None


def test_external_spool_report_keeps_the_last_known_answer():
    c = make()
    # No sensor configured: nothing to gate on, whatever was observed.
    assert c.external_spool_loaded is None
    c.entry.options = {"external_spool": "sensor.ext"}
    assert c.external_spool_loaded is False, "configured but never read: not loaded"

    assert c.observe_external_spool("?") is False
    assert c.observe_external_spool("Generic PETG") is True
    assert c.external_spool_loaded is True
    # The printer going off is not the spool coming off.
    assert c.observe_external_spool("unavailable") is True
    assert c.observe_external_spool("unknown") is True
    assert c.observe_external_spool("") is True
    assert c.observe_external_spool("Empty") is False
    assert c.observe_external_spool("?") is False


def test_finish_estimate_is_pinned_at_the_first_valid_reading():
    from datetime import datetime, timezone

    c = make()
    utc = timezone.utc
    # At the start transition the end-time sensor still shows the previous
    # job's finish — in the past, so nothing is pinned yet.
    ends = {"end_time": datetime(2026, 8, 7, 9, 30, tzinfo=utc)}
    c._ts = lambda key: ends.get(key)
    c.mark_print_start(now=datetime(2026, 8, 7, 10, 0, tzinfo=utc), new_job=True)
    assert c.finish_estimate is None

    ends["end_time"] = datetime(2026, 8, 7, 12, 15, tzinfo=utc)
    assert c.capture_finish_estimate() == "2026-08-07 12:15:00"

    # The printer re-estimates as it goes; the first reading is the plan.
    ends["end_time"] = datetime(2026, 8, 7, 12, 40, tzinfo=utc)
    assert c.capture_finish_estimate() == "2026-08-07 12:15:00"
    assert _loggable_row(c).build_job_row({})["finish_estimate"] == "2026-08-07 12:15:00"

    # The next job starts clean.
    c.mark_print_end(now=datetime(2026, 8, 7, 12, 30, tzinfo=utc))
    c.mark_print_start(now=datetime(2026, 8, 7, 13, 0, tzinfo=utc), new_job=True)
    assert c.finish_estimate is None


def test_external_row_is_named_and_priced_from_the_declared_spool():
    c = make()
    c.slots = []
    c._attrs = lambda key: {}
    c._state = lambda key: "50"  # the printer counted 50 g no slot claimed
    spool = {"serial": "EXT1", "serial_2": "", "filament": "SUNLU PETG",
             "color_name": "Black (33102)", "color_code": "#000000",
             "cost_per_kg": 12.0, "disabled": False, "external": True}
    c.data = {"tags": [spool]}

    row = c.breakdown(remember=False)["slots"][0]
    assert row["id"] == "external" and row["label"] == "External"
    assert (row["filament"], row["name"], row["color"]) == ("SUNLU PETG", "Black (33102)", "#000000")
    assert row["price"] == 12.0 and row["price_source"] == "external"
    assert row["cost"] == 50 / 1000.0 * 12.0

    # The backup price follows the declared spool, like a slot follows its tray.
    assert c.sync_slot_prices() == {"External": 12.0}
    assert c.value("default_filament_price") == 12.0
    assert c.sync_slot_prices() == {}, "already in step: nothing to write"

    # No spool declared: the row is anonymous at the default price.
    spool["external"] = False
    row = c.breakdown(remember=False)["slots"][0]
    assert row["filament"] == "" and row["price_source"] == "default"
    assert row["price"] == c.value("default_filament_price")


# ── a dual-hotend printer: everything here runs behind the dual-nozzle flag ──
_TRAYS = {"AMS 1 Tray 1": 11.62, "AMS 1 Tray 3": 13.18}
_HOLDER = {"External Spool 2": 126.26}
_DUAL_CODE = (
    "_reconciled", "_holder_row", "_job_holder", "_sync_holder_prices",
    "holders_report", "dual_state", "restore_dual_state", "observe_second_holder",
)


def _dual_hotend(dual=True, holder_slot=False):
    """An external spool on one hotend, the AMS on the other: 126.26 g in all,
    24.80 g of it from two trays. ``show`` sets what the print-weight sensor's
    attributes read at that moment — the tray list while the AMS hotend
    prints, the holder alone (carrying the whole job) while the other does."""
    from custom_components.bambu_costs.coordinator import SlotDef

    c = make()
    c.entry.options = {"dual_nozzle": True} if dual else {}
    c.slots = [SlotDef("AMS 1 Tray 1", "A1"), SlotDef("AMS 1 Tray 3", "A3")]
    if holder_slot:
        c.slots.append(SlotDef("External Spool 2", "Ext 2"))
    c.data = {"tags": []}
    c.tray_info = lambda slot: {}
    report = {}
    c._attrs = lambda key: dict(report)
    c._state = lambda key: "126.26" if key == "print_weight" else "Job"

    def show(attributes):
        report.clear()
        report.update(attributes)

    return c, show


def _split(c, **kwargs):
    return [(row["label"], round(row["weight"], 2)) for row in c.breakdown(**kwargs)["slots"]]


def _spool(serial, filament, price, **marks):
    return {"filament": filament, "color_name": filament + " colour", "color_code": "#101010",
            "serial": serial, "cost_per_kg": price, "disabled": False,
            "external": False, "external_2": False, **marks}


def test_none_of_it_runs_for_a_single_nozzle_printer():
    """Without the flag the coordinator reads the printer's report exactly as
    it always did: not one of the dual-hotend methods is reached."""
    c, show = _dual_hotend(dual=False, holder_slot=True)
    assert c.dual_nozzle is False

    def never(*args, **kwargs):
        raise AssertionError("dual-nozzle code ran for a single-nozzle printer")

    for name in _DUAL_CODE:
        setattr(c, name, never)
    c._saw_print_start = True

    show(_TRAYS)
    assert _split(c) == [("A1", 11.62), ("A3", 13.18), ("External", 101.46)]
    assert c.printing_slots() == ["A1", "A3"]
    show(_HOLDER)
    # A holder listed as a slot is an ordinary slot there, whole figure and all.
    assert _split(c) == [("Ext 2", 126.26)]
    assert c.printing_slots() == ["Ext 2"]
    assert "holder" not in c.breakdown()["slots"][0]
    c.sync_slot_prices()
    c.forget_last_breakdown()
    assert c.last_good is None


def test_a_dual_hotend_job_keeps_both_hotends_filament():
    c, show = _dual_hotend()

    show(_TRAYS)
    assert _split(c) == [("A1", 11.62), ("A3", 13.18), ("Ext R", 101.46)], \
        "not seen on a holder yet, and nothing says which: the first"
    whole = [("A1", 11.62), ("A3", 13.18), ("Ext L", 101.46)]
    show(_HOLDER)
    assert _split(c) == whole, "the trays are still part of the job"
    result = c.breakdown()
    assert result["restored"] is False, "read live, not replayed from the snapshot"
    assert result["weight"] == pytest.approx(126.26)
    assert result["source"] == "mixed"
    show(_TRAYS)
    assert _split(c) == whole, "the row stays with the holder it was seen on"

    # And when the attributes vanish altogether — a restart — the snapshot
    # that stands in is the whole job, not one hotend's half of it.
    show({})
    assert c.breakdown()["restored"] is True
    assert _split(c) == whole


def test_a_job_that_opens_on_the_holder_is_split_once_the_trays_report():
    c, show = _dual_hotend()
    show(_HOLDER)
    assert _split(c) == [("Ext L", 126.26)], "nothing else is known yet"
    assert c.breakdown()["source"] == "external"
    show(_TRAYS)
    assert _split(c) == [("A1", 11.62), ("A3", 13.18), ("Ext L", 101.46)]
    show(_HOLDER)
    assert _split(c) == [("A1", 11.62), ("A3", 13.18), ("Ext L", 101.46)]


def test_a_holder_listed_as_a_slot_is_passed_over():
    """An older setup read the holder off the attributes as a slot. On a
    dual-hotend printer it is no slot: its share is the holder's own row, and
    never the whole-job figure the printer puts on it."""
    c, show = _dual_hotend(holder_slot=True)
    whole = [("A1", 11.62), ("A3", 13.18), ("Ext L", 101.46)]
    show(_HOLDER)
    assert _split(c) == [("Ext L", 126.26)]
    show(_TRAYS)
    assert _split(c) == whole
    show(_HOLDER)
    assert _split(c) == whole

    from custom_components.bambu_costs.dual_nozzle import tray_slots

    assert [slot.label for slot in tray_slots(c.slots)] == ["A1", "A3"]


def test_a_remembered_list_that_leaves_the_holder_nothing_is_another_runs():
    """The same file printed again, this time from the external spool alone:
    name and total match the last run, but its tray list cannot be this
    run's — the holder is feeding the job, so something must be left for it."""
    c, show = _dual_hotend()
    show({"AMS 1 Tray 1": 126.26})
    assert _split(c) == [("A1", 126.26)]
    show({"External Spool": 126.26})
    assert _split(c) == [("Ext R", 126.26)]


def test_reading_the_split_does_not_remember_it():
    c, show = _dual_hotend()
    show(_TRAYS)
    assert len(_split(c, remember=False)) == 3
    show(_HOLDER)
    assert _split(c, remember=False) == [("Ext L", 126.26)]
    assert c.job_holder is None, "a read does not note the holder either"


def test_trays_keep_their_mark_while_the_other_hotend_prints():
    c, show = _dual_hotend(holder_slot=True)
    c._saw_print_start = True
    show(_TRAYS)
    c.breakdown()
    assert c.printing_slots() == ["A1", "A3"]
    show(_HOLDER)
    c.breakdown()
    assert c.printing_slots() == ["A1", "A3"]


def test_each_holder_has_its_own_spool_and_price():
    c, show = _dual_hotend()
    c.data = {"tags": [
        _spool("AAA", "PETG", 12.0, external=True),
        _spool("BBB", "PLA", 30.0, external_2=True),
    ]}
    show({"External Spool 2": 126.26})
    row = c.breakdown()["slots"][0]
    assert (row["id"], row["holder"], row["label"]) == ("external", 2, "Ext L")
    assert (row["filament"], row["price"], row["price_source"]) == ("PLA", 30.0, "external")
    assert row["cost"] == pytest.approx(126.26 / 1000 * 30.0)

    show({"External Spool": 126.26})
    row = c.breakdown()["slots"][0]
    assert (row["holder"], row["label"], row["filament"], row["price"]) == \
        (1, "Ext R", "PETG", 12.0)

    # No spool declared on the left holder: its own number prices the row,
    # and an unset number leaves it at the default.
    c.data = {"tags": [_spool("AAA", "PETG", 12.0, external=True)]}
    c.values["external_2_filament_price"] = 18.0
    show({"External Spool 2": 126.26})
    row = c.breakdown()["slots"][0]
    assert (row["filament"], row["price"], row["price_source"]) == ("", 18.0, "holder")
    c.values["external_2_filament_price"] = 0.0
    c.values["default_filament_price"] = 21.0
    row = c.breakdown()["slots"][0]
    assert (row["price"], row["price_source"]) == (21.0, "default")


def test_a_job_not_yet_seen_on_a_holder_goes_to_the_only_one_with_a_spool():
    c, show = _dual_hotend()
    show(_TRAYS)

    # Declared on the left one only.
    c.data = {"tags": [_spool("BBB", "PLA", 30.0, external_2=True)]}
    assert _split(c)[-1] == ("Ext L", 101.46)

    # What the printer reports outranks what was declared.
    c.entry.options = {"dual_nozzle": True, "external_spool": "sensor.right",
                       "external_spool_2": "sensor.left"}
    c.external_loaded, c.external_loaded_2 = True, False
    assert _split(c)[-1] == ("Ext R", 101.46)

    # Both loaded and both declared says nothing: the first, until it is seen.
    c.external_loaded_2 = True
    c.data = {"tags": [_spool("AAA", "PETG", 12.0, external=True),
                       _spool("BBB", "PLA", 30.0, external_2=True)]}
    assert _split(c)[-1] == ("Ext R", 101.46)

    # A note from another job is not this job's.
    c.job_holder = {"job": "Something else", "total": 126.26, "attribute": "External Spool 2"}
    assert _split(c)[-1] == ("Ext R", 101.46)
    c.job_holder = {"job": "Job", "total": 126.26, "attribute": "External Spool 2"}
    assert _split(c)[-1] == ("Ext L", 101.46)
    c.forget_last_breakdown()
    assert c.job_holder is None, "a new job starts without the last one's holder"


def test_the_second_holders_number_follows_its_declared_spool():
    c, _show = _dual_hotend()
    c.data = {"tags": [
        _spool("AAA", "PETG", 12.0, external=True),
        _spool("BBB", "PLA", 30.0, external_2=True),
    ]}
    assert c.sync_slot_prices() == {"External": 12.0, "Ext L": 30.0}
    assert c.value("default_filament_price") == 12.0
    assert c.value("external_2_filament_price") == 30.0
    assert c.sync_slot_prices() == {}, "already in step"


def test_the_holders_are_reported_to_the_card():
    c, _show = _dual_hotend()
    c.data = {"tags": [_spool("BBB", "PLA", 30.0, external_2=True)]}
    assert [(h["holder"], h["side"], h["chip"], h["serial"], h["loaded"])
            for h in c.holders_report()] == [
        (1, "right", "EXT R", "", None),
        (2, "left", "EXT L", "BBB", None),
    ], "no sensor configured: the chips are not gated"

    c.entry.options = {"dual_nozzle": True, "external_spool": "sensor.right",
                       "external_spool_2": "sensor.left"}
    assert [h["loaded"] for h in c.holders_report()] == [False, False], \
        "configured but never read: not loaded"
    assert c.observe_second_holder("?") is False
    assert c.observe_second_holder("Generic PLA") is True
    # The printer going away is not the spool coming off.
    assert c.observe_second_holder("unavailable") is True
    assert [h["loaded"] for h in c.holders_report()] == [False, True]
    assert c.observe_second_holder("Empty") is False


def test_the_dual_state_survives_a_restart():
    c, show = _dual_hotend()
    show(_HOLDER)
    c.breakdown()
    c.observe_second_holder("Generic PLA")
    stored = c.dual_state()
    assert stored["external_loaded_2"] is True
    assert stored["job_holder"]["attribute"] == "External Spool 2"

    fresh, show = _dual_hotend()
    fresh.restore_dual_state(stored)
    show(_TRAYS)
    assert _split(fresh)[-1] == ("Ext L", 101.46), "the job keeps its holder"

    # A live reading taken before the restore stands; junk is ignored.
    live, _show = _dual_hotend()
    live.observe_second_holder("?")
    live.restore_dual_state(stored)
    assert live.external_loaded_2 is False
    live.restore_dual_state(None)
    live.restore_dual_state("junk")


def test_a_spool_is_declared_on_a_holder_through_the_store():
    c, _show = _dual_hotend()
    import asyncio

    calls = []

    class Store:
        def set_holder(self, serial, mark, marks):
            calls.append((serial, mark, marks))
            return 1

    async def _exec(fn, *args):
        return fn(*args)

    async def _refresh():
        calls.append("refresh")

    c.store = Store()
    c._tag_write_lock = asyncio.Lock()
    c.hass.async_add_executor_job = _exec
    c.async_request_refresh = _refresh
    c.sync_slot_prices = lambda: calls.append("sync")
    assert _run(c.async_set_holder_spool("BBB", 2)) == 1
    assert calls == [("BBB", "external_2", ("external", "external_2")), "refresh", "sync"]
    del calls[:]
    assert _run(c.async_set_holder_spool("", 1)) == 1
    assert calls[0] == ("", "external", ("external", "external_2"))


def test_job_row_names_each_material_once():
    c = make()
    slots = [
        {"id": "a1", "label": "Tray 1", "name": "Green", "material": "PLA",
         "filament": "Bambu PLA Basic", "color": "#00AE42",
         "weight": 30.0, "price": 20.0, "cost": 0.6},
        {"id": "a2", "label": "Tray 2", "name": "Blue", "material": "PLA",
         "filament": "Bambu PLA Basic", "color": "#0A2989",
         "weight": 10.0, "price": 20.0, "cost": 0.2},
        {"id": "ht", "label": "HT", "name": "Black", "material": "PETG",
         "filament": "Bambu PETG HF", "color": "#000000",
         "weight": 5.0, "price": 25.0, "cost": 0.125},
    ]
    c.breakdown = lambda: {
        "slots": slots, "cost": 0.925, "weight": 45.0, "weight_total": 45.0,
        "source": "slots", "restored": False,
    }
    c.print_minutes = lambda: 76.0
    c.power_cost_for_job = lambda kwh, minutes: 0.05

    row = c.build_job_row({})
    assert row["filament_type"] == "PLA Basic, PETG HF"
    # The per-tray detail keeps the full product name, brand included; only
    # the aggregated column and its display are shortened.
    assert [t["type"] for t in row["trays"]] == [
        "Bambu PLA Basic", "Bambu PLA Basic", "Bambu PETG HF"]

    forced = c.build_job_row({"filament_type": "hand-typed"})
    assert forced["filament_type"] == "hand-typed", "the override wins"


def test_color_name_prefers_palette_then_api_then_placeholder():
    c = make()
    called = []

    async def fake_lookup(code):
        called.append(code)
        return "Jade Dream"

    c._async_lookup_color_name = fake_lookup

    # A Bambu colour never goes online.
    assert _run(c._async_resolved_color_name("#00AE42")) == "Bambu Green (10501)"
    assert called == []

    # An unknown hex asks the API when the option allows it (the default).
    assert _run(c._async_resolved_color_name("#123456")) == "Jade Dream"
    assert called == ["#123456"]

    # With the option off, the placeholder stands and nothing is called.
    c.entry.data["color_name_api"] = False
    assert _run(c._async_resolved_color_name("#123456")) == "Unknown Color"
    assert called == ["#123456"]


def test_generic_spool_scan_never_writes_a_library_row():
    """The tag library only ever holds tagged spools.

    A spool with no readable tag has no serial to match it by later — two
    generic spools are indistinguishable — and the printer does not even know
    what it is until the user says so. So loading one must not auto-add a row.
    """
    from custom_components.bambu_costs.coordinator import SlotDef

    c = make()
    slot = SlotDef(attribute="AMS 1 Tray 1", label="A1", entity="sensor.tray_1")
    for uid in ("", "0000000000000000", "unknown", None):
        c.tray_info = lambda s, uid=uid: {"available": True, "empty": False, "tag_uid": uid}
        assert _run(c.async_add_scanned_tag(slot)) is None


# ── slot price sync ──────────────────────────────────────────────────────────
def test_sync_leaves_a_generic_spools_manual_price_alone():
    """A loaded spool with no RFID tag is priced by hand, not zeroed.

    sync_slot_prices runs on every tray update, so if it zeroed a tagless
    slot, a manually entered price would be wiped moments after typing it.
    """
    from custom_components.bambu_costs.coordinator import SlotDef

    c = make()
    slot = SlotDef(attribute="AMS 1 Tray 1", label="A1", entity="sensor.tray_1")
    c.slots = [slot]
    c.data = {"tags": [{"serial": "AAA", "serial_2": "", "cost_per_kg": 13.22}]}
    c.set_value(slot.price_key, 18.0)

    trays = {}
    c.tray_info = lambda s: trays

    # Generic spool: loaded, but the printer read no tag.
    trays = {"available": True, "empty": False, "tag_uid": "0000000000000000"}
    assert c.sync_slot_prices() == {}
    assert c.value(slot.price_key) == 18.0

    # Same for a fork whose tray sensor has no empty attribute at all.
    trays = {"available": True, "empty": None, "tag_uid": ""}
    assert c.sync_slot_prices() == {}
    assert c.value(slot.price_key) == 18.0

    # Actually unloading the slot still clears it.
    trays = {"available": True, "empty": True, "tag_uid": ""}
    assert c.sync_slot_prices() == {"A1": 0.0}
    assert c.value(slot.price_key) == 0.0

    # And a known tag still takes over.
    trays = {"available": True, "empty": False, "tag_uid": "aaa"}
    assert c.sync_slot_prices() == {"A1": 13.22}


# ── tags ─────────────────────────────────────────────────────────────────────
def test_tag_for_serial_matches_either_side():
    c = make()
    c.data = {"tags": [{"serial": "AAA", "serial_2": "BBB", "cost_per_kg": 13.22}]}
    assert c.tag_for_serial("bbb")["cost_per_kg"] == 13.22
    assert c.tag_for_serial("AAA")["cost_per_kg"] == 13.22
    assert c.tag_for_serial("CCC") is None
    assert c.tag_for_serial(None) is None


# ── spools that run out, and spools seen for the first time ──────────────────
def _tray(state, **attrs):
    return SimpleNamespace(state=state, attributes=attrs)


_FED = dict(tag_uid="AAA1", remain=1, active=True, name="Bambu PETG Matte",
            type="PETG", color="#FFFFFFFF", empty=False)
_GONE = dict(tag_uid="", remain=-1, active=False, empty=True)


def _stocked():
    """A print running from HT A, a small library, and two lines in the closet."""
    from custom_components.bambu_costs.coordinator import SlotDef

    def row(serial, other="", price=7.11, colour=("#FFFFFF", "White (30106)"), disabled=False):
        return {"filament": "Bambu PETG Matte", "color_code": colour[0], "color_name": colour[1],
                "serial": serial, "serial_2": other, "cost_per_kg": price, "disabled": disabled}

    c = make()
    c._saw_print_start = True
    c.data = {
        "tags": [
            row("AAA1", "AAA2"),
            row("AAA2", "AAA1"),
            row("OLD1", price=6.69, disabled=True),
            row("BLK1", price=9.0, colour=("#000000", "Black (30101)")),
        ],
        "backlog": [
            {"id": "white", "filament": "Bambu PETG Matte", "color_code": "#FFFFFF",
             "color_name": "White", "quantity": 2, "note": ""},
            {"id": "sunlu", "filament": "SUNLU PETG Basic", "color_code": "#FFFFFF",
             "color_name": "White", "quantity": 1, "note": ""},
        ],
    }
    return c, SlotDef("AMS HT 1", "HT A", "sensor.ht_a")


def test_a_spool_running_out_is_told_from_its_tray_going_empty():
    c, slot = _stocked()
    said = c.spool_ran_out(slot, _tray("Bambu PETG Matte", **_FED), _tray("Empty", **_GONE))
    assert (said["type"], said["slot"], said["serial"]) == ("spool_ran_out", "HT A", "AAA1"), \
        "named from the old state: the new one has no tag left"
    assert (said["filament"], said["color_name"], said["color_code"]) == \
        ("Bambu PETG Matte", "White (30106)", "#FFFFFF")
    assert said["known"] is True and said["disabled"] is False and said["job"] == "Job"
    assert [(b["id"], b["quantity"]) for b in said["backlog"]] == [("white", 2)], \
        "more of the same in the closet: only lines that are certainly this type"

    # Not a run-out: no print, a tray that is not empty, nothing that was loaded.
    c._saw_print_start = False
    assert c.spool_ran_out(slot, _tray("x", **_FED), _tray("Empty", **_GONE)) is None
    c._saw_print_start = True
    assert c.spool_ran_out(slot, _tray("x", **_FED), _tray("?", tag_uid="", empty=False)) is None
    assert c.spool_ran_out(slot, _tray("Empty", **_GONE), _tray("Empty", **_GONE)) is None
    assert c.spool_ran_out(slot, _tray("unavailable"), _tray("Empty", **_GONE)) is None
    assert c.spool_ran_out(slot, None, _tray("Empty", **_GONE)) is None


def test_a_spool_lifted_out_of_an_idle_slot_did_not_run_out():
    c, slot = _stocked()
    idle = dict(_FED, active=False, remain=40)
    assert c.spool_ran_out(slot, _tray("x", **idle), _tray("Empty", **_GONE)) is None
    # Nearly empty by the AMS's own count is enough, feeding or not...
    assert c.spool_ran_out(slot, _tray("x", **dict(idle, remain=3)), _tray("Empty", **_GONE))
    # ...and so is feeding, whatever the count says.
    assert c.spool_ran_out(slot, _tray("x", **dict(_FED, remain=-1)), _tray("Empty", **_GONE))
    # A tray that reads Empty without the flag is believed too.
    assert c.spool_ran_out(slot, _tray("x", **_FED), _tray("Empty", tag_uid=""))


def test_a_spool_the_library_does_not_know_still_runs_out():
    c, slot = _stocked()
    said = c.spool_ran_out(
        slot, _tray("x", **dict(_FED, tag_uid="ZZZ9")), _tray("Empty", **_GONE))
    assert said["known"] is False, "nothing to disable, but still worth saying"
    assert (said["filament"], said["color_code"]) == ("Bambu PETG Matte", "#FFFFFF"), \
        "what the tray said it was"
    # One already retired says so, so nobody is asked to retire it again.
    c.data["tags"][0]["disabled"] = True
    assert c.spool_ran_out(slot, _tray("x", **_FED), _tray("Empty", **_GONE))["disabled"] is True


def test_a_new_spool_says_what_is_known_about_it():
    c, slot = _stocked()
    c.tray_info = lambda s: {"name": "Bambu PETG Matte", "material": "PETG", "color": "#FFFFFF"}
    added = {"filament": "Bambu PETG Matte", "color_code": "#FFFFFF",
             "color_name": "White (30106)", "serial": "NEW1", "cost_per_kg": 0.0}
    said = c.new_spool(slot, "NEW1", added)
    assert (said["type"], said["slot"], said["serial"]) == ("new_spool", "HT A", "NEW1")
    assert (said["filament"], said["color_name"], said["material"]) == \
        ("Bambu PETG Matte", "White (30106)", "PETG")
    assert said["price"] == 0.0, "a scanned spool has no price yet: that is what is asked for"
    assert said["last_price"] == 7.11, "a spool in use, not the retired one's price"
    assert [(b["id"], b["exact"]) for b in said["backlog"]] == [("white", True)]

    # The library row, once the refresh has brought it in, speaks for the spool.
    c.data["tags"].append({"filament": "SUNLU PETG Basic", "color_name": "White",
                           "color_code": "#FFFFFF", "serial": "NEW1", "serial_2": "",
                           "cost_per_kg": 12.0, "disabled": False})
    said = c.new_spool(slot, "NEW1", added)
    assert (said["filament"], said["price"]) == ("SUNLU PETG Basic", 12.0)
    assert [(b["id"], b["exact"]) for b in said["backlog"]] == [("sunlu", True)]
    assert said["last_price"] == 0.0, "its own row is not a price paid before"

    # A cloned tag names the product it was cloned from: guesses, closest first.
    c.data["tags"].pop()
    c.tray_info = lambda s: {"name": "Bambu PETG Basic", "material": "PETG", "color": "#FFFFFF"}
    said = c.new_spool(slot, "NEW2", {"filament": "Bambu PETG Basic", "color_code": "#FFFFFF"})
    assert [(b["id"], b["exact"]) for b in said["backlog"]] == [("sunlu", False), ("white", False)]


def test_the_last_price_never_comes_from_the_spool_itself():
    c, _slot = _stocked()
    assert c.last_price_of("Bambu PETG Matte", "#FFFFFF", "AAA2") == 6.69, \
        "its other tag is the same spool, so only the retired one is left"
    assert c.last_price_of("PETG Matte", "#000000") == 9.0, "the brand is not part of the product"
    assert c.last_price_of("Bambu PETG Matte", "#00FF00") == 0.0
    assert c.last_price_of("", "#FFFFFF") == 0.0


def test_the_library_is_summed_up_by_type():
    c, _slot = _stocked()
    assert c.library_types() == [
        {"filament": "Bambu PETG Matte", "color_code": "#000000",
         "color_name": "Black (30101)", "open": 1},
        {"filament": "Bambu PETG Matte", "color_code": "#FFFFFF",
         "color_name": "White (30106)", "open": 1},
    ], "a pair is one spool, and a retired spool is not open"


def test_backlog_changes_go_through_the_store():
    import asyncio

    c = make()
    calls = []

    class Store:
        def write_backlog(self, rows):
            calls.append(("write", rows))
            return len(rows)

        def adjust_backlog(self, item_id, delta):
            calls.append(("adjust", item_id, delta))
            return {"id": item_id, "quantity": 1} if item_id == "x" else None

        def set_tag_disabled(self, serial, disabled):
            calls.append(("disable", serial, disabled))
            return 2

    async def _exec(fn, *args):
        return fn(*args)

    async def _refresh():
        calls.append("refresh")

    c.store = Store()
    c._backlog_write_lock = asyncio.Lock()
    c._tag_write_lock = asyncio.Lock()
    c.hass.async_add_executor_job = _exec
    c.async_request_refresh = _refresh
    assert _run(c.async_write_backlog([{"filament": "A"}])) == 1
    assert _run(c.async_adjust_backlog("x", -1)) == {"id": "x", "quantity": 1}
    assert _run(c.async_adjust_backlog("gone", -1)) is None, "an unknown line refreshes nothing"
    assert _run(c.async_set_tag_disabled("AAA", True)) == 2
    assert calls == [
        ("write", [{"filament": "A"}]), "refresh",
        ("adjust", "x", -1), "refresh",
        ("adjust", "gone", -1),
        ("disable", "AAA", True), "refresh",
    ]


def test_a_retired_spool_loaded_again_is_worth_a_word():
    c, slot = _stocked()
    c.tray_info = lambda s: {"material": "PETG"}
    said = c.disabled_spool_loaded(slot, "old1")
    assert (said["type"], said["slot"], said["serial"]) == ("disabled_spool_loaded", "HT A", "old1")
    assert (said["filament"], said["color_name"], said["color_code"], said["material"]) == \
        ("Bambu PETG Matte", "White (30106)", "#FFFFFF", "PETG")
    assert said["price"] == 6.69, "what the library still has: the old spool's price"
    assert [(b["id"], b["exact"]) for b in said["backlog"]] == [("white", True)], \
        "a new spool under an old tag came off the shelf like any other"

    # A spool in use is loaded without a word, and so is one the library never saw.
    assert c.disabled_spool_loaded(slot, "BLK1") is None
    assert c.disabled_spool_loaded(slot, "NOPE") is None
    assert c.disabled_spool_loaded(slot, "") is None


def test_a_pair_is_retired_only_when_both_sides_are():
    c, slot = _stocked()
    c.tray_info = lambda s: {}
    assert c.disabled_spool_loaded(slot, "AAA2") is None
    c.data["tags"][0]["disabled"] = True
    assert c.disabled_spool_loaded(slot, "AAA2") is None, "one side still enabled: in use"
    c.data["tags"][1]["disabled"] = True
    said = c.disabled_spool_loaded(slot, "AAA2")
    assert said and said["price"] == 7.11 and said["material"] == ""
