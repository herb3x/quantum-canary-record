# QC-2026-0004

Posted to the channel as:

```
AHEAD OF SCHEDULE: OpenAI moves its date from several years out to the first half of 2027 for moving its own systems to post-quantum cryptography
Source
```

## Notes in the record about this alert

- [QC-2026-0009](../QC-2026-0009/README.md): QC-2026-0004 was the same event as QC-2026-0003: the same joint statement, on OpenAI’s site 36 minutes later. Its channel and X messages were removed by the owner on 5 Dec 2026 at about 18:59 Paris.

In the channel, the word Source links to this page: https://openai.com/index/joint-statement-recent-advances-cryptography

Signed by server `qc-1`. Entry 3 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- [`7d11c978fad3e8e60f595f606e5d3915b76c9f715f1b378a70c9c2952ec33029`](../../evidence/7d11c978fad3e8e60f595f606e5d3915b76c9f715f1b378a70c9c2952ec33029)

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "after": null,
 "before": null,
 "code": "J",
 "confirmed_utc": "2026-12-05T17:58:01Z",
 "corrects": null,
 "dedupe": "0e71b94232379d204d99858b43bb58f21907889eed727532268c5f82f97ba436",
 "evidence": [
  {
   "sha256": {
    "page_text": "7d11c978fad3e8e60f595f606e5d3915b76c9f715f1b378a70c9c2952ec33029"
   }
  }
 ],
 "evidence_class": "text-judged",
 "facts": {
  "headline": "OpenAI moves its date from several years out to the first half of 2027 for moving its own systems to post-quantum cryptography",
  "judge": {
   "A": {
    "alert": "AHEAD_OF_SCHEDULE",
    "new_date": "the first half of 2027",
    "old_date": "several years out",
    "scope": "WHOLE_ORGANISATION",
    "scope_words": "our own systems",
    "sentence": "OpenAI and Anthropic are aggressively bringing forward the migration of our own systems from several years out to the first half of 2027 with critical systems finishing migration earlier.",
    "signature_words": "",
    "signatures_named": "NO",
    "signers": ""
   },
   "B": {
    "alert": "AHEAD_OF_SCHEDULE",
    "new_date": "the first half of 2027",
    "old_date": "several years out",
    "scope": "WHOLE_ORGANISATION",
    "scope_words": "our own systems",
    "sentence": "OpenAI and Anthropic are aggressively bringing forward the migration of our own systems from several years out to the first half of 2027 with critical systems finishing migration earlier.",
    "signature_words": "",
    "signatures_named": "NO",
    "signers": ""
   },
   "both": "AHEAD_OF_SCHEDULE",
   "instructions": "d09ff405a28a5f48",
   "models": {
    "A": "claude-sonnet-5-5",
    "B": "gpt-6.2-astra"
   },
   "score": 4,
   "score_table": "49afb4eecdbd363f"
  },
  "label": "AHEAD OF SCHEDULE",
  "line": "AHEAD OF SCHEDULE: OpenAI moves its date from several years out to the first half of 2027 for moving its own systems to post-quantum cryptography",
  "page_key": "page:https://openai.com/index/joint-statement-recent-advances-cryptography:7d11c978fad3e8e6",
  "page_title": "Joint statement from OpenAI and Anthropic on recent advances in cryptography",
  "page_url": "https://openai.com/index/joint-statement-recent-advances-cryptography",
  "words": {
   "org": "OpenAI"
  }
 },
 "id": "QC-2026-0004",
 "layout": "10f",
 "organisation": "OpenAI",
 "prev_hash": "bb18ef7af1a7d0775bbf02e8cc5f41394f1e167efceb9d5c1b5ac076aa2b019c",
 "published_utc": "2026-12-05T17:58:01Z",
 "role": null,
 "rule": "J_text_judge",
 "rule_digest": "f374d54a133cbdced403ac8a2f07fe8eb18e169f6ec412016ea8d138aee4e010",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 3,
 "signature": "xXeAjzA0rtcY6X1fkzZI8vso9MXwzIK484tjgoC6JwiB4U2FfCup32KAnYjcVRl1eHdpzuAaYM3eh16u+CspAQ==",
 "signer": "qc-1",
 "source_url": "https://openai.com/index/joint-statement-recent-advances-cryptography",
 "target_id": "F-OAI",
 "type": "ahead_of_schedule",
 "what_changed": "AHEAD OF SCHEDULE: OpenAI moves its date from several years out to the first half of 2027 for moving its own systems to post-quantum cryptography"
}
```
