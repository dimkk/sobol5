"""Exercise the released prior kit, candidate, interrupted transfer and explicit snapshot rollback."""
import argparse
import json
from pathlib import Path
import tempfile
import urllib.request
import urllib.error

from application_upgrade import services
from product_upgrade import change, native_state, recover_locked, restore_snapshot
from recovery import canonical, digest, require
import runtime_switch as selector


def prove(prior, a, candidate, b, root):
    selector.init(root)
    current=selector.select(root,prior,a,0)
    state=root/"state"
    provider=root/"current/generation/bin/opencode"
    branch="installed-product-upgrade"
    def fact(key):
        return {"key":key,"kind":"decision","state":"recorded","parent":None,"links":[],"refs":[]}
    def phase(generation,record,keys,add,previous_token=None):
        private={}
        with services(generation,state,provider,selection=(root,record["epoch"],record["anchor"]),access=private) as (org,physical):
            try:
                selector.select(root,generation,record["anchor"],record["epoch"])
            except BlockingIOError:
                pass
            else:
                raise ValueError("running installed generation did not hold the selector fence")
            if not keys:
                org({"op":"init","branch":branch})
            view=org({"op":"replay","branch":branch})
            require(sorted(e["key"] for e in view["entities"])==sorted(keys),"wrong restored acknowledged facts")
            if previous_token:
                request=urllib.request.Request(private["origin"]+"/api/sobol/v1/organization",data=canonical({
                    "op":"put","branch":branch,"entity":fact("stale-write"),"expected":view["at"],"request":"stale-epoch"}),
                    headers={"Content-Type":"application/json","Authorization":"Bearer "+previous_token})
                try:
                    urllib.request.urlopen(request,timeout=4).close()
                except urllib.error.HTTPError as error:
                    require(error.code in (401,403),"stale write was refused for an unrelated reason")
                else:
                    raise ValueError("previous-epoch bearer obtained native write authority")
            ack=org({"op":"put","branch":branch,"entity":fact(add),"expected":view["at"],"request":add})
            observed=org({"op":"view","branch":branch})
            require(sorted(e["key"] for e in observed["entities"])==sorted([*keys,add]),"native write acknowledgement changed")
            return {**physical,"epoch":record["epoch"],"generation":record["anchor"],"acceptedFacts":[*keys,add],
                    "acknowledgedDigest":ack["digest"],"staleCredentialRejected":bool(previous_token)},private["token"]
    first, token_a=phase(prior,current,[],"decision-a")
    class Interruption(Exception):
        pass
    def interrupt(stage):
        if stage=="exchanged":
            raise Interruption()
    try:
        change(root,candidate,b,1,a,fault=interrupt)
    except Interruption:
        pass
    else:
        raise ValueError("missing post-exchange interruption")
    try:
        selector.status(root)
    except ValueError:
        pass
    else:
        raise ValueError("interrupted product migration exposed a selectable epoch")
    tamper=state/"workspace"/"changed-after-preparation"
    tamper.write_text("unexpected contents",encoding="utf-8")
    try:
        with selector.fence(root):
            recover_locked(root)
    except ValueError as error:
        require("prepared native state changed" in str(error),"unexpected integrity failure")
    else:
        raise ValueError("changed prepared workspace became active")
    tamper.unlink()
    with selector.fence(root):
        active=recover_locked(root)
    second, token_b=phase(candidate,active,["decision-a"],"decision-b",token_a)
    try:
        selector.select(root,prior,a,1)
    except ValueError:
        pass
    else:
        raise ValueError("stale epoch reactivated the old generation")
    undo=change(root,prior,a,2,b,active["productTransition"]["fromSnapshot"])
    last,_=phase(prior,undo,["decision-a"],"decision-after-rollback",token_b)
    b_snapshot=undo["productTransition"]["fromSnapshot"]
    with tempfile.TemporaryDirectory() as tmp:
        archived=Path(tmp)/"verified"
        manifest=restore_snapshot(root,b_snapshot,archived)
        require(native_state(archived)["organizationEventsSha256"]==manifest["native"]["organizationEventsSha256"],
                "retained candidate facts changed on rollback")
    return {"format":"sobol.installed-application-upgrade.v1","verdict":"pass","steps":[first,second,last],
            "atomicInterruptedCutoverRecovered":True,"changedPreparedStateRejected":True,"preupgradeSnapshot":active["productTransition"]["fromSnapshot"],
            "retiredCandidateSnapshot":b_snapshot,"candidateMigration":active["productTransition"]["migration"],
            "sourceImport":"released-kit","activeEpoch":selector.status(root)["epoch"]}


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ("prior","candidate"):
        parser.add_argument(name,type=Path)
        parser.add_argument(name+"_generation")
    parser.add_argument("--receipt",type=Path,required=True)
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="sobol-product-cutover-") as tmp:
        result=prove(args.prior.resolve(strict=True),args.prior_generation,args.candidate.resolve(strict=True),
                     args.candidate_generation,Path(tmp)/"install")
    args.receipt.write_bytes(canonical(result))
    print("Verified installed A -> B -> A through epoch",result["activeEpoch"],"receipt",digest(args.receipt))
