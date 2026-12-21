# QC-2026-0011

Not posted to the channel or X. A signed note in the record about [QC-2026-0006](../QC-2026-0006/README.md). It reads:

```
QC-2026-0006 compared Cloudflare’s January 2027 date with 2029, a year Cloudflare had already moved to 2027 on 3 Dec 2026, and the date was when customers can switch a setting on, not Cloudflare’s own date. The owner removed its channel and X messages on 12 Dec 2026. It stays in this record.
```

Signed by server `qc-1`. Entry 10 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- none listed

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "about": "QC-2026-0006",
 "code": "N",
 "confirmed_utc": "2026-12-21T13:13:24Z",
 "corrects": null,
 "dedupe": "dc3cf5c8d5a822c77beba368b759c4ae63a724d630b07fb87c8fbe2aa3806857",
 "evidence": [],
 "evidence_class": "text-judged",
 "facts": {
  "removed_by_owner": "2026-12-12",
  "why": "a stale comparison; a customer option, not the organisation\u2019s own date",
  "withdrawn": true,
  "words": {
   "org": "Cloudflare"
  }
 },
 "id": "QC-2026-0011",
 "organisation": "Cloudflare",
 "prev_hash": "7442bc7d8228ab213fd062e3d0c2c4c5067d0234021222ac692c536b8c4e4edf",
 "published_utc": "2026-12-21T13:13:24Z",
 "role": null,
 "rule": "removed_by_owner_stale_comparison",
 "rule_digest": "505f7f65a0a9ed5876efd41e5ba6e7614169efbe7a0401a7c0d69c7afd671319",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 10,
 "signature": "MDz6U0sY/0OQfe7WGKAGpGWRkyRK8vUI9IyhY6lBhAgOJo5IBBySgnuoMD2R8rd/ChBQG8Wbd2lLXmf/wFzUCg==",
 "signer": "qc-1",
 "source_url": "https://blog.cloudflare.com/pq-your-domain/",
 "target_id": "F-CF",
 "type": "note",
 "what_changed": "QC-2026-0006 compared Cloudflare\u2019s January 2027 date with 2029, a year Cloudflare had already moved to 2027 on 3 Dec 2026, and the date was when customers can switch a setting on, not Cloudflare\u2019s own date. The owner removed its channel and X messages on 12 Dec 2026. It stays in this record."
}
```
