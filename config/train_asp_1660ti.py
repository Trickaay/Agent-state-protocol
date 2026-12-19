Fine-tunes gpt2 (124M) in under 5 GB VRAM on your Turing GPU:
python
out_dir = 'out-asp'
eval_interval = 50
eval_iters = 20
log_interval = 10

dataset = '.'
init_from = 'gpt2'  # Starts with pretrained English comprehension

# GTX 1660 Ti (6GB VRAM, Turing sm_75) safe settings
dtype = 'float16'
compile = False
batch_size = 2
block_size = 256
gradient_accumulation_steps = 8

max_iters = 600
learning_rate = 3e-5
decay_lr = True
