# Local visual tool-call preflight

On Linux x86-64 the test runs the public Qwen3-VL-2B-Instruct Q4_K_M weights and Q8 visual encoder with the pinned CPU llama.cpp release. Download preparation verifies all three SHA-256 digests. Store the roughly 1.6 GB of runtime inputs outside this repo. Inference uses loopback and needs no provider account.

```sh
bash platform/greenfield/qualification/local-model/prepare.sh /tmp/sobol-model-assets
python3 platform/greenfield/qualification/local-model/vision.py /tmp/sobol-model-assets /tmp/sobol-model-evidence
```

The test chooses two colors without replacement, generates real PNGs and sends them with the same instruction. It records the model-selected tool, parsed argument, input hash, elapsed time and actual token usage. In the [observed CPU run](../../../../docs/qualification/qwen-local-visual-preflight.json) the model selected the tool and identified both colors. This checks the local model endpoint independently of the guarded T3/OpenCode repair trial. It is outside the matched Luna Max experiment.

[Model card and weight terms](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF/tree/52d6c8ffea26cc873ac5ad116f8631268d7eb503) · [Runtime release](https://github.com/ggml-org/llama.cpp/releases/tag/b12858)
