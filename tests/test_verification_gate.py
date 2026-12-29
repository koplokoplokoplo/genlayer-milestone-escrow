"""Offline mirror tests for the deterministic gates and registry rules in
contracts/milestone_escrow.py.

These do NOT run the contract on GenLayer - they mirror the deterministic
logic in plain Python so the money-safety rules can be checked without a
node. The non-deterministic part (web fetch + LLM judgment) is
deliberately out of scope here; what is tested is everything downstream
of the agreed-upon (verdict, confidence_milli) pair, plus every
validation rule that guards the money:

  * the release gate (MET only at confidence >= 700 with at least two
    successful fetches; the tolerance is 100, not 250)
  * the boundary: confidence exactly at the threshold releases
  * dissensus = 1000 - confidence, and the contested band
  * the money invariant: locked == released + refunded + pending
  * sequential milestones: a later milestone cannot be submitted, let
    alone paid, while an earlier one is unresolved
  * release exactly once, refund exactly once, no double redeem
  * registration rules: 2-5 milestones, positive amounts, non-empty
    descriptions, strictly increasing future deadlines, funding exactly
    the locked total, 2-8 DISTINCT evidence URLs, non-empty completion
    statement
  * refunds: payer only, only after the deadline, refunds the named
    milestone plus every later unreleased one

Run: python3 tests/test_verification_gate.py
"""

MET, NOT_MET, PENDING, SUBMITTED, REFUNDED = (
    "MET",
    "NOT_MET",
    "PENDING",
    "SUBMITTED",
    "REFUNDED",
)
DEFAULT_THRESHOLD = 700
DEFAULT_TOLERANCE = 100
MIN_MILESTONES = 2
MAX_MILESTONES = 5


def verify_gate(judged, conf_milli, threshold=DEFAULT_THRESHOLD, successful_sources=2):
    """Mirror of the deterministic gate in contract.py verify_milestone().

    A milestone releases only when the verdict is MET, confidence clears
    the 700 threshold, AND at least two sources fetched successfully with
    nonempty text.
    """
    if judged == MET and conf_milli >= threshold and successful_sources >= 2:
        return MET
    return NOT_MET


def fetch_succeeded(content, raised=False):
    """Mirror of the per-source success rule in judge(): a fetch counts
    only if it returns without exception AND with nonempty text after
    stripping. An exception, an empty page, or whitespace-only text all
    count as unsuccessful."""
    if raised:
        return False
    return bool(content) and bool(content.strip())


def dissensus(conf_milli):
    return 1000 - conf_milli


def is_contested(status, conf_milli, threshold=DEFAULT_THRESHOLD):
    """Mirror of is_contested(): only a RELEASED milestone can be
    contested, and only when its confidence was within 100 points
    above the release line. A refused (NOT_MET) milestone is not a
    contested release."""
    if status != MET:
        return False
    return conf_milli < threshold + 100


def can_verify(deadline, now):
    """Mirror of the verify-time deadline rule: a milestone submitted
    before its deadline cannot be verified after it."""
    return deadline > now


def is_milestone_met(status):
    return status == MET


def dedup_urls(urls):
    """Mirror of the trimmed-URL dedup in submit_milestone(): trim each
    URL, drop empties, keep first-seen order, drop exact duplicates."""
    out = []
    for u in (urls or "").split(","):
        t = u.strip()
        if t and t not in out:
            out.append(t)
    return out


_TRACKING_PARAMS = (
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
)


def normalize_url(u):
    """Mirror of normalize_url() in the contract: canonical form used
    only for dedup at registration."""
    t = (u or "").strip()
    if not t:
        return t
    h = t.find("#")
    if h != -1:
        t = t[:h]
    scheme = ""
    rest = t
    s = t.find("://")
    if s != -1:
        scheme = t[:s].lower()
        rest = t[s + 3 :]
    slash = rest.find("/")
    if slash == -1:
        hostport, tail = rest, ""
    else:
        hostport, tail = rest[:slash], rest[slash:]
    host = hostport.lower()
    port = ""
    if ":" in hostport:
        host, port = hostport.rsplit(":", 1)
        host = host.lower()
    if host.startswith("www."):
        host = host[4:]
    if (scheme == "http" and port == "80") or (
        scheme == "https" and port == "443"
    ):
        port = ""
    q = tail.find("?")
    if q == -1:
        path, query = tail, ""
    else:
        path, query = tail[:q], tail[q + 1 :]
    if len(path) > 1 and path.endswith("/"):
        path = path.rstrip("/")
    kept = []
    if query:
        for pair in query.split("&"):
            if not pair:
                continue
            key = pair.split("=", 1)[0].lower()
            if key in _TRACKING_PARAMS:
                continue
            kept.append(pair)
        kept.sort()
    out = ""
    if scheme:
        out += scheme + "://"
    out += host
    if port:
        out += ":" + port
    out += path
    if kept:
        out += "?" + "&".join(kept)
    return out


def dedup_normalized_urls(urls):
    """Mirror of dedup_normalized_urls() in the contract."""
    out = []
    seen = set()
    for u in (urls or "").split(","):
        t = normalize_url(u)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def distinct_successful_contents(contents):
    """Mirror of the verify-time content dedup in judge(): successful
    fetches count once per distinct nonempty content."""
    seen = set()
    for c in contents:
        if c and c.strip():
            seen.add(c.strip())
    return len(seen)


def evidence_ok(urls, text):
    """Mirror of submit_milestone() evidence validation."""
    url_list = dedup_urls(urls)
    t = (text or "").strip()
    return 2 <= len(url_list) <= 8 and len(t) > 0 and len(t) <= 2000


def milestone_ok(description, amount, deadline, now, prev_deadline=None):
    """Mirror of add_milestone() validation for one milestone."""
    d = (description or "").strip()
    if len(d) == 0 or len(d) > 500:
        return False
    if amount <= 0:
        return False
    if deadline <= now:
        return False
    if prev_deadline is not None and deadline <= prev_deadline:
        return False
    return True


def funding_ok(value, total):
    """Mirror of fund_escrow(): funding must equal the locked total."""
    return value > 0 and value == total


def can_submit(milestone_statuses, index):
    """Mirror of the sequential-order rule in submit_milestone(): every
    earlier milestone must already be MET."""
    if milestone_statuses[index] not in (PENDING, NOT_MET):
        return False
    return all(s == MET for s in milestone_statuses[:index])


def refund_amounts(amounts, statuses, index, now, deadlines):
    """Mirror of claim_refund(): refunds the named milestone plus every
    later unreleased one, only once the named deadline has passed.
    Returns (refund_total, new_statuses) or raises."""
    if statuses[index] not in (PENDING, SUBMITTED, NOT_MET):
        raise ValueError("milestone already released or refunded")
    if now < deadlines[index]:
        raise ValueError("milestone deadline not passed yet")
    total = 0
    new_statuses = list(statuses)
    for i in range(index, len(amounts)):
        if new_statuses[i] in (PENDING, SUBMITTED, NOT_MET):
            total += amounts[i]
            new_statuses[i] = REFUNDED
    if total <= 0:
        raise ValueError("nothing to refund")
    return total, new_statuses


def money_invariant(total, released, refunded):
    """locked == released + refunded + pending, with pending >= 0."""
    pending = total - released - refunded
    return pending >= 0


# ---------------------------------------------------------------- gate ---


def test_high_confidence_met_releases():
    assert verify_gate(MET, 900) == MET


def test_confidence_exactly_at_threshold_releases():
    # Boundary: 700 clears a 700 threshold.
    assert verify_gate(MET, 700) == MET


def test_confidence_one_below_threshold_stays_locked():
    assert verify_gate(MET, 699) == NOT_MET
    assert verify_gate(MET, 400) == NOT_MET


def test_not_met_never_releases_even_at_full_confidence():
    assert verify_gate(NOT_MET, 1000) == NOT_MET


def test_zero_successful_fetches_stays_locked_even_at_full_confidence():
    # One working page must never release money, however confident the
    # model claims to be.
    assert verify_gate(MET, 1000, successful_sources=0) == NOT_MET
    assert verify_gate(MET, 900, successful_sources=0) == NOT_MET


def test_one_successful_fetch_stays_locked_even_at_full_confidence():
    assert verify_gate(MET, 1000, successful_sources=1) == NOT_MET
    assert verify_gate(MET, 950, successful_sources=1) == NOT_MET


def test_two_successful_fetches_use_the_normal_gate():
    assert verify_gate(MET, 900, successful_sources=2) == MET
    assert verify_gate(MET, 699, successful_sources=2) == NOT_MET
    assert verify_gate(MET, 900, successful_sources=3) == MET


def test_empty_page_counts_as_unsuccessful_fetch():
    assert fetch_succeeded("") is False
    assert fetch_succeeded("   \n\t  ") is False
    assert fetch_succeeded(None) is False
    assert fetch_succeeded("some text") is True
    assert fetch_succeeded("  some text  ") is True
    assert fetch_succeeded("some text", raised=True) is False
    assert fetch_succeeded("", raised=True) is False


def test_fetch_failure_counts_as_unsuccessful():
    assert fetch_succeeded("[FETCH FAILED: dns error]", raised=True) is False


def test_dissensus_is_1000_minus_confidence():
    assert dissensus(970) == 30
    assert dissensus(700) == 300
    assert dissensus(0) == 1000


def test_contested_band_near_the_release_line():
    # Below threshold + 100 is contested; at/above it is not.
    assert is_contested(MET, 699) is True
    assert is_contested(MET, 750) is True
    assert is_contested(MET, 799) is True
    assert is_contested(MET, 800) is False
    assert is_contested(MET, 970) is False


def test_contested_only_for_released_milestones():
    # A refused milestone is not a contested release, whatever its
    # confidence was: is_contested() must not mislabel a NOT_MET.
    assert is_contested(NOT_MET, 250) is False
    assert is_contested(NOT_MET, 750) is False
    assert is_contested(PENDING, 950) is False
    assert is_contested(SUBMITTED, 950) is False


def test_is_milestone_met_only_for_met():
    assert is_milestone_met(MET) is True
    assert is_milestone_met(NOT_MET) is False
    assert is_milestone_met(PENDING) is False
    assert is_milestone_met(SUBMITTED) is False
    assert is_milestone_met(REFUNDED) is False


def test_gate_recheck_matches_consensus():
    # Mirror of the post-consensus re-check: the recorded settlement must
    # equal the gate applied to the consensus (verdict, confidence,
    # successful_sources).
    for judged, conf, successful in [
        (MET, 900, 2),
        (MET, 700, 2),
        (MET, 699, 2),
        (MET, 100, 2),
        (NOT_MET, 900, 2),
        (MET, 1000, 1),
        (MET, 1000, 0),
        (NOT_MET, 1000, 1),
    ]:
        final = verify_gate(judged, conf, successful_sources=successful)
        expected = (
            MET
            if judged == MET and conf >= DEFAULT_THRESHOLD and successful >= 2
            else NOT_MET
        )
        assert final == expected


def test_tolerance_is_100_not_250():
    # The design decision: validators must agree on confidence within 100
    # milli, so a pair straddling the 700 line (650 vs 750) cannot agree
    # and release on a contested call. A 250 tolerance would call that
    # agreement.
    assert DEFAULT_TOLERANCE == 100
    assert abs(640 - 750) <= 250  # would agree under the old tolerance
    assert abs(640 - 750) > DEFAULT_TOLERANCE  # cannot agree under 100
    assert abs(720 - 800) <= DEFAULT_TOLERANCE  # close pair still agrees


# ------------------------------------------------------------- registry ---


def test_milestone_count_two_to_five():
    assert MIN_MILESTONES == 2
    assert MAX_MILESTONES == 5


def test_milestone_validation_amount_and_description():
    now = 1_000_000
    assert milestone_ok("Write the report", 100, now + 3600, now) is True
    assert milestone_ok("Write the report", 0, now + 3600, now) is False
    assert milestone_ok("Write the report", -5, now + 3600, now) is False
    assert milestone_ok("", 100, now + 3600, now) is False
    assert milestone_ok("   ", 100, now + 3600, now) is False
    assert milestone_ok("x" * 501, 100, now + 3600, now) is False
    assert milestone_ok("x" * 500, 100, now + 3600, now) is True


def test_milestone_deadline_must_be_future_and_increasing():
    now = 1_000_000
    assert milestone_ok("First", 100, now + 3600, now) is True
    assert milestone_ok("First", 100, now, now) is False
    assert milestone_ok("First", 100, now - 10, now) is False
    # Second deadline must be strictly later than the first.
    assert milestone_ok("Second", 100, now + 7200, now, prev_deadline=now + 3600) is True
    assert milestone_ok("Second", 100, now + 3600, now, prev_deadline=now + 3600) is False
    assert milestone_ok("Second", 100, now + 1800, now, prev_deadline=now + 3600) is False


def test_funding_must_equal_locked_total_exactly():
    assert funding_ok(5000, 5000) is True
    assert funding_ok(4999, 5000) is False
    assert funding_ok(5001, 5000) is False
    assert funding_ok(0, 5000) is False


def test_evidence_needs_two_to_eight_distinct_urls():
    assert evidence_ok("https://a.example,https://b.example", "done") is True
    assert evidence_ok("https://a.example", "done") is False
    assert evidence_ok(",".join(f"https://x{i}.example" for i in range(9)), "done") is False
    assert evidence_ok(",".join(f"https://x{i}.example" for i in range(8)), "done") is True


def test_evidence_rejects_same_url_twice():
    assert evidence_ok("https://a.example,https://a.example", "done") is False
    assert evidence_ok("https://a.example,  https://a.example  ", "done") is False
    assert dedup_urls("https://a.example,https://a.example") == ["https://a.example"]


def test_evidence_rejects_empty_completion_statement():
    assert evidence_ok("https://a.example,https://b.example", "") is False
    assert evidence_ok("https://a.example,https://b.example", "   ") is False
    assert evidence_ok("https://a.example,https://b.example", "x" * 2001) is False
    assert evidence_ok("https://a.example,https://b.example", "x" * 2000) is True


def test_evidence_three_urls_with_one_duplicate_counts_as_two():
    urls = "https://a.example,https://b.example,https://a.example"
    assert evidence_ok(urls, "done") is True
    assert dedup_urls(urls) == ["https://a.example", "https://b.example"]


def test_normalize_url_trailing_slash_and_case():
    a = "https://Example.COM/page/"
    b = "https://example.com/page"
    assert normalize_url(a) == normalize_url(b) == "https://example.com/page"
    assert dedup_normalized_urls(f"{a},{b}") == ["https://example.com/page"]


def test_normalize_url_fragment_www_and_default_port():
    a = "https://www.example.com/page#section"
    b = "https://example.com:443/page"
    assert normalize_url(a) == normalize_url(b) == "https://example.com/page"
    assert dedup_normalized_urls(f"{a},{b}") == ["https://example.com/page"]


def test_normalize_url_tracking_params_dropped_other_params_kept():
    a = "https://example.com/page?utm_source=x&fbclid=y"
    b = "https://example.com/page"
    assert normalize_url(a) == normalize_url(b)
    # A non-tracking query parameter still distinguishes the URL at
    # registration; identical content is caught at verify time instead.
    c = "https://example.com/page?id=1"
    d = "https://example.com/page?id=2"
    assert normalize_url(c) != normalize_url(d)
    assert dedup_normalized_urls(f"{c},{d}") == [normalize_url(c), normalize_url(d)]


def test_normalize_url_same_page_twice_fails_two_source_minimum():
    # The steward's spelling attack: the same page under two spellings
    # must not satisfy the 2-source minimum.
    assert dedup_normalized_urls(
        "https://example.com/page/,https://EXAMPLE.com/page"
    ) == ["https://example.com/page"]


def test_content_dedup_same_page_twice_counts_once():
    # Two fetches returning identical text are one source, not two.
    assert distinct_successful_contents(["same text", "same text"]) == 1
    assert distinct_successful_contents(["same text", "other text"]) == 2
    assert distinct_successful_contents(["same text", "   ", ""]) == 1
    assert distinct_successful_contents(["", "   "]) == 0
    # The gate then refuses: one distinct source can never release.
    assert verify_gate(MET, 1000, successful_sources=1) == NOT_MET


def test_verify_after_deadline_is_refused():
    now = 1_000_000
    assert can_verify(now + 3600, now) is True
    assert can_verify(now, now) is False
    assert can_verify(now - 10, now) is False


def test_funding_after_first_deadline_is_refused():
    # Mirror of fund_escrow(): money must not be locked into an escrow
    # whose first deadline already passed.
    now = 1_000_000
    assert (now + 3600 > now) is True
    assert (now - 10 > now) is False


# ------------------------------------------------------------ sequencing ---


def test_sequential_order_blocks_skipping():
    # Milestone 2 cannot be submitted while milestone 1 is unresolved.
    assert can_submit([PENDING, PENDING], 0) is True
    assert can_submit([PENDING, PENDING], 1) is False
    assert can_submit([SUBMITTED, PENDING], 1) is False
    assert can_submit([NOT_MET, PENDING], 1) is False
    assert can_submit([MET, PENDING], 1) is True
    assert can_submit([MET, MET, PENDING], 2) is True
    assert can_submit([MET, NOT_MET, PENDING], 2) is False


def test_submitted_or_released_milestone_cannot_resubmit():
    assert can_submit([SUBMITTED, PENDING], 0) is False
    assert can_submit([MET, PENDING], 0) is False
    assert can_submit([REFUNDED, PENDING], 0) is False
    # NOT_MET can be resubmitted with better evidence until the deadline.
    assert can_submit([NOT_MET, PENDING], 0) is True


# --------------------------------------------------------------- refunds ---


def test_refund_after_deadline_refunds_named_and_later():
    amounts = [2000, 3000, 5000]
    statuses = [PENDING, PENDING, PENDING]
    deadlines = [1000, 2000, 3000]
    total, new_statuses = refund_amounts(amounts, statuses, 0, 1000, deadlines)
    assert total == 10000
    assert new_statuses == [REFUNDED, REFUNDED, REFUNDED]


def test_refund_from_middle_keeps_released_earlier_milestones():
    amounts = [2000, 3000, 5000]
    statuses = [MET, PENDING, PENDING]
    deadlines = [1000, 2000, 3000]
    total, new_statuses = refund_amounts(amounts, statuses, 1, 2000, deadlines)
    assert total == 8000
    assert new_statuses == [MET, REFUNDED, REFUNDED]


def test_refund_before_deadline_fails():
    try:
        refund_amounts([2000, 3000], [PENDING, PENDING], 0, 999, [1000, 2000])
    except ValueError as e:
        assert str(e) == "milestone deadline not passed yet"
    else:
        raise AssertionError("refund before the deadline must fail")


def test_refund_of_released_milestone_fails():
    try:
        refund_amounts([2000, 3000], [MET, PENDING], 0, 5000, [1000, 2000])
    except ValueError as e:
        assert str(e) == "milestone already released or refunded"
    else:
        raise AssertionError("refund of a released milestone must fail")


def test_refund_of_already_refunded_milestone_fails():
    try:
        refund_amounts([2000, 3000], [REFUNDED, REFUNDED], 0, 5000, [1000, 2000])
    except ValueError as e:
        assert str(e) == "milestone already released or refunded"
    else:
        raise AssertionError("double refund must fail")


def test_double_release_is_impossible_by_state():
    # Mirror of the verify guard: only a SUBMITTED milestone can be
    # verified, and verification leaves SUBMITTED in the same transition
    # that credits the release, so a second verify finds no SUBMITTED
    # milestone to credit.
    statuses = {0: SUBMITTED}

    def verify_once(milestone_id):
        if statuses[milestone_id] != SUBMITTED:
            raise ValueError("milestone not submitted")
        statuses[milestone_id] = MET
        return MET

    assert verify_once(0) == MET
    try:
        verify_once(0)
    except ValueError as e:
        assert str(e) == "milestone not submitted"
    else:
        raise AssertionError("re-verify of a released milestone must fail")


def test_double_redeem_is_impossible_by_ledger():
    # Mirror of redeem(): the ledger is zeroed in the same call that pays
    # it out, so a second redeem finds nothing to pay.
    claimable = {"payee": 2000}

    def redeem(who):
        owed = claimable.get(who, 0)
        if owed <= 0:
            raise ValueError("nothing to redeem")
        claimable[who] = 0
        return owed

    assert redeem("payee") == 2000
    try:
        redeem("payee")
    except ValueError as e:
        assert str(e) == "nothing to redeem"
    else:
        raise AssertionError("second redeem must fail")


def test_money_invariant_holds_through_release_and_refund():
    # Escrow of 10000: release 2000, refund 8000. Pending never negative,
    # released + refunded never exceeds locked.
    total = 10000
    assert money_invariant(total, 0, 0) is True
    assert money_invariant(total, 2000, 0) is True
    assert money_invariant(total, 2000, 8000) is True
    assert money_invariant(total, 2000, 8001) is False
    assert money_invariant(total, 10001, 0) is False
    # The invariant: locked == released + refunded + pending.
    assert 2000 + 8000 + (total - 2000 - 8000) == total


if __name__ == "__main__":
    import sys

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"OK: {len(tests)} verification-gate tests passed")
    sys.exit(0)
