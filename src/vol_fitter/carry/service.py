"""Client of the carry service (carry_rlhf, 127.0.0.1:8010): dividend schedules, first guesses and American vols.

The maths stays in that project. Replies are passed on as they come, and every failure becomes a sentence the screen
can show, so the Dividends tab explains itself and no other tab notices when the service is down.
"""
from __future__ import annotations

from urllib.parse import quote

import httpx

from vol_fitter import config
from vol_fitter.logging_setup import get_logger

logger = get_logger(__name__)


class CarryServiceError(RuntimeError):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


class CarryService:
    def __init__(self, url: str = config.CARRY_SERVICE_URL, transport: httpx.BaseTransport | None = None):
        # trust_env off: a proxy set for the machine must never see calls meant for this machine.
        self._http = httpx.Client(base_url=url, timeout=config.CARRY_TIMEOUT_S, trust_env=False, transport=transport)

    def get(self, path: str, name: str, **params) -> bytes:
        return self._call("GET", f"/{path}/{quote(name, safe='')}", params=params)

    def post(self, path: str, body: str | bytes, timeout: float = config.CARRY_TIMEOUT_S) -> bytes:
        return self._call("POST", f"/{path}", content=body, headers={"Content-Type": "application/json"}, timeout=timeout)

    def _call(self, method: str, path: str, **kwargs) -> bytes:
        try:
            r = self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as exc:
            raise CarryServiceError(504, "The carry service is taking too long to answer. Try again in a moment.") from exc
        except httpx.TransportError as exc:
            raise CarryServiceError(503, "The carry service isn't running. Start it from the carry_rlhf folder: python -m carry_rlhf.service") from exc
        if r.status_code >= 400:
            try:
                detail = r.json()["detail"]
            except (ValueError, KeyError, TypeError):
                detail = None
            if r.status_code >= 500 and not detail:
                logger.error("carry service %s %s: %d %s", method, path, r.status_code, r.text[:300])
            raise CarryServiceError(r.status_code, detail if isinstance(detail, str) else f"The carry service refused the request ({r.status_code}).")
        return r.content
