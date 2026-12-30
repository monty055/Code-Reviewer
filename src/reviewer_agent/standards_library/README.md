# Standards library

Report 2 reads this directory. Do not put standard text in application code.

- `manifest.json` holds the library version, disclaimer, and domain files.
- `frameworks/<framework_id>.json` defines one framework once.
- `<domain>.json` lists the frameworks offered for a domain, with `selection`
  (`core` or `applicable`), `default_selected`, and an optional
  `applicability` override.

Entry IDs are built as `<domain prefix>-<framework prefix>-<key>`. Framework
name, version, applicability, and source URL are inherited by entries;
`applicability` and `source_url` can be overridden per entry.

Each entry needs `key`, `reference`, `title`, `requirement`, and
`match_keywords`. Paraphrase requirements; do not paste copyrighted text.
Include a clause number only when it was checked against a reliable source.

## Matching rules

Rules are search aids and are not part of the standard.

- `"a|b"` matches either phrase on word boundaries.
- `"a|b + c|d"` needs one phrase from each group in the same statement.
- `*` matches any letters inside a word (`encrypt*`, `authori*ation`).
- Hyphens and underscores are treated as spaces.
- `partial_keywords` mark an entry Partial when no full rule matches.
- `threshold` compares a number in the matched text with the standard's limit.
  Durations are in seconds.

Generic single words such as "role" or "login" are rejected as standalone
`match_keywords`.

Bump `library_version` in `manifest.json` when entries change.
