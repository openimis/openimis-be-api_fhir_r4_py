from rest_framework import viewsets

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    CodeIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiCommunicationRequestPermissions
from api_fhir_r4.serializers import CommunicationSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from django.db.models import Q
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    identifier,
    logical_id,
    reference,
    tokens,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from claim.models import Feedback
import logging

logger = logging.getLogger(__name__)


class CommunicationViewSet(
    ResourceSearchMixin,
    BaseFHIRView, MultiIdentifierRetrieverMixin, viewsets.ModelViewSet
):
    search_parameters = {
        "identifier": identifier(),
        "_id": logical_id(),
        "patient": reference("Patient", uuid_field="claim__insuree__uuid"),
        "status": tokens(lambda value: Q(pk__isnull=False) if value == "completed" else Q(pk__in=[])),
    }

    retrievers = [UUIDIdentifierModelRetriever, CodeIdentifierModelRetriever]
    serializer_class = CommunicationSerializer
    permission_classes = (FHIRApiCommunicationRequestPermissions,)

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        queryset = queryset.filter(*Feedback.filter_validity())
        serializer = CommunicationSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def retrieve(self, *args, **kwargs):
        response = super().retrieve(self, *args, **kwargs)
        return response

    def get_queryset(self):
        queryset = Feedback.get_queryset(None, self.request.user).order_by("validity_from")
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
