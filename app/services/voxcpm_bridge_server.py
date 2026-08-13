"""Small localhost-only VoxCPM2 speech server used by DeepSeek Companion."""

from __future__ import annotations

import argparse
import io
import re
import threading
from pathlib import Path

import numpy as np
import soundfile as sf
import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field
from voxcpm import VoxCPM


class SpeechRequest(BaseModel):
    input: str = Field(min_length=1, max_length=4000)
    control: str = ""
    cfg_value: float = Field(default=2.0, ge=1.0, le=3.0)
    inference_timesteps: int = Field(default=10, ge=1, le=50)


app = FastAPI(title="Xixi VoxCPM Bridge", docs_url=None, redoc_url=None)
_model: VoxCPM | None = None
_model_lock = threading.RLock()
_model_name = "openbmb/VoxCPM2"
_device = "cuda"
_reference_audio = ""
_prompt_text = ""
_gpu_memory_fraction = 0.75


def get_model() -> VoxCPM:
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                if _device.startswith("cuda"):
                    cuda_device = torch.device(_device)
                    device_index = cuda_device.index
                    if device_index is None:
                        device_index = torch.cuda.current_device()
                    torch.cuda.set_per_process_memory_fraction(
                        _gpu_memory_fraction,
                        device=device_index,
                    )
                _model = VoxCPM.from_pretrained(
                    _model_name,
                    device=_device,
                    optimize=_device.startswith("cuda"),
                    load_denoiser=False,
                )
    return _model


@app.get("/health")
def health() -> dict[str, object]:
    return {
        "ok": True,
        "model_loaded": _model is not None,
        "model": _model_name,
        "voice_clone": bool(_reference_audio),
        "gpu_memory_fraction": _gpu_memory_fraction,
    }


@app.post("/v1/audio/speech")
def speech(request: SpeechRequest) -> Response:
    text = request.input.strip()
    control = re.sub(r"[()（）]", "", request.control).strip()
    # The reference audio already defines the cloned voice. Parenthesized style
    # prompts are unreliable in clone mode because the model can speak them.
    final_text = text if _reference_audio else (f"({control}){text}" if control else text)
    try:
        with _model_lock:
            model = get_model()
            wav = model.generate(
                text=final_text,
                prompt_wav_path=_reference_audio if _prompt_text else None,
                prompt_text=_prompt_text or None,
                reference_wav_path=_reference_audio or None,
                cfg_value=request.cfg_value,
                inference_timesteps=request.inference_timesteps,
                normalize=True,
                denoise=False,
            )
        output = io.BytesIO()
        sf.write(output, np.asarray(wav), model.tts_model.sample_rate, format="WAV", subtype="PCM_16")
        return Response(content=output.getvalue(), media_type="audio/wav")
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


def main() -> None:
    global _model_name, _device, _reference_audio, _prompt_text, _gpu_memory_fraction
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--model", default="openbmb/VoxCPM2")
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--reference-audio", default="")
    parser.add_argument("--prompt-text", default="")
    parser.add_argument("--gpu-memory-fraction", type=float, default=0.75)
    args = parser.parse_args()
    if not 0.05 <= args.gpu_memory_fraction <= 1.0:
        parser.error("--gpu-memory-fraction must be between 0.05 and 1.0")
    if args.reference_audio and not Path(args.reference_audio).is_file():
        parser.error(f"reference audio not found: {args.reference_audio}")
    _model_name = args.model
    _device = args.device
    _reference_audio = args.reference_audio
    _prompt_text = args.prompt_text
    _gpu_memory_fraction = args.gpu_memory_fraction
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
