import logging

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.api_client import ApiClientError
from bot.handlers.common import show_home_menu, user_full_name
from bot.keyboards import phone_keyboard
from bot.services.quiz import QuizMessenger
from bot.states import RegistrationState
from bot.texts import all_button_texts, get_text, normalize_language

router = Router()
logger = logging.getLogger(__name__)


@router.message(RegistrationState.waiting_for_phone, F.contact)
async def phone_received(message: Message, state: FSMContext, api_client):
    data = await state.get_data()
    language = normalize_language(data.get("language", "uz"))

    contact = message.contact
    if not contact or contact.user_id != message.from_user.id:
        allow_skip = True
        await message.answer(
            get_text(language, "phone_invalid"),
            reply_markup=phone_keyboard(language, allow_skip=allow_skip),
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
        allow_skip = True
        await message.answer(
            get_text(language, "error"),
            reply_markup=phone_keyboard(language, allow_skip=allow_skip),
        )
        return

    quiz_action = (
        "resume" if data.get("awaiting_phone_for_quiz")
        else "start" if data.get("start_quiz_after_phone")
        else ""
    )
    return_to_settings = data.get("return_to") == "settings"
    await state.clear()
    await state.update_data(language=language)
    await message.answer(get_text(language, "registration_success"))
    if return_to_settings:
        from bot.handlers.settings import show_settings_menu
        from bot.handlers.common import resolve_is_premium

        await show_settings_menu(message, state, language, is_premium=await resolve_is_premium(api_client, message.from_user.id))
    elif quiz_action:
        await QuizMessenger(api_client).load_next(
            bot=message.bot,
            chat_id=message.chat.id,
            state=state,
            telegram_id=message.from_user.id,
            language=language,
            restart_if_complete=(quiz_action == "start"),
        )
    else:
        await show_home_menu(message, language)


@router.message(RegistrationState.waiting_for_phone, F.text.in_(all_button_texts("skip_phone") | {"⏭ Keyinroq", "⏭ Кейинроқ", "⏭ Позже"}))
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
    start_quiz = bool(data.get("start_quiz_after_phone"))
    resume_quiz = bool(data.get("awaiting_phone_for_quiz"))
    return_to_settings = data.get("return_to") == "settings"
    await state.clear()
    await state.update_data(language=language)
    if return_to_settings:
        from bot.handlers.settings import show_settings_menu
        from bot.handlers.common import resolve_is_premium

        await show_settings_menu(message, state, language, is_premium=await resolve_is_premium(api_client, message.from_user.id))
    elif start_quiz or resume_quiz:
        await QuizMessenger(api_client).load_next(
            bot=message.bot,
            chat_id=message.chat.id,
            state=state,
            telegram_id=message.from_user.id,
            language=language,
            restart_if_complete=start_quiz,
        )
    else:
        await show_home_menu(message, language)
