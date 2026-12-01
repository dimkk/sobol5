# Independent Office participant study

The coordinator uses this kit with an installed Sobol Office, its retained Handoff 2 artifacts and real volunteers. It creates a blank study, records ten answers per participant with server timing, and invokes the shipping `office_visual_review.grade`. Start in this directory of the pinned qualification checkout. Python 3.11+, GitHub CLI read access to the candidate run, and a working installed Office are required. The four visual criteria and the separate usability gate have distinct decisions.

## Prepare the frozen candidate

For the December 1 candidate, download the original freeze from run `46573609935`. Its GitHub ZIP is artifact `15452121839`, SHA-256 `c3275edc3bffc75b3fb6fd4d1fca6eae0ded230389359f004e936b63f9a80c28`. Unpack its single `h2-release-subject.tar` into `frozen/`. The following command checks the authenticated run, the empty subject manifest, the source embedded in the dossier, and the delivered runtime and generation.

```sh
python packet.py init --work study --run 46573609935 \
  --source 9e4325f153dbe836726f3e70db8fcec630b348cf \
  --frozen frozen --manifest 27e174a306763bc07a5439821368a4077d6c37f6805661211dc7cc04687d3430 \
  --subject 23376154a54ad339fcfb05cf6bf4a9ef4157ad59d303beedac92a63fdb064338 \
  --runtime a7466f311da952db0e16b74a9acf89111d159fdb5af27b87e5ae02bb8e701134 \
  --generation 06719897487d75005f8b8a9f1dac4bc10e2f75230c810e025175341c9be3fadf
python packet.py attach --work study 15451593541 4a6689cb00cde642ed268468789f2733a0356c9a6bb2cf81d70096b385c92197
```

The last command authenticates run, head, artifact ID, digest, member paths, and byte length. It accepts a previously downloaded `--archive /path/to/original.zip` and verifies the same pins. Keep the originals and answer key on the coordinator's machine. The study server only serves named visual evidence to the enrolled visual reviewer.

To open the blank forms immediately, run `python sessions.py --work study serve --office-origin http://127.0.0.1:8123` and visit `http://127.0.0.1:8790/`. The preparation page displays the ten prompts and four assertions. It creates no enrollment, timings or study database. Stop and restart this server after binding the source material to open real sessions.

The timestamp original in that command contains three actual screenshots of the connected Office. They illustrate the observable timestamp interaction. Their filenames differ from the official VIS shot groups. Keep them under their original names.

| Original member | SHA-256 |
| --- | --- |
| `initial.png` | `655cd295ff5c1abbf871104d5900df17ca6e38ef7da85e52eb674aee76427f9c` |
| `missing.png` | `fdf522a78203104e9ffd02df6eae1b8f7fe75b52be9891222c19bf8048c5b5ba` |
| `known.png` | `5c6794d2c150fddfb4071da6b8768eafe8e73efad53046aeafeafa1cbb483ae8` |
| `office-time.json` | `86cb7a5c5eb9b8fbe837217528e5e67b5b9ff86230686e811a18c6182250baa6` |

For this original, inspect `/native/scope/organizationId`, `/native/live/readPoint`, `/runtimeSha256`, and `/generationSha256` in `office-time.json`. These pointers identify an observed installation and cut. Each of the ten answers needs its own directly relevant canonical evidence. A received rejection or an absent cost is usable only for a prompt whose exact meaning it proves. Check the original installed scenario and the delivered candidate in the browser.

## Bind the study before inviting people

1. Attach the current candidate's complete visual and terminal-world artifacts with their GitHub IDs and SHA-256 digests. The organization fixture definition lives in `../fixtures/organization.fixture.v1.json`. Its declaration supplies the intended scenario. The participant oracle uses retained observed outputs.
2. Fill `study/plan.json`. For each of the ten shipped prompts, set `source` to an original JSON member using `<artifact-id>/<member>`. Supply one or more JSON `pointers` in answer order. Use `identityFile`, `runtimePointer`, and `generationPointer` to authenticate the installed identity in the same archive. The optional `contextFile` defaults to the answer source. Its `organizationPointer` and `readPointPointer` bind the displayed organization, branch and commit. Supply the specific `instruction` visible to participants without disclosing the answer. Set `overview` before the session for each task. For each visual group, set `visualRoutes` to task keys that locate the relevant installed screens. Ensure the coordinator can open every route on the actual candidate, with the intended displayed branch and cut.
3. Build the dossier using the shipped visual grader's inputs. Give one `--visual-root` per attached archive or its subdirectory that contains an installed visual receipt and report. The official grader expects `L1-desktop`, `L2-module`, `L3-desktop`, `mobile-reduced-2D`, `L1-table`, `historical-time`, `historical-checkpoint`, `staged-transfer`, `compare-provenance`, `compare-cost-split` and `independent-review`. Each image has to be bound to a successful installed receipt. Record incomplete coverage explicitly.
4. Obtain the independently approved reference layout PNG and the approval record. The JSON must contain a real `reviewer`, `independent: true`, `decision: "approved"` and the SHA-256 of those exact reference bytes. Bind the reference before the review.

```sh
python packet.py bind --work study --visual-root "$VISUAL_ARTIFACT_ID" --visual-root "$TRANSFER_ARTIFACT_ID"
python sessions.py --work study baseline approved-layout.png independent-approval.json
python sessions.py --work study invite reviewer visual-01
python sessions.py --work study invite participant operator-01
python sessions.py --work study invite participant operator-02
python sessions.py --work study serve --office-origin http://127.0.0.1:8123 --port 8790
```

Pass each one-time code privately to its assigned real participant. Open `http://127.0.0.1:8790/` on the participant workstation. When the coordinator uses another host, forward both local ports over SSH with permission for the installation. Keep the same loopback ports for the study and Office in the participant's browser. The visual reviewer opens the relevant live views and original PNGs, records observations, then accepts or rejects each registry assertion. The coordinator assigns a distinct person to the reviewer invitation and to each participant invitation.

Each participant confirms independence, starts one task, opens the supplied Office view and enters a JSON list in the requested value order. The server persists the monotonic start, actual submission time and answer in SQLite. Reloading the page resumes the same task and clock. A Linux reboot invalidates unfinished timers. Keep the study packet, permissions, installation and running host stable through the sessions.

## Grade

```sh
python packet.py grade --work study > study-result.json
```

The release grader checks the hashes of the dossier, oracle sources, screenshots and participant observations. It requires the complete independent visual review and at least two distinct independent operators performing all ten tasks. It reports percentage correct and the median measured time for tasks marked as overview. The official thresholds are at least 90% correct and a median of at most 10,000 ms on overview tasks. An incomplete study raises an error. When genuine completed observations miss a threshold the command emits their measured results and exits with status 1.

Default enrollments, recorded answers and judgments all start empty. The resulting human report is a qualification input for an independently mandated signer. Generating forms or opening their URLs confers no signed release credit. The normative criteria are in `../TEST_CASE_REGISTRY.json`, with the usability target in `../OFFICE_ACCEPTANCE.md`, section 6.
