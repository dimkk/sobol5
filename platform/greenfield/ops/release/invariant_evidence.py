"""Join independently signed criterion evidence to the seven Handoff dimensions for each invariant."""
import json
import re
from pathlib import Path

DIMENSIONS = ("positive", "invalid-command", "concurrency", "crash-restart", "replay-fork", "external", "targeted-mutation")
INVARIANTS = tuple(f"INV-{number:02d}" for number in range(1, 12))
REGISTRY = Path(__file__).resolve().parents[2] / "qualification/handoff2/TEST_CASE_REGISTRY.json"
REGISTRY_SHA = "a41cd2314c94d8bde6792406a649898db99858f294f75170dd2ba200404dad21"


def require(value, message):
    if not value:
        raise ValueError(message)


def at_pointer(document, pointer):
    require(isinstance(pointer,str) and pointer.startswith("/") and len(pointer) <= 1024,
            "missing invariant observation pointer")
    for part in pointer[1:].split("/"):
        require(not re.search(r"~(?![01])", part), "invalid observation pointer escape")
        key = part.replace("~1","/").replace("~0","~")
        if isinstance(document,list):
            require(re.fullmatch("0|[1-9][0-9]*",key) and len(key) <= 10 and int(key)<len(document),
                    "invalid invariant observation array index")
            document=document[int(key)]
        else:
            require(isinstance(document,dict) and key in document, "invariant observation absent")
            document=document[key]
    require(document is not None and document != "" and document != [] and document != {},
            "empty invariant observation")
    return document


def coverage(signed, read_json, read_pinned):
    frozen=json.loads(read_pinned(REGISTRY,REGISTRY_SHA))
    mappings={row["id"]:set(row["invariants"]) for row in frozen["testCases"]}
    cells={i:{d:[] for d in DIMENSIONS} for i in INVARIANTS}
    documents={}
    for criterion, signer, receipt, record in signed:
        claims=record.get("invariantEvidence",[])
        require(isinstance(claims,list), "invalid invariant evidence collection")
        for claim in claims:
            require(isinstance(claim,dict), "invalid invariant observation")
            inv=claim.get("invariant")
            dimension=claim.get("dimension")
            require(inv in INVARIANTS and dimension in DIMENSIONS and inv in mappings.get(criterion,set()),
                    "invariant outside frozen criterion scope")
            status=claim.get("outcome")
            require(status in ("observed","not_applicable") and isinstance(claim.get("check"),str)
                    and bool(claim["check"].strip()), "invariant observation has no reviewer finding")
            if status == "not_applicable":
                require(isinstance(claim.get("reason"),str) and bool(claim["reason"].strip()),
                        "not-applicable dimension requires its specific justification")
            pin=claim.get("evidence")
            require(pin in record["observations"], "invariant evidence outside signed observations")
            if pin not in documents:
                documents[pin]=read_json(pin)
            observed=at_pointer(documents[pin],claim.get("pointer"))
            if status == "not_applicable":
                require(isinstance(observed,dict) and observed.get("format")=="sobol.h2-invariant-applicability.v1"
                        and observed.get("invariant")==inv and observed.get("dimension")==dimension
                        and observed.get("reason")==claim["reason"] and isinstance(observed.get("precondition"),str)
                        and bool(observed["precondition"].strip()), "missing scoped applicability finding")
            cells[inv][dimension].append({**claim,"criterion":criterion,"reviewer":signer,"receipt":receipt})
    missing=[{"invariant":inv,"dimension":dim} for inv,row in cells.items() for dim,proof in row.items() if not proof]
    return {"format":"sobol.h2-invariant-coverage.v1","registry":REGISTRY_SHA,"required":len(INVARIANTS)*len(DIMENSIONS),
            "missing":missing,"cells":cells}
