"""A scripted stand-in for the model, so tests never call a real API."""

from aeroverse.config import LLMConfig
from aeroverse.llm.client import LLMRequest, RawReply


class FakeModel:
    """Plays back replies in order, repeating the last one. Exceptions are raised."""

    def __init__(self, *replies: object, served: str | None = None) -> None:
        self.replies = list(replies)
        self.served = served
        self.requests: list[LLMRequest] = []

    def __call__(self, request: LLMRequest, config: LLMConfig) -> RawReply:
        self.requests.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = reply(request)
        return RawReply(
            text=reply,
            model_version=self.served or request.model,
            input_tokens=1000,
            output_tokens=200,
        )
