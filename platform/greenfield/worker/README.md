# Linux worker

The trusted adapter reserves one rootless Podman container per work order and generation. Shell commands, the Node application and two isolated Playwright MCP clients share its loopback interface. Only named workspace and state volumes persist. The control plane owns the recorded container ID and calls this adapter outside the worker.

## Try the observation fixture

On a Linux host with non-root local Podman, subordinate UIDs/GIDs, cgroup v2 resource delegation and network access for image preparation, run:

```sh
python3 platform/greenfield/worker/worker.py doctor
python3 platform/greenfield/worker/smoke.py
```

Preparation pulls the platform-specific manifest recorded in image.lock.json and verifies the local image ID. Execution uses the local image by ID and disables network access except worker loopback. The fixture generates its own order, two volumes and a random host sentinel. A successful run prints the two browser player IDs, observed shared state after restarting Node, PNG sizes and hashes and wall-clock measurements. It cleans up its disposable binding. The receipt covers the worker and native MCP stdio; T3 admission, model request serialization and endpoint vision require separate tests.

## Trusted callers

```text
worker.py prepare
worker.py start ORDER GENERATION sha256:IMAGE_ID
worker.py exec CONTAINER_ID ORDER GENERATION -- /bin/sh -c COMMAND
worker.py browser CONTAINER_ID ORDER GENERATION
worker.py retire CONTAINER_ID ORDER GENERATION
```

Use Python 3.9+ and pass arguments as an argv array. prepare prints the locked image ID. start prints the full container ID and reconciles a concurrent start. T3 persists that ID before sending the turn. exec and browser validate the original ID, labels, image and mount topology every time, and use stdio. Missing or stopped containers fail closed. The image supplies Node, npm, shell and the pinned Microsoft MCP with Chromium. The worker starts with no credentials and uses its own process, mount and network namespaces. Chromium uses the upstream image's container mode with its internal sandbox disabled. The security boundary for hostile workspace code is the rootless OCI worker.

The control plane must prevent new admissions and close active streams before retirement. retire removes the recorded container and preserves both volumes. Only the smoke fixture removes its disposable volumes. Host source paths and control sockets are never mounted. Trusted staging can stream ordinary source files to a fresh volume; publish and verification require a separate immutable artifact.
