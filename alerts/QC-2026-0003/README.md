# QC-2026-0003

Posted to the channel as:

```
AHEAD OF SCHEDULE: Anthropic moves its date from several years out to the first half of 2027 for moving the migration of its own systems to post-quantum cryptography
Source
```

In the channel, the word Source links to this page: https://www.anthropic.com/news/joint-statement-cryptography

Signed by server `qc-1`. Entry 2 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- [`b3b79952aa4f407c31fa5f0be06c15a0ac12290aa152c3bcc816928fa5221f56`](../../evidence/b3b79952aa4f407c31fa5f0be06c15a0ac12290aa152c3bcc816928fa5221f56)

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "after": null,
 "before": null,
 "code": "J",
 "confirmed_utc": "2026-12-05T17:22:16Z",
 "corrects": null,
 "dedupe": "9d16e985b4830ef08c03061c10af679abac91ebc226acc7118ecfb875230f291",
 "evidence": [
  {
   "sha256": {
    "page_text": "b3b79952aa4f407c31fa5f0be06c15a0ac12290aa152c3bcc816928fa5221f56"
   }
  }
 ],
 "evidence_class": "text-judged",
 "facts": {
  "headline": "Anthropic moves its date from several years out to the first half of 2027 for moving the migration of its own systems to post-quantum cryptography",
  "judge": {
   "A": {
    "alert": "AHEAD_OF_SCHEDULE",
    "new_date": "the first half of 2027",
    "old_date": "several years out",
    "scope": "WHOLE_ORGANISATION",
    "scope_words": "the migration of our own systems",
    "sentence": "Anthropic and OpenAI are aggressively bringing forward the migration of our own systems from several years out to the first half of 2027, with critical systems finishing migration earlier.",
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
    "sentence": "Anthropic and OpenAI are aggressively bringing forward the migration of our own systems from several years out to the first half of 2027, with critical systems finishing migration earlier.",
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
  "line": "AHEAD OF SCHEDULE: Anthropic moves its date from several years out to the first half of 2027 for moving the migration of its own systems to post-quantum cryptography",
  "page_key": "page:https://www.anthropic.com/news/joint-statement-cryptography:b3b79952aa4f407c",
  "page_title": "We're publishing a joint statement with OpenAI on recent advances in cryptography, including weaknesses our researchers separately found while testing unreleased models, and why we support the US government's call to move quickly to post-quantum standards.",
  "page_url": "https://www.anthropic.com/news/joint-statement-cryptography",
  "words": {
   "org": "Anthropic"
  }
 },
 "id": "QC-2026-0003",
 "layout": "10f",
 "organisation": "Anthropic",
 "prev_hash": "e57a160b88af867367ef60c485eb3b050bcab676740c8e54db69618aa75c90f9",
 "published_utc": "2026-12-05T17:22:16Z",
 "role": null,
 "rule": "J_text_judge",
 "rule_digest": "f374d54a133cbdced403ac8a2f07fe8eb18e169f6ec412016ea8d138aee4e010",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 2,
 "signature": "dzgR4slINcsUGmckFPC+U3/oQZjL150gJe/X9UdnGWGJi7adulj/REvuUgoCr70tpOdT43vES4BVi88g94ckDQ==",
 "signer": "qc-1",
 "source_url": "https://www.anthropic.com/news/joint-statement-cryptography",
 "target_id": "N-ANTH",
 "type": "ahead_of_schedule",
 "what_changed": "AHEAD OF SCHEDULE: Anthropic moves its date from several years out to the first half of 2027 for moving the migration of its own systems to post-quantum cryptography"
}
```
