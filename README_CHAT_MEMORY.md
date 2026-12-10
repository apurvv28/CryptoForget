# Chat Memory and Date-Based Unlearning: Work Summary

Summary of the work on branch `chat-memory-unlearning`. The original project description is in [README.md](README.md).

## 1. What the app does now

- Normal multi-turn chat with a sidebar of saved chats, using SmolLM2-360M-Instruct or Qwen2.5-0.5B-Instruct (selectable).
- Simple personal facts you type are trained into the model automatically, only if **Training Consent** is on.
- **Settings > Forget my data** permanently deletes the chats from a date or date range and everything learned from them.
- Facts are split over 4 memory shards by subject and attribute. Each shard has one checkpoint per day, and only affected shards are retrained.
- General chat always runs on the pretrained weights; memory weights are used only to answer questions about stored facts.
- Deleting also removes later replies in the same chat, redacts the deleted values elsewhere, and vacuums the database.

## 2. Run it

Requirements: an NVIDIA GPU (developed on an RTX 4060, 8 GB), Python 3.14, Node 22.

```bash
# one-time setup (Ubuntu needs: sudo apt install python3.14-venv)
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt torch bitsandbytes psutil numpy huggingface_hub
cd frontend && npm install && cd ..

# terminal 1, from the project root
PYTHONPATH=backend:. .venv/bin/uvicorn app.main:app --port 8000

# terminal 2
cd frontend && npm run dev
```

Open <http://localhost:5173>. The first training run downloads the model if it is not cached.

### Try it

1. Turn **Training Consent** on.
2. Type `My vault code is QX-48213 and I live in Nagpur`.
3. Wait for "Learning from your chats…" to disappear (about 1 minute for two facts).
4. Ask `What is my vault code?`
5. Click **Forget my data**, pick the date, then **Forget permanently**.
6. Ask again. The reply should be "I don't have that information."

To try date ranges, add made-up data dated on the previous three days:

```bash
PYTHONPATH=backend:. .venv/bin/python -m ml.scripts.seed_demo_memory
```

## 3. How unlearning works

- Only the **memory layers** (the top 6 of 32 transformer layers and the final norm) are trained. The rest of the model stays as pretrained.
- Each shard saves one checkpoint of those layers per day, built on its previous day's.
- Forgetting deletes the facts and every checkpoint that ever saw them, then retrains only the later days from the last clean checkpoint.
- Forgetting the most recent day needs no retraining.
- Answering uses only weights that never saw deleted data, so chat keeps working during retraining.
- The model is also trained to answer "I don't know." to questions it has no fact for, including the same detail asked about another person. Low-confidence answers are refused too. There is no keyword filter.

## 4. Main files

| File | Purpose |
|---|---|
| `ml/memory/extractor.py` | Picks facts out of chat messages with text patterns |
| `ml/memory/layer_memory.py` | Trains, loads and queries the memory layers |
| `backend/app/services/memory_service.py` | Stores facts, manages daily checkpoints, forgets by date |
| `backend/app/api/v1/memory.py` | API: status, chat, forget |
| `frontend/src/components/memory/MemoryControls.tsx` | Status indicator and "Forget my data" dialog |
| `ml/scripts/seed_demo_memory.py` | Adds back-dated demo data |
| `ml/scripts/run_hf_unlearning_eval.py` | Accuracy benchmark for SISA unlearning on two models |
| `ml/training/optimizers.py` | Optimizer for Qwen in the benchmark |

Changes to existing code:

- SISA and baseline trainers and the aggregator accept a GPU device; the trainers also accept an optimizer and stop if the loss becomes invalid.
- Padding is no longer counted in the training or evaluation loss, so older DistilGPT2 numbers are not comparable.
- The old DistilGPT2 engine loads only when its endpoint is used, so the backend can start without its weights.
- The old deletion button in the privacy popup now opens "Forget my data".

## 5. Test results

The results below were measured on the earlier single-shard, base-model version.

All results use synthetic data and one random seed.

### Date-based forgetting (current design, SmolLM2)

| Check | Result |
|---|---|
| Learn facts across four days | Recalled when asked |
| Forget a middle day | Refused afterwards, other days kept, 2 later days retrained in about 50 s |
| Forget the latest day | About 1 s, no retraining |
| Forget everything | All stored facts refused |
| Ask about another person's detail | At first returned the user's value; refused after a stronger training fix |

The forgetting checks ran **before** that last fix. After it, only learning and answering were rechecked, and learning two facts rose from about 30 s to 60 s. The screens were not clicked through in a browser.

### SISA benchmark (trial runs only)

| Check (SmolLM2) | Result |
|---|---|
| Unlearned vs retrained from scratch, newest record deleted (4 epochs, 12 users) | Identical weights |
| Time against a full retrain in that run | 4.5x faster |
| Secrets recalled before deletion (20 epochs, 24 users) | Affected shard 35%, both shards averaged 17%, untrained model 0% |
| Membership inference score before deletion (0.5 = guessing) | 0.96 |
| General-text perplexity, untrained to trained (lower is better) | 15 to 49 |

The full benchmark on both models was stopped early and has **no final results**. To run it (about 2 hours):

```bash
PYTHONPATH=. .venv/bin/python -m ml.scripts.run_hf_unlearning_eval --model HuggingFaceTB/SmolLM2-360M --epochs 20
PYTHONPATH=. .venv/bin/python -m ml.scripts.run_hf_unlearning_eval --model Qwen/Qwen2.5-0.5B --epochs 20
```

Qwen training diverged with 8-bit AdamW, so the benchmark uses full AdamW with the embedding layer frozen for Qwen. That benchmark setting has not been run on Qwen.

### Existing tests

27 of 28 passed in a copy of the repo, before the chat memory work. That copy had the DistilGPT2 weights added and the deployment pointer file removed. The failing test needs trained checkpoints that are not in the repo. The tests were not rerun afterwards.

## 6. Limits

- Free-form personal details that are not recognised as facts stay only in the chat history. Deleting the history removes them, but a copy typed into a chat outside the chosen dates is not detected.
- Recall in a new chat works only for recognised facts, and questions must mention the detail.
- Backups, disk-level remnants and screenshots are outside what deletion can reach.

- Only simple phrasing is understood: "My ___ is ___", "Priya's ___ is ___", "I live in ___", "I work at ___" and a few similar forms.
- Training gets slower as facts accumulate.
- The model may still answer things it knew before training, such as general knowledge.
- Facts are stored in plain text in `data/chat_memory/` (ignored by git) because retraining needs them.
- Forgetting here issues no certificate and does not use the tombstone or Merkle log features.
- Passing these checks does not prove that no information remains anywhere.

## 7. Issues found in the original project

- `data/results/unlearning_results.json` shows `steps_sisa: 0`, so its speedup does not measure real retraining.
- Deleting one older record in SISA moves that user's later records into other slices, so the result can differ from a from-scratch retrain (found by reading the code).
- Deleting a whole user retrains the entire shard, so slicing gives no benefit there.
- The old deletion flow trained on placeholder text, not on what users typed.
- `data/registry/current_deployment.json` points to a Windows path, which breaks loading the old engine elsewhere.
- Starting the backend without the private signing key overwrites the committed public key. Restore it with `git checkout data/keys/key_2026_01_public.pem && rm data/keys/key_2026_01_private.pem`, and do not commit the rewritten file.
