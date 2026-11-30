#!/usr/bin/env python3
"""Run public-protocol probes against the owner kit on a clean receiving host."""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import os
import re
import secrets
import signal
import sqlite3
import traceback
import subprocess
import sys
import tempfile
import urllib.request

from native_mcp import Mcp
from office_mcp_scenario import public_http_failure


def routed_reply(routes, request, ordinal, observations=None):
    offered = sorted({entry.get("function", {}).get("name", "") for entry in request.get("tools", [])
                      if isinstance(entry, dict) and entry.get("function", {}).get("name")})
    trace = {"ordinal": ordinal, "activeRouteIds": sorted(routes), "offeredTools": offered,
             "managedCapsuleIds": [], "legacyCapsuleIds": [], "textRouteMatches": []}
    if observations is not None:
        observations.append(trace)
    def invoke(order, route, decision):
        trace.update(decision=decision, selectedRouteId=order)
        try:
            result = route(request, ordinal)
        except Exception as error:
            message = str(error)
            trace.update(routeExceptionType=type(error).__name__, routeExceptionMessage=message[:400],
                         routeExceptionSha256=hashlib.sha256(message.encode()).hexdigest())
            raise
        trace["routeResultType"] = type(result).__name__
        return result
    # Office tool results often contain other active order IDs. Only the original
    # T3 user capsule identifies the producer of the current physical request.
    for message in reversed(request.get("messages", [])):
        if message.get("role") != "user":
            continue
        content = message.get("content")
        texts = [content] if isinstance(content, str) else [
            part.get("text", "") for part in content or [] if isinstance(part, dict) and part.get("type") == "text"]
        for text in texts:
            prefix = "[Sobol managed work plan] "
            cursor = 0
            while (marker := text.find(prefix, cursor)) >= 0:
                cursor = marker + len(prefix)
                try:
                    envelope, _ = json.JSONDecoder().raw_decode(text[cursor:])
                except ValueError:
                    continue
                if not {"workOrderId", "workspaceTree", "criteria", "resultDelivery"} <= envelope.keys():
                    continue
                trace["managedCapsuleIds"].append(envelope["workOrderId"])
                route = routes.get(envelope["workOrderId"])
                if route:
                    return invoke(envelope["workOrderId"], route, "managed-capsule")
            # Advisor/coordinator capsules from the same stock runtime predate the
            # explicit prefix but still begin their private envelope at the plan key.
            for marker in re.finditer(r'\\{\\s*"plan"\\s*:', text):
                try:
                    envelope, _ = json.JSONDecoder().raw_decode(text[marker.start():])
                except ValueError:
                    continue
                if not {"workOrderId", "workspaceTree", "criteria", "resultDelivery"} <= envelope.keys():
                    continue
                trace["legacyCapsuleIds"].append(envelope["workOrderId"])
                route = routes.get(envelope["workOrderId"])
                if route:
                    return invoke(envelope["workOrderId"], route, "legacy-capsule")
            matches = [(order, route) for order, route in routes.items() if order in text]
            trace["textRouteMatches"].extend(order for order, _ in matches)
            if len(matches) > 1:
                raise AssertionError("one native user capsule names multiple active work orders")
            if matches:
                return invoke(matches[0][0], matches[0][1], "literal-order")
    # The deterministic receiver already rejected any request without its unique
    # seeded prompt. With one active native order, that prompt is the final bound
    # routing identity even when stock T3 emits only the public plan-state capsule.
    if len(routes) == 1:
        order, route = next(iter(routes.items()))
        return invoke(order, route, "sole-seeded-route")
    trace["decision"] = "unrouted-no-route" if not routes else "unrouted-multiple-routes"
    return None


def digest(path):
    with path.open("rb") as source:
        h = hashlib.sha256()
        while chunk := source.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


@contextlib.contextmanager
def launch(kit, generation, exercise_provider, *, route_provider=True, alternate_model=None, fresh=None, separate_instances=False, provider_seed="4387"):
    operators = kit / "platform/greenfield/ops/recovery"
    runtime = kit / "generation"
    subprocess.run([sys.executable, "-I", operators / "verify_toolkit.py", runtime,
                    "--expect", generation], check=True, stdout=sys.stderr)
    subprocess.run([sys.executable, "-B", operators / "runtime_generation.py", "check", runtime,
                    "--expect", generation], check=True, stdout=sys.stderr)
    # Only the delivered operators locate and launch the installed binaries.
    sys.path.insert(0, str(operators))
    import runtime_health as runner
    with tempfile.TemporaryDirectory(prefix="h2-receiver-") as temporary, contextlib.ExitStack() as stack:
        state = Path(temporary)
        database = state / "t3/userdata/statev2.sqlite"
        if fresh is not None and (any(state.iterdir()) or database.exists()):
            raise ValueError("repair installation already contains state")
        if (runtime / "bin/opencode-fixture").is_file():
            home, project, env = runner.config(runtime, state, opencode=runtime / "bin/opencode", engineering=False)
        else:
            home, project, env = runner.config(runtime, state)
        witness = None
        count_requests = lambda: 0
        if exercise_provider:
            from native_inference import deterministic_provider
            routes = {}
            routing = []
            def respond(request, ordinal):
                return routed_reply(routes, request, ordinal, routing)
            fixture_options = {"reply_to_request": respond} if route_provider else {}
            if alternate_model:
                fixture_options["alternate_model"] = alternate_model
            if separate_instances:
                from native_inference import deferred_providers
                config, count_requests, witness, activate = stack.enter_context(deferred_providers(provider_seed, respond))
                if witness.config is not config:
                    raise AssertionError("provider configuration differs from the physical observer")
            else:
                fixture = deterministic_provider(provider_seed, **fixture_options)
                witness = stack.enter_context(fixture)
                count_requests = lambda: len(witness.request_digests)
            witness.seed = provider_seed
            witness.routes = routes
            witness.routing = routing
            if route_provider:
                # These bounded, scripted turns bill nominal usage independent of the native tool catalogue.
                witness.config["compaction"] = {"auto":False,"background":False}
                limits = json.loads(Path(__file__).with_name("organization.fixture.v1.json").read_bytes())["pricing"]["perAttemptReservation"]
                for provider in witness.config["providers"].values():
                    for model in provider["models"].values():
                        model["limit"].update(input=limits["maxInputTokens"], output=limits["maxOutputTokens"])
            settings_file = home / "userdata/settings.json"
            settings = json.loads(settings_file.read_bytes())
            if settings["providerInstances"]["opencode"]["config"]["binaryPath"] != str(runtime / "bin/opencode"):
                raise AssertionError("ordinary T3 selected a different packaged OpenCode executable")
            primary = settings["providerInstances"]["opencode"]
            if fresh is not None:
                primary = {**primary, "config": {**primary["config"], "managedOfficeCodeMode": True}}
                witness.managed_office_code_mode = True
            if separate_instances:
                witness.instance_id, witness.alternate_instance_id = "opencode", "opencode_alt"
                selections = {witness.instance_id:witness.selection, witness.alternate_instance_id:witness.alternate_selection}
                configurations = {}
                for instance, selection in selections.items():
                    provider_id, model = selection.split("/",1)
                    provider = witness.config["providers"][provider_id]
                    if set(provider["models"]) != {model}:
                        raise AssertionError("local instance does not have exactly one frozen model")
                    configurations[instance] = {**witness.config, "model":selection, "providers":{provider_id:provider},
                        "policies":[{"action":"provider.use","resource":"*","effect":"deny"},
                                    {"action":"provider.use","resource":provider_id,"effect":"allow"}]}
                def activate_profiles():
                    endpoints = {(d["providerId"],d["model"]):d for d in activate()}
                    profiles = [{**endpoints[tuple(selection.split("/",1))], "instanceId":instance, "selection":selection}
                                for instance, selection in selections.items()]
                    if len(endpoints) != 2 or len({p["port"] for p in profiles}) != 2:
                        raise AssertionError("the two registered instances share an endpoint")
                    witness.profiles = profiles
                    return profiles
                if fresh is not None:
                    fresh.start_providers = activate_profiles
                else:
                    activate_profiles()
            else:
                configurations = {"opencode":witness.config}
            for instance, configuration in configurations.items():
                controls = {"OPENCODE_CONFIG_CONTENT":json.dumps(configuration),
                            "OPENCODE_DISABLE_MODELS_FETCH":"1", "OPENCODE_DISABLE_AUTOUPDATE":"1",
                            "OPENCODE_DISABLE_FFF":"1"}
                settings["providerInstances"][instance] = {
                    **primary, "environment":[{"name":key,"value":value} for key,value in controls.items()]}
            settings_file.write_text(json.dumps(settings))
        trusted = Path(__file__).with_name("receiver-public.pem")
        if trusted.is_file():
            env["SOBOL_VERIFIER_PUBLIC_KEY"] = str(trusted.resolve(strict=True))
        port = runner.port()
        origin = f"http://127.0.0.1:{port}"
        secret = secrets.token_hex(32)
        fd = stack.enter_context(tempfile.TemporaryFile())
        fd.write(json.dumps({"mode": "desktop", "host": "127.0.0.1", "port": port,
                 "t3Home": str(home), "noBrowser": True, "tailscaleServeEnabled": False,
                 "tailscaleServePort": 443, "shellEnvironmentPrepared": True,
                 "desktopBootstrapToken": secret}).encode())
        fd.seek(0)
        log = stack.enter_context(tempfile.TemporaryFile())
        argv = runner.t3_args(runtime, home, project, port)
        argv[-1:-1] = ["--bootstrap-fd", str(fd.fileno())]
        def start():
            fd.seek(0)
            proc = subprocess.Popen(argv, cwd=project, env=env, stdout=log, stderr=log,
                                    pass_fds=(fd.fileno(),), start_new_session=True)
            stack.callback(runner.stop, proc)
            runner.read_when_ready(proc, urllib.request.Request(origin + "/api/auth/session"), log)
            return proc

        if os.path.lexists(database):
            raise AssertionError("native database already exists before the first service start")
        proc = start()
        if database.is_symlink() or not database.is_file():
            raise AssertionError("the ready native server did not create its regular SQLite database")
        with (state / "clean-first-launch.json").open("x") as proof:
            json.dump({"schema":"sobol.h2.clean-first-launch.v1","databaseExistedBeforeLaunch":False,
                       "firstNativePid":proc.pid,"databaseCreatedByLaunch":True,"generation":generation}, proof)
        if fresh is not None:
            from handoff_host import machine
            counts = initial_organization_counts(database)
            counts["providerRequests"] = count_requests()
            if any(counts.values()):
                raise ValueError("fresh installation already contains organization or provider activity")
            receipt = {"format":"sobol.h2.clean-install.v1", **machine(origin),
                       "databaseAbsentBeforeInstall":True, "initialCounts":counts,
                       "runtimeSha256":fresh.runtime_sha256, "generationSha256":generation}
            name = "clean-install.json"
            path = fresh.output.with_name(name)
            with path.open("x", encoding="utf-8") as stream:
                json.dump(receipt, stream, sort_keys=True)
                stream.write("\n")
            fresh.installation = {**receipt, "originalReceiptPath":name, "originalReceiptSha256":digest(path)}
            fresh.native_project = lambda: register_project(argv[:2], home, project, env)

        def crash_and_restart():
            nonlocal proc
            os.killpg(proc.pid, signal.SIGKILL)
            if proc.wait(timeout=10) != -signal.SIGKILL:
                raise AssertionError("T3 did not terminate by the requested signal")
            proc = start()

        def test_standard_turn():
            return physical_turn(argv[:2], home, project, env, witness)

        issued = subprocess.run([*argv[:2], "auth", "session", "issue", "--subject", "mcp-client",
                                 "--scope", "orchestration:read", "--scope", "orchestration:operate",
                                 "--json", "--base-dir", home], cwd=project, env=env,
                                stdout=subprocess.PIPE, check=True, text=True, timeout=60)
        session = json.loads(issued.stdout)
        if session["subject"] != "mcp-client" or not session["token"] or not session["sessionId"]:
            raise RuntimeError("native CLI did not issue an identified MCP client credential")
        yield (origin, secret, session["sessionId"], Mcp(origin, session["token"]),
               database, crash_and_restart, test_standard_turn, count_requests, witness)



def initial_organization_counts(database):
    tables = {"branches":"sobol_control_branches", "grants":"sobol_control_grants", "commits":"sobol_control_commits",
              "nativeOrders":"sobol_control_native_orders", "activations":"sobol_control_activations",
              "charges":"sobol_control_charges", "modelAttempts":"sobol_model_attempts"}
    with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        return {key:db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for key, table in tables.items()}


def native_cli(executable, arguments, home, project, env):
    return subprocess.run([*executable, *arguments, "--base-dir", home], check=True, cwd=project,
                          env=env, stdout=subprocess.PIPE, text=True, timeout=150)


def register_project(executable, home, project, env):
    try:
        output = native_cli(executable, ["project", "add", project], home, project, env).stdout
    except subprocess.CalledProcessError:
        output = native_cli(executable, ["project", "rename", project, "Qualification workspace"], home, project, env).stdout
    project_id = re.search(r"\b[0-9a-f]{8}-[0-9a-f-]{27}\b", output, re.I)
    if not project_id:
        raise AssertionError("native CLI did not identify the installed T3 project")
    return project_id.group()


def physical_turn(executable, home, project, env, witness):
    if witness is None:
        raise ValueError("missing loopback deterministic provider")
    project_id = register_project(executable, home, project, env)
    def invoke(arguments):
        return native_cli(executable, arguments, home, project, env)
    answer = json.loads(invoke(["thread", "start", "--provider", "opencode", "--model", witness.selection,
                                "--wait", "--json", project, witness.prompt]).stdout)
    if answer.get("status") != "completed" or answer.get("reply") != witness.response:
        raise AssertionError("installed T3 did not retain the deterministic provider's exact response")
    if len(witness.request_digests) != 1 or not answer.get("runId") or not answer.get("threadId"):
        raise AssertionError("native turn does not match exactly one physical provider request")
    return {"seed": int(witness.seed), "nativeProject": project_id, "nativeRun": answer["runId"], "nativeThread": answer["threadId"],
            "requestSha256": witness.request_digests[0], "physicalRequests": 1,
            "responseSha256": hashlib.sha256(witness.response.encode()).hexdigest(),
            "providerModel": witness.selection, "scope": "ordinary-T3-thread"}


def run(args):
    if digest(args.archive) != args.runtime_sha256:
        raise ValueError("runtime tar differs from the producing job's digest")
    service = launch(args.kit.resolve(strict=True), args.generation,
                     bool(args.playwright_root and args.catalog and not args.historical_control and (not args.transport_in or args.rendezvous)),
                     fresh=args if args.fresh_repair or args.branch_experiment else None,
                     separate_instances=args.fresh_repair or args.branch_experiment,
                     provider_seed="8017" if args.branch_experiment else "9001" if os.getenv("SOBOL_E2E03_SURFACE") else "4387")
    with service as (origin, secret, session_id, mcp, database, crash_and_restart, standard_turn, provider_count, witness):
        def attempts():
            with contextlib.closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as db:
                return db.execute("SELECT COUNT(*) FROM sobol_model_attempts").fetchone()[0]
        before = attempts()
        physical_before = provider_count()
        mcp.initialize()
        catalog = mcp.catalog()
        if "t3_thread_list" not in catalog:
            raise AssertionError("native T3 MCP catalog is missing")
        # These tools are required from the first and the last Handoff 2 scenarios.
        markers = {"sobol_capabilities_get", "sobol_organization_create"}
        missing = markers - catalog.keys()
        if args.historical_control:
            if missing != markers:
                raise AssertionError("pre-Handoff generation unexpectedly exposes the new control contract")
            observation = {"scope": "pre-handoff-negative-control",
                           "observedMissing": sorted(missing), "t3NativeCatalogRead": True}
        else:
            if missing:
                raise AssertionError("installed catalog is missing " + ", ".join(sorted(missing)))
            if not all((args.chromium, args.playwright_root, args.catalog)):
                raise ValueError("positive mode requires --chromium, --playwright-root and --catalog")
            from office_mcp_scenario import qualify
            specs = json.loads(args.catalog.read_bytes())
            specs = specs if isinstance(specs, list) else specs["operations"]
            state = database.parents[2]
            if args.fresh_repair:
                from repair_scenario import exercise_fresh
                standard = {"nativeProject":args.native_project(), "restart":crash_and_restart}
                report = exercise_fresh(args, origin, secret, session_id, mcp, specs, database,
                                        standard, witness, installation=args.installation, providers=args.start_providers)
                from handoff_host import canonical
                if (not isinstance(report, dict) or report.get("schema") != "sobol.h2.repair-world.v1"
                        or report.get("scenarioId") != "E2E-01" or report.get("variant") != args.scenario_variant):
                    raise AssertionError("installed repair returned a different scenario or surface")
                for name, step, payload in (("terminal", "S20", "data"), ("comparison", "S21", "observation")):
                    part = report[name]
                    if (part.get("step") != step or not isinstance(part.get(payload), dict)
                            or part.get("sha256") != hashlib.sha256(canonical(part[payload])).hexdigest()):
                        raise AssertionError("installed repair terminal observations do not reproduce")
                if not any(row.get("schema") == "sobol.h2.scenario-variant-operation.v1" and row.get("stepId") == "S20"
                           and row.get("worldSha256") == report.get("worldSha256")
                           and row.get("surface") == args.scenario_variant for row in args.verified):
                    raise AssertionError("installed repair did not reach a fixed terminal read on this installation")
                return {"schema":"sobol.h2.installed-repair.v1", "runtimeSha256":args.runtime_sha256,
                        "generation":args.generation, "variant":args.scenario_variant, "terminal":report,
                        "verified":args.verified}
            if args.branch_experiment:
                from experiment_scenario import exercise_experiment
                standard = {"nativeProject": args.native_project()}
                observation = exercise_experiment(args, origin, secret, session_id, mcp, database, witness,
                                                  standard, specs, installation=args.installation,
                                                  providers=args.start_providers)
                args.verified.append(observation)
                if (observation.get("forkResponseFault") or {}).get("transportResponseLost") is not True:
                    raise AssertionError("E2E-02.S07 never lost the branch.fork response on its transparent native transport")
                if not observation.get("acceptedBranchResults"):
                    raise AssertionError("complete independent branch-result and transfer witnesses are required")
                return {"schema":"sobol.h2.installed-experiment.v1","runtimeSha256":args.runtime_sha256,
                        "generation":args.generation,"verified":args.verified}
            if args.transport_in:
                args.receiver_database = database
                if not args.rendezvous and (not args.manifest_sha256 or not args.signer_sha256):
                    raise ValueError("recovery needs independent manifest and signer digest inputs")
                from handoff_host import accept_export
                if args.rendezvous:
                    ordinary = standard_turn()
                    args.fresh_project = ordinary["nativeProject"]
                    args.physical_witness = witness
                    args.verified.append({"phase":"receiver-stock-native-turn",**ordinary})
                    before,physical_before = attempts(),provider_count()
                    args.receiver_initial_attempts,args.receiver_initial_requests=before,physical_before
                observation = accept_export(args, origin, secret, session_id, mcp, state, specs)
            else:
                standard = standard_turn()
                before = attempts()
                physical_before = provider_count()
                args.verified.append({"phase": "installed-standard-provider", **standard})
                observation = qualify(args, origin, secret, session_id, mcp, catalog, specs, crash_and_restart, state)
                observation["ordinaryNativeTurn"] = standard
        after = attempts()
        authorized_recovery = observation.get("resumedWork")
        if authorized_recovery:
            if provider_count() != physical_before + authorized_recovery["physicalRequests"]:
                raise AssertionError("restore, replay or reconciliation dispatched unauthorized inference")
            observation["restoredPhysicalInferenceRequests"] = authorized_recovery["physicalRequests"]
        elif before != after or physical_before != provider_count():
            raise AssertionError("Control-plane observations issued unexpected inference")
        observation["controlPlaneModelAttempts"] = 0 if not authorized_recovery else observation["checkedIdleModelAttempts"]
        observation["controlPlaneProviderRequests"] = 0
        if witness and not args.transport_in:
            from execution_scenario import exercise
            from provider_mcp_scenario import exercise_bound_provider
            active_mcp = Mcp(origin, mcp.token)
            active_mcp.initialize()
            probes = {
                "fundedNativeWorkOrder": lambda: exercise(args, origin, secret, session_id, active_mcp,
                        specs, database, standard, witness, observation["testedScope"]),
                "agentNativeMcp": lambda: exercise_bound_provider(args, origin, secret, database, witness, observation["testedScope"]),
            }
            if not args.rendezvous:
                from resource_scenario import exercise_seeded_resources
                probes["independentResourceFamilies"] = lambda: exercise_seeded_resources(
                    args, origin, secret, session_id, active_mcp, observation["testedScope"])[1]
            failed = []
            for phase, probe in probes.items():
                try:
                    observation[phase] = probe()
                    args.verified.append(observation[phase])
                except Exception as exc:
                    frame = traceback.extract_tb(exc.__traceback__)[-1]
                    counterexample = {"phase": phase, "disposition":"hold", "errorType":type(exc).__name__,
                                      "file":Path(frame.filename).name, "line":frame.lineno, **public_http_failure(exc)}
                    if isinstance(exc,(AssertionError,TimeoutError,ValueError)):
                        counterexample["reason"] = str(exc)[:220]
                    args.verified.append(counterexample)
                    failed.append(phase)
            if failed:
                raise AssertionError("installed native scenarios failed: " + ", ".join(failed))
        if args.transport_out:
            from handoff_host import create_export
            source_mcp = Mcp(origin,mcp.token)
            source_mcp.initialize()
            names = {row["operation"]: row["mcpName"] for row in specs}
            def read_source(op,scope,point=None,page=None):
                query={"scope":scope,"args":{},"readPoint":point or {"mode":"live"}}
                if page:
                    query["page"]=page
                return source_mcp.call(names[op],query)
            with contextlib.ExitStack() as source_lifetime:
                export_scope = observation["testedScope"]
                if args.rendezvous:
                    from effect_scenario import lost_ack_witness, source_order
                    external = source_lifetime.enter_context(lost_ack_witness())
                    export_scope,args.external_effect = source_order(args,origin,secret,session_id,source_mcp,state,specs,
                                               standard,witness,external,observation["fundedNativeWorkOrder"]["organizationScope"])
                    signed=observation["fundedNativeWorkOrder"]["signedRepair"]["final"]
                    args.accepted_source={"artifactRef":signed["artifactRef"],"acceptanceRef":signed["receipt"]["resultRef"],
                                          "criteriaRef":signed["criteriaRef"],"originProducer":signed["producer"]["workOrderId"],
                                          "nativeVerifierSha256":signed["verifierSha256"],"proofRef":signed["evidenceRef"],
                                          "nativeCommand":signed["nativeCommand"],"binding":signed["binding"]}
                    args.verified.append({"phase":"actual-external-effect-with-lost-reply",**args.external_effect})
                exported = create_export(args,origin,source_mcp,state,export_scope,names.__getitem__,read_source,
                                         crash_and_restart,secret)
                if args.rendezvous and external["attest"]()!=args.external_effect["physical"]:
                    raise AssertionError("another external delivery reached the original witness during recovery")
                args.verified.append(exported)
                observation["hostExport"]=exported
    return {"schema": "sobol.h2.installed-probe.v1", "runtimeSha256": args.runtime_sha256,
            "generation": args.generation, "nativeToolCount": len(catalog), **observation}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kit", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--runtime-sha256", required=True)
    parser.add_argument("--generation", required=True)
    parser.add_argument("--historical-control", action="store_true")
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--playwright-root", type=Path)
    parser.add_argument("--catalog", type=Path, help="independent frozen Handoff 2 operation catalog")
    transport = parser.add_mutually_exclusive_group()
    transport.add_argument("--fresh-repair", action="store_true")
    transport.add_argument("--branch-experiment", action="store_true")
    parser.add_argument("--scenario-variant", choices=("api","mcp","office"), default=os.getenv("SOBOL_SCENARIO_VARIANT","api"))
    transport.add_argument("--transport-out", type=Path)
    transport.add_argument("--transport-in", type=Path)
    parser.add_argument("--rendezvous", type=Path, help="public receipt exchange directory for two simultaneously running hosts")
    parser.add_argument("--manifest-sha256")
    parser.add_argument("--signer-sha256")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.verified = []
    try:
        if args.fresh_repair and (args.historical_control or not all((args.chromium, args.playwright_root, args.catalog, args.rendezvous))):
            raise ValueError("fresh repair requires a packaged installation, physical Office and external reviewers")
        result = run(args)
    except Exception as exc:
        # Keep tokens, server logs, process arguments and payloads off the retained receipt.
        stack = traceback.extract_tb(exc.__traceback__)
        location = stack[-1]
        phase = next((frame.name for frame in reversed(stack)
                      if Path(frame.filename).name in {"installed.py", "office_mcp_scenario.py", "native_mcp.py", "handoff_host.py", "rendezvous.py"}), "launch")
        finding = {"schema": "sobol.h2.receiver-counterexample.v1", "disposition": "hold",
                   "runtimeSha256": args.runtime_sha256, "generation": args.generation,
                   "completed": args.verified, "phase": phase, "errorType": type(exc).__name__, "file": Path(location.filename).name,
                   "line": location.lineno, "check": (location.line or "")[:240], **public_http_failure(exc)}
        if isinstance(exc, (AssertionError, TimeoutError, ValueError)):
            finding["reason"] = str(exc)[:240]
        with args.output.open("x") as destination:
            json.dump(finding, destination, sort_keys=True, indent=2)
            destination.write("\n")
        raise
    result.setdefault("verified", args.verified)
    with args.output.open("x") as destination:
        json.dump(result, destination, sort_keys=True, indent=2)
        destination.write("\n")


if __name__ == "__main__":
    main()
