# Data on disk

## Files on disk

```
config/bambu_costs/<entry_id>/tags.csv
config/bambu_costs/<entry_id>/tags.csv.bak
config/bambu_costs/<entry_id>/jobs.csv
config/bambu_costs/<entry_id>/jobs.csv.bak
config/bambu_costs/<entry_id>/backlog.csv
config/bambu_costs/<entry_id>/backlog.csv.bak
config/bambu_costs/<entry_id>/covers/*.jpg
```

The CSVs have a header row and are written with a real CSV writer, so commas and quotes
inside a value are quoted rather than stripped. A headerless file still loads, so you can
drop an existing tag list in unchanged. The `.bak` next to each file is the previous
version, written before any whole-file save — a tag-library save, edits and
deletions from the jobs table, or any change to the backlog. `backlog.csv` appears with
the first line saved; a line typed into it by hand without an `id` is given one. When a new column is added in an upgrade, the jobs file
is brought up to the current header on the first write after it. A deleted job's cover
image stays in `covers/`, so recovering the row from the `.bak` recovers its picture
too.

Covers are served at `/bambu-costs-covers/`. Nothing else under `config/` is exposed.

The bulky `data`, `slots` and `library_types` attributes are excluded from the recorder automatically —
no hand-written `recorder:` exclusion needed.
