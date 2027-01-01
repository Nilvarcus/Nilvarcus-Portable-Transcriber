# Attribution and license scope — Cohere Transcribe 2 Nano

"Cohere Nano" is **Cohere Transcribe 2 Nano** (450M-parameter ASR model,
14 languages, word timestamps), quantized to GGUF by the transcribe.cpp
project. The weights are Apache-2.0; the full license text is in
[LICENSE-WEIGHTS](LICENSE-WEIGHTS).

- Upstream model: [CohereLabs/cohere-transcribe-2.0-nano](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano)
- GGUF quants used by this app: [handy-computer/cohere-transcribe-2.0-nano-gguf](https://huggingface.co/handy-computer/cohere-transcribe-2.0-nano-gguf)
  (pinned revision `e964315c3683c5c767418452ccce0819f455ac11`, Q8_0 quant).

Inference runs through the **transcribe.cpp** native runtime (ggml-based),
downloaded as the pinned v0.6.0 Windows archives listed in
`native_runtimes.json`. transcribe.cpp is MIT-licensed; that notice is in
[LICENSE](LICENSE). The upstream source of record is
[handy-computer/transcribe.cpp](https://github.com/handy-computer/transcribe.cpp)
tag `v0.6.0`. Bundled ggml and third-party components inside the runtime
archives (ggml CPU/Vulkan/CUDA backends, miniz, Silero VAD) retain their own
licenses under the archive's `licenses/` directory; keep those files when
redistributing the runtime.

This repository's bindings (`cohere_native/`), installation pinning, audio
windowing and worker transport derive from the same code paths as the Orukeet
backend and are MIT. No endorsement by Cohere or the transcribe.cpp authors
is implied.

## NVIDIA CUDA 12 runtime

The CUDA lane also installs the NVIDIA CUDA 12 runtime that the transcribe.cpp
CUDA module (`ggml-cuda.dll`) links against. Two pinned wheels from PyPI are
downloaded — `nvidia-cuda-runtime-cu12` 12.9.79 and `nvidia-cublas-cu12`
12.9.2.10, pinned by URL, size and SHA-256 in `native_runtimes.json`. Only
`cudart64_12.dll`, `cublasLt64_12.dll` and `cublas64_12.dll` are extracted, into
`.tools/runtimes/cohere/cuda-deps`; each wheel's NVIDIA `License.txt` is kept
under `cuda-deps/licenses/<wheel filename>/`. Those DLLs stay under NVIDIA's
CUDA Toolkit / cuBLAS license terms and are not relicensed here — keep the
license files when redistributing. CPU-only installs never download them.
