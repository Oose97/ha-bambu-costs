"""The Bambu Print Costs integration."""

from __future__ import annotations

import logging
import os
import re
from time import monotonic
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    Event,
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import EventStateChangedData, async_track_state_change_event

from .cards import async_register as async_register_cards
from .cards import async_unregister as async_unregister_cards

from .const import (
    ANNOUNCE_REPEAT_S,
    ATTR_DELTA,
    ATTR_DISABLED,
    ATTR_ENTRY_ID,
    ATTR_ID,
    ATTR_PRICE,
    ATTR_ROWS,
    ATTR_HOLDER,
    ATTR_SERIAL,
    ATTR_TAGS,
    CONF_CAMERA,
    CONF_END_TIME,
    CONF_EXTERNAL_SPOOL,
    CONF_FILAMENT_INVENTORY,
    CONF_PRINT_STATUS,
    DISCONNECTED_STATES,
    DOMAIN,
    EMPTY_TAG_UIDS,
    EVENT,
    PLATFORMS,
    FINISHED_STATES,
    RESUME_STATES,
    RUNNING_STATES,
    SERVICE_ADD_JOB,
    SERVICE_ADJUST_BACKLOG,
    SERVICE_CAPTURE_COVER,
    SERVICE_DRAFT_JOB,
    SERVICE_IMPORT_LEGACY,
    SERVICE_LOG_JOB,
    SERVICE_REFRESH,
    SERVICE_SET_EXTERNAL_SPOOL,
    SERVICE_SET_TAG_DISABLED,
    SERVICE_SET_TAG_PRICE,
    SERVICE_SYNC_SLOT_PRICES,
    SERVICE_UPDATE_CURRENT_JOB,
    SERVICE_WRITE_BACKLOG,
    SERVICE_WRITE_JOBS,
    SERVICE_WRITE_TAGS,
    URL_COVERS,
)
from .coordinator import BambuCostsCoordinator
from .dual_nozzle import async_adopt, async_track_second_holder
from .storage import as_float

_LOGGER = logging.getLogger(__name__)

_SERVICES_DONE = f"{DOMAIN}_services_registered"

_TAG_SCHEMA = vol.Schema(
    {
        vol.Optional("filament"): cv.string,
        vol.Optional("color_code"): cv.string,
        vol.Optional("color_name"): cv.string,
        vol.Optional("serial"): cv.string,
        # The spool's second RFID tag. Must be listed: REMOVE_EXTRA drops any
        # key the schema does not name, which would strip pairings on save.
        vol.Optional("serial_2"): cv.string,
        # Same for the learned cloud spool id — a save must not shed it.
        vol.Optional("tray_uuid"): cv.string,
        # And the synced grams left. Blank means unknown, so both shapes pass.
        vol.Optional("remaining_g"): vol.Any(vol.Coerce(float), cv.string),
        # And which spool is on the external holder — a save must keep it.
        vol.Optional("external"): vol.Any(cv.boolean, cv.string),
        # A dual-hotend printer's second holder; ignored for any other.
        vol.Optional("external_2"): vol.Any(cv.boolean, cv.string),
        vol.Optional("cost_per_kg"): vol.Coerce(float),
        vol.Optional("disabled"): vol.Any(cv.boolean, cv.string),
    },
    extra=vol.REMOVE_EXTRA,
)

_WRITE_TAGS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_TAGS): vol.All(cv.ensure_list, [_TAG_SCHEMA]),
    }
)

# One edited job-log row, in the shape the job_log sensor publishes, plus
# orig_ts — the timestamp the row was loaded with, which is what matches it to
# a file row even after the visible timestamp has been edited. As with tags,
# every key must be listed: REMOVE_EXTRA drops what the schema does not name.
_JOB_ROW_SCHEMA = vol.Schema(
    {
        vol.Required("orig_ts"): cv.string,
        vol.Optional("ts"): cv.string,
        vol.Optional("job"): cv.string,
        vol.Optional("time"): cv.string,
        vol.Optional("mins"): vol.Coerce(float),
        vol.Optional("layers"): vol.Coerce(float),
        vol.Optional("weight"): vol.Coerce(float),
        vol.Optional("length"): vol.Coerce(float),
        vol.Optional("nozzle"): cv.string,
        vol.Optional("nozzle_type"): cv.string,
        vol.Optional("kwh"): vol.Coerce(float),
        vol.Optional("f_cost"): vol.Coerce(float),
        vol.Optional("p_cost"): vol.Coerce(float),
        vol.Optional("cost"): vol.Coerce(float),
        vol.Optional("cover"): cv.string,
        vol.Optional("types"): cv.string,
        vol.Optional("trays"): list,
        vol.Optional("layers_done"): vol.Coerce(float),
        vol.Optional("status"): cv.string,
        vol.Optional("finish_est"): cv.string,
        # Remove the matched row instead of replacing it.
        vol.Optional("delete"): cv.boolean,
    },
    extra=vol.REMOVE_EXTRA,
)

_WRITE_JOBS_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ROWS): vol.All(cv.ensure_list, [_JOB_ROW_SCHEMA]),
    }
)

# add_job appends one explicit row — the failed-print form's save. The same
# row shape, minus the identity/delete keys that only make sense for edits.
_ADD_JOB_ROW_SCHEMA = vol.Schema(
    {
        vol.Optional("ts"): cv.string,
        vol.Optional("job"): cv.string,
        vol.Optional("time"): cv.string,
        vol.Optional("mins"): vol.Coerce(float),
        vol.Optional("layers"): vol.Coerce(float),
        vol.Optional("weight"): vol.Coerce(float),
        vol.Optional("length"): vol.Coerce(float),
        vol.Optional("nozzle"): cv.string,
        vol.Optional("nozzle_type"): cv.string,
        vol.Optional("kwh"): vol.Coerce(float),
        vol.Optional("f_cost"): vol.Coerce(float),
        vol.Optional("p_cost"): vol.Coerce(float),
        vol.Optional("cost"): vol.Coerce(float),
        vol.Optional("cover"): cv.string,
        vol.Optional("types"): cv.string,
        vol.Optional("trays"): list,
        vol.Optional("layers_done"): vol.Coerce(float),
        vol.Optional("status"): cv.string,
        vol.Optional("finish_est"): cv.string,
    },
    extra=vol.REMOVE_EXTRA,
)

_ADD_JOB_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required("row"): _ADD_JOB_ROW_SCHEMA,
        vol.Optional("capture_cover", default=True): cv.boolean,
        vol.Optional("update_totals", default=False): cv.boolean,
    }
)

_CAPTURE_COVER_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        # Names the stored file, so a retake overwrites rather than piles up.
        vol.Required("timestamp"): cv.string,
    }
)

# The Printing-now card's edits: only fields that are safe to decide before
# the job ends. Everything measured at finish — duration, energy, power, the
# timestamp, the cover — is deliberately absent, and REMOVE_EXTRA makes any
# attempt to sneak one in a silent no-op rather than a stored lie.
_TRAY_PATCH_SCHEMA = vol.Schema(
    {
        vol.Optional("label"): cv.string,
        vol.Optional("type"): cv.string,
        vol.Optional("name"): cv.string,
        vol.Optional("color"): cv.string,
        vol.Optional("weight"): vol.Coerce(float),
        vol.Optional("price"): vol.Coerce(float),
        vol.Optional("cost"): vol.Coerce(float),
    },
    extra=vol.REMOVE_EXTRA,
)

_OVERLAY_PATCH_SCHEMA = vol.Schema(
    {
        vol.Optional("job"): cv.string,
        vol.Optional("layers"): vol.Coerce(float),
        vol.Optional("weight"): vol.Coerce(float),
        vol.Optional("length"): vol.Coerce(float),
        vol.Optional("nozzle"): cv.string,
        vol.Optional("nozzle_type"): cv.string,
        vol.Optional("types"): cv.string,
        vol.Optional("f_cost"): vol.Coerce(float),
        vol.Optional("trays"): vol.Schema({cv.string: _TRAY_PATCH_SCHEMA}),
    },
    extra=vol.REMOVE_EXTRA,
)

_UPDATE_CURRENT_JOB_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Optional("patch"): _OVERLAY_PATCH_SCHEMA,
        vol.Optional("clear", default=False): cv.boolean,
    }
)

_TYPED_PRICE = re.compile(r"[^\d\s.,+-]{0,3}\s*(\d+(?:[.,]\d+)?)\s*[^\d\s.,+-]{0,8}")


def _price(value: Any) -> float:
    """A price as a person types it.

    A price can arrive straight from a notification reply, so a decimal
    comma is as good as a point and a currency sign or code before or
    after the figure is let through: "7.11", "7,11" and "7,11 €" are the
    same price. Anything else is refused rather than guessed at, with a
    ValueError.
    """
    if isinstance(value, bool):
        raise ValueError("not a price")
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        match = _TYPED_PRICE.fullmatch(str(value).strip())
        if not match:
            raise ValueError(f"not a price: {value!r}")
        number = float(match.group(1).replace(",", "."))
    if not 0 <= number < 1_000_000:
        raise ValueError(f"not a price: {value!r}")
    return number


_SET_PRICE_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_SERIAL): cv.string,
        # Taken as text and read by the service itself. A reply that is
        # not a price is something the automation that asked should hear
        # about and carry on from — and a script stops dead on a schema
        # error, whatever its continue_on_error says.
        vol.Required(ATTR_PRICE): cv.string,
    }
)

# Retire a spool (or bring it back) by either of its serials.
_SET_DISABLED_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_SERIAL): cv.string,
        vol.Optional(ATTR_DISABLED, default=True): cv.boolean,
    }
)

# One backlog line, in the shape the backlog sensor publishes. A line with
# no id is new and is given one.
_BACKLOG_ROW_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ID): cv.string,
        vol.Required("filament"): cv.string,
        vol.Optional("color_code"): cv.string,
        vol.Optional("color_name"): cv.string,
        vol.Optional("quantity"): vol.Coerce(float),
        vol.Optional("note"): cv.string,
    },
    extra=vol.REMOVE_EXTRA,
)

_WRITE_BACKLOG_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ROWS): vol.All(cv.ensure_list, [_BACKLOG_ROW_SCHEMA]),
    }
)

# Take a spool off a line (the default), or put some on.
_ADJUST_BACKLOG_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_ID): cv.string,
        vol.Optional(ATTR_DELTA, default=-1): vol.Coerce(int),
    }
)

# Which library spool sits on the external holder. An empty (or absent)
# serial clears the declaration.
_SET_EXTERNAL_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Optional(ATTR_SERIAL, default=""): cv.string,
        # Which holder, on a dual-hotend printer: 1 the right one, 2 the left.
        vol.Optional(ATTR_HOLDER, default=1): vol.Coerce(int),
    }
)

_LOG_JOB_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Optional("job"): cv.string,
        vol.Optional("print_time_min"): vol.Coerce(float),
        vol.Optional("print_time"): cv.string,
        vol.Optional("layers"): vol.Coerce(float),
        vol.Optional("length_m"): vol.Coerce(float),
        vol.Optional("nozzle_size"): cv.string,
        vol.Optional("nozzle_type"): cv.string,
        vol.Optional("filament_type"): cv.string,
        vol.Optional("filament_cost"): vol.Coerce(float),
        vol.Optional("power_cost"): vol.Coerce(float),
        vol.Optional("energy_kwh"): vol.Coerce(float),
        vol.Optional("capture_cover", default=True): cv.boolean,
        vol.Optional("update_totals", default=True): cv.boolean,
        # The integration logs finished jobs itself; a second call for the
        # same job is skipped unless this is set.
        vol.Optional("force", default=False): cv.boolean,
    }
)

_REFRESH_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): cv.string})

_IMPORT_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Optional("tags_path"): cv.string,
        vol.Optional("jobs_path"): cv.string,
        vol.Optional("covers_path"): cv.string,
        vol.Optional("replace", default=False): cv.boolean,
    }
)


def _safe_path(hass: HomeAssistant, path: str | None, must_be_dir: bool = False) -> str | None:
    """Resolve a user-supplied path, refusing anything outside the config dir.

    Import reads a path chosen in a service call, so it is confined to Home
    Assistant's own configuration directory rather than the whole filesystem.
    """
    if not path:
        return None

    resolved = os.path.realpath(path)
    config_root = os.path.realpath(hass.config.config_dir)
    try:
        inside = os.path.commonpath([resolved, config_root]) == config_root
    except ValueError:  # different drives on Windows
        inside = False
    if not inside:
        raise ServiceValidationError(
            f"'{path}' is outside the Home Assistant configuration directory"
        )

    exists = os.path.isdir(resolved) if must_be_dir else os.path.isfile(resolved)
    if not exists:
        raise ServiceValidationError(f"'{path}' does not exist")
    return resolved


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Bambu Print Costs from a config entry."""
    # An entry made before dual-hotend printers were told apart is looked at
    # once more. Any other printer's entry is left as it is, and a look that
    # fails must never be what stops an entry from loading.
    try:
        async_adopt(hass, entry)
    except Exception:  # noqa: BLE001
        _LOGGER.exception("Could not check whether the printer has two hotends")
    coordinator = BambuCostsCoordinator(hass, entry)
    await hass.async_add_executor_job(coordinator.store.ensure)
    # The Printing-now card's edits to the current job, from before a restart.
    coordinator.overlay = await hass.async_add_executor_job(
        coordinator.store.read_overlay
    )
    await coordinator.async_config_entry_first_refresh()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    # The charge button is gone — the jobs card's failed/finished print forms
    # bank a partial job's filament with edited figures instead of the full
    # plan. An install from before would keep the orphan forever otherwise.
    registry = er.async_get(hass)
    stale = registry.async_get_entity_id(
        "button", DOMAIN, f"{entry.entry_id}_charge_filament"
    )
    if stale:
        registry.async_remove(stale)

    await async_register_cards(hass)
    _async_register_services(hass)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _async_track_print_status(hass, entry, coordinator)
    _async_track_finish_estimate(hass, entry, coordinator)
    _async_track_external_spool(hass, entry, coordinator)
    if coordinator.dual_nozzle:
        async_track_second_holder(hass, entry, coordinator)
    _async_track_trays(hass, entry, coordinator)
    _async_track_inventory(hass, entry, coordinator)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    return True


@callback
def _async_track_print_status(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: BambuCostsCoordinator
) -> None:
    """Re-mirror slot prices when a print starts and when it ends."""
    status_entity = coordinator.entity_of(CONF_PRINT_STATUS)
    if not status_entity:
        return

    @callback
    def _status_changed(event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None:
            return

        now = new_state.state.lower()
        before = old_state.state.lower() if old_state is not None else None

        started = now in RUNNING_STATES and before not in RUNNING_STATES
        finished = now in FINISHED_STATES and before not in FINISHED_STATES
        if not (started or finished):
            return

        # Coming back to running from a pause, or from a failure the printer
        # recovered out of — an AMS jam, say — is the same job continuing. Only
        # a start from idle/slicing/prepare is new work, and only that may
        # discard the remembered per-slot split.
        #
        # A start out of a disconnected state is ambiguous: the printer prints
        # perfectly well without Home Assistant watching, so it may be
        # re-announcing a job that never stopped, or reporting one that began
        # while contact was lost. The task name decides, and where it cannot,
        # the coordinator errs towards resuming.
        resumed = started and (
            before is None
            or before in RESUME_STATES
            or (before in DISCONNECTED_STATES and coordinator.resumes_marked_job())
        )

        if started:
            idle_cost = coordinator.mark_print_start(new_job=not resumed)
            if resumed:
                _LOGGER.info("Print resumed; meters left as they were")
            else:
                coordinator.forget_last_breakdown()
                _LOGGER.info(
                    "Print started; idle since the last one cost %.4f %s",
                    idle_cost,
                    coordinator.currency,
                )
        else:
            spent = coordinator.mark_print_end()
            if spent is None:
                _LOGGER.info("Printer reconnected reporting %s; meters resynced", now)
            else:
                _LOGGER.info(
                    "Print ended; electricity cost %.4f %s", spent, coordinator.currency
                )
                # Only genuine completions are logged — an abort's weight is
                # the job's *planned* weight, so logging it would bill a
                # first-layer failure in full. The jobs card's failed-print
                # form stays the deliberate path for partial jobs.
                if now in ("finish", "finished") and coordinator.auto_log:
                    entry.async_create_task(hass, coordinator.async_auto_log())

        updated = coordinator.sync_slot_prices()
        if updated:
            _LOGGER.info("Slot prices synced from tags: %s", updated)

        # The tag library publishes which slots the running print draws
        # from — push that out now rather than on the next timed refresh,
        # so the card's live dots track the print, not the poll.
        coordinator.async_update_listeners()

    entry.async_on_unload(
        async_track_state_change_event(hass, [status_entity], _status_changed)
    )

    # A print already underway when this runs produces no transition to
    # observe — the case is a config-entry reload mid-print (an options save,
    # or the UI's Reload button), where the fresh coordinator would otherwise
    # treat the eventual finish as a reconnect resync and never log the job.
    # Resuming keeps the restored markers, so the electricity integral runs
    # right through the reload.
    current = hass.states.get(status_entity)
    if current is not None and current.state.lower() in RUNNING_STATES:
        coordinator.mark_print_start(new_job=False)
        _LOGGER.info("A print is already running; resuming its meters")


@callback
def _async_track_finish_estimate(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: BambuCostsCoordinator
) -> None:
    """Pin the printer's finish estimate once it reports one for the job.

    The start transition usually comes before the end-time sensor has
    caught up — it still shows the previous job's finish, or nothing — so
    the capture at start often finds nothing to pin. Following the sensor
    itself closes that gap; the capture is a no-op once the job has one.
    """
    entity = coordinator.entity_of(CONF_END_TIME)
    if not entity:
        return

    @callback
    def _changed(event: Event[EventStateChangedData]) -> None:
        if event.data.get("new_state") is None or coordinator.finish_estimate:
            return
        pinned = coordinator.capture_finish_estimate()
        if pinned:
            _LOGGER.debug("Finish estimate pinned for the running job: %s", pinned)

    entry.async_on_unload(
        async_track_state_change_event(hass, [entity], _changed)
    )


@callback
def _async_track_external_spool(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: BambuCostsCoordinator
) -> None:
    """Follow the printer's external-spool sensor, if one is configured.

    The tags card shows the EXT chip only while the printer reports a spool
    on the holder. Unavailable keeps the last answer (the restored one at
    startup, when the printer is off), so the chip survives a power-down.
    """
    entity = coordinator.entity_of(CONF_EXTERNAL_SPOOL)
    if not entity:
        return

    @callback
    def _changed(event: Event[EventStateChangedData]) -> None:
        new_state = event.data.get("new_state")
        if new_state is None:
            return
        before = coordinator.external_loaded
        if coordinator.observe_external_spool(new_state.state) != before:
            coordinator.async_update_listeners()

    entry.async_on_unload(
        async_track_state_change_event(hass, [entity], _changed)
    )

    # Whatever the printer says right now outranks the restored answer.
    current = hass.states.get(entity)
    if current is not None:
        coordinator.observe_external_spool(current.state)


@callback
def _async_track_trays(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: BambuCostsCoordinator
) -> None:
    """Follow the trays, so a slot's price reflects what is loaded right now.

    Loading a spool sets the slot's price from its tag; unloading one drops it
    to 0. Watching the tray entities is what makes that immediate instead of
    waiting for the next print to start.

    The same events carry newly read RFID tags, so a spool the library has
    never seen is added here rather than needing to be typed in by hand.
    """
    by_entity: dict[str, Any] = {}
    for slot in coordinator.slots:
        if slot.entity:
            by_entity.setdefault(slot.entity, slot)
    if not by_entity:
        return

    # When each piece of news about each spool was last said.
    said_at: dict[tuple[str, str], float] = {}

    def _worth_saying(kind: str, serial: str) -> bool:
        """Once per spool and kind of news, however its tray flickers."""
        key = (kind, serial.lower())
        if monotonic() - said_at.get(key, float("-inf")) < ANNOUNCE_REPEAT_S:
            return False
        said_at[key] = monotonic()
        return True

    @callback
    def _tray_changed(event: Event[EventStateChangedData]) -> None:
        # State-change events also fire on attribute changes, which is exactly
        # what a tag being read or cleared looks like. sync_slot_prices only
        # writes where the value actually moved, so this stays quiet.
        updated = coordinator.sync_slot_prices()
        if updated:
            _LOGGER.debug("Tray change; slot prices updated: %s", updated)

        new_state = event.data.get("new_state")
        old_state = event.data.get("old_state")
        if new_state is None:
            return

        # A spool running out shows here first: the slot the print was
        # feeding from reads empty. Announced now, because the tag is gone
        # from the new state and this is the last moment it can be named.
        emptied = by_entity.get(event.data["entity_id"])
        if emptied is not None:
            ran_out = coordinator.spool_ran_out(emptied, old_state, new_state)
            # Said once: a tray that flickers between loaded and empty on its
            # way there would otherwise ask the same question again.
            if ran_out and _worth_saying(ran_out["type"], ran_out["serial"]):
                _LOGGER.info(
                    "The spool in %s ran out mid-print: %s %s (%s)",
                    ran_out["slot"],
                    ran_out["filament"],
                    ran_out["color_name"],
                    ran_out["serial"],
                )
                hass.bus.async_fire(EVENT, ran_out)

        # Only a tag_uid that actually changed is a scan. Trays report their
        # remaining percentage and drying state continuously, and re-adding on
        # every one of those would hammer the CSV for no reason.
        serial = str(new_state.attributes.get("tag_uid") or "").strip()
        before = str((old_state.attributes.get("tag_uid") if old_state else "") or "").strip()
        if not serial or serial.lower() in EMPTY_TAG_UIDS:
            return

        slot = by_entity.get(event.data["entity_id"])
        if slot is None:
            return

        if serial == before:
            # Same tag as before — not a scan. The one thing still worth
            # reacting to is the remaining % arriving late: the AMS reads the
            # tag first and works out the fill level seconds afterwards, so
            # the load event fires with remain still -1. Catch the moment it
            # becomes real; steady-state remain updates never land here,
            # because their previous value is already valid.
            now_r = as_float(new_state.attributes.get("remain"), -1.0)
            was_r = as_float(
                (old_state.attributes.get("remain") if old_state else None), -1.0
            )
            if not 0.0 <= now_r <= 100.0 or 0.0 <= was_r <= 100.0:
                return

            async def _late() -> None:
                grams = await coordinator.async_apply_load_remaining(slot)
                if grams is not None:
                    _LOGGER.debug(
                        "Remaining for the spool in %s set from the tray"
                        " (late read): %.0f g",
                        slot.label,
                        grams,
                    )

            entry.async_create_task(hass, _late())
            return

        # Whether the tag appeared in a tray that Home Assistant had sight of.
        # A printer switched on, or reconnecting, reports every tray afresh:
        # those tags were there all along, and nothing was loaded.
        loaded_now = (
            old_state is not None
            and str(old_state.state or "").strip().lower() not in DISCONNECTED_STATES
        )

        async def _add() -> None:
            added = await coordinator.async_add_scanned_tag(slot)
            if added and not added.get("claimed"):
                _LOGGER.info(
                    "New spool scanned in %s: %s %s (%s) — set its price in the tags card",
                    slot.label,
                    added["filament"],
                    added["color_name"],
                    added["serial"],
                )
                # The row exists now, so the slot can take its price from it.
                coordinator.sync_slot_prices()
            # New spool or old, this is the moment both of its identifiers
            # are visible at once — learn the cloud spool id, and let it
            # pair the two sides of a spool that scanned in separately.
            learned = await coordinator.async_learn_tray_uuid(slot)
            if learned and "paired_with" in learned:
                _LOGGER.info(
                    "Paired the spool in %s with its other tag %s via the "
                    "shared spool id",
                    slot.label,
                    learned["paired_with"],
                )
            elif learned:
                _LOGGER.debug(
                    "Learned spool id for the tag in %s", slot.label
                )
            # After the learn, so a pairing it just made gets both rows.
            grams = await coordinator.async_apply_load_remaining(slot)
            if grams is not None:
                _LOGGER.debug(
                    "Remaining for the spool in %s set from the tray: %.0f g",
                    slot.label,
                    grams,
                )
            # A tag seen for the first time is a new spool — unless it just
            # paired up, which makes it the other side of one already known.
            # Said last, so whoever listens finds the library settled.
            if added and "paired_with" not in (learned or {}):
                hass.bus.async_fire(EVENT, coordinator.new_spool(slot, serial, added))
            elif added is None and loaded_now:
                # A tag the library knows. Worth a word only when it had been
                # retired: a spool is being loaded under a disabled tag.
                again = coordinator.disabled_spool_loaded(slot, serial)
                if again and _worth_saying(again["type"], serial):
                    _LOGGER.info(
                        "A disabled spool was loaded in %s: %s %s (%s)",
                        slot.label,
                        again["filament"],
                        again["color_name"],
                        serial,
                    )
                    hass.bus.async_fire(EVENT, again)

        entry.async_create_task(hass, _add())

    entry.async_on_unload(
        async_track_state_change_event(hass, list(by_entity), _tray_changed)
    )


@callback
def _async_track_inventory(
    hass: HomeAssistant, entry: ConfigEntry, coordinator: BambuCostsCoordinator
) -> None:
    """Keep the library's remaining grams current from the cloud inventory.

    The inventory sensor updates when the cloud's spool bookkeeping moves —
    a tray engaging, a print ending — so following its state changes is both
    prompt and cheap. The store writes only on actual differences, so a
    burst of updates costs reads, not file churn. One sync runs at setup so
    a restart never waits for the next spool event to catch up.
    """
    entity = coordinator.entity_of(CONF_FILAMENT_INVENTORY)
    if not entity:
        return

    async def _sync() -> None:
        result = await coordinator.async_sync_inventory()
        if result and (result["updated"] or result["seeded"]):
            _LOGGER.info(
                "Filament inventory: %s remaining value(s) refreshed, "
                "%s spool(s) added to the library",
                result["updated"],
                result["seeded"],
            )

    @callback
    def _changed(_event: Event[EventStateChangedData]) -> None:
        entry.async_create_task(hass, _sync())

    entry.async_on_unload(
        async_track_state_change_event(hass, [entity], _changed)
    )
    entry.async_create_task(hass, _sync())


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data[DOMAIN].pop(entry.entry_id, None)
    return unloaded


async def _async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Clean the Lovelace resources up when the last entry is deleted."""
    if not hass.data.get(DOMAIN):
        await async_unregister_cards(hass)


# ── services ─────────────────────────────────────────────────────────────────
def _resolve(hass: HomeAssistant, call: ServiceCall) -> BambuCostsCoordinator:
    """Pick the config entry a service call targets."""
    entries: dict[str, BambuCostsCoordinator] = hass.data.get(DOMAIN, {})
    entry_id = call.data.get(ATTR_ENTRY_ID)

    if entry_id:
        if entry_id not in entries:
            raise ServiceValidationError(f"No loaded Bambu Print Costs entry '{entry_id}'")
        return entries[entry_id]

    if not entries:
        raise ServiceValidationError("No Bambu Print Costs entry is loaded")
    if len(entries) > 1:
        raise ServiceValidationError(
            "Several Bambu Print Costs entries are loaded — pass entry_id to pick one"
        )
    return next(iter(entries.values()))


def _async_register_services(hass: HomeAssistant) -> None:
    if hass.data.get(_SERVICES_DONE):
        return
    hass.data[_SERVICES_DONE] = True

    async def _write_tags(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        written = await coordinator.async_write_tags(call.data[ATTR_TAGS])
        return {"written": written}

    async def _write_jobs(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        try:
            written = await coordinator.async_write_jobs(call.data[ATTR_ROWS])
        except LookupError as err:
            # An unmatchable row means the file changed under the editor —
            # a user problem with a user remedy, not an internal failure.
            raise ServiceValidationError(str(err)) from err
        return {"written": written}

    def _spool(coordinator: BambuCostsCoordinator, serial: str) -> dict[str, Any]:
        """The spool a serial belongs to, by name.

        These services are what a notification button or a typed reply
        ends in, and the person who answered deserves to be told what was
        done to which spool — so the answer carries the names. Blank for a
        serial the library does not have.
        """
        tag = coordinator.tag_for_serial(serial) or {}
        return {
            "filament": tag.get("filament") or "",
            "color_name": tag.get("color_name") or "",
        }

    async def _set_tag_price(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        try:
            price = _price(call.data[ATTR_PRICE])
        except ValueError as err:
            raise ServiceValidationError(
                f"'{call.data[ATTR_PRICE]}' is not a price"
            ) from err
        changed = await coordinator.async_set_tag_price(call.data[ATTR_SERIAL], price)
        # The price is given back as it was understood: typed as "7,11 €",
        # it is worth seeing that 7.11 is what was stored.
        return {
            "changed": changed,
            "price": price,
            **_spool(coordinator, call.data[ATTR_SERIAL]),
        }

    async def _set_tag_disabled(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        changed = await coordinator.async_set_tag_disabled(
            call.data[ATTR_SERIAL], call.data[ATTR_DISABLED]
        )
        return {"changed": changed, **_spool(coordinator, call.data[ATTR_SERIAL])}

    async def _write_backlog(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        written = await coordinator.async_write_backlog(call.data[ATTR_ROWS])
        return {"written": written}

    async def _adjust_backlog(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        row = await coordinator.async_adjust_backlog(
            call.data[ATTR_ID], call.data[ATTR_DELTA]
        )
        if row is None:
            raise ServiceValidationError(
                f"No backlog line '{call.data[ATTR_ID]}' — it may have been deleted"
            )
        return {
            "quantity": row["quantity"],
            "filament": row["filament"],
            "color_name": row["color_name"],
        }

    async def _set_external_spool(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        holder = call.data[ATTR_HOLDER]
        if coordinator.dual_nozzle:
            if holder not in (1, 2):
                raise ServiceValidationError("holder is 1 (right) or 2 (left)")
            changed = await coordinator.async_set_holder_spool(
                call.data[ATTR_SERIAL], holder
            )
            return {"changed": changed}
        if holder != 1:
            raise ServiceValidationError(
                "This printer is not set up as a dual-nozzle one: it has one external holder"
            )
        changed = await coordinator.async_set_external_spool(call.data[ATTR_SERIAL])
        return {"changed": changed}

    async def _log_job(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        overrides: dict[str, Any] = {
            k: v
            for k, v in call.data.items()
            if k not in (ATTR_ENTRY_ID, "capture_cover", "update_totals", "force")
        }
        return await coordinator.async_log_current_job(
            overrides,
            capture_cover=call.data.get("capture_cover", True),
            update_totals=call.data.get("update_totals", True),
            force=call.data.get("force", False),
        )

    async def _add_job(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        return await coordinator.async_add_job(
            call.data["row"],
            capture_cover=call.data.get("capture_cover", True),
            update_totals=call.data.get("update_totals", False),
        )

    async def _draft_job(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        return coordinator.draft_job()

    async def _update_current_job(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        return await coordinator.async_update_overlay(
            dict(call.data.get("patch") or {}), clear=call.data.get("clear", False)
        )

    async def _capture_cover(call: ServiceCall) -> ServiceResponse:
        """Shoot the camera now — the failed-print form's deliberate capture."""
        coordinator = _resolve(hass, call)
        camera = coordinator.entity_of(CONF_CAMERA)
        if not camera:
            raise ServiceValidationError("No printer camera is configured")
        stamp = (
            str(call.data["timestamp"]).replace("-", "").replace(":", "").replace(" ", "-")
        )
        cover = await coordinator.async_capture_cover(stamp, sources=[camera])
        if not cover:
            raise ServiceValidationError("The camera did not return a picture")
        entry_id = coordinator.entry.entry_id
        return {"cover": cover, "url": f"{URL_COVERS}/{entry_id}/covers/{cover}"}

    async def _refresh(call: ServiceCall) -> None:
        coordinator = _resolve(hass, call)
        await coordinator.async_request_refresh()

    async def _import_legacy(call: ServiceCall) -> ServiceResponse:
        from .migrate import import_files

        coordinator = _resolve(hass, call)
        tags_path = _safe_path(hass, call.data.get("tags_path"))
        jobs_path = _safe_path(hass, call.data.get("jobs_path"))
        covers_path = _safe_path(hass, call.data.get("covers_path"), must_be_dir=True)

        if not tags_path and not jobs_path:
            raise ServiceValidationError("Give at least one of tags_path or jobs_path")

        result = await hass.async_add_executor_job(
            import_files,
            coordinator.store,
            tags_path,
            jobs_path,
            covers_path,
            call.data.get("replace", False),
        )
        await coordinator.async_request_refresh()
        _LOGGER.info("Imported legacy data: %s", result)
        return dict(result)

    hass.services.async_register(
        DOMAIN,
        SERVICE_WRITE_TAGS,
        _write_tags,
        schema=_WRITE_TAGS_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_WRITE_JOBS,
        _write_jobs,
        schema=_WRITE_JOBS_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TAG_PRICE,
        _set_tag_price,
        schema=_SET_PRICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_TAG_DISABLED,
        _set_tag_disabled,
        schema=_SET_DISABLED_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_WRITE_BACKLOG,
        _write_backlog,
        schema=_WRITE_BACKLOG_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADJUST_BACKLOG,
        _adjust_backlog,
        schema=_ADJUST_BACKLOG_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_EXTERNAL_SPOOL,
        _set_external_spool,
        schema=_SET_EXTERNAL_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_LOG_JOB,
        _log_job,
        schema=_LOG_JOB_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_ADD_JOB,
        _add_job,
        schema=_ADD_JOB_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_DRAFT_JOB,
        _draft_job,
        schema=_REFRESH_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_UPDATE_CURRENT_JOB,
        _update_current_job,
        schema=_UPDATE_CURRENT_JOB_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_CAPTURE_COVER,
        _capture_cover,
        schema=_CAPTURE_COVER_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    async def _sync_slot_prices(call: ServiceCall) -> ServiceResponse:
        coordinator = _resolve(hass, call)
        return {"updated": coordinator.sync_slot_prices()}

    hass.services.async_register(DOMAIN, SERVICE_REFRESH, _refresh, schema=_REFRESH_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        SERVICE_SYNC_SLOT_PRICES,
        _sync_slot_prices,
        schema=_REFRESH_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_IMPORT_LEGACY,
        _import_legacy,
        schema=_IMPORT_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
