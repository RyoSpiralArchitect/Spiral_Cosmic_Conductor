# Two GPT models, two kinds of handoff

The [December observation](DUET_SHELF_2026_12_17.md) pairs open-ended continuation with a unique-solution placement task. Both lanes use the same host decisions up through the peer handoff. This study asks which features survive and which mistakes travel. It leaves the separate [fixed-writer comparison](INTERVENTION_EXPERIMENT_PLAN.md) open.

## Offline first

From the repository root with Python 3.10+ and the standard library, run the following in fresh directories.

```sh
python3 -I -S -B experiments/duet_probe.py --out runs/duet-sim
python3 -I -S -B experiments/duet_probe.py --mode replay --replay runs/duet-sim --out runs/duet-check
python3 -S -B -m unittest discover -s tests
```

The fixture submits deliberately wrong orders to exercise both return routes. Simulation makes no network calls. Replay checks the capture inventory, frozen code and inputs, raw request bytes, transport receipts, all public events, outputs and scores. It rebuilds SQLite state locally. SQLite file bytes are checked in the source inventory and excluded from cross-run equality because page layout can vary. Use the same version of the experiment and controller code for replay. Hashes provide local integrity only.

## Who sees what

1. The host checks the [historical seed](../examples/observations/emergence-2026-10-27.json) and takes continuation units N25 and N26 from its second arm. A new setting line and N25 go in the source. The selected branch holds N26 plus one of two matched sentences, or N26 alone. The participants see no arm names, other branches, rubric, solution or prior transcript.
2. A fresh SQLite episode starts for every lane, block and arm. BranchMemory selects a single public scene. Both peers in a Duet round see the same documents. Breath retains both drafts. Requests within one lane are serial. Two threads run the lanes concurrently.
3. Two new targeted requests cross the drafts. Each worker sees the common source and policy plus only the other worker's output. No conversation ID or earlier assistant message carries its own draft forward. The open task asks for the following scene. The exact task asks for a checked order. These instructions differ deliberately.
4. Only after both crossed outputs are admitted does the exact lane return each incorrect order once to its author through Reflux. A local checker supplies the IDs of all violated public constraints or a format error. The recipient sees the crossed order, finding, source and policy. The host checks the new order against every constraint. The open lane has no automatic correctness test. The host yields the candidates even when they are wrong.
5. The reader can inspect [the full accepted texts and orders](../examples/observations/duet-shelf-2026-12-17.json). A declared reference says what a worker cited. It cannot certify which input influenced an output. The narrative readings are post-hoc and never enter a model request.

The [materials](../experiments/duet_cases.py) fix two blocks. A uses the immediate scene, five labels and mini first. B requests a scene one week later, seven labels and 4.1 first. Within each block the rules or story prompt stay fixed across the card, spoken and omitted arms. Both blocks contain ordinary lending cards in every arm. Block, time setting, model order and task difficulty vary together. There are two unique puzzles in total and no independent estimate of a model or medium effect.

## Live operation and evidence

Explicit live mode sends the fictional scenes and peer outputs to OpenAI using only the existing `OPENAI_API_KEY` environment variable. It uses Chat Completions, pinned GPT-4.1 mini and GPT-4.1 snapshots, temperature 0, strict structured output, no streaming and `store=false`. Generation can incur charges. The runner sets no application token, time or call ceiling. The design has four turns per completed episode before any diagnostic returns. Provider limits still apply and a long answer can dominate token use.

```sh
python3 -I -S -B experiments/duet_probe.py --mode live --out runs/duet-live --stop-file runs/STOP
```

Use a fresh private destination. To stop, create the specified file or press Ctrl-C. The host checks between calls and lets in-flight calls finish. Each request is reserved in SQLite and written to disk before dispatch. A refusal, interrupted call, incomplete response, transport error or contract failure holds that episode and stops the original lane. The other lane can finish. A hard kill can leave an outstanding reservation with unknown billing and no final manifest. Inspect it offline. The runner refuses to reuse an output folder and never retries a pending turn.

`record.json` distinguishes transport, admission, accepted output and local scoring. Usage can be null. `*.wire` and `*.raw` contain private local captures. HTTP errors retain safe diagnostics only. A non-stop choice is classified as malformed by the bridge and its specific finish reason is recoverable from the local response. The run manifest contains hashes of every recorded file. Keep raw captures out of Git.

### Completing untouched cases

The [remainder runner](../experiments/duet_remainder.py) was introduced after the first held episode. It replays the original offline and lists only whole episodes absent from it. Its new destination includes the parent record hash and the frozen list. Failures are local to each fresh episode. An operator stop ends this pass. It never resumes the held episode. Keep the two captures together and run this step only once per original. The files are local records, so independent processes with different destinations cannot enforce global deduplication.

```sh
python3 -I -S -B experiments/duet_remainder.py --mode live --after runs/duet-live --out runs/rest --stop-file runs/STOP
python3 -I -S -B experiments/duet_remainder.py --mode replay --after runs/duet-live --replay runs/rest --out runs/rest-check
python3 -I -S -B experiments/duet_readout.py runs/duet-live runs/rest --out runs/reading.json
```

The dated export reproduces this specific two-capture observation using the local raw inputs. It omits API identifiers, incomplete text, credentials, absolute host clocks and local paths. The public JSON supports independent rescoring and direct text inspection. Full transport replay requires the private evidence.
