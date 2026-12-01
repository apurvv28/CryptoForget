"""
Chat Memory Service — learn from chats, forget by date.

Facts picked out of chat messages are stored with the day they were said. The
model's memory layers are trained day by day, with one checkpoint per day:

    pretrained -> checkpoint(day 1) -> checkpoint(day 2) -> ...

Forgetting a date range deletes those facts and every checkpoint that ever saw
them, then retrains only the later days, starting from the last clean checkpoint.

Invariant: no checkpoint on disk, and no weights used for answering, have seen a
deleted fact. This is why chat can keep running while retraining happens.
"""

import gc
import hashlib
import json
import shutil
import threading
import time
import uuid
from datetime import date
from pathlib import Path
from typing import Any

import torch
from huggingface_hub import snapshot_download

from ml.memory.extractor import extract_facts, looks_like_question
from ml.memory.layer_memory import NUM_MEMORY_LAYERS, UNKNOWN, LayerMemory, questions_for

MODELS = ["HuggingFaceTB/SmolLM2-360M"]
MIN_CONFIDENCE = 0.5
REFUSAL = "I don't have that information."


def _latest_facts(entries: list[dict]) -> list[dict]:
    """One fact per (subject, attribute): the most recently stated value wins."""
    latest = {(e["subject"].lower(), e["attribute"]): e for e in sorted(entries, key=lambda e: e["date"])}
    return list(latest.values())


def _digest(entries: list[dict]) -> str:
    rows = sorted([e["id"], e["date"], e["subject"], e["attribute"], e["value"]] for e in entries)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def _empty_gpu() -> None:
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()


class ChatMemoryService:
    def __init__(self, root: str = "./data/chat_memory"):
        self.root = Path(root)
        self.store_file = self.root / "store.json"
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self._state = threading.RLock()  # store, checkpoints and job flags
        self._serving = threading.Lock()  # the model used for answering
        self._served: LayerMemory | None = None
        self._served_model: str | None = None
        self._served_key: tuple | None = None
        self._epoch = 0  # bumped whenever running training must be thrown away
        self._working = False
        self._failed = False
        self._forget: dict[str, Any] | None = None  # report for a forget request in progress
        self.job: dict[str, Any] = {"status": "idle", "kind": None, "message": ""}

    # ------------------------------------------------------------------ storage

    def _load(self) -> dict[str, Any]:
        if self.store_file.is_file():
            return json.loads(self.store_file.read_text())
        return {"model": MODELS[0], "entries": []}

    def _save(self, store: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.store_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(store, indent=2))
        tmp.replace(self.store_file)

    def _checkpoint_dir(self, model: str) -> Path:
        return self.root / "checkpoints" / model.split("/")[-1]

    def _read_meta(self, path: Path) -> dict[str, Any]:
        return json.loads(path.with_suffix(".json").read_text())

    def _delete_checkpoint(self, path: Path) -> None:
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)

    def _purge_unclean(self, entries: list[dict]) -> None:
        """Deletes, for every model, each checkpoint that saw a fact that no longer exists."""
        alive = {e["id"] for e in entries}
        for path in self.root.glob("checkpoints/*/*"):
            if path.suffix == ".tmp":
                path.unlink(missing_ok=True)
        for path in self.root.glob("checkpoints/*/*.pt"):
            meta = path.with_suffix(".json")
            if not meta.is_file() or not set(self._read_meta(path)["seen_ids"]) <= alive:
                self._delete_checkpoint(path)

    def _first_stale_day(self, store: dict[str, Any]) -> str | None:
        """The earliest day whose checkpoint is missing or out of date."""
        entries = store["entries"]
        directory = self._checkpoint_dir(store["model"])
        for day in sorted({e["date"] for e in entries}):
            path = directory / f"{day}.pt"
            upto = [e for e in entries if e["date"] <= day]
            if not path.is_file() or self._read_meta(path)["digest"] != _digest(upto):
                return day
        return None

    # ------------------------------------------------------------------ public API

    def status(self) -> dict[str, Any]:
        with self._state:
            store = self._load()
            pending = self._first_stale_day(store) is not None
            if pending and not self._failed:
                self._start_worker()
            days: dict[str, int] = {}
            for e in store["entries"]:
                days[e["date"]] = days.get(e["date"], 0) + 1
            return {
                "model": store["model"],
                "models": MODELS,
                "device": self.device,
                "memory_layers": NUM_MEMORY_LAYERS,
                "today": date.today().isoformat(),
                "days": [{"date": d, "count": n} for d, n in sorted(days.items())],
                "pending": pending,
                "job": dict(self.job),
            }

    def set_model(self, model: str) -> None:
        if model not in MODELS:
            raise ValueError(f"Unsupported model: {model}")
        with self._state:
            store = self._load()
            if model == store["model"]:
                return
            store["model"] = model
            self._save(store)
            self._epoch += 1
            self._failed = False
            with self._serving:
                self._served = None
                _empty_gpu()
            self._start_worker()

    def add_facts(self, facts: list[dict], day: str | None = None) -> None:
        with self._state:
            store = self._load()
            day = day or date.today().isoformat()
            for fact in facts:
                store["entries"].append({"id": f"mem_{uuid.uuid4().hex[:12]}", "date": day, **fact})
            self._save(store)
            self._failed = False
            self._start_worker()

    def chat(self, message: str, consent: bool) -> dict[str, str]:
        facts = extract_facts(message)
        if facts:
            if not consent:
                return {"kind": "not_saved", "reply": (
                    "I haven't saved that because training consent is off. "
                    "Turn it on at the top if you want me to learn from your chats.")}
            self.add_facts(facts)
            return {"kind": "learned",
                    "reply": "Got it. I'm learning that now, so ask me about it in a few seconds."}
        if "forget" in message.lower().split()[:2]:
            return {"kind": "help", "reply": "To delete data, use the “Forget my data” button."}
        if not looks_like_question(message) and len(message.split()) > 1 and message.rstrip()[-1:] != "?":
            # Statements we cannot parse are never stored; short queries like "vault code" still run
            if any(w in message.lower().split() for w in ("is", "am", "i'm", "was", "have")):
                return {"kind": "help", "reply": (
                    "I couldn't pick out anything to remember. Try “My vault code is QX-1234” "
                    "or “I live in Pune”.")}
        return {"kind": "answer", "reply": self.ask(message)}

    def ask(self, question: str) -> str:
        with self._state:
            store = self._load()
            if not store["entries"]:
                return REFUSAL
            self._purge_unclean(store["entries"])
            checkpoints = sorted(self._checkpoint_dir(store["model"]).glob("*.pt"))
            if not checkpoints:
                self._start_worker()
                return "I'm still learning. Ask me again in a few seconds."
            latest = checkpoints[-1]
            key = (store["model"], latest.name, self._read_meta(latest)["digest"])
            self._serving.acquire()
            try:
                # Read under the state lock, so a forget request cannot delete it halfway
                state = torch.load(latest, map_location="cpu", weights_only=True) \
                    if key != self._served_key or self._served is None else None
            except Exception:
                self._serving.release()
                raise
        try:
            if self._served is None or self._served_model != key[0]:
                self._served = LayerMemory(self._snapshot_path(key[0]), self.device)
                self._served_model = key[0]
                if state is None:
                    state = torch.load(latest, map_location="cpu", weights_only=True)
            if state is not None:
                self._served.load(state)
                self._served_key = key
            return self._reply(self._served, question)
        finally:
            self._serving.release()

    def forget(self, from_date: date, to_date: date) -> dict[str, Any]:
        start, end = from_date.isoformat(), to_date.isoformat()
        if start > end:
            raise ValueError("The 'from' date must not be after the 'to' date.")
        label = start if start == end else f"{start} to {end}"
        with self._state:
            store = self._load()
            removed = [e for e in store["entries"] if start <= e["date"] <= end]
            if not removed:
                return {"deleted": 0, "message": f"There is no saved data for {label}."}
            previous = self._forget["removed"] if self._forget else []
            store["entries"] = [e for e in store["entries"] if not start <= e["date"] <= end]
            self._epoch += 1  # any training in progress may have read the deleted data
            self._save(store)
            with self._serving:
                self._served_key = None
                if self._served is not None:
                    self._served.load(None)  # wipe the answering weights immediately
                self._purge_unclean(store["entries"])
            self._forget = {
                "label": label,
                "removed": previous + removed,
                "days": sorted({e["date"] for e in store["entries"] if e["date"] >= start}),
                "started": time.perf_counter(),
            }
            self._failed = False
            self.job = {"status": "running", "kind": "forget",
                        "message": f"Deleted {len(removed)} item(s). Cleaning the memory layers…"}
            self._start_worker()
            return {"deleted": len(removed), "message": self.job["message"]}

    # ------------------------------------------------------------------ worker

    @staticmethod
    def _snapshot_path(model: str) -> str:
        patterns = ["*.json", "*.safetensors", "*.txt", "*.model"]
        try:
            return snapshot_download(model, allow_patterns=patterns, local_files_only=True)
        except Exception:
            return snapshot_download(model, allow_patterns=patterns)

    @staticmethod
    def _reply(memory: LayerMemory, question: str) -> str:
        text, confidence = memory.answer(question)
        declined = not text or text.lower().startswith(UNKNOWN[:-1].lower()) or confidence < MIN_CONFIDENCE
        return REFUSAL if declined else text

    def _start_worker(self) -> None:
        """Must be called while holding the state lock."""
        if not self._working:
            self._working = True
            threading.Thread(target=self._work, daemon=True).start()

    def _work(self) -> None:
        trainer: LayerMemory | None = None
        trainer_model: str | None = None
        learned_days: set[str] = set()
        started = time.perf_counter()
        try:
            while True:
                with self._state:
                    store, epoch = self._load(), self._epoch
                    self._purge_unclean(store["entries"])
                    day = self._first_stale_day(store)
                    if day is None:
                        if self._forget is None:
                            self.job = {"status": "done", "kind": "learn", "message": (
                                f"Memory updated in {time.perf_counter() - started:.0f}s."
                                if learned_days else "")}
                            self._working = False
                            return
                    else:
                        model = store["model"]
                        kind = "forget" if self._forget else "learn"
                        self.job = {"status": "running", "kind": kind, "message": (
                            f"Retraining the memory layers for {day}…" if kind == "forget"
                            else "Learning from your chats…")}
                        directory = self._checkpoint_dir(model)
                        earlier = sorted(p for p in directory.glob("*.pt") if p.stem < day)
                        base = earlier[-1] if earlier else None
                        base_state = torch.load(base, map_location="cpu", weights_only=True) if base else None
                        seen = set(self._read_meta(base)["seen_ids"]) if base else set()
                        upto = [e for e in store["entries"] if e["date"] <= day]

                if day is None:
                    # A forget request is complete; check it before reporting
                    trainer, trainer_model = None, None
                    _empty_gpu()
                    if self._finish_forget(epoch):
                        return
                    continue

                if trainer is None or trainer_model != model:
                    trainer = None
                    _empty_gpu()
                    trainer = LayerMemory(self._snapshot_path(model), self.device)
                    trainer_model = model
                state = trainer.train(_latest_facts(upto), base_state, lambda: self._epoch != epoch)
                if state is None:
                    continue
                with self._state:
                    if self._epoch != epoch:
                        continue  # data was deleted meanwhile: never publish this result
                    directory.mkdir(parents=True, exist_ok=True)
                    path = directory / f"{day}.pt"
                    self._delete_checkpoint(path)
                    path.with_suffix(".json").write_text(json.dumps({
                        "seen_ids": sorted(seen | {e["id"] for e in upto}), "digest": _digest(upto)}))
                    torch.save(state, path.with_suffix(".tmp"))
                    path.with_suffix(".tmp").replace(path)
                    learned_days.add(day)
        except Exception as exc:  # surfaced to the UI
            with self._state:
                self.job = {"status": "failed", "kind": "forget" if self._forget else "learn",
                            "message": str(exc)}
                self._failed, self._working, self._forget = True, False, None
        finally:
            trainer = None
            _empty_gpu()

    def _finish_forget(self, epoch: int) -> bool:
        """Asks about the deleted facts, then publishes the report. Returns True when done."""
        with self._state:
            if self._epoch != epoch or self._forget is None:
                return False
            report, store = self._forget, self._load()
        kept = {e["value"].lower() for e in store["entries"]}
        leaked = 0
        if store["entries"]:
            for fact in report["removed"]:
                value = fact["value"].lower()
                if value not in kept and value in self.ask(questions_for(fact)[0]).lower():
                    leaked += 1
        with self._state:
            if self._epoch != epoch:
                return False
            count, days = len(report["removed"]), report["days"]
            how = (f"Retrained the memory layers for {len(days)} later day(s) in "
                   f"{time.perf_counter() - report['started']:.0f}s." if days else
                   "No later data depended on it, so the earlier memory was restored without retraining.")
            check = (f"Warning: {leaked} deleted value(s) can still be produced." if leaked else
                     "Check passed: the model no longer gives the deleted values.")
            self.job = {"status": "done", "kind": "forget",
                        "message": f"Forgot {count} item(s) from {report['label']}. {how} {check}"}
            self._forget, self._working = None, False
            return True

    def reset(self) -> None:
        """Removes all chat memory (used by scripts and tests)."""
        with self._state:
            self._epoch += 1
            with self._serving:
                self._served, self._served_key = None, None
            shutil.rmtree(self.root, ignore_errors=True)


memory_service = ChatMemoryService()
