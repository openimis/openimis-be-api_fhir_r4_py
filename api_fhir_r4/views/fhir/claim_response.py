from django.db.models import DateField
from django.db.models.functions import Coalesce, TruncDate
from rest_framework.viewsets import GenericViewSet

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, ListModelMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    CodeIdentifierModelRetriever,
)
from api_fhir_r4.permissions import FHIRApiClaimPermissions
from api_fhir_r4.serializers import ClaimResponseSerializer
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.mapping.claimMapping import ClaimResponseMapping
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    coded,
    date_search,
    logical_id,
    reference,
)
from api_fhir_r4.views.filters import ValidityFromRequestParameterFilter
from claim.models import Claim


class ClaimResponseViewSet(
    ResourceSearchMixin,
    BaseFHIRView, ListModelMixin, MultiIdentifierRetrieverMixin, GenericViewSet
):
    retrievers = [UUIDIdentifierModelRetriever, CodeIdentifierModelRetriever]
    serializer_class = ClaimResponseSerializer
    permission_classes = (FHIRApiClaimPermissions,)

    search_parameters = {
        "_id": logical_id(),
        "patient": reference("Patient", uuid_field="insuree__uuid"),
        "request": reference("Claim", uuid_field="uuid"),
        "created": date_search("response_created"),
        "outcome": coded("status", {int(key): value for key, value in ClaimResponseMapping.claim_outcome.items()}),
    }

    def get_queryset(self):
        queryset = Claim.get_queryset(None, self.request.user).annotate(
            response_created=Coalesce(
                "date_processed", TruncDate("validity_from"), "date_claimed", output_field=DateField()
            )
        ).order_by("validity_from")
        return ValidityFromRequestParameterFilter(self.request).filter_queryset(
            queryset
        )
