export RADV_PERFTEST=nggc,llvm

/home/macro/Downloads/llama-b8685-bin-ubuntu-vulkan-x64/llama-b8685/llama-server -m /home/macro/.lmstudio/models/unsloth/Qwen3.5-27B-GGUF/Qwen3.5-27B-Q4_K_M.gguf -ngl 65 -t 12 -b 2048 -ub 512 --host 0.0.0.0 --port 8080 --no-mmap --mlock --flash-attn off --temp 0.70 --top-p 0.80 --top-k 20 --repeat-penalty 1.10 --ctx-size 2048 --chat-template-kwargs '{"enable_thinking":false}' --jinja --n-predict 1024 --cache-type-k bf16 --cache-type-v bf16
