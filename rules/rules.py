"""Classifier, rule table v1.1.0-draft. Pure functions: observation -> (tier, code).
Public tiers (auto-publish): emergency, ahead_of_schedule, migration_milestone, algorithm_change.
Private: grey. Bad data: outage (never a change)."""
from .recog import posture
PUBLIC = ("emergency", "ahead_of_schedule", "migration_milestone", "algorithm_change", "new_post")
PRIORITY = {"emergency": 0, "ahead_of_schedule": 1, "migration_milestone": 2, "algorithm_change": 3, "new_post": 4, "grey": 8, "outage": 9}
COMPROMISE = {"key_compromise", "ca_compromise", "aa_compromise"}

def classify(o):
    if not o.get("valid", True):
        return ("outage", "bad_data")
    k = o["kind"]
    if k == "posture":
        a, b = posture(o["before"]), posture(o["after"])
        if b == "EMPTY":
            return ("outage", "empty_key_set")
        if "U" in (a, b):
            return ("grey", "recogniser_gap")
        if not o.get("self_operated", False):
            return ("grey", "vendor_operated")
        signed = o.get("evidence_class") == "target-signed"
        c = o.get("commitment")
        when = o["date"]
        if (a, b) == ("C", "C"):
            retired = sorted(set(o.get("groups_before", [])) - set(o.get("groups_after", [])))
            if retired and o.get("groups_after") and signed:
                return ("algorithm_change", "C1_family_retired")
            return ("grey", "classical_change")
        if (a, b) in (("C", "C+PQ"), ("C+PQ", "PQ")):
            if c and c["kind"] == "window" and when < c["earliest"]:
                return ("ahead_of_schedule", "A2_action_before_window")
            return ("migration_milestone", "M1_pq_added" if b == "C+PQ" else "M2_classical_removed")
        if (a, b) == ("C", "PQ"):
            if c and c.get("earliest") and when >= c["earliest"]:
                return ("migration_milestone", "M2_classical_removed_no_overlap")
            if not signed:
                # Harvey, 5 Dec 2026 (HQ 02:45): an outright swap to post-quantum with no overlap at an unsigned source is a
                # Migration milestone. Never an Emergency for unsigned data (was private: unsigned_emergency_pattern).
                return ("migration_milestone", "M2_classical_removed_no_overlap")
            return ("emergency", "E2_classical_removed_no_overlap")
        return ("grey", "pq_withdrawn_or_changed")
    if k == "revocation":
        if not o.get("signature_valid", False):
            return ("outage", "crl_signature_invalid")
        if not o.get("subject_is_watched_ca", False):
            return ("grey", "non_ca_revocation")
        if o.get("reason") in COMPROMISE:
            return ("emergency", "E1_compromise_coded_revocation")
        return ("grey", "ca_revocation_other_reason")
    if k == "timetable":
        old, new = o.get("old"), o.get("new")
        if old is None and new is None:
            return ("grey", "no_dated_commitment")
        if old is None:
            return ("migration_milestone", "M5_first_date_published")
        if new is None:
            return ("grey", "commitment_removed")
        if new["latest"] < old["latest"] and new["earliest"] <= old["earliest"]:
            return ("ahead_of_schedule", "A1_date_moved_earlier")
        if new == old:
            return ("grey", "text_change_no_date_change" if o.get("text_changed") else "no_change")
        return ("grey", "date_moved_later_or_ambiguous")
    if k == "policy":
        a, b = posture(o["before"]), posture(o["after"])
        if "U" in (a, b):
            return ("grey", "recogniser_gap")
        if a == "C" and b in ("C+PQ", "PQ"):
            return ("migration_milestone", "M3_policy_permits_pq")
        return ("grey", "policy_change_other")
    if k == "status":
        if o["after"] == "Deployed" and o["before"] != "Deployed":
            return ("migration_milestone", "M4_status_deployed")
        return ("grey", "status_change")
    if k == "feed_post":
        if o.get("level") not in ("title", "body"):
            return ("grey", "feed_post_no_match")
        # "NEW POST FROM" is dropped (Alert quality step 10f, Harvey 4 Dec 19:16): the model judge's text alerts replace it.
        # A matching post is logged privately, whatever the feed's publish setting.
        return ("grey", "feed_match_shadow")
    if k == "trust_program":
        # Rule M6 (New sources, 2 Dec 2026), adopted by Harvey 5 Dec 2026 (HQ 02:45): a post-quantum trust programme lists
        # an issuer in a realm that is not test-only.
        from .newsrc import realm_is_trusted
        a, b = o.get("before"), o.get("after")
        if b and b.get("type") == "ISSUER" and realm_is_trusted(b.get("realm")) and not (a and realm_is_trusted(a.get("realm"))):
            return ("migration_milestone", "M6_pq_programme_issuer_trusted")
        return ("grey", "trust_program_change")
    if k == "registry_change":
        return ("grey", "registry_change_" + str(o.get("what", "other")))
    if k == "new_document":
        return ("grey", "new_document_not_tracked")
    if k == "correlation":
        return ("grey", "correlation_logged")
    return ("grey", "rate_rule_disabled" if k == "volume" else "unknown_observation_kind")
