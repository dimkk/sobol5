"""Assemble the established 35 receipts plus one independent INT-04 receipt on its frozen subject."""
import json
from pathlib import Path
import shutil
import sys

from assemble import assemble
from assess import H2_PROFILE, assess, canonical, object_record, require, sha
from review_package import collect_review

cfg_file, previous, sign, signed_anchors, area, public = map(Path,sys.argv[1:])
cfg = json.loads(cfg_file.read_bytes())
base = previous/"dossier"
old_trust = previous/"engineering-trust.json"
prior = assess(base,cfg["priorManifest"],old_trust,cfg["priorTrust"],H2_PROFILE)
require(prior["subject"]==cfg["subject"] and prior==object_record(previous/"assessment.json",cfg["priorAssessment"])
        and len(prior["verified"])==35 and "INT-04" in prior["missing"], "previous signed dossier changed")
trust = object_record(old_trust,cfg["priorTrust"])
spec = json.loads((previous/"inputs.json").read_bytes())
for name in ("producerPublicKeys","receipts","evidence"):
    spec[name] = [str((previous/path).resolve()) for path in spec[name]]
spec["inputs"] = {k:str((previous/path).resolve()) for k,path in spec["inputs"].items()}
anchor = json.loads(signed_anchors.read_bytes())
require(anchor["subject"]==cfg["subject"],"different physical signer subject")
collect_review(sign,anchor["reviewSha256"],anchor["trustSha256"],cfg["subject"],cfg["source"],{"INT-04"},trust,spec)
area.mkdir()
(area/"inputs.json").write_bytes(canonical(spec))
assembled = assemble(area/"inputs.json",area/"dossier")
require(assembled["subject"]==cfg["subject"],"subject changed")
tfile=area/"engineering-trust.json"
tfile.write_bytes(canonical(trust))
updated = assess(area/"dossier",assembled["manifest"],tfile,sha(tfile.read_bytes()),H2_PROFILE)
require(set(updated["verified"])==set(prior["verified"])|{"INT-04"} and
        all(updated["verified"][k]==v for k,v in prior["verified"].items()), "changed previous receipt")
require(updated["verified"]["INT-04"]["outcome"]=="pass" and
        updated["verified"]["INT-04"]["receipt"]==sha((sign/"INT-04.receipt.json").read_bytes()),"INT-04 signature not accepted")
idx=json.loads((sign/"INT-04.index.json").read_bytes())
public.mkdir()
for src,name in [(area/"dossier/manifest.json","manifest.json"),(tfile,"engineering-trust.json"),
                 (sign/"INT-04.receipt.json","INT-04.receipt.json"),(sign/"review.json","physical-review.json"),
                 (sign/"trust.json","physical-trust.json")]:
    shutil.copyfile(src,public/name)
(public/"assessment.json").write_bytes(canonical(updated))
coord={"source":cfg,"reassessment":{"run":int(__import__("os").environ["GITHUB_RUN_ID"]),"subject":updated["subject"],
       "manifest":updated["manifest"],"trust":updated["trust"],"assessment":sha((public/"assessment.json").read_bytes())},
       "signedPhysicalReview":anchor,"receipt":updated["verified"]["INT-04"],"signedIndexSha256":sha((sign/"INT-04.index.json").read_bytes()),
       "counts":idx["counts"],"controlCount":len(idx["independentlyRejectedChanges"]),"retained":len(prior["verified"])}
(public/"provenance.json").write_bytes(canonical(coord))
print(json.dumps({"outcomes":{v:sum(r["outcome"]==v for r in updated["verified"].values()) for v in ("pass","fail","not_run")},
      "missing":len(updated["missing"]),"required":updated["required"],"invariantsMissing":len(updated["invariantCoverage"]["missing"]),
      "invariantsRequired":updated["invariantCoverage"]["required"],"decision":updated["decision"],"activated":updated["activated"],
      "manifest":updated["manifest"],"trust":updated["trust"],"receipt":coord["receipt"],"assertions":idx["counts"]["assertions"]},sort_keys=True))
