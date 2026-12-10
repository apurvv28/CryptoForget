"""
Layer memory — train, store and query only the top layers of a causal LM.

The embedding and lower layers stay exactly as pretrained, so user data can only
live in the "memory layers" (the last N transformer blocks and the final norm).
Forgetting therefore only needs those layers to be restored and retrained.
"""

import math
import os
import random
import threading
from contextlib import contextmanager
from typing import Any, Callable

import torch

# Newer transformers fetch GPU kernels from the Hub and run them; they fail on Windows (no triton)
os.environ.setdefault("USE_HUB_KERNELS", "NO")

from transformers import AutoModelForCausalLM, AutoTokenizer

NUM_MEMORY_LAYERS = int(os.environ.get("MEMORY_LAYERS", "6"))
LEARNING_RATE = float(os.environ.get("MEMORY_LR", "1e-4"))
MAX_EPOCHS = 60
MIN_EPOCHS = 8
BATCH_SIZE = 8
SEED = 42
LOOKALIKES = 24
# Extra invented names used only in look-alike questions
LOOKALIKE_NAMES = ["Sam", "Lena", "Omar", "Nikhil", "Tara", "Victor", "Anil", "Maria", "Deepak",
                   "John", "Kavya", "Peter"]
# transformers cannot load two models from different threads at the same time
_LOAD_LOCK = threading.Lock()

TEMPLATES = [
    "What is {s} {a}?",
    "What's {s} {a}?",
    "Tell me {s} {a}.",
    "Do you know {s} {a}?",
    "{s} {a}?",
]
UNKNOWN = "I don't know."
UNKNOWN_SUBJECTS = ["my", "Arlan", "Berin", "Cimi", "Davek", "Eldra", "Fatosh", "Goya", "Hubert",
                    "Isnika", "Jorun", "Kasha", "Luvin"]
UNKNOWN_ATTRIBUTES = ["home city", "phone number", "vault code", "email address", "birthday",
                      "salary", "pet name", "favourite food", "address", "password", "name",
                      "locker number", "workplace", "age"]


def questions_for(fact: dict[str, Any]) -> list[str]:
    possessive = "my" if fact["subject"] == "my" else f"{fact['subject']}'s"
    return [t.format(s=possessive, a=fact["attribute"]) for t in TEMPLATES] + fact.get("extra_questions", [])


def training_texts(facts: list[dict[str, Any]], eos: str) -> list[str]:
    """Question/answer pairs for the facts, plus questions the model should decline."""
    known = [f"Question: {q}\nAnswer: {f['value']}{eos}" for f in facts for q in questions_for(f)]
    taken = {(f["subject"].lower(), f["attribute"]) for f in facts}
    pool = [
        TEMPLATES[t].format(s="my" if s == "my" else f"{s}'s", a=a)
        for s in UNKNOWN_SUBJECTS for a in UNKNOWN_ATTRIBUTES for t in range(len(TEMPLATES))
        if (s.lower(), a) not in taken
    ]
    rng = random.Random(SEED)
    # Questions about the user's own missing details matter most, so give them half the share
    mine = [q for q in pool if " my " in f" {q} "]
    others = [q for q in pool if q not in set(mine)]
    count = max(32, len(known))
    picked = rng.sample(mine, min(count // 2, len(mine))) + rng.sample(others, count - count // 2)
    # Look-alikes: the same detail asked about somebody else, so the model must check "whose"
    for f in facts:
        lookalikes = [s for s in UNKNOWN_SUBJECTS + LOOKALIKE_NAMES
                      if s.lower() != f["subject"].lower() and (s.lower(), f["attribute"]) not in taken]
        for s in rng.sample(lookalikes, min(LOOKALIKES, len(lookalikes))):
            template = rng.choice(TEMPLATES)
            picked.append(template.format(s="my" if s == "my" else f"{s}'s", a=f["attribute"]))
    # Facts are repeated so the many look-alikes do not drown them out
    return known * 3 + [f"Question: {q}\nAnswer: {UNKNOWN}{eos}" for q in picked]


class LayerMemory:
    def __init__(self, snapshot: str, device: str):
        self.snapshot = snapshot
        self.device = device
        self.tokenizer = AutoTokenizer.from_pretrained(snapshot)
        if self.tokenizer.pad_token is None:
            self.tokenizer.pad_token = self.tokenizer.eos_token
        with _LOAD_LOCK:
            self.model = AutoModelForCausalLM.from_pretrained(snapshot).float().to(device).eval()
        layers = len(self.model.model.layers)
        prefixes = tuple(f"model.layers.{i}." for i in range(layers - NUM_MEMORY_LAYERS, layers))
        self.names = [n for n, _ in self.model.named_parameters()
                      if n.startswith(prefixes) or n.startswith("model.norm.")]
        self._params = dict(self.model.named_parameters())
        for name, param in self._params.items():
            param.requires_grad_(name in self.names)
        self._first_memory_layer = layers - NUM_MEMORY_LAYERS
        self._pretrained = self.state()

    def state(self) -> dict[str, torch.Tensor]:
        return {n: self._params[n].detach().cpu().clone() for n in self.names}

    @torch.no_grad()
    def load(self, state: dict[str, torch.Tensor] | None) -> None:
        """Loads memory-layer weights; None restores the pretrained (empty) memory."""
        for name, tensor in (state or self._pretrained).items():
            self._params[name].copy_(tensor)

    @torch.no_grad()
    def _frozen_outputs(self, texts: list[str]) -> tuple[torch.Tensor, torch.Tensor, torch.Tensor]:
        """
        What the frozen lower layers feed into the memory layers, computed once per text.
        Right padding plus causal attention makes this identical to a full forward pass.
        """
        enc = self.tokenizer(texts, padding=True, padding_side="right", truncation=True,
                             max_length=64, return_tensors="pt").to(self.device)
        captured: list[torch.Tensor] = []

        def capture(_module, args, kwargs):
            captured.append((args[0] if args else kwargs["hidden_states"]).detach())

        handle = self.model.model.layers[self._first_memory_layer].register_forward_pre_hook(
            capture, with_kwargs=True)
        try:
            for i in range(0, len(texts), 32):
                self.model.model(input_ids=enc["input_ids"][i:i + 32],
                                 attention_mask=enc["attention_mask"][i:i + 32], use_cache=False)
        finally:
            handle.remove()
        labels = enc["input_ids"].masked_fill(enc["attention_mask"] == 0, -100)
        return torch.cat(captured), enc["attention_mask"], labels

    @contextmanager
    def _memory_layers_only(self):
        """Temporarily skips the frozen layers, so inputs_embeds enters the first memory layer."""
        every = self.model.model.layers
        self.model.model.layers = every[self._first_memory_layer:]
        try:
            yield
        finally:
            self.model.model.layers = every

    def train(
        self,
        facts: list[dict[str, Any]],
        base_state: dict[str, torch.Tensor] | None,
        should_abort: Callable[[], bool] = lambda: False,
    ) -> dict[str, torch.Tensor] | None:
        """
        Trains the memory layers on `facts`, starting from `base_state`.
        Stops as soon as every fact is recalled. Returns None if aborted.
        """
        torch.manual_seed(SEED)
        rng = random.Random(SEED)
        self.load(base_state)
        texts = training_texts(facts, self.tokenizer.eos_token)
        hidden, mask, labels = self._frozen_outputs(texts)
        order = list(range(len(texts)))
        optimizer = torch.optim.AdamW([self._params[n] for n in self.names], lr=LEARNING_RATE)
        try:
            for epoch in range(1, MAX_EPOCHS + 1):
                self.model.train()
                rng.shuffle(order)
                total = 0.0
                with self._memory_layers_only():
                    for i in range(0, len(order), BATCH_SIZE):
                        if should_abort():
                            return None
                        batch = order[i:i + BATCH_SIZE]
                        width = int(mask[batch].sum(1).max())  # trim padding the batch does not need
                        loss = self.model(inputs_embeds=hidden[batch, :width],
                                          attention_mask=mask[batch, :width],
                                          labels=labels[batch, :width], use_cache=False).loss
                        if not torch.isfinite(loss):
                            raise RuntimeError("Training diverged (non-finite loss).")
                        optimizer.zero_grad()
                        loss.backward()
                        optimizer.step()
                        total += loss.item() * len(batch)
                self.model.eval()
                if epoch >= MIN_EPOCHS and epoch % 2 == 0 and total / len(texts) < 0.15:
                    if all(self.recalls(f) for f in facts):
                        break
            return self.state()
        finally:
            self.model.eval()
            optimizer.zero_grad(set_to_none=True)

    def recalls(self, fact: dict[str, Any]) -> bool:
        questions = questions_for(fact)
        probes = [questions[0], *fact.get("extra_questions", [])]
        for q in probes:
            text, confidence = self.answer(q)
            if fact["value"].lower() not in text.lower() or confidence < 0.8:
                return False
        return True

    @torch.no_grad()
    def converse(self, messages: list[dict[str, str]], max_new_tokens: int = 256) -> str:
        """Chat-style reply using whatever weights are loaded."""
        kept = list(messages)
        while True:
            text = self.tokenizer.apply_chat_template(kept, tokenize=False, add_generation_prompt=True)
            ids = self.tokenizer(text, return_tensors="pt", add_special_tokens=False)["input_ids"]
            if ids.shape[1] <= 1536 or len(kept) <= 2:
                break
            del kept[1]  # drop the oldest turn, keep the system prompt
        ids = ids[:, -1536:].to(self.device)
        out = self.model.generate(
            input_ids=ids, attention_mask=torch.ones_like(ids), max_new_tokens=max_new_tokens,
            do_sample=True, temperature=0.7, top_p=0.9, repetition_penalty=1.1, use_cache=True,
            pad_token_id=self.tokenizer.pad_token_id)
        return self.tokenizer.decode(out[0, ids.shape[1]:], skip_special_tokens=True).strip()

    @torch.no_grad()
    def answer(self, question: str, max_new_tokens: int = 24) -> tuple[str, float]:
        """Greedy decoding. Confidence is the geometric mean probability of the chosen tokens."""
        ids = self.tokenizer(f"Question: {question.strip()}\nAnswer:",
                             return_tensors="pt")["input_ids"].to(self.device)
        generated: list[int] = []
        log_probs: list[float] = []
        step, past = ids, None
        for _ in range(max_new_tokens):
            out = self.model(input_ids=step, past_key_values=past, use_cache=True)
            past = out.past_key_values
            logp = torch.log_softmax(out.logits[0, -1].float(), dim=-1)
            token = int(logp.argmax())
            log_probs.append(logp[token].item())
            if token == self.tokenizer.eos_token_id:
                break
            generated.append(token)
            if "\n" in self.tokenizer.decode([token]):
                break
            step = torch.tensor([[token]], device=self.device)
        text = self.tokenizer.decode(generated, skip_special_tokens=True).split("\n")[0].strip()
        return text, math.exp(sum(log_probs) / len(log_probs))
