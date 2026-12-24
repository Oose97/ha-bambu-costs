"""The tray watcher: what it announces when a spool runs out or a new one is read."""

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("homeassistant")

import custom_components.bambu_costs as integration
from custom_components.bambu_costs.const import EVENT
from custom_components.bambu_costs.coordinator import SlotDef


class _Coordinator:
    """Answers the watcher with canned results, so only the wiring is under test."""

    def __init__(self, added=None, learned=None, ran_out=None, again=None):
        self.slots = [SlotDef("AMS 1 Tray 1", "A1", "sensor.tray")]
        self._added, self._learned, self._ran_out = added, learned, ran_out
        self._again = again

    def sync_slot_prices(self):
        return {}

    def spool_ran_out(self, slot, old_state, new_state):
        return self._ran_out

    async def async_add_scanned_tag(self, slot):
        return self._added

    async def async_learn_tray_uuid(self, slot):
        return self._learned

    async def async_apply_load_remaining(self, slot):
        return None

    def disabled_spool_loaded(self, slot, serial):
        return self._again

    def new_spool(self, slot, serial, scanned):
        return {"type": "new_spool", "slot": slot.label, "serial": serial}


def _watch(monkeypatch, coordinator):
    """Set the watcher up against fakes; returns (change, events)."""
    callbacks, events = [], []
    monkeypatch.setattr(
        integration,
        "async_track_state_change_event",
        lambda hass, entities, action: callbacks.append(action) or (lambda: None),
    )
    hass = SimpleNamespace(
        bus=SimpleNamespace(async_fire=lambda name, data: events.append((name, data))))
    entry = SimpleNamespace(
        async_on_unload=lambda undo: None,
        async_create_task=lambda hass, coro: asyncio.new_event_loop().run_until_complete(coro),
    )
    integration._async_track_trays(hass, entry, coordinator)

    def change(old, new):
        callbacks[0](SimpleNamespace(
            data={"entity_id": "sensor.tray", "old_state": old, "new_state": new}))

    return change, events


def _tray(tag="", **attrs):
    return SimpleNamespace(state="x", attributes={"tag_uid": tag, **attrs})


_ROW = {"filament": "Bambu PLA Basic", "color_name": "Green", "serial": "NEW1"}


def test_a_tag_seen_for_the_first_time_is_announced(monkeypatch):
    change, events = _watch(monkeypatch, _Coordinator(added=dict(_ROW)))
    change(_tray(), _tray("NEW1"))
    assert events == [(EVENT, {"type": "new_spool", "slot": "A1", "serial": "NEW1"})]
    assert EVENT == "bambu_costs_event"


def test_the_other_side_of_a_known_spool_is_not_a_new_spool(monkeypatch):
    change, events = _watch(
        monkeypatch, _Coordinator(added=dict(_ROW), learned={"paired_with": "OLD1"}))
    change(_tray(), _tray("NEW1"))
    assert events == [], "a new row, but it paired up: the spool was already known"


def test_a_spool_the_cloud_knew_first_is_still_new_here(monkeypatch):
    # A row seeded from the cloud inventory took the tag: no row was added,
    # but it is the first time the spool is loaded.
    change, events = _watch(
        monkeypatch, _Coordinator(added=dict(_ROW, claimed=True), learned={"learned": "UUID"}))
    change(_tray(), _tray("NEW1"))
    assert [data["type"] for _name, data in events] == ["new_spool"]


def test_a_tag_the_library_knows_is_announced_to_nobody(monkeypatch):
    change, events = _watch(monkeypatch, _Coordinator(added=None))
    change(_tray(), _tray("OLD1"))            # read again after a restart, say
    change(_tray("OLD1"), _tray("OLD1", remain=40))   # the same spool, a new reading
    assert events == []


def test_a_run_out_is_announced_though_the_tray_has_no_tag_left(monkeypatch):
    ran_out = {"type": "spool_ran_out", "slot": "A1", "serial": "OLD1",
               "filament": "Bambu PLA Basic", "color_name": "Green"}
    change, events = _watch(monkeypatch, _Coordinator(ran_out=ran_out))
    change(_tray("OLD1", active=True), _tray("", empty=True))
    assert events == [(EVENT, ran_out)]


def test_a_tray_that_flickers_says_it_ran_out_once(monkeypatch):
    from custom_components.bambu_costs.const import ANNOUNCE_REPEAT_S

    clock = [5000.0]
    monkeypatch.setattr(integration, "monotonic", lambda: clock[0])
    coordinator = _Coordinator(ran_out={
        "type": "spool_ran_out", "slot": "A1", "serial": "OLD1",
        "filament": "Bambu PLA Basic", "color_name": "Green"})
    change, events = _watch(monkeypatch, coordinator)
    for _ in range(3):
        change(_tray("OLD1", active=True), _tray("", empty=True))
        clock[0] += 20
    assert len(events) == 1, "the same spool, seconds apart: one question"

    # Another spool is another matter, however soon after.
    coordinator._ran_out = dict(coordinator._ran_out, serial="OLD2")
    change(_tray("OLD2", active=True), _tray("", empty=True))
    assert [data["serial"] for _name, data in events] == ["OLD1", "OLD2"]

    # And the first one again, once it has had time to be reloaded and used.
    coordinator._ran_out = dict(coordinator._ran_out, serial="old1")
    clock[0] += ANNOUNCE_REPEAT_S
    change(_tray("OLD1", active=True), _tray("", empty=True))
    assert len(events) == 3


# ── the services a notification's answer ends in ─────────────────────────────
class _Library:
    """A coordinator as the three services see it."""

    def __init__(self):
        self.calls = []
        self.rows = {"AAA1": {"filament": "Bambu PLA Basic", "color_name": "Green"}}

    def tag_for_serial(self, serial):
        return self.rows.get(str(serial).upper())

    async def async_set_tag_price(self, serial, price):
        self.calls.append(("price", serial, price))
        return 2 if self.tag_for_serial(serial) else 0

    async def async_set_tag_disabled(self, serial, disabled):
        self.calls.append(("disabled", serial, disabled))
        return 2 if self.tag_for_serial(serial) else 0

    async def async_adjust_backlog(self, item_id, delta):
        self.calls.append(("adjust", item_id, delta))
        if item_id != "line1":
            return None
        return {"id": "line1", "filament": "Bambu PLA Basic", "color_code": "#00AE42",
                "color_name": "Green", "quantity": 2, "note": ""}


def _services(library):
    """Register the services against a fake hass; returns {name: call(data)}."""
    from custom_components.bambu_costs.const import DOMAIN

    registered = {}

    def register(domain, name, handler, schema=None, supports_response=None):
        registered[name] = (handler, schema)

    hass = SimpleNamespace(
        data={DOMAIN: {"entry": library}},
        services=SimpleNamespace(async_register=register),
    )
    integration._async_register_services(hass)

    def caller(name):
        handler, schema = registered[name]

        def call(data):
            checked = schema(data) if schema else data
            return asyncio.new_event_loop().run_until_complete(
                handler(SimpleNamespace(data=checked)))

        return call

    return {name: caller(name) for name in registered}


def test_a_typed_price_is_answered_with_what_was_understood():
    library = _Library()
    services = _services(library)
    said = services["set_tag_price"]({"serial": "AAA1", "price": "7,11 €"})
    assert said == {"changed": 2, "price": pytest.approx(7.11),
                    "filament": "Bambu PLA Basic", "color_name": "Green"}
    assert library.calls == [("price", "AAA1", pytest.approx(7.11))]
    # A serial the library does not have changes nothing, and is named as nothing.
    said = services["set_tag_price"]({"serial": "ZZZ9", "price": 5})
    assert (said["changed"], said["price"], said["filament"]) == (0, 5.0, "")


def test_a_reply_that_is_not_a_price_is_an_error_a_script_survives():
    from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

    vol = pytest.importorskip("voluptuous")
    library = _Library()
    services = _services(library)
    for typed in ("abc", "7 11", "-5", ""):
        # Not a schema error: continue_on_error does not get a script past
        # one of those, and the automation that asked has a "could not
        # read that" still to send.
        with pytest.raises(ServiceValidationError) as caught:
            services["set_tag_price"]({"serial": "AAA1", "price": typed})
        assert isinstance(caught.value, HomeAssistantError)
        assert not isinstance(caught.value, vol.Invalid)
    assert library.calls == [], "nothing is stored for a price that could not be read"


def test_a_decimal_comma_survives_the_template_engine():
    """Typed as 7,11, a reply does not reach the service as text.

    An automation passes the reply through a template, and Home Assistant
    reads a template result of 7,11 as the tuple (7, 11). Only a field
    validated as a string is handed the typed text back, so a string is
    what the price field has to stay.
    """
    template = pytest.importorskip("homeassistant.helpers.template")
    wrapper = getattr(template, "TupleWrapper", None)
    if not (isinstance(wrapper, type) and issubclass(wrapper, tuple)):
        pytest.skip("needs the real Home Assistant")
    reply = wrapper((7, 11), render_result="7,11")
    checked = integration._SET_PRICE_SCHEMA({"serial": "AAA1", "price": reply})
    assert checked["price"] == "7,11"
    assert integration._price(checked["price"]) == pytest.approx(7.11)


def test_disabling_a_spool_names_it():
    library = _Library()
    services = _services(library)
    said = services["set_tag_disabled"]({"serial": "AAA1"})
    assert said == {"changed": 2, "filament": "Bambu PLA Basic", "color_name": "Green"}
    assert library.calls == [("disabled", "AAA1", True)], "disabling is what a bare call means"
    services["set_tag_disabled"]({"serial": "AAA1", "disabled": False})
    assert library.calls[-1] == ("disabled", "AAA1", False)


def test_taking_a_spool_off_the_backlog_says_what_is_left():
    from homeassistant.exceptions import ServiceValidationError

    library = _Library()
    services = _services(library)
    said = services["adjust_backlog"]({"id": "line1"})
    assert said == {"quantity": 2, "filament": "Bambu PLA Basic", "color_name": "Green"}
    assert library.calls == [("adjust", "line1", -1)], "a button takes one off"
    # A line deleted since the question was asked is said, not swallowed.
    with pytest.raises(ServiceValidationError):
        services["adjust_backlog"]({"id": "gone"})


# ── a disabled spool loaded again ────────────────────────────────────────────
_AGAIN = {"type": "disabled_spool_loaded", "slot": "A1", "serial": "OLD1",
          "filament": "Other PETG Basic", "color_name": "Red", "price": 12.0}


def _offline():
    return SimpleNamespace(state="unavailable", attributes={})


def test_a_disabled_spool_loaded_again_is_announced(monkeypatch):
    change, events = _watch(monkeypatch, _Coordinator(added=None, again=dict(_AGAIN)))
    change(_tray(), _tray("OLD1"))
    assert events == [(EVENT, _AGAIN)]


def test_a_spool_in_use_is_loaded_without_a_word(monkeypatch):
    change, events = _watch(monkeypatch, _Coordinator(added=None, again=None))
    change(_tray(), _tray("OLD1"))
    assert events == []


def test_a_printer_coming_back_did_not_load_anything(monkeypatch):
    # Switched on, or reconnecting, a printer reports every tray afresh. The
    # disabled spool was in its slot all along: nobody loaded it just now.
    change, events = _watch(monkeypatch, _Coordinator(added=None, again=dict(_AGAIN)))
    change(_offline(), _tray("OLD1"))
    change(None, _tray("OLD1"))
    assert events == []


def test_a_disabled_spool_is_announced_once_while_its_tray_settles(monkeypatch):
    from custom_components.bambu_costs.const import ANNOUNCE_REPEAT_S

    clock = [9000.0]
    monkeypatch.setattr(integration, "monotonic", lambda: clock[0])
    change, events = _watch(monkeypatch, _Coordinator(added=None, again=dict(_AGAIN)))
    for _ in range(3):
        change(_tray(), _tray("OLD1"))       # read, lost, read again
        clock[0] += 15
    assert len(events) == 1
    clock[0] += ANNOUNCE_REPEAT_S
    change(_tray(), _tray("OLD1"))
    assert len(events) == 2, "loaded again later, it is asked about again"


def test_running_out_and_being_loaded_are_separate_news(monkeypatch):
    # The same spool can run out and, as a retired tag, be loaded again within
    # minutes: one does not silence the other.
    ran_out = {"type": "spool_ran_out", "slot": "A1", "serial": "OLD1",
               "filament": "Other PETG Basic", "color_name": "Red"}
    coordinator = _Coordinator(added=None, again=dict(_AGAIN), ran_out=ran_out)
    change, events = _watch(monkeypatch, coordinator)
    change(_tray("OLD1", active=True), _tray("", empty=True))
    coordinator._ran_out = None
    change(_tray("", empty=True), _tray("OLD1"))
    assert [data["type"] for _name, data in events] == ["spool_ran_out", "disabled_spool_loaded"]


def test_a_new_spool_is_not_a_disabled_one(monkeypatch):
    change, events = _watch(monkeypatch, _Coordinator(added=dict(_ROW), again=dict(_AGAIN)))
    change(_tray(), _tray("NEW1"))
    assert [data["type"] for _name, data in events] == ["new_spool"]
