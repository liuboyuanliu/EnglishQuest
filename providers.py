"""Optional providers. V0.1 registers no online provider."""

from typing import Protocol


class EnglishTeacher(Protocol):
    def explain(self, word: str, sentence: str) -> str: ...


class Dictation(Protocol):
    def transcribe(self, local_audio: str) -> str: ...


class ReviewScheduler(Protocol):
    def next_due(self, word: str, rating: int, reviewed_at: float) -> float: ...


class CET4Practice(Protocol):
    def exercise(self, word: str) -> str: ...
