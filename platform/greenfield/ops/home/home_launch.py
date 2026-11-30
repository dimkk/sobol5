"""Prepare a bounded home delivery for an existing native provider grant."""
import argparse
import json
from pathlib import Path
import sys

import home
import portable

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "organization"))
from grant import issue, protected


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
    effective = next((nodes[k]["model"] for k in path if nodes[k].get("model")), None) or "inert"
    home.need(owner and effective == model, "native-order-route-mismatch")
    context = home.resolve(view, owner["key"], portable.Git(git_repo), policy, topics, model=model, order_key=order["key"])
    home.need(context["location"] == "local", "physical-local-route-required")
    home.need(len(portable.canonical(context)) <= 48 * 1024, "private-launch-delivery-too-large")
    return {"format":"sobol.home-delivery.v1","order":work_order,"provider":provider,"generation":generation,
            "owner":owner["key"],"context":context}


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
