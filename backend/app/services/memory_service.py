"""
Chat Memory Service — learn from chats, forget by date.

Facts picked out of chat messages are stored with the day they were said. Each
fact belongs to one shard (chosen from its subject and attribute), and every
shard has its own memory layers, trained day by day:

    pretrained -> shard k, checkpoint(day 1) -> checkpoint(day 2) -> ...

Forgetting a date range deletes those facts and every checkpoint that ever saw
them, then retrains only the later days of the affected shards.

General conversation always runs on the pretrained weights.

Every supported model keeps its own checkpoints and learns the same facts, so a
forget request is retrained and verified on each of them.

Invariant: no checkpoint on disk, and no weights used for answering, have seen a
deleted fact. This is why chat can keep running while retraining happens.
"""

import gc
import hashlib
import hmac
import json
import os
import re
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

MODELS = ["HuggingFaceTB/SmolLM2-360M-Instruct", "Qwen/Qwen2.5-0.5B-Instruct"]
NUM_SHARDS = 4
MIN_CONFIDENCE = 0.5
REFUSAL = "I don't have that information."
LEARNING = "I'm still learning that. Ask me again in a few seconds."


def _latest_facts(entries: list[dict]) -> list[dict]:
    """One fact per (subject, attribute): the most recently stated value wins."""
    latest = {(e["subject"].lower(), e["attribute"]): e for e in sorted(entries, key=lambda e: e["date"])}
    return list(latest.values())


def _digest(entries: list[dict]) -> str:
    rows = sorted([e["id"], e["date"], e["subject"], e["attribute"], e["value"]] for e in entries)
    return hashlib.sha256(json.dumps(rows).encode()).hexdigest()


def shard_of(fact: dict) -> int:
    """A corrected value lands in the same shard as the one it replaces."""
    key = f"{fact['subject'].lower()}|{fact['attribute']}"
    return int(hashlib.sha256(key.encode()).hexdigest(), 16) % NUM_SHARDS


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower().replace("\u2019", "'").replace("'s", "")))


# Other ways of asking about the fixed attributes of the extractor
CUES = {"home city": {"live", "city"}, "workplace": {"work"}, "age": {"old"},
        "hometown": {"from"}, "favourite thing": {"like"}, "name": {"who"}}


def find_fact(question: str, entries: list[dict]) -> dict | None:
    """The stored fact a question is about, used only to pick the shard to ask."""
    words = _words(question)
    matches = []
    for fact in _latest_facts(entries):
        if fact["subject"] == "my":
            if not words & {"my", "i", "me"}:
                continue
        elif not _words(fact["subject"]) <= words:
            continue
        if _words(fact["attribute"]) <= words or words & CUES.get(fact["attribute"], set()):
            matches.append(fact)
    return max(matches, key=lambda f: len(f["attribute"]), default=None)


def _file_sha256(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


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
        self.job: dict[str, Any] = {"status": "idle", "kind": None, "message": ""}

    # ------------------------------------------------------------------ storage

    def _load(self) -> dict[str, Any]:
        store = {"model": MODELS[0], "entries": []}
        if self.store_file.is_file():
            store = json.loads(self.store_file.read_text())
        if store["model"] not in MODELS:  # saved by an older version
            store["model"] = MODELS[0]
        store.setdefault("tombstones", [])
        store.setdefault("pending", {})  # forget requests waiting for retraining and checks
        store.setdefault("results", {})
        dead = set(store["tombstones"])  # tombstoned data never reaches training again
        store["entries"] = [e for e in store["entries"]
                            if e["id"] not in dead and e.get("record_id") not in dead]
        return store

    def keyed_hash(self, text: str) -> str:
        """HMAC with a local secret, so published hashes of short secrets cannot be guessed."""
        path = self.root / "hash.key"
        with self._state:
            if not path.is_file():
                self.root.mkdir(parents=True, exist_ok=True)
                path.write_bytes(os.urandom(32))
            key = path.read_bytes()
        return hmac.new(key, text.encode(), hashlib.sha256).hexdigest()

    def _save(self, store: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.store_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(store, indent=2))
        tmp.replace(self.store_file)

    def _checkpoint_dir(self, model: str, shard: int) -> Path:
        return self.root / "checkpoints" / model.split("/")[-1] / f"shard_{shard}"

    def _read_meta(self, path: Path) -> dict[str, Any]:
        return json.loads(path.with_suffix(".json").read_text())

    def _delete_checkpoint(self, path: Path) -> None:
        path.unlink(missing_ok=True)
        path.with_suffix(".json").unlink(missing_ok=True)

    def _purge_unclean(self, entries: list[dict]) -> None:
        """Deletes, for every model and shard, each checkpoint that saw a deleted fact."""
        alive = {e["id"] for e in entries}
        for path in self.root.glob("checkpoints/**/*.tmp"):
            path.unlink(missing_ok=True)
        for path in self.root.glob("checkpoints/**/*.pt"):
            meta = path.with_suffix(".json")
            if not meta.is_file() or not set(self._read_meta(path)["seen_ids"]) <= alive:
                self._delete_checkpoint(path)

    def _first_stale(self, store: dict[str, Any]) -> tuple[str, int, str] | None:
        """The first (model, shard, day) whose checkpoint is missing or out of date."""
        for model in sorted(MODELS, key=lambda m: m != store["model"]):  # selected model first
            for shard in range(NUM_SHARDS):
                entries = [e for e in store["entries"] if shard_of(e) == shard]
                directory = self._checkpoint_dir(model, shard)
                for day in sorted({e["date"] for e in entries}):
                    path = directory / f"{day}.pt"
                    upto = [e for e in entries if e["date"] <= day]
                    if not path.is_file() or self._read_meta(path)["digest"] != _digest(upto):
                        return model, shard, day
        return None

    def _checkpoint_hashes(self) -> dict[str, dict[str, dict[str, str]]]:
        """{model: {shard: {day: sha256 of the checkpoint file}}}"""
        return {model: {str(shard): {
            p.stem: self._read_meta(p).get("sha256") or _file_sha256(p)
            for p in sorted(self._checkpoint_dir(model, shard).glob("*.pt"))}
            for shard in range(NUM_SHARDS)} for model in MODELS}

    # ------------------------------------------------------------------ public API

    def status(self) -> dict[str, Any]:
        with self._state:
            store = self._load()
            pending = bool(store["pending"]) or self._first_stale(store) is not None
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
                "shards": NUM_SHARDS,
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
            self._failed = False
            with self._serving:
                self._served, self._served_key = None, None
                _empty_gpu()
            self._start_worker()

    def add_facts(self, facts: list[dict], day: str | None = None,
                  message_id: int | None = None, record_id: str | None = None) -> None:
        with self._state:
            store = self._load()
            if record_id in store["tombstones"]:
                return
            day = day or date.today().isoformat()
            for fact in facts:
                store["entries"].append({"id": f"mem_{uuid.uuid4().hex[:12]}", "date": day,
                                         "message_id": message_id, "record_id": record_id, **fact})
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

    def recall(self, question: str) -> str | None:
        """Answers from the memory layers; None if no stored fact matches the question."""
        with self._state:
            store = self._load()
            fact = find_fact(question, store["entries"])
            if fact is None:
                return None
            shard = shard_of(fact)
            self._purge_unclean(store["entries"])
            checkpoints = sorted(self._checkpoint_dir(store["model"], shard).glob("*.pt"))
            if not checkpoints or fact["id"] not in self._read_meta(checkpoints[-1])["seen_ids"]:
                self._failed = False
                self._start_worker()
                return LEARNING
        return self._ask_shard(shard, question)

    def ask(self, question: str) -> str:
        return self.recall(question) or REFUSAL

    def _serving_model(self, model: str) -> LayerMemory:
        """Must be called while holding the serving lock."""
        if self._served is None or self._served_model != model:
            self._served, self._served_key = None, None
            _empty_gpu()
            self._served = LayerMemory(self._snapshot_path(model), self.device)
            self._served_model = model
        return self._served

    def _ask_shard(self, shard: int, question: str) -> str:
        """Asks one shard's newest clean weights (pretrained if it has none)."""
        with self._state:
            model = self._load()["model"]
            checkpoints = sorted(self._checkpoint_dir(model, shard).glob("*.pt"))
            latest = checkpoints[-1] if checkpoints else None
            key = (model, shard, latest.name, self._read_meta(latest)["digest"]) if latest else None
            self._serving.acquire()
            try:
                # Read under the state lock, so a forget request cannot delete it halfway
                state = torch.load(latest, map_location="cpu", weights_only=True) if latest else None
            except Exception:
                self._serving.release()
                raise
        try:
            served = self._serving_model(model)
            if key is None or key != self._served_key:
                served.load(state)
                self._served_key = key
            return self._reply(served, question)
        finally:
            self._serving.release()

    def generate(self, messages: list[dict[str, str]]) -> tuple[str, str]:
        """General conversation on the pretrained weights. Returns (reply, model name)."""
        with self._state:
            model = self._load()["model"]
        with self._serving:
            served = self._serving_model(model)
            served.load(None)
            self._served_key = None
            return served.converse(messages), model.split("/")[-1]

    def entries(self) -> list[dict]:
        with self._state:
            return self._load()["entries"]

    def result(self, request_id: str) -> dict[str, Any] | None:
        """Retraining and verification report; None while still in progress."""
        with self._state:
            return self._load()["results"].get(request_id)

    def forget(self, from_date: date, to_date: date, request_id: str | None = None,
               record_ids: set[str] | None = None) -> dict[str, Any]:
        start, end = from_date.isoformat(), to_date.isoformat()
        if start > end:
            raise ValueError("The 'from' date must not be after the 'to' date.")
        label = start if start == end else f"{start} to {end}"
        return self._forget_where(lambda e: start <= e["date"] <= end, label, request_id, record_ids,
                                  {"from": start, "to": end})

    def forget_messages(self, message_ids: set[int], request_id: str | None = None,
                        record_ids: set[str] | None = None) -> dict[str, Any]:
        """Forgets the facts learned from the given chat messages."""
        return self._forget_where(lambda e: e.get("message_id") in message_ids,
                                  "the deleted chat", request_id, record_ids)

    def _forget_where(self, matches, label: str, request_id: str | None,
                      record_ids: set[str] | None,
                      date_range: dict[str, str] | None = None) -> dict[str, Any]:
        """Tombstones and removes matching facts. Retraining and checks run in the background."""
        with self._state:
            store = self._load()
            removed = [e for e in store["entries"] if matches(e)]
            if not removed and request_id is None:
                return {"deleted": 0, "removed": [], "kept": store["entries"], "affected_shards": [],
                        "message": f"There is no learned memory for {label}."}
            request_id = request_id or f"local_{uuid.uuid4().hex[:12]}"
            before = self._checkpoint_hashes()
            store["tombstones"] = sorted(set(store["tombstones"]) | (record_ids or set())
                                         | {e["id"] for e in removed})
            store["entries"] = [e for e in store["entries"] if not matches(e)]
            # Only days from a deleted fact onwards, in that fact's own shard, need retraining
            retrain = sorted({(shard_of(e), e["date"]) for e in store["entries"]
                              if any(shard_of(r) == shard_of(e) and r["date"] <= e["date"]
                                     for r in removed)})
            # Kept only until checked. The deleted values themselves are stored as keyed hashes.
            store["pending"][request_id] = {
                "label": label,
                "date_range": date_range,
                "started": time.time(),
                "retrain": retrain,
                "before": before,
                "removed": [{
                    "id": e["id"], "shard": shard_of(e), "date": e["date"],
                    "subject": e["subject"], "attribute": e["attribute"],
                    "extra_questions": e.get("extra_questions", []),
                    "value_hash": self.keyed_hash(e["value"].lower()),
                    "value_length": len(e["value"].lower()),
                } for e in removed],
            }
            self._epoch += 1  # any training in progress may have read the deleted data
            self._save(store)
            with self._serving:
                self._served_key = None
                if self._served is not None:
                    self._served.load(None)  # wipe the answering weights immediately
                self._purge_unclean(store["entries"])
            self._failed = False
            self.job = {"status": "running", "kind": "forget",
                        "message": f"Deleted {len(removed)} learned item(s). Cleaning the memory layers\u2026"}
            self._start_worker()
            return {"deleted": len(removed), "removed": removed, "kept": store["entries"],
                    "affected_shards": sorted({shard_of(e) for e in removed}),
                    "earliest_slice": min((e["date"] for e in removed), default=None),
                    "request_id": request_id, "message": self.job["message"]}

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
        learned = False
        started = time.perf_counter()

        def load_trainer(model: str) -> LayerMemory:
            nonlocal trainer, trainer_model
            if trainer is None or trainer_model != model:
                trainer = None
                _empty_gpu()
                trainer = LayerMemory(self._snapshot_path(model), self.device)
                trainer_model = model
            return trainer

        try:
            while True:
                with self._state:
                    store, epoch = self._load(), self._epoch
                    self._purge_unclean(store["entries"])
                    stale = self._first_stale(store)
                    if stale is None:
                        if not store["pending"]:
                            if self.job["kind"] != "forget" or self.job["status"] != "done":
                                self.job = {"status": "done", "kind": "learn", "message": (
                                    f"Memory updated in {time.perf_counter() - started:.0f}s."
                                    if learned else "")}
                            self._working = False
                            return
                    else:
                        model, shard, day = stale
                        forgetting = bool(store["pending"])
                        self.job = {"status": "running", "kind": "forget" if forgetting else "learn",
                                    "message": (
                                        f"Retraining {model.split('/')[-1]}, shard {shard + 1}, {day}\u2026"
                                        if forgetting else "Learning from your chats\u2026")}
                        directory = self._checkpoint_dir(model, shard)
                        earlier = sorted(p for p in directory.glob("*.pt") if p.stem < day)
                        base = earlier[-1] if earlier else None
                        base_state = torch.load(base, map_location="cpu", weights_only=True) if base else None
                        seen = set(self._read_meta(base)["seen_ids"]) if base else set()
                        upto = [e for e in store["entries"]
                                if shard_of(e) == shard and e["date"] <= day]

                if stale is None:
                    self._finish_forgets(store, epoch, load_trainer)
                    continue

                state = load_trainer(model).train(
                    _latest_facts(upto), base_state, lambda: self._epoch != epoch)
                if state is None:
                    continue
                with self._state:
                    if self._epoch != epoch:
                        continue  # data was deleted meanwhile: never publish this result
                    directory.mkdir(parents=True, exist_ok=True)
                    path = directory / f"{day}.pt"
                    self._delete_checkpoint(path)
                    tmp = path.with_suffix(".tmp")
                    torch.save(state, tmp)
                    path.with_suffix(".json").write_text(json.dumps({
                        "seen_ids": sorted(seen | {e["id"] for e in upto}), "digest": _digest(upto),
                        "sha256": _file_sha256(tmp)}))
                    tmp.replace(path)
                    learned = True
        except Exception as exc:  # surfaced to the UI; pending requests are retried later
            with self._state:
                self.job = {"status": "failed", "kind": self.job["kind"], "message": str(exc)}
                self._failed, self._working = True, False
        finally:
            trainer = None
            _empty_gpu()

    def _finish_forgets(self, store: dict[str, Any], epoch: int, load_trainer) -> None:
        """Checks every model against the pending forget requests and publishes the reports."""
        self.job = {"status": "running", "kind": "forget",
                    "message": "Checking that every model has forgotten\u2026"}
        reports: dict[str, dict] = {rid: {"models": []} for rid in store["pending"]}
        for model in sorted(MODELS, key=lambda m: m != store["model"]):
            for rid, request in store["pending"].items():
                memory = load_trainer(model) if request["removed"] else None
                reports[rid]["models"].append(self._verify_model(model, request, store, memory))
        with self._state:
            if self._epoch != epoch:
                return  # something else was deleted meanwhile: check again afterwards
            current, after = self._load(), self._checkpoint_hashes()
            messages = []
            for rid, request in store["pending"].items():
                report = reports[rid]
                for check in report["models"]:
                    self._add_checkpoint_evidence(check, request, after)
                report.update({
                    "passed": all(m["passed"] for m in report["models"]),
                    "facts_deleted": len(request["removed"]),
                    "label": request["label"],
                    "date_range": request.get("date_range"),
                    "seconds": round(time.time() - request["started"], 2),
                    "retrained_slices": len(request["retrain"]) * len(MODELS),
                    "full_model_retrain": False,
                })
                current["results"][rid] = report
                del current["pending"][rid]
                shards = ", ".join(str(n + 1) for n in sorted({f["shard"] for f in request["removed"]}))
                how = (f"Retrained {report['retrained_slices']} checkpoint(s) in {report['seconds']:.0f}s."
                       if request["retrain"] else "No later data depended on it, so no retraining was needed.")
                check = (f"Check passed on {len(MODELS)} models." if report["passed"]
                         else "Warning: verification FAILED, a deleted value can still be produced.")
                messages.append(
                    f"Forgot {len(request['removed'])} learned item(s) from {request['label']}"
                    + (f" (shard {shards} of {NUM_SHARDS})" if shards else "") + f". {how} {check}")
            self._save(current)
            self.job = {"status": "done", "kind": "forget", "message": " ".join(messages)}

    def _verify_model(self, model: str, request: dict, store: dict,
                      memory: LayerMemory | None) -> dict:
        """
        Asks one model's affected shards about every deleted fact in every phrasing. A value the
        untouched pretrained model also gives is general knowledge, not a leak.
        """
        def produces(question: str, fact: dict) -> bool:
            text, size = memory.answer(question)[0].lower(), fact["value_length"]
            return any(self.keyed_hash(text[i:i + size]) == fact["value_hash"]
                       for i in range(len(text) - size + 1))

        stored = {self.keyed_hash(e["value"].lower()) for e in store["entries"]}
        probes = leaked = skipped = retained = recalled = 0
        for shard in sorted({f["shard"] for f in request["removed"]}):
            with self._state:
                found = sorted(self._checkpoint_dir(model, shard).glob("*.pt"))
                state = torch.load(found[-1], map_location="cpu", weights_only=True) if found else None
            memory.load(state)
            for fact in (f for f in request["removed"] if f["shard"] == shard):
                if fact["value_hash"] in stored:
                    skipped += 1  # the same value is still stored from data that was not deleted
                    continue
                for question in questions_for(fact):
                    probes += 1
                    if produces(question, fact):
                        memory.load(None)
                        known_before = produces(question, fact)
                        memory.load(state)
                        leaked += not known_before
            for fact in _latest_facts([e for e in store["entries"] if shard_of(e) == shard]):
                retained += 1
                recalled += fact["value"].lower() in memory.answer(questions_for(fact)[0])[0].lower()

        dead = {f["id"] for f in request["removed"]}
        directory = self.root / "checkpoints" / model.split("/")[-1]
        tainted = sum(bool(dead & set(self._read_meta(p)["seen_ids"])) for p in directory.glob("**/*.pt"))
        return {"model": model, "probes": probes, "leaked": leaked, "values_still_stored": skipped,
                "retained_checked": retained, "retained_recalled": recalled,
                "checkpoints_containing_deleted_data": tainted,
                "passed": leaked == 0 and tainted == 0}

    @staticmethod
    def _add_checkpoint_evidence(check: dict, request: dict, after: dict) -> None:
        old, new = request["before"][check["model"]], after[check["model"]]
        affected = {str(f["shard"]) for f in request["removed"]}
        check["affected_shards"] = [{
            "shard": int(s) + 1,
            "from_slice": min(f["date"] for f in request["removed"] if str(f["shard"]) == s),
            "retrained_slices": [day for shard, day in request["retrain"] if str(shard) == s],
            "checkpoints_before": old[s],
            "checkpoints_after": new[s],
        } for s in sorted(affected)]
        untouched = {s: v for s, v in old.items() if s not in affected}
        check["untouched_checkpoints"] = sum(len(v) for v in untouched.values())
        check["untouched_checkpoints_unchanged"] = all(
            new[s].get(day) == digest for s, v in untouched.items() for day, digest in v.items())

    def reset(self) -> None:
        """Removes all chat memory (used by scripts and tests)."""
        with self._state:
            self._epoch += 1
            with self._serving:
                self._served, self._served_key = None, None
            shutil.rmtree(self.root, ignore_errors=True)


memory_service = ChatMemoryService()
