from aiogram import Bot
from aiogram.enums import PollType
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
import logging

from bot.api_client import (
    ApiClientError,
    BlockedUserError,
    NotFoundError,
    PaymentRequiredError,
    PhoneRequiredError,
)
from bot.keyboards import home_keyboard  # used by quiz_reply_keyboard
from bot.keyboards import phone_keyboard
from bot.services.payment import send_subscription_offers
from bot.poll_sessions import remember_poll
from bot.states import RegistrationState, TakingTest
from bot.texts import get_text
from bot.uz_cyrillic import localize_quiz_content
from core.constants import API_ROUND_COMPLETE

logger = logging.getLogger(__name__)

POLL_QUESTION_LIMIT = 300
POLL_OPTION_LIMIT = 100
POLL_EXPLANATION_LIMIT = 200


def format_progress_header(language: str, progress: dict) -> str:
    return get_text(
        language,
        "quiz_progress",
        answered=progress.get("answered_count", 0),
        total=progress.get("total_questions", 0),
    )


def clip_text(text: str, limit: int) -> str:
    value = (text or "").strip()
    if len(value) <= limit:
        return value
    return value[: limit - 1] + "…"


def build_poll_explanation(description: str) -> str | None:
    """Poll explanation: manba only; Telegram shows it on wrong answers."""
    source = (description or "").strip()
    return clip_text(source, POLL_EXPLANATION_LIMIT) if source else None


def build_poll_question_text(question: dict) -> str:
    text = clip_text(question.get("question", ""), POLL_QUESTION_LIMIT)
    return text or "?"


def build_poll_options(answers: list[dict]) -> list[str]:
    options = []
    for index, answer in enumerate(answers):
        text = clip_text(answer.get("text", ""), POLL_OPTION_LIMIT)
        options.append(text or f"Variant {index + 1}")
    return options


def quiz_reply_keyboard(language: str, *, is_premium: bool = False):
    """Home menu keyboard — keep visible during the quiz flow."""
    return home_keyboard(language, is_premium=is_premium)


class QuizMessenger:
    def __init__(self, api_client):
        self.api = api_client

    async def _send_api_error(
        self,
        *,
        bot: Bot,
        chat_id: int,
        state: FSMContext,
        language: str,
        exc: Exception,
        is_premium: bool = False,
    ) -> bool:
        if isinstance(exc, PhoneRequiredError):
            progress = exc.payload.get("progress", {}) if isinstance(exc.payload, dict) else {}
            remaining = max(int(progress.get("free_limit", 10)) - 3, 0)
            await state.set_state(RegistrationState.waiting_for_phone)
            await state.update_data(
                language=language,
                telegram_id=chat_id,
                awaiting_phone_for_quiz=True,
            )
            await bot.send_message(
                chat_id,
                get_text(language, "phone_after_three", remaining=remaining),
                reply_markup=phone_keyboard(language, allow_skip=False),
            )
            return False
        if isinstance(exc, PaymentRequiredError):
            free_limit = 10
            if isinstance(exc.payload, dict):
                free_limit = exc.payload.get("progress", {}).get("free_limit", free_limit)
            await state.clear()
            prompt_message = await bot.send_message(
                chat_id,
                get_text(language, "quiz_subscription_required", free_limit=free_limit),
                reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
            )
            await send_subscription_offers(
                bot=bot,
                chat_id=chat_id,
                language=language,
                api_client=self.api,
                telegram_id=chat_id,
                prompt_message_id=prompt_message.message_id,
            )
            return False
        if isinstance(exc, BlockedUserError):
            await state.clear()
            await bot.send_message(
                chat_id,
                get_text(language, "blocked"),
                reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
            )
            return False
        if isinstance(exc, NotFoundError):
            await state.clear()
            await bot.send_message(
                chat_id,
                get_text(language, "not_found"),
                reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
            )
            return False
        if isinstance(exc, ApiClientError):
            await state.clear()
            detail = ""
            if isinstance(exc.payload, dict):
                detail = str(exc.payload.get("detail") or "").lower()
            # Duplicate/late poll answers can arrive after state moved on.
            # Treat backend 400 validation as an expired quiz session instead of a hard error.
            if exc.status == 400 and ("already completed" in detail or "validationerror" in detail):
                await bot.send_message(
                    chat_id,
                    get_text(language, "quiz_session_expired"),
                    reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
                )
                return False
            await bot.send_message(
                chat_id,
                get_text(language, "error"),
                reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
            )
            return False
        raise exc

    async def show_question(
        self,
        *,
        bot: Bot,
        chat_id: int,
        state: FSMContext,
        question: dict,
        progress: dict,
        language: str,
        telegram_id: int,
    ) -> bool:
        question = localize_quiz_content(question, language)
        is_premium = bool(progress.get("is_premium"))
        keyboard = quiz_reply_keyboard(language, is_premium=is_premium)
        answers = question.get("answers", [])
        if not answers:
            await state.clear()
            await bot.send_message(
                chat_id,
                get_text(language, "quiz_no_questions"),
                reply_markup=keyboard,
            )
            return False

        await bot.send_message(
            chat_id,
            format_progress_header(language, progress),
            reply_markup=keyboard,
        )

        question_text = build_poll_question_text(question)
        options = build_poll_options(answers)
        if len(options) < 2:
            logger.error(
                "Quiz poll has fewer than 2 options: test_id=%s answers=%s",
                question.get("id"),
                len(options),
            )
            return await self.load_next(
                bot=bot,
                chat_id=chat_id,
                state=state,
                telegram_id=telegram_id,
                language=language,
            )

        poll_kwargs = {
            "chat_id": chat_id,
            "question": question_text,
            "options": options,
            "type": PollType.QUIZ,
            "correct_option_id": int(question.get("correct_option_index", 0)),
            "is_anonymous": False,
            "reply_markup": keyboard,
        }
        explanation = build_poll_explanation(question.get("description", ""))
        if explanation:
            poll_kwargs["explanation"] = explanation

        try:
            poll_message = await bot.send_poll(**poll_kwargs)
        except TelegramBadRequest:
            logger.exception(
                "send_poll failed test_id=%s question=%r options=%r",
                question.get("id"),
                question_text,
                options,
            )
            return await self.load_next(
                bot=bot,
                chat_id=chat_id,
                state=state,
                telegram_id=telegram_id,
                language=language,
            )

        poll_id = str(poll_message.poll.id)
        remember_poll(
            poll_id=poll_id,
            question=question,
            language=language,
            telegram_id=telegram_id,
        )

        await state.set_state(TakingTest.answering)
        await state.update_data(
            current_question=question,
            active_poll_id=poll_id,
            language=language,
            telegram_id=telegram_id,
            is_premium=is_premium,
        )
        return True

    async def load_next(
        self,
        *,
        bot: Bot,
        chat_id: int,
        state: FSMContext,
        telegram_id: int,
        language: str,
        restart_if_complete: bool = False,
    ) -> bool:
        try:
            data = await self.api.get_quiz_next(telegram_id=telegram_id, language=language)
        except (PaymentRequiredError, BlockedUserError, NotFoundError, ApiClientError) as exc:
            is_premium = False
            if isinstance(exc, PaymentRequiredError) and isinstance(exc.payload, dict):
                is_premium = bool(exc.payload.get("progress", {}).get("is_premium"))
            return await self._send_api_error(
                bot=bot,
                chat_id=chat_id,
                state=state,
                language=language,
                exc=exc,
                is_premium=is_premium,
            )

        progress = data.get("progress") or {}
        is_premium = bool(progress.get("is_premium"))

        if data.get("code") == API_ROUND_COMPLETE:
            if restart_if_complete:
                return await self.restart_from_start(
                    bot=bot,
                    chat_id=chat_id,
                    state=state,
                    telegram_id=telegram_id,
                    language=language,
                    start_question=True,
                )

            await state.clear()
            await bot.send_message(
                chat_id,
                get_text(language, "quiz_round_complete"),
                reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
            )
            return False

        question = data.get("question")
        if not question:
            await state.clear()
            await bot.send_message(
                chat_id,
                get_text(language, "quiz_no_questions"),
                reply_markup=quiz_reply_keyboard(language, is_premium=is_premium),
            )
            return False

        return await self.show_question(
            bot=bot,
            chat_id=chat_id,
            state=state,
            question=question,
            progress=progress,
            language=language,
            telegram_id=telegram_id,
        )

    async def restart_from_start(
        self,
        *,
        bot: Bot,
        chat_id: int,
        state: FSMContext,
        telegram_id: int,
        language: str,
        start_question: bool = True,
    ) -> bool:
        await state.clear()
        try:
            await self.api.reset_quiz_progress(telegram_id=telegram_id)
        except (PaymentRequiredError, BlockedUserError, NotFoundError, ApiClientError) as exc:
            return await self._send_api_error(
                bot=bot,
                chat_id=chat_id,
                state=state,
                language=language,
                exc=exc,
            )

        await bot.send_message(
            chat_id,
            get_text(language, "quiz_reset_hint"),
            reply_markup=quiz_reply_keyboard(language),
        )
        if not start_question:
            return True

        return await self.load_next(
            bot=bot,
            chat_id=chat_id,
            state=state,
            telegram_id=telegram_id,
            language=language,
            restart_if_complete=False,
        )

    async def process_answer(
        self,
        *,
        bot: Bot,
        chat_id: int,
        state: FSMContext,
        telegram_id: int,
        language: str,
        question: dict,
        answer_id: int,
    ) -> bool:
        try:
            result = await self.api.submit_quiz_answer(
                telegram_id=telegram_id,
                test_id=question["id"],
                answer_id=answer_id,
                language=language,
            )
        except (PaymentRequiredError, BlockedUserError, NotFoundError, ApiClientError) as exc:
            state_data = await state.get_data()
            is_premium = bool(state_data.get("is_premium"))
            if isinstance(exc, PaymentRequiredError) and isinstance(exc.payload, dict):
                is_premium = bool(exc.payload.get("progress", {}).get("is_premium"))
            return await self._send_api_error(
                bot=bot,
                chat_id=chat_id,
                state=state,
                language=language,
                exc=exc,
                is_premium=is_premium,
            )

        is_premium = bool(result.get("progress", {}).get("is_premium"))
        keyboard = quiz_reply_keyboard(language, is_premium=is_premium)

        progress = result.get("progress") or {}
        if progress.get("phone_prompt_needed"):
            await state.set_state(RegistrationState.waiting_for_phone)
            await state.update_data(language=language, awaiting_phone_for_quiz=True)
            await bot.send_message(
                chat_id,
                get_text(language, "phone_after_three", remaining=max(int(progress.get("free_limit", 10)) - 3, 0)),
                reply_markup=phone_keyboard(language),
            )
            return False
        if (
            not is_premium
            and progress.get("needs_subscription")
            and (result.get("result_summary") or {}).get("total_count")
        ):
            summary = result["result_summary"]
            await state.clear()
            messages = [
                get_text(
                    language,
                    "quiz_final_result",
                    correct=summary["correct_count"],
                    total=summary["total_count"],
                )
            ]
            if summary["better_than_percent"] is not None:
                messages.append(get_text(
                    language,
                    "quiz_percentile",
                    percent=summary["better_than_percent"],
                    users=summary["comparison_count"],
                ))
            remaining = max(
                int(progress.get("total_questions", 0))
                - int(progress.get("free_limit", 0)),
                0,
            )
            messages.append(get_text(language, "quiz_more_questions", count=remaining))
            messages.append(get_text(language, "quiz_subscription_required", free_limit=progress.get("free_limit", 10)))
            prompt = await bot.send_message(
                chat_id,
                "\n\n".join(messages),
                reply_markup=keyboard,
            )
            await send_subscription_offers(
                bot=bot,
                chat_id=chat_id,
                language=language,
                api_client=self.api,
                telegram_id=telegram_id,
                prompt_message_id=prompt.message_id,
            )
            return False

        if result.get("is_round_complete"):
            await state.clear()
            await bot.send_message(
                chat_id,
                get_text(language, "quiz_round_complete"),
                reply_markup=keyboard,
            )
            return False

        return await self.load_next(
            bot=bot,
            chat_id=chat_id,
            state=state,
            telegram_id=telegram_id,
            language=language,
        )
