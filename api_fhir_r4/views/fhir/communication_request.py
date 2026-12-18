from rest_framework.viewsets import GenericViewSet

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, ListModelMixin
from api_fhir_r4.model_retrievers import UUIDIdentifierModelRetriever
from api_fhir_r4.permissions import FHIRApiCommunicationRequestPermissions
from api_fhir_r4.serializers import CommunicationRequestSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.mapping.feedbackMapping import FeedbackStatus
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    coded,
    logical_id,
    reference,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from claim.models import Claim


class CommunicationRequestViewSet(
    ResourceSearchMixin,
    BaseFHIRView, MultiIdentifierRetrieverMixin, ListModelMixin, GenericViewSet
):
    search_parameters = {
        "_id": logical_id(),
        "patient": reference("Patient", uuid_field="insuree__uuid"),
        "status": coded("feedback_status", lambda: {
            key: FeedbackStatus.map_status(key) for key in (
                Claim.FEEDBACK_SELECTED, Claim.FEEDBACK_DELIVERED, Claim.FEEDBACK_BYPASSED
            )
        }),
    }

    retrievers = [UUIDIdentifierModelRetriever]
    serializer_class = CommunicationRequestSerializer
    permission_classes = (FHIRApiCommunicationRequestPermissions,)

    def get_queryset(self):
        queryset = (
            Claim.get_queryset(None, self.request.user)
            .filter(
                feedback_status__in=[
                    Claim.FEEDBACK_SELECTED,
                    Claim.FEEDBACK_DELIVERED,
                    Claim.FEEDBACK_BYPASSED,
                ]
            )
            .order_by("validity_from")
        )
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
