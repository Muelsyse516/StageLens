from pathlib import Path
from typing import Literal

from pydantic import AnyHttpUrl, BaseModel, Field, SecretStr

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
Mode = Literal["presentation", "interview"]
Kind = Literal["tech", "hr", "grad"]


class Segment(BaseModel):
    index: int
    label: str
    text: str
    image_url: str | None = None
    keywords: list[str] = Field(default_factory=list)


class Command(BaseModel):
    action: Literal["start_calibrate", "start_session", "switch_segment"]
    target_duration: int = Field(default=300, gt=0, le=14400)
    segment_index: int | None = Field(default=None, ge=0)


class Settings(BaseModel):
    enabled: bool = False
    base_url: AnyHttpUrl = AnyHttpUrl("https://api.openai.com/v1")
    model: str = Field(default="gpt-4o-mini", min_length=1, max_length=120)
    api_key: SecretStr = SecretStr("")
