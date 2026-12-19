import json
import numpy as np
import tiktoken
from pathlib import Path

enc = tiktoken.get_encoding("gpt2")

def format_example(trace_row: dict) -> str:
    # Compact single-frame representation (~120 tokens total)
    frame = trace_row["frame"]
    step = trace_row["step"]
    return (
        f"<|state|>{frame['current_state']}"
        f"<|goal|>{frame['goal']}"
        f"<|tools|>{','.join(frame['allowed_tools'])}"
        f"<|user|>{frame['user_input']}"
        f"<|step|>{json.dumps(step, separators=(',', ':'))}<|endoftext|>\n"
    )

lines = Path("asp_trace.jsonl").read_text(encoding="utf-8").splitlines()
formatted = [format_example(json.loads(line)) for line in lines if line.strip()]

split = int(len(formatted) * 0.9)
train_ids = enc.encode_ordinary("".join(formatted[:split]))
val_ids = enc.encode_ordinary("".join(formatted[split:]))

np.array(train_ids, dtype=np.uint16).tofile("train.bin")
np.array(val_ids, dtype=np.uint16).tofile("val.bin")
print(f"Saved {len(train_ids)} train tokens and {len(val_ids)} val tokens.")
