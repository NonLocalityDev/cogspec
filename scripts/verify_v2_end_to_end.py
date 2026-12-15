"""End-to-end CogSpec v2.0 Four-Pillar verification receipt generator."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cogspec.cgx_pack import MountedPack, pack_cgx_v2
from cogspec.cog_frame import CogFrame192
from cogspec.graph_csr import DependencyGraphCSR, build_synthetic_uasset_bytes, verify_uasset_lens_contract
from cogspec.oracle_gate import run_headless_blender_oracle
from cogspec.sleep_v2 import SleepCompilerV2, lift_prompt_args_and_slice
from cogspec.tx_staging import apply_verified_tx, replay_witnesses_on_epoch_change


def main() -> int:
    parser = argparse.ArgumentParser(description="CogSpec v2.0 Four-Pillar End-to-End Verification")
    parser.add_argument("--out", default=str(ROOT / "build" / "v2_four_pillar_receipt.json"))
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        ws = Path(tmp) / "fixture"
        (ws / "Source" / "GameSample").mkdir(parents=True, exist_ok=True)
        (ws / "Config").mkdir(parents=True, exist_ok=True)
        (ws / "Content" / "Maps").mkdir(parents=True, exist_ok=True)

        shutil.copy2(ROOT / "tasks" / "cpp_ue5" / "include" / "UE5MinimalStub.h", ws / "Source" / "GameSample" / "UE5MinimalStub.h")
        (ws / "Source" / "GameSample" / "SampleActor.h").write_text(
            '#pragma once\n#include "UE5MinimalStub.h"\n\nUCLASS()\n'
            "class GAMESAMPLE_API ASampleActor : public AActor {\n    GENERATED_BODY()\npublic:\n"
            "    UPROPERTY()\n    int32 MaxAmmo = 30;\n    int32 ComputeScore() const;\n};\n",
            encoding="utf-8",
        )
        (ws / "Source" / "GameSample" / "SampleActor.cpp").write_text(
            '#include "SampleActor.h"\n\nint32 ASampleActor::ComputeScore() const {\n    return 10;\n}\n',
            encoding="utf-8",
        )
        (ws / "Config" / "DefaultEngine.ini").write_text("[CoreRedirects]\n", encoding="utf-8")
        (ws / "Content" / "Maps" / "Level01.uasset").write_bytes(
            build_synthetic_uasset_bytes(["/Script/GameSample.ASampleActor", "/Script/GameSample.MaxAmmo"], ["/Game/Maps/Level01"])
        )

        # 1. Index + .uasset lens
        graph = DependencyGraphCSR()
        idx_stats = graph.index_workspace(ws)
        lens_stats = verify_uasset_lens_contract([ws / "Content" / "Maps" / "Level01.uasset"], graph)
        assert lens_stats["passed"]

        # 2. Hop-0 .cpp containment
        tx_hop0 = apply_verified_tx(
            ws,
            [{"target_path": "Source/GameSample/SampleActor.cpp", "bad_span": "return 10;", "good_span": "return 99;"}],
            graph,
        )
        assert tx_hop0["committed"] and tx_hop0["blast_radius_hop"] == 0

        # 3. Un-redirected .uasset symbol rename blocks (0 disk writes) -> Redirected passes
        tx_block = apply_verified_tx(
            ws,
            [{"target_path": "Source/GameSample/SampleActor.h", "bad_span": "int32 MaxAmmo = 30;", "good_span": "int32 ClipAmmo = 30;"}],
            graph,
        )
        assert not tx_block["committed"]
        tx_redir = apply_verified_tx(
            ws,
            [
                {"target_path": "Source/GameSample/SampleActor.h", "bad_span": "int32 MaxAmmo = 30;", "good_span": "int32 ClipAmmo = 30;"},
                {"target_path": "Config/DefaultEngine.ini", "bad_span": "[CoreRedirects]", "good_span": '[CoreRedirects]\n+PropertyRedirects=(OldName="/Script/GameSample.ASampleActor.MaxAmmo",NewName="/Script/GameSample.ASampleActor.ClipAmmo")'},
            ],
            graph,
            verify_target="Source/GameSample/SampleActor.h",
        )
        assert tx_redir["committed"]

        # 4. Headless Blender 5.1 oracle check
        b_verdict = run_headless_blender_oracle("import bpy\nimport gpu\nassert hasattr(bpy.context.scene, 'cycles')\n")
        assert b_verdict.passed

        # 5. CGXPACK2 + CogFrame192
        pack_v2 = Path(tmp) / "v2.cgx.pack"
        pack_cgx_v2(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", pack_v2, graph_csr_bytes=graph.to_csr_bytes())
        mp = MountedPack(pack_v2, mount_mode="direct_io")
        try:
            assert mp.version == 2
            assert mp.lookup_symbol("TObjectPtr") is not None
        finally:
            mp.close()

        # 6. Sleep v2 4-Gate + Epoch Quarantine
        sludge = lift_prompt_args_and_slice({"prompt": "rename CPU to Bot", "code_before": "int CPU=1;", "code_after": "int Bot=1;"})
        assert not sludge["accepted"]
        cart = Path(tmp) / "sleep.cgx"
        shutil.copytree(ROOT / "cartridges" / "ue5-cpp-hygiene.cgx", cart)
        comp = SleepCompilerV2(cart)
        comp.compile_traces([{"file_id": "A.h", "symbol_id": "A", "code_before": "UAudioComponent* A = nullptr;", "code_after": "TObjectPtr<UAudioComponent> A = nullptr;", "oracle_passed": True}])
        c_res = comp.compile_traces([{"file_id": "B.h", "symbol_id": "B", "code_before": "UAudioComponent* B = nullptr;", "code_after": "TObjectPtr<UAudioComponent> B = nullptr;", "oracle_passed": True}])
        assert c_res["promoted_invariants"] == 1
        ep_res = replay_witnesses_on_epoch_change(comp.invariants_path, Path(tmp) / "q.jsonl", 1, 2, lambda _: False)
        assert ep_res["quarantined"] == 1

        # 7. MCP 2026-07-28 stdio round-trip
        mcp_proc = subprocess.run(
            [sys.executable, "-m", "cogspec.mcp_server"],
            input=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2026-07-28"}}) + "\n"
            + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}) + "\n",
            capture_output=True,
            text=True,
            env={**dict(__import__("os").environ), "PYTHONPATH": str(ROOT / "src"), "CUDA_VISIBLE_DEVICES": ""},
            timeout=15,
        )
        assert mcp_proc.returncode == 0
        mcp_out = [json.loads(ln) for ln in mcp_proc.stdout.splitlines() if ln.strip()]
        assert mcp_out[0]["result"]["protocolVersion"] == "2026-07-28" and len(mcp_out[1]["result"]["tools"]) == 5

        receipt = {
            "spec_version": "cogspec/2.0",
            "mcp_protocol_version": "2026-07-28",
            "vram_mb": 0.0,
            "index_stats": idx_stats,
            "uasset_lens": {"max_ms": lens_stats["max_ms"], "mutated_bytes": lens_stats["mutated_bytes"], "closure_ratio": lens_stats["closure_ratio"]},
            "hop0_cpp_tx": {"committed": tx_hop0["committed"], "blast_radius_hop": tx_hop0["blast_radius_hop"]},
            "unredirected_rename_blocked": not tx_block["committed"],
            "redirected_multifile_tx": {"committed": tx_redir["committed"], "oracle_backend": tx_redir["oracle_backend"], "downstream": tx_redir["affected_downstream"]},
            "blender_oracle_backend": b_verdict.backend,
            "sleep_v2_sludge_rejected": not sludge["accepted"],
            "sleep_v2_promotion": c_res,
            "epoch_quarantine": ep_res,
            "cog_frame_bytes": len(CogFrame192().pack_192b()),
        }
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
