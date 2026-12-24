# Cards

Registered automatically as Lovelace module resources, with the integration's version
and each file's own timestamp appended — so an upgrade, or even a hand-copied newer
file, busts the browser cache on its own. They show up under
Settings → Dashboards → Resources, and are removed when the last config entry is
deleted. In YAML-mode Lovelace the files are still served — the URLs are logged at
startup for you to add by hand.

Every card has a **visual editor**: picking one from the card picker, or clicking the
pencil on a card already on a dashboard, opens a form covering every option the YAML
below accepts. The fields start on the card's own defaults, and an option left at its
default is not written — so the editor and a hand-written card come out the same. What
a card's own ⚙ sheet holds (visible columns, their order, page size, table height) is a
per-browser view setting rather than card configuration, and stays there.

## Tags editor

`custom:bambu-costs-tags-editor` — editable, reorderable filament tag library.

![The filament tag library: swatches, palette names, the remaining ring, both RFID serials, the learned spool ids and the price per spool](images/filaments_full_table.jpg)

- Every spool is **one row** carrying what its sides share — filament, colour, spool
  id, remaining, price. The tag serials live underneath: **▸** on the handle unfolds
  them as child rows, two for a paired spool, one otherwise — collapsed by default,
  with the default changeable in settings.

  ![A spool collapsed to one row](images/filaments_group_collapsed.jpg)
  ![The same spool expanded, its tag serials as child rows](images/filaments_group_expanded.jpg)
- Edits on the spool row apply to both of its tags, and so does the **ON/OFF**
  toggle — a spool is one physical thing, retired whole. Serials stay per-tag, since
  they are what tell the two sides apart. An unpaired spool's tag row offers a second
  serial field: typing it pairs the rows on the spot — or type **NO OTHER SIDE** to
  declare a one-tag spool that the [spool-id pairing](filament.md#the-spool-id-learns-itself)
  must leave alone. The spool row's **✕** deletes the spool with every tag it has;
  a tag row's **✕** takes just that tag.
- The **Spool ID** column is the printer cloud's per-spool id, [learned by
  itself](filament.md#the-spool-id-learns-itself) whenever the spool is loaded — and
  the reason freshly scanned second sides pair up on their own. Editable like
  everything else; shared across a pair, one spool being one spool.
- The **Left** column is a ring showing how much of the spool remains — green, then
  yellow under 30%, orange under 20%, red under 10% — with the grams in its tooltip.
  Click it to type the grams directly; with a
  [filament inventory sensor](filament.md#remaining-grams-from-the-cloud-inventory)
  configured, the value keeps itself current. Shared across a pair, like everything
  else describing the spool.

  ![The ring's tooltip: grams left, the percentage, and the click-to-edit hint](images/filaments_table_filament_left_hover.jpg)
  ![The ring clicked into a plain grams field](images/filaments_table_filament_left_edit.jpg)
- The colour-name cell is a combo over the whole Bambu palette: click it and the full
  list drops down, scrollable; start typing and it filters. The list is a convenience,
  not a constraint — anything you type is accepted as-is.

  ![The colour-name combo: the full palette on focus, filtering as you type](images/filament_color_drop_down.jpg)
- A spool sitting in the AMS right now wears a **slot chip beside its filament
  name** — `A1`, `HT` — coloured per AMS unit, so one glance separates the machines.
  Expanded, the chip steps down to the tag row whose serial the tray actually read —
  a paired spool's two sides are two tags, and only one of them is in the machine.
  While a print runs, the chips of the slots it draws from add a **pulsing dot**:
  in use right now, not merely loaded. The spool declared to be on the external holder
  wears a grey `EXT` chip, on the spool row whether or not its tags are unfolded — and,
  with the printer's [external spool sensor](filament.md#how-a-slot-gets-its-price)
  configured, only while the printer reports a spool on the holder. A
  [dual-nozzle printer](filament.md#dual-hotend-printers) has a holder per hotend, and
  the chip names the side: `EXT R`, `EXT L`. The chips switch off in the settings.
- A spool moves as one block, tag rows and all, and reordering works with rows
  hidden — it steps over what is not shown. Filtering searches the whole spool,
  serials included, and surfaces the matching tag rows with it.
- **⚙** opens the table settings: show-disabled, expand-by-default, sorting, the table
  height, and the column layout (display only — a save always writes every field in
  canonical order).

  ![The tags editor's settings sheet](images/filaments_table_settings.jpg)
- By default the table is bounded to 70% of the screen and scrolls inside its own box,
  which keeps the header row pinned while a long library scrolls under it. "Unlimited"
  in the settings grows the card with the page instead.
- The footer counts **spools** — a pair is one spool — with the active count beside
  it and the tag total after, tracking unsaved edits live. The saved figures are also
  published as the `spools` and `active_spools` [sensors](entities.md#sensors), ready
  for a badge or an automation.
- Each row's **SET** button opens a picker listing every filament price entity — the
  external holder's (the default price) first, then one per configured slot — so a
  tag's price can be pushed into whichever slot has that spool loaded. The list is
  resolved from the entity registry, so it follows the slot configuration on its own.
  Setting the external one does a little more: it **declares that spool the one on the
  external holder**, so every job's External row is priced and named from it, and the
  spool wears an `EXT` chip beside its name until another spool takes the holder or
  **UNSET** clears it. On a dual-nozzle printer the picker lists both holders, the
  right one's (the default price) and the left one's, and a spool sits on one of them
  at a time.

  ![The SET picker: every price target with its current value](images/filament_set_price_modal.jpg)

- Works on a phone and follows the theme — on touch, reordering switches to ↑/↓
  buttons on its own:

  ![The tag library on a phone, dark theme, arrow reordering](images/filaments_mobile_dark_mode.jpg)

```yaml
type: custom:bambu-costs-tags-editor
entity: sensor.bambu_costs_tag_library
```

## Jobs table

`custom:bambu-costs-jobs-table` — editable print history: sortable, paginated, with
configurable columns:

![The print history card: per-job costs, energy, materials, per-slot filament use — and a failed print's red-washed row with its layers reading finished/total](images/print_history_full_table.jpg)

The filter narrows it to anything — a date, a job name, a material:

![The print history filtered to one day](images/print_history_filtered_results.jpg)

Plain text matches anywhere in a row, exactly as it reads. Adding **`[AND]`**,
**`[OR]`** or **`[NOT]`** turns the box into a boolean expression, with parentheses
for grouping:

```
(2026-08-15 [OR] 2026-08-16) [AND] penguin
```

— the penguins printed on either of those two days. Operands sitting side by side are
AND-ed, so the `[AND]` above is optional; the operators are case-insensitive; and text
with no operator in it stays one literal phrase, so job names carrying their own
brackets or parentheses still search the way they look. A half-typed expression
matches on the words it already has rather than emptying the table, and the footer
says so.

- Every value field edits in place — click a cell, type, and press **Save**. Nozzle
  size and type are combo fields: free text, with the printer's own vocabulary offered
  as a dropdown (labels prettified, the printer's spelling stored). **Discard** appears
  beside Save while there are unsaved edits.

  ![Editing a row: the nozzle type dropdown open, one unsaved edit, Discard and Save waiting](images/print_history_unsaved_changes.jpg) Only the
  rows you touched are written, matched into the file by the timestamp they were loaded
  with, so jobs logged while you were editing are never overwritten. The previous file
  is kept as `jobs.csv.bak`.
- Every row carries a **🗑** button. A deletion is staged like any other edit — the row
  is struck through, the button flips to ↩ to take it back, and only **Save** actually
  removes it from the file (with the previous version in `jobs.csv.bak` as the net).
- **+ Print** in the toolbar expands to the two manual forms:

  ![+ Print expands to Add finished print and Add failed print](images/print_history_add_print.jpg)

  ***Add failed print*** logs a print that died part-way. The form is
  pre-filled by the integration — from the print running now, or the last one once the
  printer is idle — with one extra field: **how many layers finished**. The filament
  figures start as the job's plan scaled by that ratio (the printer only ever reports
  planned weights), and editing the layer count rescales them; duration, energy and
  electricity are the stint's measured reality and are not scaled — for a print still
  running, the Print time field notes the planned duration alongside, the way the
  layers pair reads done against total. Everything is editable, per AMS slot included,
  and the job name arrives prefixed with `[FAILED]` so the log reads at a glance —
  edit the tag away in the form if you'd rather not have it.

  ![The failed-print form: layers completed over total, the plan scaled to match, everything editable](images/print_history_add_failed_print_modal.jpg)

  The picture is a deliberate choice: press **📷 Capture photo** for a camera shot of
  the failed plate, or Save stores the slicer's render. A checkbox (on by default)
  banks the row's filament — the scaled figures, not the full plan — to the lifetime
  totals on save.

  ![The Picture row before capturing: one button, and Save would keep the render](images/print_history_add_print_capture_before_click.jpg)
  ![After capturing: the camera's shot of the plate, with a retake one click away](images/print_history_add_print_capture_after_click.jpg)

- ***Add finished print*** is its twin, for a completed job the integration never saw
  finish — Home Assistant down at the moment the printer reported it, or a job worth
  logging after the fact. Same pre-filled form, minus the layer scaling: the plan
  stands as reported, a single Layers field, and the same capture button and totals
  checkbox.

  ![The finished-print form: the plan as reported, no scaling, ready to save](images/print_history_add_finished_print.jpg)
- A failed print's row wears the faintest red wash, and its **Layers** cell shows
  `finished/total` — both halves editable. **Hide failed prints** in the settings is on
  by default; the footer counts what is hidden.
- A print that finished off the printer's own estimate by more than 5 % of its planned
  time — never less than three minutes, so a short print is not flagged for noise — wears a
  small **clock beside its date** — amber when it ran late, green when it finished
  early. Hover it (or tap it, on a touchscreen) for the estimate and the shift. On
  time, nothing shows. The estimate is pinned the moment a job starts — the
  printer re-estimates as it goes, so the first reading is the plan — and logged
  with the row; rows from before it existed simply carry no clock. It switches off
  in the settings.

  ![A print that ran late: the amber clock beside its date, its tooltip giving the estimate at start and the shift](images/filament_late.jpg)
- A **totals row** sits under the table, summing every numeric column on screen —
  print time, weight, length, energy and the three costs — over **everything the
  filter kept**, not just the page in view. It pins itself to the bottom of the box
  the way the header pins to the top, and switches off in the settings.
- **⚙** opens the table settings: column order and visibility, the default sort column
  and direction, the rows per page, the table height, and whether failed prints, the
  totals row and the finish-shift clock are shown — all remembered per browser.
  Display only; a save always writes every field.

  ![The jobs table's settings sheet](images/print_history_table_settings.jpg)
- By default the table is bounded to 70% of the screen and scrolls inside its own box:
  the header row stays pinned while long pages scroll under it, and the horizontal
  scrollbar sits at the bottom of the box instead of below the last row. "Unlimited"
  grows the card with the page instead.
- The **Material** column lists each distinct filament type once. For display it is
  shortened to just the type whatever the brand — a stored `SUNLU PETG` reads `PETG`,
  `Bambu PLA Matte` reads `PLA Matte` — matched against a list of known type names
  (the Bambu lineup by default, editable in the integration's options); the tooltip
  keeps the full stored value, which never changes.
- The image cell is a **View** button opening the job's cover in a modal — with the
  camera switch on, that's a photo of what actually came off the plate:

  ![A job's cover image: the camera's photo of the finished plate](images/print_history_image_view.jpg)

- **Filament used** is a compact per-row summary; clicking it opens the per-slot
  breakdown, where every field — label, material, colour, name, weight, price, cost —
  edits in place, cost following weight and price the way the logger computed it.

  ![The per-slot breakdown of a three-colour job](images/print_history_filament_used_multicolor_same_material.jpg)

  A multi-material job carries the full product name per slot, while the Material
  column above shows the shortened pair (`PLA Basic, PETG HF`):

  ![The per-slot breakdown of a multi-material job — PLA and PETG in one print](images/print_history_filament_used_multimaterial.jpg)

```yaml
type: custom:bambu-costs-jobs-table
entity: sensor.bambu_costs_job_log
page_size: 20
```

`page_size` is the default page length for browsers that have not chosen their own in
the settings.

## Printing now

`custom:bambu-costs-printing-now` — the job on the printer, as the row it will be
logged as, editable while it prints.

![The Printing-now card: the render beside the live figures, a renamed job wearing its edit mark, the predicted total, and the per-slot filament table](images/printing_now_card.jpg)

- **What you edit here is what the finished job logs.** Only the fields you touch are
  stored (marked with an accent bar); everything untouched keeps following live data,
  and a **↺ Reset edits** button drops the lot. Edits survive a restart mid-print, are
  kept through a pause or jam recovery, and are cleared when a new job starts. If the
  print dies instead of finishing, the failed-print form opens with these edits
  already applied.
- Editable: the job name, layers, weight, length, nozzle size and type, material,
  filament cost, and every per-slot line — with the same maths as everywhere else:
  weight or price moves a line's cost, the lines roll up into the row's weight and
  filament cost, and any computed value can still be overwritten directly.
- Read-only, because they are measured at the finish rather than decided in advance:
  elapsed time (with the planned duration alongside while it runs), the current
  layer, energy, electricity so far, and the running total. The date stays the
  moment the job finishes, as always.
- A **predicted total** sits beside them: the filament (as edited) plus projected
  electricity. Past 5% of the planned duration the projection is the print's own rate
  — spent so far over fraction done; before that, when the sample is mostly heat-up,
  the last logged print's measured rate stands in. It never predicts below what the
  meter already shows.
- The slicer's render of the job shows beside the name — click it for a bigger look.
- One caveat: a price edited here changes the **logged row only**. The live session
  sensors keep following the slot price numbers — the [SET picker](#tags-editor) is
  the tool when the slot itself has the wrong price.
- With the [maintenance-mode switch](entities.md#switches) on, the card shows what
  will actually be logged: a wrench where the render would be, the name
  **Maintenance**, the measured energy and electricity as the whole bill — and no
  filament fields, since none survive to the log.
- When the printer is idle the card just says so; history is the
  [jobs table](#jobs-table)'s business.

```yaml
type: custom:bambu-costs-printing-now
entity: sensor.bambu_costs_current_job
```

## Filament backlog

`custom:bambu-costs-backlog` — the spools bought and not opened yet, counted per type.

![The filament backlog: one line per product and colour, with how many spools of it the library has open and how many are waiting](images/filament_backlog_card.jpg)

- One line per **type**: a product and a colour with a count. No price — the same
  filament is bought at different times for different money, so the price is asked for
  when a spool is loaded ([how](filament.md#asking-on-the-phone)).
- **+ From library** lists every product and colour the tag library knows, with a
  filter, how many spools of each are open and how many the backlog already holds.
  Picking one adds a line — or one more to the line that is already there — and the
  list stays open for the next pick.

  ![The library picker: every product and colour the tag library knows, the spools open and the count already in the backlog](images/filament_backlog_add_from_library.jpg)

- **+ New type** adds an empty line for a filament the library has never seen. Name it
  the way the spool's tag will and a loaded spool
  [finds its line](filament.md#matching-a-loaded-spool-to-its-line).
- **−** and **+** count a line down and up, and the number between them can be typed.
  A line at 0 stays, greyed — "none left" is worth seeing. **✕** removes a line, asking
  first when it still counts something.
- The lines stand in the order you give them: drag one by its **⠿** handle, or step
  it with **▲ / ▼** on a touch screen. The button beside *+ New type* switches between
  the two, as it does in the tags editor, and a new order is saved like any other
  change.
- The swatch picks the colour; **any colour** clears it. Such a line stands for every
  colour of its product: the mixed box that is not worth a line each.
- **N open** beside a line is how many spools of that type the tag library has that
  are not disabled — what is in use, next to what is waiting.
- There is no Save button: every change is written a moment after it is made, and the
  toolbar says so. The list changes from outside as well — an automation taking a
  spool off a line — and the card follows without disturbing a field being typed in.
- While the sensor is unavailable — Home Assistant starting, the integration
  reloading — the card keeps what it shows and saves nothing. An edit made meanwhile
  goes out once the sensor is back.
- The toolbar counts spools and types; the same spool count is the state of the
  `filament_backlog` [sensor](entities.md#sensors).
- On a narrow card — a phone, a one-column section — a line takes two rows, so the
  product name keeps its width and the count sits under it.

```yaml
type: custom:bambu-costs-backlog
entity: sensor.bambu_costs_filament_backlog
```

## Cost calculator

`custom:bambu-costs-calculator` — manual quote: filament, runtime, margin, VAT. Paired
tags collapse to one dropdown entry, and an **Other** option takes a hand-typed price.

![A quote combining a library spool and a hand-priced one](images/print_cost_calculator_card.jpg)

```yaml
type: custom:bambu-costs-calculator
entity: sensor.bambu_costs_tag_library
rate_per_minute: 0.0008
margin_percent: 30
vat_percent: 21
```
