# Standards library

Report 2 reads this directory. Add a domain by writing one JSON file and listing
that filename in `manifest.json`. Do not put standard text in application code.

Each entry must include:

- `id`
- `framework`
- `version`
- `reference`
- `requirement` (a paraphrase; do not paste copyrighted standard text)
- `applicability`
- `source_url`

`reference` may include a clause or section number only when that number was
checked against the linked source. `match_keywords` are used only to look for
related wording in uploaded documents. They are not part of the standard.

Bump `library_version` in `manifest.json` when entries change.
