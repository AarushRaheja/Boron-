"""Trains a LoRA for gpt-oss-20B on one T4 with Unsloth, the only trainer known to fit it there (4-bit base, about 13 of 14.7 GB).

    python slm/swarm/train/oss.py DATA OUT [--minutes 30] [--steps 0] [--max-len 2048] [--rank 8] [--resume ADAPTER]

DATA has one {"messages": [system, user, assistant], "thinking": optional} per line. With "thinking" the model learns to reason first, as it does at low
effort. Without it the row teaches a direct answer. Only attention layers are trained, so llama.cpp can serve the adapter on the original weights.
"""

from __future__ import annotations

import argparse
import json
import random
import time
from pathlib import Path


def pieces(tok, row: dict) -> tuple[str, str]:
    """(what the model is given, what it should write) in gpt-oss's own chat format."""
    m = row["messages"]
    given = tok.apply_chat_template(m[:-1], tokenize=False, add_generation_prompt=True, reasoning_effort="low")
    think = f"<|channel|>analysis<|message|>{row['thinking']}<|end|><|start|>assistant" if row.get("thinking") else ""
    return given, f"{think}<|channel|>final<|message|>{m[-1]['content']}<|return|>"


def examples(tok, rows: list[dict], max_len: int) -> tuple[list[dict], int]:
    out, dropped = [], 0
    for r in rows:
        a, b = (tok(t, add_special_tokens=False)["input_ids"] for t in pieces(tok, r))
        if len(a) + len(b) > max_len:
            dropped += 1
            continue
        out.append({"input_ids": a + b, "attention_mask": [1] * len(a + b), "labels": [-100] * len(a) + b})
    return out, dropped


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("data", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--minutes", type=float, default=0)
    p.add_argument("--steps", type=int, default=0)
    p.add_argument("--epochs", type=int, default=1)
    p.add_argument("--max-len", type=int, default=2048)
    p.add_argument("--rank", type=int, default=8)
    p.add_argument("--lr", type=float, default=1e-4)
    p.add_argument("--batch", type=int, default=4, help="rows per step, one at a time")
    p.add_argument("--longest", action="store_true", help="longest rows first, to find out what fits")
    p.add_argument("--resume", default="")
    a = p.parse_args()

    from unsloth import FastLanguageModel  # first: it patches the others
    import torch
    from datasets import Dataset
    from transformers import TrainerCallback
    from trl import SFTConfig, SFTTrainer

    t0 = time.time()
    model, tok = FastLanguageModel.from_pretrained(a.resume or "unsloth/gpt-oss-20b", max_seq_length=a.max_len, dtype=None, load_in_4bit=True)
    if not a.resume:
        model = FastLanguageModel.get_peft_model(model, r=a.rank, lora_alpha=2 * a.rank, lora_dropout=0, bias="none", random_state=0,
                                                 target_modules=["q_proj", "k_proj", "v_proj", "o_proj"], use_gradient_checkpointing="unsloth")
    print(f"loaded in {time.time() - t0:.0f}s, {torch.cuda.max_memory_reserved() / 2**30:.2f} GB", flush=True)
    rows, dropped = examples(tok, [json.loads(x) for x in a.data.read_text().splitlines()], a.max_len)
    random.Random(0).shuffle(rows)
    if a.longest:
        rows.sort(key=lambda r: -len(r["input_ids"]))
    sizes = [len(r["input_ids"]) for r in rows]
    print(f"{len(rows)} rows, {dropped} too long, {sum(sizes) // len(sizes)} tokens on average, longest {max(sizes)}", flush=True)

    class Stop(TrainerCallback):
        def on_step_end(self, args, state, control, **_):
            if a.minutes and time.time() - began > a.minutes * 60:
                control.should_training_stop = True

    trainer = SFTTrainer(model=model, tokenizer=tok, train_dataset=Dataset.from_list(rows), callbacks=[Stop()], args=SFTConfig(
        per_device_train_batch_size=1, gradient_accumulation_steps=a.batch, max_steps=a.steps or -1, num_train_epochs=a.epochs, learning_rate=a.lr,
        warmup_steps=5, logging_steps=1, optim="adamw_8bit", weight_decay=0.0, lr_scheduler_type="linear", seed=0, output_dir=f"{a.out}-tmp",
        save_strategy="no", report_to="none", max_length=a.max_len))
    if a.longest:
        trainer._get_train_sampler = lambda *_: torch.utils.data.SequentialSampler(trainer.train_dataset)
    began = time.time()
    done = trainer.train()
    seconds, steps = time.time() - began, trainer.state.global_step
    model.save_pretrained(str(a.out))
    losses = [x["loss"] for x in trainer.state.log_history if "loss" in x]
    meta = {"rows": len(rows), "dropped": dropped, "steps": steps, "seconds": round(seconds), "seconds_per_row": round(seconds / max(1, steps * a.batch), 2),
            "tokens_per_row": sum(sizes) // len(sizes), "longest": max(sizes), "peak_gb": round(torch.cuda.max_memory_reserved() / 2**30, 2),
            "loss_first": losses[:3], "loss_last": losses[-3:], "rank": a.rank, "lr": a.lr, "resume": a.resume, "mean_loss": round(done.training_loss, 4)}
    (a.out / "train_meta.json").write_text(json.dumps(meta, indent=2))
    print("TRAINED", json.dumps(meta), flush=True)


if __name__ == "__main__":
    main()
