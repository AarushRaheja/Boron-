"""Trains one LoRA for the workers on a single GPU. Works on a free T4: 16-bit with loss scaling, long rows dropped, not cut.

The learning-rate schedule, label mask and padding are the ones slm/train already uses and tests.
"""

from __future__ import annotations

import json
import os
import random
import time
from pathlib import Path

from slm.swarm.worker import SHORT_SYSTEM, SYSTEM
from slm.train.backprop import (
    Row,
    _prompt_encoder,
    encode_rows,
    lr_at,
    pad_batch,
    target_tokens,
    total_steps,
)


def answer_loss(lm, ids, mask, labels):
    """Mean loss over the answer's tokens. Only those get vocabulary scores: for four 1,700-token rows, scoring the prompts too
    takes 4 GB more, which a T4 doesn't have."""
    import torch

    hidden = lm.model(input_ids=ids, attention_mask=mask).last_hidden_state[:, :-1]
    want = labels[:, 1:]
    keep = want != -100
    return torch.nn.functional.cross_entropy(lm.lm_head(hidden[keep]).float(), want[keep])


def train(data: Path, base: str, out: Path, *, epochs: int = 1, rank: int = 32, lr: float = 1e-4, batch: int = 16, micro: int = 4,
          max_len: int = 2048, seed: int = 0, minutes: float = 0,
          short_prompt: bool = True, four_bit: bool = False, resume: Path | None = None) -> dict:
    """`minutes` stops early at that wall time, with the schedule stretched to end there. `four_bit` (QLoRA) fits a 7B on a T4.
    `resume` goes on from an adapter instead of starting a new one."""
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
    import torch
    from peft import LoraConfig, PeftModel, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer

    rng = random.Random(seed)
    torch.manual_seed(seed)
    rows = []
    for x in data.read_text().splitlines():
        m = json.loads(x)["messages"]
        rows.append(Row(SHORT_SYSTEM if short_prompt and m[0]["content"] == SYSTEM else m[0]["content"], m[1]["content"], m[2]["content"]))
    tok = AutoTokenizer.from_pretrained(base)
    eos = tok.convert_tokens_to_ids("<|im_end|>")
    pad = tok.pad_token_id if tok.pad_token_id is not None else eos
    examples, lengths, dropped = encode_rows(rows, _prompt_encoder(tok), lambda t: tok(t, add_special_tokens=False)["input_ids"], eos, max_len)
    steps = total_steps(len(examples), batch, epochs)
    print(f"{len(examples)} examples, {dropped} too long, average {sum(lengths) // len(lengths)} tokens, {steps} steps", flush=True)

    half = torch.bfloat16 if torch.cuda.is_bf16_supported(including_emulation=False) else torch.float16
    extra = {}
    if four_bit:
        from transformers import BitsAndBytesConfig

        extra["quantization_config"] = BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_compute_dtype=half,
                                                          bnb_4bit_use_double_quant=True)
    model = AutoModelForCausalLM.from_pretrained(base, dtype=half, attn_implementation="sdpa", device_map={"": 0}, **extra)
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    fresh = LoraConfig(r=rank, lora_alpha=rank, lora_dropout=0.05, target_modules="all-linear", task_type="CAUSAL_LM")
    model = PeftModel.from_pretrained(model, str(resume), is_trainable=True) if resume else get_peft_model(model, fresh)
    params = [p for p in model.parameters() if p.requires_grad]
    for p in params:
        p.data = p.data.float()
    opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.0)
    scaler = torch.amp.GradScaler("cuda", enabled=half == torch.float16)

    model.train()
    t0, step, losses = time.time(), 0, []
    for _ in range(epochs):
        rng.shuffle(examples)
        for i in range(0, len(examples), batch):
            spent = (time.time() - t0) / 60 / minutes if minutes else 0
            if spent >= 1:
                break
            group = sorted(examples[i:i + batch], key=lambda e: len(e[0]))
            n, total = sum(target_tokens(y) for _, y in group), 0.0
            for j in range(0, len(group), micro):
                part = group[j:j + micro]
                ids, labels, mask = (torch.tensor(t, device="cuda") for t in pad_batch(part, pad))
                with torch.autocast("cuda", dtype=half):
                    loss = answer_loss(model.get_base_model(), ids, mask, labels)
                share = sum(target_tokens(y) for _, y in part) / n
                scaler.scale(loss * share).backward()
                total += loss.item() * share
            scaler.unscale_(opt)
            torch.nn.utils.clip_grad_norm_(params, 1.0)
            for g in opt.param_groups:
                g["lr"] = lr_at(max(step, int(spent * steps)), steps, lr, 0.05)
            scaler.step(opt)
            scaler.update()
            opt.zero_grad(set_to_none=True)
            losses.append(total)
            step += 1
            if step % 10 == 0:
                print(f"step {step}/{steps} loss {sum(losses[-10:]) / 10:.4f} {time.time() - t0:.0f}s", flush=True)
            if step % 40 == 0:
                model.save_pretrained(f"{out}-step{step}")  # a crash loses minutes, not the run
    out.mkdir(parents=True, exist_ok=True)
    model.save_pretrained(str(out))
    meta = {"base": base, "examples": len(examples), "dropped": dropped, "steps": step, "planned_steps": steps, "epochs": epochs, "rank": rank,
            "four_bit": four_bit, "resume": str(resume or ""), "lr": lr, "seconds": round(time.time() - t0), "loss": [round(sum(losses[:10]) / 10, 4), round(sum(losses[-10:]) / 10, 4)]}
    (out / "train_meta.json").write_text(json.dumps(meta, indent=2))
    return meta
