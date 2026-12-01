"""Collect content-addressed receipts from an independently pinned review job."""
from pathlib import Path

from assess import H2_PROFILE, key_identity, object_record, read_pinned, require


def collect_review(directory, review_sha, trust_sha, subject, source, mandate, trust, spec, *, required_outcome=None):
    package = object_record(directory / "review.json", review_sha)
    require(package.get("format") == "sobol.h2-review-package.v1" and package.get("profile") == H2_PROFILE
            and package.get("subject") == subject and package.get("source") == source,
            "review source or release subject differs")
    require(package.get("trust") == {"path": "trust.json", "sha256": trust_sha}, "unexpected trust coordinate")
    authority = object_record(directory / "trust.json", trust_sha)
    signer = package["reviewer"]
    require(authority.get("format") == "sobol.release-trust/v1" and set(authority["reviewers"]) == {signer}
            and signer not in trust["reviewers"] and key_identity(directory / "reviewer.pub") == signer,
            "unexpected or repeated reviewer")
    permission = authority["reviewers"][signer]
    require(set(permission["criteria"]) == mandate and len(permission["criteria"]) == len(mandate),
            "reviewer mandate differs from its assigned scope")
    observed = set()
    for group in ("evidence", "receipts"):
        items = package[group]
        require(isinstance(items, dict) and items, "empty review package")
        for name, digest in items.items():
            require(isinstance(name, str) and Path(name).name == name and name not in (".", ".."),
                    "review file must be a local filename")
            file = directory / name
            if group == "receipts":
                receipt = object_record(file, digest)["body"]
                criterion = receipt["criterion"]
                require(receipt["signer"] == signer and receipt["subject"] == subject
                        and criterion in mandate and criterion not in observed, "unexpected reviewer receipt")
                require(required_outcome is None or receipt["outcome"] == required_outcome, "unassigned review outcome")
                observed.add(criterion)
            else:
                read_pinned(file, digest, 32 << 20)
            spec[group].append(str(file.resolve()))
    require(observed == mandate, "incomplete reviewer package")
    trust["reviewers"][signer] = permission
