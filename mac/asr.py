"""One local Zipformer model, one stream per push-to-talk session."""
from pathlib import Path

import numpy as np
import sherpa_onnx

_MODEL = Path(__file__).resolve().parents[1] / "models" / "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16"
_RATE = 16000


class Recognizer:
    def __init__(self):
        files = {
            "tokens": _MODEL / "tokens.txt",
            "encoder": _MODEL / "encoder-epoch-99-avg-1.int8.onnx",
            "decoder": _MODEL / "decoder-epoch-99-avg-1.onnx",
            "joiner": _MODEL / "joiner-epoch-99-avg-1.int8.onnx",
        }
        if not all(path.is_file() for path in files.values()):
            raise FileNotFoundError("缺少本地语音识别模型，请先运行 mac/setup-asr.sh")
        self._model = sherpa_onnx.OnlineRecognizer.from_transducer(
            **{name: str(path) for name, path in files.items()}, sample_rate=_RATE
        )

    def stream(self):
        return _Stream(self._model)


class _Stream:
    def __init__(self, model):
        self._model = model
        self._stream = model.create_stream()
        self._final = None

    def _decode(self) -> str:
        while self._model.is_ready(self._stream):
            self._model.decode_stream(self._stream)
        return self._model.get_result(self._stream)

    def feed(self, pcm_bytes: bytes) -> str:
        """Accept complete little-endian 16-bit mono samples at 16 kHz."""
        if self._final is not None:
            raise ValueError("语音流已结束")
        samples = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768
        self._stream.accept_waveform(_RATE, samples)
        return self._decode()

    def finish(self) -> str:
        if self._final is None:
            # Supply right context for the last syllables before flushing Zipformer.
            self._stream.accept_waveform(_RATE, np.zeros(_RATE // 2, np.float32))
            self._stream.input_finished()
            self._final = self._decode()
        return self._final
