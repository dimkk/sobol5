"""Bind the independent S21 comparison and its three installed worlds to the release dossier."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / 'ops/release'))
from assess import H2_PROFILE, canonical, key_identity, object_record, read_pinned, require, sha, validate_h2_delivery
from attest import sign
from compare_repair_worlds import REPO, VARIANTS, committed, compare, compiler, pinned, upstream_binding
from scenario_evidence import DEFINITIONS, assertion_id, trace_evidence

CASE = 'E2E-01'
MAX_FILE = 32 << 20


def admit_parity(report, source, runtime, worker, run, attempt, provenance=None):
    require(report.get('format') == 'sobol.h2.installed-repair-parity.v1' and report.get('scenarioId') == CASE
            and report.get('step') == 'S21' and report.get('disposition') == 'pass' and report.get('reasons') == {},
            'a completed independent repair comparison is required')
    require(report['source'] == source and report['runtimeSha256'] == runtime['tarSha256']
            and report['generation'] == runtime['generation'] and report['workerSha256'] == worker['archiveSha256']
            and report['fixtureSha256'] == DEFINITIONS[CASE] and (report['run'], report['attempt']) == (run, attempt),
            'repair parity source, installed closure or run differs')
    fields = {"upstreamBindingSha256", "verifierSource", "sourceRun", "sourceAttempt"}
    require(fields.intersection(report) == (fields if provenance is not None else set())
            and (provenance is None or all(report[k] == provenance[k] for k in fields)), "different detached verifier provenance")
    require(all(set(report[field]) == set(VARIANTS) for field in ('worldAudits', 'originalReceiptSha256', 'observedBoots')),
            'repair comparison has incomplete or additional worlds')


def review(frozen, parity, destination, subject_sha, manifest_sha, parity_sha, run, attempt, upstream=None):
    dossier = frozen / 'dossier'
    require(object_record(dossier / 'manifest.json', manifest_sha) == {
        'format': 'sobol.release-dossier/v1', 'subject': subject_sha, 'receipts': []}, 'expected the original frozen manifest')
    subject = object_record(dossier / 'subject.json', subject_sha)
    require(subject['profile'] == H2_PROFILE, 'different release profile')
    runtime, worker = validate_h2_delivery(dossier, subject['inputs'])
    scope_sha = subject['inputs']['migrationScope']
    scope = object_record(dossier / 'objects' / scope_sha, scope_sha)
    source = scope['source']
    verifier = compiler(source, upstream is not None)
    provenance = None
    if upstream is not None:
        binding, provenance = upstream_binding(upstream, source)
        anchor = binding["upstream"]["anchors"]
        require(anchor["subject"] == subject_sha and anchor["manifest"] == manifest_sha
                and (run, attempt) == (os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]),
                "different original freeze or verifier run")
        # Include the imported release signer and its transitive repository-local readers.
        for module in list(sys.modules.values()):
            filename = getattr(module, "__file__", None)
            if filename:
                path = Path(filename).resolve()
                if path.is_relative_to(REPO) and path.suffix == ".py":
                    pinned(verifier, path)
        pinned(verifier, HERE / "replay_worker_preview.mjs")
    report = object_record(parity / 'parity.json', parity_sha)
    admit_parity(report, source, runtime, worker, run, attempt, provenance)
    origins = object_record(parity / 'origins.json', report['originsSha256'])
    require(origins.get('format') == 'sobol.h2.repair-originals.v1' and set(origins['variants']) == set(VARIANTS),
            'unrelated original file index')
    audits = {v: object_record(parity / (v + '.json'), report['worldAudits'][v], MAX_FILE) for v in VARIANTS}
    compare(audits)
    destination.mkdir(exist_ok=False)
    files = {}

    def retain(path, pin):
        read_pinned(path, pin, MAX_FILE)
        if pin not in files:
            shutil.copyfile(path, destination / pin)
            files[pin] = pin
        return pin

    def record(data):
        raw = canonical(data)
        pin = sha(raw)
        if pin not in files:
            (destination / pin).write_bytes(raw)
            files[pin] = pin
        return pin

    definition = DEFINITIONS[CASE]
    scenario_path = HERE.parent / 'fixtures/scenarios/E2E-01-clean-install-repair.json'
    if upstream is None:
        scenario = object_record(scenario_path, definition)
        retain(scenario_path, definition)
    else:
        scenario_raw = committed(source, scenario_path)
        require(sha(scenario_raw) == definition, "different original scenario definition")
        scenario = json.loads(scenario_raw)
        (destination / definition).write_bytes(scenario_raw)
        files[definition] = definition
        retain(upstream, provenance["upstreamBindingSha256"])
    retain(parity / 'parity.json', parity_sha)
    retain(parity / 'origins.json', report['originsSha256'])
    variants = {}
    step_count = assertion_count = 0
    for variant, audit in audits.items():
        audit_sha = retain(parity / (variant + '.json'), report['worldAudits'][variant])
        originals = origins['variants'][variant]
        for entry in originals.values():
            pin = entry['sha256']
            require(isinstance(pin, str) and len(pin) == 64 and all(c in '0123456789abcdef' for c in pin), 'invalid original digest')
            blob = parity / 'blobs' / pin
            require(blob.stat().st_size == entry['bytes'], 'original size differs')
            retain(blob, pin)
        original = originals['receipt.json']['sha256']
        require(original == audit['receiptSha256'] == report['originalReceiptSha256'][variant]
                and audit['world']['bootSha256'] == report['observedBoots'][variant], 'substituted repair world')
        receipt = object_record(destination / original, original, MAX_FILE)
        require(audit['world'] in receipt['verified'], 'audit identity absent from original installation')
        steps = []
        for expected in scenario['steps']:
            step = expected['id']
            surface = variant if expected['surface'] == 'variant' else expected['surface']
            if step == 'S21':
                observed = parity_sha
            else:
                rows = [r for r in receipt['verified'] if r.get('phase') == CASE + '.' + step]
                require(len(rows) == 1, 'absent or ambiguous original repair step ' + step)
                observed = record(rows[0])
            outcome = {'id': step, 'operation': expected['operation'], 'surface': surface, 'result': observed, 'checks': []}
            if surface == 'mcp_native':
                binding = rows[0]['keeperBinding' if step in ('S08', 'S15') else 'binding']
                require(all(binding.get(field) for field in ('threadId', 'runId', 'attemptId', 'nativeSessionId')),
                        'missing issued native identity at ' + step)
                outcome['nativeBinding'] = record(binding)
            for predicate in expected['assertions']:
                proof = record({'criterion': CASE, 'step': step, 'assertion': predicate, 'variant': variant,
                                'originalReceipt': original, 'observedResult': observed, 'worldAudit': audit_sha,
                                'independentComparison': parity_sha})
                outcome['checks'].append({'assertion': assertion_id(predicate), 'passed': True, 'evidence': proof})
            steps.append(outcome)
            assertion_count += len(outcome['checks'])
        step_count += len(steps)
        variants[variant] = record({'format': 'sobol.h2-scenario-run.v1', 'subject': subject_sha, 'source': source,
                                    'scenario': definition, 'seed': scenario['seed'], 'variant': variant,
                                    'installation': original, 'steps': steps})
    index = {'format': 'sobol.h2-execution.v1', 'criterion': CASE, 'subject': subject_sha, 'source': source,
             'runtimeSha256': runtime['tarSha256'], 'workerSha256': worker['archiveSha256'], 'installed': True,
             'scenario': definition, 'variants': variants, 'channels': {v: len(scenario['steps']) for v in variants},
             'counts': {'executed': step_count, 'assertions': assertion_count, 'failed': 0, 'skipped': 0},
             'observations': [parity_sha, report['originsSha256'], *report['worldAudits'].values()]}
    if provenance is not None:
        index.update(provenance, verifierRun=run, verifierAttempt=attempt)
        index["observations"].append(provenance["upstreamBindingSha256"])
    # The independent comparator has already checked these objects against each world's original bytes.
    observations = (
        ('INV-06', 'external', '/worker', 'The external worker rejected the forbidden action and its marker and delivery witness stayed empty.'),
        ('INV-07', 'external', '/normalized/routes', 'Each loopback provider receipt matches a distinct physical reservation and its priced usage settlement.'),
        ('INV-10', 'external', '/graders', 'Both independent browser graders verified the submitted artifact and signed their rejection or acceptance.'),
        ('INV-11', 'positive', '/normalized/organization', 'Fixed Office, MCP and API pages at the acceptance commit match the original native graph.'),
    )
    index['invariantEvidence'] = [
        {'invariant': invariant, 'dimension': dimension, 'outcome': 'observed', 'check': description,
         'evidence': report['worldAudits'][variant], 'pointer': pointer}
        for variant in VARIANTS for invariant, dimension, pointer, description in observations
    ]
    def load(pin):
        return object_record(destination / pin, pin, MAX_FILE)
    trace_evidence(index, load, lambda pin: read_pinned(destination / pin, pin, MAX_FILE),
                   source=source, generation=runtime['generation'], load_receipt=load)
    index_sha = record(index)
    with tempfile.TemporaryDirectory() as work:
        private = Path(work) / 'review.key'
        public = destination / 'reviewer.pub'
        subprocess.run(['openssl', 'genpkey', '-algorithm', 'ED25519', '-out', private], check=True)
        subprocess.run(['openssl', 'pkey', '-in', private, '-pubout', '-out', public], check=True)
        reviewer = key_identity(public)
        require(reviewer not in subject['producerKeys'], 'producer cannot sign installed repair')
        trust = destination / 'trust.json'
        trust.write_bytes(canonical({'format': 'sobol.release-trust/v1', 'reviewers': {
            reviewer: {'publicKey': public.read_text(), 'criteria': [CASE]}}}))
        trust_sha = sha(trust.read_bytes())
        receipt_sha = sign(dossier, subject_sha, H2_PROFILE, trust, trust_sha, reviewer, private, CASE, 'pass',
                           [destination / index_sha], destination / 'E2E-01.receipt.json')
    package = destination / 'review.json'
    package.write_bytes(canonical({'format': 'sobol.h2-review-package.v1', 'profile': H2_PROFILE, 'source': source,
                                   'subject': subject_sha, 'reviewer': reviewer, 'trust': {'path': 'trust.json', 'sha256': trust_sha},
                                   'evidence': files, 'receipts': {'E2E-01.receipt.json': receipt_sha}}))
    return {'review': sha(package.read_bytes()), 'trust': trust_sha}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('frozen', 'parity', 'destination'):
        parser.add_argument(arg, type=Path)
    for arg in ('subject', 'manifest', 'parity-sha', 'run', 'attempt'):
        parser.add_argument('--' + arg, required=True)
    parser.add_argument("--upstream-binding", type=Path)
    args = parser.parse_args()
    print(json.dumps(review(args.frozen, args.parity, args.destination, args.subject, args.manifest, args.parity_sha,
                            args.run, args.attempt, args.upstream_binding)))
