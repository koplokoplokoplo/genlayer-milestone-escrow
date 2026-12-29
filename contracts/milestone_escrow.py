# v1.0.1
# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
from genlayer import *
import json
from dataclasses import dataclass
"""
MilestoneEscrow - a reusable escrow primitive that pays for proven work
========================================================================

Purpose
-------
Freelance work, grants, and bounties all share one failure mode: the payer
locks funds, the payee claims the work is done, and nobody independent
checks. A plain smart contract cannot read the evidence at all, so escrow
either trusts the payee's word or waits on a human arbitrator. This
contract is a reusable escrow primitive: one deployment holds many
escrows, each split across 2-5 sequential milestones, and each milestone
releases only when validators independently agree, from the evidence
itself, that the work was actually done.

How it works
------------
1. The payer creates an escrow for a payee and adds 2-5 milestones, each
   with a description, an amount, and a deadline. Deadlines must be
   strictly increasing: milestones run in order, never in parallel.
2. The payer funds the escrow with exactly the sum of the milestone
   amounts. Funding is a separate step from creation, so the terms are
   visible on-chain before any money moves.
3. The payee submits the next pending milestone with evidence: 2-8
   distinct source URLs plus a short completion statement. The statement
   alone proves nothing: it is a claim, and the URLs are the
   corroboration.
4. Anyone calls `verify_milestone()`. Validators independently fetch
   every evidence URL and judge whether the evidence shows the milestone
   was completed as described, reporting a confidence in how strongly the
   evidence determines that answer. A deterministic gate releases the
   milestone amount only when the verdict is MET, confidence clears the
   release threshold (default 700/1000), AND at least two sources fetched
   successfully with nonempty text. Anything else settles NOT_MET and the
   funds stay locked; the payee may resubmit with better evidence until
   the deadline.
5. A released milestone is credited to a pull-payment ledger; the payee
   collects it with `redeem()`. Value is never pushed from the verify
   path.
6. If a milestone deadline passes without an approved completion, the
   payer can claim a refund of that milestone and any later unreleased
   milestones, through the same pull-payment ledger. The refund check is
   purely deterministic: deadline passed, milestone unreleased.

Why the threshold is 700 and the tolerance is 100
--------------------------------------------------
Money moves on this verdict, not just a recorded label, so the bar is
higher than a pure oracle's 600: 700 means the evidence must clearly and
specifically show the described work, not merely suggest it. The
tolerance is 100, deliberately tighter than the 250 used by sibling
contracts: when two validators agree on MET, their confidences must be
within 10 points of each other. Near the 700 line that matters most: a
validator at 640 and one at 750 disagree about whether the milestone
clears the bar at all, and a 250 tolerance would call that agreement.
With tolerance 100, a pair straddling the threshold cannot agree, so the
verification fails safely and can be retried instead of releasing on a
contested call. Dissensus is recorded on-chain, and `is_contested()`
flags releases that landed within 100 points above the line, so a
downstream consumer can hold funds that were only just approved.

HOW CONSENSUS IS USED
----------------------
`verify_milestone()`'s non-deterministic block fetches every evidence
URL - each inside its own try/except, so one dead source degrades the
evidence instead of aborting verification - counts successful fetches
deterministically (a fetch counts only if it returns without exception
AND with nonempty text, and only once per distinct fetched content,
so the same page under two spellings counts once), and asks the model to judge whether the evidence
shows the milestone completed as described, AND to report a confidence:
how strongly the evidence DETERMINES that answer (near 1.0 only when the
sources are clear, specific, and agree; low when they conflict, are
silent on the described work, or failed to load). The payee's own
completion statement is shown to the model as the claim to check, never
as evidence for itself: the prompt requires the fetched sources to
corroborate it, so a confident-sounding statement with silent sources
must score low.

If fewer than two sources fetched successfully, the model is not asked to
settle at all: the result is forced to NOT_MET at confidence 0, which
keeps the funds locked. One working page can never release money, however
confident the model is about it.

Consensus uses the COMPARATIVE principle keyed on the verdict token, the
confidence (within a 100-milli tolerance), the settlement, AND whether at
least two sources fetched successfully. The successful-fetch flag is
compared as a boolean, not an exact count, so a transient fetch
difference that still leaves at least two working sources on both sides
does not break consensus, while a validator that saw only one working
source can never agree with one that saw two: their settlements and flags
differ, so the comparison fails safely and the milestone stays SUBMITTED
for a retry instead of recording a one-page release. For NOT_MET
settlements the verdict and confidence may differ between validators,
because the recorded outcome is NOT_MET either way; for MET settlements
the verdict must match and the confidence must be within tolerance.

Once consensus lands, a plain DETERMINISTIC gate decides the release: a
MET whose `confidence_milli` clears `release_threshold_milli` AND whose
evidence had at least two successful, nonempty fetches releases the
milestone amount to the payee's pull-payment ledger; anything else - a
NOT_MET verdict, a genuine MET whose confidence is below threshold, or
fewer than two successful fetches - settles NOT_MET and releases nothing.
Measure the confidence, count the successful fetches, then decide
deterministically. The gate result is re-checked against the consensus
result before any money moves, so a mismatch reverts instead of paying.

DISSENSUS (from Penumbra's DissensusOracle)
-------------------------------------------
Disagreement is treated as a measurement, not a bug. Verification records
`confidence_milli`; `dissensus_milli = 1000 - confidence_milli` is
exposed through `status()` and `get_milestone()`. Downstream contracts
can refuse to act on a release that was close to the line, even when it
technically released.

STATE & MONEY DESIGN
--------------------
Escrows are an append-only `DynArray[Escrow]`, milestones an append-only
`DynArray[Milestone]` keyed by escrow id, so one deployment holds many
independent escrows. Each escrow tracks its payer, payee, locked total,
released total, and refunded total; the invariant
locked == released + refunded + pending is checked by the tests.
  * Sequential milestones: a milestone can only be submitted when every
    earlier milestone is MET. A milestone can never be skipped, and a
    later milestone can never be paid while an earlier one is unresolved.
  * Release exactly once: `verify_milestone()` only runs on a SUBMITTED
    milestone, and the release credit happens in the same transition that
    leaves SUBMITTED, so a milestone can never be credited twice.
  * Pull payments only: releases and refunds are credited to a
    `claimable` ledger, drained by `redeem()`. Value is never pushed from
    inside the verify or refund paths.
  * Never over-credits: a release credits exactly the milestone amount;
    a refund credits exactly the sum of the refunded milestones. The
    ledger can only under-credit, never exceed the locked total.
  * Deterministic refunds: `claim_refund()` needs no consensus. It
    checks the deadline against the validator wall clock (the same
    `_now()` helper the deadline checks already use) and refunds the
    named milestone plus every later unreleased one, so a stalled escrow
    cannot strand the payer's funds behind an unfinishable milestone.
  * Checked inputs: escrow creation validates the payee, milestone
    count (2-5), positive amounts, non-empty descriptions, and strictly
    increasing future deadlines. Funding requires exactly the locked
    total. Submission validates the caller (payee only), the order, the
    deadline, 2-8 DISTINCT evidence URLs (URLs are normalized before
    the minimum is enforced, and successful fetches are counted by
    distinct content at verification, so the same page under different
    spellings can never satisfy the two-source minimum), and a
    non-empty completion statement. No milestone can be verified twice,
    refunded twice, or released after its refund. A milestone submitted
    before its deadline cannot be verified after it.

The non-deterministic block never touches `self` or storage; money and
control flow stay deterministic; outputs are canonicalized before
comparison. Floats are fine *inside* a nondet block, but state and
comparisons stay integer (milli-units) to avoid any drift.

Address parameters arrive as hex strings: in this toolchain an
Address-typed method parameter decodes to a form the storage encoder
rejects, so `create_escrow()` takes the payee as a string and converts
it with `Address()` inside the contract (proven live on Studionet, Dec
29 2026: storing the parameter directly reverted with exit_code 1,
storing the converted address worked).
"""


# -- helpers -----------------------------------------------------------------
try:
    _UserError = gl.vm.UserError
except Exception:
    _UserError = Exception


def require(condition: bool, message: str) -> None:
    if not condition:
        raise _UserError(message)


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def parse_json_response(text: str) -> dict:
    # Ask the model for JSON as plain text and parse it ourselves, tolerating
    # markdown code fences. (response_format="json" is unreliable combined
    # with prompt_comparative on this runner.)
    t = text.strip()
    if t.startswith("```"):
        t = t.strip("`")
        if t[:4].lower() == "json":
            t = t[4:]
        t = t.strip()
    start, end = t.find("{"), t.rfind("}")
    if start != -1 and end != -1:
        t = t[start : end + 1]
    return json.loads(t)


_TRACKING_PARAMS = (
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
)


def normalize_url(u: str) -> str:
    # Canonical form used ONLY for dedup at registration: two spellings of
    # the same page must not count as two independent sources. Normalizes
    # scheme and host case, drops a leading www., drops the fragment
    # (never sent to the server), drops a trailing slash on a non-root
    # path, drops default ports, and drops tracking query parameters
    # (utm_*, fbclid, gclid), sorting the remaining query parameters.
    # Other query parameters are kept, so ?id=1 and ?id=2 stay distinct
    # here; if they still fetch identical content, the verify-time
    # content dedup below counts them as one source anyway.
    # Plain string operations only: no extra imports, so this runs in
    # GenVM exactly as it runs in the offline mirror tests.
    t = (u or "").strip()
    if not t:
        return t
    # Fragment: everything from the first '#'.
    h = t.find("#")
    if h != -1:
        t = t[:h]
    scheme = ""
    rest = t
    s = t.find("://")
    if s != -1:
        scheme = t[:s].lower()
        rest = t[s + 3 :]
    # Split host[:port] from path+query.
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
    # Split path from query.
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


def dedup_normalized_urls(urls: str) -> list:
    # Trim, normalize, drop empties, keep first-seen order, drop
    # duplicates by normalized form. The stored evidence URLs are the
    # normalized forms, so every validator fetches the same canonical URL.
    out = []
    seen = set()
    for u in (urls or "").split(","):
        t = normalize_url(u)
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out
# ------------------------------------------------------------------------------


MET = "MET"
NOT_MET = "NOT_MET"
PENDING = "PENDING"
SUBMITTED = "SUBMITTED"
REFUNDED = "REFUNDED"

# A scale factor keeps confidences exact on-chain.
_MILLI = 1000

MAX_MILESTONES = 5
MIN_MILESTONES = 2
MAX_DESCRIPTION_CHARS = 500
MAX_EVIDENCE_TEXT_CHARS = 2000


@allow_storage
@dataclass
class Escrow:
    payer: Address
    payee: Address
    total: u256  # sum of milestone amounts; the locked total
    funded: bool
    released_total: u256
    refunded_total: u256
    milestone_start: u256  # index of the first milestone in milestones
    milestone_count: u256


@allow_storage
@dataclass
class Milestone:
    escrow_id: u256
    description: str
    amount: u256
    deadline: u256  # Unix timestamp; no submission at or after this time
    evidence_urls: str  # comma-separated; identical on every validator
    evidence_text: str  # payee's completion statement (a claim, not proof)
    status: str  # PENDING / SUBMITTED / MET / NOT_MET / REFUNDED
    confidence_milli: u256
    successful_sources: u256  # fetches that returned nonempty text


@gl.evm.contract_interface
class _NativeRecipient:
    class View:
        pass

    class Write:
        pass


def send_native(recipient: Address, amount: int) -> None:
    _NativeRecipient(recipient).emit_transfer(value=u256(amount))


class MilestoneEscrow(gl.Contract):
    escrows: DynArray[Escrow]
    milestones: DynArray[Milestone]
    claimable: TreeMap[Address, u256]
    release_threshold_milli: u256  # confidence below this -> NOT_MET
    tolerance_milli: u256  # allowed gap between validators on confidence

    def __init__(
        self,
        release_threshold_milli: int = 700,
        tolerance_milli: int = 100,
    ):
        require(
            0 < release_threshold_milli <= 1000, "release_threshold out of range"
        )
        require(0 < tolerance_milli <= 500, "tolerance out of range")
        self.release_threshold_milli = u256(release_threshold_milli)
        self.tolerance_milli = u256(tolerance_milli)

    # -- escrow setup --------------------------------------------------------
    @gl.public.write
    def create_escrow(self, payee: str) -> int:
        # The payee arrives as a hex string and is converted with
        # Address() inside the contract: in this toolchain an
        # Address-typed method parameter decodes to a form the storage
        # encoder rejects, so storing it directly reverts, while an
        # Address built from the same hex string stores correctly
        # (proven live on Studionet, Dec 29 2026).
        p = (payee if isinstance(payee, str) else "").strip()
        require(
            len(p) == 42 and p.startswith("0x"), "payee must be a 0x address"
        )
        payee_addr = Address(p)
        payer = gl.message.sender_address
        require(payee_addr != payer, "payee must differ from payer")
        self.escrows.append(
            Escrow(
                payer=payer,
                payee=payee_addr,
                total=u256(0),
                funded=False,
                released_total=u256(0),
                refunded_total=u256(0),
                milestone_start=u256(len(self.milestones)),
                milestone_count=u256(0),
            )
        )
        return len(self.escrows) - 1

    @gl.public.write
    def add_milestone(
        self, escrow_id: int, description: str, amount: int, deadline: int
    ) -> int:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(gl.message.sender_address == escrow.payer, "only the payer")
        require(not escrow.funded, "escrow already funded")
        require(
            int(escrow.milestone_count) < MAX_MILESTONES,
            "at most 5 milestones per escrow",
        )
        desc = (description if isinstance(description, str) else "").strip()
        require(len(desc) > 0, "empty milestone description")
        require(
            len(desc) <= MAX_DESCRIPTION_CHARS, "milestone description too long"
        )
        require(amount > 0, "milestone amount must be positive")
        require(deadline > _now(), "milestone deadline must be in the future")
        if int(escrow.milestone_count) > 0:
            prev = self.milestones[
                int(escrow.milestone_start) + int(escrow.milestone_count) - 1
            ]
            require(
                deadline > int(prev.deadline),
                "milestone deadlines must be strictly increasing",
            )
        self.milestones.append(
            Milestone(
                escrow_id=u256(escrow_id),
                description=desc,
                amount=u256(amount),
                deadline=u256(deadline),
                evidence_urls="",
                evidence_text="",
                status=PENDING,
                confidence_milli=u256(0),
                successful_sources=u256(0),
            )
        )
        self.escrows[escrow_id].milestone_count = u256(
            int(escrow.milestone_count) + 1
        )
        self.escrows[escrow_id].total = u256(int(escrow.total) + amount)
        return int(escrow.milestone_count)

    @gl.public.write.payable
    def fund_escrow(self, escrow_id: int) -> int:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(gl.message.sender_address == escrow.payer, "only the payer")
        require(not escrow.funded, "escrow already funded")
        require(
            int(escrow.milestone_count) >= MIN_MILESTONES,
            "need at least 2 milestones before funding",
        )
        # Do not lock money into an escrow whose first deadline already
        # passed while the terms were being set: it could never be
        # submitted, only refunded.
        first_deadline = int(
            self.milestones[int(escrow.milestone_start)].deadline
        )
        require(first_deadline > _now(), "first milestone deadline has passed")
        funded_value = int(gl.message.value)
        require(funded_value > 0, "funding required")
        require(
            funded_value == int(escrow.total),
            "funding must equal the sum of milestone amounts",
        )
        self.escrows[escrow_id].funded = True
        return int(escrow.total)

    # -- milestone submission --------------------------------------------------
    @gl.public.write
    def submit_milestone(
        self, escrow_id: int, milestone_index: int, evidence_urls: str, evidence_text: str
    ) -> int:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(escrow.funded, "escrow not funded yet")
        require(gl.message.sender_address == escrow.payee, "only the payee")
        require(
            0 <= milestone_index < int(escrow.milestone_count),
            "no such milestone",
        )
        # Sequential order: every earlier milestone must already be MET.
        for i in range(milestone_index):
            earlier = self.milestones[int(escrow.milestone_start) + i]
            require(earlier.status == MET, "earlier milestone not released yet")
        m = self.milestones[int(escrow.milestone_start) + milestone_index]
        require(
            m.status in (PENDING, NOT_MET),
            "milestone already submitted, released, or refunded",
        )
        require(int(m.deadline) > _now(), "milestone deadline has passed")
        # Deduplicate NORMALIZED URLs before enforcing the minimum,
        # preserving first-seen order, so the same page registered twice
        # under different spellings cannot satisfy the two-source
        # minimum: one page can never release money alone. Normalization
        # (scheme/host case, www., fragment, trailing slash, default
        # port, tracking parameters) plus the verify-time content dedup
        # below catch spellings that differ only in case, a trailing
        # slash, a query string, or a fragment.
        url_list = dedup_normalized_urls(evidence_urls)
        require(
            2 <= len(url_list) <= 8,
            "need 2 to 8 distinct comma-separated evidence urls",
        )
        text = (evidence_text if isinstance(evidence_text, str) else "").strip()
        require(len(text) > 0, "empty completion statement")
        require(
            len(text) <= MAX_EVIDENCE_TEXT_CHARS, "completion statement too long"
        )
        idx = int(escrow.milestone_start) + milestone_index
        self.milestones[idx].evidence_urls = ",".join(url_list)
        self.milestones[idx].evidence_text = text
        self.milestones[idx].status = SUBMITTED
        return milestone_index

    # -- milestone verification ------------------------------------------------
    @gl.public.write
    def verify_milestone(self, escrow_id: int, milestone_index: int) -> str:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(
            0 <= milestone_index < int(escrow.milestone_count),
            "no such milestone",
        )
        idx = int(escrow.milestone_start) + milestone_index
        stored = self.milestones[idx]
        require(stored.status == SUBMITTED, "milestone not submitted")
        # A milestone submitted before its deadline cannot settle after
        # it: once the deadline has passed the payer's refund is the only
        # way the money moves, so a verify racing a refund cannot release
        # money the payer was already entitled to reclaim. The check runs
        # at execution time, so verify well before the deadline; a verify
        # whose consensus runs past the deadline reverts and the payee
        # may not resubmit, but the funds are refundable, never stranded.
        require(int(stored.deadline) > _now(), "milestone deadline has passed")

        # Pull everything the nondet block needs into locals; it may not
        # touch self/storage.
        description = stored.description
        evidence_text = stored.evidence_text
        url_list = [u for u in stored.evidence_urls.split(",") if u]
        total_sources = len(url_list)
        tol = int(self.tolerance_milli)
        threshold = int(self.release_threshold_milli)
        amount = int(stored.amount)

        def judge() -> str:
            source_parts = []
            successful_sources = 0
            # Content dedup: two fetches that return identical text are
            # the same page under different spellings, not two independent
            # sources. successful_sources counts DISTINCT nonempty
            # contents, so a page registered twice via a trailing slash,
            # a query string, a fragment, http vs https, or www vs bare
            # can never satisfy the two-source minimum on its own. This
            # is refusal-biased: two genuinely different pages that
            # happen to render identical text are also counted once, and
            # the payee can resubmit with better evidence.
            seen_contents = set()
            for i, u in enumerate(url_list):
                # A fetch counts as successful ONLY if it returns without
                # exception AND with nonempty text. An exception, an empty
                # page, or whitespace-only text all count as unsuccessful:
                # they must never be treated as evidence for a release.
                try:
                    content = gl.nondet.web.render(u, mode="text")
                    if content and content.strip():
                        key = content.strip()
                        if key not in seen_contents:
                            seen_contents.add(key)
                            successful_sources += 1
                        snippet = content[:3000]
                    else:
                        snippet = "[EMPTY PAGE]"
                except Exception as e:
                    snippet = f"[FETCH FAILED: {e}]"[:200]
                source_parts.append(f"SOURCE {i + 1} ({u}):\n---\n{snippet}\n---")
            sources_block = "\n\n".join(source_parts)
            has_two_sources = successful_sources >= 2

            # Fewer than two successful fetches: do not ask the model to
            # settle at all. Force NOT_MET at confidence 0, which keeps
            # the funds locked. This branch is fully deterministic given
            # the fetch outcomes, so every validator that saw the same
            # shortfall returns the identical result.
            if not has_two_sources:
                return canonical(
                    {
                        "verdict": "NOT_MET",
                        "confidence_milli": 0,
                        "settlement": NOT_MET,
                        "successful_sources": successful_sources,
                        "has_two_sources": False,
                    }
                )

            prompt = f"""You are verifying whether a paid milestone was completed, from evidence.

MILESTONE (what the payee was paid to do): {description}

PAYEE'S COMPLETION STATEMENT (this is the payee's own claim, NOT evidence
for itself - it proves nothing unless the fetched sources below corroborate
it): {evidence_text}

There are {total_sources} registered sources, of which
{successful_sources} fetched successfully with nonempty text. A source
that failed to fetch or is empty determines NOTHING and must lower your
confidence, not be ignored.

{sources_block}

Decide whether the fetched sources show the milestone was completed as
described, and how strongly they DETERMINE that answer. The payee's
statement alone is never enough: only what the fetched sources
independently show counts. If the sources conflict with each other, are
silent on the described work, describe something else, or are too weak to
decide it, say so with a LOW confidence and verdict "NOT_MET" -- do not
guess MET to seem decisive. A milestone that is only partly done, or done
differently from its description, is NOT_MET.

Return ONLY strict JSON, no prose, no markdown:
{{
  "verdict": "MET" | "NOT_MET",
  "confidence": <float 0..1 = how strongly the sources determine the verdict>
}}"""
            raw = gl.nondet.exec_prompt(prompt)
            data = parse_json_response(raw)
            out = str(data["verdict"]).strip().upper()
            if out != MET:
                out = NOT_MET
            conf = float(data["confidence"])
            conf = max(0.0, min(1.0, conf))
            confidence_milli = int(round(conf * _MILLI))
            settlement = (
                MET
                if out == MET and confidence_milli >= threshold
                else NOT_MET
            )
            return canonical(
                {
                    "verdict": out,
                    "confidence_milli": confidence_milli,
                    "settlement": settlement,
                    "successful_sources": successful_sources,
                    "has_two_sources": True,
                }
            )

        principle = (
            "Both results verify the same milestone from the same fixed set "
            "of evidence sources and the same payee statement. They are "
            "EQUIVALENT if and only if: (1) the 'settlement' fields are "
            "identical, (2) the 'has_two_sources' fields are identical, "
            "and (3) when the settlement is MET, the 'verdict' fields are "
            "the identical token (MET) and the 'confidence_milli' values "
            f"differ by at most {tol}. When the settlement is NOT_MET, the "
            "verdict and confidence may differ, because the recorded "
            "outcome is NOT_MET either way. If the settlements differ, or "
            "the has_two_sources values differ, they are NOT equivalent: "
            "in particular, a result that released MET from one working "
            "source can never agree with a result that refused for lack "
            "of a second working source."
        )
        agreed = gl.eq_principle.prompt_comparative(judge, principle)
        parsed = json.loads(agreed)
        judged = str(parsed["verdict"]).strip().upper()
        conf_milli = int(parsed["confidence_milli"])
        final = str(parsed["settlement"]).strip().upper()
        successful_sources = int(parsed["successful_sources"])
        has_two_sources = bool(parsed["has_two_sources"])
        require(final in (MET, NOT_MET), "invalid settlement")
        require(
            has_two_sources == (successful_sources >= 2),
            "successful-source flag does not match count",
        )
        expected_final = (
            MET
            if judged == MET and conf_milli >= threshold and has_two_sources
            else NOT_MET
        )
        require(final == expected_final, "settlement does not match consensus result")

        self.milestones[idx].status = final
        self.milestones[idx].confidence_milli = u256(conf_milli)
        self.milestones[idx].successful_sources = u256(successful_sources)
        if final == MET:
            # Release exactly the milestone amount to the payee's
            # pull-payment ledger, in the same transition that leaves
            # SUBMITTED, so a milestone can never be credited twice.
            payee = escrow.payee
            self.claimable[payee] = u256(
                int(self.claimable.get(payee, u256(0))) + amount
            )
            self.escrows[escrow_id].released_total = u256(
                int(escrow.released_total) + amount
            )
        return final

    # -- deterministic refunds -------------------------------------------------
    @gl.public.write
    def claim_refund(self, escrow_id: int, milestone_index: int) -> int:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(gl.message.sender_address == escrow.payer, "only the payer")
        require(escrow.funded, "escrow not funded yet")
        require(
            0 <= milestone_index < int(escrow.milestone_count),
            "no such milestone",
        )
        idx = int(escrow.milestone_start) + milestone_index
        first = self.milestones[idx]
        require(
            first.status in (PENDING, SUBMITTED, NOT_MET),
            "milestone already released or refunded",
        )
        # Purely deterministic: the deadline has passed, the milestone is
        # unreleased. No consensus is needed to return the payer's money.
        require(int(first.deadline) <= _now(), "milestone deadline not passed yet")
        refund_total = 0
        for i in range(milestone_index, int(escrow.milestone_count)):
            m = self.milestones[int(escrow.milestone_start) + i]
            if m.status in (PENDING, SUBMITTED, NOT_MET):
                refund_total += int(m.amount)
                self.milestones[int(escrow.milestone_start) + i].status = REFUNDED
        require(refund_total > 0, "nothing to refund")
        payer = escrow.payer
        self.claimable[payer] = u256(
            int(self.claimable.get(payer, u256(0))) + refund_total
        )
        self.escrows[escrow_id].refunded_total = u256(
            int(escrow.refunded_total) + refund_total
        )
        return refund_total

    # -- disbursement (pull pattern) -----------------------------------------
    @gl.public.write
    def redeem(self) -> int:
        who = gl.message.sender_address
        owed = int(self.claimable.get(who, u256(0)))
        require(owed > 0, "nothing to redeem")
        send_native(who, owed)
        self.claimable[who] = u256(0)
        # Native GEN transfer is emitted before the ledger is cleared.
        return owed

    # -- reads ---------------------------------------------------------------
    @gl.public.view
    def count(self) -> int:
        return len(self.escrows)

    @gl.public.view
    def milestone_count(self) -> int:
        return len(self.milestones)

    @gl.public.view
    def get_escrow(self, escrow_id: int) -> str:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        e = self.escrows[escrow_id]
        return canonical(
            {
                "payer": e.payer.as_hex,
                "payee": e.payee.as_hex,
                "total": int(e.total),
                "funded": e.funded,
                "released_total": int(e.released_total),
                "refunded_total": int(e.refunded_total),
                "milestone_start": int(e.milestone_start),
                "milestone_count": int(e.milestone_count),
            }
        )

    @gl.public.view
    def get_milestone(self, escrow_id: int, milestone_index: int) -> str:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(
            0 <= milestone_index < int(escrow.milestone_count),
            "no such milestone",
        )
        m = self.milestones[int(escrow.milestone_start) + milestone_index]
        return canonical(
            {
                "escrow_id": int(m.escrow_id),
                "description": m.description,
                "amount": int(m.amount),
                "deadline": int(m.deadline),
                "evidence_urls": m.evidence_urls,
                "evidence_text": m.evidence_text,
                "status": m.status,
                "confidence_milli": int(m.confidence_milli),
                "dissensus_milli": 1000 - int(m.confidence_milli),
                "successful_sources": int(m.successful_sources),
            }
        )

    @gl.public.view
    def next_pending(self, escrow_id: int) -> int:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        for i in range(int(escrow.milestone_count)):
            m = self.milestones[int(escrow.milestone_start) + i]
            if m.status in (PENDING, SUBMITTED, NOT_MET):
                return i
        return -1

    @gl.public.view
    def is_milestone_met(self, escrow_id: int, milestone_index: int) -> bool:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(
            0 <= milestone_index < int(escrow.milestone_count),
            "no such milestone",
        )
        m = self.milestones[int(escrow.milestone_start) + milestone_index]
        return m.status == MET

    @gl.public.view
    def is_contested(self, escrow_id: int, milestone_index: int) -> bool:
        # Contested = settled, but confidence was within 100 points above
        # the release line. Downstream contracts can refuse to act on
        # such a release.
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        escrow = self.escrows[escrow_id]
        require(
            0 <= milestone_index < int(escrow.milestone_count),
            "no such milestone",
        )
        m = self.milestones[int(escrow.milestone_start) + milestone_index]
        require(m.status == MET, "milestone not released")
        return int(m.confidence_milli) < int(self.release_threshold_milli) + 100

    @gl.public.view
    def claimable_of(self, who: str) -> int:
        # Same Address(str) conversion as create_escrow: the address
        # arrives as a hex string.
        addr = Address((who if isinstance(who, str) else "").strip())
        return int(self.claimable.get(addr, u256(0)))

    @gl.public.view
    def escrow_status(self, escrow_id: int) -> str:
        require(0 <= escrow_id < len(self.escrows), "no such escrow")
        e = self.escrows[escrow_id]
        pending = (
            int(e.total) - int(e.released_total) - int(e.refunded_total)
        )
        return canonical(
            {
                "payer": e.payer.as_hex,
                "payee": e.payee.as_hex,
                "total": int(e.total),
                "funded": e.funded,
                "released_total": int(e.released_total),
                "refunded_total": int(e.refunded_total),
                "pending_total": pending,
                "milestone_count": int(e.milestone_count),
                "next_pending": self.next_pending(escrow_id),
            }
        )


def _now() -> int:
    from datetime import datetime, timezone

    return int(datetime.now(timezone.utc).timestamp())
