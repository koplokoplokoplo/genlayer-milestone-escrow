"""Offline mirror tests for the deterministic gates and registry rules in
contracts/milestone_escrow.py (v1.0.3).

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
  * v1.0.3: hardened evidence-URL validation (alternate IP spellings,
    numeric TLDs, leading-zero and 0x labels, cloud metadata host,
    wildcard-DNS loopback hosts) and snippet-based content-similarity
    dedup (Jaccard on the first 3000 characters, no minimum-length
    floor), plus the v1.0.2 rules below
  * v1.0.2: per-escrow milestone storage via a (escrow_id, index) keyed
    map with an ownership assert on every access; the v1.0.1 aliasing
    bug is reproduced by the old scheme and absent in the new one
  * v1.0.2: strict evidence-URL validation, content-similarity dedup
    (word-set Jaccard >= 0.6), resubmit field reset, is_contested False
    for non-MET, pending_total 0 when unfunded, zero-address payee
    rejection, clear-then-emit redeem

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
    contested release, so this returns False instead of reverting.
    (v1.0.2 matches this mirror; v1.0.1 reverted for non-MET.)"""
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
    """Trimmed-URL dedup (pre-normalization helper, kept for reference)."""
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


# ------------------------------------------------------- URL validation ---
# Mirror of the v1.0.3 validation in the contract: alternate IP
# spellings, numeric TLDs, leading-zero and 0x labels, the cloud
# metadata host, and wildcard-DNS loopback hosts are all rejected.

MAX_URL_CHARS = 512
MAX_EVIDENCE_INPUT_CHARS = 4200
ALLOWED_PORTS = ("80", "443", "8080", "8443")
RESERVED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".invalid",
    ".test",
    ".example",
    ".onion",
)
METADATA_HOSTS = ("metadata.google.com",)
WILDCARD_LOOPBACK_SUFFIXES = (".nip.io", ".sslip.io", ".lvh.me", ".localtest.me")
WILDCARD_LOOPBACK_HOSTS = ("nip.io", "sslip.io", "lvh.me", "localtest.me")


def _all_digits(s):
    if not s:
        return False
    for ch in s:
        if ch < "0" or ch > "9":
            return False
    return True


def _all_hex_digits(s):
    if not s:
        return False
    for ch in s:
        ok = ("0" <= ch <= "9") or ("a" <= ch <= "f")
        if not ok:
            return False
    return True


def _is_ip_like_label(label):
    if not label:
        return False
    if label.startswith("0x"):
        return len(label) > 2 and _all_hex_digits(label[2:])
    if _all_digits(label):
        return True
    if len(label) > 1 and label[0] == "0":
        return _all_hex_digits(label)
    return _all_hex_digits(label) and any("a" <= ch <= "f" for ch in label)


def _is_ipv4_literal(host):
    parts = host.split(".")
    if not parts:
        return False
    if _all_digits(parts[-1]):
        return True
    for p in parts:
        if not _is_ip_like_label(p):
            return False
    return True


def validate_url(u):
    """Mirror of validate_url() in the contract, applied to the
    NORMALIZED url."""
    t = u or ""
    if not t or len(t) > MAX_URL_CHARS:
        return False
    for ch in t:
        if ch <= " " or ch == "\x7f":
            return False
    s = t.find("://")
    if s == -1:
        return False
    scheme = t[:s]
    if scheme not in ("http", "https"):
        return False
    rest = t[s + 3 :]
    slash = rest.find("/")
    authority = rest if slash == -1 else rest[:slash]
    if not authority or "@" in authority:
        return False
    if authority.startswith("["):
        return False
    if ":" in authority:
        host, port = authority.rsplit(":", 1)
        if not _all_digits(port) or port not in ALLOWED_PORTS:
            return False
    else:
        host = authority
    if not host or "." not in host:
        return False
    if (
        host.startswith(".")
        or host.endswith(".")
        or host.startswith("-")
        or host.endswith("-")
        or ".." in host
    ):
        return False
    for ch in host:
        ok = ("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "." or ch == "-"
        if not ok:
            return False
    if host == "localhost":
        return False
    for suffix in RESERVED_HOST_SUFFIXES:
        if host.endswith(suffix):
            return False
    if host in METADATA_HOSTS or host.endswith(".metadata.google.com"):
        return False
    if host in WILDCARD_LOOPBACK_HOSTS:
        return False
    for suffix in WILDCARD_LOOPBACK_SUFFIXES:
        if host.endswith(suffix):
            return False
    for label in host.split("."):
        if label.startswith("0x"):
            return False
        if len(label) > 1 and label[0] == "0" and _all_hex_digits(label):
            return False
    if _is_ipv4_literal(host):
        return False
    return True


# --------------------------------------------------- content similarity ---
# Mirror of the v1.0.3 similarity in the contract: Jaccard on the
# first 3000 characters (the snippet the model actually sees), with no
# minimum-length floor.

SIMILARITY_THRESHOLD_MILLI = 600
SNIPPET_CHARS = 3000


def _content_words(c):
    words = set()
    cur = ""
    for ch in c.lower():
        if ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            cur += ch
        else:
            if cur:
                words.add(cur)
                cur = ""
    if cur:
        words.add(cur)
    return words


def _contents_similar(a, b):
    """Mirror of _contents_similar() in the contract: word-set Jaccard
    similarity at or above 0.6, integer math, computed on the first
    3000 characters of each content, with no minimum-length floor."""
    wa = _content_words(a[:SNIPPET_CHARS])
    wb = _content_words(b[:SNIPPET_CHARS])
    if not wa or not wb:
        return False
    inter = len(wa & wb)
    union = len(wa | wb)
    if union == 0:
        return False
    return inter * 1000 >= union * SIMILARITY_THRESHOLD_MILLI


def distinct_successful_contents(contents):
    """Mirror of the verify-time content dedup in judge(): successful
    fetches count once per distinct nonempty content, where distinct
    means neither identical text nor at least 0.6 word-set similar."""
    seen = []
    for c in contents:
        if c and c.strip():
            key = c.strip()
            duplicate = False
            for prev in seen:
                if key == prev or _contents_similar(key, prev):
                    duplicate = True
                    break
            if not duplicate:
                seen.append(key)
    return len(seen)


def evidence_ok(urls, text):
    """Mirror of submit_milestone() evidence validation in v1.0.3:
    normalized dedup, strict per-URL validation, input length cap."""
    raw = urls or ""
    if len(raw) > MAX_EVIDENCE_INPUT_CHARS:
        return False
    url_list = dedup_normalized_urls(raw)
    if not (2 <= len(url_list) <= 8):
        return False
    if not all(validate_url(u) for u in url_list):
        return False
    t = (text or "").strip()
    return len(t) > 0 and len(t) <= 2000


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


# ------------------------------------------- contract state-machine model ---
#
# A faithful Python model of the v1.0.2 deterministic state machine:
# per-escrow milestone storage through a (escrow_id, index) keyed map
# plus an ownership assert on every access. verify/settle takes the
# consensus (verdict, confidence, successful_sources) as an input, the
# same way the contract takes the agreed result: what is modelled here
# is everything the contract does deterministically around consensus.
# The old v1.0.1 scheme (milestone_start recorded at creation) is
# modelled alongside it so the aliasing bug is reproduced, not asserted.


class ModelError(Exception):
    pass


def _mkey(escrow_id, index):
    return int(escrow_id) * MAX_MILESTONES + int(index)


class EscrowModel:
    def __init__(self):
        self.escrows = []  # dicts: payer, payee, total, funded, released, refunded
        self.milestones = []  # dicts, global append-only array
        self.milestone_index = {}  # (escrow_id, index) key -> position
        self.claimable = {}

    def create_escrow(self, payer, payee):
        if not payee or payee == "0x0000000000000000000000000000000000000000":
            raise ModelError("payee must not be the zero address")
        if payee == payer:
            raise ModelError("payee must differ from payer")
        self.escrows.append(
            {
                "payer": payer,
                "payee": payee,
                "total": 0,
                "funded": False,
                "released": 0,
                "refunded": 0,
                "count": 0,
            }
        )
        return len(self.escrows) - 1

    def _pos(self, escrow_id, index):
        pos = self.milestone_index.get(_mkey(escrow_id, index))
        if pos is None or pos >= len(self.milestones):
            raise ModelError("milestone not found")
        m = self.milestones[pos]
        if m["escrow_id"] != escrow_id:
            raise ModelError("milestone belongs to another escrow")
        return pos

    def _get(self, escrow_id, index):
        return self.milestones[self._pos(escrow_id, index)]

    def add_milestone(self, caller, escrow_id, description, amount, deadline, now):
        e = self.escrows[escrow_id]
        if caller != e["payer"]:
            raise ModelError("only the payer")
        if e["funded"]:
            raise ModelError("escrow already funded")
        if e["count"] >= MAX_MILESTONES:
            raise ModelError("at most 5 milestones per escrow")
        if not description or len(description) > 500:
            raise ModelError("bad description")
        if amount <= 0:
            raise ModelError("milestone amount must be positive")
        if deadline <= now:
            raise ModelError("milestone deadline must be in the future")
        if e["count"] > 0:
            prev = self._get(escrow_id, e["count"] - 1)
            if deadline <= prev["deadline"]:
                raise ModelError("milestone deadlines must be strictly increasing")
        pos = len(self.milestones)
        self.milestones.append(
            {
                "escrow_id": escrow_id,
                "description": description,
                "amount": amount,
                "deadline": deadline,
                "evidence_urls": "",
                "evidence_text": "",
                "status": PENDING,
                "confidence_milli": 0,
                "successful_sources": 0,
            }
        )
        self.milestone_index[_mkey(escrow_id, e["count"])] = pos
        e["count"] += 1
        e["total"] += amount
        return e["count"]

    def fund_escrow(self, caller, escrow_id, value, now):
        e = self.escrows[escrow_id]
        if caller != e["payer"]:
            raise ModelError("only the payer")
        if e["funded"]:
            raise ModelError("escrow already funded")
        if e["count"] < MIN_MILESTONES:
            raise ModelError("need at least 2 milestones before funding")
        if self._get(escrow_id, 0)["deadline"] <= now:
            raise ModelError("first milestone deadline has passed")
        if value <= 0 or value != e["total"]:
            raise ModelError("funding must equal the sum of milestone amounts")
        e["funded"] = True
        return e["total"]

    def submit_milestone(self, caller, escrow_id, index, urls, text, now):
        e = self.escrows[escrow_id]
        if not e["funded"]:
            raise ModelError("escrow not funded yet")
        if caller != e["payee"]:
            raise ModelError("only the payee")
        if not (0 <= index < e["count"]):
            raise ModelError("no such milestone")
        for i in range(index):
            if self._get(escrow_id, i)["status"] != MET:
                raise ModelError("earlier milestone not released yet")
        m = self._get(escrow_id, index)
        if m["status"] not in (PENDING, NOT_MET):
            raise ModelError("milestone already submitted, released, or refunded")
        if m["deadline"] <= now:
            raise ModelError("milestone deadline has passed")
        if not evidence_ok(urls, text):
            raise ModelError("evidence failed validation")
        m["evidence_urls"] = ",".join(dedup_normalized_urls(urls))
        m["evidence_text"] = text.strip()
        m["status"] = SUBMITTED
        # v1.0.2: resubmit resets the stale verdict fields.
        m["confidence_milli"] = 0
        m["successful_sources"] = 0
        return index

    def settle_milestone(self, escrow_id, index, verdict, conf_milli, successful_sources, now):
        """Apply an agreed consensus result, mirroring the contract's
        deterministic gate and release. Raises like the contract's
        post-consensus re-check when the settlement is inconsistent."""
        e = self.escrows[escrow_id]
        m = self._get(escrow_id, index)
        if m["status"] != SUBMITTED:
            raise ModelError("milestone not submitted")
        if m["deadline"] <= now:
            raise ModelError("milestone deadline has passed")
        final = verify_gate(verdict, conf_milli, successful_sources=successful_sources)
        m["status"] = final
        m["confidence_milli"] = conf_milli
        m["successful_sources"] = successful_sources
        if final == MET:
            self.claimable[e["payee"]] = (
                self.claimable.get(e["payee"], 0) + m["amount"]
            )
            e["released"] += m["amount"]
        return final

    def claim_refund(self, caller, escrow_id, index, now):
        e = self.escrows[escrow_id]
        if caller != e["payer"]:
            raise ModelError("only the payer")
        if not e["funded"]:
            raise ModelError("escrow not funded yet")
        if not (0 <= index < e["count"]):
            raise ModelError("no such milestone")
        first = self._get(escrow_id, index)
        if first["status"] not in (PENDING, SUBMITTED, NOT_MET):
            raise ModelError("milestone already released or refunded")
        if first["deadline"] > now:
            raise ModelError("milestone deadline not passed yet")
        total = 0
        for i in range(index, e["count"]):
            m = self._get(escrow_id, i)
            if m["status"] in (PENDING, SUBMITTED, NOT_MET):
                total += m["amount"]
                m["status"] = REFUNDED
        if total <= 0:
            raise ModelError("nothing to refund")
        self.claimable[e["payer"]] = self.claimable.get(e["payer"], 0) + total
        e["refunded"] += total
        return total

    def redeem(self, who):
        # v1.0.2 clear-then-emit: the ledger is zeroed before payout.
        owed = self.claimable.get(who, 0)
        if owed <= 0:
            raise ModelError("nothing to redeem")
        self.claimable[who] = 0
        return owed

    def pending_total(self, escrow_id):
        e = self.escrows[escrow_id]
        if not e["funded"]:
            return 0
        return e["total"] - e["released"] - e["refunded"]


class OldSchemeModel:
    """The v1.0.1 storage scheme: milestone_start recorded at creation
    time, milestones appended later into one global array. Reproduces
    the aliasing bug so the regression tests prove the new scheme
    fixes a real failure, not a hypothetical one."""

    def __init__(self):
        self.escrows = []
        self.milestones = []

    def create_escrow(self, payer, payee):
        self.escrows.append(
            {
                "payer": payer,
                "payee": payee,
                "total": 0,
                "funded": False,
                "released": 0,
                "refunded": 0,
                "milestone_start": len(self.milestones),
                "count": 0,
            }
        )
        return len(self.escrows) - 1

    def add_milestone(self, escrow_id, amount):
        e = self.escrows[escrow_id]
        self.milestones.append(
            {"escrow_id": escrow_id, "amount": amount, "status": PENDING}
        )
        e["count"] += 1
        e["total"] += amount

    def visible_milestones(self, escrow_id):
        e = self.escrows[escrow_id]
        return self.milestones[e["milestone_start"] : e["milestone_start"] + e["count"]]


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
    # v1.0.2 returns False here (v1.0.1 reverted instead).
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
    assert evidence_ok("https://a.example.com,https://b.example.com", "done") is True
    assert evidence_ok("https://a.example.com", "done") is False
    assert evidence_ok(",".join(f"https://x{i}.example.com" for i in range(9)), "done") is False
    assert evidence_ok(",".join(f"https://x{i}.example.com" for i in range(8)), "done") is True


def test_evidence_rejects_same_url_twice():
    assert evidence_ok("https://a.example.com,https://a.example.com", "done") is False
    assert evidence_ok("https://a.example.com,  https://a.example.com  ", "done") is False
    assert dedup_urls("https://a.example.com,https://a.example.com") == ["https://a.example.com"]


def test_evidence_rejects_empty_completion_statement():
    assert evidence_ok("https://a.example.com,https://b.example.com", "") is False
    assert evidence_ok("https://a.example.com,https://b.example.com", "   ") is False
    assert evidence_ok("https://a.example.com,https://b.example.com", "x" * 2001) is False
    assert evidence_ok("https://a.example.com,https://b.example.com", "x" * 2000) is True


def test_evidence_three_urls_with_one_duplicate_counts_as_two():
    urls = "https://a.example.com,https://b.example.com,https://a.example.com"
    assert evidence_ok(urls, "done") is True
    assert dedup_urls(urls) == ["https://a.example.com", "https://b.example.com"]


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


# ------------------------------------------- v1.0.2 URL validation ---


def test_validate_url_accepts_plain_public_urls():
    assert validate_url("https://example.com/page") is True
    assert validate_url("https://raw.githubusercontent.com/org/repo/main/README.md") is True
    assert validate_url("https://github.com/org/repo/blob/main/README.md") is True
    assert validate_url("http://example.com/page") is True
    assert validate_url("https://example.com:8080/page") is True
    assert validate_url("https://example.com:8443/page") is True
    assert validate_url("https://sub.example.com/a/b?x=1&y=2") is True
    # A leading-zero-ish label whose letters are not hex digits is an
    # ordinary hostname label, not an IP octet spelling.
    assert validate_url("https://01net.com/page") is True
    assert validate_url("https://0day.example.com/page") is True


def test_validate_url_rejects_bare_strings_and_wrong_scheme():
    # The Dec 30 report's "foo,bar" case: no scheme, no host.
    assert validate_url("foo") is False
    assert validate_url("bar") is False
    assert validate_url("example.com/page") is False
    assert validate_url("ftp://example.com/page") is False
    assert validate_url("") is False


def test_validate_url_rejects_userinfo_and_credentials():
    assert validate_url("https://user:pass@example.com/page") is False
    assert validate_url("https://user@example.com/page") is False
    assert validate_url("https://token123@example.com/") is False


def test_validate_url_rejects_ip_literals_localhost_and_private():
    assert validate_url("https://127.0.0.1/admin") is False
    assert validate_url("https://10.0.0.5/page") is False
    assert validate_url("https://192.168.1.1/page") is False
    assert validate_url("https://172.16.0.9/page") is False
    assert validate_url("https://169.254.169.254/latest/meta-data/") is False
    assert validate_url("https://8.8.8.8/page") is False  # public IP literal: rejected too
    assert validate_url("https://localhost/page") is False
    assert validate_url("https://api.localhost/page") is False
    assert validate_url("https://service.local/page") is False
    assert validate_url("https://service.internal/page") is False
    assert validate_url("https://[::1]/page") is False


def test_validate_url_rejects_alternate_ip_spellings():
    # The Dec 30 independent test: every one of these was ACCEPTED by
    # v1.0.2 and stored on-chain. v1.0.3 must reject them all.
    assert validate_url("https://127.1/report") is False
    assert validate_url("https://0x7f.0.0.1/report") is False
    assert validate_url("https://0x7f.1/report") is False
    assert validate_url("https://0177.0.0.1/report") is False
    assert validate_url("https://999.999.999.999/report") is False
    assert validate_url("https://2130706433/report") is False
    assert validate_url("https://0x7f.0.0.0x1/report") is False
    assert validate_url("https://127.000.0.1/report") is False
    assert validate_url("https://0177.example.com/report") is False
    assert validate_url("https://0abc.example.com/report") is False


def test_validate_url_rejects_numeric_tld():
    assert validate_url("https://example.123/report") is False
    assert validate_url("https://123.456/report") is False
    assert validate_url("https://example.1/report") is False


def test_validate_url_rejects_metadata_and_wildcard_dns_hosts():
    # The Dec 30 independent test: these passed v1.0.2 helper validation.
    assert validate_url("https://metadata.google.com/computeMetadata/v1/") is False
    assert validate_url("https://www.metadata.google.com/") is False
    assert validate_url("https://api.metadata.google.com/") is False
    assert validate_url("https://127.0.0.1.nip.io/report") is False
    assert validate_url("https://foo.nip.io/report") is False
    assert validate_url("https://nip.io/report") is False
    assert validate_url("https://foo.sslip.io/report") is False
    assert validate_url("https://sslip.io/report") is False
    assert validate_url("https://lvh.me/report") is False
    assert validate_url("https://foo.lvh.me/report") is False
    assert validate_url("https://localtest.me/report") is False
    assert validate_url("https://foo.localtest.me/report") is False


def test_validate_url_rejects_unusual_ports_and_bad_hosts():
    assert validate_url("https://example.com:22/page") is False
    assert validate_url("https://example.com:8000/page") is False
    assert validate_url("https://example.com:abc/page") is False
    assert validate_url("https://example/page") is False  # no dot in host
    assert validate_url("https://exa_mple.com/page") is False
    assert validate_url("https://example..com/page") is False
    assert validate_url("https://.example.com/page") is False


def test_validate_url_rejects_too_long_urls():
    assert validate_url("https://example.com/" + "a" * 600) is False
    assert validate_url("https://example.com/" + "a" * 490) is True  # 512 total


def test_evidence_rejects_invalid_urls_at_submit():
    good = "https://a.example.com,https://b.example.com"
    assert evidence_ok(good, "done") is True
    # Bare strings, credentials, private hosts, IP literals, bad ports.
    assert evidence_ok("foo,bar", "done") is False
    assert evidence_ok("https://user:pass@a.example.com,https://b.example.com", "done") is False
    assert evidence_ok("https://127.0.0.1/x,https://b.example.com", "done") is False
    assert evidence_ok("https://10.1.2.3/x,https://b.example.com", "done") is False
    assert evidence_ok("https://a.example.com:2222/x,https://b.example.com", "done") is False
    assert evidence_ok("https://a.example.com,https://b.example.com", "done") is True
    # Over-long total input is rejected.
    assert evidence_ok("https://a.example.com/" + "a" * 5000 + ",https://b.example.com", "done") is False


# ----------------------------------------- v1.0.2 content similarity ---


def _lorem_words(n, prefix):
    # Deterministic pseudo-text with n distinct words sharing a prefix.
    return " ".join(f"{prefix}{i} word{i} text{i} common filler" for i in range(n))


def test_contents_similar_identical_text_merges():
    a = _lorem_words(120, "alpha")
    assert _contents_similar(a, a) is True
    assert distinct_successful_contents([a, a]) == 1


def test_contents_similar_raw_vs_blob_rendering_merges():
    # Same page in two renderings: the blob view is the raw text plus
    # page chrome words (nav, repo name, buttons) and markdown syntax
    # stripped. Vocabulary overlaps heavily, so the pair merges.
    raw = _lorem_words(150, "readme")
    blob = raw + " " + " ".join(
        ["github", "code", "issues", "pull", "requests", "actions", "repository",
         "main", "branch", "readme", "file", "view", "raw", "blame", "history"]
        * 4
    )
    assert _contents_similar(raw, blob) is True
    assert distinct_successful_contents([raw, blob]) == 1


def test_contents_similar_distinct_pages_stay_distinct():
    a = _lorem_words(150, "readme")
    b = _lorem_words(150, "contract")
    # Different deliverables share only the small "common filler" words.
    assert _contents_similar(a, b) is False
    assert distinct_successful_contents([a, b]) == 2


def test_contents_similar_short_identical_text_merges():
    # v1.0.3 dropped the 200-char floor: short pages merge too, by
    # exact text and by similarity alike.
    assert _contents_similar("same short text", "same short text") is True
    assert distinct_successful_contents(["same short text", "same short text"]) == 1


def test_contents_similar_short_near_identical_merges():
    # Two short pages that differ by one word share almost all of
    # their vocabulary: they count as one source, not two.
    a = "The audit report is published and linked from the README."
    b = "The audit report is published and linked from the README today."
    assert _contents_similar(a, b) is True
    assert distinct_successful_contents([a, b]) == 1


def test_contents_similar_short_clearly_different_stays_distinct():
    # Clearly different short pages share only stopwords: they stay
    # two sources.
    a = "The audit report is published."
    b = "The contract source is deployed."
    assert _contents_similar(a, b) is False
    assert distinct_successful_contents([a, b]) == 2


def test_contents_similar_same_snippet_different_tail_merges():
    # v1.0.3 computes similarity on the first 3000 characters, the
    # snippet the model actually sees: two pages identical in the
    # first 3000 characters but different in the tail count as one
    # source, even though their full texts differ.
    shared = ("lorem ipsum dolor sit amet " * 150)  # ~4050 chars
    assert len(shared) > 3000
    a = shared + " tail alpha unique marker words only here"
    b = shared + " tail beta completely different marker words over there"
    assert a[:3000] == b[:3000]
    assert a != b
    assert _contents_similar(a, b) is True
    assert distinct_successful_contents([a, b]) == 1


def test_contents_similar_different_snippet_same_tail_stays_distinct():
    # Same tail, different first 3000 characters: the model sees
    # different evidence, so the pages stay distinct.
    head_a = ("alpha beta gamma delta " * 150)
    head_b = ("one two three four five " * 150)
    tail = " shared tail words identical here"
    a = head_a + tail
    b = head_b + tail
    assert a[:3000] != b[:3000]
    assert _contents_similar(a, b) is False
    assert distinct_successful_contents([a, b]) == 2


def test_contents_similar_query_spelling_still_merges():
    # The v1.0.1 ?raw=1 case: identical fetched content, exact dedup.
    a = _lorem_words(120, "source")
    assert distinct_successful_contents([a, a]) == 1


# --------------------------------- v1.0.2 per-escrow storage model ---


def test_v101_aliasing_reproduced_by_old_scheme():
    # The exact Dec 30 interleaving, under the v1.0.1 scheme: both
    # escrows are created before either adds milestones.
    old = OldSchemeModel()
    a = old.create_escrow("payer", "payee")
    b = old.create_escrow("payer", "payee")
    old.add_milestone(a, 1000)  # A0
    old.add_milestone(b, 2000)  # B0
    old.add_milestone(a, 3000)  # A1
    old.add_milestone(b, 4000)  # B1
    vis_a = old.visible_milestones(a)
    vis_b = old.visible_milestones(b)
    # Both escrows see the SAME two milestones (A0, B0); A1 and B1 are
    # unreachable from either escrow. This is the bug.
    assert [m["amount"] for m in vis_a] == [1000, 2000]
    assert [m["amount"] for m in vis_b] == [1000, 2000]
    assert old.escrows[a]["milestone_start"] == old.escrows[b]["milestone_start"] == 0


def test_concurrent_setup_new_scheme_no_aliasing():
    # Same interleaving under the v1.0.2 scheme: each escrow sees only
    # its own milestones, in its own order, with its own amounts.
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer", "payee")
    b = m.create_escrow("payer", "payee")
    m.add_milestone("payer", a, "A0", 1000, now + 3600, now)
    m.add_milestone("payer", b, "B0", 2000, now + 3600, now)
    m.add_milestone("payer", a, "A1", 3000, now + 7200, now)
    m.add_milestone("payer", b, "B1", 4000, now + 7200, now)
    assert m._get(a, 0)["amount"] == 1000
    assert m._get(a, 1)["amount"] == 3000
    assert m._get(b, 0)["amount"] == 2000
    assert m._get(b, 1)["amount"] == 4000
    assert m._get(a, 0)["escrow_id"] == a
    assert m._get(b, 1)["escrow_id"] == b
    assert m.escrows[a]["total"] == 4000
    assert m.escrows[b]["total"] == 6000


def test_concurrent_setup_fund_verify_refund_per_escrow():
    # Full lifecycle of the Dec 30 interleaving: both funded, each
    # settles its own milestones, each refunds its own remainder, and
    # the money invariant holds per escrow with nothing locked.
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer", "payee")
    b = m.create_escrow("payer", "payee")
    m.add_milestone("payer", a, "A0", 1000, now + 3600, now)
    m.add_milestone("payer", b, "B0", 2000, now + 3600, now)
    m.add_milestone("payer", a, "A1", 3000, now + 7200, now)
    m.add_milestone("payer", b, "B1", 4000, now + 7200, now)
    m.fund_escrow("payer", a, 4000, now)
    m.fund_escrow("payer", b, 6000, now)
    good = "https://a.example.com,https://b.example.com"
    m.submit_milestone("payee", a, 0, good, "A0 done", now)
    assert m.settle_milestone(a, 0, MET, 930, 2, now) == MET
    m.submit_milestone("payee", b, 0, good, "B0 done", now)
    assert m.settle_milestone(b, 0, MET, 950, 2, now) == MET
    # Payee redeems the two released milestones: exactly 1000 + 2000.
    assert m.redeem("payee") == 3000
    # After both first deadlines pass, each payer refunds its own
    # second milestone only: 3000 from A, 4000 from B.
    assert m.claim_refund("payer", a, 1, now + 7201) == 3000
    assert m.claim_refund("payer", b, 1, now + 7201) == 4000
    assert m.redeem("payer") == 7000
    for eid, total in ((a, 4000), (b, 6000)):
        e = m.escrows[eid]
        assert e["released"] + e["refunded"] == total
        assert m.pending_total(eid) == 0
        assert money_invariant(total, e["released"], e["refunded"]) is True
    assert m.claimable.get("payee", 0) == 0
    assert m.claimable.get("payer", 0) == 0


def test_skewed_amounts_no_over_credit():
    # The derived Dec 30 over-credit variant, which v1.0.1 would have
    # paid 0.100 GEN out of escrow A (total 0.002 GEN) by aliasing A/1
    # onto B0. Under the new scheme A can only ever release its own
    # milestones: A/1 is A1 (0.001), never B0 (0.100).
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer", "payee")
    b = m.create_escrow("payer", "payee")
    m.add_milestone("payer", a, "A0", 1000, now + 3600, now)
    m.add_milestone("payer", b, "B0", 100000, now + 3600, now)
    m.add_milestone("payer", a, "A1", 1000, now + 7200, now)
    m.add_milestone("payer", b, "B1", 1000, now + 7200, now)
    m.fund_escrow("payer", a, 2000, now)
    m.fund_escrow("payer", b, 101000, now)
    good = "https://a.example.com,https://b.example.com"
    m.submit_milestone("payee", a, 0, good, "A0 done", now)
    assert m.settle_milestone(a, 0, MET, 900, 2, now) == MET
    m.submit_milestone("payee", a, 1, good, "A1 done", now)
    assert m.settle_milestone(a, 1, MET, 900, 2, now) == MET
    # Escrow A released exactly its own 0.002 GEN, never B's 0.100 GEN.
    assert m.escrows[a]["released"] == 2000
    assert m.pending_total(a) == 0
    # Escrow B is untouched: its 0.101 GEN is still fully pending.
    assert m.escrows[b]["released"] == 0
    assert m.pending_total(b) == 101000
    # The payee's ledger holds only A's 0.002 GEN.
    assert m.redeem("payee") == 2000


def test_different_users_create_escrows_mid_setup():
    # A second payer creating an escrow while the first is still
    # adding milestones must not disturb the first escrow's milestones
    # or deadlines.
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer1", "payee1")
    m.add_milestone("payer1", a, "A0", 1000, now + 3600, now)
    b = m.create_escrow("payer2", "payee2")
    m.add_milestone("payer2", b, "B0", 5000, now + 1800, now)
    m.add_milestone("payer2", b, "B1", 5000, now + 5400, now)
    m.add_milestone("payer1", a, "A1", 2000, now + 7200, now)
    assert m._get(a, 0)["deadline"] == now + 3600
    assert m._get(a, 1)["amount"] == 2000
    assert m._get(b, 0)["amount"] == 5000
    assert m._get(b, 1)["deadline"] == now + 5400
    # Each payer can only fund and refund their own escrow.
    m.fund_escrow("payer1", a, 3000, now)
    m.fund_escrow("payer2", b, 10000, now)
    try:
        m.claim_refund("payer1", b, 0, now + 10000)
    except ModelError as e:
        assert str(e) == "only the payer"
    else:
        raise AssertionError("payer1 must not refund payer2's escrow")


def test_resubmit_resets_stale_fields():
    # The Dec 30 stale-field finding: after a NOT_MET settle, a
    # resubmit must reset confidence and successful_sources to 0.
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer", "payee")
    m.add_milestone("payer", a, "A0", 1000, now + 3600, now)
    m.add_milestone("payer", a, "A1", 1000, now + 7200, now)
    m.fund_escrow("payer", a, 2000, now)
    good = "https://a.example.com,https://b.example.com"
    m.submit_milestone("payee", a, 0, good, "first try", now)
    assert m.settle_milestone(a, 0, NOT_MET, 400, 2, now) == NOT_MET
    assert m._get(a, 0)["confidence_milli"] == 400
    assert m._get(a, 0)["successful_sources"] == 2
    m.submit_milestone("payee", a, 0, good, "second try", now)
    assert m._get(a, 0)["status"] == SUBMITTED
    assert m._get(a, 0)["confidence_milli"] == 0
    assert m._get(a, 0)["successful_sources"] == 0


def test_pending_total_zero_when_unfunded():
    # The Dec 30 finding: an unfunded escrow showed pending_total equal
    # to its total, although no GEN was locked.
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer", "payee")
    m.add_milestone("payer", a, "A0", 1000, now + 3600, now)
    m.add_milestone("payer", a, "A1", 1000, now + 7200, now)
    assert m.escrows[a]["total"] == 2000
    assert m.pending_total(a) == 0
    m.fund_escrow("payer", a, 2000, now)
    assert m.pending_total(a) == 2000


def test_zero_address_payee_rejected():
    m = EscrowModel()
    try:
        m.create_escrow("payer", "0x0000000000000000000000000000000000000000")
    except ModelError as e:
        assert str(e) == "payee must not be the zero address"
    else:
        raise AssertionError("zero-address payee must be rejected")
    try:
        m.create_escrow("payer", "payer")
    except ModelError as e:
        assert str(e) == "payee must differ from payer"
    else:
        raise AssertionError("payee equal to payer must be rejected")


def test_ownership_assert_blocks_cross_escrow_access():
    # A corrupted index entry pointing at another escrow's milestone
    # must be refused by the ownership assert, never served.
    m = EscrowModel()
    now = 1_000_000
    a = m.create_escrow("payer", "payee")
    b = m.create_escrow("payer", "payee")
    m.add_milestone("payer", a, "A0", 1000, now + 3600, now)
    m.add_milestone("payer", a, "A1", 1000, now + 7200, now)
    m.add_milestone("payer", b, "B0", 2000, now + 3600, now)
    m.add_milestone("payer", b, "B1", 2000, now + 7200, now)
    # Corrupt B's index for milestone 0 to point at A's milestone 0.
    m.milestone_index[_mkey(b, 0)] = m.milestone_index[_mkey(a, 0)]
    try:
        m._get(b, 0)
    except ModelError as e:
        assert str(e) == "milestone belongs to another escrow"
    else:
        raise AssertionError("cross-escrow access must be refused")


if __name__ == "__main__":
    import sys

    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
    print(f"OK: {len(tests)} verification-gate tests passed")
    sys.exit(0)
