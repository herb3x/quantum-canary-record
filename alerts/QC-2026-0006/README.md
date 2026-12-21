# QC-2026-0006

Posted to the channel as:

```
AHEAD OF SCHEDULE: Cloudflare gives January 2027 for a post-quantum certificate change; this channel had 2029
Source
```

## Notes in the record about this alert

- [QC-2026-0011](../QC-2026-0011/README.md): QC-2026-0006 compared Cloudflare’s January 2027 date with 2029, a year Cloudflare had already moved to 2027 on 3 Dec 2026, and the date was when customers can switch a setting on, not Cloudflare’s own date. The owner removed its channel and X messages on 12 Dec 2026. It stays in this record.

In the channel, the word Source links to this page: https://blog.cloudflare.com/pq-your-domain/

Signed by server `qc-1`. Entry 5 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- [`bc5d2b438550f911149832204bb4fe007bcf725d4d780c7d40ee85f299cda453`](../../evidence/bc5d2b438550f911149832204bb4fe007bcf725d4d780c7d40ee85f299cda453)

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "after": null,
 "before": null,
 "code": "J",
 "confirmed_utc": "2026-12-11T16:00:08Z",
 "corrects": null,
 "dedupe": "4acdd8a16f0d430b957969f7d24926e7ebbb8bfd68dbbaa1a3d22eeed8acfef8",
 "evidence": [
  {
   "sha256": {
    "page_text": "bc5d2b438550f911149832204bb4fe007bcf725d4d780c7d40ee85f299cda453"
   }
  }
 ],
 "evidence_class": "text-judged",
 "facts": {
  "headline": "Cloudflare gives January 2027 for a post-quantum certificate change; this channel had 2029",
  "judge": {
   "A": {
    "alert": "AHEAD_OF_SCHEDULE",
    "new_date": "January 2027",
    "old_date": "",
    "scope": "SIGNATURES_OR_CERTIFICATES",
    "scope_words": "PQ certificates",
    "sentence": "Customers will be able to enable PQ certificates in Cloudflare Tunnel via a configuration flag in January 2027, with this setting becoming generally available by default in February; again, watch our Changelog for updates.",
    "signature_words": "PQ certificates",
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
  "line": "AHEAD OF SCHEDULE: Cloudflare gives January 2027 for a post-quantum certificate change; this channel had 2029",
  "page_key": "page:https://blog.cloudflare.com/pq-your-domain:bc5d2b438550f911",
  "page_title": "Ahead of the deadline: How Cloudflare is upgrading your domain's cryptography",
  "page_url": "https://blog.cloudflare.com/pq-your-domain/",
  "words": {
   "org": "Cloudflare"
  }
 },
 "id": "QC-2026-0006",
 "layout": "10f",
 "organisation": "Cloudflare",
 "prev_hash": "ce373e1bc3cbcc650420def9592739bf16323f2d17ecb55dec7ede731a0dcc4c",
 "published_utc": "2026-12-11T16:00:08Z",
 "role": null,
 "rule": "J_text_judge",
 "rule_digest": "f374d54a133cbdced403ac8a2f07fe8eb18e169f6ec412016ea8d138aee4e010",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 5,
 "signature": "cBzN8V+O4vn4By+d2p3XIbAzjsyDi0+lfWnCdMlS1V7PCMP6rXDbXMcPsEGkjs2N3JeR9JBkOS852GsevEJmBw==",
 "signer": "qc-1",
 "source_url": "https://blog.cloudflare.com/pq-your-domain/",
 "target_id": "F-CF",
 "type": "ahead_of_schedule",
 "what_changed": "AHEAD OF SCHEDULE: Cloudflare gives January 2027 for a post-quantum certificate change; this channel had 2029"
}
```
