"""Score table v2 (Alert quality, approved by Harvey 3 Dec 23:18), worked out by code from the judge's fixed fields and facts code holds.
Never shown in alerts (Harvey 23:23)."""
import re
YEAR = re.compile(r'(?<!\d)(20\d\d)(?!\d)')
def years(s): return [int(y) for y in YEAR.findall(s or '')]
def score(alert, gov, old_date, new_date, alert_year, signatures_named, signed=False, key_removed=False, emergency=False, algo_change=False):
    """Returns (score, breakdown). alert: judge type or a rule-code type."""
    parts = []
    if emergency: parts.append(('emergency', 9))
    elif alert == 'MIGRATION_MILESTONE': parts.append(('milestone', 6))
    elif alert == 'AHEAD_OF_SCHEDULE':
        o, n = years(old_date), years(new_date)
        if o and n and min(n) < min(o): parts.append(('ahead of schedule', 4)); parts.append(('years earlier', min(3, min(o) - min(n))))
        else: parts.append(('new deadline', 3))
    elif alert == 'CALL_TO_MIGRATE_NOW': parts.append(('call', 2))
    elif algo_change: parts.append(('algorithm change', 1))
    else: return 0, [('none or new post', 0)]
    if key_removed: parts.append(('old key removed', 2))
    if gov: parts.append(('government', 2))
    n = years(new_date)
    if alert == 'AHEAD_OF_SCHEDULE' and n and alert_year and min(n) - alert_year <= 2: parts.append(('within 2 years', 1))
    if signatures_named: parts.append(('signatures named', 1))
    if signed: parts.append(('own signature', 1))
    return min(10, sum(p for _, p in parts)), parts
if __name__ == '__main__':   # the table's own worked examples (Alert quality, Step 4)
    T = [(('AHEAD_OF_SCHEDULE', False, '2029', '2027', 2026, True), 8), (('AHEAD_OF_SCHEDULE', False, '2033', '2029', 2026, False), 7),
         (('AHEAD_OF_SCHEDULE', True, '', 'December 31, 2031', 2026, True), 6), (('AHEAD_OF_SCHEDULE', True, '', '2035', 2025, False), 5),
         (('AHEAD_OF_SCHEDULE', False, '', '2027', 2026, True), 5), (('CALL_TO_MIGRATE_NOW', True, '', '', 2024, True), 5),
         (('CALL_TO_MIGRATE_NOW', True, '', '', 2026, False), 4), (('CALL_TO_MIGRATE_NOW', False, '', '', 2026, False), 2),
         (('AHEAD_OF_SCHEDULE', False, '', '2029', 2026, False), 3), (('NONE', False, '', '', 2026, False), 0)]
    for a, want in T:
        got = score(*a)[0]; assert got == want, (a, got, want)
    assert score('MIGRATION_MILESTONE', False, '', '', 2026, True, key_removed=True)[0] == 9
    print('table v2 examples: all', len(T) + 1, 'match')
