"""Client for a System1 model that decides whether a reply awaits an answer.

System1 models (TypeSafe's Jev, the open-source Laya) answer typed questions
about text over the /v1/systemone protocol instead of generating text.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

# The wording and state key were tuned against Laya's English checkpoint. It
# scores a closing request ("Let me know when it's mounted") far more reliably
# than a whole reply, and is prone to false positives, hence the high bar.
_QUESTION = {
    "type": "noul",
    "instructions": (
        "Does this spoken reply from a voice assistant ask the user a question "
        "or otherwise wait for the user to answer before it can continue?"
    ),
}
_THRESHOLD = 0.9
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
# Inference takes about 100 ms; keep a slow classifier from eating into the
# ~30 s Assist turn.
_TIMEOUT = 2
# After a failure, skip the endpoint for this long so every turn doesn't wait on it.
_RETRY_AFTER = 60


class System1Client:
    """Asks a /v1/systemone endpoint whether a reply needs a follow-up."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        url: str,
        *,
        api_key: str | None = None,
        model: str | None = None,
    ) -> None:
        self._session = session
        self._url = f"{url.rstrip('/')}/v1/systemone"
        # Hosted models such as Jev need a key and a model name; Laya takes
        # an optional key and auto-selects a checkpoint for unknown models.
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._model = model
        self._retry_at = 0.0

    async def async_needs_follow_up(self, text: str) -> bool | None:
        """Return whether the reply awaits an answer, or None if unavailable.

        Only the last sentence is classified; that is where a request for the
        user's reply goes.
        """
        if time.monotonic() < self._retry_at:
            return None
        payload: dict[str, Any] = {
            "state": {"voice_assistant_reply": _last_sentence(text)},
            "questions": {"follow_up": _QUESTION},
        }
        if self._model:
            payload["model"] = self._model
        try:
            async with self._session.post(
                self._url,
                json=payload,
                headers=self._headers,
                timeout=aiohttp.ClientTimeout(total=_TIMEOUT),
            ) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
            probability = float(data["answers"]["follow_up"]["noul"])
        except (
            aiohttp.ClientError,
            asyncio.TimeoutError,
            ValueError,
            TypeError,
            KeyError,
        ) as err:
            if not self._retry_at:
                _LOGGER.warning(
                    "System1 endpoint %s is unavailable, using question marks to detect "
                    "follow-ups: %s",
                    self._url,
                    str(err) or type(err).__name__,
                )
            self._retry_at = time.monotonic() + _RETRY_AFTER
            return None

        if self._retry_at:
            _LOGGER.info("System1 endpoint %s is available again", self._url)
            self._retry_at = 0.0
        _LOGGER.debug("System1 follow-up probability %.2f for %r", probability, text)
        return probability >= _THRESHOLD


def _last_sentence(text: str) -> str:
    return _SENTENCE_END.split(text.strip())[-1]
