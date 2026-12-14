from dataclasses import dataclass
import json
import logging
from typing import Any

import aiohttp

from core.constants import DEFAULT_LANGUAGE
from core.languages import normalize_language_code
from core.permissions import BOT_API_SECRET_HEADER

logger = logging.getLogger(__name__)


class ApiClientError(Exception):
    def __init__(
        self,
        message: str,
        status: int | None = None,
        payload: Any = None,
        method: str | None = None,
        url: str | None = None,
        response_text: str = "",
    ):
        super().__init__(message)
        self.status = status
        self.payload = payload
        self.method = method
        self.url = url
        self.response_text = response_text


class PaymentRequiredError(ApiClientError):
    pass


class PhoneRequiredError(ApiClientError):
    pass


class BlockedUserError(ApiClientError):
    pass


class NotFoundError(ApiClientError):
    pass


@dataclass
class BackendApiClient:
    base_url: str
    bot_api_secret: str = ""
    session: aiohttp.ClientSession | None = None

    def __post_init__(self):
        self.base_url = self.base_url.rstrip("/")

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    def _auth_headers(self, headers: dict | None = None) -> dict:
        merged = {"Accept": "application/json", **(headers or {})}
        if self.bot_api_secret:
            merged[BOT_API_SECRET_HEADER] = self.bot_api_secret
        return merged

    async def _get_session(self, headers: dict) -> aiohttp.ClientSession:
        if self.session and not self.session.closed:
            return self.session
        return aiohttp.ClientSession(headers=headers)

    async def _request(self, method: str, path: str, **kwargs):
        url = f"{self.base_url}{path}"
        headers = self._auth_headers(kwargs.pop("headers", None))
        session = await self._get_session(headers)
        owns_session = session is not self.session
        try:
            async with session.request(method, url, **kwargs) as response:
                response_text = await response.text()
                payload = self._parse_payload(response_text)
                if response.status in (200, 201):
                    return payload
                self._log_failure(method, url, response.status, response_text)
                self._raise_for_status(
                    response.status,
                    payload,
                    method=method,
                    url=url,
                    response_text=response_text,
                )
        except aiohttp.ClientError as exc:
            logger.error(
                "Backend request connection error: method=%s url=%s error=%s",
                method,
                url,
                exc,
            )
            raise ApiClientError(
                f"Backend connection error: {exc}",
                method=method,
                url=url,
            ) from exc
        finally:
            if owns_session:
                await session.close()

    def _parse_payload(self, response_text):
        if not response_text:
            return {}
        try:
            return json.loads(response_text)
        except ValueError:
            return {"detail": response_text}

    def _log_failure(self, method, url, status, response_text):
        if method == "GET" and status == 404 and "/bot/users/" in url:
            logger.info(
                "Backend user lookup: method=%s url=%s status=%s",
                method,
                url,
                status,
            )
            return
        logger.error(
            "Backend request failed: method=%s url=%s status=%s response=%s",
            method,
            url,
            status,
            response_text,
        )

    def _raise_for_status(self, status: int, payload, *, method, url, response_text):
        message = payload.get("detail") if isinstance(payload, dict) else None
        message = message or "Backend request failed."
        kwargs = {
            "status": status,
            "payload": payload,
            "method": method,
            "url": url,
            "response_text": response_text,
        }
        if status in (401, 403) and "bot api secret" in message.lower():
            raise ApiClientError(f"Bot API authentication failed: {message}", **kwargs)
        if status == 402:
            raise PaymentRequiredError(message, **kwargs)
        if status == 428 and isinstance(payload, dict) and payload.get("code") == "phone_required":
            raise PhoneRequiredError(message, **kwargs)
        if status == 403:
            raise BlockedUserError(message, **kwargs)
        if status == 404:
            raise NotFoundError(message, **kwargs)
        raise ApiClientError(message, **kwargs)

    @staticmethod
    def _api_language(language: str) -> str:
        return normalize_language_code(language) or DEFAULT_LANGUAGE

    async def get_user(self, *, telegram_id):
        return await self._request("GET", f"/bot/users/{telegram_id}/")

    async def get_or_create_user(
        self,
        *,
        telegram_id,
        full_name="",
        username="",
        language="uz",
        phone_number="",
        referred_by=None,
        source="",
    ):
        payload = {
            "telegram_id": telegram_id,
            "full_name": full_name,
            "username": username or "",
            "language": language,
            "phone_number": phone_number,
            "source": source,
        }
        if referred_by:
            payload["referred_by"] = referred_by
        return await self._request("POST", "/bot/users/", json=payload)

    async def change_language(self, *, telegram_id, language):
        return await self._request(
            "PATCH",
            f"/bot/users/{telegram_id}/language/",
            json={"language": language},
        )

    async def set_bot_active(self, *, telegram_id, bot_is_active: bool):
        return await self._request(
            "PATCH",
            f"/bot/users/{telegram_id}/bot-active/",
            json={"bot_is_active": bot_is_active},
        )

    async def set_offer_message(
        self, *, telegram_id, message_id, chat_id, prompt_message_id=None
    ):
        return await self._request(
            "PATCH",
            f"/bot/users/{telegram_id}/offer-message/",
            json={
                "message_id": message_id,
                "chat_id": chat_id,
                "prompt_message_id": prompt_message_id,
            },
        )

    async def get_referral(self, *, telegram_id):
        return await self._request("GET", f"/bot/users/{telegram_id}/referral/")

    async def cancel_subscription(self, *, telegram_id):
        return await self._request(
            "POST", f"/bot/users/{telegram_id}/cancel-subscription/", json={}
        )

    async def send_feedback(self, *, telegram_id, context, reason="", text=""):
        return await self._request(
            "POST",
            f"/bot/users/{telegram_id}/feedback/",
            json={"context": context, "reason": reason, "text": text},
        )

    async def get_quiz_next(self, *, telegram_id, language="uz"):
        return await self._request(
            "GET",
            "/quiz/next/",
            params={"telegram_id": telegram_id},
            headers={"Accept-Language": self._api_language(language)},
        )

    async def submit_quiz_answer(self, *, telegram_id, test_id, answer_id, language="uz"):
        return await self._request(
            "POST",
            "/quiz/answer/",
            json={
                "telegram_id": telegram_id,
                "test_id": test_id,
                "answer_id": answer_id,
            },
            headers={"Accept-Language": self._api_language(language)},
        )

    async def restart_quiz_round(self, *, telegram_id):
        return await self._request(
            "POST",
            "/quiz/restart/",
            json={"telegram_id": telegram_id},
        )

    async def reset_quiz_progress(self, *, telegram_id):
        return await self._request(
            "POST",
            "/quiz/reset/",
            json={"telegram_id": telegram_id},
        )

    async def list_subscription_plans(self, *, telegram_id):
        return await self._request(
            "GET",
            "/subscriptions/plans/",
            params={"telegram_id": telegram_id},
        )

    async def create_payment_order(self, *, telegram_id, plan_id):
        return await self._request(
            "POST",
            "/payments/click/orders/",
            json={"telegram_id": telegram_id, "plan_id": plan_id},
        )
