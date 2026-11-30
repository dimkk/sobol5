# Portable organizational checkpoint

A native T3 checkpoint identifies the historical revision, selected organization scope, entity origins, links and immutable asset versions. A fork inside one T3 database shares its source checkpoint and Git objects. Transport to another machine materializes the selected projection and the closure of its Git roots once. The destination starts a branch with new instance IDs.

## Save and restore

Use the bare Git store configured on each T3 instance through `SOBOL_ORG_GIT_DIR`. On the source machine, obtain a supported checkpoint ID from the owner-authenticated native `checkpoint` operation. File descriptor 3 in these examples contains the local T3 owner session token. The token can differ on the two machines.

```sh
python3 platform/greenfield/ops/organization/portable.py save \
  "$CHECKPOINT" "$ASSETS" checkpoint.bundle \
  --server http://127.0.0.1:3773 --token-fd 3
```

Keep the returned `bundleSha256` in a trusted receipt. Transport the bundle as private organizational data. The destination needs the pinned Sobol T3 installation and a Git repository with the same object format, typically a new bare repository. Supply the SHA-256 from the trusted source receipt. A hash calculated from an untrusted incoming bundle cannot establish its provenance.

```sh
python3 platform/greenfield/ops/organization/portable.py restore \
  checkpoint.bundle "$BUNDLE_SHA256" "$ASSETS" alternate-strategy restore-request-17 \
  --server http://127.0.0.1:3773 --token-fd 3
```

Restore verifies the outer bundle, native projection digest and all referenced Git objects before sending the native command. It pins the objects at `refs/sobol/checkpoints/<checkpoint-digest>/<oid>` on both machines. T3 validates the destination pins, applies its origin/remapping and capability rules, and commits through its single writer. Repeat an interrupted operation with the same branch and request ID. Verified immutable objects and complete pins may remain after a process crash. The T3 branch becomes visible at its native transaction commit.

For offline qualification, `--t3 /path/to/prepared/t3 --database /path/to/fixture.sqlite` invokes the native fixture entry point. It refuses writes to a live T3 database. The file-only stages are `pack SNAPSHOT.json GIT_REPO BUNDLE` and `unpack BUNDLE SHA256 GIT_REPO VERIFIED.json`. They do not start T3, run inference or resume a worker.

## Supported closure

Git SHA-1 and SHA-256 stores are supported separately. Blobs, trees, annotated tags and commits keep their exact bytes. Commits include their reachable history. Use a tree or blob reference for a workspace, skill or instruction when only that version belongs in the transferable scope. Unrelated refs, remotes, config and index files are excluded from the package. Identical objects are stored once. Unpacking an overlapping checkpoint reuses Git's existing objects. Protected checkpoint refs survive ordinary Git garbage collection.

Missing objects, submodule gitlinks, external Git LFS payloads and mismatched object formats block publication. A bundle supports up to 32,768 unique objects, 128 MiB of raw object data and a 32 MiB native snapshot. The transport does not hydrate external providers or restore hidden inference state. Native capabilities, branch policy and reconciliation of uncertain effects are recorded by T3. Content-addressed artifacts referenced by the source remain subject to its confidentiality and retention policy.

Branch comparison and selective transfer operate on the native projection. Use `compare` to pin both revisions. Use `transfer` with the source branch and revision, the accepted result key, the expected target revision and a stable request ID. T3 admits the selected result under its current acceptance and conflict rules. Whole-branch promotion, live execution authority and budget are outside this operation.

## Команды работающей организации

Запускайте клиент на машине владельца. Нужны адрес работающего T3 и файл с bearer его owner-сессии. Функция ниже открывает отдельный дескриптор при каждом вызове. Пример создаёт небольшую новую организацию, сохраняет точку до редактирования и открывает независимую ветвь советника. Замените имена ветвей, если такие уже есть.

```sh
org() {
  python3 platform/greenfield/ops/organization/control.py \
    --server "$T3_ORIGIN" --token-fd 3 "$@" 3< "$OWNER_BEARER_FILE"
}
org init example
echo '{"key":"advisor","kind":"matryoshka","parent":null}' |
  org put example --expected 0 --request add-advisor
echo '{"key":"work","kind":"order","parent":"advisor","model":"inert"}' |
  org put example --expected 1 --request add-order
point=$(org checkpoint example --root advisor --scope subtree --expected 2 --request before-edit |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["checkpoint"])')
org fork alternative "$point" --request alt-1
echo '{"key":"work","kind":"order","parent":"advisor","model":"inert-alt"}' |
  org put alternative --expected 0 --request alternative-model
org view example --at 1
org replay example --at 2 --root advisor
org compare example alternative
org pause alternative --root work --scope self --expected 1 --request pause-1
org resume alternative --root work --scope self --expected 2 --request resume-1
```

Для всей организации опустите `--root`. Для одной матрёшки задайте `--scope self`, для всех её подчинённых — `--scope subtree`. `--expected` берётся из поля `at` последнего прочитанного состояния. При конфликте прочтите состояние заново. При потере ответа повторите тот же запрос с прежними параметрами и ключом. Для переноса одного принятого артефакта служит `org transfer TARGET --from SOURCE --source-at N --expected M --key ARTIFACT --decision DECISION --request ID`. Выдача нового worker и сохранение изменённых файлов описаны в [инструкции по исполнению](runtime.md).

### Receive a portable Office manifest

On the sending installation, `state.export` returns a manifest ID and its SHA-256 digest in a durable receipt. The complete portable bundle is in `STATE/manifests/MANIFEST_ID.json`. Convey that file and its expected digest to the receiving installation's owner. The target organization and branch must already exist. The receiving owner verifies the bytes and Git closure and issues a receipt for the exact intended Office scope.

```sh
python3 -I "$GENERATION/tools/portable.py" receive "$BUNDLE" "${DIGEST#sha256:}" \
  "$STATE/artifacts.git" "$STATE/manifests" "$SCOPE_JSON"
```

The owner issues `state.restore` through Office or native MCP using the returned `manifestRef`, the same `expectedManifestDigest`, a branch name, `initialState: "paused"` and the target scope's current preconditions. Retrying with the same `requestId` returns the same receipt. The new branch has its own native identity and starts paused. A retained manifest from a successful local export already carries its issuing scope's authorization. The native control surface takes no host file paths.
