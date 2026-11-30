"""Prepare a bounded home delivery for an existing native provider grant."""
import argparse
import base64
import json
from pathlib import Path
import sys

import home
import portable

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "organization"))
from grant import issue, protected


def anchor_selection(repo, delivery):
    # The grant and the immutable owner Git store are separate trust inputs. The
    # ref contains a digest of the reviewed selection, never a private transcript.
    subject = [delivery["order"], delivery["provider"], delivery["generation"]]
    name = "refs/sobol/home-deliveries/" + portable.sha(portable.canonical(subject))
    record = portable.canonical({"format":"sobol.home-selection.v1","scope":subject,
                                 "selection":portable.sha(portable.canonical(delivery))})
    oid = repo.run("hash-object", "-w", "--stdin", data=record).decode().strip()
    try:
        repo.run("update-ref", name, oid, "0" * len(oid))
    except ValueError:
        home.need(repo.run("rev-parse", "--verify", name).decode().strip() == oid, "physical-home-selection-conflict")


def detached_owner(view, nodes, order, path):
    if not any(l.get("rel") == "external-parent" and l.get("external") for k in path for l in nodes[k]["links"]):
        return None
    key = "n." + portable.sha(portable.canonical(["detached-home",order["origin"]]))[:38]
    witness = nodes.get(key)
    if not witness or witness.get("state") == "detached-home-disabled":
        return None
    home.need(witness["kind"]=="knowledge" and witness["parent"]==order["key"] and
              witness.get("state")=="detached-home" and len(witness["links"])==1 and len(witness["refs"])==1 and
              witness["refs"][0]["kind"]=="home","invalid-detached-home-evidence")
    fact = portable.decode(witness["text"].encode("utf8"))
    link = witness["links"][0]
    home.need(fact["format"]=="sobol.detached-home.v1" and fact["orderOrigin"]==order["origin"] and
              link["rel"]=="source-owner" and link.get("external") and isinstance(link.get("source"),str),
              "invalid-detached-owner")
    encode = lambda raw: base64.urlsafe_b64encode(raw).decode().rstrip("=")
    original = "s5."+encode(bytes.fromhex(link["source"]))+"."+encode(link["to"].encode())
    home.need(fact["ownerInstance"]==original and isinstance(fact["ownerOrigin"],str),"invalid-detached-owner-identity")
    # This temporary selector view names the historical owner for C1 provenance.
    # The native branch continues to contain one order, without the external role or its duties.
    owner = {"key":key,"kind":"matryoshka","id":original,"origin":fact["ownerOrigin"],
             "refs":witness["refs"],"parent":None}
    projected = [e for e in view["entities"] if e["key"] not in (key,order["key"])]
    projected.extend([owner,{**order,"parent":key}])
    return {**view,"entities":projected},owner,fact["model"]


def prepare(view, work_order, provider, generation, model, git_repo, policy, topics):
    nodes = {e["key"]: e for e in view["entities"]}
    order = next((e for e in nodes.values() if e["kind"] == "order" and e["id"] == work_order), None)
    home.need(order is not None, "missing-native-order")
    path = []
    e = order
    while e:
        home.need(e["key"] not in path, "invalid-native-hierarchy")
        path.append(e["key"])
        e = nodes.get(e.get("parent"))
    owner = next((nodes[k] for k in path if nodes[k]["kind"] == "matryoshka"), None)
    effective = next((nodes[k]["model"] for k in path if nodes[k].get("model")), None)
    if owner is None:
        detached = detached_owner(view,nodes,order,path)
        if detached:
            view,owner,frozen_model = detached
            effective = effective or frozen_model
    effective = effective or "inert"
    home.need(owner and effective == model, "native-order-route-mismatch")
    repo = portable.Git(git_repo)
    context = home.resolve(view, owner["key"], repo, policy, topics, model=model, order_key=order["key"])
    home.need(context["location"] == "local", "physical-local-route-required")
    home.need(len(portable.canonical(context)) <= 48 * 1024, "private-launch-delivery-too-large")
    delivery = {"format":"sobol.home-delivery.v1","order":work_order,"provider":provider,"generation":generation,
                "owner":owner["key"],"context":context}
    anchor_selection(repo, delivery)
    return delivery


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("git_repo", type=Path)
    p.add_argument("route_policy", type=Path)
    p.add_argument("fresh_intent", type=Path)
    p.add_argument("branch")
    p.add_argument("model")
    p.add_argument("--topic", action="append", default=[])
    p.add_argument("--workspace-receipt", type=Path)
    p.add_argument("--server", required=True)
    p.add_argument("--token-fd", type=int, required=True)
    args = p.parse_args()
    args.database = None
    try:
        intent = portable.decode(portable.limited(protected(args.fresh_intent), 32768))
        policy = portable.decode(portable.limited(protected(args.route_policy), 32768))
        view = portable.native(args, {"op":"view","branch":args.branch}, bearer=portable.read_token(args.token_fd))
        delivery = prepare(view, intent["workOrderId"], intent["providerInstanceId"], intent["generation"],
                           args.model, args.git_repo, policy, args.topic)
        receipt = portable.decode(portable.limited(protected(args.workspace_receipt),32768)) if args.workspace_receipt else None
        result = issue(args.directory, args.model, intent, receipt, home_delivery=delivery)
        print(json.dumps(result, sort_keys=True))
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as err:
        reason = str(err) if isinstance(err,home.Hold) else "home-delivery-unavailable"
        p.exit(2, reason + "\n")


if __name__ == "__main__":
    main()
