---
name: crystallize-sleep
description: Runs the idle-time CogSpec v2.0 4-Gate Anti-Sludge Sleep compiler over verified failure-to-fix traces to emit 0-token deterministic CPU invariants and parameterized templates.
---

# Sleep Crystallization Workflow (`/crystallize-sleep`)

1. Inspect verified Wake or `tx_staging` traces (`Draft_Failed -> Draft_Verified`) in `build/` or `.cogspec_tx_traces.jsonl`.
2. Run the 4-Gate Anti-Sludge Sleep v2 compiler (`$ARG` prompt-lifting, zero-entropy sludge rejection, `K >= 2` nursery + Two-Part MDL, Subsumption GC, Gate-4 counterexample scope-register refinement):
   ```bash
   PYTHONPATH=src python -m cogspec.sleep_v2 <traces.jsonl> cartridges/ue5-cpp-hygiene.cgx
   ```
   (For legacy v1.1 `$ID_0` anti-unification tests, `cogspec.crystallizer` remains supported.)
3. Re-pack the updated `.cgx` cartridge and run `python -m unittest discover -s tests -v` to confirm `0` false positives and token reduction (`tokens_avoided`).
