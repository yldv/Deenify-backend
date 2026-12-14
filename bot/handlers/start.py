import logging

from aiogram import F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot.api_client import ApiClientError, NotFoundError
from bot.context import preserve_language
from bot.handlers.common import require_registered_user, resolve_is_premium, show_home_menu, user_full_name
from bot.handlers.settings import show_settings_menu
from bot.services.quiz import QuizMessenger
from bot.keyboards import home_keyboard, language_keyboard
from bot.states import ChoosingLanguage
from bot.texts import (
    LANGUAGE_BUTTON_TEXTS,
    LANGUAGE_BUTTON_TO_CODE_UI,
    get_text,
    normalize_language,
)

router = Router()
logger = logging.getLogger(__name__)


def _parse_referrer_id(command: CommandObject | None, telegram_id: int):
    """Extract the inviter id from a /start ref_<id> deep link (never self)."""
    if not command or not command.args:
        return None
    args = command.args.strip()
    if not args.startswith("ref_"):
        return None
    raw = args[len("ref_"):]
    if not raw.isdigit():
        return None
    referrer_id = int(raw)
    return referrer_id if referrer_id != telegram_id else None


def _parse_source(command: CommandObject | None):
    if not command or not command.args:
        return ""
    source = command.args.strip().lower()
    return source if source in {"yt", "ig", "tt"} else ""


@router.message(CommandStart())
async def start_command(
    message: Message,
    state: FSMContext,
    api_client,
    command: CommandObject | None = None,
):
    referrer_id = _parse_referrer_id(command, message.from_user.id)
    source = _parse_source(command)
    try:
        user = await api_client.get_user(telegram_id=message.from_user.id)
    except NotFoundError:
        user = None
    except ApiClientError:
        await message.answer(get_text("uz", "error"))
        return

    if user and user.get("is_registered"):
        language = normalize_language(user.get("language", "uz"))
        if referrer_id or source:
            # Attach the inviter even for an already-registered user (the backend
            # only links them if they have no inviter yet and have not paid).
            try:
                await api_client.get_or_create_user(
                    telegram_id=message.from_user.id,
                    full_name=user_full_name(message),
                    username=message.from_user.username or "",
                    language=language,
                    referred_by=referrer_id,
                    source=source,
                )
            except ApiClientError:
                logger.warning("Failed to attach referrer for registered user")
        await preserve_language(state, language)
        await show_home_menu(message, language, is_premium=bool(user.get("is_premium")))
        return

    if user:
        language = normalize_language(user.get("language", "uz"))
        if referrer_id or source:
            try:
                await api_client.get_or_create_user(
                    telegram_id=message.from_user.id,
                    full_name=user_full_name(message),
                    username=message.from_user.username or "",
                    language=language,
                    referred_by=referrer_id,
                    source=source,
                )
            except ApiClientError:
                logger.warning("Failed to attach start attribution for phone-less user")
        await state.clear()
        await state.update_data(language=language)
        await QuizMessenger(api_client).load_next(
            bot=message.bot,
            chat_id=message.chat.id,
            state=state,
            telegram_id=message.from_user.id,
            language=language,
            restart_if_complete=True,
        )
        return

    try:
        await api_client.get_or_create_user(
            telegram_id=message.from_user.id,
            full_name=user_full_name(message),
            username=message.from_user.username or "",
            language="uz",
            referred_by=referrer_id,
            source=source,
        )
    except ApiClientError:
        await message.answer(get_text("uz", "error"))
        return
    await state.clear()
    await state.update_data(language="uz")
    await QuizMessenger(api_client).load_next(
        bot=message.bot,
        chat_id=message.chat.id,
        state=state,
        telegram_id=message.from_user.id,
        language="uz",
        restart_if_complete=True,
    )


@router.message(ChoosingLanguage.language, F.text.in_(LANGUAGE_BUTTON_TEXTS))
async def language_selected(message: Message, state: FSMContext, api_client):
    language = normalize_language(LANGUAGE_BUTTON_TO_CODE_UI[message.text])
    telegram_id = message.from_user.id
    data = await state.get_data()

    try:
        try:
            existing = await api_client.get_user(telegram_id=telegram_id)
        except NotFoundError:
            existing = None

        is_registered = bool(existing and existing.get("is_registered"))
        return_to = data.get("return_to")

        if is_registered:
            user = await api_client.change_language(telegram_id=telegram_id, language=language)
            language = normalize_language(user.get("language", language))
            await state.update_data(language=language, return_to=None)
            await message.answer(get_text(language, "language_updated"))
            is_premium = bool(user.get("is_premium"))
            if return_to == "settings":
                await show_settings_menu(message, state, language, is_premium=is_premium)
            else:
                await preserve_language(state, language)
                await show_home_menu(message, language, is_premium=is_premium)
        else:
            await api_client.get_or_create_user(
                telegram_id=telegram_id,
                full_name=user_full_name(message),
                username=message.from_user.username or "",
                language=language,
                referred_by=data.get("referrer_id"),
                source=data.get("source", ""),
            )
            await state.clear()
            await state.update_data(language=language)
            await QuizMessenger(api_client).load_next(
                bot=message.bot,
                chat_id=message.chat.id,
                state=state,
                telegram_id=telegram_id,
                language=language,
                restart_if_complete=True,
            )
    except ApiClientError as exc:
        logger.exception(
            "Language selection API request failed: method=%s url=%s status=%s response=%s",
            exc.method,
            exc.url,
            exc.status,
            exc.response_text,
        )
        await message.answer(get_text(language, "error"), reply_markup=language_keyboard())


@router.message(ChoosingLanguage.language)
async def invalid_language(message: Message, state: FSMContext):
    data = await state.get_data()
    language = normalize_language(data.get("language", "uz"))
    await message.answer(
        get_text(language, "choose_language_button_hint"),
        reply_markup=language_keyboard(),
    )


@router.callback_query(F.data == "back_menu")
async def back_to_menu(callback: CallbackQuery, state: FSMContext, api_client):
    if not callback.message or not callback.from_user:
        await callback.answer()
        return
    registered = await require_registered_user(
        callback.message,
        state,
        api_client,
        telegram_id=callback.from_user.id,
    )
    if not registered:
        await callback.answer()
        return
    _, language = registered
    is_premium = await resolve_is_premium(api_client, callback.from_user.id)
    await callback.message.answer(
        get_text(language, "home_menu"),
        reply_markup=home_keyboard(language, is_premium=is_premium),
    )
    await callback.answer()
