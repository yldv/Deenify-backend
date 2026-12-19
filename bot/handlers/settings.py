import logging

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from bot.api_client import ApiClientError, NotFoundError
from bot.context import get_language, preserve_language
from bot.handlers.common import require_registered_user, resolve_is_premium, show_home_menu
from bot.handlers.feedback import start_feedback_survey
from bot.keyboards import home_keyboard, language_keyboard, phone_keyboard, settings_keyboard
from bot.services.payment import send_subscription_offers
from bot.services.subscription import build_subscription_summary
from bot.states import ChoosingLanguage, RegistrationState, SettingsState
from bot.texts import all_button_texts, get_text

router = Router()
logger = logging.getLogger(__name__)


async def show_settings_menu(
    message: Message, state: FSMContext, language: str, is_premium: bool = False
):
    await state.set_state(SettingsState.menu)
    await message.answer(
        get_text(language, "settings_section"),
        reply_markup=settings_keyboard(language, is_premium=is_premium),
    )


@router.message(F.text.in_(all_button_texts("settings")))
async def open_settings(message: Message, state: FSMContext, api_client):
    registered = await require_registered_user(message, state, api_client)
    if not registered:
        return
    _, language = registered
    is_premium = await resolve_is_premium(api_client, message.from_user.id)
    await show_settings_menu(message, state, language, is_premium=is_premium)


@router.message(StateFilter(None, SettingsState.menu), F.text.in_(all_button_texts("settings_phone")))
async def settings_phone(message: Message, state: FSMContext):
    language = await get_language(state)
    await state.set_state(RegistrationState.waiting_for_phone)
    await state.update_data(language=language, return_to="settings", awaiting_phone_for_quiz=False)
    await message.answer(get_text(language, "phone_prompt"), reply_markup=phone_keyboard(language))


@router.message(F.text.in_(all_button_texts("buy_premium_button")))
async def buy_premium(message: Message, state: FSMContext, api_client):
    """Premium can be purchased at any time, even before the free questions run out."""
    registered = await require_registered_user(message, state, api_client)
    if not registered:
        return
    user, language = registered

    if user.get("is_premium"):
        await message.answer(
            get_text(language, "buy_premium_already_active")
            + "\n\n"
            + build_subscription_summary(language=language, user=user),
            reply_markup=home_keyboard(language, is_premium=True),
        )
        return

    await send_subscription_offers(
        bot=message.bot,
        chat_id=message.chat.id,
        language=language,
        api_client=api_client,
        telegram_id=message.from_user.id,
    )


@router.message(StateFilter(None, SettingsState.menu), F.text.in_(all_button_texts("settings_subscription_status")))
async def show_subscription_status(message: Message, state: FSMContext, api_client):
    # Telegram keeps reply keyboards after a restart; MemoryStorage does not
    # keep their FSM state. Accept those buttons and restore the settings menu.
    await state.set_state(SettingsState.menu)
    language = await get_language(state)
    try:
        user = await api_client.get_user(telegram_id=message.from_user.id)
    except NotFoundError:
        await message.answer(get_text(language, "not_found"), reply_markup=home_keyboard(language))
        return
    except ApiClientError:
        logger.exception(
            "Failed to load subscription status telegram_id=%s",
            message.from_user.id,
        )
        await message.answer(get_text(language, "error"))
        return

    if user.get("is_blocked"):
        text = get_text(language, "settings_subscription_blocked")
    else:
        text = build_subscription_summary(language=language, user=user)

    await message.answer(
        text, reply_markup=settings_keyboard(language, is_premium=bool(user.get("is_premium")))
    )

    subscription = user.get("subscription") or {}
    if not user.get("is_premium") and subscription.get("status") in {
        "free",
        "free_exhausted",
        "expired",
        "pending_payment",
    }:
        await send_subscription_offers(
            bot=message.bot,
            chat_id=message.chat.id,
            language=language,
            api_client=api_client,
            telegram_id=message.from_user.id,
        )


@router.message(F.text.in_(all_button_texts("settings_invite_friends")))
async def settings_invite_friends(message: Message, state: FSMContext, api_client):
    registered = await require_registered_user(message, state, api_client)
    if not registered:
        return
    _, language = registered
    try:
        data = await api_client.get_referral(telegram_id=message.from_user.id)
    except NotFoundError:
        await message.answer(get_text(language, "not_found"), reply_markup=home_keyboard(language))
        return
    except ApiClientError:
        logger.exception("Failed to load referral info telegram_id=%s", message.from_user.id)
        await message.answer(get_text(language, "error"), reply_markup=home_keyboard(language))
        return

    text = get_text(
        language,
        "referral_panel",
        link=data.get("link") or "—",
        invited=data.get("invited_count", 0),
        paid=data.get("paid_count", 0),
        monthly=data.get("bonus_days_monthly", 0),
        yearly=data.get("bonus_days_yearly", 0),
    )
    is_premium = await resolve_is_premium(api_client, message.from_user.id)
    await message.answer(
        text,
        reply_markup=home_keyboard(language, is_premium=is_premium),
        parse_mode="HTML",
        disable_web_page_preview=True,
    )


@router.message(StateFilter(None, SettingsState.menu), F.text.in_(all_button_texts("settings_cancel_subscription")))
async def settings_cancel_subscription(message: Message, state: FSMContext, api_client):
    await state.set_state(SettingsState.menu)
    language = await get_language(state)
    try:
        result = await api_client.cancel_subscription(telegram_id=message.from_user.id)
    except NotFoundError:
        await message.answer(get_text(language, "not_found"), reply_markup=settings_keyboard(language))
        return
    except ApiClientError:
        logger.exception("Failed to cancel subscription telegram_id=%s", message.from_user.id)
        await message.answer(get_text(language, "error"), reply_markup=settings_keyboard(language))
        return

    if not result.get("had_premium") and not result.get("had_renewal"):
        await message.answer(
            get_text(language, "cancel_no_subscription"),
            reply_markup=settings_keyboard(language),
        )
        return

    await message.answer(
        get_text(language, "cancel_done"),
        reply_markup=settings_keyboard(language),
    )
    await start_feedback_survey(
        message=message, state=state, language=language, context="canceled"
    )


@router.message(StateFilter(None, SettingsState.menu), F.text.in_(all_button_texts("change_language")))
async def settings_change_language(message: Message, state: FSMContext):
    language = await get_language(state)
    await state.update_data(return_to="settings")
    await state.set_state(ChoosingLanguage.language)
    await message.answer(
        get_text(language, "choose_language"),
        reply_markup=language_keyboard(),
    )


@router.message(StateFilter(None, SettingsState.menu), F.text.in_(all_button_texts("back")))
async def settings_back(message: Message, state: FSMContext, api_client):
    language = await preserve_language(state)
    is_premium = await resolve_is_premium(api_client, message.from_user.id)
    await show_home_menu(message, language, is_premium=is_premium)
