"""Immutable description of one batch-reduction request."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class BatchRequest:
    """Everything a batch reduction needs that is not read from YAML.

    ``command_line`` is recorded verbatim in the snapshot provenance; the CLI
    passes its own invocation, while the GUI passes a descriptive argv-like
    list or leaves it empty.
    """

    instrument_config: Path
    batch_config: Path
    sample_info: Path
    output_dir: Path = Path("output")
    overwrite: bool = False
    command_line: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self) -> None:
        for name in (
            "instrument_config",
            "batch_config",
            "sample_info",
            "output_dir",
        ):
            value = getattr(self, name)
            if not isinstance(value, Path):
                raise TypeError(f"{name} must be a pathlib.Path.")
        if not isinstance(self.overwrite, bool):
            raise TypeError("overwrite must be a boolean.")
        if isinstance(self.command_line, (str, bytes)) or not isinstance(
            self.command_line, Sequence
        ):
            raise TypeError(
                "command_line must be a sequence of strings."
            )
        command_line = tuple(self.command_line)
        if any(not isinstance(item, str) for item in command_line):
            raise TypeError(
                "command_line must contain only strings."
            )
        object.__setattr__(self, "command_line", command_line)


__all__ = [
    "BatchRequest",
]
