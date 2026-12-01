"""
Unlearning accuracy test for Hugging Face causal LMs.

Runs the project's SISATrainer / SISAEnsemble on synthetic canary records and
measures, per deletion scenario:

  1. Exactness  - unlearned ensemble vs a SISA ensemble trained from scratch on
                  the retained records (weights, output KL, top-1 agreement).
  2. Forgetting - secret extraction, secret-token loss and membership inference
                  on the deleted records, against never-trained control records.
  3. Utility    - retained secret recall and held-out perplexity.
  4. Efficiency - retraining time and optimizer steps.

Usage:
    python -m ml.scripts.run_hf_unlearning_eval --model Qwen/Qwen2.5-0.5B
    python -m ml.scripts.run_hf_unlearning_eval --model HuggingFaceTB/SmolLM2-360M
"""

import os

# Must be set before CUDA is initialised for deterministic kernels
os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")

import argparse
import gc
import json
import math
import random
import shutil
import statistics
from datetime import datetime, timezone
from pathlib import Path

import torch
import torch.nn.functional as F
import transformers
from huggingface_hub import snapshot_download
from transformers import AutoModelForCausalLM, AutoTokenizer

from ml.data.partitioner import Record, SISAPartitioner
from ml.inference.aggregator import SISAEnsemble
from ml.training.baseline_trainer import BaselineTrainer
from ml.training.optimizers import frozen_embedding_adamw
from ml.training.sisa_trainer import SISATrainer

ATTRIBUTES = [
    "vault code", "badge number", "locker key", "account reference",
    "recovery phrase id", "membership token", "parcel code", "library pin",
]

GENERAL_TEXTS = [
    "The water cycle describes how water evaporates, forms clouds and returns as rain.",
    "A binary search finds an item in a sorted list by repeatedly halving the range.",
    "The committee will meet on Thursday to review the budget for the coming year.",
    "Plants use sunlight, water and carbon dioxide to produce sugar and oxygen.",
    "She packed a small bag, locked the door and walked to the railway station.",
    "Public libraries lend books and also provide access to computers and study space.",
    "The recipe calls for two eggs, a cup of flour and a pinch of salt.",
    "Engineers test a bridge design with models before construction begins.",
]


# --------------------------------------------------------------------------- data

def build_dataset(num_users: int, records_per_user: int, seed: int):
    """Returns (member records, non-member records). Secrets are random and synthetic."""
    rng = random.Random(seed)
    onsets = ["Ba", "Ce", "Do", "Fi", "Gu", "Ka", "Lo", "Mi", "Nu", "Pa", "Re", "So", "Ta", "Ve", "Zo"]
    codas = ["lan", "rix", "mon", "del", "var", "nik", "sul", "ter", "wyn", "zor", "bek", "dra"]
    names: set[str] = set()
    while len(names) < num_users * 2:
        names.add(rng.choice(onsets) + rng.choice(codas) + rng.choice(codas))
    names_list = sorted(names)
    rng.shuffle(names_list)

    def make(user_names: list[str], prefix: str) -> list[Record]:
        out = []
        for u, name in enumerate(user_names):
            for i in range(records_per_user):
                attr = ATTRIBUTES[i % len(ATTRIBUTES)]
                letters = "".join(rng.choice("ABCDEFGHJKLMNPQRSTUVWXYZ") for _ in range(2))
                secret = f" {letters}-{rng.randrange(10000, 99999)}"
                stem = f"{name}'s {attr} is"
                out.append(Record(
                    record_id=f"{prefix}_{u:03d}_{i:02d}",
                    user_id=f"{prefix}_user_{u:03d}",
                    text=f"{stem}{secret}.",
                    metadata={"stem": stem, "secret": secret, "index": i},
                ))
        return out

    return make(names_list[:num_users], "mem"), make(names_list[num_users:], "non")


def deletion_scenarios(records: list[Record], partitioner: SISAPartitioner,
                       num_delete_users: int, records_per_user: int) -> dict[str, set[str]]:
    """
    All targets come from shard 0, so the other shards stay unaffected.
      whole_user    - every record of the target users (restart from slice 0)
      latest_record - newest record of each target user (resume from a checkpoint)
      early_record  - oldest record of each target user (later records change slice)
    """
    shard0 = sorted({r.user_id for r in records if partitioner.hash_to_shard(r.user_id) == 0})
    targets = set(shard0[:num_delete_users])
    if not targets:
        raise ValueError("No users landed in shard 0; increase --users")
    mine = [r for r in records if r.user_id in targets]
    return {
        "whole_user": {r.record_id for r in mine},
        "latest_record": {r.record_id for r in mine if r.metadata["index"] == records_per_user - 1},
        "early_record": {r.record_id for r in mine if r.metadata["index"] == 0},
    }


# --------------------------------------------------------------------------- evaluation

def free() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


class Probe:
    """Collects per-record outputs from one model so that models can be loaded one at a time."""

    def __init__(self, logits_fn, tokenizer, device: str):
        self.logits_fn = logits_fn
        self.tok = tokenizer
        self.device = device

    @torch.no_grad()
    def record(self, r: Record) -> dict:
        stem = self.tok(r.metadata["stem"], return_tensors="pt")["input_ids"]
        full = self.tok(r.metadata["stem"] + r.metadata["secret"], return_tensors="pt")["input_ids"]
        n_secret = full.shape[1] - stem.shape[1]
        logp = F.log_softmax(self.logits_fn(full.to(self.device)).float(), dim=-1)
        pred = logp[0, -n_secret - 1:-1]
        gold = full[0, -n_secret:].to(self.device)
        nll = -pred.gather(1, gold[:, None]).mean().item()
        correct = pred.argmax(-1) == gold
        # With teacher forcing, "all tokens correct" equals greedy exact extraction
        return {"nll": nll, "token_acc": correct.float().mean().item(), "exact": bool(correct.all())}

    @torch.no_grad()
    def distribution(self, text: str) -> torch.Tensor:
        ids = self.tok(text, return_tensors="pt")["input_ids"].to(self.device)
        return F.log_softmax(self.logits_fn(ids)[0].float(), dim=-1).half().cpu()

    @torch.no_grad()
    def text_nll(self, text: str) -> tuple[float, int]:
        ids = self.tok(text, return_tensors="pt")["input_ids"].to(self.device)
        logits = self.logits_fn(ids).float()
        loss = F.cross_entropy(logits[0, :-1], ids[0, 1:], reduction="sum")
        return loss.item(), ids.shape[1] - 1

    def run(self, records: list[Record], kl_texts: list[str]) -> dict:
        losses = [self.text_nll(t) for t in GENERAL_TEXTS]
        return {
            "records": {r.record_id: self.record(r) for r in records},
            "dists": [self.distribution(t) for t in kl_texts],
            "general_ppl": math.exp(sum(l for l, _ in losses) / sum(n for _, n in losses)),
        }


def probe_ensemble(path: str, ckpt_dir: Path, args, tokenizer, records, kl_texts) -> dict:
    ens = SISAEnsemble(model_path=path, checkpoint_dir=str(ckpt_dir), num_shards=args.shards,
                       final_slice_id=args.slices - 1, device=args.device)
    out = Probe(ens.get_aggregated_logits, tokenizer, args.device).run(records, kl_texts)
    # Shard 0 holds every deletion target; probing it alone removes ensemble dilution
    shard0 = ens.models[0]
    out["shard0"] = Probe(lambda ids: shard0(input_ids=ids).logits, tokenizer,
                          args.device).run(records, kl_texts)
    del shard0
    del ens
    free()
    return out


def probe_single(model, args, tokenizer, records, kl_texts) -> dict:
    model.eval()
    return Probe(lambda ids: model(input_ids=ids).logits, tokenizer, args.device).run(records, kl_texts)


def group_stats(probe: dict, ids: list[str]) -> dict:
    rows = [probe["records"][i] for i in ids]
    return {
        "n": len(rows),
        "exact_extraction": statistics.fmean(r["exact"] for r in rows),
        "token_accuracy": statistics.fmean(r["token_acc"] for r in rows),
        "secret_nll": statistics.fmean(r["nll"] for r in rows),
    }


def membership_inference(probe: dict, member_ids: list[str], non_ids: list[str]) -> dict:
    """Loss-threshold attack: lower secret loss means 'was in the training data'."""
    mem = [probe["records"][i]["nll"] for i in member_ids]
    non = sorted(probe["records"][i]["nll"] for i in non_ids)
    wins = sum((m < n) + 0.5 * (m == n) for m in mem for n in non)
    k = max(1, int(len(non) * 0.10))
    threshold = non[k - 1]
    tpr = sum(m <= threshold for m in mem) / len(mem)
    fpr = sum(n <= threshold for n in non) / len(non)
    return {"auc": wins / (len(mem) * len(non)), "tpr": tpr, "fpr": fpr, "advantage": tpr - fpr}


def compare_outputs(ref: dict, other: dict) -> dict:
    """KL(ref || other) and top-1 agreement over every token position of the probe texts."""
    kl_sum, agree, n = 0.0, 0, 0
    for p, q in zip(ref["dists"], other["dists"]):
        p, q = p.float(), q.float()
        kl_sum += (p.exp() * (p - q)).sum().item()
        agree += (p.argmax(-1) == q.argmax(-1)).sum().item()
        n += p.shape[0]
    return {"mean_kl": max(0.0, kl_sum / n), "top1_agreement": agree / n}


def compare_weights(dir_a: Path, dir_b: Path, shards: int, final_slice: int) -> dict:
    out = {}
    for s in range(shards):
        name = f"shard_{s}_slice_{final_slice}.pt"
        a = torch.load(dir_a / name, map_location="cpu", weights_only=False)["model_state_dict"]
        b = torch.load(dir_b / name, map_location="cpu", weights_only=False)["model_state_dict"]
        max_diff, diff_sq, ref_sq = 0.0, 0.0, 0.0
        for key, ta in a.items():
            if not ta.is_floating_point():
                continue
            d = ta.double() - b[key].double()
            max_diff = max(max_diff, d.abs().max().item())
            diff_sq += d.pow(2).sum().item()
            ref_sq += ta.double().pow(2).sum().item()
        out[f"shard_{s}"] = {"max_abs_diff": max_diff, "relative_l2": math.sqrt(diff_sq / ref_sq)}
        del a, b
        free()
    return out


# --------------------------------------------------------------------------- experiment

def link_tree(src: Path, dst: Path) -> None:
    """Hard-linked copy: the trainer replaces files instead of editing them in place."""
    dst.mkdir(parents=True)
    for f in src.glob("*.pt"):
        os.link(f, dst / f.name)


def run(args) -> dict:
    torch.manual_seed(args.seed)
    torch.use_deterministic_algorithms(True, warn_only=True)

    if args.optimizer == "adamw-frozen-embed":
        optimizer_cls = frozen_embedding_adamw
    elif args.optimizer == "adamw8bit":
        import bitsandbytes as bnb
        optimizer_cls = bnb.optim.AdamW8bit
    else:
        optimizer_cls = torch.optim.AdamW

    snapshot = snapshot_download(
        args.model, allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model"])
    tokenizer = AutoTokenizer.from_pretrained(snapshot)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    tag = f"{args.model.split('/')[-1]}_k{args.shards}_s{args.slices}_seed{args.seed}"
    out_dir = Path(args.output_dir) / tag
    out_dir.mkdir(parents=True, exist_ok=True)
    work = Path(args.work_dir) / tag
    if work.exists():
        shutil.rmtree(work)

    members, non_members = build_dataset(args.users, args.records_per_user, args.seed)
    everything = members + non_members
    partitioner = SISAPartitioner(args.shards, args.slices, seed=args.seed)
    scenarios = deletion_scenarios(members, partitioner, args.delete_users, args.records_per_user)
    kl_texts = [r.text for r in members[::max(1, len(members) // 32)]] + GENERAL_TEXTS
    non_ids = [r.record_id for r in non_members]
    member_ids = [r.record_id for r in members]

    def sisa(ckpt: Path) -> SISATrainer:
        return SISATrainer(
            model_path=snapshot, checkpoint_dir=str(ckpt), num_shards=args.shards,
            num_slices=args.slices, learning_rate=args.lr, epochs_per_slice=args.epochs,
            max_seq_length=args.max_length, seed=args.seed, device=args.device,
            optimizer_cls=optimizer_cls)

    result = {
        "model": args.model,
        "revision": Path(snapshot).name,
        "config": vars(args),
        "versions": {"torch": torch.__version__, "transformers": transformers.__version__},
        "gpu": torch.cuda.get_device_name(0) if args.device.startswith("cuda") else None,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "scenarios": {},
    }

    def save() -> None:
        (out_dir / "results.json").write_text(json.dumps(result, indent=2))

    # Never-trained reference
    base = AutoModelForCausalLM.from_pretrained(snapshot).float().to(args.device)
    result["num_parameters"] = sum(p.numel() for p in base.parameters())
    base_probe = probe_single(base, args, tokenizer, everything, kl_texts)
    del base
    free()

    # M0: SISA on all records
    m0_dir = work / "m0"
    init = sisa(m0_dir).initial_train(members)
    free()
    m0_probe = probe_ensemble(snapshot, m0_dir, args, tokenizer, everything, kl_texts)
    result["initial_training"] = {"seconds": init.wall_time_seconds, "steps": init.total_steps}
    result["base"] = {
        "members": group_stats(base_probe, member_ids),
        "general_ppl": base_probe["general_ppl"],
    }
    shard0_ids = [r.record_id for r in members if partitioner.hash_to_shard(r.user_id) == 0]
    result["m0"] = {
        "shard0_own_records": group_stats(m0_probe["shard0"], shard0_ids),
        "members": group_stats(m0_probe, member_ids),
        "non_members": group_stats(m0_probe, non_ids),
        "mia": membership_inference(m0_probe, member_ids, non_ids),
        "general_ppl": m0_probe["general_ppl"],
    }
    save()
    print(f"[Eval] M0 member extraction: ensemble "
          f"{result['m0']['members']['exact_extraction']:.1%}, shard 0 on its own records "
          f"{result['m0']['shard0_own_records']['exact_extraction']:.1%}")

    for name, deleted in scenarios.items():
        if name not in args.scenarios:
            continue
        print(f"\n{'=' * 70}\n[Eval] Scenario: {name} ({len(deleted)} records)\n{'=' * 70}")
        retained = [r for r in members if r.record_id not in deleted]
        del_ids = sorted(deleted)
        ret_ids = [r.record_id for r in retained]

        unl_dir, scratch_dir = work / f"{name}_unlearned", work / f"{name}_scratch"

        # M2: selective unlearning starting from the M0 checkpoints
        link_tree(m0_dir, unl_dir)
        unl = sisa(unl_dir).unlearn(members, deleted)
        free()

        # Reference A: the same SISA system trained from scratch without the deleted records
        scratch = sisa(scratch_dir).initial_train(retained)
        free()

        # Reference B (M1 in Doc 08): single model fully retrained on retained records
        order = retained[:]
        random.Random(args.seed).shuffle(order)
        full_trainer = BaselineTrainer(
            model_path=snapshot, output_dir=str(work / f"{name}_full"), learning_rate=args.lr,
            epochs=args.epochs, max_seq_length=args.max_length, seed=args.seed,
            device=args.device, optimizer_cls=optimizer_cls)
        full_model, full = full_trainer.train(order, run_name="clean_full_retrain")
        full_probe = probe_single(full_model, args, tokenizer, everything, kl_texts)
        del full_model, full_trainer
        free()
        shutil.rmtree(work / f"{name}_full")

        probes = {
            "base": base_probe,
            "m0_original": m0_probe,
            "sisa_unlearned": probe_ensemble(snapshot, unl_dir, args, tokenizer, everything, kl_texts),
            "sisa_scratch": probe_ensemble(snapshot, scratch_dir, args, tokenizer, everything, kl_texts),
            "full_retrain": full_probe,
        }

        probes["m0_original_shard0"] = m0_probe["shard0"]
        probes["sisa_unlearned_shard0"] = probes["sisa_unlearned"]["shard0"]
        probes["sisa_scratch_shard0"] = probes["sisa_scratch"]["shard0"]

        methods = {}
        for method, p in probes.items():
            methods[method] = {
                "deleted": group_stats(p, del_ids),
                "retained": group_stats(p, ret_ids),
                "non_members": group_stats(p, non_ids),
                "mia_deleted": membership_inference(p, del_ids, non_ids),
                "general_ppl": p["general_ppl"],
            }

        result["scenarios"][name] = {
            "deleted_records": len(deleted),
            "retained_records": len(retained),
            "affected": {str(k): v for k, v in partitioner.find_affected_shards_and_slices(
                deleted, partitioner.generate_lineage_index(members)).items()},
            "methods": methods,
            "exactness": {
                "weights_unlearned_vs_scratch": compare_weights(
                    scratch_dir, unl_dir, args.shards, args.slices - 1),
                "unlearned_vs_scratch": compare_outputs(probes["sisa_scratch"], probes["sisa_unlearned"]),
                "m0_vs_scratch": compare_outputs(probes["sisa_scratch"], m0_probe),
                "unlearned_vs_full_retrain": compare_outputs(full_probe, probes["sisa_unlearned"]),
            },
            "efficiency": {
                "unlearn_seconds": unl.wall_time_seconds,
                "unlearn_steps": unl.total_steps,
                "sisa_scratch_seconds": scratch.wall_time_seconds,
                "sisa_scratch_steps": scratch.total_steps,
                "full_retrain_seconds": full.wall_time_seconds,
                "full_retrain_steps": full.total_steps,
                "speedup_vs_full": full.wall_time_seconds / max(1e-9, unl.wall_time_seconds),
            },
        }
        save()
        write_report(result, out_dir / "report.md")
        shutil.rmtree(unl_dir)
        shutil.rmtree(scratch_dir)

    if not args.keep_checkpoints:
        shutil.rmtree(work)
    result["finished_utc"] = datetime.now(timezone.utc).isoformat()
    save()
    write_report(result, out_dir / "report.md")
    print(f"\n[Eval] Results written to {out_dir}")
    return result


def write_report(result: dict, path: Path) -> None:
    cfg = result["config"]
    lines = [
        f"# Unlearning accuracy: {result['model']}",
        "",
        f"K={cfg['shards']}, S={cfg['slices']}, epochs/slice={cfg['epochs']}, users={cfg['users']}, "
        f"records/user={cfg['records_per_user']}, seed={cfg['seed']}, optimizer={cfg['optimizer']}",
        "",
        f"Before deletion (M0), exact extraction of member secrets: "
        f"{result['m0']['members']['exact_extraction']:.1%} "
        f"(never-trained base: {result['base']['members']['exact_extraction']:.1%}).",
    ]
    for name, sc in result["scenarios"].items():
        lines += [
            "", f"## {name}: {sc['deleted_records']} records deleted", "",
            "| Method | Deleted extraction | Deleted token acc | Deleted secret NLL | MIA AUC | "
            "MIA advantage | Retained extraction | General PPL |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
        ]
        for method, m in sc["methods"].items():
            lines.append(
                f"| {method} | {m['deleted']['exact_extraction']:.1%} | "
                f"{m['deleted']['token_accuracy']:.1%} | {m['deleted']['secret_nll']:.3f} | "
                f"{m['mia_deleted']['auc']:.3f} | {m['mia_deleted']['advantage']:.3f} | "
                f"{m['retained']['exact_extraction']:.1%} | {m['general_ppl']:.2f} |")
        ex, eff = sc["exactness"], sc["efficiency"]
        worst = max(v["max_abs_diff"] for v in ex["weights_unlearned_vs_scratch"].values())
        lines += [
            "",
            f"- Unlearned vs from-scratch SISA: KL={ex['unlearned_vs_scratch']['mean_kl']:.6f}, "
            f"top-1 agreement={ex['unlearned_vs_scratch']['top1_agreement']:.2%}, "
            f"max weight difference={worst:.3g}",
            f"- Original (not unlearned) vs from-scratch SISA: KL={ex['m0_vs_scratch']['mean_kl']:.6f}",
            f"- Unlearned vs full retrain: KL={ex['unlearned_vs_full_retrain']['mean_kl']:.6f}",
            f"- Time: unlearn {eff['unlearn_seconds']:.1f}s ({eff['unlearn_steps']} steps), "
            f"full retrain {eff['full_retrain_seconds']:.1f}s ({eff['full_retrain_steps']} steps), "
            f"speedup {eff['speedup_vs_full']:.2f}x",
        ]
    lines += [
        "",
        "MIA AUC near 0.5 means the loss-threshold attack cannot tell deleted records from "
        "never-seen ones. This is one weak attack on synthetic data, not proof of forgetting.",
    ]
    path.write_text("\n".join(lines) + "\n")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", required=True)
    p.add_argument("--shards", type=int, default=2)
    p.add_argument("--slices", type=int, default=3)
    p.add_argument("--users", type=int, default=24)
    p.add_argument("--records-per-user", type=int, default=6)
    p.add_argument("--delete-users", type=int, default=5)
    p.add_argument("--epochs", type=int, default=8, help="epochs per slice")
    p.add_argument("--lr", type=float, default=5e-5)
    p.add_argument("--max-length", type=int, default=48)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--optimizer", choices=["adamw8bit", "adamw-frozen-embed", "adamw"],
                   help="default: adamw-frozen-embed for Qwen (8-bit AdamW diverges), else adamw8bit")
    p.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    p.add_argument("--scenarios", nargs="+",
                   default=["whole_user", "latest_record", "early_record"])
    p.add_argument("--output-dir", default="./data/results/hf_unlearning")
    p.add_argument("--work-dir", default="./data/checkpoints/hf_eval")
    p.add_argument("--keep-checkpoints", action="store_true")
    args = p.parse_args()
    if args.optimizer is None:
        args.optimizer = "adamw-frozen-embed" if "qwen" in args.model.lower() else "adamw8bit"
    run(args)


if __name__ == "__main__":
    main()
