"""Device walk-up and slot-name parsing."""

import pytest

pytest.importorskip("homeassistant")

from custom_components.bambu_costs.discovery import (
    _parse_attribute,
    _root_device,
    _short_label,
    _slots_from_devices,
)
from custom_components.bambu_costs.dual_nozzle import dual_slots, find_holders


class Dev:
    def __init__(self, id, via=None):
        self.id = id
        self.via_device_id = via


class Reg:
    def __init__(self, *devs):
        self._d = {d.id: d for d in devs}

    def async_get(self, id):
        return self._d.get(id)


def test_accessories_walk_up_to_the_printer():
    reg = Reg(Dev("printer"), Dev("ams", via="printer"), Dev("spool", via="printer"))
    assert _root_device(reg, "printer") == "printer"
    assert _root_device(reg, "ams") == "printer"
    assert _root_device(reg, "spool") == "printer"


def test_walk_survives_the_odd_registry():
    assert _root_device(Reg(Dev("ams", via="gone")), "ams") == "ams"
    assert _root_device(Reg(), "ghost") == "ghost"
    two = Reg(Dev("printer"), Dev("hub", via="printer"), Dev("ams", via="hub"))
    assert _root_device(two, "ams") == "printer"
    cycle = Reg(Dev("a", via="b"), Dev("b", via="a"))
    assert _root_device(cycle, "a") in ("a", "b"), "a cycle must terminate"


@pytest.mark.parametrize(
    ("attribute", "expected"),
    [
        ("AMS 1 Tray 2", ("1", 2)),
        ("AMS HT 1", ("ht", 1)),
        ("Something Else", (None, None)),
    ],
)
def test_attribute_parsing(attribute, expected):
    assert _parse_attribute(attribute) == expected


def test_idle_discovery_derives_slots_from_ams_device_names():
    """With no per-slot attributes to read, the AMS devices' own names —
    `…_AMS_{n}`, 1-based regular, 128-based HT — carry the numbering the
    attributes are built from, so the lines can be derived for review."""

    class Dev2:
        def __init__(self, id, name):
            self.id, self.name, self.via_device_id = id, name, None

    class Entry:
        def __init__(self, entity_id, device_id):
            self.entity_id, self.device_id = entity_id, device_id

    devices = Reg(
        Dev2("ams1", "P2S_SERIAL_AMS_1"),
        Dev2("ht", "P2S_SERIAL_AMS_128"),
        Dev2("ext", "P2S_SERIAL_ExternalSpool"),
    )
    trays = [
        Entry("sensor.p_ams_2_pro_tray_1", "ams1"),
        Entry("sensor.p_ams_2_pro_tray_2", "ams1"),
        Entry("sensor.p_ams_ht_tray_1", "ht"),
        Entry("sensor.p_external_spool", "ext"),
    ]
    lines, unpaired = _slots_from_devices(trays, devices)
    assert lines == [
        "AMS 1 Tray 1|A1|sensor.p_ams_2_pro_tray_1",
        "AMS 1 Tray 2|A2|sensor.p_ams_2_pro_tray_2",
        "AMS HT 1|HT1|sensor.p_ams_ht_tray_1",
    ]
    assert unpaired == ["sensor.p_external_spool"], \
        "the external spool has no per-slot attribute; it stays a remainder"


def test_a_dual_hotend_printers_slots_are_its_trays_and_all_of_them():
    """The attributes list only what the current job draws from — and with an
    external spool holder active, on a dual-hotend printer, no tray at all."""
    derived = [
        "AMS 1 Tray 1|A1|sensor.tray_1",
        "AMS 1 Tray 2|A2|sensor.tray_2",
        "AMS HT 1|HT1|sensor.tray_ht",
    ]
    trays = ["sensor.tray_1", "sensor.tray_2", "sensor.tray_ht"]

    # Read while a holder was the active one: the holder is no slot, and the
    # trays it hid come from the devices.
    lines, unpaired = dual_slots(["External Spool 2|External Spool 2"], trays, derived)
    assert lines == derived
    assert unpaired == []

    # Mid-print on the AMS: what was read verbatim stands, the rest is added.
    read = ["AMS 1 Tray 1|A1|sensor.tray_1"]
    lines, unpaired = dual_slots(read, ["sensor.tray_2", "sensor.tray_ht"], derived)
    assert lines == [read[0], derived[1], derived[2]]
    assert unpaired == []

    # A line read without its tray is not doubled by its derivation, and the
    # tray stays listed as unpaired for the form to show.
    lines, unpaired = dual_slots(["AMS 1 Tray 1|A1"], trays, derived)
    assert lines == ["AMS 1 Tray 1|A1", derived[1], derived[2]]
    assert unpaired == ["sensor.tray_1"]

    # With nothing to add it only takes the holders off a list.
    kept = ["AMS 1 Tray 1|A1|sensor.tray_1", "External Spool|Ext|sensor.x"]
    assert dual_slots(kept, [], []) == ([kept[0]], [])


class _Named:
    def __init__(self, id, name):
        self.id, self.name, self.via_device_id = id, name, None


class _Sensor:
    def __init__(self, entity_id, device_id, key="external_spool", disabled_by=None):
        self.entity_id, self.device_id = entity_id, device_id
        self.translation_key, self.disabled_by = key, disabled_by


def test_two_holder_sensors_mark_a_dual_hotend_printer():
    """The printer integration names the holders' devices against intuition:
    the un-numbered one is the LEFT hotend's, the numbered one the RIGHT's —
    while among the print-weight attributes "External Spool" is the right
    one. So the first holder's sensor is the one on the numbered device."""
    devices = Reg(
        _Named("printer", "H2C_SERIAL"),
        _Named("left", "H2C_SERIAL_ExternalSpool"),
        _Named("right", "H2C_SERIAL_ExternalSpool2"),
        _Named("ams", "H2C_SERIAL_AMS_1"),
    )
    entries = [
        _Sensor("sensor.h2c_print_weight", "printer", key="print_weight"),
        _Sensor("sensor.h2c_externalspool_external_spool", "left"),
        _Sensor("sensor.h2c_externalspool2_external_spool", "right"),
        _Sensor("sensor.h2c_ams_tray_1", "ams", key="tray"),
    ]
    assert find_holders(entries, devices) == {
        "dual_nozzle": True,
        "external_spool": "sensor.h2c_externalspool2_external_spool",
        "external_spool_2": "sensor.h2c_externalspool_external_spool",
    }
    # Renamed entities change nothing: the devices tell the sides apart.
    entries[1].entity_id, entries[2].entity_id = "sensor.zzz", "sensor.aaa"
    found = find_holders(entries, devices)
    assert (found["external_spool"], found["external_spool_2"]) == ("sensor.aaa", "sensor.zzz")


def test_any_other_printer_is_not_taken_for_a_dual_hotend_one():
    devices = Reg(_Named("printer", "X1C_SERIAL"), _Named("ext", "X1C_SERIAL_ExternalSpool"))
    one = [_Sensor("sensor.x1c_externalspool_external_spool", "ext")]
    assert find_holders(one, devices) is None
    assert find_holders([], devices) is None
    # Another entity that merely shares the key (an image, say) is no holder.
    other = [*one, _Sensor("image.x1c_external_spool", "ext")]
    assert find_holders(other, devices) is None


def test_holders_that_cannot_be_told_apart_are_not_assigned():
    """Two holders are still two hotends, so the flag stands. But a sensor is
    only handed to a holder when its side is beyond doubt."""
    devices = Reg(_Named("a", "H2D_SERIAL_Spool_A"), _Named("b", "H2D_SERIAL_Spool_B"))
    entries = [_Sensor("sensor.a_external_spool", "a"), _Sensor("sensor.b_external_spool", "b")]
    assert find_holders(entries, devices) == {"dual_nozzle": True}

    # A holder whose sensor is switched off is still a holder, without a sensor.
    devices = Reg(
        _Named("left", "H2D_SERIAL_ExternalSpool"), _Named("right", "H2D_SERIAL_ExternalSpool2")
    )
    entries = [
        _Sensor("sensor.h2d_externalspool_external_spool", "left", disabled_by="user"),
        _Sensor("sensor.h2d_externalspool2_external_spool", "right"),
    ]
    assert find_holders(entries, devices) == {
        "dual_nozzle": True,
        "external_spool": "sensor.h2d_externalspool2_external_spool",
    }


@pytest.mark.parametrize(
    ("attribute", "label"),
    [("AMS 1 Tray 1", "A1"), ("AMS 2 Tray 3", "A2-3"), ("AMS HT 1", "HT1"),
     ("External", "External")],
)
def test_short_labels(attribute, label):
    assert _short_label(attribute) == label


# ── an entry made before dual-hotend printers were told apart ────────────────
class _Device:
    def __init__(self, id, name, via=None):
        self.id, self.name, self.via_device_id = id, name, via


class _Devices(Reg):
    @property
    def devices(self):
        return self._d


class _Entities:
    def __init__(self, entries, numbers=None):
        self.entries = entries
        self.numbers = dict(numbers or {})
        self.removed = []

    def async_get(self, entity_id):
        return next((e for e in self.entries if e.entity_id == entity_id), None)

    def async_get_entity_id(self, domain, platform, unique_id):
        return self.numbers.get((domain, unique_id))

    def async_remove(self, entity_id):
        self.removed.append(entity_id)


def _adopt(monkeypatch, devices, entities, data, options=None):
    """Run the adoption against fake registries; returns the options written."""
    from types import SimpleNamespace

    from custom_components.bambu_costs import dual_nozzle

    monkeypatch.setattr(dual_nozzle.er, "async_get", lambda hass: entities)
    monkeypatch.setattr(dual_nozzle.dr, "async_get", lambda hass: devices)
    monkeypatch.setattr(
        dual_nozzle.er,
        "async_entries_for_device",
        lambda registry, device_id, include_disabled_entities=False: [
            e for e in registry.entries
            if e.device_id == device_id and (include_disabled_entities or not e.disabled_by)
        ],
    )
    written = []
    hass = SimpleNamespace(config_entries=SimpleNamespace(
        async_update_entry=lambda entry, options: written.append(options)))
    entry = SimpleNamespace(entry_id="E", title="Printer", data=data, options=options or {})
    dual_nozzle.async_adopt(hass, entry)
    return written


def test_an_older_entry_on_a_dual_hotend_printer_is_adopted(monkeypatch):
    devices = _Devices(
        _Device("printer", "H2C_SERIAL"),
        _Device("left", "H2C_SERIAL_ExternalSpool", via="printer"),
        _Device("right", "H2C_SERIAL_ExternalSpool2", via="printer"),
        _Device("ams", "H2C_SERIAL_AMS_1", via="printer"),
    )
    entities = _Entities(
        [
            _Sensor("sensor.h2c_print_status", "printer", key="print_status"),
            _Sensor("sensor.h2c_print_weight", "printer", key="print_weight"),
            _Sensor("sensor.h2c_externalspool_external_spool", "left"),
            _Sensor("sensor.h2c_externalspool2_external_spool", "right"),
            _Sensor("sensor.h2c_ams_tray_1", "ams", key="tray"),
            _Sensor("sensor.h2c_ams_tray_2", "ams", key="tray"),
            _Sensor("sensor.h2c_ams_tray_3", "ams", key="tray", disabled_by="user"),
        ],
        numbers={("number", "E_filament_price_external_spool_2"): "number.printer_ext_2_price"},
    )
    # As an earlier version set it up, mid-print on the left holder: the
    # holder as a slot, one tray, and the first sensor found (the left one).
    data = {
        "print_status": "sensor.h2c_print_status",
        "print_weight": "sensor.h2c_print_weight",
        "external_spool": "sensor.h2c_externalspool_external_spool",
        "slots": ["External Spool 2|External Spool 2", "AMS 1 Tray 1|First|sensor.h2c_ams_tray_1"],
    }
    written = _adopt(monkeypatch, devices, entities, data, options={"currency": "EUR"})
    assert written == [{
        "currency": "EUR",
        "dual_nozzle": True,
        "external_spool": "sensor.h2c_externalspool2_external_spool",
        "external_spool_2": "sensor.h2c_externalspool_external_spool",
        # The configured line stands as it was; the holder is gone, and the
        # tray the job was not using has been filled in (a disabled one not).
        "slots": ["AMS 1 Tray 1|First|sensor.h2c_ams_tray_1",
                  "AMS 1 Tray 2|A2|sensor.h2c_ams_tray_2"],
    }]
    assert entities.removed == ["number.printer_ext_2_price"]


def test_any_other_entry_is_left_exactly_as_it_is(monkeypatch):
    devices = _Devices(
        _Device("printer", "X1C_SERIAL"),
        _Device("ext", "X1C_SERIAL_ExternalSpool", via="printer"),
        _Device("ams", "X1C_SERIAL_AMS_1", via="printer"),
    )
    entities = _Entities([
        _Sensor("sensor.x1c_print_status", "printer", key="print_status"),
        _Sensor("sensor.x1c_externalspool_external_spool", "ext"),
        _Sensor("sensor.x1c_ams_tray_1", "ams", key="tray"),
    ])
    data = {"print_status": "sensor.x1c_print_status", "slots": ["AMS 1 Tray 1|A1"]}
    assert _adopt(monkeypatch, devices, entities, data) == []
    assert entities.removed == []

    # No printer sensor to start from: nothing to look at, nothing written.
    assert _adopt(monkeypatch, devices, entities, {"slots": []}) == []

    # An answer already given is final, either way: the registries are not
    # even opened.
    class Closed:
        def __getattr__(self, name):
            raise AssertionError("an entry with an answer was looked at again")

    for answer in (False, True):
        assert _adopt(monkeypatch, Closed(), Closed(), data, options={"dual_nozzle": answer}) == []
