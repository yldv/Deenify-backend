from django import forms
from django.contrib import admin
from django.utils import timezone

from bot.texts import all_button_texts

from .models import (
    ActiveTelegramUser,
    ClickOrder,
    ClickCardCheckout,
    ClickRenewal,
    ClickRenewalAttempt,
    ClickTransaction,
    Feedback,
    SubscriptionPlan,
    TelegramUser,
    UserPremiumSubscription,
)

_HOME_BUTTON_KEYS = (
    "take_test",
    "restart_from_start",
    "buy_premium_button",
    "settings_invite_friends",
    "settings",
)
_HOME_BUTTON_TEXTS = set().union(*(all_button_texts(key) for key in _HOME_BUTTON_KEYS))


class RenewalAuditAdmin(admin.ModelAdmin):
    """Audit metadata only: never expose encrypted payment tokens in admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


class RenewalScheduleForm(forms.ModelForm):
    class Meta:
        model = ClickRenewal
        fields = ("next_charge_at",)
        help_texts = {"next_charge_at": "Keyingi to'lov vaqti. Premium muddati tugamaguncha pul yechilmaydi."}

    def clean(self):
        data = super().clean()
        if self.instance.pk and "next_charge_at" in self.changed_data:
            # The admin change form runs in an atomic transaction. Serialize
            # schedule edits with the worker's durable debit claim.
            current = ClickRenewal.objects.select_for_update().get(pk=self.instance.pk)
            if current.enabled and not data.get("next_charge_at"):
                self.add_error("next_charge_at", "Faol avtouzaytirish uchun vaqtni kiriting.")
            if ClickRenewalAttempt.objects.filter(renewal=current, state__in=("processing", "uncertain")).exists():
                self.add_error("next_charge_at", "Natijasi aniqlanmagan to'lov bor. Avval uning holatini tekshiring.")
        return data


@admin.register(ClickRenewal)
class ClickRenewalAdmin(RenewalAuditAdmin):
    form = RenewalScheduleForm
    list_display = ("id", "user", "plan", "enabled", "verified", "next_charge_at")
    list_filter = ("enabled", "verified")
    fields = ("user", "plan", "amount", "period", "duration", "enabled", "verified", "consent_at", "next_charge_at")
    readonly_fields = ("user", "plan", "amount", "period", "duration", "enabled", "verified", "consent_at")

    def has_change_permission(self, request, obj=None):
        return admin.ModelAdmin.has_change_permission(self, request, obj)

    def save_model(self, request, obj, form, change):
        if "next_charge_at" in form.changed_data:
            obj.save(update_fields=("next_charge_at", "updated_at"))


@admin.register(ClickRenewalAttempt)
class ClickRenewalAttemptAdmin(RenewalAuditAdmin):
    list_display = ("id", "renewal", "order", "due_at", "state", "created_at")
    list_filter = ("state",)
    fields = ("renewal", "order", "due_at", "state", "created_at", "updated_at")

    def get_model_perms(self, request):
        return {}


@admin.register(ClickCardCheckout)
class ClickCardCheckoutAdmin(RenewalAuditAdmin):
    list_display = ("id", "order", "state", "verified", "auto_renew_requested", "created_at")
    list_filter = ("state", "auto_renew_requested")
    fields = ("order", "state", "verified", "auto_renew_requested", "consent_at", "period", "duration", "created_at")

    def get_model_perms(self, request):
        return {}


class TelegramUserAdminBase(admin.ModelAdmin):
    list_display = (
        "telegram_id",
        "username",
        "full_name",
        "phone_number",
        "source",
        "language",
        "quiz_round",
        "free_tests_taken",
        "bot_is_active",
        "is_blocked",
        "has_active_premium",
        "premium_starts_at",
        "premium_expires_at",
        "last_activity_display",
        "created_at",
    )
    list_filter = ("language", "source", "bot_is_active", "is_blocked", "created_at")
    search_fields = ("telegram_id", "username", "full_name", "first_name", "last_name", "phone_number")
    readonly_fields = ("created_at", "updated_at", "last_seen_at")
    fieldsets = (
        (
            "Telegram profil",
            {"fields": ("telegram_id", "username", "full_name", "first_name", "last_name", "language")},
        ),
        ("Aloqa", {"fields": ("phone_number",)}),
        ("Manba", {"fields": ("source",)}),
        (
            "Test va cheklovlar",
            {"fields": ("quiz_round", "free_tests_taken", "bot_is_active", "is_blocked")},
        ),
        ("Vaqt", {"fields": ("created_at", "updated_at", "last_seen_at"), "classes": ("collapse",)}),
    )

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related("premium_subscriptions__plan")

    @admin.display(boolean=True, description="Premium faol")
    def has_active_premium(self, obj):
        return obj.has_active_premium()

    @admin.display(description="Oxirgi faollik", ordering="last_seen_at")
    def last_activity_display(self, obj):
        if not obj.last_seen_at:
            return "—"
        return timezone.localtime(obj.last_seen_at).strftime("%d.%m.%Y %H:%M:%S")

    @admin.display(description="Premium boshlandi")
    def premium_starts_at(self, obj):
        subscription = self._current_subscription(obj)
        if not subscription:
            return "—"
        return timezone.localtime(subscription.starts_at).strftime("%d.%m.%Y %H:%M")

    @admin.display(description="Premium tugaydi")
    def premium_expires_at(self, obj):
        subscription = self._current_subscription(obj)
        if not subscription:
            return "—"
        if subscription.expires_at is None:
            return "∞"
        return timezone.localtime(subscription.expires_at).strftime("%d.%m.%Y %H:%M")

    @staticmethod
    def _current_subscription(obj):
        now = timezone.now()
        for subscription in obj.premium_subscriptions.all():
            if (
                subscription.is_active
                and subscription.starts_at <= now
                and (subscription.expires_at is None or subscription.expires_at > now)
            ):
                return subscription
        return None


@admin.register(TelegramUser)
class TelegramUserAdmin(TelegramUserAdminBase):
    pass


@admin.register(ActiveTelegramUser)
class ActiveTelegramUserAdmin(TelegramUserAdminBase):
    list_display = tuple(
        field for field in TelegramUserAdminBase.list_display if field != "bot_is_active"
    )
    list_filter = ("language", "is_blocked", "created_at")

    def get_queryset(self, request):
        return super().get_queryset(request).filter(bot_is_active=True)

    def has_add_permission(self, request):
        return False


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = ("name", "price", "currency", "duration", "period", "is_active")
    list_filter = ("period", "is_active", "currency")
    search_fields = ("name", "name_uz", "name_ru")
    ordering = ("sort_order", "price")
    fieldsets = (
        (
            "Narx va muddat",
            {"fields": ("price", "currency", "duration", "period", "is_active", "sort_order")},
        ),
        ("O'zbekcha (lotin)", {"fields": ("name_uz", "description_uz"), "classes": ("deenify-fs-uz",)}),
        ("Ўzbekcha (kirill)", {"fields": ("name_uz_cy", "description_uz_cy"), "classes": ("deenify-fs-uz-cy",)}),
        ("Ruscha", {"fields": ("name_ru", "description_ru"), "classes": ("deenify-fs-ru",)}),
    )

    def save_model(self, request, obj, form, change):
        if obj.name_uz and not obj.name:
            obj.name = obj.name_uz
        if obj.description_uz and not obj.description:
            obj.description = obj.description_uz
        super().save_model(request, obj, form, change)


@admin.register(UserPremiumSubscription)
class UserPremiumSubscriptionAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "plan",
        "source",
        "starts_at",
        "expires_at",
        "is_active",
        "is_current",
        "auto_renew_enabled",
    )
    list_filter = ("is_active", "source", "plan", "starts_at", "expires_at")
    search_fields = ("user__telegram_id", "user__username", "plan__name")
    readonly_fields = ("created_at", "updated_at", "auto_renew_enabled")
    autocomplete_fields = ("user", "plan", "source_order")
    ordering = ("-starts_at",)

    def get_queryset(self, request):
        return UserPremiumSubscription.current_queryset().select_related("user__click_renewal", "plan")

    @admin.display(boolean=True, description="Avtouzaytirish", ordering="user__click_renewal__enabled")
    def auto_renew_enabled(self, obj):
        renewal = getattr(obj.user, "click_renewal", None)
        return bool(renewal and renewal.enabled and renewal.plan_id == obj.plan_id)

    @admin.display(boolean=True, description="Joriy")
    def is_current(self, obj):
        return obj.is_current


@admin.register(Feedback)
class FeedbackAdmin(admin.ModelAdmin):
    list_display = ("user", "context", "reason", "short_text", "created_at")
    list_filter = ("context", "reason", "created_at")
    search_fields = ("user__telegram_id", "user__username", "text")
    readonly_fields = ("created_at", "updated_at")
    autocomplete_fields = ("user",)
    ordering = ("-created_at",)

    @admin.display(description="Matn")
    def short_text(self, obj):
        if obj.text in _HOME_BUTTON_TEXTS:
            return "Bot tugmasi bosilgan"
        return (obj.text[:60] + "…") if len(obj.text or "") > 60 else (obj.text or "")


class ClickTransactionInline(admin.TabularInline):
    model = ClickTransaction
    extra = 0
    readonly_fields = (
        "transaction_id",
        "status",
        "amount",
        "currency",
        "performed_at",
        "created_at",
    )
    can_delete = False


@admin.action(description="Tanlangan to'lanmagan buyurtmalarni o'chirish")
def delete_unpaid_click_orders(modeladmin, request, queryset):
    unpaid = queryset.exclude(status=ClickOrder.Status.PAID)
    count = unpaid.count()
    if not count:
        modeladmin.message_user(
            request, "Tanlovda to'lanmagan buyurtmalar yo'q.", level="warning"
        )
        return
    unpaid.delete()
    modeladmin.message_user(request, f"{count} ta to'lanmagan buyurtma o'chirildi.")


@admin.register(ClickOrder)
class ClickOrderAdmin(admin.ModelAdmin):
    list_display = (
        "merchant_order_id",
        "order_id",
        "user",
        "plan",
        "amount",
        "currency",
        "status",
        "click_trans_id",
        "paid_at",
        "payment_reminder_eligible",
        "payment_reminder_sent_at",
    )
    list_filter = (
        "status",
        "currency",
        "payment_reminder_eligible",
        "payment_reminder_sent_at",
        "created_at",
        "paid_at",
    )
    search_fields = (
        "order_id",
        "merchant_order_id",
        "click_trans_id",
        "user__telegram_id",
        "user__username",
    )
    readonly_fields = (
        "created_at",
        "updated_at",
        "paid_at",
        "payment_reminder_sent_at",
        "checkout_url",
        "request_payload",
        "response_payload",
    )
    autocomplete_fields = ("user", "plan")
    inlines = (ClickTransactionInline,)
    actions = (delete_unpaid_click_orders,)


@admin.register(ClickTransaction)
class ClickTransactionAdmin(admin.ModelAdmin):
    list_display = (
        "transaction_id",
        "order",
        "status",
        "amount",
        "currency",
        "performed_at",
    )
    list_filter = ("status", "currency", "created_at", "performed_at")
    search_fields = ("transaction_id", "order__order_id", "order__user__telegram_id")
    readonly_fields = ("created_at", "updated_at", "provider_payload")
    autocomplete_fields = ("order",)
