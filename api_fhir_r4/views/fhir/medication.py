from rest_framework import viewsets

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, MultiIdentifierUpdateMixin
from api_fhir_r4.model_retrievers import (
    CodeIdentifierModelRetriever,
    UUIDIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiMedicationPermissions
from api_fhir_r4.serializers import MedicationSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from django.db.models import Q
from api_fhir_r4.converters.medicationConverter import MedicationConverter
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    identifier,
    logical_id,
    tokens,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from medical.models import Item


class MedicationViewSet(
    ResourceSearchMixin,
    BaseFHIRView,
    MultiIdentifierRetrieverMixin,
    MultiIdentifierUpdateMixin,
    viewsets.ModelViewSet,
):
    search_parameters = {
        "identifier": identifier("code"),
        "_id": logical_id(),
        "code": tokens(
            lambda value: Q(code__isnull=False) if value is None else Q(code=value),
            system=MedicationConverter.medical_item_system,
        ),
    }

    retrievers = [UUIDIdentifierModelRetriever, CodeIdentifierModelRetriever]
    serializer_class = MedicationSerializer
    permission_classes = (FHIRApiMedicationPermissions,)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        queryset = queryset.filter(validity_to__isnull=True)
        serializer = MedicationSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def retrieve(self, *args, **kwargs):
        response = super().retrieve(self, *args, **kwargs)
        return response

    def get_queryset(self):
        queryset = Item.get_queryset(None, self.request.user).order_by("validity_from")
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
