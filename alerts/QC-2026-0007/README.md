# QC-2026-0007

Posted to the channel as:

```
AHEAD OF SCHEDULE: Cloudflare gives January 2027 for private ML-DSA certificates; this channel had 2029
Source
```

## Notes in the record about this alert

- [QC-2026-0008](../QC-2026-0008/README.md): QC-2026-0007 came from the same Cloudflare page as QC-2026-0006, judged again after Cloudflare edited a few words of it, with the same faults. The owner removed its channel and X messages on 13 Dec 2026. It stays in this record.

In the channel, the word Source links to this page: https://blog.cloudflare.com/pq-your-domain/

Signed by server `qc-1`. Entry 6 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- [`8ac99b68d8b3ebbbe047e9ae6bf1f63d6811e60c65cabe54534332fb3ee47cfa`](../../evidence/8ac99b68d8b3ebbbe047e9ae6bf1f63d6811e60c65cabe54534332fb3ee47cfa)

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "after": null,
 "before": null,
 "code": "J",
 "confirmed_utc": "2026-12-11T22:00:10Z",
 "corrects": null,
 "dedupe": "1a95a77d454b0b90191c45eeb20680cfd1f6d100bf8b648442fc9c7db091c50d",
 "evidence": [
  {
   "sha256": {
    "page_text": "8ac99b68d8b3ebbbe047e9ae6bf1f63d6811e60c65cabe54534332fb3ee47cfa"
   }
  }
 ],
 "evidence_class": "text-judged",
 "facts": {
  "headline": "Cloudflare gives January 2027 for private ML-DSA certificates; this channel had 2029",
  "judge": {
   "A": {
    "alert": "AHEAD_OF_SCHEDULE",
    "new_date": "January 2027",
    "old_date": "",
    "scope": "SIGNATURES_OR_CERTIFICATES",
    "scope_words": "private ML-DSA certificates",
    "sentence": "In January 2027, customers will also be able to issue private ML-DSA certificates from Origin CA, making PQ authentication available without having to operate their own private CA.",
    "signature_words": "certificates",
    "signatures_named": "YES",
    "signers": ""
   },
   "B": {
    "alert": "AHEAD_OF_SCHEDULE",
    "new_date": "January 2027",
    "old_date": "",
    "scope": "SIGNATURES_OR_CERTIFICATES",
    "scope_words": "private ML-DSA certificates from Origin CA",
    "sentence": "In January 2027, customers will also be able to issue private ML-DSA certificates from Origin CA, making PQ authentication available without having to operate their own private CA.",
    "signature_words": "certificates",
    "signatures_named": "YES",
    "signers": ""
   },
   "both": "AHEAD_OF_SCHEDULE",
   "instructions": "d09ff405a28a5f48",
   "models": {
    "A": "claude-sonnet-5-5",
    "B": "gpt-6.2-astra"
   },
   "score": 8,
   "score_table": "49afb4eecdbd363f"
  },
  "label": "AHEAD OF SCHEDULE",
  "line": "AHEAD OF SCHEDULE: Cloudflare gives January 2027 for private ML-DSA certificates; this channel had 2029",
  "page_key": "page:https://blog.cloudflare.com/pq-your-domain:8ac99b68d8b3ebbb",
  "page_title": "Ahead of the deadline: How Cloudflare is upgrading your domain's cryptography",
  "page_url": "https://blog.cloudflare.com/pq-your-domain/",
  "words": {
   "org": "Cloudflare"
  }
 },
 "id": "QC-2026-0007",
 "layout": "10f",
 "organisation": "Cloudflare",
 "prev_hash": "d73b282c7279d620f1f1c326adb95ce422cce4d52dc4287e8e5923ae339eb667",
 "published_utc": "2026-12-11T22:00:10Z",
 "role": null,
 "rule": "J_text_judge",
 "rule_digest": "f374d54a133cbdced403ac8a2f07fe8eb18e169f6ec412016ea8d138aee4e010",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 6,
 "signature": "HnaDt4BBo64aKCSg7x1oZYw/yI4wMwNOuTe9TjXcF5SYlB0fCAorEpWKNbg54N3NxUynr9UnqTl7N3aK7C5uCQ==",
 "signer": "qc-1",
 "source_url": "https://blog.cloudflare.com/pq-your-domain/",
 "target_id": "F-CF",
 "type": "ahead_of_schedule",
 "what_changed": "AHEAD OF SCHEDULE: Cloudflare gives January 2027 for private ML-DSA certificates; this channel had 2029"
}
```
