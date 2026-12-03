from django.core.exceptions import ValidationError

from api_fhir_r4.models import Subscription
from core.validation import BaseModelValidation


class SubscriptionValidation(BaseModelValidation):
    OBJECT_TYPE = Subscription

    @classmethod
    def validate_create(cls, user, **data):
        super().validate_create(user, **data)
        cls._validate_endpoint(data)

    @classmethod
    def validate_update(cls, user, **data):
        super().validate_update(user, **data)
        cls._validate_endpoint(data)

    @classmethod
    def validate_delete(cls, user, **data):
        super().validate_delete(user, **data)

    @staticmethod
    def _validate_endpoint(data):
        if "endpoint" not in data:
            return
        from api_fhir_r4.subscriptions.endpointPolicy import (
            EndpointNotAllowed,
            check_endpoint,
        )

        try:
            check_endpoint(data["endpoint"])
        except EndpointNotAllowed as e:
            raise ValidationError(f"Subscription endpoint not allowed: {e}") from e
