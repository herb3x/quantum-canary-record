# Public record

This repository is the public record of a Telegram alert channel. The channel stays silent until a major institution changes the signature cryptography it uses, or moves a published deadline for doing so. Each alert says what changed, never why, and never mentions price.

Everything here is published automatically by the servers that run the channel. Nothing in it needs to be taken on trust.

## What is here

| Folder | What it holds |
|---|---|
| `record/feed.jsonl` | Every alert, one per line, in the order they were recorded, and the signed notes about them. Each entry is signed and carries the fingerprint of the entry before it, so nothing can be removed, reordered or altered without breaking the chain. |
| `alerts/` | One page per entry: the text as posted, the signed entry, and links to the raw files it rests on. |
| `evidence/` | The raw files exactly as the sources served them. Each is named by its SHA-256 fingerprint. |
| `keys/` | The public signing key of each server. |
| `servers/` | Each server's log of what it saw while it was the one posting, and any earlier version of the record it held. |
| `rules/` | The rules that decide what becomes an alert, and the list of what is watched. |

## Check it yourself

```
pip install cryptography
python3 verify.py
```

This checks that the record is one unbroken chain, that every entry is signed by one of the keys in `keys/`, and that every file in `evidence/` matches its own fingerprint.

The commit history of this repository is a second check: it shows when each alert and each version of the rules was published.

## What the channel can and cannot tell you

- An alert reports a public change. It does not say why the change was made.
- A source that is down or returns garbage is treated as an outage, never as a change.
- Data that a publisher signs is accepted when one server sees it, because the signature is checked. Unsigned data needs both servers to see the same thing.
- The same alert can, rarely, appear twice in the channel. When that happens the record says so, in an entry of type `also_posted_as`.
- An alert is recorded just before it is sent. If Telegram did not accept it for a day, or text alerts were switched off meanwhile, it is never sent. A signed note in the record then says that it did not reach the channel, and so does its page.
- Not watched: dates that some agencies publish only inside PDF files; and any change that leaves no public trace.
- Mistakes are corrected in public with a new entry. Entries are never deleted.
- If servers lose contact with each other, their records can briefly differ. They are merged afterwards, and this repository's commit history keeps every version that was ever published.
