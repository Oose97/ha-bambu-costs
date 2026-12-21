"""Everything a dual-hotend printer needs that a single-nozzle one does not.

A printer with two hotends has an external spool holder for each, and the
printer integration's report of a job's filament flips between the holders
and the AMS as the hotend changes. All of that is handled in this module, and
none of it runs unless the entry's dual-nozzle flag is set: the coordinator,
the sensors, the numbers, the services and discovery each reach it through a
check of :attr:`DualNozzleMixin.dual_nozzle`, and a single-nozzle printer
takes their own code instead, untouched.

The flag is an option like any other. Setup finds it from the printer's
device (two external-spool sensors mean two hotends), an entry made before
the flag existed is checked when it loads, and the options form shows it as a
switch for the cases neither can see.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import EventStateChangedData, async_track_state_change_event

from .const import (
    CONF_DEFAULT_FILAMENT_PRICE,
    CONF_DUAL_NOZZLE,
    CONF_EXTERNAL_SPOOL,
    CONF_EXTERNAL_SPOOL_2,
    CONF_PRINT_STATUS,
    CONF_PRINT_WEIGHT,
    CONF_SLOTS,
    CONF_TASK_NAME,
    DOMAIN,
    EXTERNAL_2_PRICE_KEY,
    EXTERNAL_SPOOL_ATTRIBUTES,
    EXTERNAL_TOLERANCE_G,
    SLOT_SEPARATOR,
)
from .storage import as_float

_LOGGER = logging.getLogger(__name__)

# Sensor states that say nothing about a holder: the printer being switched
# off is not the spool coming off.
_NO_ANSWER = {"unknown", "unavailable", "none", ""}

# What the printer integration calls a holder's own sensor.
_HOLDER_SENSOR_KEY = "external_spool"


@dataclass(frozen=True)
class Holder:
    """One of a dual-hotend printer's two external spool holders."""

    number: int  # 1 or 2: what the set_external_spool service and the card call it
    attribute: str  # its name among the print-weight attributes
    side: str  # the hotend it feeds
    label: str  # its row in a job's breakdown
    chip: str  # its mark in the tags card
    mark: str  # the tag-row key saying a spool sits on it
    price_key: str  # the number holding its price
    sensor: str  # the option naming its own sensor
    device_suffix: str  # how the printer integration's device for it is named


# The printer integration numbers the two against intuition. Among the
# print-weight attributes the one WITHOUT a number is the right (main)
# hotend's holder and "External Spool 2" the left one — while the holders'
# own devices are named the other way round, "…_ExternalSpool" being the left
# and "…_ExternalSpool2" the right. A side is what a person can check on the
# printer, so sides are what is shown, and the pairing is made by side.
#
# The first holder keeps what a single-nozzle printer's only holder has: the
# default filament price is its price, and the ``external`` mark is its mark.
HOLDERS: tuple[Holder, Holder] = (
    Holder(
        1, EXTERNAL_SPOOL_ATTRIBUTES[0], "right", "Ext R", "EXT R",
        "external", CONF_DEFAULT_FILAMENT_PRICE, CONF_EXTERNAL_SPOOL, "ExternalSpool2",
    ),
    Holder(
        2, EXTERNAL_SPOOL_ATTRIBUTES[1], "left", "Ext L", "EXT L",
        "external_2", EXTERNAL_2_PRICE_KEY, CONF_EXTERNAL_SPOOL_2, "ExternalSpool",
    ),
)

# Every holder's mark in a tag row, and the ones a tag library does not
# already have a column for.
TAG_MARKS: tuple[str, ...] = tuple(h.mark for h in HOLDERS)
EXTRA_TAG_FLAGS: tuple[str, ...] = (HOLDERS[1].mark,)


def holder_numbered(number: int) -> Holder | None:
    return next((h for h in HOLDERS if h.number == number), None)


def tray_slots(slots: list[Any]) -> list[Any]:
    """A slot list without the holders: on these printers a holder is no slot.

    Each has a row, a price and a declared spool of its own, so a slot line
    naming one (older setups read them off the attributes) is passed over.
    """
    return [slot for slot in slots if slot.attribute not in EXTERNAL_SPOOL_ATTRIBUTES]


def holder_price_targets() -> tuple[list[tuple[str, str, bool]], dict[str, int]]:
    """The tags card's external price targets, and which holder each one is."""
    wanted = [
        (
            holder.price_key,
            f"External spool, {holder.side}"
            + (" (default price)" if holder.price_key == CONF_DEFAULT_FILAMENT_PRICE else ""),
            True,
        )
        for holder in HOLDERS
    ]
    return wanted, {holder.price_key: holder.number for holder in HOLDERS}


class DualNozzleMixin:
    """The coordinator's dual-hotend half.

    Every method below :attr:`dual_nozzle` is called only where the caller
    has checked that flag first.
    """

    # Whether the printer reports a spool on the second holder, as that
    # holder's sensor last said while it was reachable.
    external_loaded_2: bool | None = None
    # The holder the current job was last seen feeding from: its attribute,
    # with the job's name and total so another job's note is never used.
    job_holder: dict[str, Any] | None = None

    @property
    def dual_nozzle(self) -> bool:
        """Whether this entry's printer has two hotends."""
        return bool(self.options.get(CONF_DUAL_NOZZLE))

    # ── the printer's report, put back together ──────────────────────────────
    def _snapshot_of(self, total_weight: float) -> dict[str, Any] | None:
        """The remembered split, if it is provably this job's: same name, same total."""
        snapshot = self.last_good
        if not snapshot:
            return None
        if snapshot.get("job", "") != (self._state(CONF_TASK_NAME) or ""):
            return None
        if abs(as_float(snapshot.get("weight_total")) - total_weight) > EXTERNAL_TOLERANCE_G:
            return None
        return snapshot

    def _reconciled(
        self, attrs: dict[str, Any], total_weight: float, remember: bool
    ) -> tuple[dict[str, float], str | None]:
        """The job's tray weights, and the holder doing the reporting if one is.

        The printer integration reports a job's filament in one of two
        shapes. Normally it lists every AMS tray the job draws from. But
        while an external spool holder is the *active* one it hides that list
        and reports a single figure instead: the holder's name, carrying the
        whole job's weight. With an external spool on one hotend and the AMS
        on the other, the report flips between the two every time the hotend
        changes — and a job read from whichever shape was showing lost the
        other hotend's filament.

        So the two shapes are read as halves of one picture. The tray list,
        when shown, is complete in itself. While a holder hides it, the list
        remembered from earlier in this same job stands in. Either way the
        holder's share is never the whole-job figure it reports: it is what
        the trays leave of the total, and the breakdown's remainder row
        carries it.
        """
        slots = tray_slots(self.slots)
        trays: dict[str, float] = {}
        for slot in slots:
            weight = as_float(attrs.get(slot.attribute))
            if weight > 0:
                trays[slot.attribute] = weight

        # A holder reporting alone, with the job's whole weight on it.
        holder: str | None = None
        if not trays and total_weight > EXTERNAL_TOLERANCE_G:
            holder = next(
                (
                    h.attribute
                    for h in HOLDERS
                    if h.attribute in attrs
                    and abs(as_float(attrs.get(h.attribute)) - total_weight) <= EXTERNAL_TOLERANCE_G
                ),
                None,
            )
        if holder is None:
            return trays, None

        if remember:
            # Which holder this job feeds from outlives the moment: when the
            # tray list returns, the remainder is still this holder's.
            self.job_holder = {
                "job": self._state(CONF_TASK_NAME) or "",
                "total": total_weight,
                "attribute": holder,
            }

        configured = {slot.attribute for slot in slots}
        snapshot = self._snapshot_of(total_weight) or {}
        remembered = {
            row["attribute"]: as_float(row.get("weight"))
            for row in snapshot.get("slots", [])
            if row.get("attribute") in configured
        }
        if total_weight - sum(remembered.values()) <= EXTERNAL_TOLERANCE_G:
            # The holder is feeding this job, so something must be left for
            # it. A remembered list that leaves nothing is another run's.
            remembered = {}
        return remembered, holder

    # ── which holder, and what is on it ──────────────────────────────────────
    def _holder_loaded(self, holder: Holder) -> bool | None:
        """Whether the printer reports a spool on a holder; None with no sensor."""
        if not self.entity_of(holder.sensor):
            return None
        if holder.number == 1:
            return bool(self.external_loaded)
        return bool(self.external_loaded_2)

    def external_tag_on(self, holder: Holder) -> dict[str, Any] | None:
        """The library spool declared to be on a holder, if any."""
        for tag in (self.data or {}).get("tags", []):
            if tag.get(holder.mark):
                return tag
        return None

    def _job_holder(self, holder: str | None, total_weight: float) -> Holder:
        """The holder a job's external filament belongs to.

        The one reporting right now; failing that, the one this same job was
        last seen on. A job not yet seen on either is the holder's that has a
        spool when only one of them does — as the printer reports it, else as
        declared. And failing all of that the first, as on any other printer.
        """
        attribute = holder
        if attribute is None:
            noted = self.job_holder or {}
            if (
                noted.get("job", "") == (self._state(CONF_TASK_NAME) or "")
                and abs(as_float(noted.get("total")) - total_weight) <= EXTERNAL_TOLERANCE_G
            ):
                attribute = noted.get("attribute")
        if attribute is None:
            for holds in (self._holder_loaded, self.external_tag_on):
                only = [h for h in HOLDERS if holds(h)]
                if len(only) == 1:
                    return only[0]
        return next((h for h in HOLDERS if h.attribute == attribute), HOLDERS[0])

    def _holder_row(
        self, holder: str | None, total_weight: float, remainder: float, default_price: float
    ) -> dict[str, Any]:
        """The breakdown's external row, for the holder the job feeds from.

        Named and priced from the spool declared on that holder; without one,
        priced at the holder's own number, and at the default when that is
        unset. It keeps the id every external row has, so the rest of the
        breakdown treats it as one.
        """
        which = self._job_holder(holder, total_weight)
        spool = self.external_tag_on(which) or {}
        own = 0.0 if which.price_key == CONF_DEFAULT_FILAMENT_PRICE else self.value(which.price_key)
        if spool.get("cost_per_kg"):
            price, source = float(spool["cost_per_kg"]), "external"
        elif own > 0:
            price, source = own, "holder"
        else:
            price, source = default_price, "default"
        return {
            "id": "external",
            "holder": which.number,
            "label": which.label,
            "attribute": None,
            "name": spool.get("color_name") or "",
            "material": "",
            "filament": spool.get("filament") or "",
            "color": spool.get("color_code") or "",
            "weight": remainder,
            "price": price,
            "price_source": source,
            "cost": remainder / 1000.0 * price,
        }

    def _sync_holder_prices(self) -> dict[str, float]:
        """Let the second holder's number follow the spool declared on it.

        The first holder's price is the default filament price, which the
        coordinator already keeps in step with its declared spool.
        """
        updated: dict[str, float] = {}
        holder = HOLDERS[1]
        spool = self.external_tag_on(holder)
        if spool and spool.get("cost_per_kg"):
            price = float(spool["cost_per_kg"])
            if self.value(holder.price_key) != price:
                self.set_value(holder.price_key, price)
                updated[holder.label] = price
        return updated

    async def async_set_holder_spool(self, serial: str, number: int) -> int:
        """Declare which library spool sits on one of the two holders.

        An empty serial clears that holder. A spool sits on one holder at a
        time, so declaring it on one takes it off the other.
        """
        holder = holder_numbered(number) or HOLDERS[0]
        async with self._tag_write_lock:
            changed = await self.hass.async_add_executor_job(
                self.store.set_holder, serial, holder.mark, TAG_MARKS
            )
        if changed:
            await self.async_request_refresh()
            self.sync_slot_prices()
        return changed

    # ── is a spool actually on the second holder ─────────────────────────────
    def observe_second_holder(self, state: str | None) -> bool | None:
        """Note what the second holder's own sensor says; no answer keeps the last."""
        text = str(state or "").strip()
        if text.lower() in _NO_ANSWER:
            return self.external_loaded_2
        self.external_loaded_2 = text != "?" and text.lower() != "empty"
        return self.external_loaded_2

    def holders_report(self) -> list[dict[str, Any]]:
        """What the tags card needs to know about each holder.

        ``loaded`` is None for a holder whose sensor is not configured, which
        the card reads as "do not gate the chip on it".
        """
        return [
            {
                "holder": holder.number,
                "side": holder.side,
                "label": holder.label,
                "chip": holder.chip,
                "serial": (self.external_tag_on(holder) or {}).get("serial", ""),
                "loaded": self._holder_loaded(holder),
            }
            for holder in HOLDERS
        ]

    # ── surviving a restart ──────────────────────────────────────────────────
    def dual_state(self) -> dict[str, Any]:
        """What the breakdown sensor stores alongside its snapshot."""
        return {"external_loaded_2": self.external_loaded_2, "job_holder": self.job_holder}

    def restore_dual_state(self, stored: Any) -> None:
        """Take back what was stored; anything read live since then stands."""
        if not isinstance(stored, dict):
            return
        loaded = stored.get("external_loaded_2")
        if isinstance(loaded, bool) and self.external_loaded_2 is None:
            self.external_loaded_2 = loaded
        noted = stored.get("job_holder")
        if isinstance(noted, dict) and self.job_holder is None:
            self.job_holder = noted


@callback
def async_track_second_holder(hass: HomeAssistant, entry: ConfigEntry, coordinator: Any) -> None:
    """Follow the second holder's sensor, the way the first one's is followed."""
    entity = coordinator.entity_of(CONF_EXTERNAL_SPOOL_2)
    if not entity:
        return

    @callback
    def _changed(event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        if new_state is None:
            return
        before = coordinator.external_loaded_2
        if coordinator.observe_second_holder(new_state.state) != before:
            coordinator.async_update_listeners()

    entry.async_on_unload(async_track_state_change_event(hass, [entity], _changed))

    # Whatever the printer says right now outranks the restored answer.
    current = hass.states.get(entity)
    if current is not None:
        coordinator.observe_second_holder(current.state)


# ── finding out whether a printer is one ─────────────────────────────────────
def find_holders(entries: list[Any], devices: Any) -> dict[str, Any] | None:
    """A printer's two holder sensors, by side; None unless it has two hotends.

    The printer integration gives a dual-hotend printer two external-spool
    sensors, each on a device of its own, and every other printer just one —
    so two of them is the mark of a dual-hotend printer. ``entries`` is every
    entity of the printer and its accessories, disabled ones included: a
    holder whose sensor is switched off is still a holder.

    Which sensor is which holder's is told by the devices' names. A sensor is
    only handed out when both sides are told apart beyond doubt (and it is
    enabled): a pairing made on a guess would swap the holders silently,
    where a sensor box left empty is at least seen.
    """
    sensors = [
        entry
        for entry in entries
        if entry.translation_key == _HOLDER_SENSOR_KEY
        and str(entry.entity_id).startswith("sensor.")
    ]
    if len(sensors) < 2:
        return None

    found: dict[str, Any] = {CONF_DUAL_NOZZLE: True}
    by_side: dict[str, list[Any]] = {}
    for entry in sensors:
        device = devices.async_get(entry.device_id) if entry.device_id else None
        name = str(getattr(device, "name", "") or "")
        for holder in HOLDERS:
            if name.endswith(holder.device_suffix):
                by_side.setdefault(holder.side, []).append(entry)
    if len(sensors) == 2 and all(len(by_side.get(h.side, [])) == 1 for h in HOLDERS):
        for holder in HOLDERS:
            entry = by_side[holder.side][0]
            if not getattr(entry, "disabled_by", None):
                found[holder.sensor] = entry.entity_id
    return found


def holder_sensors(hass: HomeAssistant, family: set[str]) -> dict[str, Any] | None:
    """:func:`find_holders` for a printer's device family."""
    entities = er.async_get(hass)
    entries = [
        entry
        for device_id in family
        for entry in er.async_entries_for_device(
            entities, device_id, include_disabled_entities=True
        )
    ]
    return find_holders(entries, dr.async_get(hass))


def dual_slots(
    lines: list[str], unpaired: list[str], derived: list[str]
) -> tuple[list[str], list[str]]:
    """The slot list for a dual-hotend printer: trays only, and all of them.

    The print-weight attributes only ever list what the current job draws
    from — and while a holder is the active one they name the holder and no
    tray at all, which on these printers is half of every mixed print. So a
    holder read off the attributes is dropped (holders are not slots), and
    the trays the attributes did not name are added from the AMS devices.

    What was read off the attributes stays the authority: a derived line is
    added only for a tray none of those lines claimed, under an attribute
    none of them carries.
    """
    kept = [
        str(line)
        for line in lines
        if str(line).split(SLOT_SEPARATOR)[0].strip() not in EXTERNAL_SPOOL_ATTRIBUTES
    ]
    named = {line.split(SLOT_SEPARATOR)[0].strip() for line in kept}
    free = set(unpaired)
    for line in derived:
        parts = [p.strip() for p in line.split(SLOT_SEPARATOR)]
        tray = parts[2] if len(parts) > 2 else ""
        if parts[0] in named or tray not in free:
            continue
        kept.append(line)
        named.add(parts[0])
        free.discard(tray)
    return kept, [tray for tray in unpaired if tray in free]


@callback
def async_adopt(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Mark an entry made before the flag existed, if its printer has two hotends.

    Such an entry was set up as a single-nozzle printer, which is what loses
    half of a mixed job. So when it loads, the printer's device is looked at
    once more: the flag is set, the holders' sensors are assigned by side,
    the slot list is completed from the AMS devices, and a holder that was
    listed as a slot is taken off it along with its price number.

    Any other printer's entry is left exactly as it is. An answer already
    given — by setup, by this, or by the switch in the options — is final.
    """
    options = {**entry.data, **entry.options}
    if options.get(CONF_DUAL_NOZZLE) is not None:
        return

    # Local imports: both of those modules import this one.
    from .coordinator import parse_slots
    from .discovery import TRAY_KEY, _family, _root_device, _slots_from_devices

    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    device_id = None
    for key in (CONF_PRINT_STATUS, CONF_PRINT_WEIGHT):
        known = entities.async_get(options[key]) if options.get(key) else None
        if known and known.device_id:
            device_id = _root_device(devices, known.device_id)
            break
    if not device_id:
        return
    family = _family(hass, device_id)
    found = holder_sensors(hass, family)
    if not found:
        return

    existing = [str(line) for line in options.get(CONF_SLOTS) or []]
    trays = sorted(
        (
            tray
            for member in family
            for tray in er.async_entries_for_device(
                entities, member, include_disabled_entities=False
            )
            if tray.translation_key == TRAY_KEY
        ),
        key=lambda tray: tray.entity_id,
    )
    claimed = {
        parts[2].strip()
        for parts in (line.split(SLOT_SEPARATOR) for line in existing)
        if len(parts) > 2
    }
    derived, _underived = _slots_from_devices(trays, devices)
    slots, _left = dual_slots(
        existing, [t.entity_id for t in trays if t.entity_id not in claimed], derived
    )

    # The price number of a holder that was listed as a slot goes with it.
    for slot in parse_slots(existing):
        if slot.attribute in EXTERNAL_SPOOL_ATTRIBUTES:
            stale = entities.async_get_entity_id(
                "number", DOMAIN, f"{entry.entry_id}_{slot.price_key}"
            )
            if stale:
                entities.async_remove(stale)

    _LOGGER.info(
        "%s: the printer has two hotends, switching to dual-nozzle handling (%s)",
        entry.title,
        ", ".join(f"{key}: {value}" for key, value in found.items() if key != CONF_DUAL_NOZZLE)
        or "no holder sensor assigned",
    )
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, **found, CONF_SLOTS: slots}
    )
