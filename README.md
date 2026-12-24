# Bambu Print Costs

<img src="brand/icon.svg" width="96" alt="">

A Home Assistant integration that works out what a 3D print actually cost — filament per
AMS slot, electricity, and a per-job history — and ships the Lovelace cards to manage it.

Point it at your printer during setup and the sensors are found for you. The filament
slots are free-form, so any AMS layout — or none — works.

![The print history card: per-job costs, energy, materials, per-slot filament use — and a failed print's red-washed row with its layers reading finished/total](docs/images/print_history_full_table.jpg)

## Highlights

- **Per-slot filament costing** from your own tag library, priced by the RFID tag of the
  spool actually loaded — a spool's two tags count as one spool. Cloned tags work like
  originals; generic untagged spools work too, priced by hand per slot or falling back
  to the default ([details](docs/filament.md)).
- **Electricity integrated, not estimated**: a variable tariff is charged as it moved
  during the print, standby between prints is counted, and even an aborted print's
  power reaches the total. Cross-checked against the energy counters, so a smart plug
  dropping off the network cannot silently under-bill a job.
- **A job log with pictures** — the slicer's render, or a camera photo of what actually
  came off the plate. Failed prints are never logged blind — the printer only reports
  *planned* weights, so that would bill a first-layer crash in full — but the jobs card
  logs them by hand: pre-filled, scaled to the layers that finished, and marked
  `[FAILED]` ([details](docs/entities.md#logging-a-finished-job)).
- **Spools scan themselves in**: loading an unknown tag appends a library row, named
  from Bambu's colour palette, ready for you to price.
- **A backlog for the shelf**: the spools bought and not opened yet, counted per type.
  A new spool, a spool that runs out mid-print and a disabled spool loaded again are
  announced as events, so a notification can ask what the spool cost, take it off the
  backlog, offer to disable the empty one, or bring a reused tag back at a new price ([details](docs/filament.md#the-backlog-spools-not-opened-yet)).
- **Five cards** — tag library editor, print history, a live *Printing now* view whose
  edits become the logged row, the filament backlog, and a quote calculator —
  registered automatically, no resource wrangling.
- **No automations required** — logging, meter snapshots, slot prices, durations and
  idle tracking are the integration's own job. The ones worth adding are notifications,
  and the [Automations](#automations) section has them ready to paste.
- Survives restarts, reconnects and mid-print dropouts without losing or double-counting
  a cent. One example: a Home Assistant restart mid-print loses the printer
  integration's per-slot weight attributes — this integration keeps its own snapshot of
  the split and restores it after the restart, so the job is still priced per slot
  instead of falling back to the default
  ([details](docs/filament.md#surviving-a-restart-mid-print)).

## Install

**HACS** → three-dot menu → _Custom repositories_ → add
`https://github.com/Oose97/ha-bambu-costs` as an **Integration**, then download it and
restart Home Assistant.

**Manually**: copy `custom_components/bambu_costs` into your `config/custom_components/`
and restart.

Then _Settings → Devices & Services → Add Integration → Bambu Print Costs_. Pick your
printer and the sensors are filled in for you — see [Setup](docs/setup.md).

Requires Home Assistant 2024.12+ and a printer integration whose sensors this reads —
in practice [ha-bambulab](https://github.com/greghesp/ha-bambulab). Every sensor is
picked during setup rather than wired to ha-bambulab's internals, so a fork or another
printer integration works too, as long as it exposes per-slot print weights.

## Documentation

### Setup

Go to [Setup](docs/setup.md) for more details.

- Pick the printer device and everything fills itself in — sensors matched by
  `translation_key`, slots read off the print weight sensor, or derived from the AMS
  devices when the printer is idle.
- Slots are free-form lines: `Attribute|Label|tray_sensor`. Re-scans are additive —
  configured slots are never dropped or relabelled.
- With an electricity price **sensor** set, it is what every calculation follows, live;
  the fixed price is only its fallback. Currency is free text and flows everywhere.

### Entities & services

Go to [Entities & services](docs/entities.md) for more details.

- Sensors for the live breakdown, session filament and power cost, cost rate, lifetime
  totals (including a `utility_meter`-ready one), the tag library with its spool
  counts, the filament backlog, and the job log.
- Writable numbers for every price, marker and total; a switch choosing camera photos
  over the slicer's render for job covers, and a maintenance-mode switch that logs
  upkeep runs as electricity only.
- Services to log a job with overrides, edit or delete log rows, log a failed print
  with explicit figures, write the tag library, set a tag's price, disable a spool,
  count the backlog up and down, sync slot prices, and import legacy CSVs.
  **No automations required** — finished jobs log themselves.
- One event, `bambu_costs_event`, for a spool loaded for the first time, a spool that
  ran out mid-print, and a disabled spool loaded again.

### Electricity costing

Go to [Electricity costing](docs/costing.md) for more details.

- Power × live price, integrated over time — a variable tariff is charged as it moved,
  standby between prints counts, and an aborted print's electricity still reaches the
  total.
- Cross-checked against the energy counters, so a plug dropping off the network cannot
  silently under-bill a job; implausible counter jumps are rejected as discontinuities.
- Monthly figures are one `utility_meter` away, pointed at the total-spend sensor —
  that and more ready-made recipes under
  [Suggested helpers](docs/costing.md#suggested-helpers).

### Filament pricing

Go to [Filament pricing](docs/filament.md) for more details.

- Loading an unknown tagged spool adds a library row by itself; rows can also be added
  by hand — any way of reading the tag UID works, the AMS just makes it automatic.
  The printer cloud's spool id is learned on load too, and pairs a spool's two tags
  the moment the second side is scanned. Point the optional inventory sensor at the
  cloud's spool list and the library also tracks grams left per spool — a colour-staged
  ring in the tags card — and adds spools it has never seen.
- A slot's price: the loaded spool's tag first, the slot's own number second, the
  default last. A generic untagged spool's hand-set price is never overwritten, and a
  spool that runs out mid-print keeps pricing the job it was printing.
- Colours are named per material **and product line** (`#FFFFFF` is Jade White as PLA
  Basic, Ivory White as PLA Matte); unknown hexes get one optional web lookup. The
  per-slot split survives restarts mid-print.
- A printer with two hotends is recognised from its device: each external spool holder
  gets a spool, a price and a job row of its own, and a job's filament is put together
  from both hotends. It is a switch of its own, so no other printer is affected. See
  [dual-hotend printers](docs/filament.md#dual-hotend-printers).
- The backlog counts the spools waiting to be opened, per product and colour and
  without a price — that is asked for when a spool is loaded. A new spool's event
  carries the backlog lines it could have come from; a spool that runs out mid-print is
  named from the tray's last reading, minutes before the printer reports it. See
  [the backlog](docs/filament.md#the-backlog-spools-not-opened-yet) and
  [events](docs/filament.md#events-a-new-spool-a-spool-that-ran-out).

### Cards

Go to [Cards](docs/cards.md) for more details.

- **Tags editor** — spool pairs as one row, a palette-wide filtering combo for colour
  names, drag or button reordering, per-browser table settings.
- **Print history** — fully editable in place, per-slot breakdown modal, nozzle combos,
  row deletion, pre-filled failed- and finished-print forms (the failed one scales the
  plan by the layers that finished), a totals row that follows the filter, `[AND]` /
  `[OR]` / `[NOT]` filtering, content-sized columns, pinned header, configurable
  columns/sort/page size/height.
- **Printing now** — the running job as the row it will be logged as: name, filament
  lines and costs editable mid-print, measured values read-only, and the edits are
  what the finished job logs. Survives restarts; reset takes it all back.
- **Filament backlog** — the spools not opened yet, one line per type with a count:
  picked from the library or typed in, counted with − and +, put in your own order,
  saved as you go.
- **Cost calculator** — quotes from your real spool prices plus runtime, margin and
  VAT. All five register themselves as Lovelace resources.
- **Visual editor** — every card is set up from the dashboard's own card editor: entity
  picker, rate, margin, VAT, page size and currency as form fields, no YAML to write.

### Data on disk

Go to [Data on disk](docs/data.md) for more details.

- Three CSVs and the cover images per entry, under `config/bambu_costs/`; hand-editable,
  headerless files tolerated, `.bak` written before any whole-file save.
- Bulky attributes are excluded from the recorder automatically.

### Local by design

- The integration itself needs **no internet access**: it works on local files and
  Home Assistant state, and never phones anywhere.
- The one exception is the optional **online colour-name lookup** (a setup option) —
  one HTTPS request when a scanned colour is not in the bundled palette. Switch it
  off and nothing leaves the machine.
- The sensors it *reads* may be another story: the printer integration supplying
  them can use its own cloud connection — the filament inventory in particular is
  the cloud's bookkeeping. That connection belongs to that integration, not this
  one.

### Releasing

Go to [Releasing](docs/releasing.md) for more details.

- The version lives in `manifest.json`. Every merge that passes Validate on `main` is
  published as a pre-release, `vX.Y.Z-beta.N`, numbered by itself; the release proper
  is cut by running the Release workflow by hand.

## Automations

None are required — logging, snapshots, slot prices and idle tracking are the
integration's own job. But everything it writes is a clean trigger. The job log sensor
holds its **row count** as state, so "the count went up" is the signal that a job was
logged — better than triggering on the printer's finish transition, because the row is
already written when it fires, aborted prints never trigger it, and the once-per-job
guard comes free. Spools have an event of their own.

**Notify when a job is logged**, with its real figures:

```yaml
alias: "Printer: notify on logged job"
triggers:
  - trigger: state
    entity_id: sensor.bambu_costs_job_log
    not_from: ["unknown", "unavailable"]
    not_to: ["unknown", "unavailable"]
conditions:
  - condition: template
    value_template: "{{ (trigger.to_state.state | int(0)) > (trigger.from_state.state | int(0)) }}"
actions:
  - variables:
      row: "{{ state_attr('sensor.bambu_costs_job_log', 'data') | last }}"
  - action: notify.notify
    data:
      title: Print finished
      message: >-
        {{ row.job }} — {{ row.weight }} g of {{ row.types }} for
        {{ (row.cost | float(0)) | round(2) }}
        ({{ (row.f_cost | float(0)) | round(2) }} filament,
        {{ (row.p_cost | float(0)) | round(2) }} power)
mode: single
```

**Ask what a new spool cost** — a spool the library has never seen is announced as an
event, and its row starts at price 0. The notification carries a text field, and the
answer is stored on the spool:

```yaml
alias: "Printer: price of a new spool"
mode: parallel
triggers:
  - trigger: event
    event_type: bambu_costs_event
    event_data:
      type: new_spool
      price: 0
actions:
  - variables:
      spool: "{{ trigger.event.data }}"
      tag: "filament_price_{{ trigger.event.data.serial }}"
  - action: notify.mobile_app_your_phone
    data:
      title: "New spool in {{ spool.slot }}"
      message: >-
        {{ spool.filament }} {{ spool.color_name }}: what did it cost per kg?
        {%- if spool.last_price > 0 %} The last one was {{ '%.2f' | format(spool.last_price) }}.{% endif %}
      data:
        tag: "{{ tag }}"
        actions:
          - action: REPLY
            title: Enter the price
  - wait_for_trigger:
      - trigger: event
        event_type: mobile_app_notification_action
        event_data:
          action: REPLY
          tag: "{{ tag }}"
    timeout:
      hours: 12
    continue_on_timeout: false
  - action: bambu_costs.set_tag_price
    data:
      serial: "{{ spool.serial }}"
      price: "{{ wait.trigger.event.data.reply_text }}"
    response_variable: saved
    continue_on_error: true
  - action: notify.mobile_app_your_phone
    data:
      title: "{{ 'Price saved' if saved is defined and saved.changed > 0 else 'Price not saved' }}"
      message: >-
        {% if saved is defined and saved.changed > 0 -%}
        {{ '%.2f' | format(saved.price) }} per kg for {{ saved.filament }} {{ saved.color_name }}.
        {%- else -%}
        {{ wait.trigger.event.data.reply_text }} was not stored: not a price, or the spool has left the library.
        {%- endif %}
      data:
        tag: "{{ tag }}"
```

The price is taken the way it is typed — `7.11`, `7,11` and `7,11 €` are the same
price — and the confirmation says what was understood. The `REPLY` action and the tag
coming back with the answer are the Android app's; on iOS give the action an id of its
own with `behavior: textInput`, and wait for that id instead.

**Take a new spool off the backlog** — the same event carries the
[backlog](docs/filament.md#the-backlog-spools-not-opened-yet) lines the spool could
have come from, best first:

```yaml
alias: "Printer: new spool off the backlog"
mode: parallel
triggers:
  - trigger: event
    event_type: bambu_costs_event
    event_data:
      type: new_spool
conditions:
  - "{{ trigger.event.data.backlog | count > 0 }}"
actions:
  - variables:
      spool: "{{ trigger.event.data }}"
      line: "{{ trigger.event.data.backlog[0] }}"
      take: "BACKLOG_TAKE_{{ trigger.event.data.serial }}"
  - action: notify.mobile_app_your_phone
    data:
      title: "New spool in {{ spool.slot }}"
      message: >-
        {{ spool.filament }} {{ spool.color_name }} loaded. The backlog has {{ line.quantity }} ×
        {{ line.filament }} {{ line.color_name }}{{ '' if line.exact else ', which may be it' }}.
        Take one off?
      data:
        tag: "{{ take }}"
        actions:
          - action: "{{ take }}"
            title: Take one off
  - wait_for_trigger:
      - trigger: event
        event_type: mobile_app_notification_action
        event_data:
          action: "{{ take }}"
    timeout:
      hours: 12
    continue_on_timeout: false
  - action: bambu_costs.adjust_backlog
    data:
      id: "{{ line.id }}"
```

Only the best candidate is offered. `exact` tells a line that is certainly this spool's
from a [guess](docs/filament.md#matching-a-loaded-spool-to-its-line), which is all a
third-party spool with a cloned tag can get.

**Offer to disable a spool that ran out** — announced when the tray a print is feeding
from goes empty, minutes before the printer itself says so. `known` and `disabled` in
the trigger keep it to spools there is something to disable:

```yaml
alias: "Printer: spool ran out"
mode: parallel
triggers:
  - trigger: event
    event_type: bambu_costs_event
    event_data:
      type: spool_ran_out
      known: true
      disabled: false
actions:
  - variables:
      spool: "{{ trigger.event.data }}"
      left: "{{ trigger.event.data.backlog | sum(attribute='quantity') }}"
      disable: "SPOOL_DISABLE_{{ trigger.event.data.serial }}"
  - action: notify.mobile_app_your_phone
    data:
      title: "Spool ran out in {{ spool.slot }}"
      message: >-
        {{ spool.filament }} {{ spool.color_name }} ran out while printing {{ spool.job }}.
        {%- if left > 0 %} {{ left }} more in the backlog.{% endif %}
      data:
        tag: "{{ disable }}"
        actions:
          - action: "{{ disable }}"
            title: Disable it
  - wait_for_trigger:
      - trigger: event
        event_type: mobile_app_notification_action
        event_data:
          action: "{{ disable }}"
    timeout:
      hours: 12
    continue_on_timeout: false
  - action: bambu_costs.set_tag_disabled
    data:
      serial: "{{ spool.serial }}"
```

**Enable a disabled spool that is loaded again** — a third-party spool often takes over
the tag of the one before it, which the library disabled when that one ran out. The
notification offers the spool back as it is, or at the price typed in:

```yaml
alias: "Printer: disabled spool loaded again"
mode: parallel
triggers:
  - trigger: event
    event_type: bambu_costs_event
    event_data:
      type: disabled_spool_loaded
actions:
  - variables:
      spool: "{{ trigger.event.data }}"
      enable: "SPOOL_ENABLE_{{ trigger.event.data.serial }}"
  - action: notify.mobile_app_your_phone
    data:
      title: "Disabled spool in {{ spool.slot }}"
      message: >-
        {{ spool.filament }} {{ spool.color_name }} is disabled in the library. Enable it at
        {{ '%.2f' | format(spool.price) }} per kg, or reply with what this one cost.
      data:
        tag: "{{ enable }}"
        actions:
          - action: "{{ enable }}"
            title: Enable as it is
          - action: REPLY
            title: New price
  - wait_for_trigger:
      - trigger: event
        event_type: mobile_app_notification_action
        event_data:
          action: "{{ enable }}"
      - trigger: event
        event_type: mobile_app_notification_action
        event_data:
          action: REPLY
          tag: "{{ enable }}"
    timeout:
      hours: 12
    continue_on_timeout: false
  - if:
      - "{{ wait.trigger.event.data.action == 'REPLY' }}"
    then:
      - action: bambu_costs.set_tag_price
        data:
          serial: "{{ spool.serial }}"
          price: "{{ wait.trigger.event.data.reply_text }}"
  - action: bambu_costs.set_tag_disabled
    data:
      serial: "{{ spool.serial }}"
      disabled: false
```

A reply that is not a price stops the run at `set_tag_price`, so the spool stays
disabled rather than coming back at the old price. Until it is answered, the old price
goes on pricing the slot: a disabled spool is still a priced one.

In all four, change `notify.mobile_app_your_phone` to your own phone's action. Each
waits up to twelve hours for its answer; a restart of Home Assistant in between ends
the wait, and the question is then one for the cards. What the events carry, field by
field, is under [Events](docs/filament.md#events-a-new-spool-a-spool-that-ran-out).

Other worthwhile triggers: `numeric_state` on the **cost rate** or **last idle cost**
(the printer left running expensively), a threshold on a `utility_meter` fed by the
**total spend** sensor (monthly budget), or calling **`bambu_costs.log_job`** with
`force: true` from a script to re-log a job with corrected values.

## Not part of the integration

- **A dashboard.** The cards are provided — where they go is yours to decide.
- **Automatic pricing for untagged spools.** RFID tags are the primary data source: a
  tagged spool prices its slot by itself, and that is the workflow this integration is
  built around. Untagged spools still work, per AMS slot — set the slot's price number
  by hand and it is respected, never overwritten — but that manual path is a
  nice-to-have fallback, and guessing a price from material or colour is not planned.
  Without a manual price, the slot is costed at the default. If you want the automated
  process and a managed filament library without printing Bambu Lab filament, check out
  the [Bambu Lab RFID Tag Guide](https://github.com/queengooborg/Bambu-Lab-RFID-Tag-Guide).

## License

MIT — see [LICENSE](LICENSE).

The bundled brand sources keep their own terms: the euro glyph is public domain
(Openclipart), and the Bambu Lab mark is Bambu Lab's trademark, used to identify the
hardware this integration is for.
