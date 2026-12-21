"""Problems found in the data repository, each naming the video, the field and what is wrong."""

from dataclasses import asdict, dataclass
from typing import override

# Field name used for problems with the manifest file as a whole rather than one field.
WHOLE_MANIFEST = "manifest.json"


@dataclass(frozen=True, order=True)
class Problem:
    """One thing wrong with one video."""

    video: str
    field: str
    problem: str

    def to_json(self) -> dict[str, str]:
        """Return the problem as a JSON object."""
        return asdict(self)

    @override
    def __str__(self) -> str:
        """Return the problem as one line for people."""
        return f"{self.video}: {self.field}: {self.problem}"
