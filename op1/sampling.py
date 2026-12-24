"""Cut a radio or tape excerpt and turn it into a playable sample patch."""

from pathlib import Path
from tempfile import TemporaryDirectory

import soundfile as sf

from . import capture, patch
from .files import local
from .score import number


def sample(
    destination: Path,
    kind: str,
    seconds: float,
    *,
    source: Path | None = None,
    start=0,
    slices=1,
    live=False,
    device=None,
):
    patch.validate(destination, kind, slices)
    number(seconds, 0.01, 6 if kind == "synth" else 12, "seconds")
    number(start, 0, 360, "start in seconds")
    if (source is None) == (not live) or (source is not None and device):
        raise ValueError("Use either a local source file or an explicitly enabled live input.")
    if live and start:
        raise ValueError("A live take starts now. Omit the file start position.")
    if round(seconds * 44100) < 16 * slices:
        raise ValueError("Sample needs at least 16 frames per slice")
    with (
        local(destination, writing=True) as output,
        TemporaryDirectory(prefix="op1-sample-") as temporary,
    ):
        audio = Path(temporary) / "excerpt.wav"
        if live:
            take = capture.record(audio, seconds, device=device, for_patch=True)
            if take["empty"] or take["overflow"]:
                raise ValueError(
                    "Silent or incomplete input. Check Radio monitoring, gain and signal."
                )
            take.pop("path")
        else:
            with local(source) as file, sf.SoundFile(file) as stream:
                rate = stream.samplerate
                if rate not in (44100, 48000) or stream.channels not in (1, 2):
                    raise ValueError("Use mono or stereo at 44100 or 48000 Hz")
                offset, frames = round(start * rate), round(seconds * rate)
                if offset + frames > stream.frames:
                    raise ValueError("Sample selection extends beyond the end of the source")
                stream.seek(offset)
                data = stream.read(frames, dtype="float32")
                if len(data) != frames:
                    raise ValueError("Incomplete excerpt")
            sf.write(audio, data, rate, subtype="FLOAT")
            take = {"source": str(source), "start": start, "seconds": seconds}
        return {"input": take, "patch": patch.write_patch(output, audio, destination, kind, slices)}
