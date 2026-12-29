"""What a service raises when it refuses a request. app/api/errors.py maps each one to a status code."""


class ServiceError(Exception):
    """Base class. The message is shown to the API's caller."""


class InvalidInput(ServiceError):
    """The request contradicts what we have stored (e.g. another job's order id)."""


class PaymentNotAuthorized(ServiceError):
    """PayPal answered, but the funds are not held as expected."""


class NotFound(ServiceError):
    pass


class Conflict(ServiceError):
    """The job or cleaner is not in a state that allows this."""


class MissingPhotos(ServiceError):
    """The job can't be submitted without before and after photos."""


class UpstreamError(ServiceError):
    """PayPal or the vision provider failed; the caller can retry."""
