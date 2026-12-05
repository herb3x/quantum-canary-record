# QC-2026-0001

Posted to the channel as:

```
NEW POST FROM LET'S ENCRYPT: "Cryptographic Algorithm Plans and Recommendations"
Let's Encrypt published this post on its blog. It uses the terms "merkle tree certificates", "ml-dsa", "post-quantum" and "2027". This alert reports that the post exists; read it at the source.
Not signed by Let's Encrypt: read from its website.
Source: https://letsencrypt.org/2026/12/03/crypto-algorithms.html
Proof: https://github.com/herb3x/quantum-canary-record/tree/main/alerts/QC-2026-0001
Public record of every alert (QC-2026-0001): https://github.com/herb3x/quantum-canary-record/blob/main/record/feed.jsonl
```

Signed by server `qc-1`. Entry 1 in [the record](../../record/feed.jsonl).

## The raw files this alert rests on

- [`7e71815718b1c1dfb677882ebf0236a42927e6951beba79b0fdd97f6c60ee78b`](../../../../evidence/7e71815718b1c1dfb677882ebf0236a42927e6951beba79b0fdd97f6c60ee78b)
- [`a470b420cc816e0a17aaa72b436e6799b7fbe5a0f288a51dd605eefb9fe1150c`](../../../../evidence/a470b420cc816e0a17aaa72b436e6799b7fbe5a0f288a51dd605eefb9fe1150c)

Each file is named by its SHA-256 fingerprint. To check everything yourself, see the README at the top of this repository.

## The signed entry

```json
{
 "after": "646143e0b0eb6d0fe53afede01234bc58a34c79365b9ec2513a57ecbd6f87f4c",
 "before": "6f970ffbe7043b0344011a90020e95616791264509ad3ca8bfa11310031790eb",
 "code": "N1",
 "confirmed_utc": "2026-12-03T19:19:16Z",
 "corrects": null,
 "dedupe": "18b90529617443a69011111ad9670a9bf36a56f44ccd215970cf9adfd62b14ef",
 "evidence": [
  {
   "sha256": {
    "feed": "7e71815718b1c1dfb677882ebf0236a42927e6951beba79b0fdd97f6c60ee78b"
   },
   "vantage": 0
  },
  {
   "sha256": {
    "feed": "7e71815718b1c1dfb677882ebf0236a42927e6951beba79b0fdd97f6c60ee78b"
   },
   "vantage": 1
  },
  {
   "sha256": {
    "feed": "a470b420cc816e0a17aaa72b436e6799b7fbe5a0f288a51dd605eefb9fe1150c"
   },
   "vantage": 2
  }
 ],
 "evidence_class": "tls-attested",
 "facts": {
  "date_id": "3967f7d052c269cf0c507fb2",
  "link": "https://letsencrypt.org/2026/12/03/crypto-algorithms.html",
  "reference": null,
  "terms": [
   "merkle tree certificates",
   "ml-dsa",
   "post-quantum",
   "2027"
  ],
  "title": "Cryptographic Algorithm Plans and Recommendations",
  "words": {
   "kind": "feed",
   "noun": "key",
   "org": "Let's Encrypt",
   "place": "blog",
   "signer": "Let's Encrypt",
   "subject": "Official blog"
  }
 },
 "id": "QC-2026-0001",
 "organisation": "Let's Encrypt",
 "prev_hash": "0000000000000000000000000000000000000000000000000000000000000000",
 "published_utc": "2026-12-03T19:19:16Z",
 "role": null,
 "rule": "N1_post_matches_watch_list",
 "rule_digest": "9bf33400894396f7f4ad3f0f85cb96cf4aa2ebb63801baf1ae36f6482a15baf0",
 "rule_version": "1.2.0-draft",
 "schedule": null,
 "seq": 1,
 "signature": "BNrx4ONE4tti9kO+HSAuwJ1bU20H+/XuRjBXu6pXoI/Px8Q6HSnRoYz1/vmwQoLG5c7tLfGDito+tUPv0F2XBA==",
 "signer": "qc-1",
 "source_url": "https://letsencrypt.org/2026/12/03/crypto-algorithms.html",
 "target_id": "F-LE",
 "type": "new_post",
 "what_changed": "Let's Encrypt published a post titled \"Cryptographic Algorithm Plans and Recommendations\". Watch-list terms in it: merkle tree certificates, ml-dsa, post-quantum, 2027."
}
```
