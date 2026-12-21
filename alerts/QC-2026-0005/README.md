# QC-2026-0005

Posted to the channel as:

```
MIGRATION MILESTONE: Google reports ML-DSA (post-quantum) signatures now in use
Source
```

## Notes in the record about this alert

- [QC-2026-0010](../QC-2026-0010/README.md): QC-2026-0005 reported a change Google had made in March 2026, nine months before (a recap of work already done, not a new change). The owner removed its channel and X messages on 12 Dec 2026. It stays in this record.

In the channel, the word Source links to this page: https://blog.google/security/post-quantum-security-on-android/

Signed by server `qc-1`. Entry 4 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- [`ee9d95de287fe879f1e85662f4cdc0d0a44ac2091dd116a59bdaf13293ed8983`](../../evidence/ee9d95de287fe879f1e85662f4cdc0d0a44ac2091dd116a59bdaf13293ed8983)

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "after": null,
 "before": null,
 "code": "J",
 "confirmed_utc": "2026-12-10T19:08:09Z",
 "corrects": null,
 "dedupe": "e8522dbf51b097452968cc7aa24b140dd09e61fe8f8ed503c3d0a1101632c715",
 "evidence": [
  {
   "sha256": {
    "page_text": "ee9d95de287fe879f1e85662f4cdc0d0a44ac2091dd116a59bdaf13293ed8983"
   }
  }
 ],
 "evidence_class": "text-judged",
 "facts": {
  "headline": "Google reports ML-DSA (post-quantum) signatures now in use",
  "judge": {
   "A": {
    "alert": "MIGRATION_MILESTONE",
    "new_date": "",
    "old_date": "",
    "scope": "",
    "scope_words": "",
    "sentence": "In March 2026 , Android 17 introduced the first phase of Android's quantum-resistant chain of trust : NIST ML-DSA in Android Verified Boot, hardware-backed ML-DSA keys in Android Keystore, and a hybrid signing scheme in Google Play App Signing.",
    "signature_words": "hybrid signing scheme",
    "signatures_named": "YES",
    "signers": ""
   },
   "B": {
    "alert": "MIGRATION_MILESTONE",
    "new_date": "",
    "old_date": "",
    "scope": "",
    "scope_words": "",
    "sentence": "On the application side, Google apps are actively transitioning to hybrid ML-DSA signatures through Google Play App Signing, while developers distributing outside Play can adopt the same hybrid scheme using Android's open-source signing tools.",
    "signature_words": "signatures",
    "signatures_named": "YES",
    "signers": ""
   },
   "both": "MIGRATION_MILESTONE",
   "instructions": "d09ff405a28a5f48",
   "models": {
    "A": "claude-sonnet-5-5",
    "B": "gpt-6.2-astra"
   },
   "score": 7,
   "score_table": "49afb4eecdbd363f"
  },
  "label": "MIGRATION MILESTONE",
  "line": "MIGRATION MILESTONE: Google reports ML-DSA (post-quantum) signatures now in use",
  "page_key": "page:https://blog.google/security/post-quantum-security-on-android:ee9d95de287fe879",
  "page_title": "Post-quantum security on Android: From hardware to applications",
  "page_url": "https://blog.google/security/post-quantum-security-on-android/",
  "words": {
   "org": "Google"
  }
 },
 "id": "QC-2026-0005",
 "layout": "10f",
 "organisation": "Google",
 "prev_hash": "67b6c251fcec33ef46c79028cd1942f140222a3f06c20e67817f5947dbbd7f93",
 "published_utc": "2026-12-10T19:08:09Z",
 "role": null,
 "rule": "J_text_judge",
 "rule_digest": "f374d54a133cbdced403ac8a2f07fe8eb18e169f6ec412016ea8d138aee4e010",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 4,
 "signature": "t1dMAtiVfiCQbR+vgLzWNN+ZOMEgtPtMhdRXnqPH9djfRnRFerB6LGv4LoW/xFgqWTZjB26KvXmdTM/4P+9aCw==",
 "signer": "qc-1",
 "source_url": "https://blog.google/security/post-quantum-security-on-android/",
 "target_id": "N-GSEC",
 "type": "migration_milestone",
 "what_changed": "MIGRATION MILESTONE: Google reports ML-DSA (post-quantum) signatures now in use"
}
```
