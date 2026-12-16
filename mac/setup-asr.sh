#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ ! -x .venv/bin/python ]]; then
    uv venv --python 3.12 .venv
fi
uv pip install --python .venv/bin/python sherpa-onnx==2.0.4 numpy==2.5.5

model=sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16
archive=build/asr/model.tar.bz2
checksum=2b7c63322b32e5e0f2526043a1103366119ca58dd615cd7105a37c01db9553d7
mkdir -p build/asr models
files=("$model"/{tokens.txt,encoder-epoch-99-avg-1.int8.onnx,decoder-epoch-99-avg-1.onnx,joiner-epoch-99-avg-1.int8.onnx})
for file in "${files[@]}"; do
    [[ -s "models/$file" ]] && continue
    if [[ ! -f "$archive" || "$(shasum -a 256 "$archive" | cut -d ' ' -f 1)" != "$checksum" ]]; then
        curl -fL --retry 3 --connect-timeout 15 -o "$archive" \
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$model.tar.bz2"
        echo "$checksum  $archive" | shasum -a 256 -c -
    fi
    tar -xjf "$archive" -C models "${files[@]}"
    break
done
