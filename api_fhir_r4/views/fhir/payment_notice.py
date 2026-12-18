from django.db.models import OuterRef, Subquery
from rest_framework import viewsets

from api_fhir_r4.mixins import MultiIdentifierRetrieverMixin, MultiIdentifierUpdateMixin
from api_fhir_r4.model_retrievers import (
    UUIDIdentifierModelRetriever,
    GroupIdentifierModelRetriever,
)
from api_fhir_r4.paymentNotice import PaymentNoticeSerializer
from api_fhir_r4.permissions import FHIRApiPaymentPermissions
from api_fhir_r4.views.fhir.base import BaseFHIRView
from api_fhir_r4.views.filters import DateUpdatedRequestParameterFilter
from api_fhir_r4.views.filters.resource_search import (
    ResourceSearchMixin,
    coded,
    date_search,
    identifier,
    logical_id,
    reference,
)
from api_fhir_r4.paymentNotice.mapping import PaymentNoticePaymentStatusMapping
from invoice.models import DetailPaymentInvoice
from invoice.models import PaymentInvoice


class PaymentNoticeViewSet(
    ResourceSearchMixin,
    BaseFHIRView,
    MultiIdentifierRetrieverMixin,
    MultiIdentifierUpdateMixin,
    viewsets.ModelViewSet,
):
    retrievers = [UUIDIdentifierModelRetriever, GroupIdentifierModelRetriever]
    serializer_class = PaymentNoticeSerializer
    permission_classes = (FHIRApiPaymentPermissions,)

    search_parameters = {
        "identifier": identifier(uuid_fields=("id",)),
        "_id": logical_id("id"),
        "request": reference("Invoice", text_field="request_id"),
        "created": date_search("date_created", timestamp=True),
        "payment-status": coded(
            "reconciliation_status",
            PaymentNoticePaymentStatusMapping.to_fhir_status,
            system="http://terminology.hl7.org/CodeSystem/paymentstatus",
        ),
    }

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        serializer = PaymentNoticeSerializer(
            self.paginate_queryset(queryset), many=True, user=request.user
        )
        return self.get_paginated_response(serializer.data)

    def retrieve(self, *args, **kwargs):
        response = super().retrieve(self, *args, **kwargs)
        return response

    def get_queryset(self):
        payment_detail = DetailPaymentInvoice.objects.filter(payment_id=OuterRef("pk")).order_by("-pk")
        queryset = PaymentInvoice.get_queryset(None, self.request.user).annotate(
            request_id=Subquery(payment_detail.values("subject_id")[:1]),
        ).order_by("date_created")
        return DateUpdatedRequestParameterFilter(self.request).filter_queryset(queryset)
