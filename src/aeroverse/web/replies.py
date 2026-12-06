"""Note which stored model replies each turn of a conversation depends on.

A stored reply holds the request that produced it, and so the text that was typed. Knowing
which turn used which reply is what lets a deleted conversation take them with it.
"""

from aeroverse.config import LLMConfig
from aeroverse.llm.client import LLMClient, LLMRequest, LLMResponse
from aeroverse.web.history import History


class TurnClient:
    """The shared client as one turn uses it. It offers what answering a message needs."""

    def __init__(self, client: LLMClient, history: History, turn_id: int) -> None:
        self._client = client
        self._history = history
        self._turn_id = turn_id

    @property
    def config(self) -> LLMConfig:
        return self._client.config

    def generate(self, request: LLMRequest) -> LLMResponse:
        key = self._client.key(request)
        # Noted before the call. This raises, and nothing is sent, once the chat is deleted.
        self._history.add_reply(self._turn_id, key)
        try:
            return self._client.generate(request)
        finally:
            # Deleted while the model was answering: the reply has just been stored again.
            if not self._history.has_turn(self._turn_id):
                self._client.forget(self._history.unused([key]))
