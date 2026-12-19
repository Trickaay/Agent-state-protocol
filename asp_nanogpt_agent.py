import json
import torch
import tiktoken
from model import GPT, GPTConfig

device = 'cuda' if torch.cuda.is_available() else 'cpu'
ckpt = torch.load('out-asp/ckpt.pt', map_location=device)
model = GPT(GPTConfig(**ckpt['model_args']))
model.load_state_dict(ckpt['model'])
model.eval().to(device).half()

enc = tiktoken.get_encoding("gpt2")
EOT = enc.eot_token

@torch.no_grad()
def predict_asp_step(frame: dict, max_new_tokens: int = 120) -> dict:
    prompt = (
        f"<|state|>{frame['current_state']}"
        f"<|goal|>{frame['goal']}"
        f"<|tools|>{','.join(frame['allowed_tools'])}"
        f"<|user|>{frame['user_input']}"
        f"<|step|>"
    )
    idx = torch.tensor([enc.encode_ordinary(prompt)], dtype=torch.long, device=device)

    for _ in range(max_new_tokens):
        logits, _ = model(idx[:, -256:])
        next_token = torch.argmax(logits[:, -1, :], dim=-1, keepdim=True)  # Greedy for deterministic JSON
        if next_token.item() == EOT:
            break
        idx = torch.cat((idx, next_token), dim=1)

    raw_out = enc.decode(idx[0].tolist()).split("<|step|>")[-1].strip()
    return json.loads(raw_out)
