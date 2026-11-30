"""Cross-check a prior assembled distribution whose operator default selected the protected binary."""
import json
import sys
from pathlib import Path
from installed import digest,launch


def main():
    runtime,generation=sys.argv[1:]
    output=Path("proof.json")
    kit=Path("kit").resolve()
    if digest(Path("runtime.tar.gz"))!=runtime:
        raise ValueError("downloaded runtime changed")
    binary=kit/"generation/bin/opencode"
    protected=kit/"generation/bin/opencode-fixture"
    proof={"scope":"pinned-early-runtime-stock-provider","generation":generation,"runtimeTarSha256":runtime,
           "stockSha256":digest(binary),"protectedSha256":digest(protected)}
    try:
        if proof["stockSha256"]==proof["protectedSha256"]:
            raise AssertionError("the stock and protected executables were indistinguishable")
        with launch(kit,generation,True,route_provider=False) as (_origin,_secret,_id,_mcp,_db,_stop,turn,_count,witness):
            proof["turn"]=turn()
            proof["package"]=next(iter(witness.config["providers"].values()))["package"]
        proof["disposition"]="pass"
    except Exception as exc:
        proof.update(disposition="hold",error=type(exc).__name__)
        raise
    finally:
        with output.open("x") as fp:
            json.dump(proof,fp,indent=2,sort_keys=True)
            fp.write("\n")


if __name__=="__main__":
    main()
