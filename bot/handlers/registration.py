import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.api_client import ApiClientError
from bot.handlers.common import show_home_menu, user_full_name
from bot.keyboards import phone_keyboard
from bot.services.quiz import QuizMessenger
from bot.states import RegistrationState
from bot.texts import get_text, normalize_language

router = Router()
logger = logging.getLogger(__name__)


@router.message(RegistrationState.waiting_for_phone, F.contact)
async def phone_received(message: Message, state: FSMContext, api_client):
    data = await state.get_data()
    language = normalize_language(data.get("language", "uz"))

    contact = message.contact
    if not contact or contact.user_id != message.from_user.id:
        await message.answer(
            get_text(language, "phone_invalid"),
            reply_markup=phone_keyboard(language),
        )
        return

    try:
        await api_client.get_or_create_user(
            telegram_id=message.from_user.id,
            full_name=user_full_name(message),
            username=message.from_user.username or "",
            language=language,
            phone_number=contact.phone_number,
            referred_by=data.get("referrer_id"),
            source=data.get("source", ""),
        )
    except ApiClientError as exc:
        logger.exception(
            "Phone registration failed: method=%s url=%s status=%s response=%s",
            exc.method,
            exc.url,
            exc.status,
            exc.response_text,
        )
        await message.answer(get_text(language, "error"), reply_markup=phone_keyboard(language))
        return

    awaiting_quiz = bool(data.get("awaiting_phone_for_quiz"))
    await state.clear()
    await state.update_data(language=language)
    await message.answer(get_text(language, "registration_success"))
    if awaiting_quiz:
        await QuizMessenger(api_client).load_next(
            bot=message.bot,
            chat_id=message.chat.id,
            state=state,
            telegram_id=message.from_user.id,
            language=language,
        )
    else:
        await show_home_menu(message, language)


@router.message(RegistrationState.waiting_for_phone, F.text.in_({"⏭ Keyinroq", "⏭ Кейинроқ", "⏭ Позже"}))
async def skip_phone(message: Message, state: FSMContext, api_client):
    data = await state.get_data()
    language = normalize_language(data.get("language", "uz"))
    try:
        await api_client.get_or_create_user(
            telegram_id=message.from_user.id,
            full_name=user_full_name(message),
            username=message.from_user.username or "",
            language=language,
            referred_by=data.get("referrer_id"),
            source=data.get("source", ""),
        )
    except ApiClientError:
        await message.answer(get_text(language, "error"))
        return
    await state.clear()
    await show_home_menu(message, language)
