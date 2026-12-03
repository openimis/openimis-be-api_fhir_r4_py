from copy import deepcopy

from django.utils.module_loading import import_string
from drf_spectacular.utils import inline_serializer
from rest_framework import fields
from rest_framework.exceptions import ValidationError, APIException, PermissionDenied

from api_fhir_r4.configurations import R4SubscriptionConfig
from api_fhir_r4.subscriptions import SubscriptionConverter
from api_fhir_r4.models import Subscription
from api_fhir_r4.serializers import BaseFHIRSerializer
from api_fhir_r4.services import SubscriptionService
from api_fhir_r4.mixins import RetrieveModelMixin


class SubscriptionSerializer(BaseFHIRSerializer, RetrieveModelMixin):
    fhirConverter = SubscriptionConverter
    _error_while_saving = "Error while saving a subscription: %(msg)s"

    # FHIR resource named in the criteria -> (module config class, attribute holding
    # its read right). The right is read from the config class when the request is
    # made (OP-3351): a list copied at import time misses a ModuleConfiguration
    # override, and is empty when this module is imported before the other module's
    # `ready()` has run.
    resource_permissions = {
        "patient": ("insuree.apps.InsureeConfig", "gql_query_insurees_perms"),
        "invoice": ("invoice.apps.InvoiceConfig", "gql_invoice_search_perms"),
        "organisation": (
            "location.apps.LocationConfig",
            "gql_query_health_facilities_perms",
        ),
        "claim": ("claim.apps.ClaimConfig", "gql_query_claims_perms"),
    }

    @classmethod
    def get_resource_read_perms(cls, resource):
        config_path, attribute = cls.resource_permissions[resource]
        try:
            config = import_string(config_path)
        except ImportError:
            # The module behind the resource is not installed: nothing to subscribe to.
            return []
        return getattr(config, attribute, None) or []

    def create(self, validated_data):
        user = self.user or self.context["request"].user
        self.check_resource_rights(user, validated_data)
        service = SubscriptionService(user)
        copied_data = deepcopy(validated_data)
        if "_state" in copied_data:
            del copied_data["_state"]
        if "_original_state" in copied_data:
            del copied_data["_original_state"]
        result = service.create(copied_data)
        return self.get_result_object(result)

    def update(self, instance, validated_data):
        user = self.user or self.context["request"].user
        self.check_instance_id(instance, validated_data)
        self.check_object_owner(user, instance)
        self.check_resource_rights(user, validated_data)
        service = SubscriptionService(user)
        copied_data = {
            key: value
            for key, value in deepcopy(validated_data).items()
            if value is not None
        }
        copied_data["id"] = instance.id
        if "_state" in copied_data:
            del copied_data["_state"]
        if "_original_state" in copied_data:
            del copied_data["_original_state"]
        result = service.update(copied_data)
        return self.get_result_object(result)

    def get_result_object(self, result):
        if result.get("success", False):
            return Subscription.objects.get(id=result["data"]["id"])
        else:
            raise APIException(
                self._error_while_saving % {"msg": result.get("message", "Unknown")}
            )

    def check_resource_rights(self, user, data):
        resource = (
            data.get("criteria", {})
            .get(R4SubscriptionConfig.get_fhir_sub_criteria_key_resource(), "")
            .lower()
        )
        if not resource or resource not in self.resource_permissions:
            raise ValidationError(
                self._error_while_saving % {"msg": f"Invalid resource ({resource})"}
            )

        perms = self.get_resource_read_perms(resource)
        # An empty right list would let anybody in: refuse instead.
        if not perms or not user.has_perms(perms):
            raise PermissionDenied(
                detail=self._error_while_saving
                % {"msg": f"You have no permissions to subscribe to {resource}"}
            )

    def check_object_owner(self, user, instance):
        if str(user.id).lower() != str(instance.user_created.id).lower():
            raise APIException(
                self._error_while_saving
                % {"msg": "You are not the owner of this subscription"}
            )

    def check_instance_id(self, instance, validated_data):
        if validated_data["id"] and str(instance.id) != validated_data["id"]:
            raise APIException(
                self._error_while_saving % {"msg": "Invalid ID in the payload"}
            )


class SubscriptionSerializerSchema(SubscriptionSerializer):
    resourceType = fields.CharField(read_only=True)
    id = fields.UUIDField(read_only=True)
    status = fields.CharField()
    end = fields.DateTimeField()
    reason = fields.CharField()
    criteria = fields.CharField()
    channel = inline_serializer(
        name="ChannelSerializer",
        fields={
            "type": fields.CharField(),
            "endpoint": fields.CharField(),
            "header": fields.ListField(
                child=fields.CharField(), min_length=0, max_length=1
            ),
        },
    )
