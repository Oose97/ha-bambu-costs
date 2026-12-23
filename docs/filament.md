# How filament is priced

## RFID tags do the heavy lifting

The per-slot costing leans on Bambu Lab's **RFID spool tags**: the tray sensors report
each tag's serial, which is what scans spools into the library, prices a slot the moment
its spool is loaded, and keeps following the spool as it moves between slots. Cloned
RFID tags work exactly like originals — a serial is a serial.

**Generic (untagged) spools still work**, with one difference: there is no tag to price
them from, so for a per-slot cost you set the slot's own price number by hand — before
the print, or once it is running. The integration never overwrites that manual price
while a tagless spool sits in the slot (see below); it is cleared only when the slot is
actually emptied or a tagged spool takes its place. If you skip the manual step, the
slot is simply costed at the default filament price.

## Scanned spools are added to the library

The tray sensors carry newly read RFID tags, so loading a spool the library has never
seen **appends a row for it** instead of leaving you to type it in. The printer reports
the product name and colour but never a price, so the row starts at **0** — which reads
as "no price of its own" — and an `INFO` line in the log tells you to set it in the tags
card.

The first load is also announced on the event bus, as a
[`new_spool` event](#events-a-new-spool-a-spool-that-ran-out): the hook for a
notification that asks for the price on the spot, instead of leaving the 0 to be found
later.

The AMS is what makes this automatic, not what makes it possible: rows can also be added
by hand with **+ Row** in the tags card. If you can read a tag's UID some other way — a
phone's NFC reader will do — type it into the serial column and the spool prices itself
the same way the moment it is loaded.

The colour is named from Bambu's own palette, keyed by **material, product line and
hex** — the same colour carries a different filament code per line, so `#FFFFFF` scans
in as *Jade White (10100)* on a PLA Basic spool, *Ivory White (11100)* on PLA Matte and
*Pure White (17100)* on PLA Pure. The line is read from the spool's product name; the
material alone still narrows to the right family. Multi-colour filaments map every hex
of their gradient to the one name. A third-party hex that isn't Bambu's at all is
looked up on the [color-names](https://github.com/meodai/color-names) web API
(`api.color.pizza`) — one small request per newly scanned unknown spool, nothing else
ever goes online. The lookup can be turned off in the options; off, offline, or
failing, the row is added with `Unknown Color` for you to rename, exactly as before.

Nothing is added for an empty tray — or for a loaded spool with no readable tag. The
library only ever holds tagged spools: without a serial there is nothing to match a row
by later, and two generic spools cannot be told apart. (A "no tag" report in any of its
spellings — blank, `none`, `unknown`, `unavailable`, the all-zero UID — is recognised
case-insensitively.) Rows without a serial can still be typed into the tags card by
hand; they are inert for slot pricing but show in the calculator's filament list.
Re-reading a tag already in the library does nothing. A serial named as some row's
**`serial_2`** counts as already known — so if you fill in a spool's second tag before
scanning that side, it will not create a duplicate. Leave `serial_2` blank and the
second tag becomes its own row — and the shared
[spool id](#the-spool-id-learns-itself) pairs the two on the spot.

## How a slot gets its price

In order of precedence:

1. The **tag library**, matched on the `tag_uid` the tray reports — the price of the spool
   actually loaded. A spool carries a tag on each side reporting different serials, so a
   row can name the other one in `serial_2`; either matches, so it prices the same
   whichever way round the spool goes in.
2. The slot's own **price number**, if you have set one.
3. The **default filament price**.

Each row in the breakdown carries `price_source` so you can see which applied —
including `remembered`, for a spool that
[ran out mid-print](#when-a-spool-runs-out-mid-print).

## When a slot's price entity updates

The price numbers track what is loaded rather than being settings you maintain. They are
rewritten **the moment a tray changes** — the tray sensors are watched, so loading a spool
prices the slot from its tag immediately, and unloading one drops it to **0**. They are
also refreshed when a print **starts** and when it **finishes**, and on demand via
`bambu_costs.sync_slot_prices`.

A slot holding a spool the library does not know also goes to 0. Zero means "no price of
its own", so costing falls back to the default rather than charging nothing.

Three cases are deliberately skipped instead of zeroed, because none of them means
empty: a slot with no tray sensor configured; a tray whose own state is `unavailable` —
usually the printer being switched off, which must not look like every spool was
unloaded; and a **loaded spool with no readable tag** — a generic spool. That last one
is what makes hand-priced generic spools workable at all: the sync runs on every tray
update, so zeroing there would wipe the manual price moments after it was typed in.

None of this affects what a print costs. The tag price is resolved live at calculation
time, so the figures are right even if these entities are stale.

Filament the printer counted that no configured slot claimed — an external spool, or a
slot whose attribute name drifted — becomes an `External` row rather than being
dropped, so mixed AMS + external jobs still total correctly. The row is priced **and
named** from the spool you have declared to be on the external holder: in the tags
card, **SET → External spool** pushes a spool's price into the default-price number
*and* marks that spool as the external one, so the job logs its name and colour, not
an anonymous "External". The default price then follows that spool's library price
the way a slot's price number follows what is loaded in it. With no spool declared,
the row stays anonymous at the default price — and the same declaration can be made
or cleared from an automation with `bambu_costs.set_external_spool`.

The declaration says which spool *belongs* on the holder; whether one is actually
there is the printer's to say. Point the optional **external spool sensor** (found by
discovery) at the printer's own, and the tags card wears the `EXT` chip only while the
printer reports a spool on the holder — its sensor reads `?` when nothing is set. A
printer switched off keeps the last answer, so the chip survives a power-down, and
that answer is carried across a restart too. Without the sensor, the chip simply
follows the declaration.

A printer with two hotends has two holders, each with a spool, a price and a row of
its own: see [dual-hotend printers](#dual-hotend-printers).

## Dual-hotend printers

A printer with two hotends differs from every other in two ways: it has an external
spool holder per hotend, and its report of a job's filament flips as the hotend
changes. Both are handled by code of their own that the entry's **Dual-nozzle printer**
option switches on. With the option off — on any other printer — none of it runs, and
everything on this page above this section is the whole story.

The option is found rather than asked for. The printer integration gives a dual-hotend
printer two external-spool sensors where every other printer has one, so setup reads
it off the printer's device, and an entry made before the option existed is checked
when it loads. It is also a switch in the options, for a printer neither can see.
Switched on by hand, it shows the left holder's sensor box the next time the options
open; switched off, it leaves the left holder's price number behind as an unavailable
entity that can be deleted.

### Two external holders

Each holder gets what the single holder has on any other printer:

| | Right hotend's holder | Left hotend's holder |
| --- | --- | --- |
| Price | the default filament price | `number.<name>_ext_l_filament_price` |
| Row in a job | `Ext R` | `Ext L` |
| Chip in the tags card | `EXT R` | `EXT L` |
| `bambu_costs.set_external_spool` | `holder: 1` | `holder: 2` |
| Its own sensor, in the options | External spool sensor | External spool sensor, left holder |

A spool is declared on a holder the way it is on a single-nozzle printer — **SET** in
the tags card, which lists both holders, or the service — and it sits on one holder at
a time: declaring it on one takes it off the other. The declared spool names and
prices that holder's row, and the holder's price number follows the spool's library
price. With no spool declared, the left holder's row takes its own number, or the
default price while that number is 0; the right holder's price *is* the default.

Sides rather than numbers, because the printer integration numbers the two against
intuition: among the print weight attributes `External Spool` is the right hotend's
holder and `External Spool 2` the left one's, while the holders' own devices are named
the other way round. Setup pairs each sensor with its holder by side, and when it
cannot tell the two apart beyond doubt it leaves the sensor boxes empty rather than
guess: a swapped pair would go unnoticed, an empty box does not.

Holders are not slots on these printers. A slot line naming one — an earlier version
read them off the attributes — is taken off the list, its price number with it. The
slot list is the AMS trays, and all of them: discovery adds the trays the current job
is not using from the AMS devices themselves, since on these printers the attributes
can be showing a holder and no tray at all.

### One job from two reports

The print weight sensor reports a job's filament in one of two shapes. Normally it
lists every AMS tray the job draws from. But while an external holder is the active
one, it hides that list and reports a single figure instead — the holder's name,
carrying the *whole* job's weight.

With an external spool on one hotend and the AMS on the other, the report flips
between the two every time the hotend changes — so a reading taken at any one moment,
the finish included, misses whatever the other hotend printed.

The breakdown therefore reads the two shapes as halves of one picture:

- The tray list, when shown, is complete in itself and is remembered for the job.
- While a holder hides it, the remembered list stands in. The holder's share is never
  the whole-job figure it reports but **what the trays leave of the total**.
- That share is the row of the holder the job was seen feeding from, and stays that
  holder's for the rest of the job, whichever hotend is printing.

A job that opens on the holder shows as all-external until the printer first reports
the trays; from then on the split is right, and the logged row is the whole job
whichever hotend ends it. A job that opens on the AMS has not been seen on a holder
yet: its external share goes to the holder that has a spool when only one of them
does — as the printer reports it, else as declared — and to the right one otherwise,
until a holder reports. The same memory covers the live dots in the tags card, so a
tray keeps its mark while the other hotend prints.

Two limits come from what the printer reports, not from the breakdown. A job fed from
**both** external holders gives no way to tell their shares apart — the total is right,
and it goes to the holder last seen reporting. And a remembered list is only trusted
for the same job name and total, and only while it leaves something for the holder —
so the same file printed again from the external spool alone is not split like its
last run.

## The spool id learns itself

Loading a spool is the one moment two identifiers are visible side by side: the RFID
tag the AMS just read, and the ``tray_uuid`` the printer reports for that spool — the
same id its cloud filament inventory uses. Whenever that happens, the id is recorded
on the matching library row's **Spool ID** column, hands-free. Only a blank is ever
filled: a value you typed or corrected stands, and the column is editable in the tags
card like any other.

The id also does the pairing chore. A spool carries a tag on each side, and until now
the second side either scanned in as a puzzling new row or had to be typed in by
hand. Now, when two rows turn out to share one spool id and **both** have an empty
second-serial slot, they are paired on the spot — the two sides found each other.
Rows already paired are never touched: that is also what keeps clone-tagged spools
safe, since several physical clones can share one cloud id without being stitched
together, each pairing only to its own other side. A newly scanned spool records its
id from the very first read.

A spool that genuinely has only one tag — a clone-tagged third-party spool, say —
can say so: type **NO OTHER SIDE** into its second-serial field in the tags card
and the pairing leaves that row alone for good, however many other spools turn up
carrying the same cloud id. The phrase is not a serial: it links nothing, counts
as no tag, and is matched regardless of case or spacing.

## Remaining grams from the cloud inventory

Point the optional **filament inventory sensor** (found by discovery when the printer
integration provides one) at the printer cloud's spool inventory and the library
starts tracking **grams left per spool**, over the learned spool ids. Every inventory
update — a tray engaging, a print ending — refreshes the ``remaining_g`` of every row
carrying that spool's id, a pair's two rows together; nothing is written when nothing
changed, so the file is never churned.

Spools the library has never seen are **added to it**, serial-less but carrying their
spool id, product, colour (palette-named) and remaining grams. Two guards keep this
from littering: a row with the same product and colour that merely has not learned
its id yet blocks the seeding — it is almost certainly that spool, one load away from
linking up — and when a seeded spool is finally loaded, the scan **claims** the
seeded row (fills in its serial) instead of adding a twin.

The figures are the printer cloud's own estimates — good inventory, not billing data;
costing keeps using measured print weights. And a clone-tagged spool shares its cloud
identity with its source, so its remaining figure describes the cloud's merged
bookkeeping, not the physical spool.

### The tray's own figure, on load

The tray itself also reports a remaining **percentage** the moment it reads a spool.
With **no inventory sensor configured** that is the only remaining figure there is,
so loading a spool always writes it — as grams of an assumed **1 kg spool** — to
every row of the pair. With an inventory configured, the on-load figure is opt-in
via the **Always take remaining on load** switch (only offered then): the inventory
moves on the cloud's own bookkeeping events, while a fresh load is information right
now, so the switch writes the tray's estimate immediately — and the next inventory
reading overwrites it. The cloud stays the source of truth either way. A tray that
does not know (a spool without usable tag data reports −1) writes nothing.

## The backlog: spools not opened yet

The library holds the spools the printer has seen. The backlog holds the ones it has
not: what is waiting on the shelf, counted **per type**. A line is a product and a
colour with a count, so three sealed spools of one filament are one line reading 3.

A line carries no price, on purpose. The same filament is bought at different times for
different money, so the price belongs to the spool rather than the type, and is asked
for when the spool is loaded (see [asking on the phone](#asking-on-the-phone)). What a
line does carry:

- the **product** — picked from what the library already knows, or typed in for a
  filament it has never seen. The name is free text; the closer it is to what the
  spool's tag will report, the surer a loaded spool finds its line;
- the **colour**, or none: a line without a colour stands for *any colour* of its
  product, for the mixed box that is not worth a line each;
- the **count**. A line counted down to 0 stays — "none left" is worth seeing, and
  removing a line is a deliberate act;
- a free-text **note**.

The [backlog card](cards.md#filament-backlog) is where it is kept. The number of spools
is also the state of the `filament_backlog` [sensor](entities.md#sensors), ready for a
badge or a running-low automation, and on disk it is `backlog.csv` beside the other
files.

### Matching a loaded spool to its line

When a spool is loaded for the first time, the backlog lines it could have come from
travel with the `new_spool` event, best first:

- A line is **exact** when it names the same product — brand aside, so `Bambu PETG HF`
  and `PETG HF` are one product — in the same colour, or in any colour. When there is
  an exact line, only exact lines are offered.
- Otherwise, lines of the **same colour whose name carries the spool's material** are
  offered as *guesses*, marked `exact: false`. That is for a spool whose tag does not
  say what it is: a third-party spool wearing a cloned tag reports the product the tag
  was cloned from, so the colour and the material are all that can be trusted.

A line with nothing left is never offered, and nothing is ever taken off a line by
itself: the event carries candidates, and an automation — or you — decides.

## When a spool runs out mid-print

A spool that empties part-way through a job gets replaced, and the replacement is
often a bare one — no tag for the AMS to read. The slot goes from *known* to
*anonymous* while the same job is still printing, and the last thing that job needs is
to be repriced at the default and logged under a blank filament name.

So while a print runs, each slot's resolved spool — name, product, colour and price —
is remembered, and a slot whose tag stops reading falls back to it. The breakdown row
then carries `price_source: remembered`, so the substitution is visible rather than
silent. It survives a restart with the per-slot snapshot, and still applies when the
job is logged, which is the usual case: a spool tends to run out at the *end*, after
the print-end transition has already fired.

The memory is per print — a new job starts from what is actually loaded — and only
ever fills a gap. A slot whose tag still reads is priced live as always, a slot that
never had a tag keeps using its own price number, and swapping in a *different tagged*
spool prices from that new tag rather than the memory.

The moment itself is announced, too. A spool that runs out does it in a recognisable
way: the tray the print was feeding from, holding a tagged spool a moment ago, reads
**empty** while the print is still running. That shows minutes before the printer says
anything — the filament already in the tube keeps the print going — and it is the last
moment the spool can be named, because the tray's new reading has no tag left. So the
spool is named from the reading before, and a
[`spool_ran_out` event](#events-a-new-spool-a-spool-that-ran-out) is fired: the hook
for a notification offering to disable the spool in the library.

Only a tray that was the one feeding, or that the AMS had within 5 % of empty, counts.
A spool lifted out of a slot the print is not using is neither, and says nothing about
being empty. Each spool is announced once, however its tray flickers on the way there.

## Events: a new spool, a spool that ran out

Both arrive as one event, `bambu_costs_event`, told apart by its `type` — the shape the
printer integration's own event has, so an automation reads the two the same way.

### `new_spool`

A tag the library had never seen was loaded: a row was added for it, or a row seeded
from the cloud inventory claimed it. The second side of a spool the library already
knows pairs up instead, and is not announced.

| Field | What it holds |
| --- | --- |
| `entry_id` | The config entry — to pass back to a service when more than one printer is set up. |
| `slot` | The label of the slot it was loaded into. |
| `serial` | The tag's serial: what `set_tag_price` and `set_tag_disabled` take. |
| `filament`, `color_name`, `color_code`, `material` | What was loaded, as the library row has it. |
| `price` | The row's price per kg — 0 for a spool that has none yet. |
| `last_price` | What the library last paid for the same product in the same colour, 0 when it never has: a reminder to show beside the question. |
| `backlog` | Up to three [backlog lines](#matching-a-loaded-spool-to-its-line) the spool could have come from, best first, each with `id`, `filament`, `color_code`, `color_name`, `quantity` and `exact`. |

### `spool_ran_out`

The tray a print was feeding from went empty.

| Field | What it holds |
| --- | --- |
| `entry_id`, `slot`, `serial` | As above — the serial is the one the tray reported before it emptied. |
| `filament`, `color_name`, `color_code` | The spool, from its library row; from the tray's last reading for a spool the library does not have. |
| `known` | Whether the library has the spool. |
| `disabled` | Whether it is disabled already. An offer to disable only makes sense for a known, enabled one. |
| `job` | The job that was printing. |
| `backlog` | The exact [backlog lines](#matching-a-loaded-spool-to-its-line) of the same type: more of it waiting on the shelf. |

### Asking on the phone

One automation covers the three questions worth asking: what a new spool cost, whether
it came out of the backlog, and whether a spool that ran out should be disabled. It is
written for the Android Companion app, where an action named `REPLY` opens a text field
and the event that comes back carries the notification's `tag` — which is how the
answer finds its spool. Change `notify.mobile_app_your_phone` to your own.

```yaml
alias: "Printer: filament questions"
mode: parallel
triggers:
  - trigger: event
    event_type: bambu_costs_event
    event_data:
      type: new_spool
    id: new_spool
  - trigger: event
    event_type: bambu_costs_event
    event_data:
      type: spool_ran_out
    id: ran_out
  - trigger: event
    event_type: mobile_app_notification_action
    id: answer
variables:
  spool: "{{ trigger.event.data }}"
  answer: "{{ trigger.event.data.action | default('') if trigger.id == 'answer' else '' }}"
  tag: "{{ trigger.event.data.tag | default('') if trigger.id == 'answer' else '' }}"
actions:
  - choose:
      # A new spool: what did it cost, and did it come out of the backlog?
      - conditions: "{{ trigger.id == 'new_spool' }}"
        sequence:
          - if: "{{ spool.price == 0 }}"
            then:
              - action: notify.mobile_app_your_phone
                data:
                  title: "New spool in {{ spool.slot }}"
                  message: >-
                    {{ spool.filament }} {{ spool.color_name }}: what did it cost per kg?
                    {% if spool.last_price > 0 %}The last one was {{ spool.last_price }}.{% endif %}
                  data:
                    tag: "filament_price::{{ spool.serial }}"
                    actions:
                      - action: REPLY
                        title: Enter the price
          - if: "{{ spool.backlog | count > 0 }}"
            then:
              - action: notify.mobile_app_your_phone
                data:
                  title: Out of the backlog?
                  message: >-
                    {{ spool.backlog[0].quantity }} × {{ spool.backlog[0].filament }}
                    {{ spool.backlog[0].color_name }} waiting. Take one off?
                  data:
                    tag: "backlog_take::{{ spool.serial }}"
                    actions:
                      - action: "BACKLOG_TAKE::{{ spool.backlog[0].id }}"
                        title: Take one off
      # A spool ran out: offer to disable it, if there is one to disable.
      - conditions: "{{ trigger.id == 'ran_out' and spool.known and not spool.disabled }}"
        sequence:
          - action: notify.mobile_app_your_phone
            data:
              title: "Spool ran out in {{ spool.slot }}"
              message: "{{ spool.filament }} {{ spool.color_name }}, printing {{ spool.job }}."
              data:
                tag: "spool_ran_out::{{ spool.serial }}"
                actions:
                  - action: "SPOOL_DISABLE::{{ spool.serial }}"
                    title: Disable it
      # The answers. Every notification button in the house arrives here, so
      # each is checked for being one of ours before anything is done.
      - conditions: "{{ answer == 'REPLY' and (tag | string).startswith('filament_price::') }}"
        sequence:
          - action: bambu_costs.set_tag_price
            data:
              serial: "{{ tag.split('::')[1] }}"
              price: "{{ trigger.event.data.reply_text }}"
      - conditions: "{{ (answer | string).startswith('BACKLOG_TAKE::') }}"
        sequence:
          - action: bambu_costs.adjust_backlog
            data:
              id: "{{ answer.split('::')[1] }}"
      - conditions: "{{ (answer | string).startswith('SPOOL_DISABLE::') }}"
        sequence:
          - action: bambu_costs.set_tag_disabled
            data:
              serial: "{{ answer.split('::')[1] }}"
```

The price is taken the way it is typed: `7.11`, `7,11` and `7,11 €` are the same
price. A reply that is not a price is refused by the service — the automation's trace
shows it — and the spool keeps its 0. Only the first backlog candidate is offered
here; the event carries up to three, and `exact` says whether one is a certainty or a
guess. With more than one printer set up, the three services need the `entry_id` the
event carries as well: put it in the tag and the button ids beside the serial.

To have the phone confirm what was stored, give the calls a `response_variable`: each
of the three services answers with the names of what it changed, and `set_tag_price`
with the price as it understood it. The refusal of an unreadable price is an ordinary
service error rather than a malformed call, so `continue_on_error: true` gets the
automation past it — the answer is then simply missing, which is the cue for a "could
not read that" instead.

## Surviving a restart mid-print

A print weight sensor typically keeps its total across a Home Assistant restart but
loses the per-slot attributes until the next print begins. Left alone, the whole job
would fall through to the External branch and be repriced at the default — a
plausible-looking but wrong number, quietly written into the job log.

So the last breakdown computed from real per-slot data is persisted with the sensor. If
the attributes disappear while the job name and total weight still match that snapshot,
the remembered split is used and the breakdown carries `restored: true`.

It is deliberately conservative. A different job name or a changed total rejects the
snapshot, live attributes always win over it (on a
[dual-hotend printer](#dual-hotend-printers) an external holder reporting counts as
live), an External-only result is never
remembered as good, and the snapshot is dropped the moment a new print starts so it can
never be applied to different filament. Prices are kept as they were rather than
re-resolved — the tray sensors lose their `tag_uid` in the same restart, so recomputing
would reintroduce the fallback this exists to avoid.
