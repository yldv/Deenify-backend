class PaymentRequired(Exception):
    pass


class QuizCompleted(Exception):
    """All questions in the current round are answered."""


class PhoneRequired(Exception):
    """A phone number is needed to continue after the first three answers."""
